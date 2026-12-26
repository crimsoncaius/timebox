"""The saved transcript and public presentation data, independent of model context."""

import datetime as dt
from collections import defaultdict

from fastapi import HTTPException
from sqlalchemy import func, select, tuple_
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import aliased, defer

from app.db.session import get_engine
from app.models.assistant import (
    AssistantAmbientTurn,
    AssistantAttempt,
    AssistantConversation,
    AssistantTaskProposal,
)
from app.models.assistant_change import AssistantChange
from app.models.assistant_domain import AssistantDomainProposal
from app.services import (
    assistant_changes,
    assistant_domain_proposals,
    assistant_runs,
    assistant_storage,
    assistant_task_operations,
)
from app.services.assistant_db import assistant_session
from app.services.assistant_presentation import BlockSnapshot
from app.services.assistant_tasks import task_card


def get_conversation(db, key, *, lock=False):
    conversation = db.get(AssistantConversation, key, with_for_update=lock)
    if conversation is None:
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
        "title": excerpt(first_question, 72) or "Untitled conversation",
        "preview": excerpt(last_question, 160),
        "created_at": timestamp(row.created_at),
        "updated_at": timestamp(max(filter(None, [row.created_at, row.closed_at, updated_at]))),
        "closed_at": timestamp(row.closed_at),
    }


def list_conversations(limit, before):
    with assistant_session(get_engine()) as db:
        questions = select(AssistantAttempt.question).where(AssistantAttempt.conversation_id == AssistantConversation.id)
        last_update = select(func.max(AssistantAttempt.updated_at)).where(
            AssistantAttempt.conversation_id == AssistantConversation.id
        ).scalar_subquery()
        query = select(
            AssistantConversation,
            questions.order_by(AssistantAttempt.id).limit(1).scalar_subquery(),
            questions.order_by(AssistantAttempt.id.desc()).limit(1).scalar_subquery(),
            last_update,
        ).where(assistant_storage.conversation_surface("internal"))
        if before:
            get_conversation(db, before)
            cursor = aliased(AssistantConversation)
            query = query.where(tuple_(AssistantConversation.created_at, AssistantConversation.id) <
                                select(cursor.created_at, cursor.id).where(cursor.id == before).scalar_subquery())
        rows = db.execute(query.order_by(AssistantConversation.created_at.desc(), AssistantConversation.id.desc())
                          .limit(limit + 1)).all()
        return {"items": [metadata(*row) for row in rows[:limit]],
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
        domain_by_run[proposal.run_id].append(assistant_domain_proposals.public(proposal, closed_at=row.closed_at))
    return {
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
            "created_at": timestamp(attempt.created_at),
            "updated_at": timestamp(attempt.updated_at),
            "cards": [public_card(card) for card in assistant_storage.displayed_cards(attempt.displayed_plan)],
            "task_proposals": [] if (attempt.tracking_result or {}).get("action") == "day" else by_run[attempt.run_id],
            "planning_proposal": None if (attempt.tracking_result or {}).get("action") == "day" else planning_by_run.get(attempt.run_id),
            "domain_proposals": [domain_history(proposal, attempt.status, now)
                                 for proposal in domain_by_run[attempt.run_id]],
            "tracking_mode": attempt.tracking_mode,
            "tracking_proposal": attempt.tracking_proposal,
            "tracking_proposal_status": tracking_status(attempt, now) if attempt.tracking_proposal else None,
            "tracking_result": attempt.tracking_result,
        } for attempt, question in rows],
    }


def read_conversation(key):
    with assistant_session(get_engine()) as db:
        return transcript(db, get_conversation(db, key))


def resume_conversation(key):
    try:
        with assistant_storage.write_session("current", key) as db:
            row = get_conversation(db, key, lock=True)
            if row.closed_at is not None:
                assistant_runs.reap(db, key)
                stopping = db.scalar(select(AssistantAttempt.id).where(
                    AssistantAttempt.conversation_id == key,
                    AssistantAttempt.status == "running",
                ).limit(1))
                if stopping is not None:
                    raise HTTPException(409, "Wait for the previous response to finish stopping.")
                # Older workers closed conversations without recording all proposal outcomes.
                assistant_storage.close_pending_proposals(db, row)
                row.closed_at = None
            row.resumed_at = dt.datetime.now(dt.UTC)
            db.commit()
        return read_conversation(key)
    except (SQLAlchemyError, TimeoutError):
        raise HTTPException(503, "Conversation could not be resumed. Please retry.") from None
