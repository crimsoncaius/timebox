"""Interpret without mutation; admit quick commands through the ordinary journal."""
import asyncio
import datetime as dt
from typing import Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from opentelemetry import trace
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.ai import providers
from app.ai.chat import chat_model_ids
from app.core.config import get_settings
from app.db.activity_admission import admission
from app.db.session import get_engine
from app.models.activity import ActivityOperation, ActivityState
from app.models.assistant import AssistantAttempt, AssistantConversation, AssistantTrackingReview
from app.models.assistant_domain import AssistantDomainProposal
from app.models.task_type import TaskType
from app.schemas.time_block import ActualBlockRead, LinkedTaskRead
from app.services import (
    activity_service,
    assistant_domain_reads,
    assistant_habit_decisions,
    quick_tracking_fast,
)
from app.services import assistant_domain_proposals as domain
from app.services import quick_tracking_interpretation as language
from app.services.activity_reconciliation import instant
from app.services.assistant_db import assistant_session
from app.services.assistant_limits import TASK_ADMISSION_SECONDS
from app.services.assistant_specialists import HANDOFF_DESTINATIONS
from app.services.change_history import assistant_group
from app.services.quick_tracking_selection import block_name, linked_task, task_title
from app.services.recurrence import habits as habit_service

tracer = trace.get_tracer(__name__)


def retry_window_seconds():
    return get_settings().quick_tracking_retry_window_minutes * 60


class CurrentActivity(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task_type_id: int
    name: str | None = Field(default=None, max_length=500)


class QuickOwnerHint(BaseModel):
    """An untrusted routing suggestion. Contains no tool arguments or save permissions."""
    model_config = ConfigDict(extra="forbid", strict=True)
    choice: str | None = Field(default=None, max_length=32)
    confidence: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    reason: Literal["unsupported", "unavailable", "invalid", "error", "timeout", "busy"] | None = None
    elapsed_ms: int = Field(ge=0, le=60000)
    # Keep stored requests from older apps byte-for-byte compatible on replay.
    model_was_warm: bool | None = Field(default=None, exclude_if=lambda v: v is None)
    model_init_ms: int | None = Field(default=None, ge=0, le=60000, exclude_if=lambda v: v is None)
    inference_ms: int | None = Field(default=None, ge=0, le=60000, exclude_if=lambda v: v is None)


class QuickRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    background_v1: bool = Field(default=False, exclude=True)
    retry_revision: int | None = Field(default=None, ge=1, exclude=True)
    request_id: UUID
    message: str = Field(min_length=1, max_length=4000)
    source: Literal["tile", "assistant", "app"]
    current: CurrentActivity | None = None
    reference_at: AwareDatetime | None = None
    attempt_id: UUID | None = None
    device_id: UUID | None = None
    allow_assistant: bool = Field(default=False, exclude_if=lambda value: not value)
    ambient_v1: bool = Field(default=False, exclude_if=lambda value: not value)
    quick_owner_v1: QuickOwnerHint | None = Field(default=None, exclude_if=lambda v: v is None)
    quick_habits_v1: bool = Field(default=False, exclude_if=lambda value: not value)


def _observe_task(task):
    if not task.cancelled():
        task.exception()


def _habit_noop_message(result: assistant_habit_decisions.HabitTickDecision) -> str:
    day_label = domain.date_label(dt.date.fromisoformat(result.date))
    if result.reason == "already_met":
        return f"{result.label} is already Met on {day_label}."
    if result.reason == "not_ticked":
        return f"{result.label} is not ticked on {day_label}."
    return f"{result.label} has no recordable Habit Period on {day_label}."


def _habit_saved_message(change: dict) -> str:
    label = change["label"]
    quota = "count" in change["after"]
    if change["action"] == "tick":
        return f"Added 1 {label} session for today." if quota else f"Ticked {label} for today."
    return f"Removed 1 {label} session for today." if quota else f"Unticked {label} for today."


async def _decide_quick_habit(message: str, reference: dt.datetime) -> assistant_habit_decisions.HabitTickDecision | None:
    try:
        weeks = await asyncio.to_thread(
            assistant_domain_reads.preread_habits, reference, None, timeout=TASK_ADMISSION_SECONDS,
        )
    except (TimeoutError, ValueError, SQLAlchemyError):
        return None
    if not weeks:
        return None
    return await assistant_habit_decisions.decide_habit_tick(
        message, weeks, {"page": "quick"}, surface="quick", quick_today_only=True,
    )


async def _interpret_ambient(state, message, reference, *, quick_habits: bool = False, request_id=None, phone=None):
    from app.services import assistant_ambient

    specialist = None

    def start_specialist():
        nonlocal specialist
        if specialist is None:
            specialist = asyncio.create_task(language.interpret_specialist(state, message, reference))
        return specialist

    async def finish_tracking():
        # Wait for routing before starting the SubQ type call. The agent may already be running.
        agent = start_specialist()
        classifier = asyncio.create_task(language.classify_task_type(state, message))
        try:
            decision, usage, validation = await agent
            if decision.action == "track":
                path = await classifier
                validation["task_type_source"] = "subq" if path is not None else "specialist"
                if path is not None:
                    decision = language.Decision(action="track", task_type=path)
            return decision, usage, validation
        finally:
            classifier.cancel()
            classifier.add_done_callback(_observe_task)

    try:
        current = state["blocks"][0] if state["blocks"] else None
        destination = await assistant_ambient.decide_quick(message, current, request_id, start_specialist, phone)
        if destination == "habits" and quick_habits and providers.decisions_ready():
            habit_decision = await _decide_quick_habit(message, reference)
            if habit_decision is not None:
                if habit_decision.status in {"propose", "noop"}:
                    return language.Decision(action=None), {}, {
                        "choice": "habit_quick",
                        "habit_decision": habit_decision,
                    }
                if habit_decision.status == "track":
                    return await finish_tracking()
            return language.Decision(action=None), {}, {"choice": "habits"}
        if destination not in HANDOFF_DESTINATIONS and destination != "clarify":
            return await finish_tracking()
        return language.Decision(action=None), {}, {"choice": destination}
    finally:
        if specialist is not None:
            specialist.cancel()
            specialist.add_done_callback(_observe_task)


async def interpret(body: QuickRequest):
    with tracer.start_as_current_span("quick_tracking.interpret", attributes={
        "openinference.span.kind": "CHAIN",
        "input.value": body.message,
        "quick_tracking.source": body.source,
        "quick_tracking.request_id": str(body.request_id),
    }) as span:
        result = await _interpret(body)
        span.set_attribute("output.value", result["action"] or result["message"])
        return result


async def _interpret(body: QuickRequest):
    received = dt.datetime.now(dt.UTC)
    reference = body.reference_at or received
    if reference > received + dt.timedelta(seconds=5):
        raise HTTPException(409, "The command time is ahead of the server. Check your device’s time and send a new command.")
    if reference < received - dt.timedelta(seconds=retry_window_seconds()):
        raise HTTPException(409, "This command has expired. Check Day before entering the activity again.")
    request = body.model_dump(mode="json")
    with assistant_session(get_engine()) as db:
        existing = db.scalar(select(AssistantAttempt).where(AssistantAttempt.run_id == str(body.request_id)))
        if existing:
            if existing.tracking_mode != "quick" or existing.context_inputs["request"] != request:
                raise HTTPException(409, "Request ID already used.")
            return {**existing.context_inputs["result"], "retry_window_seconds": retry_window_seconds()}
        activity = db.get(ActivityState, 1)
        from app.services.assistant_permissions import grant
        allowed = grant(db)
        timezone = (activity.reporting_timezone if activity else None) or get_settings().app_timezone
        types = dict(db.execute(select(TaskType.id, TaskType.name).where(TaskType.is_merged.is_(False))).tuples().all())
    zone = ZoneInfo(timezone)
    if reference.astimezone(zone).date() != received.astimezone(zone).date():
        raise HTTPException(409, "This command is from an earlier day. Correct the activity in Day.")
    current = None
    if body.current:
        if body.current.task_type_id not in types:
            raise HTTPException(409, "Task Types changed. Refresh Activity Tracking and retry.")
        current = {"task_type": types[body.current.task_type_id], "block_name": body.current.name, "end": None}
    state = {"timezone": timezone, "task_types": list(types.values()),
             "blocks": [current] if current else [],
             "allow_assistant": body.allow_assistant}
    interpretation = await quick_tracking_fast.interpret(
        state, body.message, reference, body.quick_owner_v1, body.request_id,
    )
    if interpretation is None:
        interpretation = await _interpret_ambient(
            state, body.message, reference, quick_habits=body.quick_habits_v1, request_id=body.request_id,
            phone=body.quick_owner_v1,
        )
    decision, usage, validation = interpretation
    choice = validation.get("choice")
    habit_decision = validation.pop("habit_decision", None)
    if habit_decision is not None:
        validation["habit_outcome"] = habit_decision.as_outcome()
    assistant = choice in HANDOFF_DESTINATIONS and (body.ambient_v1 or body.allow_assistant)
    task_type_id = next((i for i, name in types.items() if name == decision.task_type), None)
    end = validation.get("effective_end")
    result = {"request_id": str(body.request_id), "question": body.message, "source": body.source,
              "action": decision.action, "task_type_id": task_type_id,
              "effective_at": validation.get("effective_at"), "received_at": reference.isoformat(),
              "effective_end": end, "retry_window_seconds": retry_window_seconds(),
              "block_name": block_name(body.message, decision.task_type) if decision.action == "track" else None,
              "timezone": timezone, "timing": validation.get("timing"),
              "message": validation.get("rejection") or ("Ready to record." if decision.action else "No tracking change requested." if validation.get("choice") == "no_change" else "Please describe one activity to track."),
              "usage": usage}
    if choice == "habit_quick" and habit_decision is not None:
        return await asyncio.to_thread(
            _save_quick_habit, body, request, result, validation, habit_decision, reference, received, allowed,
        )
    if assistant:
        result.update(action=None, task_type_id=None, effective_at=None, effective_end=None,
                      block_name=None, assistant=True, message="Continue in Assistant.")
        if body.ambient_v1:
            result["destination"] = choice
    elif choice == "clarify":
        result.update(clarification=True, message=validation.get("question") or "What would you like Timebox to do?")
    # The queue scanner can be claiming other work while this result is
    # saved. Share writer admission, including on single-connection SQLite.
    with (
        admission(get_engine(), timeout=TASK_ADMISSION_SECONDS) as connection,
        assistant_session(connection) as db,
    ):
        activity_service._lock(db)
        existing = db.scalar(select(AssistantAttempt).where(AssistantAttempt.run_id == str(body.request_id)))
        if existing:
            if existing.tracking_mode != "quick" or existing.context_inputs["request"] != request:
                raise HTTPException(409, "Request ID already used.")
            return {**existing.context_inputs["result"], "retry_window_seconds": retry_window_seconds()}
        from app.services.command_receipts import require_claim
        require_claim(db, str(body.request_id))
        from app.services.assistant_permissions import allows
        category = "recording" if end else "tracking"
        if result["action"] in ("track", "stop") and (
                category not in allowed or not allows(db, str(body.request_id), category)):
            result.update(action=None, task_type_id=None, effective_at=None, effective_end=None,
                          block_name=None, message="Review this tracking change in Assistant.")
            if body.ambient_v1 or body.allow_assistant:
                result.update(assistant=True, destination="internal")
                validation["choice"] = "internal"
        task = linked_task(db, body.message, task_type_id, instant(end) if end else None) if result["action"] == "track" else None
        if result["action"] == "track" and task is None and task_title(body.message, explicit=True):
            result.update(action=None, task_type_id=None, effective_at=None, effective_end=None, block_name=None,
                          clarification=True, message="Which saved Task should I link to this activity?")
            validation["choice"] = "clarify"
        result.update(task_id=task.id if task else None, task=LinkedTaskRead.model_validate(task).model_dump(mode="json") if task else None)
        conversation = str(uuid4())
        db.add(AssistantConversation(id=conversation, capabilities=["quick_tracking_v1"], closed_at=received))
        db.flush()
        db.add(AssistantAttempt(run_id=str(body.request_id), conversation_id=conversation, question=body.message,
            model=validation.get("interpreter") or chat_model_ids()[0], status="completed", tracking_mode="quick",
            context_inputs={"request": request, "result": result, "validation": validation}))
        db.commit()
    return result


def _save_quick_habit(
    body: QuickRequest,
    request: dict,
    result: dict,
    validation: dict,
    habit_decision: assistant_habit_decisions.HabitTickDecision,
    reference: dt.datetime,
    received: dt.datetime,
    allowed: set[str],
) -> dict:
    """Persist and apply a single-habit today-only Quick Access tick atomically with Undo metadata (ADR 0039)."""
    with (
        admission(get_engine(), exclusive=True, timeout=TASK_ADMISSION_SECONDS) as connection,
        assistant_session(connection, autoflush=False) as outer,
    ):
        existing = outer.scalar(select(AssistantAttempt).where(AssistantAttempt.run_id == str(body.request_id)))
        if existing:
            if existing.tracking_mode != "quick" or existing.context_inputs["request"] != request:
                raise HTTPException(409, "Request ID already used.")
            return {**existing.context_inputs["result"], "retry_window_seconds": retry_window_seconds()}

        from app.services.assistant_permissions import allows
        from app.services.command_receipts import require_claim
        require_claim(outer, str(body.request_id))
        permitted = "habits" in allowed and allows(outer, str(body.request_id), "habits")
        conversation = str(uuid4())
        outer.add(AssistantConversation(id=conversation, capabilities=["quick_tracking_v1"], closed_at=received))
        outer.flush()
        attempt = AssistantAttempt(
            run_id=str(body.request_id),
            conversation_id=conversation,
            question=body.message,
            model=chat_model_ids()[0],
            status="completed",
            tracking_mode="quick",
            context_inputs={},
        )
        outer.add(attempt)
        outer.flush()

        if habit_decision.status == "noop":
            habit_result = {
                "status": "noop",
                "label": habit_decision.label,
                "date": habit_decision.date,
                "action": habit_decision.action,
                "undo_available": False,
            }
            result.update(action=None, message=_habit_noop_message(habit_decision), habit_result=habit_result, task_id=None, task=None)
            attempt.context_inputs = {"request": request, "result": result, "validation": validation}
            outer.commit()
            return result

        if not permitted:
            result.update(action=None, task_id=None, task=None, message="Review this habit update in Assistant.")
            if body.ambient_v1 or body.allow_assistant:
                validation["choice"] = "habits"
                result.update(assistant=True, destination="habits")
            attempt.context_inputs = {"request": request, "result": result, "validation": validation}
            outer.commit()
            return result

        args = domain.ProposeHabitTicksArgs(changes=[{
            "template_id": habit_decision.template_id,
            "item_id": habit_decision.item_id,
            "date": {"kind": "absolute", "date": habit_decision.date},
            "action": habit_decision.action,
            "count": habit_decision.count or 1,
        }])
        proposal_id = str(uuid4())
        try:
            with Session(
                bind=outer.connection(),
                join_transaction_mode="create_savepoint",
                autoflush=False,
                expire_on_commit=False,
            ) as db:
                review, guards = domain.propose_habit_ticks(db, args, reference, received)
                proposal = AssistantDomainProposal(
                    id=proposal_id,
                    conversation_id=conversation,
                    run_id=str(body.request_id),
                    kind="habit_ticks",
                    applier="server",
                    status="applied",
                    review=review,
                    guards=guards,
                    created_at=received,
                    expires_at=received + dt.timedelta(seconds=retry_window_seconds()),
                    decided_at=received,
                )
                db.add(proposal)
                db.flush()
                with assistant_group(db):
                    applied = domain.apply_habit_ticks(db, proposal, received)
                proposal.receipt = {"outcome": "applied", "committed_at": received.isoformat(), **applied}
                db.commit()
        except (ValueError, domain.Stale) as error:
            habit_result = {
                "status": "noop",
                "label": habit_decision.label,
                "date": habit_decision.date,
                "action": habit_decision.action,
                "undo_available": False,
            }
            result.update(action=None, message=str(error), habit_result=habit_result, task_id=None, task=None)
            attempt.context_inputs = {"request": request, "result": result, "validation": validation}
            outer.commit()
            return result

        change = review["changes"][0]
        message = _habit_saved_message(change)
        habit_result = {
            "status": "recorded",
            "proposal_id": proposal_id,
            "label": change["label"],
            "date": change["date"],
            "action": change["action"],
            "summary": change["summary"],
            "undo_available": True,
        }
        result.update(action="habit_tick", message=message, habit_result=habit_result, task_id=None, task=None)
        attempt.tracking_result = habit_result
        attempt.context_inputs = {"request": request, "result": result, "validation": validation}
        outer.commit()
        return result


def undo_habit(request_id: str, *, conversation=False) -> dict:
    """Reverse a today-only Quick Access habit tick if it still matches current state (ADR 0039)."""
    now = dt.datetime.now(dt.UTC)
    with (
        admission(get_engine(), exclusive=True, timeout=TASK_ADMISSION_SECONDS) as connection,
        assistant_session(connection, autoflush=False) as outer,
    ):
        attempt = outer.scalar(select(AssistantAttempt).where(
            AssistantAttempt.run_id == request_id,
            (AssistantAttempt.tracking_mode != "quick" if conversation else AssistantAttempt.tracking_mode == "quick"),
        ))
        proposal = outer.scalar(select(AssistantDomainProposal).where(
            AssistantDomainProposal.run_id == request_id,
            AssistantDomainProposal.kind == "habit_ticks",
        ))
        if attempt is None or proposal is None or (conversation and (attempt.tracking_result or {}).get("action") != "habit"):
            raise HTTPException(404, "Quick Habit tick not found.")
        if proposal.status == "undone" or (attempt.tracking_result or {}).get("status") == "undone":
            return {"status": "undone", "message": "Habit tick undone."}
        if proposal.status != "applied" or len(proposal.review.get("changes", [])) != 1:
            raise HTTPException(409, "This Habit tick can no longer be undone.")

        change = proposal.review["changes"][0]
        template_id = change["template_id"]
        item_id = change["item_id"]
        action = change["action"]
        day = dt.date.fromisoformat(change["date"])

        with Session(
            bind=outer.connection(),
            join_transaction_mode="create_savepoint",
            autoflush=False,
            expire_on_commit=False,
        ) as db:
            settings = domain.reporting(db)
            today = domain.today_for(settings, now)
            if day != today:
                raise HTTPException(409, "This Habit tick is from an earlier day. Change it in Habits.")
            try:
                habit, title, cell = domain.habit_cell(db, settings, today, template_id, item_id, day)
            except ValueError:
                raise HTTPException(409, "This Habit changed since it was ticked. Check it in Habits.") from None

            if item_id is not None:
                if action == "tick" and cell.state != "met":
                    raise HTTPException(409, f"{title} changed since it was ticked. Check it in Habits.")
                if action == "untick" and cell.state != "open":
                    raise HTTPException(409, f"{title} changed since it was unticked. Check it in Habits.")
            elif habit.mode.value == "quota":
                expected_after = change["after"]["count"]
                if action == "tick" and cell.count < max(1, expected_after):
                    raise HTTPException(409, f"{title} changed since it was ticked. Check it in Habits.")
                if action == "untick" and cell.count != expected_after:
                    raise HTTPException(409, f"{title} changed since it was unticked. Check it in Habits.")
            else:
                if action == "tick" and cell.state != "met":
                    raise HTTPException(409, f"{title} changed since it was ticked. Check it in Habits.")
                if action == "untick" and cell.state != "open":
                    raise HTTPException(409, f"{title} changed since it was unticked. Check it in Habits.")

            with assistant_group(db):
                if item_id is not None:
                    habit_service.set_item_checked(db, template_id, item_id, day, action == "untick", settings, today=today)
                elif action == "tick":
                    habit_service.untick(db, template_id, day, settings, today=today, match_daily_tracker=True)
                else:
                    habit_service.tick(db, template_id, day, settings, today=today, now=now)
            db.commit()

        proposal.status = "undone"
        proposal.decided_at = now
        attempt.tracking_result = {
            **(attempt.tracking_result or {}),
            "status": "undone",
            "undo_available": False,
            "undone_at": now.isoformat(),
        }
        outer.commit()
        return {"status": "undone", "message": "Habit tick undone."}


def validate(db, body, timezone):
    attempt = db.scalar(select(AssistantAttempt).where(AssistantAttempt.run_id == str(body.quick_tracking_id)))
    if not attempt or attempt.tracking_mode != "quick" or attempt.status != "completed":
        raise ValueError("Quick tracking interpretation is unavailable. Retry the command.")
    result = attempt.context_inputs["result"]
    if str(body.operation_id) != str(body.quick_tracking_id):
        raise ValueError("Quick tracking must reuse its request ID.")
    if result["action"] not in ("track", "stop") or body.effective.at != instant(result["effective_at"]):
        raise ValueError("Quick tracking must use its interpreted effective time.")
    if timezone != result["timezone"]:
        raise ValueError("Reporting Time Zone changed. Retry the command.")
    end = instant(result["effective_end"]) if result.get("effective_end") else None
    from app.services.assistant_permissions import allows
    if not allows(db, attempt.run_id, "recording" if end else "tracking"):
        raise ValueError("Assistant settings changed. Review this tracking change in Assistant.")
    if body.effective.end != end:
        raise ValueError("Quick tracking must use its interpreted end time.")
    received = instant(result["received_at"])
    language.validate_instant(body.effective.at, received, timezone, end)
    zone = ZoneInfo(timezone)
    if (not received <= body.action_at <= received + dt.timedelta(seconds=retry_window_seconds()) or
            received.astimezone(zone).date() != body.action_at.astimezone(zone).date()):
        raise ValueError("Quick tracking must be saved within the retry window on the original Reporting Day.")
    if body.effective.mode != ("range" if body.kind in {"edit", "add"} else "instant"):
        raise ValueError("Quick tracking requires its original explicit time.")
    allowed = {"stop"} if result["action"] == "stop" else {"add"} if end else {"start", "switch", "edit"}
    if body.kind not in allowed:
        raise ValueError("Quick tracking action does not match its interpretation.")
    legacy_edit = body.kind == "edit" and "task_id" not in result
    if (body.task_type_id != result["task_type_id"] or body.name != result.get("block_name") or
            (not legacy_edit and body.task_id != result.get("task_id")) or body.clear_fields or not body.selection_snapshot or
            (body.kind != "edit" and (body.note is not None or body.planned_block_id is not None))):
        raise ValueError("Quick tracking selection does not match its interpretation.")
    if body.kind == "edit" and result["timing"] != "extract":
        raise ValueError("Start correction requires explicit timing.")
    return attempt


def receipt(db, body, before, after, attempt):
    """Called before the journal transaction commits, including stopped/removed ranges."""
    result = attempt.context_inputs["result"]
    source = str(body.operation_id)
    old = before.current
    if body.kind == "stop":
        old = next((r for r in before.records if instant(r.start_at) < body.effective.at and (r.end_at is None or instant(r.end_at) >= body.effective.at)), None) or old
    old = old or next((r for r in before.records if instant(r.end_at or before.server_at) > body.effective.at), None)
    if body.kind == "stop" and old:
        source = before.provenance.get(old.id, f"baseline:{old.id}")
    if body.kind == "edit":
        source = body.target_source
    record = next((r for r in after.records if after.provenance.get(r.id) == source), None)
    if record is None and body.kind != "stop":
        # A newer device operation can supersede this one before its first delivery.
        # Preserve this operation's admitted selection, never another activity's identity.
        part = db.get(ActivityOperation, str(body.operation_id)).intent["ranges"][-1]
        data = part["data"]
        record = ActualBlockRead.model_validate({**data, "start_at": part["start"], "end_at": part["end"],
            "task_type": db.get(TaskType, data["task_type_id"]), "task": result.get("task")})
    record = record or old
    if record is None:
        raise ValueError("No affected activity could be found.")
    saved = record.model_dump(mode="json")
    saved.pop("note", None)
    db.add(AssistantTrackingReview(run_id=attempt.run_id, operation_id=str(body.operation_id), receipt={
        "action": "correct_start" if body.kind == "edit" else body.kind, "question": attempt.question,
        "conversation_id": attempt.conversation_id, "source": result["source"],
        "recorded_at": dt.datetime.now(dt.UTC).isoformat(), "record_source": source,
        "record": saved, "timezone": after.reporting_timezone, "effective_at": result["effective_at"],
    }))
    attempt.tracking_result = {"status": "recorded", "operation_id": str(body.operation_id)}
