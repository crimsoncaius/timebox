"""Durable capture is separate from the bounded, acknowledged model context."""

import datetime as dt
import json

from fastapi import HTTPException
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.db.session import get_engine
from app.models.assistant import AssistantAttempt, AssistantConversation
from app.services import assistant_runs
from app.services.assistant_limits import MAX_CONTEXT_EXCHANGES
from app.services.assistant_presentation import text_schedule
from app.services.assistant_tracking import replay_proposal


class CaptureError(Exception):
    pass


def write_session(*conversation_ids):
    """Shared writer admission plus the conversations' scope locks (ADR 0023)."""
    from app.db.scoped_admission import conversation_scope
    from app.services.assistant_task_operations import transaction
    return transaction(engine=get_engine(), scope=[conversation_scope(key) for key in conversation_ids if key])


def conversation_of(run_id):
    with Session(get_engine()) as db:
        return db.scalar(select(AssistantAttempt.conversation_id).where(AssistantAttempt.run_id == run_id))


def create(key, capabilities, previous_conversation_id=None):
    try:
        with write_session(key, previous_conversation_id) as db:
            if previous_conversation_id:
                from app.services.assistant_task_operations import close_pending
                previous = db.get(AssistantConversation, previous_conversation_id, with_for_update=True)
                if previous is None:
                    raise HTTPException(404, "Previous conversation not found")
                previous.closed_at = previous.closed_at or dt.datetime.now(dt.UTC)
                close_pending(db, previous_conversation_id)
            db.add(AssistantConversation(id=key, capabilities=capabilities, created_at=dt.datetime.now(dt.UTC)))
            db.commit()
    except SQLAlchemyError:
        raise HTTPException(503, "Conversation could not be saved. Please retry.") from None


def load(key):
    try:
        with Session(get_engine()) as db:
            row = db.get(AssistantConversation, key)
            if row is None or row.closed_at is not None:
                raise HTTPException(410, "Conversation closed. Start a new conversation.")
            attempts = list(db.scalars(select(AssistantAttempt).where(
                AssistantAttempt.conversation_id == key,
                AssistantAttempt.status == "completed",
                AssistantAttempt.acknowledged.is_(True),
            ).order_by(AssistantAttempt.id.desc()).limit(MAX_CONTEXT_EXCHANGES)))
            messages, snapshots = [], {}
            for attempt in reversed(attempts):
                snapshots.update(attempt.snapshots)
                for card in displayed_cards(attempt.displayed_plan):
                    snapshots.setdefault(card["snapshot_id"], card)
            for attempt in reversed(attempts):
                messages.extend(replay(attempt, snapshots))
            return row.capabilities, messages, snapshots
    except SQLAlchemyError:
        raise HTTPException(503, "Conversation could not be loaded. Please retry.") from None


def displayed_cards(value):
    return value if isinstance(value, list) else [value] if value else []


def replay(attempt, snapshots=None):
    """An exchange as the model produced it: its tool call, if any, then the selector-prefixed answer.

    History is the model's strongest example, so it must show the calls and format the prompt asks for.
    """
    messages = [HumanMessage(attempt.question)]
    call_id = "replay-" + attempt.run_id
    for index, plan in enumerate(attempt.snapshots.values()):
        if snapshots is not None and plan["snapshot_id"] not in snapshots:
            continue
        read_id = f"{call_id}-{index}"
        args = {}
        name = "read_today_plan"
        if plan.get("schema_version") == 4:
            name = plan["source"]["tool"]
            args = plan["source"]["normalized_arguments"]
        elif plan.get("schema_version") == 5:
            name = "read_google_calendar"
            args = {"date": plan["date"], "offset": plan["offset"]}
        elif plan.get("schema_version", 1) > 1:
            name = "read_activity"
            args = {"lane": plan["lane"], "group_by": plan["group_by"], "when": plan["date"]}
            if plan["schema_version"] == 3:
                args.update(when={"start": plan["start"], "end": plan["end"], "weekdays": plan["weekdays"]}, detail=plan["detail"])
            if plan["task_type"]:
                args["task_type"] = plan["task_type"]
        # The rows reach the model once, through the Historical snapshots context.
        messages += [AIMessage("", tool_calls=[{"id": read_id, "name": name, "args": args}]),
                     ToolMessage(json.dumps({"snapshot_id": plan["snapshot_id"], "read_at": plan["read_at"],
                                             "rows": "in Historical snapshots"}), tool_call_id=read_id)]
    if attempt.tracking_proposal:
        messages += replay_proposal(attempt.tracking_proposal, call_id)
    keys = [card["snapshot_id"] for card in displayed_cards(attempt.displayed_plan)
            if snapshots is None or card["snapshot_id"] in snapshots]
    selector = ({"presentation": "snapshot", "snapshot_id": keys[0]} if len(keys) == 1 else
                {"presentation": "snapshots", "snapshot_ids": keys} if keys else {"presentation": "none"})
    header = json.dumps(selector, separators=(",", ":"))
    answer = answer_without_schedule(attempt)
    messages.append(AIMessage(header + "\n" + answer if answer else header))
    if attempt.tracking_result:
        messages.append(SystemMessage("Saved tracking execution result (data): " + json.dumps(attempt.tracking_result)))
    return messages


def answer_without_schedule(attempt):
    """Older clients received some cards as preformatted text ahead of the answer."""
    answer = attempt.answer
    for card in displayed_cards(attempt.displayed_plan):
        if card.get("schema_version") != 4:
            answer = answer.removeprefix(text_schedule(card))
    return answer


def begin(key, run_id, question, model, owner=None):
    """Save the question; with an ``owner`` the attempt is a leased run that
    excludes any other live run of the conversation on every worker."""
    try:
        with write_session(key) as db:
            lease = assistant_runs.admit(db, key, owner, dt.datetime.now(dt.UTC)) if owner else {}
            db.add(AssistantAttempt(conversation_id=key, run_id=run_id, question=question, model=model, **lease))
            from app.services.assistant_task_operations import suspend_creations
            suspend_creations(db, key)
            db.commit()
    except IntegrityError:
        raise HTTPException(409, "This response attempt already exists. Please retry as a new attempt.") from None
    except SQLAlchemyError:
        raise HTTPException(503, "Your message could not be saved. Please retry.") from None


def capture(run_id, answer, reads, card, status="running", error=None, proposal=None):
    cards = displayed_cards(card)
    card = cards[0] if len(cards) == 1 else cards or None
    try:
        with write_session(conversation_of(run_id)) as db:
            db.execute(update(AssistantAttempt).where(AssistantAttempt.run_id == run_id).values(
                answer=answer, snapshots=reads, displayed_plan=card, tracking_proposal=proposal, status=status, error=error,
            ))
            from app.services.assistant_task_operations import finish_source
            finish_source(db, run_id, status)
            db.commit()
    except (SQLAlchemyError, TimeoutError):
        raise CaptureError("The response could not be saved. Please retry.") from None


def capture_inputs(run_id, inputs):
    try:
        with write_session() as db:
            db.execute(update(AssistantAttempt).where(AssistantAttempt.run_id == run_id).values(context_inputs=inputs))
            db.commit()
    except SQLAlchemyError:
        raise CaptureError("The response context could not be saved. Please retry.") from None


def acknowledge(key, run_id):
    try:
        with write_session(key) as db:
            acknowledged_id = db.scalar(update(AssistantAttempt).where(
                AssistantAttempt.conversation_id == key,
                AssistantAttempt.run_id == run_id,
                AssistantAttempt.status == "completed",
                AssistantAttempt.acknowledged.is_(False),
            ).values(acknowledged=True).returning(AssistantAttempt.id))
            if acknowledged_id is not None:
                # A delayed receipt may insert an older exchange into a summarized prefix.
                db.execute(update(AssistantConversation).where(
                    AssistantConversation.id == key,
                    AssistantConversation.summarized_through >= acknowledged_id,
                ).values(context_summary=None, summarized_through=None))
            db.commit()
    except SQLAlchemyError:
        raise HTTPException(503, "Response receipt could not be saved. Please retry.") from None


def stop(key, run_id, owner=None):
    """Any worker may stop any run: a run live on another worker only gets the
    request, which its owner honours at the next heartbeat (ADR 0023)."""
    try:
        with write_session(key) as db:
            if not assistant_runs.request_stop(db, key, run_id, owner, dt.datetime.now(dt.UTC)):
                from app.services.assistant_task_operations import finish_source
                finish_source(db, run_id, "stopped")
            db.commit()
    except SQLAlchemyError:
        raise HTTPException(503, "The stopped status could not be saved. Please retry.") from None


def close(key):
    try:
        with write_session(key) as db:
            db.execute(update(AssistantConversation).where(
                AssistantConversation.id == key, AssistantConversation.closed_at.is_(None),
            ).values(closed_at=dt.datetime.now(dt.UTC)))
            from app.services.assistant_task_operations import close_pending
            close_pending(db, key)
            db.commit()
    except SQLAlchemyError:
        raise HTTPException(503, "Conversation could not be closed. Please retry.") from None


def recover_interrupted():
    """Worker startup: interrupt runs no live worker owns, preserving captured
    output and never resuming generation. Other workers' leased runs continue."""
    from app.services.assistant_task_operations import transaction
    with transaction(engine=get_engine()) as db:
        from app.models.assistant import AssistantTaskProposal
        from app.services.assistant_task_operations import transition
        now = dt.datetime.now(dt.UTC)
        assistant_runs.reap(db, legacy=True, now=now)
        for proposal in db.scalars(select(AssistantTaskProposal).join(
                AssistantAttempt, AssistantAttempt.run_id == AssistantTaskProposal.run_id).where(
                AssistantTaskProposal.status == "draft", AssistantAttempt.status != "running").with_for_update()):
            transition(proposal, "invalid")
        db.execute(update(AssistantAttempt).where(
            AssistantAttempt.tracking_mode == "review_later",
            AssistantAttempt.tracking_result.is_(None),
            AssistantAttempt.status != "running",
            or_(AssistantAttempt.lease_expires_at.is_(None), AssistantAttempt.lease_expires_at <= now),
        ).values(tracking_result={"status": "not_recorded", "message": "The backend restarted before tracking was saved. No activity was recorded by this request."}))
        db.commit()
