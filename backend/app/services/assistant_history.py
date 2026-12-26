"""The saved transcript and public presentation data, independent of model context."""

import datetime as dt
from collections import defaultdict
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import func, select, tuple_
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import aliased, defer

from app.db.session import get_engine
from app.models.assistant import (
    AssistantAmbientTurn,
    AssistantAttempt,
    AssistantCommand,
    AssistantConversation,
    AssistantTaskProposal,
)
from app.models.assistant_change import AssistantChange
from app.models.assistant_domain import AssistantDomainProposal
from app.services import (
    assistant_changes,
    assistant_domain_proposals,
    assistant_storage,
    assistant_task_operations,
)
from app.services.assistant_db import assistant_session
from app.services.assistant_presentation import BlockSnapshot
from app.services.assistant_tasks import task_card


def get_conversation(db, key, *, lock=False):
    conversation = db.get(AssistantConversation, key, with_for_update=lock)
    if conversation is None or conversation.deleted_at:
        raise HTTPException(404, "Conversation not found.")
    return conversation


def timestamp(value):
    if value is None:
        return None
    return value.replace(tzinfo=dt.UTC).isoformat() if value.tzinfo is None else value.isoformat()


def excerpt(text, limit):
    text = " ".join((text or "").split())
    return text[:limit - 1].rstrip() + "…" if len(text) > limit else text


def metadata(row, first_question, last_question, updated_at):
    return {
        "conversation_id": row.id,
        "title": "Ambient" if row.surface == "ambient" else excerpt(first_question, 72) or "Untitled conversation",
        "surface": row.surface, "archived": row.archived_at is not None, "ask_before": row.ask_before,
        "preview": excerpt(last_question, 160),
        "created_at": timestamp(row.created_at),
        "updated_at": timestamp(max(filter(None, [row.created_at, row.closed_at, updated_at]))),
        "closed_at": timestamp(row.closed_at),
    }


def list_conversations(limit, before, include_ambient=False, archived=False):
    with assistant_session(get_engine()) as db:
        questions = select(AssistantAttempt.question).where(AssistantAttempt.conversation_id == AssistantConversation.id)
        last_update = select(func.max(AssistantAttempt.updated_at)).where(
            AssistantAttempt.conversation_id == AssistantConversation.id
        ).scalar_subquery()
        surface = assistant_storage.conversation_surface("internal")
        if include_ambient:
            surface |= assistant_storage.conversation_surface("ambient")
        query = select(
            AssistantConversation,
            questions.order_by(AssistantAttempt.id).limit(1).scalar_subquery(),
            questions.order_by(AssistantAttempt.id.desc()).limit(1).scalar_subquery(),
            last_update,
        ).where(surface, AssistantConversation.deleted_at.is_(None),
                AssistantConversation.archived_at.is_not(None) if archived else AssistantConversation.archived_at.is_(None))
        if before:
            get_conversation(db, before)
            cursor = aliased(AssistantConversation)
            query = query.where(tuple_(AssistantConversation.created_at, AssistantConversation.id) <
                                select(cursor.created_at, cursor.id).where(cursor.id == before).scalar_subquery())
        rows = db.execute(query.order_by(AssistantConversation.created_at.desc(), AssistantConversation.id.desc())
                          .limit(limit + 1)).all()
        ids = [row[0].id for row in rows[:limit]]
        running = set(db.scalars(select(AssistantCommand.conversation_id).where(
            AssistantCommand.conversation_id.in_(ids), AssistantCommand.status.in_(["queued", "running"]))))
        attention = set(db.scalars(select(AssistantTaskProposal.conversation_id).where(
            AssistantTaskProposal.conversation_id.in_(ids), AssistantTaskProposal.status.in_(["pending", "suspended"]))))
        attention.update(db.scalars(select(AssistantDomainProposal.conversation_id).where(
            AssistantDomainProposal.conversation_id.in_(ids), AssistantDomainProposal.status == "pending")))
        from app.models.assistant import AssistantNotification
        attention.update(db.scalars(select(AssistantAttempt.conversation_id)
            .join(AssistantNotification, AssistantNotification.run_id == AssistantAttempt.run_id)
            .outerjoin(AssistantChange, AssistantChange.run_id == AssistantAttempt.run_id)
            .where(AssistantAttempt.conversation_id.in_(ids), AssistantNotification.dismissed_at.is_(None),
                   AssistantNotification.resolved_at.is_(None),
                   (AssistantAttempt.context_inputs["ask_user"]["prompt"].as_string().is_not(None)
                    | (AssistantChange.id.is_not(None) & AssistantChange.receipt["status"].as_string().is_(None))
                    | (AssistantAttempt.status == "interrupted")))))
        return {"items": [dict(metadata(*row), active=row[0].id in running, attention=row[0].id in attention)
                          for row in rows[:limit]],
                "next_before": rows[limit - 1][0].id if len(rows) > limit else None}


def public_card(card):
    version = card.get("schema_version", 1)
    if version == 4:
        return task_card(card)
    if version == 2:
        return BlockSnapshot.model_validate(card).model_dump(
            exclude={"blocks": {"__all__": {"supporting_note", "task_description"}}},
        )
    return card


def task_proposal(row, now):
    status = row.status
    if status in {"pending", "suspended"} and dt.datetime.fromisoformat(row.review["expires_at"]) <= now:
        status = "expired"
    return {
        "review": {
            **assistant_task_operations.public_review(row.review),
            "source_completed_at": timestamp(row.source_completed_at),
            "status": status,
        },
        "result": {**assistant_task_operations.result(row), "status": status},
    }


def tracking_status(attempt, now):
    if attempt.tracking_result:
        return attempt.tracking_result["status"]
    if attempt.status == "running" or (attempt.status == "completed" and attempt.tracking_mode == "review_later"):
        return "pending"
    if attempt.status != "completed":
        return "incomplete"
    if dt.datetime.fromisoformat(attempt.tracking_proposal["expires_at"]) <= now:
        return "expired"
    return "confirmation_unknown"


def domain_history(proposal, attempt_status, now):
    if proposal["status"] != "pending":
        return proposal
    status = ("draft" if attempt_status == "running" else
              "invalid" if attempt_status != "completed" else
              "expired" if dt.datetime.fromisoformat(proposal["expires_at"]) <= now else "pending")
    return {**proposal, "status": status}


def transcript(db, row):
    now = dt.datetime.now(dt.UTC)
    handoffs = []
    if row.surface == "ambient":
        handoffs = [{**link, "created_at": timestamp(link.created_at)} for link in db.execute(select(
            AssistantAttempt.run_id, AssistantAttempt.conversation_id, AssistantAttempt.question,
            AssistantAttempt.created_at, AssistantAttempt.status)
            .join(AssistantAmbientTurn, AssistantAmbientTurn.run_id == AssistantAttempt.run_id)
            .where(AssistantAmbientTurn.origin_id == row.id, AssistantAmbientTurn.destination == "internal")
            .order_by(AssistantAttempt.id)).mappings()]
    # Project only the public question, keeping large private model inputs deferred.
    rows = db.execute(select(AssistantAttempt, AssistantAttempt.context_inputs["ask_user"]).where(
        AssistantAttempt.conversation_id == row.id,
    ).options(defer(AssistantAttempt.snapshots), defer(AssistantAttempt.context_inputs)).order_by(AssistantAttempt.id)).all()
    attempts = [attempt for attempt, _ in rows]
    jobs = {job.run_id: job for job in db.scalars(select(AssistantCommand).options(defer(AssistantCommand.events))
            .where(AssistantCommand.conversation_id == row.id))}
    by_run = defaultdict(list)
    for proposal in db.scalars(select(AssistantTaskProposal).where(
        AssistantTaskProposal.conversation_id == row.id,
    ).order_by(AssistantTaskProposal.created_at, AssistantTaskProposal.id)):
        by_run[proposal.run_id].append(task_proposal(proposal, now))
    planning_by_run = {
        proposal.run_id: {"review": proposal.proposal, "result": assistant_changes.status(db, proposal, now)}
        for proposal in db.scalars(select(AssistantChange).join(
            AssistantAttempt, AssistantAttempt.run_id == AssistantChange.run_id,
        ).where(AssistantAttempt.conversation_id == row.id))
    }
    domain_by_run = defaultdict(list)
    for proposal in db.scalars(select(AssistantDomainProposal).where(
        AssistantDomainProposal.conversation_id == row.id,
    ).order_by(AssistantDomainProposal.created_at, AssistantDomainProposal.id)):
        domain_by_run[proposal.run_id].append(assistant_domain_proposals.public(proposal))
    grouped = {key for key, job in jobs.items() if job.request.get("review_group")}
    result = {
        **metadata(row, attempts[0].question if attempts else None, attempts[-1].question if attempts else None,
                   max((attempt.updated_at for attempt in attempts), default=None)),
        "capabilities": row.capabilities,
        **({"handoffs": handoffs} if row.surface == "ambient" else {}),
        "attempts": [{
            "run_id": attempt.run_id,
            "question": attempt.question,
            "answer": assistant_storage.answer_without_schedule(attempt),
            **({"ask_user": question} if question and attempt.status == "completed" else {}),
            "status": attempt.status,
            "acknowledged": attempt.acknowledged,
            "error": attempt.error,
            "created_at": timestamp(jobs[attempt.run_id].accepted_at if attempt.run_id in jobs else attempt.created_at),
            "steps": jobs[attempt.run_id].request.get("steps", []) if attempt.run_id in jobs else [],
            "updated_at": timestamp(attempt.updated_at),
            "cards": [public_card(card) for card in assistant_storage.displayed_cards(attempt.displayed_plan)],
            "task_proposals": [] if attempt.run_id in grouped or (attempt.tracking_result or {}).get("action") == "day" else by_run[attempt.run_id],
            "planning_proposal": None if attempt.run_id in grouped or (attempt.tracking_result or {}).get("action") == "day" else planning_by_run.get(attempt.run_id),
            "domain_proposals": [] if (attempt.tracking_result or {}).get("action") == "habit" else [domain_history(proposal, attempt.status, now)
                                 for proposal in domain_by_run[attempt.run_id]],
            "tracking_mode": attempt.tracking_mode,
            "tracking_proposal": attempt.tracking_proposal,
            "tracking_proposal_status": tracking_status(attempt, now) if attempt.tracking_proposal else None,
            "tracking_result": attempt.tracking_result,
        } for attempt, question in rows],
    }

    seen = {attempt.run_id for attempt in attempts} | {link["run_id"] for link in handoffs}
    for key, job in jobs.items():
        if key in seen:
            continue
        result["attempts"].append(dict(
            run_id=key, question=job.request["body"]["message"], answer="", error=job.error, steps=[],
            status="running" if not job.finished_at else job.status, queued=job.status == "queued",
            acknowledged=False, created_at=timestamp(job.accepted_at), updated_at=timestamp(job.finished_at or job.accepted_at),
            cards=[], task_proposals=[], planning_proposal=None, domain_proposals=[], tracking_proposal=None,
            tracking_mode="confirm", tracking_result=None, tracking_proposal_status=None,
        ))
    result["attempts"].sort(key=lambda item: item["created_at"])
    return result


def control(key, action, confirmed=False, run_id=None):
    from app.services import command_receipts
    with assistant_task_operations.transaction() as db:
        row = get_conversation(db, key, lock=True)
        now = dt.datetime.now(dt.UTC)
        if action == "continue":
            source = db.scalar(select(AssistantAttempt).where(
                AssistantAttempt.conversation_id == key, AssistantAttempt.run_id == run_id,
                AssistantAttempt.status == "completed"))
            if not source or row.surface != "ambient":
                raise HTTPException(409, "Choose a completed Ambient response.")
            fresh = str(uuid4())
            db.add(AssistantConversation(id=fresh, surface="internal", created_at=now,
                                         capabilities=[], ask_before=row.ask_before))
            db.flush()
            # Copy only the selected exchange. Never clone a live proposal or an Undo token.
            db.add(AssistantAttempt(run_id=str(uuid4()), conversation_id=fresh, question=source.question,
                                    answer=assistant_storage.answer_without_schedule(source),
                                    snapshots=source.snapshots, displayed_plan=source.displayed_plan,
                                    status="completed", acknowledged=True, model=source.model))
            db.commit()
            return {"conversation_id": fresh}
        if action in {"ask", "inherit"}:
            row.ask_before = action == "ask"
        elif row.surface == "ambient" and action == "archive":
            raise HTTPException(409, "Ambient stays available across pages.")
        elif action == "archive":
            row.archived_at = now
        elif action == "restore":
            row.archived_at = None
        elif action == "delete":
            if not confirmed:
                raise HTTPException(409, "Confirm stopping unfinished work and discarding pending proposals. Saved changes remain.")
            row.deleted_at = row.closed_at = now
            for job in db.scalars(select(AssistantCommand).where(AssistantCommand.conversation_id == key,
                    AssistantCommand.status.in_(command_receipts.PENDING)).with_for_update()):
                if job.status == "queued":
                    command_receipts._final(job, "stopped")
                job.stop_requested = True
            for attempt in db.scalars(select(AssistantAttempt).where(
                    AssistantAttempt.conversation_id == key, AssistantAttempt.status == "running").with_for_update()):
                attempt.stop_requested_at = now
            assistant_task_operations.close_pending(db, key)
            for review in db.scalars(select(AssistantDomainProposal).where(
                    AssistantDomainProposal.conversation_id == key, AssistantDomainProposal.status == "pending")):
                review.status, review.decided_at = "dismissed", now
        db.commit()
        return {"conversation_id": key, "ask_before": row.ask_before}


def read_conversation(key):
    with assistant_session(get_engine()) as db:
        return transcript(db, get_conversation(db, key))


def resume_conversation(key):
    try:
        with assistant_storage.write_session("current", key) as db:
            row = get_conversation(db, key, lock=True)
            if row.surface == "ambient":
                raise HTTPException(409, "Continue an Ambient exchange in a new conversation.")
            row.archived_at = None
            if row.closed_at is not None:
                stopping = db.scalar(select(AssistantAttempt.id).where(
                    AssistantAttempt.conversation_id == key,
                    AssistantAttempt.status == "running",
                ).limit(1))
                if stopping is not None:
                    raise HTTPException(409, "Wait for the previous response to finish stopping.")
                row.closed_at = None
            row.resumed_at = dt.datetime.now(dt.UTC)
            db.commit()
        return read_conversation(key)
    except (SQLAlchemyError, TimeoutError):
        raise HTTPException(503, "Conversation could not be resumed. Please retry.") from None
