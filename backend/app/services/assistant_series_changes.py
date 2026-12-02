"""Immutable previews for standalone Recurring Task Series management."""
from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.models.battle_plan import RecurrenceOccurrence, RecurrenceStatus, Task
from app.models.time_block import TimeBlock
from app.schemas.battle_plan import (
    RecurrencePreviewRequest,
    RecurringPreplanningScheduleWrite,
    RecurringTemplatePatch,
    validate_preplanning_mode,
    validate_preplanning_schedule,
)
from app.services.recurrence import templates
from app.services.recurrence.common import LEAD_DAYS, SCHEDULE_FIELDS, _json_list
from app.services.recurrence.helpers import _checklist_assignment, _load_template
from app.services.recurrence.synchronization import (
    _checklist_rebuild_rows,
    _future_ledgers,
    _is_pristine,
    _untouched_realizations,
)
from app.services.recurrence.windows import iter_windows

ACTIONS = {"pause_series", "end_series", "patch_series"}
CADENCE_FIELDS = SCHEDULE_FIELDS - {"checklist_titles"}


def _slots(row, *, all_slots=False):
    return [{"key": s.slot_key, "weekday": s.weekday, "start_minute": s.start_minute, "end_minute": s.end_minute}
            for s in row.preplanning_slots if all_slots or s.removed_at is None]


def _cleanup_preview(db, row, today, wire, digest):
    occurrences, plans, guards = [], [], []
    for ledger in _future_ledgers(db, row.id, today):
        allocations = _untouched_realizations(db, ledger)
        blocks = [allocation.planned_block for allocation in allocations if allocation.planned_block is not None]
        block_ids = [p.id for p in blocks]
        if block_ids and db.scalar(select(TimeBlock.id).where(TimeBlock.planned_block_id.in_(block_ids)).limit(1)):
            raise ValueError("Manage this series in Recurring Tasks because a generated plan is linked to recorded activity")
        for block in blocks:
            plans.append({name: wire(getattr(block, name)) for name in (
                "id", "day_id", "task_type_id", "task_id", "name", "start_minute", "end_minute", "start_at", "end_at"
            )} | {"day_date": wire(block.day.date)})
        task = db.get(Task, ledger.task_id) if ledger.task_id else None
        removable = task is not None and _is_pristine(db, task, excluding_blocks=block_ids)
        if removable:
            occurrences.append({"task_id": task.id, "title": task.title, "date": wire(ledger.cycle_start)})
        if removable or blocks:
            guards.append({"ledger": ledger.id, "task": task.id if task else None, "removed": removable,
                           "task_version": task.version if removable else None,
                           "children": [tuple(record) for record in db.execute(select(Task.id, Task.version).where(
                               Task.parent_id == task.id).order_by(Task.id))] if removable else [],
                           "plans": [[block.id, digest(block.note)] for block in blocks]})
    effect = {"removed_occurrences": occurrences, "removed_plans": plans, "removed_plan_count": len(plans)}
    affected = {o["task_id"] for o in occurrences} | {p["task_id"] for p in plans if p["task_id"] is not None}
    return effect, digest(guards), sorted(affected)


def _patch_preview(db, row, fields, today, wire, digest):
    if row.status == RecurrenceStatus.ended:
        raise ValueError("Only active or paused Recurring Task Series can be edited")
    before = {name: wire(getattr(row, name)) for name in CADENCE_FIELDS - {"weekdays"}}
    before.update(weekdays=_json_list(row.weekdays_json), preplanning_mode=row.preplanning_mode,
                  preplanning_schedule={"slots": _slots(row)} if _slots(row) else None,
                  keep_unfinished_overdue=row.keep_unfinished_overdue,
                  checklist_titles=[i.title for i in row.checklist_items])
    body = RecurringTemplatePatch.model_validate(fields)
    requested = body.model_dump(mode="json", exclude_unset=True)
    if "weekdays" in requested:
        requested["weekdays"] = sorted(set(requested["weekdays"]))
    if "checklist_titles" in requested:
        if row.mode.value != "scheduled":
            raise ValueError("Checklist Items require a scheduled Recurring Task Series")
        requested["checklist_titles"] = [title.strip() for title in requested["checklist_titles"]]
    updated = before | requested
    if "preplanning_mode" in requested and updated["preplanning_mode"] != "planned_time":
        if requested.get("preplanning_schedule") is not None:
            raise ValueError("Only Planned time accepts a pre-planning schedule")
        updated["preplanning_schedule"] = None
    elif "preplanning_schedule" in requested and "preplanning_mode" not in requested:
        updated["preplanning_mode"] = "planned_time" if updated["preplanning_schedule"] else "none"
    schedule = (RecurringPreplanningScheduleWrite.model_validate(updated["preplanning_schedule"])
                if updated["preplanning_schedule"] else None)
    validate_preplanning_mode(row.mode, updated["preplanning_mode"], schedule)
    validate_preplanning_schedule(row.mode, updated["frequency"], updated["weekdays"], schedule)
    if schedule:
        active_keys = {s.slot_key for s in row.preplanning_slots if s.removed_at is None}
        for slot in schedule.slots:
            if slot.key is not None and slot.key not in active_keys:
                raise ValueError("Pre-planning slot not found on this Recurring Task Series")
            if slot.key is None and sum(
                s.removed_at is not None and (s.weekday, s.start_minute, s.end_minute)
                == (slot.weekday, slot.start_minute, slot.end_minute) for s in row.preplanning_slots
            ) > 1:
                raise ValueError("Keyless pre-planning slot reactivation is ambiguous")
    if row.mode.value == "quota" and updated["keep_unfinished_overdue"]:
        raise ValueError("Quota shortfalls cannot carry into the next period")
    rule = RecurrencePreviewRequest(mode=row.mode, **{name: updated[name] for name in CADENCE_FIELDS})
    cadence_changed = any(before[name] != updated[name] for name in CADENCE_FIELDS)
    generation_start = max(rule.start_date, today) if cadence_changed else row.generation_start_date
    scheduling_changed = any(before[name] != updated[name] for name in (
        *CADENCE_FIELDS, "preplanning_mode", "preplanning_schedule", "keep_unfinished_overdue"))
    if scheduling_changed and row.status == RecurrenceStatus.active:
        in_use = db.scalar(select(RecurrenceOccurrence.id).where(RecurrenceOccurrence.template_id == row.id,
            RecurrenceOccurrence.task_id.is_not(None), RecurrenceOccurrence.cycle_end >= today).limit(1))
        due = any(window.end >= today for window in iter_windows(
            rule.model_copy(update={"start_date": generation_start}), today + dt.timedelta(days=LEAD_DAYS)))
        if in_use or due:
            raise ValueError("Use Recurring Tasks to edit the rule or schedule of a series with work in its current generation window")
    changed = set(requested) | {name for name in before if before[name] != updated[name]}
    old_values = {name: before[name] for name in sorted(changed)}
    new_values = {name: updated[name] for name in sorted(changed)}
    if cadence_changed:
        old_values["generation_start_date"] = wire(row.generation_start_date)
        new_values["generation_start_date"] = wire(generation_start)
    effect, links, rebuild_guards, affected_ids = {}, [], [], []
    cleanup_guard = None
    if cadence_changed:
        effect, cleanup_guard, affected_ids = _cleanup_preview(db, row, today, wire, digest)
    if "checklist_titles" in requested:
        _, _, removed = _checklist_assignment(row, requested["checklist_titles"])
        for item in removed:
            linked = list(db.scalars(select(Task.id).where(Task.checklist_item_id == item.id).order_by(Task.id)))
            links.append((item.id, linked))
            effect.setdefault("unlinked_checklist_items", []).append(
                {"id": item.id, "title": item.title, "linked_subtask_count": len(linked)})
        if requested["checklist_titles"] != before["checklist_titles"]:
            removed = {item["task_id"] for item in effect.get("removed_occurrences", [])}
            for task, date in _checklist_rebuild_rows(db, row.id, today):
                if task.id in removed:
                    continue
                rebuild_guards.append([task.id, task.version, [tuple(record) for record in db.execute(
                    select(Task.id, Task.version).where(Task.parent_id == task.id).order_by(Task.id)
                )]])
                effect.setdefault("rebuild_checklist_occurrences", []).append(
                    {"task_id": task.id, "title": task.title, "date": wire(date)})
                affected_ids.append(task.id)
    return old_values, new_values, effect, digest([before, links, cleanup_guard, rebuild_guards]), sorted(set(affected_ids))


def review(db, operations, now, zone, settings, wire, digest):
    if len(operations) != 1:
        raise ValueError("Review a Recurring Task Series change on its own")
    if settings.app_timezone != zone:
        raise ValueError("Reporting Time Zone changed; dates require a fresh review")
    op = operations[0]
    action, series_id = op["op"], op["series_id"]
    row = _load_template(db, series_id)
    today = now.astimezone(ZoneInfo(zone)).date()
    guard = {"today": wire(today), "title": row.title, "status": row.status.value,
             "generation_start": wire(row.generation_start_date),
             "series_updated_at": wire(row.updated_at),
             "checklist": [[i.id, i.title, i.position, i.track_as_habit] for i in row.checklist_items],
             "slots": [_slots(row, all_slots=True), [wire(s.removed_at) for s in row.preplanning_slots]]}
    if action == "patch_series":
        before, after, effect, guard["changes"], affected_ids = _patch_preview(db, row, op["set"], today, wire, digest)
    else:
        if (action == "pause_series" and row.status != RecurrenceStatus.active) or row.status == RecurrenceStatus.ended:
            raise ValueError("Series is unavailable for this lifecycle change")
        before = {"status": row.status.value}
        after = {"status": "paused" if action == "pause_series" else "ended"}
        effect, guard["cleanup"], affected_ids = _cleanup_preview(db, row, today, wire, digest)
    guard["effects_hash"] = digest(effect)
    key = f"series:{series_id}"
    target = {"target": {"series_id": series_id}, "kind": "series", "title": row.title, "parent": None,
              "before": before, "after": after, "transitions": [action]}
    guards = {"tasks": {}, "references": {}, "reporting_timezone": zone, "series": {key: guard}}
    return [target], {key: effect} if effect else {}, guards, affected_ids


def apply(db, op, now, settings):
    action, series_id = op["op"], op["series_id"]
    if action == "patch_series":
        templates.patch_template(db, series_id, RecurringTemplatePatch.model_validate(op["set"]),
                                 settings, commit=False, now=now)
    else:
        mutate = templates.pause_template if action == "pause_series" else templates.end_template
        mutate(db, series_id, settings, commit=False, now=now)
