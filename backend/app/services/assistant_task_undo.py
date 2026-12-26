"""Private inverse records for Assistant Task changes, captured under writer admission."""
from __future__ import annotations

import datetime as dt
import json

from sqlalchemy import select
from sqlalchemy.orm import joinedload

from app.core.time import as_utc
from app.models.battle_plan import Project, Task, TaskStatus
from app.models.task_type import TaskType
from app.models.time_block import TimeBlock
from app.services import assistant_ordinary_task_changes as ordinary
from app.services import assistant_series_changes as series
from app.services import planned_intervals
from app.services import task_completion_service as completion
from app.services.battle_plan._shared import TRASH_DAYS
from app.services.battle_plan.tasks import trash_task

CLAIM_FIELDS = {"reminder_claim_token", "reminder_claim_until"}


def _children(db, task_id):
    return list(db.scalars(select(Task.id).where(Task.parent_id == task_id).order_by(Task.id)))


def capture(db, operations, *, field_names, flags, completed_fields, wire):
    """Collect only columns that the approved operations may overwrite."""
    fields, parents, complete_now = {}, set(), set()

    def track(task_id, names=()):
        if task_id is not None:
            fields.setdefault(task_id, set()).update(names)

    def cascade(task_id, names):
        parents.add(task_id)
        for child_id in _children(db, task_id):
            track(child_id, names)

    for op in operations:
        action = op["op"]
        task_id = op.get("target", {}).get("id")
        if action in series.ACTIONS or action == "delete_task" or (
                action in {"complete_now", "complete_at", "reopen_task"} and task_id is None):
            return None
        if action == "patch_task":
            names = field_names(op["set"])
            track(task_id, {*names, "recurrence_overrides_json"})
            if task_id is not None and "project_id" in names:
                cascade(task_id, {"project_id"})
        elif action in ordinary.LIFECYCLE_ACTIONS:
            names = {ordinary.LIFECYCLE_ACTIONS[action]}
            if action == "trash_task":
                names.update(CLAIM_FIELDS)
            track(task_id, names)
            cascade(task_id, names)
        elif action == "set_task_position":
            track(task_id, {"position"})
        elif action in {"set_subtask_checked", "add_subtask"}:
            track(op["parent"].get("id"))
            if action == "set_subtask_checked":
                track(task_id, {"checked"})
        elif action in {"rename_subtask", "remove_subtask", "move_subtask"}:
            track(op["parent_id"])
            if action == "move_subtask":
                track(op["destination_parent_id"])
                parents.update((op["parent_id"], op["destination_parent_id"]))
            names = {"rename_subtask": {"title", "recurrence_overrides_json"}, "remove_subtask": {"deleted_at", *CLAIM_FIELDS},
                     "move_subtask": {"parent_id", "project_id", "position"}}
            track(op["subtask_id"], names[action])
        elif action == "complete_now":
            complete_now.add(task_id)
        elif action == "complete_at":
            track(task_id, {"status", *completed_fields, *flags})
        elif action == "reopen_task":
            track(task_id, {"status", *completed_fields})
    # The domain completion token checks the exact version from its own step.
    if complete_now.intersection(fields):
        return None
    before = {}
    for task_id, names in sorted(fields.items()):
        row = db.get(Task, task_id)
        before[task_id] = {name: wire(getattr(row, name)) for name in sorted(names)}
    return before, parents


def _reopen_links(db, task_id, fields, wire, digest):
    """Work that would conflict with restoring Done can change without a Task edit."""
    if fields.get("status") != TaskStatus.completed:
        return set()
    links = set()
    active_id, _ = completion._peek_active_actual(db, task_id)
    if active_id is not None:
        active = db.get(TimeBlock, active_id)
        links.add(digest(["running", active.id, wire(active.created_at), wire(active.start_at)]))
    completed_at = _typed("completed_at", fields.get("completed_at"))
    zone = planned_intervals.zone_name(db)
    plans = completion._planned_for_task_select(task_id).options(joinedload(TimeBlock.day))
    for plan in db.scalars(plans):
        start, end = planned_intervals.interval(plan, zone)
        if completed_at is None or start > completed_at:
            links.add(digest(["plan", plan.id, wire(plan.created_at), wire(start), wire(end)]))
    return links


def record(db, captured, created_ids, completion_tokens, wire, digest):
    if captured is None:
        return None
    before, parents = captured
    inverse = []
    for task_id, values in before.items():
        row = db.get(Task, task_id)
        changed = {name: value for name, value in values.items() if wire(getattr(row, name)) != value}
        if any(changed.get(name) is not None for name in CLAIM_FIELDS):
            return None
        item = {"id": task_id, "version": row.version, "created_at": wire(row.created_at), "set": changed,
                "after_hash": digest({name: wire(getattr(row, name)) for name in changed})}
        # A dated completion may already have plans or a running Actual (ADR 0015).
        if links := _reopen_links(db, task_id, changed, wire, digest):
            item["reopen_links"] = sorted(links)
        inverse.append(item)
    created = []
    for task_id in sorted(created_ids):
        row = db.get(Task, task_id)
        created.append({"id": task_id, "version": row.version, "created_at": wire(row.created_at),
                        "inference_token": row.inference_token})
    if not created and not completion_tokens and not any(item["set"] for item in inverse):
        return None
    members = {i: _children(db, i) for i in sorted(parents | set(created_ids))}
    return json.dumps({"version": 1, "inverse": inverse, "created": created,
                       "children": members, "completions": completion_tokens}, ensure_ascii=False)


def _typed(name, value):
    if value is None:
        return None
    kind = Task.__table__.columns[name].type.python_type
    return kind.fromisoformat(value) if issubclass(kind, dt.date) else kind(value)


def apply(db, token, legacy_task_id, now, wire, digest):
    if not token.startswith("{"):
        completion.undo_task_completion(db, legacy_task_id, token, commit=False)
        return [legacy_task_id]
    record = json.loads(token)
    if record["version"] != 1:
        raise ValueError("Unsupported inverse record")
    created_ids = {item["id"] for item in record["created"]}
    entries = record["inverse"] + record["created"]
    activity_id = select(TimeBlock.id).where(TimeBlock.task_id.in_(created_ids)).limit(1)
    if created_ids and db.scalar(activity_id) is not None:
        raise ValueError("A created Task is linked to a Block")
    for parent, children in record["children"].items():
        if _children(db, int(parent)) != children:
            raise ValueError("Subtask membership changed")
    rows = {item["id"]: db.get(Task, item["id"]) for item in entries}
    for item in entries:
        row = rows[item["id"]]
        # A single guarded classification is part of creation. Any other edit
        # (including a later manual correction) still invalidates the inverse.
        inferred = (row is not None and item.get("inference_token")
                    and row.inference_token == "applied:" + item["inference_token"]
                    and row.version == item["version"] + 1)
        if row is None or (row.version != item["version"] and not inferred) or wire(row.created_at) != item["created_at"]:
            raise ValueError("A Task changed since confirmation")
    for item in record["inverse"]:
        fields = item["set"]
        row = rows[item["id"]]
        if digest({name: wire(getattr(row, name)) for name in fields}) != item["after_hash"]:
            raise ValueError("A reviewed Task field changed")
        # Stopping a recording is safe. Only new or rescheduled work blocks Undo.
        if _reopen_links(db, row.id, fields, wire, digest).difference(item.get("reopen_links", ())):
            raise ValueError("The reopened Task has new plans or tracking")
        if "deleted_at" in fields:
            prior_trash_time = _typed("deleted_at", fields["deleted_at"])
            if any(value and as_utc(value) < now - dt.timedelta(days=TRASH_DAYS)
                   for value in (row.deleted_at, prior_trash_time)):
                raise ValueError("The Task's Trash retention period has passed")
        if fields.get("project_id") is not None and db.get(Project, fields["project_id"]) is None:
            raise ValueError("The original Project is unavailable")
        if fields.get("task_type_id") is not None:
            original = db.get(TaskType, fields["task_type_id"])
            if original is None or original.is_merged:
                raise ValueError("The original Task Type is unavailable")
        original_reminder = _typed("reminder_at", fields.get("reminder_at"))
        if original_reminder and as_utc(original_reminder) <= now and not (
                fields.get("reminder_delivered_at") or fields.get("reminder_skipped_at")):
            raise ValueError("The original reminder has passed")
    for task_id, completion_token in reversed(record["completions"]):
        completion.undo_task_completion(db, task_id, completion_token, commit=False)
    # Undo creation through the same recoverable Trash path as manual removal.
    for task_id in sorted(created_ids):
        if rows[task_id].parent_id not in created_ids:
            trash_task(db, task_id, commit=False, now=now)
    for item in record["inverse"]:
        row = rows[item["id"]]
        for name, value in item["set"].items():
            setattr(row, name, _typed(name, value))
    db.flush()
    for item in record["inverse"]:
        if "status" in item["set"]:
            completion._derive_quota(db, rows[item["id"]])
    db.flush()
    return sorted(created_ids | {item["id"] for item in record["inverse"] if item["set"]}
                  | {task_id for task_id, _ in record["completions"]})
