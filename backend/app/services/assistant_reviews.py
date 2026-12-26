"""Online Assistant tracking uses the canonical activity journal and atomic receipts.

Review acknowledges an executed command, not future edits to its Actual Block.
Corrections from Review use the same journal and acknowledge the saved revision atomically.
"""
import datetime as dt
import hashlib
import json
from contextlib import nullcontext
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.db.activity_admission import admission
from app.db.session import get_engine
from app.models.activity import ActivityOperation, ActivityState
from app.models.assistant import (
    AssistantAttempt,
    AssistantConversation,
    AssistantTaskProposal,
    AssistantTrackingReview,
)
from app.models.assistant_change import AssistantChange
from app.models.assistant_domain import AssistantDomainProposal
from app.models.task_type import TaskType
from app.models.time_block import TimeBlock
from app.schemas.activity import ActivityCommand
from app.schemas.time_block import ActualBlockRead
from app.services import activity_service, actual_block_service
from app.services.activity_reconciliation import ASSISTANT_ONLINE_DEVICE
from app.services.assistant_db import assistant_session
from app.services.assistant_limits import TASK_ADMISSION_SECONDS
from app.services.change_history import capture


def block_target(block, lane, start, end, timezone):
    """Public display coordinates in the reporting zone, independent of private Undo state."""
    zone = ZoneInfo(timezone)
    local = instant(start).astimezone(zone)
    until = instant(end).astimezone(zone) if end else None
    return {
        "id": block.id,
        "lane": lane,
        "name": block.name or (block.task.title if block.task else block.task_type.name),
        "date": local.date().isoformat(),
        "start_minute": local.hour * 60 + local.minute,
        "end_minute": None if not until else (1440 if until.date() != local.date() else until.hour * 60 + until.minute),
    }


def instant(value):
    if isinstance(value, str):
        value = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    return value.replace(tzinfo=dt.UTC) if value.tzinfo is None else value.astimezone(dt.UTC)


def configure(run_id, mode):
    with assistant_session(get_engine()) as db:
        row = db.scalar(select(AssistantAttempt).where(AssistantAttempt.run_id == run_id))
        row.tracking_mode = mode
        db.commit()


def activity_cursor() -> int:
    with admission(get_engine(), timeout=TASK_ADMISSION_SECONDS) as bind, assistant_session(bind) as db:
        return db.scalar(select(ActivityState.cursor).where(ActivityState.id == 1)) or 0


def _record(db, state, row):
    source = row.receipt["record_source"]
    provenance = (state.reconciliation or {}).get("provenance", {})
    ids = [int(key) for key, value in provenance.items() if value == source]
    records = list(db.scalars(select(TimeBlock).where(TimeBlock.id.in_(ids)))) if ids else list(db.scalars(
        select(TimeBlock).where(TimeBlock.activity_source == source)))
    # A later reconciliation may split or delete the record. Never edit a guessed fragment.
    return records[0] if len(records) == 1 else None


def _view(db, state, row):
    block = _record(db, state, row)
    current = ActualBlockRead.model_validate(block).model_dump(mode="json") if block else None
    if current:
        current.pop("note", None)
    operation = db.get(ActivityOperation, row.operation_id)
    outcome = operation.outcome if operation else "unavailable"
    revision = hashlib.sha256(json.dumps([current, outcome], sort_keys=True).encode()).hexdigest()
    correction_available = block is not None
    if row.receipt["action"] == "stop":
        original_end = row.receipt["record"].get("end_at")
        effective = row.receipt.get("effective_at") or original_end
        correction_available = bool(block and block.end_at and original_end and effective and instant(original_end) == instant(effective))
    return {"id": row.id, "run_id": row.run_id, "receipt": row.receipt, "record": current,
            "correction_available": correction_available,
            "outcome": outcome, "revision": revision, "reviewed": row.reviewed_at is not None,
            "changed_since_review": row.reviewed_revision is not None and row.reviewed_revision != revision,
            "reviewed_at": row.reviewed_at}


def _command(db, state, *, kind, operation_id, at, target=None, end=None, **fields):
    now = dt.datetime.now(dt.UTC)
    device = ASSISTANT_ONLINE_DEVICE
    sequence = (db.scalar(select(func.max(ActivityOperation.sequence)).where(ActivityOperation.device_id == device)) or 0) + 1
    return ActivityCommand(operation_id=operation_id, device_id=device, sequence=sequence, action_at=now,
        calibration={"server_at": now, "offset_ms": 0}, base_cursor=state.cursor, kind=kind,
        target_id=target.id if target else None, effective={"mode": "range" if end else "instant", "at": at, "end": end}, **fields)


def _check_live_tracking(db, attempt, proposal, state, expected_cursor, *, day=False):
    conversation = db.get(AssistantConversation, attempt.conversation_id)
    if attempt.stop_requested_at is not None or conversation.closed_at is not None:
        raise ValueError("The tracking request was stopped.")
    if any(db.scalar(select(model.id).where(model.run_id == attempt.run_id).limit(1)) is not None
           for model in (AssistantTaskProposal, AssistantChange, AssistantDomainProposal)):
        raise ValueError("Review all proposed changes before applying any of them.")
    if (proposal.get("at") is not None and not day) or proposal.get("task") or proposal.get("planned_block"):
        raise ValueError("Tracking at a stated time or linking work needs confirmation.")
    if activity_service.timeline_cursor(db, state.cursor) != activity_service.timeline_cursor(db, expected_cursor):
        raise ValueError("Activity changed while the request was running. Review the current activity and try again.")
    if proposal["action"] == "track":
        choices = proposal["task_types"]
        if len(choices) != 1:
            raise ValueError("Choose a single Task Type before tracking.")
        selected = choices[0]
        task_type = db.get(TaskType, selected["id"])
        if task_type is None or task_type.is_merged or task_type.name != selected["path"]:
            raise ValueError("The selected Task Type changed. Choose it again before tracking.")


def execute_run(run_id: str, *, expected_cursor: int | None = None, day=False, protocol=None):
    """Only explicitly opted-in, completed Tracking Proposals can execute here."""
    guarded = expected_cursor is not None
    engine = get_engine()
    boundary = admission(engine, exclusive=True, timeout=TASK_ADMISSION_SECONDS) if guarded else nullcontext(engine)
    with boundary as bind, assistant_session(bind) as db:
        try:
            from app.services.command_receipts import require_claim
            require_claim(db, run_id)
            state = activity_service._lock(db)
            attempt = db.scalar(select(AssistantAttempt).where(AssistantAttempt.run_id == run_id))
            if not attempt or attempt.tracking_mode != "review_later" or attempt.status != "completed":
                raise ValueError("Tracking was not authorized for this completed response.")
            if attempt.tracking_result:
                return attempt.tracking_result
            proposal = attempt.tracking_proposal
            if not proposal:
                raise ValueError("No tracking action was proposed.")
            from app.services import assistant_permissions
            if not assistant_permissions.allows(db, run_id, "tracking"):
                # Keep the proposal actionable if another device tightened policy.
                attempt.tracking_mode = "confirm"
                db.commit()
                return {"status": "review"}
            if proposal["action"] not in ("track", "stop"):
                # Schema 2 past changes always need confirmation; Review later records live tracking only.
                raise ValueError("Changes to recorded time need confirmation. Send it again without Review later.")
            if instant(proposal["expires_at"]) < dt.datetime.now(dt.UTC):
                raise ValueError("The tracking request expired. Send a new command.")
            if guarded:
                if day:
                    from app.services.assistant_task_operations import gate
                    gate(db, protocol, write=True)
                _check_live_tracking(db, attempt, proposal, state, expected_cursor, day=day)
            snapshot = activity_service._snapshot(db, state, get_settings().app_timezone)
            current = db.get(TimeBlock, snapshot.current.id) if snapshot.current else None
            stop = proposal["action"] == "stop"
            if stop and current is None:
                raise ValueError("Nothing was running, so nothing was stopped.")
            kind = "stop" if stop else "switch" if current else "start"
            selected = None if stop else next(iter(proposal["task_types"]), None)
            if not stop and not selected:
                raise ValueError("No existing Task Type matched. Use normal confirmation to choose one.")
            at = instant(proposal["at"] or proposal["proposed_at"])
            if guarded:
                if (current and at <= instant(current.start_at)) or any(
                    record.end_at and at < instant(record.end_at) for record in snapshot.records
                ):
                    raise ValueError("This tracking command would overwrite recorded time. Review the current activity first.")
                if current and current.task_id is not None:
                    actual_block_service.validate_item(db, current.task_type_id, current.task_id)
            command = _command(db, state, kind=kind, operation_id=proposal["proposal_id"],
                at=at, target=current,
                task_type_id=selected["id"] if selected else None, name=proposal.get("block_name"), selection_snapshot=True,
                task_id=(proposal.get("task") or {}).get("id"), planned_block_id=(proposal.get("planned_block") or {}).get("id"))
            old_source = snapshot.provenance.get(current.id, f"baseline:{current.id}") if current else None
            capture(db, "assistant")
            db.info["tracking_capture"] = proposal
            after = activity_service.execute(db, command, get_settings().app_timezone, commit=False)
            if after.acknowledgement.outcome != "applied":
                raise ValueError("Tracking changed before this command could apply. Review the current activity and try again.")
            if guarded:
                operation = db.get(ActivityOperation, str(command.operation_id))
                if not (operation and operation.intent and operation.intent.get("switch_undo")):
                    raise ValueError("This tracking command could not be undone. No change was saved.")
            source = old_source if stop else str(command.operation_id)
            block = next((item for item in after.records if after.provenance.get(item.id) == source), None)
            if block is None:
                raise ValueError("The recorded activity could not be identified. No change was saved.")
            saved = block.model_dump(mode="json")
            saved.pop("note", None)
            row = AssistantTrackingReview(run_id=run_id, operation_id=str(command.operation_id), receipt={
                "action": kind, "question": attempt.question, "conversation_id": attempt.conversation_id,
                "recorded_at": dt.datetime.now(dt.UTC).isoformat(), "record_source": source,
                "record": saved, "timezone": after.reporting_timezone,
            })
            db.add(row)
            db.flush()
            result = {"status": "recorded", "review_id": row.id, "action": kind,
                      "name": block.name or block.task_type.name, "at": after.acknowledgement.effective_at.isoformat()}
            if guarded:
                result["undo_available"] = True
            if day:
                result["block_targets"] = [block_target(block, "actual", block.start_at, block.end_at, after.reporting_timezone)]
                attempt.tracking_proposal = None
            attempt.tracking_result = result
            db.commit()
            return result
        except ValueError as error:
            db.rollback()
            if not guarded:
                activity_service._lock(db)
            attempt = db.scalar(select(AssistantAttempt).where(AssistantAttempt.run_id == run_id))
            if attempt and attempt.tracking_result:
                return attempt.tracking_result
            if attempt and attempt.tracking_mode == "review_later" and not attempt.tracking_result:
                if day:
                    attempt.tracking_proposal = None
                attempt.tracking_result = {"status": "not_recorded", "message": str(error)}
                db.commit()
                return attempt.tracking_result
            raise HTTPException(409, str(error)) from None


def undo_run(run_id: str, protocol=None) -> dict[str, str]:
    with assistant_session(get_engine()) as check:
        result = check.scalar(select(AssistantAttempt.tracking_result).where(AssistantAttempt.run_id == run_id))
    if (result or {}).get("action") == "habit":
        from app.services.assistant_task_operations import gate
        from app.services.quick_tracking import undo_habit
        with assistant_session(get_engine()) as check:
            gate(check, protocol, write=True)
        return undo_habit(run_id, conversation=True)
    try:
        with admission(get_engine(), exclusive=True, timeout=TASK_ADMISSION_SECONDS) as bind, assistant_session(bind) as db:
            attempt = db.scalar(select(AssistantAttempt).where(AssistantAttempt.run_id == run_id).with_for_update())
            if attempt is None:
                raise HTTPException(404, "Response not found")
            result = attempt.tracking_result or {}
            if result.get("status") == "undone":
                return result
            if result.get("status") != "recorded" or result.get("undo_available") is not True:
                raise ValueError("Undo is unavailable for this tracking request.")
            if result.get("action") == "workout":
                from app.services import workout_tools
                workout_tools.undo(db, result)
                attempt.answer = "Workout change undone."
                return finish_undo(db, attempt)
            if result.get("action") == "day":
                from app.services import assistant_day
                operation_id = assistant_day.undo(db, attempt, protocol)
                if not operation_id:
                    return finish_undo(db, attempt)
            else:
                review = db.get(AssistantTrackingReview, result["review_id"])
                operation_id = review.operation_id if review and review.run_id == run_id else None
            state = activity_service._lock(db)
            operation = db.get(ActivityOperation, operation_id) if operation_id else None
            inverse = operation.intent.get("switch_undo") if operation and operation.intent else None
            if not inverse or operation.device_id != ASSISTANT_ONLINE_DEVICE:
                raise ValueError("Undo is unavailable for this tracking request.")
            command = _command(db, state, kind="undo_switch", operation_id=uuid4(),
                at=dt.datetime.now(dt.UTC), undo_operation_id=operation.operation_id)
            capture(db, "assistant")
            after = activity_service.execute(db, command, get_settings().app_timezone, commit=False)
            if after.acknowledgement.outcome != "applied":
                raise ValueError("Undo is unavailable because the affected activity changed.")
            return finish_undo(db, attempt)
    except ValueError as error:
        raise HTTPException(409, str(error)) from None
    except IntegrityError:
        raise HTTPException(409, "Undo is unavailable because the affected activity changed.") from None


def finish_undo(db, attempt):
    result = {"status": "undone"}
    if attempt.tracking_result.get("action") == "day":
        from app.models.assistant import AssistantAmbientTurn
        turn = db.get(AssistantAmbientTurn, attempt.run_id)
        if turn:
            turn.day_undo = None
        result.update(action="day", message="Day change undone." if turn else "Change undone.")
        attempt.answer = result["message"]
    attempt.tracking_result = result
    db.commit()
    return result


def result(run_id):
    with assistant_session(get_engine()) as db:
        row = db.scalar(select(AssistantAttempt).where(AssistantAttempt.run_id == run_id))
        if not row:
            raise HTTPException(404, "Response not found")
        return row.tracking_result or {"status": "pending" if (row.status == "running" or (row.status == "completed" and row.tracking_proposal)) and row.tracking_mode == "review_later" else "not_recorded",
            "message": "No saved execution result yet. Refresh Review before issuing the same activity again."}


def listing(before=None, reviewed=False):
    with assistant_session(get_engine()) as db:
        state = activity_service._lock(db)
        query = select(AssistantTrackingReview).where(AssistantTrackingReview.reviewed_at.is_not(None) if reviewed else AssistantTrackingReview.reviewed_at.is_(None))
        if before:
            query = query.where(AssistantTrackingReview.id < before)
        rows = list(db.scalars(query.order_by(AssistantTrackingReview.id.desc()).limit(51)))
        count = db.scalar(select(func.count()).select_from(AssistantTrackingReview).where(AssistantTrackingReview.reviewed_at.is_(None)))
        payload = {"items": [_view(db, state, row) for row in rows[:50]], "next_before": rows[49].id if len(rows) > 50 else None,
                   "task_types": [t.model_dump(mode="json") for t in activity_service._snapshot(db, state, get_settings().app_timezone).task_types],
                   "unchecked_count": count, "timezone": state.reporting_timezone or get_settings().app_timezone}
        db.commit()
        return payload


def acknowledge(items):
    with assistant_session(get_engine()) as db:
        state = activity_service._lock(db)
        for item in items:
            row = db.get(AssistantTrackingReview, item["id"])
            if not row or _view(db, state, row)["revision"] != item["revision"]:
                raise HTTPException(409, "An activity changed. Refresh and review the updated records.")
            row.reviewed_at = dt.datetime.now(dt.UTC)
            row.reviewed_revision = item["revision"]
        db.commit()
    return {"reviewed": len(items)}


def _quick_type_edit(db, row, view, body):
    # Only a freshly synced, untouched Quick start/switch can be edited from its result.
    # Use the original receipt as the observed revision, never a new current activity.
    record = view["record"]
    if (row.receipt["action"] not in {"start", "switch"} or row.receipt["record_source"] != row.run_id
            or view["outcome"] != "applied" or not record or record["end_at"] is not None
            or record != row.receipt["record"] or record.get("planned_block_id") is not None):
        raise HTTPException(409, "This recording changed. Check the activity in Day.")
    choice = db.get(TaskType, body["task_type_id"])
    if not choice or choice.is_merged or choice.name != body["task_type_name"]:
        raise HTTPException(409, "Task Types changed. Refresh and try again.")
    if choice.id == record["task_type_id"]:
        raise HTTPException(422, "Choose a different Task Type.")
    return {**body, "effective_at": record["start_at"], "name": record.get("name")}


def correct(review_id, body, *, quick_id=None):
    with assistant_session(get_engine()) as db:
        state = activity_service._lock(db)
        if quick_id:
            row = db.scalar(select(AssistantTrackingReview).join(AssistantAttempt)
                            .where(AssistantTrackingReview.run_id == quick_id, AssistantAttempt.tracking_mode == "quick"))
        else:
            row = db.get(AssistantTrackingReview, review_id)
        if not row:
            raise HTTPException(404, "Review not found")
        expected = {"review_id": row.id, **{k: str(v) if isinstance(v, (dt.datetime, UUID)) else v for k, v in body.items()}}
        device = "assistant-review:" + hashlib.sha256(json.dumps(expected, sort_keys=True).encode()).hexdigest()
        operation_id = str(body["operation_id"])
        previous = db.get(ActivityOperation, operation_id)
        if previous:
            # Retry identity is scoped to this receipt and exact edit, not merely a UUID.
            if previous.envelope.get("device_id") != device:
                raise HTTPException(409, "Correction operation ID was already used.")
            return _view(db, state, row)
        view = _view(db, state, row)
        if quick_id:
            body = _quick_type_edit(db, row, view, body)
        elif view["revision"] != body["revision"]:
            raise HTTPException(409, "This activity changed. Refresh before correcting it.")
        if "effective_at" in body and not view["correction_available"]:
            raise HTTPException(409, "This tracking event no longer has one editable record. Open Day to inspect it.")
        target = _record(db, state, row)
        if target is None:
            raise HTTPException(409, "The activity was removed or split. Open Day to inspect it.")
        event_edit = "effective_at" in body
        stop = row.receipt["action"] == "stop"
        if event_edit:
            at = instant(body["effective_at"])
            if at > dt.datetime.now(dt.UTC):
                raise HTTPException(422, "Choose a time no later than now.")
            if stop:
                if target.end_at is None:
                    raise HTTPException(409, "This activity is running now. Open Day to inspect the stop.")
                if body.get("task_type_id") is not None or body.get("name") is not None:
                    raise HTTPException(422, "A stop correction changes only the stopped time.")
                start, end = instant(target.start_at), at
                type_id, name = target.task_type_id, target.name
            else:
                if body.get("task_type_id") is None:
                    raise HTTPException(422, "Choose an activity category.")
                start, end = at, instant(target.end_at) if target.end_at else None
                type_id, name = body["task_type_id"], body.get("name")
        else:
            # Keep the existing web interval editor compatible.
            start, end = instant(body["start_at"]), instant(body["end_at"]) if body.get("end_at") else None
            type_id, name = body["task_type_id"], body["name"]
        if end is not None and end <= start:
            raise HTTPException(422, "End must be after start.")
        # Review does not restart a stopped activity or stop a running one through an edit.
        if (target.end_at is None) != (end is None):
            raise HTTPException(422, "Use tracking controls to stop or restart an activity.")
        now = dt.datetime.now(dt.UTC)
        command = ActivityCommand(operation_id=operation_id, device_id=device, sequence=1, action_at=now,
            calibration={"server_at": now, "offset_ms": 0}, base_cursor=state.cursor, kind="edit",
            target_id=target.id, target_source=row.receipt["record_source"], target_start_at=instant(target.start_at),
            effective={"mode": "range", "at": start, "end": end}, task_type_id=type_id,
            name=name, clear_fields=["name"] if not name else [])
        try:
            capture(db, "manual", label="Corrected a tracking entry")
            snapshot = activity_service.execute(db, command, get_settings().app_timezone, commit=False)
        except ValueError as error:
            raise HTTPException(409, str(error)) from None
        if snapshot.acknowledgement.outcome != "applied":
            raise HTTPException(409, "The correction conflicted with newer activity. Refresh and try again.")
        row.reviewed_at = dt.datetime.now(dt.UTC)
        row.reviewed_revision = _view(db, state, row)["revision"]
        payload = _view(db, state, row)
        db.commit()
        return payload
