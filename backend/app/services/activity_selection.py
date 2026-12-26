"""Snapshot planning context without giving a plan ownership of recording."""

from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session, joinedload
from sqlalchemy.orm.attributes import flag_modified

from app.models.activity import ActivityOperation, ActivityState
from app.models.battle_plan import Task
from app.models.time_block import BlockLane, TimeBlock
from app.schemas.activity import ActivityCommand
from app.services import activity_reconciliation as journal
from app.services import actual_block_service as actuals
from app.services import planned_intervals, task_type_service


def plans(db: Session, timezone: str) -> list[dict[str, Any]]:
    """Every Planned Block as a local-time interval, for snapshot and selection."""

    rows = db.scalars(
        select(TimeBlock)
        .options(joinedload(TimeBlock.day), joinedload(TimeBlock.task))
        .where(TimeBlock.lane == BlockLane.planned)
        .order_by(TimeBlock.id)
    )
    result: list[dict[str, Any]] = []
    for row in rows:
        start, end = planned_intervals.interval(row, timezone)
        result.append(
            dict(
                id=row.id,
                task_type_id=row.task_type_id,
                task_id=row.task_id,
                task_title=row.task.title if row.task else None,
                name=row.name,
                note=row.note,
                start_at=start.isoformat(),
                end_at=end.isoformat(),
            )
        )
    return result


def resolve(
    db: Session, body: ActivityCommand, start: dt.datetime, timezone: str
) -> dict[str, Any]:
    plan_id = body.planned_block_id
    from app.services.task_type_inference import preview_id
    type_id, task_id, name, note = preview_id(db, body), body.task_id, body.name, body.note
    from app.services.task_type_inference import agent
    explicit = agent(db) and "task_type_id" in body.model_fields_set
    if body.kind == "start" and not explicit and not body.selection_snapshot and all(
            value is None for value in (plan_id, type_id, task_id, name)):
        plan = next((p for p in plans(db, timezone)
                     if dt.datetime.fromisoformat(p["start_at"]) <= start < dt.datetime.fromisoformat(p["end_at"])), None)
        if plan:
            plan_id, type_id, task_id, name, note = (plan[k] for k in ("id", "task_type_id", "task_id", "name", "note"))
    type_id = task_type_service.resolve_task_type_id(db, type_id)
    if plan_id is not None:
        plan = db.get(TimeBlock, plan_id)
        if body.selection_snapshot:
            # A delayed command retains its captured facts. A reclassified or
            # deleted plan cannot receive a stale correspondence on reconnect.
            if plan is None or plan.lane != BlockLane.planned or (plan.task_type_id, plan.task_id) != (type_id, task_id):
                plan_id = None
        else:
            type_id, task_id, name = actuals.resolve_origin_item(
                db, task_type_id=type_id, task_id=task_id, planned_block_id=plan_id)
            note = plan.note
    elif task_id is not None and not body.selection_snapshot:
        task = db.get(Task, task_id)
        if task is None:
            raise ValueError("Task not found")
        if not explicit:
            type_id = task.task_type_id
        name = (name or task.title) if agent(db) else task.title
    if body.kind == "switch" and type_id is None and task_id is None and not (name or "").strip():
        raise ValueError("Task Type is required when switching")
    type_id = type_id or task_type_service.get_or_create_unspecified(db).id
    actuals.validate_item(db, type_id, task_id)
    return dict(task_type_id=type_id, task_id=task_id, planned_block_id=plan_id, name=name, note=note)


def lock_if_enabled(db: Session) -> None:
    db.execute(update(ActivityState).where(ActivityState.id == 1, ActivityState.enabled.is_(True))
               .values(cursor=ActivityState.cursor))


def detach_plan(db: Session, plan_id: int, *, undo_key: str | None = None) -> list[int]:
    """Carry explicit unlink through future replay without changing recorded facts.

    With `undo_key`, mark each unlinked journal entry so `reattach_plan` can
    restore exactly those. Returns the Actual Blocks that were linked.
    """
    def detached(data):
        if data.get("planned_block_id") != plan_id:
            return data
        marker = {"detached_plan": [undo_key, plan_id]} if undo_key else {}
        return {**data, "planned_block_id": None, **marker}

    state = db.get(ActivityState, 1)
    if state and state.enabled:
        state.cursor += 1
        if state.reconciliation:
            # Preserve the guards of already accepted edits, including deletes.
            journal.initialize(db, state)
            journal.rewrite_references(db, state, list(db.scalars(select(ActivityOperation))), detached)
    linked = list(db.scalars(select(TimeBlock).where(TimeBlock.planned_block_id == plan_id).with_for_update()))
    for actual in linked:
        actuals.invalidate_record_actual_undo(db, actual.id)
        actual.planned_block_id = None
        if state and state.enabled and state.reconciliation:
            # As with permanent Task deletion, keep the journal's timestamp.
            flag_modified(actual, "updated_at")
    return [actual.id for actual in linked]


def reattach_plan(db: Session, state: ActivityState, plan_id: int, actual_ids: list[int], *, undo_key: str) -> None:
    """Reverse one `detach_plan`. The caller has checked that nothing changed since."""
    marker = [undo_key, plan_id]

    def attached(data):
        if data.get("detached_plan") != marker:
            return data
        return {**{key: value for key, value in data.items() if key != "detached_plan"}, "planned_block_id": plan_id}

    journal.rewrite_references(db, state, list(db.scalars(select(ActivityOperation))), attached)
    for actual in db.scalars(select(TimeBlock).where(TimeBlock.id.in_(actual_ids)).with_for_update()):
        actual.planned_block_id = plan_id
        flag_modified(actual, "updated_at")
