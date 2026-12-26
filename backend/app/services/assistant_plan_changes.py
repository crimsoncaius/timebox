"""Prepare and apply Assistant proposals through the existing Day mutations."""
from __future__ import annotations

import datetime as dt
from types import SimpleNamespace
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import Field, model_validator
from sqlalchemy import select

from app.models.battle_plan import Task
from app.models.task_type import TaskType
from app.models.time_block import BlockLane, TimeBlock
from app.schemas.day import PlanningPlacementCreate
from app.schemas.time_block import PlannedBlockCreate, TimeBlockPatch
from app.services import day_service as day
from app.services import google_calendar as calendar
from app.services import planned_intervals as plans
from app.services import task_type_service
from app.services.assistant_change_review import ChangeReview
from app.services.assistant_limits import MAX_TASK_OPERATIONS
from app.services.assistant_task_intents import DateIntent, resolve_date
from app.services.assistant_tasks import SavedId, Strict
from app.services.task_type_service import UNSPECIFIED_TASK_TYPE

Minute = Annotated[int, Field(ge=0, le=1440)]
BlockName = Annotated[str, Field(max_length=500)]
SupportingNote = Annotated[str, Field(max_length=4000)]


class CreatePlannedBlock(Strict):
    action: Literal["create_planned_block"]
    date: DateIntent
    start_minute: Minute
    end_minute: Minute
    name: BlockName | None = None
    task_id: SavedId | None = None
    task_type_id: SavedId | None = Field(None, description="Omit to inherit or infer on creation and preserve on edits. Null leaves unclassified. An existing ID overrides inference.")
    note: SupportingNote | None = None


class ReadyPlacement(Strict):
    date: DateIntent
    task_id: SavedId
    start_minute: Minute
    end_minute: Minute
    task_type_id: SavedId | None = Field(None, description="Omit to inherit or infer on creation and preserve on edits. Null leaves unclassified. An existing ID overrides inference.")


class CommitPlan(Strict):
    action: Literal["commit_plan"]
    placements: list[ReadyPlacement] = Field(min_length=1, max_length=MAX_TASK_OPERATIONS)
    remaining_task_ids: list[SavedId] = Field(default_factory=list, max_length=MAX_TASK_OPERATIONS - 1,
        description="Only for a partial plan with review. List the other requested tasks that still need a time.")

    @model_validator(mode="after")
    def validate_remaining(self):
        if self.remaining_task_ids:
            items = [item.task_id for item in self.placements] + self.remaining_task_ids
            if len(set(items)) != len(items) or len(items) > MAX_TASK_OPERATIONS:
                raise ValueError("Use distinct scheduled and remaining tasks within the plan limit.")
        return self


class EditPlannedBlock(Strict):
    action: Literal["edit_planned_block"]
    block_id: SavedId
    date: DateIntent | None = None
    start_minute: Minute | None = None
    end_minute: Minute | None = None
    name: BlockName | None = None
    task_id: SavedId | None = None
    task_type_id: SavedId | None = Field(None, description="Omit to inherit or infer on creation and preserve on edits. Null leaves unclassified. An existing ID overrides inference.")
    note: SupportingNote | None = None
    append_note: SupportingNote | None = None

    @model_validator(mode="after")
    def validate_changes(self):
        changed = self.model_fields_set - {"action", "block_id"}
        if not changed or any(getattr(self, key) is None for key in changed & {"date", "start_minute", "end_minute"}):
            raise ValueError("Provide changed fields, positive intervals and an existing Task Type when reclassifying")
        if "append_note" in changed and (not (self.append_note or "").strip() or "note" in changed):
            raise ValueError("Provide text to append or replace the Supporting Note")
        return self


class MovePlannedBlock(Strict):
    action: Literal["move_planned_block"]
    block_id: SavedId
    date: DateIntent | None = None
    start_minute: Annotated[int, Field(ge=0, lt=1440)] | None = None

    @model_validator(mode="after")
    def destination(self):
        if self.date is None and self.start_minute is None:
            raise ValueError("Provide a destination date or start time")
        return self


class DeletePlannedBlock(Strict):
    action: Literal["delete_planned_block"]
    block_id: SavedId


def canonical(intent, anchor, zone):
    command = intent.model_dump(exclude_unset=True, exclude_none=isinstance(intent, MovePlannedBlock))
    for placement in command.get("placements", []):
        placement["date"] = resolve_date(placement["date"], anchor, zone).isoformat()
    if command.get("date") is not None:
        command["date"] = resolve_date(command["date"], anchor, zone).isoformat()
    return command


def get_block(db, block_id):
    row = db.get(TimeBlock, block_id)
    if row is None or row.lane != BlockLane.planned:
        raise ValueError("Planned Block not found")
    return row


def span(start, end, zone):
    def clock(value):
        local = value.astimezone(ZoneInfo(zone))
        return local.isoformat(sep=" ", timespec="auto" if local.second or local.microsecond else "minutes")
    return f"{clock(start)} to {clock(end)}"


def block_title(block):
    return block.name or (block.task.title if block.task else block.task_type.name)


def task_facts(task):
    return [task.id, task.title, task.ready_to_plan, task.task_type_id] if task else None


def correspondence(db, block_id):
    return list(db.scalars(select(TimeBlock.id).where(TimeBlock.planned_block_id == block_id).order_by(TimeBlock.id)))


def local_minute(date, minute, timezone):
    local = dt.datetime.combine(date, dt.time()) + dt.timedelta(minutes=minute)
    candidate = local.replace(tzinfo=timezone).astimezone(dt.UTC)
    if candidate.astimezone(timezone).replace(tzinfo=None) != local:
        raise ValueError("That local time does not exist in the Reporting Time Zone")
    return candidate


def duration_start(date, minute, timezone, occurrence=None):
    """Where a fixed duration starts. A repeated local time needs an explicit occurrence."""
    start = local_minute(date, minute, timezone)
    local = dt.datetime.combine(date, dt.time()) + dt.timedelta(minutes=minute)
    repeated = local.replace(tzinfo=timezone, fold=1).astimezone(dt.UTC)
    if repeated == start:
        return start
    if occurrence is None:
        raise ValueError(f"{local:%H:%M} occurs twice on {date} because the clocks go back. "
                         "Ask whether to start at the first or second one")
    return repeated if occurrence == "second" else start


def grid_minutes(date, start, end, zone):
    """Wall-clock minutes for an interval within one day, or None when only exact instants can express it."""
    _, midnight = plans.bounds(date, zone)
    if end > midnight:
        raise ValueError("That duration would end after midnight")
    def minute(value):
        local = value.astimezone(ZoneInfo(zone))
        return local.hour * 60 + local.minute
    left, right = minute(start), 1440 if end == midnight else minute(end)
    if left < right and plans.grid_interval(date, left, right, zone) == (start, end):
        return left, right
    return None


def prepare_commit_plan(db, command, *, apply=False):
    placements = [PlanningPlacementCreate.model_validate(row) for row in command["placements"]]
    if apply:
        day.commit_planning_session(db, placements)
        return
    zone = plans.zone_name(db)
    timezone = ZoneInfo(zone)
    details, guard = [], []
    leaves_queue = []
    for placement, task, task_type in day.preview_planning_session(db, placements):
        start = local_minute(placement.date, placement.start_minute, timezone)
        end = local_minute(placement.date, placement.end_minute, timezone)
        type_name = task_type.name if task_type else UNSPECIFIED_TASK_TYPE
        title = f"{task.title} ({task.project.name})" if task.project else task.title
        details.append(f"{title} · {span(start, end, zone)} · {type_name}")
        leaves_queue.append(task.ready_to_plan and task.recurrence_kind and task.status.value == "open")
        guard.append([task_facts(task), task.project_id, task_type.id if task_type else None])
    count = len(placements)
    if all(leaves_queue):
        details.append(f"{'This Task leaves' if count == 1 else 'These Tasks leave'} Ready to Plan.")
    remaining = command.get("remaining_task_ids", [])
    if remaining:
        for key in remaining:
            task = db.get(Task, key)
            if not task or task.deleted_at or task.archived_at or task.status.value == "completed":
                raise ValueError("The remaining tasks changed. Review the plan again.")
            guard.append([task.id, task.version, task.title])
            details.append(f"Still needs a time · {task.title}")
        return ChangeReview(f"Schedule {count} of {count + len(remaining)} tasks", details,
                            "Apply scheduled items", [zone, guard, details])
    return ChangeReview(f"Schedule {count} {'Task' if count == 1 else 'Tasks'}", details, "Apply all" if count > 5 else "Save plan",
                        [zone, guard, details])


def prepare(db, command, now, *, apply=False):
    action = command["action"]
    zone = plans.zone_name(db)
    timezone = ZoneInfo(zone)
    data = {k: v for k, v in command.items() if k not in {"action", "block_id", "date"}}
    block = get_block(db, command["block_id"]) if "block_id" in command else None
    appended = data.pop("append_note", None)
    if appended is not None:
        data["note"] = "\n".join(part for part in (block.note, appended) if part)
    if block is not None:
        block_name = block_title(block)
        source = calendar.linked(db, block.id)
        old_a, old_b = plans.interval(block, zone)
        actuals = correspondence(db, block.id) if action == "delete_planned_block" or {"task_id", "task_type_id"} & data.keys() else []
        source_state = None
        future_import = source is not None and old_a > now and not source.data.get("frozen")
        if source is not None:
            source_state = [source.id, source.data.get("status"), future_import]
        current = [block.id, block.created_at, block_name, block.name, old_a, old_b, block.task_id, block.task_type_id,
                   block.task_type.name, block.note, source_state, actuals]
        if action == "delete_planned_block":
            title = f"Leave out {block_name}" if future_import else f"Delete Planned Block {block_name}"
            details = [span(old_a, old_b, zone), "This excludes the Google meeting at its current times." if future_import
                       else "This removes the Planned Block."]
            if block.task:
                details.append(f"The linked Task {block.task.title} will be kept.")
            if actuals:
                details.append(f"This detaches {len(actuals)} linked Actual Blocks and keeps their recorded time.")
            if apply:
                day.delete_time_block(db, block.day, block.id)
            return ChangeReview(title, details, "Leave out meeting" if future_import else "Delete Planned Block", [zone, current])
        if source and action == "move_planned_block":
            from app.services import google_calendar_move

            original = old_a.astimezone(timezone)
            date = dt.date.fromisoformat(command["date"]) if "date" in command else original.date()
            minute = command.get("start_minute")
            if minute is None:
                start = local_minute(date, original.hour * 60 + original.minute, timezone)
                start += dt.timedelta(seconds=original.second, microseconds=original.microsecond)
            else:
                start = local_minute(date, minute, timezone)
            return google_calendar_move.prepare(db, block, source, start, now)
        if source and ("date" in command or {"start_minute", "end_minute", "delta_minutes", "duration_minutes", "name"} & data.keys()):
            raise ValueError("Change Google meeting names and times in Google Calendar")
    else:
        current = None

    date = dt.date.fromisoformat(command["date"]) if command.get("date") else (
        old_a.astimezone(timezone).date() if block and block.start_at else block.day.date)
    task_changed = block is None or "task_id" in data
    task = day._active_task(db, data.get("task_id"), allow_completed=block is not None) if task_changed else block.task
    if task_changed or "date" in command or action == "move_planned_block":
        day._validate_recurrence_schedule(task, SimpleNamespace(date=date))

    exact = block is not None and block.start_at is not None
    delta = data.pop("delta_minutes", None)
    if delta == 0:
        raise ValueError("Specify how many minutes to extend or shorten the block")
    length = data.pop("duration_minutes", None)
    occurrence = data.pop("start_occurrence", None)
    elapsed = delta is not None or length is not None
    timing_changed = block is None or "date" in command or elapsed or bool({"start_minute", "end_minute"} & data.keys())
    if exact:
        shift = date - old_a.astimezone(timezone).date()
        a, b = old_a, old_b
        if shift:
            moved = old_a.astimezone(timezone) + shift
            a = moved.astimezone(dt.UTC)
            if a.astimezone(timezone).replace(tzinfo=None) != moved.replace(tzinfo=None):
                raise ValueError("That local time does not exist in the Reporting Time Zone")
            b = a + (old_b - old_a)
        if "start_minute" in data:
            requested = local_minute(date, data.pop("start_minute"), timezone)
            if action == "move_planned_block":
                requested += dt.timedelta(seconds=a.second, microseconds=a.microsecond)
                b = requested + (old_b - old_a)
            a = requested
        if "end_minute" in data:
            b = local_minute(date, data.pop("end_minute"), timezone)
        if delta is not None:
            b += dt.timedelta(minutes=delta)
        if length is not None:
            b = a + dt.timedelta(minutes=length)
    elif elapsed:
        # Durations are elapsed time, so the end follows the start through a clock change.
        a = old_a if block else duration_start(date, data["start_minute"], timezone, occurrence)
        b = a + dt.timedelta(minutes=length) if length is not None else old_b + dt.timedelta(minutes=delta)
        minutes = grid_minutes(date, a, b, zone)
        exact = minutes is None
        if minutes:
            data["end_minute"] = minutes[1]
        elif block is None:
            data["end_minute"] = data["start_minute"]
    elif timing_changed:
        start = data.get("start_minute", block.start_minute if block else None)
        end = data.get("end_minute", block.end_minute if block else None)
        if action == "move_planned_block" and "start_minute" in data:
            end = start + block.end_minute - block.start_minute
            data["end_minute"] = end
        day._validate_minutes(start, end)
        a, b = local_minute(date, start, timezone), local_minute(date, end, timezone)
    else:
        a, b = old_a, old_b
    if timing_changed:
        if b <= a:
            raise ValueError("Planned Block end must be after its start")
        if conflict := plans.first_overlap(db, a, b, zone, {block.id} if block else ()):
            other, start, end = conflict
            raise ValueError(f"Requested time overlaps {block_title(other)} ({span(start, end, zone)})")

    if block:
        timing = dict(start_at=a, end_at=b) if exact and timing_changed else {}
        body = TimeBlockPatch(date=date, **data) if "date" in command and not exact else TimeBlockPatch(**data, **timing)
        type_changed = False
        if "task_type_id" in data:
            task_type = (task_type_service.get_task_type(db, body.task_type_id) if body.task_type_id
                         else db.scalar(select(TaskType).where(TaskType.name == UNSPECIFIED_TASK_TYPE)))
            if task_type is None:
                raise ValueError("Choose an existing Task Type")
            type_changed = task_type.id != block.task_type_id
            current.append(task_type.id)
        title = f"{'Move' if action == 'move_planned_block' else 'Edit'} Planned Block {block_name}"
        details = [span(a, b, zone)]
        if timing_changed:
            details.insert(0, f"Currently {span(old_a, old_b, zone)}")
        if "name" in data:
            details.append(f"New Block Name · {body.name}" if body.name else "Clear the Block Name.")
        if task_changed:
            details.append(f"Link to {task.title}." if task else "Remove the Task link.")
            if task and task.ready_to_plan:
                details.append("The Task will leave Ready to Plan.")
        if "task_type_id" in data:
            details.append(f"New Task Type · {task_type.name}")
        if actuals and (type_changed or (task_changed and block.task_id != body.task_id)):
            details.append(f"This detaches {len(actuals)} linked Actual Blocks and keeps their recorded time.")
        if apply:
            day.patch_time_block(db, block.day, block.id, body)
    else:
        body = PlannedBlockCreate(**data)
        type_id = data.get("task_type_id", task.task_type_id if task else None)
        task_type = db.get(TaskType, type_id) if type_id else None
        if type_id and (task_type is None or task_type.is_merged):
            raise ValueError("Choose an existing Task Type")
        type_name = task_type.name if task_type else UNSPECIFIED_TASK_TYPE
        title = f"Create Planned Block {body.name or (task.title if task else type_name)}"
        details = [span(a, b, zone), f"Task Type · {type_name}"]
        if body.name and not task and "task_type_id" not in data:
            details.append("After saving, Timebox may reuse a Task Type or create a broad category.")
        if task:
            details.append(f"Link to {task.title}.")
            if task.ready_to_plan:
                details.append("The Task will leave Ready to Plan.")
        if apply:
            day.create_time_block(db, date, body, interval=(a, b) if exact else None)
    if appended is not None:
        details.append(f"Add to the Supporting Note · {appended.strip()}" if block.note else f"Supporting Note · {appended.strip()}")
    elif "note" in data:
        note = (data["note"] or "").strip()
        if note:
            label = "Replace Supporting Note" if block and block.note else "Supporting Note"
            details.append(f"{label} · {note}")
        else:
            details.append("Clear the Supporting Note.")
    return ChangeReview(title, details, "Save Planned Block", [zone, current, task_facts(task), details])
