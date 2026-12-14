"""Internal Assistant reads of saved calendars, goal evidence and recording state.

Chronicle is a date index. The routine calendar reuses the app's saved completion
and projection read without synchronizing due work. Current Activity reads the
definitive running Actual Block without initializing state or advancing check-ins.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from langchain_core.tools import tool
from pydantic import Field, StringConstraints
from sqlalchemy.orm import joinedload

from app.core.config import get_settings
from app.core.time import as_utc, utc_now
from app.db.session import get_engine
from app.models.battle_plan import Task
from app.models.time_block import TimeBlock
from app.services import actual_block_service, chronicle_service, time_goals
from app.services.assistant_db import assistant_session
from app.services.assistant_domain_reads import goal_summary, resolve_week
from app.services.assistant_domain_tools import current_context
from app.services.assistant_task_intents import TimeIntent, resolve_time
from app.services.assistant_tasks import SavedId, Strict
from app.services.planned_recording import overlapping_actuals
from app.services.recurrence.calendar import read_calendar
from app.services.reporting import reporting_settings

BLOCK_PAGE_SIZE = 50
Month = Annotated[str, StringConstraints(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")]
Date = Annotated[str, StringConstraints(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")]
OffsetInstant = Annotated[str, StringConstraints(
    pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(:[0-9]{2}(\.[0-9]{1,6})?)?(Z|[+-]([01][0-9]|2[0-3]):[0-5][0-9])$",
)]


class MonthArgs(Strict):
    month: Literal["this_month", "last_month"] | Month = Field(
        default="this_month", description="this_month, last_month, or YYYY-MM in the Reporting Time Zone.",
    )


class RoutineCalendarArgs(MonthArgs):
    template_id: SavedId = Field(description="Saved Recurring Task Series ID from read_tasks mode=series.")


class GoalPeriodArgs(Strict):
    goal_id: SavedId = Field(description="Saved Time Goal ID from read_time_goals.")
    anchor: Literal["today", "yesterday"] | Date = Field(
        default="today", description="today, yesterday, or any YYYY-MM-DD inside the requested Time Goal Period.",
    )
    week: Literal["this_week", "last_week"] | Date | None = Field(
        default=None, description="Calendar Week for daily totals. Defaults to the week containing anchor.",
    )
    offset: int = Field(default=0, ge=0, description="Block offset, using the previous page's next_offset.")


class RecordingOverlapArgs(Strict):
    start: TimeIntent | OffsetInstant
    end: TimeIntent | OffsetInstant


def _first_of_month(value, today):
    first = today.replace(day=1)
    if value == "this_month":
        return first
    if value == "last_month":
        return (first - dt.timedelta(days=1)).replace(day=1)
    return dt.date.fromisoformat(value + "-01")


def _local_stamp(value, zone):
    return as_utc(value).astimezone(zone).isoformat() if value is not None else None


def _chronicle_month(db, args, settings, now):
    zone = ZoneInfo(settings.app_timezone)
    first = _first_of_month(args.month, now.astimezone(zone).date())
    result = chronicle_service.read_month(db, first, settings, now=now)
    return {"kind": "chronicle_month", "read_at": now.isoformat(), "reporting_timezone": zone.key,
            **result.model_dump(mode="json", exclude={"days": {"__all__": {"actual_blocks"}}})}


def _routine_calendar(db, args, settings, now):
    zone = ZoneInfo(settings.app_timezone)
    today = now.astimezone(zone).date()
    month = _first_of_month(args.month, today)
    result = read_calendar(db, args.template_id, month, settings, today=today)
    return {"kind": "routine_calendar", "read_at": now.isoformat(), "reporting_timezone": zone.key,
            "template_id": args.template_id, "requested_month": month.isoformat(), **result.model_dump(mode="json")}


def _goal_period(db, args, settings, now):
    zone = ZoneInfo(settings.app_timezone)
    today = now.astimezone(zone).date()
    if args.anchor == "today":
        anchor = today
    elif args.anchor == "yesterday":
        anchor = today - dt.timedelta(days=1)
    else:
        anchor = dt.date.fromisoformat(args.anchor)
    week = time_goals.monday(resolve_week(args.week, today) if args.week else anchor)
    goal = time_goals.get(db, args.goal_id)
    result = time_goals.read_goal(db, goal, anchor, week, zone.key, now)
    summary = goal_summary(result, today)
    stop = args.offset + BLOCK_PAGE_SIZE
    blocks = result.period.blocks[args.offset:stop]
    summary["period"].update(
        duration_seconds=result.period.duration_seconds,
        blocks=[{"id": block.id, "name": block.name, "task_type": block.task_type,
                 "start_at": _local_stamp(block.start_at, zone), "end_at": _local_stamp(block.end_at, zone),
                 "credited_seconds": block.credited_seconds} for block in blocks],
        next_offset=stop if stop < len(result.period.blocks) else None,
    )
    return {"kind": "time_goal_period", "read_at": now.isoformat(), "reporting_timezone": zone.key,
            "anchor": anchor.isoformat(), "week_start": week.isoformat(), **summary}


def _current_activity(db, args, settings, now):
    activity = actual_block_service.get_active_actual_block(db)
    zone = ZoneInfo(settings.app_timezone)
    return {"kind": "current_activity", "server_at": now.isoformat(), "server_local_at": _local_stamp(now, zone),
            "reporting_timezone": zone.key,
            "current": {"id": activity.id, "name": activity.name,
                        "task_type": {"id": activity.task_type_id, "path": activity.task_type.name},
                        "task": {"id": activity.task.id, "title": activity.task.title} if activity.task else None,
                        "start_at": _local_stamp(activity.start_at, zone),
                        "running_seconds": max(0, int((now - activity.start_at).total_seconds()))}
            if activity else None}


def _resolve_point(point, anchor, zone):
    if isinstance(point, str):
        return dt.datetime.fromisoformat(point).astimezone(dt.UTC)
    return resolve_time(point.model_dump(), anchor, zone.key)


def _recording_overlap(db, args, settings, now, *, sent_at, sent_zone):
    zone = ZoneInfo(settings.app_timezone)
    anchor = as_utc(sent_at) if sent_at else now
    # Use the same message time and zone as the Assistant's proposal tools.
    intent_zone = ZoneInfo(sent_zone) if sent_zone else zone
    start = _resolve_point(args.start, anchor, intent_zone)
    end = _resolve_point(args.end, anchor, intent_zone)
    if start >= end:
        raise ValueError("The recording start must come before the end.")
    if end > min(anchor, now):
        raise ValueError("A recording interval cannot include future time.")
    query = overlapping_actuals(start, end).options(
        joinedload(TimeBlock.task_type), joinedload(TimeBlock.task).load_only(Task.id, Task.title),
    ).limit(BLOCK_PAGE_SIZE + 1)
    conflicts = list(db.scalars(query))
    return {"kind": "recording_overlap", "read_at": now.isoformat(), "reporting_timezone": zone.key,
            "start_at": _local_stamp(start, zone), "end_at": _local_stamp(end, zone),
            "has_overlap": bool(conflicts), "more_conflicts": len(conflicts) > BLOCK_PAGE_SIZE,
            "conflicts": [{"id": block.id, "name": block.name, "task_type": block.task_type.name,
                           "task": {"id": block.task.id, "title": block.task.title} if block.task else None,
                           "start_at": _local_stamp(block.start_at, zone), "end_at": _local_stamp(block.end_at, zone),
                           "overlap_seconds": (min(end, as_utc(block.end_at) if block.end_at else end)
                                               - max(start, as_utc(block.start_at))).total_seconds(),
                           "running": block.end_at is None} for block in conflicts[:BLOCK_PAGE_SIZE]]}


def _read(function, args, **kwargs):
    with assistant_session(get_engine(), autoflush=False) as db:
        settings = reporting_settings(db, get_settings())
        try:
            return function(db, args, settings, utc_now(), **kwargs)
        except ValueError as error:
            return {"error": str(error)}
        except OverflowError:
            return {"error": "The requested date or time is outside the supported calendar."}


@tool("read_chronicle_month", args_schema=MonthArgs)
async def read_chronicle_month_tool(**arguments) -> dict:
    """Read the Chronicle month index: saved Days with plans, actuals or completions."""
    return await asyncio.to_thread(_read, _chronicle_month, MonthArgs.model_validate(arguments))


@tool("read_routine_calendar", args_schema=RoutineCalendarArgs)
async def read_routine_calendar_tool(**arguments) -> dict:
    """Read a saved Recurring Task Series' calendar month with saved completions and projected dates."""
    return await asyncio.to_thread(_read, _routine_calendar, RoutineCalendarArgs.model_validate(arguments))


@tool("read_time_goal_period", args_schema=GoalPeriodArgs)
async def read_time_goal_period_tool(**arguments) -> dict:
    """Read a saved Time Goal Period and its contributing Actual Blocks with credited time."""
    return await asyncio.to_thread(_read, _goal_period, GoalPeriodArgs.model_validate(arguments))


@tool("read_current_activity", args_schema=Strict)
async def read_current_activity_tool(**arguments) -> dict:
    """Read the saved Current Activity and the server clock, including when nothing is running."""
    return await asyncio.to_thread(_read, _current_activity, Strict.model_validate(arguments))


@tool("check_recording_overlap", args_schema=RecordingOverlapArgs)
async def check_recording_overlap_tool(**arguments) -> dict:
    """Check whether a past recording interval intersects saved Actual Blocks, including a running block."""
    context = current_context() or {}
    return await asyncio.to_thread(_read, _recording_overlap, RecordingOverlapArgs.model_validate(arguments),
                                   sent_at=context.get("sent_at"), sent_zone=context.get("zone"))


READ_TOOLS = (read_chronicle_month_tool, read_routine_calendar_tool, read_time_goal_period_tool,
              read_current_activity_tool, check_recording_overlap_tool)
for read_tool in READ_TOOLS:
    read_tool.handle_validation_error = lambda error: json.dumps(
        {"error": "Invalid read arguments: " + "; ".join(e["msg"] for e in error.errors())})


PROMPT = """
Use read_chronicle_month for the Chronicle month index of dates with saved plans, actuals or completions.
For block details on those dates use read_activity. Month accepts this_month, last_month or YYYY-MM.
Use read_routine_calendar for a saved Recurring Task Series' month, with template_id from read_tasks mode=series.
Calendar completions are saved facts; upcoming dates are projections. The returned month can differ from requested_month
when the app clamps it to the routine's calendar range. State the returned month if it differs.
Use read_time_goal_period when the user asks what contributed to a Time Goal. Use goal_id from read_time_goals
and anchor a date in the requested Time Goal Period. Use the returned period dates and credited_seconds for its totals.
Use end_date for the date when the goal itself ends. Describe the selected period using period.start and period.end.
Set week separately when the user asks for daily totals in another Calendar Week. If next_offset is present,
use it for more blocks or report that the block list is partial.
Use read_current_activity for current tracking state, its Running Time or the server clock. A null current means
the server has no running Actual Block. Unsynced device activity may differ. Use server_local_at for the local clock.
Use check_recording_overlap to check a past interval against saved Actual Blocks. For relative endpoints use
{kind:"relative_minutes",minutes:-15} for 15 minutes before the message or minutes:0 for now. Use
{date:{kind:"absolute",date:"YYYY-MM-DD"},local_time:"HH:MM",utc_offset:"-04:00"} for local clock times;
date can also be the day_offset or weekday DateIntent. Supply utc_offset only when known. An explicit ISO timestamp
with UTC offset is also accepted. Resolve ambiguous local times with the user. Boundaries that only touch do not
overlap. If more_conflicts is true, mention the additional conflicts and narrow the interval for a complete list.
Treat the check as read-only evidence at read_at. Any recording still goes through its confirmation flow.
These tools produce text evidence.
"""
