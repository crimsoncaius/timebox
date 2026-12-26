"""Transactional admission, deterministic range replay and canonical snapshots.

All reads and commands lock the singleton so the cursor and records form one
snapshot even at READ COMMITTED. Receipts and interval changes commit together.
Original online receipts remain replayable across the gated protocol upgrade.
"""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, select, update
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session

from app.core.time import utc_now
from app.models.activity import ActivityOperation, ActivityState
from app.models.task_type import TaskType
from app.models.time_block import BlockLane, TimeBlock
from app.schemas.activity import ActivityAcknowledgement, ActivityCommand, ActivitySnapshot
from app.schemas.time_block import ActualBlockRead
from app.services import activity_check_in, activity_selection, history_tracking
from app.services import activity_reconciliation as reconciliation
from app.services import actual_block_service as actuals
from app.services.change_history import capture
from app.services.reporting import reporting_settings as reporting_settings


def _lock(db: Session) -> ActivityState:
    insert = postgresql.insert if db.bind.dialect.name == "postgresql" else sqlite.insert
    db.execute(insert(ActivityState).values(id=1, enabled=False, cursor=0).on_conflict_do_nothing())
    # A write lock works for SQLite as well as PostgreSQL, including first start.
    db.execute(update(ActivityState).where(ActivityState.id == 1).values(cursor=ActivityState.cursor))
    state = db.get(ActivityState, 1, populate_existing=True)
    if not state.enabled:
        if db.scalar(select(TimeBlock.id).where(TimeBlock.lane == BlockLane.actual).limit(1)):
            raise ValueError("Activity development requires an isolated database without legacy Actuals")
        state.enabled = True
        db.flush()
    if state.reconciliation is not None:
        # Coverage in the very first snapshot must agree with the saved records.
        reconciliation.initialize(db, state)
    return state


def timeline_cursor(db: Session, cursor: int) -> int:
    """The revision at `cursor`, ignoring check-ins since the last other change.

    A check-in advances the cursor without touching a plan or record. Compare
    timelines with this value. A change without a receipt still counts.
    """
    kind = ActivityOperation.envelope["kind"].as_string()
    with db.execute(select(ActivityOperation.cursor, kind).where(ActivityOperation.cursor <= cursor)
                    .order_by(ActivityOperation.cursor.desc()).execution_options(yield_per=100)) as rows:
        for saved, saved_kind in rows:
            if saved != cursor or saved_kind != "check_in":
                break
            cursor -= 1
    return cursor


def _snapshot(
    db: Session,
    state: ActivityState,
    timezone: str,
    acknowledgement: ActivityAcknowledgement | None = None,
) -> ActivitySnapshot:
    from app.services.plan_now import revision
    timezone = state.reporting_timezone or timezone
    records = [ActualBlockRead.model_validate(row) for row in db.scalars(
        select(TimeBlock).where(TimeBlock.lane == BlockLane.actual, TimeBlock.start_at.is_not(None))
        .order_by(TimeBlock.start_at, TimeBlock.id)
    )]
    current = next((row for row in records if row.end_at is None), None)
    operations = list(db.scalars(select(ActivityOperation)))
    reconciliation_state = state.reconciliation or {}
    assistant_replacements = set(reconciliation_state.get("assistant_replacements", []))
    return ActivitySnapshot(
        plan_now_revision=revision(db, state, timezone),
        check_in=activity_check_in.synchronize(state, current),
        cursor=state.cursor, server_at=utc_now(),
        reporting_timezone=timezone, reporting_timezone_initialized=state.reporting_timezone is not None, records=records,
        plans=activity_selection.plans(db, timezone),
        task_types=list(db.scalars(select(TaskType).where(TaskType.is_merged.is_(False)))),
        current=current,
        acknowledgement=acknowledgement,
        tombstones=reconciliation_state.get("tombstones", []),
        provenance=reconciliation_state.get("provenance", {}),
        coverage=reconciliation.coverage(state, operations),
        operation_outcomes={op.operation_id: {
            "device_id": op.device_id, "outcome": op.outcome,
            **({"superseded_by": "assistant"} if op.operation_id in assistant_replacements else {}),
        } for op in operations if op.intent},
    )


def read(db: Session, timezone: str) -> ActivitySnapshot:
    state = _lock(db)
    result = _snapshot(db, state, timezone)
    db.commit()
    return result


def execute(db: Session, body: ActivityCommand, timezone: str, *, commit: bool = True, credit_workout: bool = True) -> ActivitySnapshot:
    if body.expected_recording and (body.kind not in {"edit", "delete"} or body.effective.mode != "range" or
            not body.effective.end or not body.target_source or not body.target_start_at or body.target_id is None or
            body.quick_tracking_id or body.assistant_proposal_id or body.current_note_only):
        raise ValueError("A recording revision requires an edit or deletion of an ended Actual Block.")
    if body.quick_journaled_at is not None and (not body.quick_tracking_id or body.kind not in {"start", "switch", "stop"}):
        raise ValueError("Only live Quick tracking commands have a separate journal time.")
    if body.stop_if_unchanged and (body.kind != "stop" or body.effective.mode != "instant" or
                                   not body.target_id or body.predecessor_id):
        raise ValueError("A recovered Stop must identify the observed Current Activity and its end time.")
    if body.current_note_only and (body.kind != "edit" or body.effective.mode != "range" or
            body.effective.end is not None or body.target_id is None or body.target_start_at is None or
            body.effective.at != body.target_start_at or not body.target_source or body.selection_snapshot or
            body.quick_tracking_id or body.assistant_proposal_id or body.predecessor_id or
            body.undo_operation_id or body.check_in or
            body.clear_fields != (["note"] if body.note is None else []) or
            any(key in body.model_fields_set for key in ("name", "task_id", "task_type_id", "task_type_path", "planned_block_id"))):
        raise ValueError("Save only the Supporting Note of the observed Current Activity.")
    state = _lock(db)
    timezone = state.reporting_timezone or timezone
    envelope = body.model_dump(mode="json")
    mcp = db.info.get("mcp_write", False)
    if mcp and "task_type_id" not in body.model_fields_set:
        envelope.pop("task_type_id")
    previous = db.get(ActivityOperation, str(body.operation_id))
    if previous:
        changed_presence = ("task_type_id" in previous.envelope) != ("task_type_id" in envelope)
        if (ActivityCommand.model_validate(previous.envelope).model_dump(mode="json") != body.model_dump(mode="json")
                or (mcp and changed_presence)):
            raise ValueError("Operation ID already used with different content")
        effective_at = previous.effective_at
        if effective_at is not None and effective_at.tzinfo is None:
            effective_at = effective_at.replace(tzinfo=dt.UTC)
        if effective_at is not None:
            effective_at = effective_at.astimezone(dt.UTC)
        result = _snapshot(db, state, timezone, ActivityAcknowledgement(
            operation_id=previous.operation_id, outcome=previous.outcome,
            effective_at=effective_at,
        ))
        if commit:
            db.commit()
        else:
            db.flush()
        return result
    stopped_source = None
    if (credit_workout and body.kind in {"switch", "stop"}
            and (state.workouts or {}).get("settings", {}).get("habit_id")):
        from app.services.workout_activity import source
        current = actuals.get_active_actual_block(db)
        if current:
            stopped_source = source(db.get(TimeBlock, current.id))

    quick_attempt = None
    quick_guard = None
    if body.kind == "move_boundary" and (
        body.effective.mode != "instant" or body.clear_fields or body.selection_snapshot or
        any(value is not None for value in (body.quick_tracking_id, body.predecessor_id, body.target_source,
            body.target_start_at, body.undo_operation_id, body.check_in, body.task_type_id, body.name,
            body.note, body.task_id, body.planned_block_id))
    ):
        raise ValueError("A boundary correction requires only a confirmed Assistant instant and target")
    if body.quick_tracking_id:
        from app.services import quick_tracking
        quick_attempt, quick_guard = quick_tracking.validate(db, body, timezone)
        capture(db, "quick_tracking")
        before = _snapshot(db, state, timezone)
    elif history_tracking.is_assistant(db, body):
        capture(db, "assistant")
    if body.kind != "check_in":
        history = capture(db, "manual")
        if not history.label:
            history.label = {"start": "Started tracking", "switch": "Switched activity",
                             "stop": "Stopped tracking", "undo_switch": "Undid a tracking change",
                             "edit": "Edited activity", "delete": "Removed activity", "move_boundary": "Moved activity boundary",
                             "add": "Recorded activity"}[body.kind]
    if body.kind == "check_in":
        activity_check_in.synchronize(state, actuals.get_active_actual_block(db))
        outcome = activity_check_in.apply(state, body)
        state.cursor += 1
        db.add(ActivityOperation(operation_id=str(body.operation_id), device_id=body.device_id,
                                sequence=body.sequence, envelope=envelope, cursor=state.cursor,
                                outcome=outcome, effective_at=None))
        db.flush()
        result = _snapshot(db, state, timezone, ActivityAcknowledgement(
            operation_id=str(body.operation_id), outcome=outcome, effective_at=None))
        if commit:
            db.commit()
        else:
            db.flush()
        return result
    if (body.kind in {"start", "switch"} and (body.name or body.task_type_path)) or mcp or body.assistant_proposal_id or body.kind == "undo_switch" or body.effective.mode != "server_now" or state.reconciliation is not None or body.selection_snapshot or body.task_id is not None or body.planned_block_id is not None:
        reconciliation.initialize(db, state)
        operations = list(db.scalars(select(ActivityOperation)))
        intent, effective_at = reconciliation.prepare(
            db, state, body, operations, timezone, quick_guard=quick_guard,
        )
        state.cursor += 1
        operation = ActivityOperation(operation_id=str(body.operation_id), device_id=body.device_id,
                                      sequence=body.sequence, envelope=envelope, cursor=state.cursor,
                                      outcome="applied" if intent else "conflict", effective_at=effective_at, intent=intent)
        db.add(operation)
        operations.append(operation)
        if intent:
            reconciliation.materialize(db, state, operations)
        if intent and (mcp or body.assistant_proposal_id or db.info.get("tracking_capture")):
            from app.services.task_type_inference import enqueue_activity
            enqueue_activity(db, body, operation)
        elif body.kind in {"start", "switch", "add"} and body.name and operation.outcome == "applied":
            from app.services.task_type_inference import enqueue
            db.flush()
            row = db.scalar(select(TimeBlock).where(TimeBlock.activity_source == operation.operation_id))
            if row and not row.task_id and not row.planned_block_id:
                enqueue(db, row, body)
        if stopped_source and operation.outcome == "applied":
            from app.services.workouts import credit_habit
            db.flush()
            credit_habit(db, state, stopped_source, timezone)
        if body.kind == "move_boundary" and operation.outcome != "applied":
            raise ValueError("Activity changed. Refresh before moving the boundary.")
        db.flush()
        result = _snapshot(db, state, timezone, ActivityAcknowledgement(
            operation_id=operation.operation_id, outcome=operation.outcome, effective_at=effective_at))
        if quick_attempt and intent:
            quick_tracking.receipt(db, body, before, result, quick_attempt)
        if commit:
            db.commit()
        else:
            db.flush()
        return result
    last = db.scalar(select(func.max(ActivityOperation.sequence)).where(ActivityOperation.device_id == body.device_id))
    if last is not None and body.sequence <= last:
        raise ValueError("Device sequence must increase; retry the original operation ID")
    current = actuals.get_active_actual_block(db)
    outcome = "applied"
    effective_at = None
    # A queued command names its immutable predecessor, never a guessed server ID.
    # Only an uninterrupted applied chain from this installation may advance it.
    predecessor = db.get(ActivityOperation, str(body.predecessor_id)) if body.predecessor_id else None
    follows = bool(predecessor and predecessor.device_id == body.device_id
                   and predecessor.sequence < body.sequence and predecessor.outcome == "applied"
                   and predecessor.cursor == state.cursor)
    if (body.predecessor_id and not follows) or (not body.predecessor_id and (
            body.base_cursor != state.cursor or body.target_id != (current.id if current else None))):
        outcome = "conflict"
    elif (body.kind == "start") == (current is not None):
        outcome = "conflict"
    else:
        requested = body.effective.at if body.effective.mode == "instant" else None
        if body.effective.mode == "instant":
            if requested is None or requested != body.action_at:
                raise ValueError("Immediate offline commands require their original action instant")
            if requested > dt.datetime.now(dt.UTC) + dt.timedelta(seconds=5):
                raise ValueError("Activity instant is in the future; check the device clock")
            latest_end = db.scalar(select(func.max(TimeBlock.end_at)).where(TimeBlock.lane == BlockLane.actual))
            if latest_end is not None:
                if latest_end.tzinfo is None:
                    latest_end = latest_end.replace(tzinfo=dt.UTC)
                if requested < latest_end:
                    raise ValueError("Activity instant overlaps saved history")
        selection = activity_selection.resolve(db, body, requested or dt.datetime.now(dt.UTC), timezone) if body.kind != "stop" else {}
        effective_at = actuals.transition_unplanned_activity(
            db, kind=body.kind, task_type_id=selection.get("task_type_id"), name=selection.get("name"),
            effective_at=requested,
        )
        if body.kind != "stop":
            row = db.get(TimeBlock, actuals.get_active_actual_block(db).id)
            row.activity_source = str(body.operation_id)
            for field, value in selection.items():
                setattr(row, field, value)
            if row.task_id is not None:
                actuals.protect_task_occurrence(db, row.task_id)
    state.cursor += 1
    db.add(ActivityOperation(operation_id=str(body.operation_id), device_id=body.device_id,
                             sequence=body.sequence, envelope=envelope, cursor=state.cursor,
                             outcome=outcome, effective_at=effective_at))
    db.flush()
    if stopped_source and outcome == "applied":
        from app.services.workouts import credit_habit
        credit_habit(db, state, stopped_source, timezone)
    result = _snapshot(db, state, timezone, ActivityAcknowledgement(
        operation_id=str(body.operation_id), outcome=outcome, effective_at=effective_at,
    ))
    if commit:
        db.commit()
    else:
        db.flush()
    return result


def set_reporting_timezone(db: Session, timezone: str, fallback: str, *, initialize: bool):
    try:
        ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError("Choose a valid IANA time zone") from exc
    state = _lock(db)
    if not initialize or state.reporting_timezone is None:
        if state.reporting_timezone != timezone:
            state.reporting_timezone = timezone
            state.cursor += 1
    result = _snapshot(db, state, fallback)
    db.commit()
    return result
