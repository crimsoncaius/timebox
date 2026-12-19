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

from app.db.session import get_engine
from app.models.activity import ActivityOperation, ActivityState
from app.models.assistant import AssistantAttempt, AssistantConversation, AssistantTrackingReview
from app.models.task_type import TaskType
from app.schemas.time_block import ActualBlockRead, LinkedTaskRead
from app.services import activity_service
from app.services import quick_tracking_interpretation as language
from app.services.activity_reconciliation import instant
from app.services.assistant_db import assistant_session
from app.services.assistant_specialists import HANDOFF_DESTINATIONS
from app.services.device_inference import assistant_settings as get_settings
from app.services.quick_tracking_selection import block_name, linked_task, task_title

tracer = trace.get_tracer(__name__)


def retry_window_seconds():
    return get_settings().quick_tracking_retry_window_minutes * 60


class CurrentActivity(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task_type_id: int
    name: str | None = Field(default=None, max_length=500)


class QuickRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    message: str = Field(min_length=1, max_length=4000)
    source: Literal["tile", "assistant", "app"]
    current: CurrentActivity | None = None
    reference_at: AwareDatetime | None = None
    attempt_id: UUID | None = None
    device_id: UUID | None = None
    allow_assistant: bool = Field(default=False, exclude_if=lambda value: not value)
    ambient_v1: bool = Field(default=False, exclude_if=lambda value: not value)


def _observe_specialist(task):
    if not task.cancelled():
        task.exception()


async def _interpret_ambient(state, message, reference):
    from app.services import assistant_ambient

    specialist = asyncio.create_task(language.interpret_specialist(state, message, reference))
    try:
        destination = await assistant_ambient.decide_quick(message)
        if destination not in HANDOFF_DESTINATIONS and destination != "clarify":
            return await specialist
        return language.Decision(action=None), {}, {"choice": destination}
    finally:
        specialist.cancel()
        specialist.add_done_callback(_observe_specialist)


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
    if not received - dt.timedelta(seconds=retry_window_seconds()) <= reference <= received + dt.timedelta(seconds=5):
        raise HTTPException(409, "This command is too old to retry. Correct the activity in Day.")
    request = body.model_dump(mode="json")
    with assistant_session(get_engine()) as db:
        existing = db.scalar(select(AssistantAttempt).where(AssistantAttempt.run_id == str(body.request_id)))
        if existing:
            if existing.tracking_mode != "quick" or existing.context_inputs["request"] != request:
                raise HTTPException(409, "Request ID already used.")
            return {**existing.context_inputs["result"], "retry_window_seconds": retry_window_seconds()}
        if body.ambient_v1:
            activity = db.get(ActivityState, 1)
            timezone = (activity.reporting_timezone if activity else None) or get_settings().app_timezone
            types = dict(db.execute(select(TaskType.id, TaskType.name).where(TaskType.is_merged.is_(False))).tuples().all())
            recent = {}
        else:
            snapshot = activity_service.read(db, get_settings().app_timezone)
            timezone = snapshot.reporting_timezone
            types = {t.id: t.name for t in snapshot.task_types}
            recent = dict.fromkeys(row.task_type.name for row in sorted(snapshot.records, key=lambda row: row.start_at, reverse=True))
    zone = ZoneInfo(timezone)
    if reference.astimezone(zone).date() != received.astimezone(zone).date():
        raise HTTPException(409, "This command is from an earlier day. Correct the activity in Day.")
    current = None
    if body.current:
        if body.current.task_type_id not in types:
            raise HTTPException(409, "Task Types changed. Refresh Activity Tracking and retry.")
        current = {"task_type": types[body.current.task_type_id], "block_name": body.current.name, "end": None}
    state = {"timezone": timezone, "task_types": list(types.values()),
             "recent_types": list(recent), "blocks": [current] if current else [],
             "allow_assistant": body.allow_assistant}
    settings = get_settings()
    workflow = language.interpret_workflow
    if body.ambient_v1:
        workflow = _interpret_ambient
    elif settings.local_chatgpt:
        # One validated tool call replaces the separate provider-specific decision endpoints.
        workflow = language.interpret_specialist
    decision, usage, validation = await workflow(state, body.message, reference)
    choice = validation.get("choice")
    if not body.ambient_v1 and settings.local_chatgpt and choice == "internal":
        choice = validation["choice"] = "assistant"
    assistant = (body.ambient_v1 and choice in HANDOFF_DESTINATIONS) or (body.allow_assistant and choice == "assistant")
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
    if assistant:
        result.update(action=None, task_type_id=None, effective_at=None, effective_end=None,
                      block_name=None, assistant=True, message="Continue in Assistant.")
        if body.ambient_v1:
            result["destination"] = choice
    elif choice == "clarify":
        result.update(clarification=True, message=validation.get("question") or "What would you like Timebox to do?")
    with assistant_session(get_engine()) as db:
        activity_service._lock(db)
        existing = db.scalar(select(AssistantAttempt).where(AssistantAttempt.run_id == str(body.request_id)))
        if existing:
            if existing.tracking_mode != "quick" or existing.context_inputs["request"] != request:
                raise HTTPException(409, "Request ID already used.")
            return {**existing.context_inputs["result"], "retry_window_seconds": retry_window_seconds()}
        task = linked_task(db, body.message, task_type_id, instant(end) if end else None) if result["action"] == "track" else None
        if body.ambient_v1 and result["action"] == "track" and task is None and task_title(body.message, explicit=True):
            result.update(action=None, task_type_id=None, effective_at=None, effective_end=None, block_name=None,
                          clarification=True, message="Which saved Task should I link to this activity?")
            validation["choice"] = "clarify"
        result.update(task_id=task.id if task else None, task=LinkedTaskRead.model_validate(task).model_dump(mode="json") if task else None)
        conversation = str(uuid4())
        db.add(AssistantConversation(id=conversation, capabilities=["quick_tracking_v1"], closed_at=received))
        db.flush()
        if settings.local_chatgpt:
            from app.services.assistant_model import chat_model_ids
            model = chat_model_ids()[0]
        elif settings.openai_api_key:
            model = settings.openai_assistant_model
        else:
            model = settings.assistant_chat_model if body.ambient_v1 else settings.quick_tracking_decision_model
        db.add(AssistantAttempt(run_id=str(body.request_id), conversation_id=conversation, question=body.message,
            model=model, status="completed", tracking_mode="quick",
            context_inputs={"request": request, "result": result, "validation": validation}))
        db.commit()
    return result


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
