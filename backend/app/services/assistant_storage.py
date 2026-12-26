"""Durable capture is separate from the bounded, acknowledged model context."""

import datetime as dt
import json
from uuid import uuid4

from fastapi import HTTPException
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from sqlalchemy import String, cast, func, or_, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.core.time import as_utc
from app.db.session import get_engine
from app.models.assistant import AssistantAmbientTurn, AssistantAttempt, AssistantConversation
from app.models.assistant_domain import AssistantDomainProposal
from app.services import assistant_runs, command_context
from app.services.assistant_db import assistant_session
from app.services.assistant_limits import MAX_CONTEXT_EXCHANGES
from app.services.assistant_presentation import text_schedule
from app.services.assistant_tracking import replay_proposal


class CaptureError(Exception):
    pass


class OwnershipLost(CaptureError):
    pass


def write_session(*conversation_ids):
    """Shared writer admission plus the conversations' scope locks (ADR 0023)."""
    from app.db.scoped_admission import conversation_scope
    from app.services.assistant_task_operations import transaction
    return transaction(engine=get_engine(), scope=[conversation_scope(key) for key in conversation_ids if key])


def conversation_of(run_id):
    with assistant_session(get_engine()) as db:
        return db.scalar(select(AssistantAttempt.conversation_id).where(AssistantAttempt.run_id == run_id))


def conversation_surface(surface):
    return (AssistantConversation.surface == surface) & ~cast(
        AssistantConversation.capabilities, String).contains('"quick_tracking_v1"', autoescape=True)


def latest_conversation(db, *, lock=False, surface="internal"):
    # Quick captures have their own closed audit rows. Closing the latest chat
    # explicitly must never cause an older thread to resurface.
    query = (select(AssistantConversation)
             .where(conversation_surface(surface), AssistantConversation.archived_at.is_(None), AssistantConversation.deleted_at.is_(None))
             .order_by(func.coalesce(AssistantConversation.resumed_at, AssistantConversation.created_at).desc(), AssistantConversation.id.desc()).limit(1))
    row = db.scalar(query.with_for_update() if lock else query)
    return row if row and row.closed_at is None else None


def current_id():
    with assistant_session(get_engine()) as db:
        row = latest_conversation(db)
        return row.id if row else None


def ensure_current(capabilities, *, surface="internal"):
    try:
        with write_session("current") as db:
            row = latest_conversation(db, lock=True, surface=surface)
            if row is None:
                row = AssistantConversation(id=str(uuid4()), capabilities=capabilities, surface=surface, created_at=dt.datetime.now(dt.UTC))
                db.add(row)
            else:
                row.capabilities = list(dict.fromkeys([*row.capabilities, *capabilities]))
            key = row.id
            db.commit()
            return key
    except (SQLAlchemyError, TimeoutError):
        raise HTTPException(503, "Conversation could not be opened. Please retry.") from None


def close_pending_proposals(db, conversation):
    """Retire unconfirmed reviews while holding the conversation's scope lock."""
    from app.services import assistant_changes, assistant_domain_proposals, assistant_task_operations

    assistant_task_operations.close_pending(db, conversation.id)
    assistant_changes.close_pending(db, conversation.id)
    assistant_domain_proposals.close_pending(db, conversation.id, conversation.closed_at)


def _close(db, conversation):
    """Close and fence the active response in the same conversation transaction."""
    now = dt.datetime.now(dt.UTC)
    conversation.closed_at = conversation.closed_at or now
    # An owner can checkpoint or finish before its next heartbeat. Preserve any
    # earlier Stop so repeated closes never extend the grace period.
    stop = (
        update(AssistantAttempt)
        .where(AssistantAttempt.conversation_id == conversation.id, AssistantAttempt.status == "running")
        .values(stop_requested_at=func.coalesce(AssistantAttempt.stop_requested_at, now))
        .returning(AssistantAttempt.run_id)
    )
    stopping = db.scalars(stop).all()
    close_pending_proposals(db, conversation)
    return stopping


def create(key, capabilities, previous_conversation_id=None):
    from app.services.command_receipts import protected
    try:
        with write_session("current", key, previous_conversation_id) as db:
            stopping = []
            if previous_conversation_id:
                previous = db.get(AssistantConversation, previous_conversation_id, with_for_update=True)
                if previous is None:
                    raise HTTPException(404, "Previous conversation not found")
                if previous.surface != "internal":
                    raise HTTPException(409, "A new chat cannot close Ambient history.")
                if not protected(db, previous.id):
                    stopping = _close(db, previous)
            db.add(AssistantConversation(id=key, capabilities=capabilities, created_at=dt.datetime.now(dt.UTC)))
            db.commit()
            return stopping
    except SQLAlchemyError:
        raise HTTPException(503, "Conversation could not be saved. Please retry.") from None


def load(key):
    try:
        with assistant_session(get_engine()) as db:
            row = db.get(AssistantConversation, key)
            if row is None or row.closed_at is not None:
                raise HTTPException(410, "Conversation closed. Start a new conversation.")
            from app.services.command_receipts import active_command
            job = active_command.get()
            visible = AssistantAttempt.acknowledged.is_(True)
            if job and "context" in job.request:
                visible = AssistantAttempt.run_id.in_(job.request["context"])
            attempts = list(db.scalars(select(AssistantAttempt).where(
                AssistantAttempt.conversation_id == key,
                AssistantAttempt.status == "completed",
                visible,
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


def recent_habit_reviews(key, now):
    with assistant_session(get_engine()) as db:
        rows = db.scalars(select(AssistantDomainProposal).join(
            AssistantAttempt, AssistantAttempt.run_id == AssistantDomainProposal.run_id,
        ).where(
            AssistantDomainProposal.conversation_id == key,
            AssistantDomainProposal.kind == "habit_ticks",
            AssistantAttempt.status == "completed",
            command_context.visible(AssistantAttempt.run_id), AssistantAttempt.acknowledged.is_(True),
        ).order_by(AssistantAttempt.id.desc()).limit(5))
        return [{
            "status": "expired" if row.status == "pending" and as_utc(row.expires_at) <= now else row.status,
            "changes": [{k: change.get(k) for k in ("template_id", "item_id", "label", "date", "action", "count")}
                        for change in row.review["changes"]],
        } for row in rows]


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
        messages.append(SystemMessage("Saved execution result (data): " + json.dumps(attempt.tracking_result)))
    return messages


def answer_without_schedule(attempt):
    """Older clients received some cards as preformatted text ahead of the answer."""
    answer = attempt.answer
    for card in displayed_cards(attempt.displayed_plan):
        if card.get("schema_version") != 4:
            answer = answer.removeprefix(text_schedule(card))
    return answer


def _has_later_handoff(db, key, attempt_id, now):
    # A handoff moves the attempt to Internal but still counts in the Ambient
    # transcript. An interrupted or stopped answer leaves the question retryable.
    return db.scalar(select(AssistantAttempt.id).join(
        AssistantAmbientTurn, AssistantAmbientTurn.run_id == AssistantAttempt.run_id,
    ).where(
        AssistantAmbientTurn.origin_id == key, AssistantAmbientTurn.destination == "internal",
        AssistantAttempt.id > attempt_id,
        or_(AssistantAttempt.status == "completed", assistant_runs.live(now)),
    ).limit(1)) is not None


def begin(key, run_id, question, model, owner=None, capabilities=None, *, screen=None, quick_request_id=None, reply_to=None):
    """Admit a leased attempt. Detached commands already own an account execution slot."""
    try:
        with write_session(key) as db:
            from app.services.command_receipts import claim_token, require_claim
            require_claim(db, run_id)
            detached = bool(claim_token.get())
            now = dt.datetime.now(dt.UTC)
            lease = assistant_runs.admit(db, key, owner, now) if owner else {}
            row = db.get(AssistantConversation, key, with_for_update=True)
            if owner and (row is None or row.closed_at is not None or (row.surface == "ambient") != (screen is not None)):
                raise HTTPException(409, "The conversation does not match this entry point.")
            reply = None
            if reply_to:
                from app.models.assistant import AssistantNotification
                from app.services.command_receipts import claim_token
                query = select(AssistantAttempt).where(
                    AssistantAttempt.conversation_id == key, AssistantAttempt.status == "completed")
                # A centre reply to an earlier question has an explicit, single-use
                # binding installed under the inbox lock at command acceptance.
                if claim_token.get() and db.scalar(select(AssistantNotification.id).where(
                        AssistantNotification.run_id == run_id, AssistantNotification.previous_run_id == reply_to)):
                    query = query.where(AssistantAttempt.run_id == reply_to)
                previous = db.scalar(query.order_by(AssistantAttempt.id.desc()).limit(1))
                if (not previous or previous.run_id != reply_to or not previous.acknowledged
                        or not (previous.context_inputs or {}).get("ask_user")
                        or (row.surface == "ambient" and _has_later_handoff(db, key, previous.id, now))):
                    raise HTTPException(409, "This question is no longer current. Refresh the conversation.")
                inputs = previous.context_inputs
                reply = {**inputs["question_origin"], "question": inputs["ask_user"],
                         "page": inputs.get("routing", {}).get("page")}
                if inputs.get("day_option_bindings"):
                    reply["day_option_bindings"] = inputs["day_option_bindings"]
                    reply["seen_reads"] = previous.snapshots or {}
            if capabilities:
                row.capabilities = list(dict.fromkeys([*row.capabilities, *capabilities]))
            db.add(AssistantAttempt(conversation_id=key, run_id=run_id, question=question, model=model, **lease))
            if screen is not None:
                db.flush()
                db.add(AssistantAmbientTurn(run_id=run_id, origin_id=key, screen=screen, quick_request_id=quick_request_id))
            elif not detached:
                from app.services.assistant_task_operations import suspend_creations
                suspend_creations(db, key)
            db.commit()
            return reply
    except IntegrityError:
        raise HTTPException(409, "This response attempt already exists. Please retry as a new attempt.") from None
    except SQLAlchemyError:
        raise HTTPException(503, "Your message could not be saved. Please retry.") from None


def quick_destination(request_id, message):
    from app.services.assistant_specialists import HANDOFF_DESTINATIONS

    with assistant_session(get_engine()) as db:
        quick = db.scalar(select(AssistantAttempt).where(
            AssistantAttempt.run_id == request_id, AssistantAttempt.tracking_mode == "quick",
            AssistantAttempt.status == "completed", AssistantAttempt.question == message))
        result = (quick.context_inputs or {}).get("result", {}) if quick else {}
        destination = result.get("destination", "internal")
        if not result.get("assistant") or result.get("action") or destination not in HANDOFF_DESTINATIONS:
            raise HTTPException(409, "This Quick Assistant request cannot be handed off.")
        return destination, dt.datetime.fromisoformat(result["received_at"])


TASK_DRAFT_OWNERS = {"day", "battle_plan"}


def select_owner(key, run_id, worker, destination, inputs):
    from app.services.assistant_task_operations import suspend_creations
    from app.services.command_receipts import claim_token
    detached = bool(claim_token.get())
    target = str(uuid4()) if destination == "internal" else key
    with write_session("current" if target != key else None, key, target) as db:
        origin = db.get(AssistantConversation, key, with_for_update=True)
        attempt = db.scalar(select(AssistantAttempt).where(AssistantAttempt.run_id == run_id).with_for_update())
        turn = db.get(AssistantAmbientTurn, run_id)
        now = dt.datetime.now(dt.UTC)
        if (origin.closed_at or not assistant_runs.is_live(attempt, now) or attempt.stop_requested_at
                or attempt.owner != worker or attempt.conversation_id != key or turn.destination is not None):
            raise OwnershipLost("This request no longer owns the response.")
        turn.destination = destination
        attempt.context_inputs = inputs
        if target != key:
            db.add(AssistantConversation(id=target, capabilities=origin.capabilities, created_at=now))
            db.flush()
            attempt.conversation_id = target
            attempt.tracking_mode = "confirm"
        elif destination in TASK_DRAFT_OWNERS and not detached:
            suspend_creations(db, key)
        db.commit()
    return target


def previous_screen(key):
    with assistant_session(get_engine()) as db:
        row = db.execute(select(AssistantAmbientTurn, AssistantAttempt.tracking_result, AssistantAttempt.question).join(
            AssistantAttempt, AssistantAmbientTurn.run_id == AssistantAttempt.run_id).where(
            AssistantAmbientTurn.origin_id == key, command_context.visible(AssistantAttempt.run_id), AssistantAttempt.acknowledged.is_(True),
            AssistantAttempt.status == "completed").order_by(AssistantAttempt.id.desc()).limit(1)).first()
        if row and row[0].destination not in ("internal", "navigation"):
            turn, receipt, question = row
            receipt = receipt or {}
            return turn.screen, question if turn.destination == "clarify" else None, {
                field: receipt[field] for field in ("review_id", "status", "action", "at") if field in receipt
            }
        return {}, None, {}


def capture(run_id, answer, reads, card, status="running", error=None, proposal=None):
    """Checkpoint accepted output and return the durable response status."""
    from app.services.assistant_task_operations import finish_source

    cards = displayed_cards(card)
    card = cards[0] if len(cards) == 1 else cards or None
    output = dict(answer=answer, snapshots=reads, displayed_plan=card, tracking_proposal=proposal, error=error)
    try:
        with write_session(conversation_of(run_id)) as db:
            query = update(AssistantAttempt).where(AssistantAttempt.run_id == run_id)
            if status in ("running", "completed"):
                query = query.where(assistant_runs.accepting_output(dt.datetime.now(dt.UTC)))
            else:
                # A rejected checkpoint may already include the next delta or a
                # reset. Cleanup must keep the last accepted output and must not
                # rewrite an attempt already settled by recovery.
                row = db.execute(select(AssistantAttempt.status, AssistantAttempt.answer, AssistantConversation.closed_at)
                                 .join(AssistantConversation, AssistantConversation.id == AssistantAttempt.conversation_id)
                                 .where(AssistantAttempt.run_id == run_id).with_for_update()).one_or_none()
                if row is None:
                    raise OwnershipLost("This request no longer owns the response.")
                if row.status != "running":
                    return row.status
                if row.closed_at is not None:
                    status, answer = "stopped", row.answer
                    output = {}
            saved = db.execute(query.values(status=status, **output).execution_options(synchronize_session=False))
            if not saved.rowcount:
                raise OwnershipLost("This request no longer owns the response.")
            if status != "running":
                finish_source(db, run_id, status)
                if record := db.info.get("analytics"):
                    record("assistant_finished", {"run_id": run_id, "answer": answer, "status": status})
            db.commit()
            return status
    except (SQLAlchemyError, TimeoutError):
        raise CaptureError("The response could not be saved. Please retry.") from None


def capture_inputs(run_id, inputs):
    try:
        with write_session() as db:
            saved = db.execute(update(AssistantAttempt).where(
                AssistantAttempt.run_id == run_id, assistant_runs.accepting_output(dt.datetime.now(dt.UTC)),
            ).values(context_inputs=inputs))
            if not saved.rowcount:
                raise OwnershipLost("This request no longer owns the response.")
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
            target = db.scalar(select(AssistantAttempt.conversation_id).where(
                AssistantAttempt.run_id == run_id).with_for_update())
            if target != key:
                turn = db.get(AssistantAmbientTurn, run_id)
                if not turn or turn.origin_id != key:
                    return None
                key = target
            if not assistant_runs.request_stop(db, key, run_id, owner, dt.datetime.now(dt.UTC)):
                from app.services.assistant_task_operations import finish_source
                finish_source(db, run_id, "stopped")
            db.commit()
            return key
    except SQLAlchemyError:
        raise HTTPException(503, "The stopped status could not be saved. Please retry.") from None


def close(key):
    from app.services.command_receipts import protected
    try:
        with write_session(key) as db:
            conversation = db.get(AssistantConversation, key, with_for_update=True)
            stopping = _close(db, conversation) if conversation is not None and not protected(db, key) else []
            db.commit()
            return stopping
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
