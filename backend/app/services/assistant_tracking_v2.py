"""Tracking Proposal schema 2: past and linked Actual Block changes, still proposed only (ADR 0014, ADR 0026).

Schema 2 is offered only to conversations that negotiated ``tracking_proposal_v2``; schema 1 conversations keep
``assistant_tracking`` unchanged. Nothing here writes Activity Tracking data. The server resolves stated local times
in the Reporting Time Zone and validates the change against stored records so the model can explain problems; the
client revalidates against its own journal and applies a confirmed change through the ordinary activity journal.
"""

from __future__ import annotations

import datetime as dt
import json
from typing import Literal
from uuid import uuid4
from zoneinfo import ZoneInfo

from langchain_core.messages import AIMessage, ToolMessage
from pydantic import BaseModel, ConfigDict, Field, create_model, field_validator, model_validator
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.time import as_utc
from app.db.session import get_engine
from app.models.battle_plan import Task
from app.models.task_type import TaskType
from app.models.time_block import BlockLane, TimeBlock
from app.services.assistant_db import assistant_session
from app.services.assistant_tracking import (
    EXPIRY,
    ProposeTrackingArgs,
    StatedTime,
    local_time,
    resolve_time,
    stamp,
)

CAPABILITY = "tracking_proposal_v2"
NOTE_LIMIT = 4000
MAX_SPAN = dt.timedelta(hours=24)
INF = dt.datetime.max.replace(tzinfo=dt.UTC)
ACTIONS = ("track", "stop", "backfill", "edit", "split", "delete", "move_boundary")

Meridiem = Literal["am", "pm"]


class ProposalError(ValueError):
    """A problem the model can explain or correct; never shown as a card."""


# ---------------------------------------------------------------------------------------------- local time resolution


def hour_options(hour: int, meridiem: str | None) -> list[int]:
    if meridiem == "am":
        return [hour % 12]
    if meridiem == "pm":
        return [hour % 12 + 12]
    return [hour % 12, hour % 12 + 12] if 1 <= hour <= 12 else [hour]


def local_instant(date: dt.date, hour: int, minute: int, zone: str) -> dt.datetime | None:
    """A wall time on a date in the Reporting Time Zone; None when daylight saving skips it."""
    tz = ZoneInfo(zone)
    naive = dt.datetime.combine(date, dt.time(hour, minute))
    instant = naive.replace(tzinfo=tz).astimezone(dt.UTC)
    if instant.astimezone(tz).replace(tzinfo=None) != naive:
        return None
    return instant


def clock_candidates(hour: int, minute: int, meridiem: str | None, dates, zone: str) -> list[dt.datetime]:
    if meridiem and not 1 <= hour <= 12:
        raise ProposalError("am/pm needs an hour from 1 to 12.")
    found = []
    for date in dates:
        for option in hour_options(hour, meridiem):
            instant = local_instant(date, option, minute, zone)
            if instant is not None:
                found.append(instant)
    return sorted(set(found))


def first_after(hour, minute, meridiem, after: dt.datetime, zone: str) -> dt.datetime:
    """The first occurrence of a clock time strictly after an instant, within a day."""
    tz = ZoneInfo(zone)
    began = after.astimezone(tz).replace(tzinfo=None)
    local = began.date()
    dates = [local - dt.timedelta(days=1), local, local + dt.timedelta(days=1)]
    # Compare wall times too, so an end that daylight saving skips cannot mean the next day's.
    found = [c for c in clock_candidates(hour, minute, meridiem, dates, zone)
             if after < c <= after + MAX_SPAN and c.astimezone(tz).replace(tzinfo=None) - began <= MAX_SPAN]
    if not found:
        raise ProposalError("That end time does not exist in the Reporting Time Zone on that date.")
    return found[0]


def resolve_date(value: str | None, sent_at: dt.datetime, zone: str) -> dt.date | None:
    if value is None:
        return None
    today = sent_at.astimezone(ZoneInfo(zone)).date()
    text = value.strip().lower()
    try:
        date = {"today": today, "yesterday": today - dt.timedelta(days=1)}.get(text) or dt.date.fromisoformat(text)
    except ValueError:
        raise ProposalError("date must be YYYY-MM-DD, today or yesterday.") from None
    if date > today:
        raise ProposalError("That date is in the future. Tracking changes can only cover now or earlier.")
    return date


class Point(BaseModel):
    """A stated instant: minutes before the message, or a clock time."""

    minutes_ago: int | None = None
    hour: int | None = None
    minute: int = 0
    meridiem: Meridiem | None = None

    @property
    def given(self) -> bool:
        return self.minutes_ago is not None or self.hour is not None

    def check(self, label: str):
        if self.minutes_ago is not None and self.hour is not None:
            raise ProposalError(f"Give either {label} minutes_ago or {label} hour, not both.")


def resolve_interval(start: Point, end: Point, duration: int | None, date: dt.date | None,
                     sent_at: dt.datetime, zone: str) -> tuple[dt.datetime, dt.datetime]:
    """A closed past interval from stated local times. ``date`` is the local date the interval starts on."""
    start.check("start")
    end.check("end")
    if not start.given:
        raise ProposalError("A backfill needs a start time (or a planned_block_id whose time it uses).")
    if end.given == (duration is not None):
        raise ProposalError("A backfill needs exactly one of an end time or duration_minutes.")

    def ending(begin: dt.datetime) -> dt.datetime:
        if duration is not None:
            return begin + dt.timedelta(minutes=duration)
        if end.minutes_ago is not None:
            return sent_at - dt.timedelta(minutes=end.minutes_ago)
        return first_after(end.hour, end.minute, end.meridiem, begin, zone)

    if start.minutes_ago is not None:
        begin = sent_at - dt.timedelta(minutes=start.minutes_ago)
        return begin, ending(begin)
    if date is not None:
        pairs = []
        for candidate in clock_candidates(start.hour, start.minute, start.meridiem, [date], zone):
            try:
                finish = ending(candidate)
            except ProposalError:
                continue
            if candidate < finish <= sent_at:
                pairs.append((candidate, finish))
        if not pairs:
            raise ProposalError("That interval does not end by now on that date. Tracking changes cannot reach the future.")
        return max(pairs)
    # No date: the most recent past interval, anchored on its end.
    if duration is not None:
        local = sent_at.astimezone(ZoneInfo(zone)).date()
        dates = [local - dt.timedelta(days=1), local]
        pairs = [(c, c + dt.timedelta(minutes=duration))
                 for c in clock_candidates(start.hour, start.minute, start.meridiem, dates, zone)
                 if c + dt.timedelta(minutes=duration) <= sent_at]
        if not pairs:
            raise ProposalError("That interval does not end by now. Tracking changes cannot reach the future.")
        return max(pairs)
    if end.minutes_ago is not None:
        finish = sent_at - dt.timedelta(minutes=end.minutes_ago)
    else:
        if end.meridiem and not 1 <= (end.hour or 0) <= 12:
            raise ProposalError("am/pm needs an hour from 1 to 12.")
        finish = resolve_time(StatedTime(hour=end.hour, minute=end.minute, meridiem=end.meridiem), sent_at, zone)
    local = finish.astimezone(ZoneInfo(zone)).date()
    begins = [c for c in clock_candidates(start.hour, start.minute, start.meridiem,
                                          [local - dt.timedelta(days=1), local], zone)
              if finish - MAX_SPAN <= c < finish]
    if not begins:
        raise ProposalError("The start must come before the end.")
    return max(begins), finish


def nearest(hour, minute, meridiem, anchor: dt.datetime, date: dt.date | None, zone: str) -> dt.datetime:
    """A clock time near a block's original instant: on ``date`` when given, else the nearest occurrence."""
    local = anchor.astimezone(ZoneInfo(zone)).date()
    dates = [date] if date else [local - dt.timedelta(days=1), local, local + dt.timedelta(days=1)]
    found = clock_candidates(hour, minute, meridiem, dates, zone)
    if not found:
        raise ProposalError("That time does not exist in the Reporting Time Zone on that date.")
    return min(found, key=lambda c: (abs(c - anchor), c))


# ------------------------------------------------------------------------------------------------- the proposal (wire)


class ProposalTaskType(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: int
    path: str


class ProposalTask(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: int
    title: str


class ProposalPlan(BaseModel):
    """The adopted Planned Block as seen when proposed; the client revalidates it against its snapshot."""

    model_config = ConfigDict(extra="forbid", strict=True)
    id: int
    start_at: str
    end_at: str
    name: str | None
    task_type: ProposalTaskType
    task: ProposalTask | None


class ProposalTarget(BaseModel):
    """The Actual Block a change applies to, as observed; a client applies only while it still matches."""

    model_config = ConfigDict(extra="forbid", strict=True)
    id: int
    start_at: str
    end_at: str | None
    name: str | None
    task_type: ProposalTaskType
    task: ProposalTask | None


class TrackingProposalV2(BaseModel):
    """Schema 2. ``action`` selects which fields apply; every instant is UTC."""

    model_config = ConfigDict(extra="forbid", strict=True)
    schema_version: Literal[2] = 2
    proposal_id: str
    action: Literal["track", "stop", "backfill", "edit", "split", "delete", "move_boundary"]
    infer_task_type: bool = False
    task_types: list[ProposalTaskType] = Field(max_length=4)
    block_name: str | None = None
    task: ProposalTask | None = None
    planned_block: ProposalPlan | None = None
    at: str | None = None
    start: str | None = None
    end: str | None = None
    note: str | None = Field(default=None, max_length=NOTE_LIMIT)
    note_mode: Literal["replace", "append"] | None = None
    clear: list[Literal["block_name", "note"]] = Field(default_factory=list)
    target: ProposalTarget | None = None
    next_target: ProposalTarget | None = None
    proposed_at: str
    expires_at: str
    reporting_timezone: str

    @field_validator("at", "start", "end", "proposed_at", "expires_at")
    @classmethod
    def utc(cls, value):
        if value is not None and dt.datetime.fromisoformat(value.replace("Z", "+00:00")).utcoffset() != dt.timedelta(0):
            raise ValueError("Instants must be UTC")
        return value

    @model_validator(mode="after")
    def shape(self):
        a = self.action
        live, ranged, change = a in ("track", "stop"), a == "backfill", a in ("edit", "split", "delete")
        types = len(self.task_types)
        if a == "move_boundary":
            left, right = self.target, self.next_target
            if (not left or not right or left.id == right.id or not left.end_at or not right.end_at or not self.at
                    or types or self.block_name is not None or self.task or self.planned_block or self.start or self.end
                    or self.note is not None or self.note_mode or self.clear):
                raise ValueError("A boundary move needs only two ended targets and an instant")
            start, edge, following, end, at = [dt.datetime.fromisoformat(value) for value in
                                               (left.start_at, left.end_at, right.start_at, right.end_at, self.at)]
            if not (start < edge == following < end and start < at < end and edge != at):
                raise ValueError("Move the shared edge inside two adjacent blocks")
            return self
        if self.next_target is not None:
            raise ValueError("Only a boundary move takes two targets")
        if a in ("track", "backfill") and not 1 <= types <= 4:
            raise ValueError("track and backfill need one to four Task Types")
        if a in ("stop", "delete") and types:
            raise ValueError("stop and delete take no Task Types")
        if a in ("edit", "split") and types > 1:
            raise ValueError("edit and split take at most one Task Type")
        if self.planned_block and (a not in ("track", "backfill") or types != 1 or
                                   self.task_types[0].id != self.planned_block.task_type.id):
            raise ValueError("Only track or backfill can adopt a Planned Block, using its Task Type")
        if (self.target is None) == change:
            raise ValueError("edit, split and delete need a target; other actions take none")
        if (self.start is not None or self.end is not None) and not (ranged or a == "edit"):
            raise ValueError("start/end belong to backfill or edit")
        if ranged and (self.start is None or self.end is None or self.start >= self.end):
            raise ValueError("A backfill needs a positive closed interval")
        if a == "split" and self.at is None:
            raise ValueError("A split needs its instant")
        if self.at is not None and not (live or a == "split"):
            raise ValueError("at belongs to track, stop or split")
        if a in ("stop", "delete") and (self.block_name or self.task or self.note):
            raise ValueError("stop and delete take no activity fields")
        if (self.note is None) != (self.note_mode is None) or (self.note_mode == "append" and a != "edit"):
            raise ValueError("note needs note_mode; only edit can append")
        if self.note is not None and a in ("track", "stop", "split", "delete"):
            raise ValueError("Supporting Notes belong to backfill or edit")
        if self.clear and a != "edit":
            raise ValueError("Only edit clears fields")
        if live and (self.start or self.end):
            raise ValueError("Live tracking uses at")
        return self


def validate_proposal(data: dict) -> dict:
    """Schema 1 or 2, whichever the event carries; the route stores and forwards the validated form."""
    from app.services.assistant_tracking import TrackingProposal

    if isinstance(data, dict) and data.get("schema_version") == 2:
        return TrackingProposalV2.model_validate(data).model_dump()
    return TrackingProposal.model_validate(data).model_dump()


# ------------------------------------------------------------------------------------------------- model arguments


class ProposeTrackingV2Args(ProposeTrackingArgs):
    """propose_tracking in schema 2 conversations: schema 1 arguments plus links and closed past intervals."""

    action: Literal["track", "stop", "backfill"]
    task_id: int | None = Field(default=None, description="Task ID from read_tasks to link (track/backfill).")
    planned_block_id: int | None = Field(default=None, description="Planned Block ID from read_activity to adopt (track/backfill).")
    date: str | None = Field(default=None, description="Backfill only: local start date, YYYY-MM-DD, today or yesterday.")
    end_minutes_ago: int | None = Field(default=None, ge=0, le=10080)
    end_hour: int | None = Field(default=None, ge=0, le=23)
    end_minute: int = Field(default=0, ge=0, le=59)
    end_meridiem: Meridiem | None = None
    duration_minutes: int | None = Field(default=None, ge=1, le=1440, description="Backfill only, instead of an end time.")
    note: str | None = Field(default=None, max_length=NOTE_LIMIT, description="Backfill only: Supporting Note the user dictated.")

    @model_validator(mode="before")
    @classmethod
    def flatten_end(cls, value):
        if isinstance(value, dict) and isinstance(value.get("end"), dict):
            end = value.pop("end")
            value = {**{f"end_{k}": v for k, v in end.items()}, **value}
        return value


class ProposeActualBlockChangeArgs(BaseModel):
    """Edit, split or delete one recorded Actual Block, or add to its Supporting Note."""

    model_config = ConfigDict(extra="ignore")
    action: Literal["edit", "split", "delete"]
    actual_block_id: int = Field(description="Actual Block ID from read_activity.")
    date: str | None = Field(default=None, description="Local date for the new start, only when moving it to another date.")
    start_hour: int | None = Field(default=None, ge=0, le=23)
    start_minute: int = Field(default=0, ge=0, le=59)
    start_meridiem: Meridiem | None = None
    end_hour: int | None = Field(default=None, ge=0, le=23)
    end_minute: int = Field(default=0, ge=0, le=59)
    end_meridiem: Meridiem | None = None
    at_hour: int | None = Field(default=None, ge=0, le=23, description="Split only: where the block divides.")
    at_minute: int = Field(default=0, ge=0, le=59)
    at_meridiem: Meridiem | None = None
    task_type_id: int | None = Field(None, gt=0, description="Omit to preserve, null to clear or give an existing ID.")
    task_type_path: str | None = Field(default=None, description="Edit: new Task Type. Split: Task Type after the split.")
    block_name: str | None = Field(default=None, max_length=500)
    clear_block_name: bool = False
    task_id: int | None = Field(default=None, description="Task ID from read_tasks to link.")
    note: str | None = Field(default=None, max_length=NOTE_LIMIT)
    note_mode: Literal["replace", "append"] = "replace"
    clear_note: bool = False


class BoundaryChangeArgs(ProposeActualBlockChangeArgs):
    action: Literal["edit", "split", "delete", "move_boundary"]
    next_actual_block_id: int | None = Field(default=None, description="Move boundary only: second Actual Block ID.")
    at_hour: int | None = Field(default=None, ge=0, le=23, description="Split or move_boundary: new dividing time.")


def arguments_schemas(context: dict) -> tuple[type[ProposeTrackingV2Args], type[ProposeActualBlockChangeArgs]]:
    """Offer existing Task Type Paths as the only allowed values, so the model cannot invent one."""
    paths = tuple(t["path"] for t in context["task_types"])
    change = BoundaryChangeArgs if context.get("tracking_boundary_v1") else ProposeActualBlockChangeArgs
    if not paths:
        return ProposeTrackingV2Args, change
    return (create_model("ProposeTrackingV2Args", __base__=ProposeTrackingV2Args,
                         task_type_paths=(list[Literal[paths]], Field(default_factory=list, max_length=4))),
            create_model("ProposeActualBlockChangeArgs", __base__=change,
                         task_type_path=(Literal[paths] | None, None)))


# ------------------------------------------------------------------------------------------------- validation helpers


def _type(db: Session, type_id: int) -> dict:
    row = db.get(TaskType, type_id)
    return {"id": row.id, "path": row.name}


def _paths(paths, context) -> tuple[list[dict], list[str]]:
    known = {t["path"].lower(): t for t in context["task_types"]}
    chosen, missing = [], []
    for path in paths:
        match = known.get(path.strip().lower())
        if match is None:
            missing.append(path)
        elif match not in chosen:
            chosen.append(match)
    return chosen, missing


def _task(db: Session, task_id: int, type_id: int | None, end: dt.datetime | None, *, current: int | None = None) -> Task:
    from app.services import actual_block_service as actuals

    task = db.get(Task, task_id)
    if task is None:
        raise ProposalError(f"No Task has ID {task_id}. Use an ID from read_tasks.")
    try:
        actuals.validate_item(db, type_id or task.task_type_id or _unspecified(db), task_id,
                              retrospective_end=end, allow_completed=task_id == current)
    except ValueError as error:
        raise ProposalError(f"{task.title}: {error}.") from None
    return task


def _unspecified(db: Session) -> int:
    row = db.scalar(select(TaskType).where(TaskType.name == "unspecified"))
    if row is None:
        raise ProposalError("Choose a Task Type Path; this Task has no Task Type.")
    return row.id


def _plan(db: Session, plan_id: int, zone: str) -> tuple[TimeBlock, dt.datetime, dt.datetime]:
    from app.services.planned_intervals import interval

    row = db.get(TimeBlock, plan_id)
    if row is None or row.lane != BlockLane.planned:
        raise ProposalError(f"No Planned Block has ID {plan_id}. Use a planned block ID from read_activity.")
    start, end = interval(row, zone)
    return row, start, end


def _plan_wire(db: Session, row: TimeBlock, start, end) -> dict:
    task = db.get(Task, row.task_id) if row.task_id else None
    return {"id": row.id, "start_at": stamp(start), "end_at": stamp(end), "name": row.name,
            "task_type": _type(db, row.task_type_id), "task": {"id": task.id, "title": task.title} if task else None}


def _overlaps(db: Session, start: dt.datetime, end: dt.datetime, zone: str, *, exclude: set[int] = frozenset()) -> None:
    rows = db.scalars(select(TimeBlock).where(
        TimeBlock.lane == BlockLane.actual, TimeBlock.start_at.is_not(None), TimeBlock.start_at < end,
        or_(TimeBlock.end_at.is_(None), TimeBlock.end_at > start)).order_by(TimeBlock.start_at))
    for row in rows:
        if row.id in exclude:
            continue
        name = row.name or db.get(TaskType, row.task_type_id).name
        until = "now (running)" if row.end_at is None else local_time(as_utc(row.end_at), zone)
        raise ProposalError(f"That time overlaps recorded Actual Block {row.id} ({name}, "
                            f"{local_time(as_utc(row.start_at), zone)} to {until}). Choose an Untracked Gap, "
                            "or propose an edit of that block first.")


def _target(db: Session, block_id: int) -> tuple[TimeBlock, dict]:
    row = db.get(TimeBlock, block_id)
    if row is None or row.lane != BlockLane.actual or row.start_at is None:
        raise ProposalError(f"No recorded Actual Block has ID {block_id}. Use an actual block ID from read_activity.")
    task = db.get(Task, row.task_id) if row.task_id else None
    return row, {"id": row.id, "start_at": stamp(as_utc(row.start_at)),
                 "end_at": stamp(as_utc(row.end_at)) if row.end_at else None, "name": row.name,
                 "task_type": _type(db, row.task_type_id), "task": {"id": task.id, "title": task.title} if task else None}


def _envelope(action: str, sent_at: dt.datetime, zone: str, **fields) -> dict:
    return TrackingProposalV2(proposal_id=str(uuid4()), action=action, proposed_at=stamp(sent_at),
                              expires_at=stamp(sent_at + EXPIRY), reporting_timezone=zone,
                              **{"task_types": [], **fields}).model_dump()


def _name(value: str | None) -> str | None:
    return (value or "").strip() or None


# ----------------------------------------------------------------------------------------------- propose_tracking (v2)


def propose(args: ProposeTrackingV2Args, sent_at: dt.datetime, context: dict, db: Session | None = None) -> dict:
    """Return {"proposal": ...} or {"error": ...} for the model; never persists."""
    try:
        if db is not None:
            return _propose(args, sent_at, context, db)
        with assistant_session(get_engine(), autoflush=False) as session:
            return _propose(args, sent_at, context, session)
    except ProposalError as error:
        return {"error": str(error)}


def _propose(args: ProposeTrackingV2Args, sent_at: dt.datetime, context: dict, db: Session) -> dict:
    zone = context["reporting_timezone"]
    if args.action == "stop":
        if args.task_id or args.planned_block_id or args.note or "task_type_id" in args.model_fields_set:
            raise ProposalError("Stop ends whatever is running; it takes no task_id, planned_block_id or note.")
        return _live("stop", args, sent_at, zone, [], db)
    chosen, missing = _paths(args.task_type_paths, context)
    explicit = "task_type_id" in args.model_fields_set
    if explicit:
        if args.task_type_paths:
            raise ProposalError("Use one category selector.")
        selected = db.get(TaskType, args.task_type_id or _unspecified(db))
        if not selected or selected.is_merged:
            raise ProposalError("Choose an existing Task Type.")
        chosen = [_type(db, selected.id)]
    if args.task_type_paths and not chosen:
        raise ProposalError(f"No existing Task Type matches {', '.join(missing)}. Ask the user which existing "
                            "Task Type to use; you cannot create Task Types.")
    plan = plan_start = plan_end = None
    if args.planned_block_id is not None:
        plan, plan_start, plan_end = _plan(db, args.planned_block_id, zone)
        if chosen and [t["id"] for t in chosen] != [plan.task_type_id]:
            raise ProposalError("An adopted Planned Block keeps its own Task Type; omit task_type_paths or choose its path.")
        if args.task_id is not None and args.task_id != plan.task_id:
            raise ProposalError("An adopted Planned Block keeps its own Task linkage; omit task_id.")
        chosen = [_type(db, plan.task_type_id)]
    infer = False
    if not chosen and not args.task_id and _name(args.block_name):
        chosen = [_type(db, _unspecified(db))]
        infer = True
    if args.action == "track":
        if args.note:
            raise ProposalError("Track takes no note; add a Supporting Note with an edit after it is recorded.")
        result = _live("track", args, sent_at, zone, chosen, db, plan=(plan, plan_start, plan_end))
    else:
        result = _backfill(args, sent_at, zone, chosen, db, plan=(plan, plan_start, plan_end))
    result["proposal"]["infer_task_type"] = infer
    if missing:
        result["ignored_paths"] = missing
    return result


def _live(action, args, sent_at, zone, chosen, db, plan=(None, None, None)) -> dict:
    if args.date or args.end_hour is not None or args.end_minutes_ago is not None or args.duration_minutes:
        raise ProposalError(f"{action} takes only a start time. Use action backfill for a closed past interval.")
    try:
        stated = args.stated_time()
    except ValueError:
        raise ProposalError("Give either minutes_ago or hour (with optional minute and meridiem), not both.") from None
    at = resolve_time(stated, sent_at, zone)
    if at is not None and at > sent_at:
        raise ProposalError("That time is in the future. Tracking can only start or stop now or earlier.")
    if action == "stop":
        return {"proposal": _envelope("stop", sent_at, zone, at=stamp(at) if at else None)}
    row, start, end = plan
    task = None
    if row is not None:
        if end <= (at or sent_at):
            raise ProposalError("That Planned Block has already ended. Use action backfill to record it.")
        if start.astimezone(ZoneInfo(zone)).date() != sent_at.astimezone(ZoneInfo(zone)).date():
            raise ProposalError("Live tracking can adopt only a Planned Block on Today.")
        task = db.get(Task, row.task_id) if row.task_id else None
    elif args.task_id is not None:
        task = _task(db, args.task_id, chosen[0]["id"] if len(chosen) == 1 else None, None)
        if not chosen:
            chosen = [_type(db, task.task_type_id or _unspecified(db))]
    if not chosen:
        raise ProposalError("Give the activity a descriptive block_name or link a Task or Planned Block.")
    if task is not None and len(chosen) > 1:
        raise ProposalError("A linked Task needs exactly one Task Type.")
    name = _name(args.block_name) or (row.name if row is not None else None) or (task.title if task else None)
    return {"proposal": _envelope("track", sent_at, zone, task_types=chosen, block_name=name, at=stamp(at) if at else None,
                                  task={"id": task.id, "title": task.title} if task else None,
                                  planned_block=_plan_wire(db, row, start, end) if row is not None else None)}


def _backfill(args, sent_at, zone, chosen, db, plan=(None, None, None)) -> dict:
    row, plan_start, plan_end = plan
    start_point = Point(minutes_ago=args.minutes_ago, hour=args.hour, minute=args.minute, meridiem=args.meridiem)
    end_point = Point(minutes_ago=args.end_minutes_ago, hour=args.end_hour, minute=args.end_minute, meridiem=args.end_meridiem)
    date = resolve_date(args.date, sent_at, zone)
    if row is not None and not start_point.given and not end_point.given and args.duration_minutes is None and date is None:
        start, end = plan_start, plan_end
        if end > sent_at:
            raise ProposalError("That Planned Block has not ended yet. Track it live, or give the times actually worked.")
    else:
        start, end = resolve_interval(start_point, end_point, args.duration_minutes, date, sent_at, zone)
    if end > sent_at:
        raise ProposalError("That interval ends in the future. Tracking changes can only cover now or earlier.")
    if end - start > MAX_SPAN:
        raise ProposalError("A single backfilled Actual Block can cover at most 24 hours.")
    if row is not None and not (plan_start < end and start < plan_end):
        raise ProposalError("The adopted Planned Block must overlap the backfilled interval.")
    _overlaps(db, start, end, zone)
    task = db.get(Task, row.task_id) if row is not None and row.task_id else None
    if row is None and args.task_id is not None:
        task = _task(db, args.task_id, chosen[0]["id"] if len(chosen) == 1 else None, end)
        if not chosen:
            chosen = [_type(db, task.task_type_id or _unspecified(db))]
    elif task is not None:
        _task(db, task.id, row.task_type_id, end)
    if not chosen:
        raise ProposalError("Give the activity a descriptive block_name or link a Task or Planned Block.")
    if task is not None and len(chosen) > 1:
        raise ProposalError("A linked Task needs exactly one Task Type.")
    name = _name(args.block_name) or (row.name if row is not None else None) or (task.title if task else None)
    note = _name(args.note)
    return {"proposal": _envelope("backfill", sent_at, zone, task_types=chosen, block_name=name, start=stamp(start), end=stamp(end),
                                  task={"id": task.id, "title": task.title} if task else None,
                                  planned_block=_plan_wire(db, row, plan_start, plan_end) if row is not None else None,
                                  note=note, note_mode="replace" if note else None)}


# ------------------------------------------------------------------------------------------ propose_actual_block_change


def propose_change(args: ProposeActualBlockChangeArgs, sent_at: dt.datetime, context: dict, db: Session | None = None) -> dict:
    try:
        if db is not None:
            return _change(args, sent_at, context, db)
        with assistant_session(get_engine(), autoflush=False) as session:
            return _change(args, sent_at, context, session)
    except ProposalError as error:
        return {"error": str(error)}


def _change(args: ProposeActualBlockChangeArgs, sent_at: dt.datetime, context: dict, db: Session) -> dict:
    zone = context["reporting_timezone"]
    row, target = _target(db, args.actual_block_id)
    start, end = as_utc(row.start_at), as_utc(row.end_at) if row.end_at else None
    running = end is None
    chosen = []
    if "task_type_id" in args.model_fields_set:
        selected = db.get(TaskType, args.task_type_id or _unspecified(db))
        if args.task_type_path or not selected or selected.is_merged:
            raise ProposalError("Choose one existing Task Type.")
        chosen = [_type(db, selected.id)]
    if args.task_type_path is not None:
        chosen, missing = _paths([args.task_type_path], context)
        if not chosen:
            raise ProposalError(f"No existing Task Type matches {args.task_type_path}; you cannot create Task Types.")
    fields_given = (chosen or args.block_name or args.clear_block_name or args.task_id is not None
                    or args.note is not None or args.clear_note)
    if args.action == "move_boundary":
        if (not context.get("tracking_boundary_v1") or not args.next_actual_block_id or args.at_hour is None
                or fields_given or args.date or args.start_hour is not None or args.end_hour is not None):
            raise ProposalError("Give both consecutive Actual Block IDs and only their new shared time.")
        following, next_target = _target(db, args.next_actual_block_id)
        if running or not following.end_at or end != as_utc(following.start_at) or following.id == row.id:
            raise ProposalError("Choose two adjacent ended Actual Blocks in chronological order.")
        finish = as_utc(following.end_at)
        at = first_after(args.at_hour, args.at_minute, args.at_meridiem, start, zone)
        if at == end or not start < at < finish <= sent_at or finish - at > MAX_SPAN:
            raise ProposalError("Move the shared edge inside the recorded pair, keeping both durations positive.")
        _overlaps(db, start, finish, zone, exclude={row.id, following.id})
        for record, observed in ((row, target), (following, next_target)):
            observed.update(start_at=as_utc(record.start_at).isoformat(), end_at=as_utc(record.end_at).isoformat())
        return {"proposal": _envelope("move_boundary", sent_at, zone, target=target, next_target=next_target, at=stamp(at))}
    if getattr(args, "next_actual_block_id", None) is not None:
        raise ProposalError("Only move_boundary takes a second Actual Block ID.")
    if args.action == "delete":
        if running:
            raise ProposalError("The running Actual Block cannot be deleted here. Propose stop, then delete it.")
        if fields_given or args.start_hour is not None or args.end_hour is not None or args.at_hour is not None:
            raise ProposalError("Delete takes only actual_block_id.")
        return {"proposal": _envelope("delete", sent_at, zone, target=target)}
    if args.action == "split":
        if running:
            raise ProposalError("Only an ended Actual Block can be split. Propose a switch for the running one.")
        if args.at_hour is None:
            raise ProposalError("A split needs at_hour (and at_minute) where the block divides.")
        if args.note is not None or args.clear_note or args.start_hour is not None or args.end_hour is not None:
            raise ProposalError("A split takes only its instant and the second part's task_type_path, block_name or task_id.")
        at = first_after(args.at_hour, args.at_minute, args.at_meridiem, start, zone)
        if not start + dt.timedelta(minutes=1) <= at <= end - dt.timedelta(minutes=1):
            raise ProposalError(f"The split time must fall inside the block ({local_time(start, zone)} to {local_time(end, zone)}).")
        type_id = chosen[0]["id"] if chosen else row.task_type_id
        task = _task(db, args.task_id, type_id, end, current=row.task_id) if args.task_id is not None else None
        return {"proposal": _envelope("split", sent_at, zone, target=target, at=stamp(at), task_types=chosen,
                                      block_name=_name(args.block_name),
                                      task={"id": task.id, "title": task.title} if task else None)}
    # edit
    if args.at_hour is not None:
        raise ProposalError("at_hour belongs to split. Use start_hour/end_hour to move an edge.")
    if args.block_name and args.clear_block_name or args.note is not None and args.clear_note:
        raise ProposalError("Either set or clear a field, not both.")
    date = resolve_date(args.date, sent_at, zone)
    if date is not None and args.start_hour is None:
        raise ProposalError("date applies to a new start time.")
    new_start = start if args.start_hour is None else nearest(args.start_hour, args.start_minute, args.start_meridiem, start, date, zone)
    new_end = end
    if args.end_hour is not None:
        if running:
            raise ProposalError("The running Actual Block has no end yet. Propose stop with a time instead.")
        new_end = first_after(args.end_hour, args.end_minute, args.end_meridiem, new_start, zone)
    elif not running and new_start >= end:
        raise ProposalError("The new start must come before the block's end. Give a new end time too.")
    if new_start > sent_at or (new_end is not None and new_end > sent_at):
        raise ProposalError("Times must be now or earlier.")
    if new_end is not None and (new_end <= new_start or new_end - new_start > MAX_SPAN):
        raise ProposalError("An Actual Block needs a positive interval of at most 24 hours.")
    times_changed = new_start != start or new_end != end
    if not (times_changed or fields_given):
        raise ProposalError("Nothing would change. Say what to change: times, Task Type, name, Task or Supporting Note.")
    if times_changed:
        _overlaps(db, new_start, new_end or INF, zone, exclude={row.id})
    type_id = chosen[0]["id"] if chosen else None
    task = None
    if args.task_id is not None:
        task = _task(db, args.task_id, type_id or row.task_type_id, new_end, current=row.task_id)
    note = args.note if args.note is None else args.note.strip()
    if note == "" and args.note is not None:
        raise ProposalError("Use clear_note to remove a Supporting Note.")
    clear = [field for field, flag in (("block_name", args.clear_block_name), ("note", args.clear_note)) if flag]
    return {"proposal": _envelope("edit", sent_at, zone, target=target, task_types=chosen,
                                  start=stamp(new_start) if new_start != start else None,
                                  end=stamp(new_end) if new_end is not None and new_end != end else None,
                                  block_name=_name(args.block_name), task={"id": task.id, "title": task.title} if task else None,
                                  note=note, note_mode=args.note_mode if note is not None else None, clear=clear)}


# ------------------------------------------------------------------------------------------------ model view and replay


def model_result(result: dict) -> dict:
    """What the model reads back: local times, never UTC, and never Supporting Note text it did not write."""
    if "proposal" not in result:
        return result
    p = result["proposal"]
    zone = p["reporting_timezone"]
    shown = {"action": p["action"]}
    if p.get("infer_task_type"):
        shown["classification"] = "After saving, Timebox may reuse a Task Type or create a broad category."
    if p["task_types"]:
        shown["task_types"] = [t["path"] for t in p["task_types"]]
    for key in ("block_name",):
        if p.get(key):
            shown[key] = p[key]
    if p.get("task"):
        shown["task"] = p["task"]["title"]
    if p.get("planned_block"):
        shown["planned_block"] = f"{p['planned_block']['id']} ({local_time(p['planned_block']['start_at'], zone)})"
    for key in ("start", "end"):
        if p.get(key):
            shown[key] = local_time(p[key], zone)
    if p["action"] in ("track", "stop"):
        shown["at"] = local_time(p["at"], zone) if p.get("at") else "the moment of confirmation"
    elif p.get("at"):
        shown["at"] = local_time(p["at"], zone)
    for key in ("target", "next_target"):
        if target := p.get(key):
            shown[key] = {"id": target["id"], "name": target["name"] or target["task_type"]["path"],
                          "start": local_time(target["start_at"], zone),
                          "end": local_time(target["end_at"], zone) if target["end_at"] else "running"}
    if p.get("note") is not None:
        shown["note"] = f"{p['note_mode']} Supporting Note ({len(p['note'])} characters)"
    if p.get("clear"):
        shown["clear"] = p["clear"]
    return {**result, "proposal": shown}


def _clock(value: str, zone: str) -> tuple[str, int, int]:
    local = dt.datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(ZoneInfo(zone))
    return local.date().isoformat(), local.hour, local.minute


def replay_proposal(proposal: dict, call_id: str) -> tuple[AIMessage, ToolMessage]:
    """A displayed schema 2 proposal in later model context, as the tool call that made it."""
    zone = proposal["reporting_timezone"]
    action = proposal["action"]
    if action in ("edit", "split", "delete", "move_boundary"):
        name = "propose_actual_block_change"
        args = {"action": action, "actual_block_id": proposal["target"]["id"]}
        if action == "move_boundary":
            args["next_actual_block_id"] = proposal["next_target"]["id"]
        if proposal.get("start"):
            args["date"], args["start_hour"], args["start_minute"] = _clock(proposal["start"], zone)
        if proposal.get("end"):
            _, args["end_hour"], args["end_minute"] = _clock(proposal["end"], zone)
        if proposal.get("at"):
            _, args["at_hour"], args["at_minute"] = _clock(proposal["at"], zone)
        if proposal["task_types"]:
            if proposal["task_types"][0]["path"] == "unspecified":
                args["task_type_id"] = None
            else:
                args["task_type_path"] = proposal["task_types"][0]["path"]
        if proposal.get("note") is not None:
            args.update(note=proposal["note"], note_mode=proposal["note_mode"])
        for field in proposal.get("clear", []):
            args[f"clear_{field}"] = True
    else:
        name = "propose_tracking"
        args = {"action": action}
        if proposal["task_types"] and not proposal.get("infer_task_type"):
            if proposal["task_types"][0]["path"] == "unspecified":
                args["task_type_id"] = None
            else:
                args["task_type_paths"] = [t["path"] for t in proposal["task_types"]]
        if proposal.get("at"):
            elapsed = dt.datetime.fromisoformat(proposal["proposed_at"]) - dt.datetime.fromisoformat(proposal["at"])
            args["minutes_ago"] = round(elapsed.total_seconds() / 60)
        if proposal.get("start"):
            args["date"], args["hour"], args["minute"] = _clock(proposal["start"], zone)
            _, args["end_hour"], args["end_minute"] = _clock(proposal["end"], zone)
        if proposal.get("planned_block"):
            args["planned_block_id"] = proposal["planned_block"]["id"]
        if proposal.get("note"):
            args["note"] = proposal["note"]
    if proposal.get("block_name"):
        args["block_name"] = proposal["block_name"]
    if proposal.get("task") and not proposal.get("planned_block"):
        args["task_id"] = proposal["task"]["id"]
    result = {**model_result({"proposal": proposal}), "status": "Shown to the user; it may not have been confirmed."}
    return (AIMessage("", tool_calls=[{"id": call_id, "name": name, "args": args}]),
            ToolMessage(json.dumps(result), tool_call_id=call_id))


PROMPT = """
Schema 2 tracking changes (all proposals; the user confirms each in the app, so never say a change was made):
- propose_tracking action "track" may set task_id (from read_tasks) to link a Task, or planned_block_id
  (from read_activity) to adopt that Planned Block; adopting uses the plan's Task Type, Task and name.
- propose_tracking action "backfill" records a closed past interval: start (minutes_ago or hour/minute/meridiem) and
  end (end_minutes_ago or end_hour/end_minute/end_meridiem) or duration_minutes, with optional date (the local start
  date: YYYY-MM-DD, today or yesterday). With planned_block_id and no times it records that Planned Block's time.
  Use backfill when the user says they did something earlier and it has ended; use track when it is still going.
  A backfill may include note only when the user dictates a Supporting Note.
- propose_actual_block_change edits a recorded Actual Block by actual_block_id from read_activity: action "edit"
  (new start/end clock times, task_type_path, block_name or clear_block_name, task_id, note with note_mode replace
  or append, or clear_note), "split" (at_hour/at_minute inside the block; task_type_path, block_name and task_id apply
  to the part after the split) or "delete". Read the day first to get the block ID; never guess IDs.
- Never propose overlapping recorded time; read_untracked_gaps lists the free stretches. If a tool returns an error,
  explain it or fix the arguments; do not claim a proposal exists.
- At most one Tracking Proposal per response, from either tracking tool."""


def tools(sent_at: dt.datetime, context: dict) -> list:
    """propose_tracking (schema 2) and propose_actual_block_change, bound to the message's sending instant."""
    import asyncio

    from langchain_core.tools import tool

    track_schema, change_schema = arguments_schemas(context)

    @tool("propose_tracking", args_schema=track_schema.model_json_schema(), response_format="content_and_artifact")
    async def propose_tracking(**arguments) -> tuple[str, dict]:
        """Propose tracking (optionally linked to a Task or adopting a Planned Block), stopping, or backfilling a
        closed past interval. The user must confirm it."""
        try:
            args = track_schema.model_validate(arguments)
        except ValueError:
            return json.dumps({"error": "Invalid tracking arguments."}), {}
        result = await asyncio.to_thread(propose, args, sent_at, context)
        return json.dumps(model_result(result)), result

    @tool("propose_actual_block_change", args_schema=change_schema.model_json_schema(), response_format="content_and_artifact")
    async def propose_actual_block_change(**arguments) -> tuple[str, dict]:
        """Propose editing, splitting or deleting one recorded Actual Block, including its Supporting Note.
        The user must confirm it."""
        try:
            args = change_schema.model_validate(arguments)
        except ValueError:
            return json.dumps({"error": "Invalid tracking arguments."}), {}
        result = await asyncio.to_thread(propose_change, args, sent_at, context)
        return json.dumps(model_result(result)), result

    return [propose_tracking, propose_actual_block_change]
