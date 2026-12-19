"""Immutable previews for standalone Recurring Task Series management."""
from __future__ import annotations

import asyncio
import datetime as dt
from collections import Counter
from functools import partial
from zoneinfo import ZoneInfo

from langchain_core.tools import tool
from sqlalchemy import or_, select

from app.core.config import get_settings
from app.core.time import utc_now
from app.db.session import get_engine
from app.models.battle_plan import (
    RecurrenceOccurrence,
    RecurrenceStatus,
    RecurringPlannedBlockRealization,
    RecurringPlannedBlockState,
    RecurringPreplanningSlot,
    Task,
)
from app.models.day import Day
from app.models.task_type import TaskType
from app.models.time_block import BlockLane, TimeBlock
from app.schemas.battle_plan import (
    RecurrencePreviewRequest,
    RecurringPreplanningScheduleWrite,
    RecurringTemplateCreate,
    RecurringTemplatePatch,
    validate_preplanning_mode,
    validate_preplanning_schedule,
)
from app.services.assistant_change_review import ChangeReview
from app.services.assistant_db import assistant_session
from app.services.assistant_limits import TASK_READ_TIMEOUT
from app.services.assistant_task_intents import (
    CreateSeries,
    EditSeries,
    ResumeSeries,
    SeriesRule,
    resolve_date,
)
from app.services.assistant_tasks import Strict
from app.services.recurrence import templates
from app.services.recurrence.common import INHERITED_FIELDS, LEAD_DAYS, SCHEDULE_FIELDS, _json_list
from app.services.recurrence.helpers import _checklist_assignment, _load_template
from app.services.recurrence.preview import preview
from app.services.recurrence.synchronization import (
    _checklist_rebuild_rows,
    _future_ledgers,
    _is_pristine,
    _untouched_realizations,
)
from app.services.recurrence.windows import iter_windows
from app.services.reporting import reporting_settings
from app.services.task_type_service import UNSPECIFIED_TASK_TYPE

ACTIONS = {"pause_series", "end_series", "patch_series"}
CADENCE_FIELDS = SCHEDULE_FIELDS - {"checklist_titles"}
SeriesIntent = CreateSeries | EditSeries | ResumeSeries
PLANNING_ACTIONS = {"create_series", "patch_series", "resume_series"}

PROMPT = """
Use read_recurrence_preview for upcoming dates and past cycle/task counts for a proposed Recurring Task Series rule.
Use propose_planning_change with create_series, patch_series or resume_series for an explicit series change.
Read matching series with read_tasks mode=series before patching or resuming. Omit task_type_id by default. Resolve only explicit category requests through read_task_choices.
Supply DateIntent for start_date and end_date. Recurrence weekdays use Monday=0 through Sunday=6.
Preview a backdated rule first and explain the past cycles and tasks. Confirming the creation card approves the stated backfill.
Preserve omitted series fields. Checklist titles and habit_checklist_item_ids replace their entire lists.
Keep slot keys from the series read for slots the user is retaining or moving. Submit the complete edited schedule.
track_as_habit changes the series and all its Checklist Items on toggle. Use habit_checklist_item_ids to select which
existing Checklist Items are tracked independently.
Pause and end continue to use propose_task_changes. Propose one series change per response.
"""


def _resolve_rule_dates(fields, anchor, zone):
    return {name: resolve_date(value, anchor, zone).isoformat() if name in {"start_date", "end_date"}
            and value is not None else value for name, value in fields.items()}


class PreviewRecurrenceArgs(Strict):
    rule: SeriesRule


def _read_preview(args):
    now = utc_now()
    with assistant_session(get_engine()) as db:
        zone = reporting_settings(db, get_settings()).app_timezone
    fields = _resolve_rule_dates(args.rule.model_dump(exclude_unset=True), now, zone)
    fields["weekdays"] = sorted(set(fields.get("weekdays", [])))
    rule = RecurrencePreviewRequest.model_validate(fields)
    today = now.astimezone(ZoneInfo(zone)).date()
    return {"reporting_timezone": zone, **preview(rule, today).model_dump(mode="json")}


@tool("read_recurrence_preview", args_schema=PreviewRecurrenceArgs.model_json_schema())
async def read_recurrence_preview_tool(**arguments):
    """Preview dates and backfill counts for a scheduled or quota recurrence rule."""
    try:
        args = PreviewRecurrenceArgs.model_validate(arguments)
        async with asyncio.timeout(TASK_READ_TIMEOUT):
            return await asyncio.to_thread(_read_preview, args)
    except (ValueError, OverflowError) as exc:
        return {"error": str(exc)}
    except TimeoutError:
        return {"error": "Recurrence preview timed out. Please retry."}


def canonical(intent, anchor, zone):
    fields = intent.model_dump(exclude_unset=True)
    action = fields.pop("action")
    command = {"action": action, "reporting_timezone": zone}
    if action == "create_series":
        body = _resolve_rule_dates(fields["rule"], anchor, zone) | fields.get("options", {})
        body["title"] = fields["title"]
    else:
        command["series_id"] = fields["series_id"]
        body = _resolve_rule_dates(fields.get("set", {}), anchor, zone)
    if "weekdays" in body:
        body["weekdays"] = sorted(set(body["weekdays"]))
    if "checklist_titles" in body:
        if any(not title.strip() for title in body["checklist_titles"]):
            raise ValueError("Checklist Item titles must not be blank")
        body["checklist_titles"] = [title.strip() for title in body["checklist_titles"]]
    if "habit_checklist_item_ids" in body:
        body["habit_checklist_item_ids"] = sorted(set(body["habit_checklist_item_ids"]))
    return command | {"fields": body}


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


def _configuration(db, row):
    items = sorted(row.checklist_items, key=lambda item: item.position)
    values = {key: getattr(row, key) for key in CADENCE_FIELDS - {"weekdays"}}
    values.update(weekdays=_json_list(row.weekdays_json), mode=row.mode, status=row.status,
                  title=row.title, description=row.description, task_type_id=row.task_type_id,
                  urgency=row.urgency, importance=row.importance, track_as_habit=row.track_as_habit,
                  keep_unfinished_overdue=row.keep_unfinished_overdue, preplanning_mode=row.preplanning_mode,
                  preplanning_schedule=[(s.weekday, s.start_minute, s.end_minute)
                                        for s in row.preplanning_slots if s.removed_at is None],
                  generation_start_date=row.generation_start_date,
                  checklist_titles=[item.title for item in items],
                  checklist_habits=[item.title for item in items if item.track_as_habit])
    task_type = db.get(TaskType, row.task_type_id) if row.task_type_id is not None else None
    return values | {"task_type": task_type.name if task_type else None}


def _work(db, row, existing_items):
    root_ids = select(RecurrenceOccurrence.task_id).where(RecurrenceOccurrence.template_id == row.id)
    items = {item.id: item.id if existing_items.get(item.id) is item else f"new:{item.position}"
             for item in row.checklist_items}
    tasks = {}
    for task in db.scalars(select(Task).where(or_(Task.recurring_template_id == row.id, Task.parent_id.in_(root_ids)))
                           .execution_options(populate_existing=True).order_by(Task.id)):
        values = {name: getattr(task, name) for name in (
            "title", "description", "task_type_id", "urgency", "importance", "ready_to_plan", "status",
            "recurrence_kind", "occurrence_key", "deadline_date", "expected_sessions", "session_index", "checked",
        )}
        values["checklist_link"] = items.get(task.checklist_item_id)
        tasks[task.id] = (task, task.version, values)
    periods = {key: (start, end, suppressed, skipped, protected) for key, start, end, suppressed, skipped, protected in
               db.execute(select(RecurrenceOccurrence.occurrence_key, RecurrenceOccurrence.cycle_start,
                                 RecurrenceOccurrence.cycle_end, RecurrenceOccurrence.suppressed,
                                 RecurrenceOccurrence.skipped, RecurrenceOccurrence.structurally_protected)
                          .where(RecurrenceOccurrence.template_id == row.id))}
    realize = RecurringPlannedBlockRealization
    scope = realize.occurrence_id.in_(select(RecurrenceOccurrence.id).where(RecurrenceOccurrence.template_id == row.id))
    plans = {}
    for block, date, task_type in db.execute(select(TimeBlock, Day.date, TaskType.name).join(Day, Day.id == TimeBlock.day_id)
                                  .join(TaskType, TaskType.id == TimeBlock.task_type_id)
                                  .join(realize, realize.planned_block_id == TimeBlock.id)
                                  .where(scope).execution_options(populate_existing=True).order_by(TimeBlock.id)):
        values = {name: getattr(block, name) for name in (
            "start_minute", "end_minute", "start_at", "end_at", "name", "note", "task_type_id",
        )}
        if task_type == UNSPECIFIED_TASK_TYPE:
            # The neutral Task Type can be inserted during a forecast. Its
            # sequence value can change before confirmation.
            values["task_type_id"] = task_type
        plans[block.id] = (block, block.updated_at, values | {"date": date})
    slot = RecurringPreplanningSlot
    unavailable = set(db.execute(select(RecurrenceOccurrence.cycle_start, slot.weekday, slot.start_minute, slot.end_minute)
                                 .join(realize, realize.occurrence_id == RecurrenceOccurrence.id)
                                 .join(slot, slot.id == realize.slot_id)
                                 .where(scope, realize.state == RecurringPlannedBlockState.untouched,
                                        realize.planned_block_id.is_(None), slot.removed_at.is_(None))))
    actual_links = dict(db.execute(select(TimeBlock.id, TimeBlock.planned_block_id).where(
        TimeBlock.lane == BlockLane.actual,
        TimeBlock.planned_block_id.in_(select(realize.planned_block_id).where(scope)),
    )).tuples().all())
    return tasks, periods, plans, unavailable, actual_links


def _work_changes(before, after):
    removed, added, changed = [], [], []
    for identity, (record, version, fields) in before.items():
        current = after.get(identity)
        if current is None or current[0] is not record:
            removed.append((identity, version, fields))
        elif current[2] != fields:
            changed.append((identity, version, fields, current[2]))
    for identity, (record, _, fields) in after.items():
        previous = before.get(identity)
        if previous is None or previous[0] is not record:
            added.append(fields)
    return removed, added, changed


def _minutes(value):
    return f"{value // 60:02}:{value % 60:02}"


def _slot_label(slot):
    weekday, start, end = slot
    day = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")[weekday] if weekday is not None else "Occurrence date"
    return f"{day} {_minutes(start)}–{_minutes(end)}"


def _plan_label(plan):
    return f'{plan["date"]} {_minutes(plan["start_minute"])}–{_minutes(plan["end_minute"])}'


def _effects(before, after):
    tasks_before, periods_before, plans_before, unavailable_before, actual_links = before
    tasks_after, periods_after, plans_after, unavailable_after, _ = after
    removed, added, changed = _work_changes(tasks_before, tasks_after)
    removed_plans, added_plans, changed_plans = _work_changes(plans_before, plans_after)
    details = []
    labels = {"scheduled": "Task Occurrences", "quota_parent": "Quota Trackers", "quota_session": "Session Tasks",
              "checklist": "Checklist Item Subtasks"}
    for action, items in (("Create", added), ("Remove", [item for _, _, item in removed])):
        counts = Counter(item["recurrence_kind"] for item in items)
        details.extend(f"{action} {count} {labels.get(kind, 'Tasks')}" for kind, count in counts.items())
        deadlines = sorted({item["deadline_date"] for item in items if item["deadline_date"]
                            and item["recurrence_kind"] in {"scheduled", "quota_parent"}})
        if deadlines:
            span = str(deadlines[0]) if len(deadlines) == 1 else f"{deadlines[0]} through {deadlines[-1]}"
            details.append(f"{action} work from periods ending {span}")
    propagated_fields = Counter(key for _, _, old, new in changed for key in sorted(INHERITED_FIELDS)
                                if old[key] != new[key])
    if propagated_fields:
        count = sum(any(old[key] != new[key] for key in propagated_fields) for _, _, old, new in changed)
        details.append(f"Update inherited fields on {count} existing Tasks or Subtasks")
        labels = {"title": "Title", "description": "Description", "task_type_id": "Task Type",
                  "urgency": "Urgency", "importance": "Importance"}
        details.append("Inherited changes · " + ", ".join(f"{labels[key]} ({count})"
                                                        for key, count in sorted(propagated_fields.items())))
    quota_updates = sum(old["status"] != new["status"] and new["recurrence_kind"] == "quota_parent"
                        for _, _, old, new in changed)
    if quota_updates:
        details.append(f"Recalculate progress for {quota_updates} Quota Trackers")
    for direction, ready in (("Enter", True), ("Leave", False)):
        count = sum(old["ready_to_plan"] != new["ready_to_plan"] and new["ready_to_plan"] == ready
                    for _, _, old, new in changed)
        if ready:
            count += sum(item["ready_to_plan"] for item in added)
        if count:
            details.append(f"{count} Tasks {direction.lower()} Ready to Plan")
    unlinked = sum(old["checklist_link"] is not None and new["checklist_link"] is None for _, _, old, new in changed)
    if unlinked:
        details.append(f"Remove the Checklist Item link from {unlinked} existing Subtasks")
    period_changes = {key: (periods_before.get(key), periods_after.get(key))
                      for key in periods_before.keys() | periods_after.keys() if periods_before.get(key) != periods_after.get(key)}
    for flag, label in ((2, "Excuse due to pause"), (3, "Mark skipped")):
        dates = sorted(new[0] for old, new in period_changes.values() if new and new[flag] and (not old or not old[flag]))
        if dates:
            details.append(f"{label} {len(dates)} periods from {dates[0]} through {dates[-1]}")
    if set(actual_links.values()) & {identity for identity, _, _ in removed_plans}:
        raise ValueError("A generated Planned Block is linked to recorded activity. Review this change in Recurring Tasks.")
    details.extend(f"Remove generated Planned Block · {_plan_label(plan)}" for _, _, plan in removed_plans)
    details.extend(f"Create generated Planned Block · {_plan_label(plan)}" for plan in added_plans)
    details.extend(f"Move generated Planned Block · {_plan_label(old)} → {_plan_label(new)}"
                   for _, _, old, new in changed_plans)
    unavailable = sorted(unavailable_after - unavailable_before)
    details.extend(f"Occupied slot · {date} {_minutes(start)}–{_minutes(end)}"
                   for date, _, start, end in unavailable)
    moved_ids = {identity for identity, *_ in changed_plans}
    guards = [removed, added, changed, sorted(period_changes.items()), removed_plans, added_plans, changed_plans,
              unavailable, sorted((actual, plan) for actual, plan in actual_links.items() if plan in moved_ids)]
    return details, guards


def _configuration_details(before, after, requested):
    fields = (("title", "Title"), ("mode", "Mode"), ("status", "Status"), ("frequency", "Frequency"),
              ("interval", "Repeat interval"), ("start_date", "Starts"), ("end_date", "Ends"),
              ("cycle_limit", "Cycle limit"), ("month_day", "Day of month"), ("quota_count", "Sessions per period"),
              ("generation_start_date", "Generation starts"), ("task_type", "Task Type"), ("urgency", "Urgency"),
              ("importance", "Importance"), ("track_as_habit", "Track series as a Habit"),
              ("keep_unfinished_overdue", "Keep unfinished work overdue"), ("preplanning_mode", "Pre-planning"))
    def compact(value):
        if value is None:
            return "Unset"
        if isinstance(value, bool):
            return "Yes" if value else "No"
        return str(getattr(value, "value", value))

    requested_keys = set(requested)
    if "task_type_id" in requested_keys:
        requested_keys.add("task_type")
    details = [f"{label} · {compact(after[key])}" for key, label in fields
               if (key != "title" or before) and (key in requested_keys or before.get(key) != after[key])]
    if "description" in requested:
        details.append(f'Description · {after["description"]}' if after["description"] else "Clear description")
    if before.get("weekdays", []) != after["weekdays"]:
        days = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
        details.append("Weekdays · " + (", ".join(days[d] for d in after["weekdays"]) or "None"))
    for key, label in (("checklist_titles", "Checklist Items"), ("checklist_habits", "Track Checklist Items as Habits")):
        if before.get(key, []) != after[key] or (key == "checklist_habits" and "habit_checklist_item_ids" in requested):
            details.append(f"{label} · " + (", ".join(after[key]) or "None"))
    if before.get("preplanning_schedule", []) != after["preplanning_schedule"]:
        details.extend(f"Pre-planning slot · {_slot_label(slot)}" for slot in after["preplanning_schedule"])
    return details


def prepare(db, command, now, *, apply=False):
    settings = reporting_settings(db, get_settings())
    zone = settings.app_timezone
    if zone != command["reporting_timezone"]:
        raise ValueError("Reporting Time Zone changed. Review the recurrence dates again.")
    today = now.astimezone(ZoneInfo(zone)).date()
    action, fields = command["action"], command["fields"]
    row = _load_template(db, command["series_id"]) if "series_id" in command else None
    backfill = None
    write = {"commit": False, "now": now}
    if action == "create_series":
        body = RecurringTemplateCreate.model_validate(fields | {"confirm_backfill": True})
        if body.mode.value == "quota" and body.checklist_titles:
            raise ValueError("Checklist Items require a scheduled Recurring Task Series")
        if not apply:
            backfill = preview(body, today)
        label, title = "Create series", f"Create Recurring Task Series · {body.title}"
        mutate = partial(templates.create_template, db, body, settings, **write)
    elif action == "patch_series":
        body = RecurringTemplatePatch.model_validate(fields)
        if row.mode.value == "quota" and body.checklist_titles:
            raise ValueError("Checklist Items require a scheduled Recurring Task Series")
        label, title = "Update series", f"Update Recurring Task Series · {row.title}"
        mutate = partial(templates.patch_template, db, row.id, body, settings, synchronize_series=True, **write)
    else:
        label, title = "Resume series", f"Resume Recurring Task Series · {row.title}"
        mutate = partial(templates.resume_template, db, row.id, settings, **write)
    if apply:
        mutate()
        return
    before = _configuration(db, row) if row else {}
    items = {item.id: item for item in row.checklist_items} if row else {}
    saved = [row.id, row.paused_at, row.updated_at,
             [(item.id, item.position, item.title, item.track_as_habit) for item in row.checklist_items],
             [(slot.slot_key, slot.position, slot.weekday, slot.start_minute, slot.end_minute, slot.removed_at)
              for slot in row.preplanning_slots]] if row else None
    work_before = _work(db, row, items) if row else ({}, {}, {}, set(), {})
    # Forecast using the same series-scoped transaction as confirmation. Revert
    # every domain change before saving the review, including generated work.
    savepoint = db.begin_nested()
    try:
        forecast = mutate()
        after = _configuration(db, forecast)
        work = _work(db, forecast, items)
        details, effects = _effects(work_before, work)
    finally:
        savepoint.rollback()
    configuration = _configuration_details(before, after, fields)
    if action == "create_series" and "task_type_id" not in fields:
        configuration.append("After saving, Timebox may reuse a Task Type or create a broad category.")
    if backfill and backfill.past_cycles:
        configuration.append(f"Backfill {backfill.past_cycles} past periods and {backfill.past_tasks} past Tasks")
    guard = [today, saved, before, after, effects]
    return ChangeReview(title, configuration + details, label, guard)
