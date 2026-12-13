"""Untracked Gaps for the Assistant: a read, never a write.

The rule is the one Day shows (Android ``ui/day/UntrackedGaps.kt``, see CONTEXT.md): a stretch of at least
15 minutes with no Actual Block, after the Day's first Actual Block and before the latest Actual Block's end or, on
Today, the current instant. Time before the first Actual Block and future dates never have one. Blocks crossing
midnight count inside each Day they touch, clipped to that Day, as Day draws them.
"""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_, select

from app.core.config import get_settings
from app.core.time import as_utc, utc_now
from app.db.session import get_engine
from app.models.time_block import BlockLane, TimeBlock
from app.services.activity_service import reporting_settings
from app.services.assistant_db import assistant_session
from app.services.assistant_plan import ReadWhen, resolve_when
from app.services.planned_intervals import bounds

MIN_GAP_MINUTES = 15
MAX_DAYS = 62


class ReadUntrackedGapsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    when: str | ReadWhen = Field(default="today", description="A date, named period or {start,end}, as read_activity.")


def day_gaps(blocks: list[tuple[dt.datetime, dt.datetime | None]], day_start: dt.datetime, day_end: dt.datetime,
             now: dt.datetime, today: bool) -> list[tuple[dt.datetime, dt.datetime]]:
    """Gaps inside one Day from Actual Block intervals (end None while running)."""
    clipped = sorted((max(start, day_start), min(end or now, day_end)) for start, end in blocks
                     if start < day_end and (end or now) > day_start and start <= now)
    if not clipped:
        return []
    gaps, cursor = [], clipped[0][0]
    minimum = dt.timedelta(minutes=MIN_GAP_MINUTES)
    for start, end in clipped:
        if start - cursor >= minimum:
            gaps.append((cursor, start))
        cursor = max(cursor, end)
    if today and min(now, day_end) - cursor >= minimum:
        gaps.append((cursor, min(now, day_end)))
    return gaps


def read_untracked_gaps(args: ReadUntrackedGapsArgs, now: dt.datetime | None = None) -> dict:
    now = now or utc_now()
    with assistant_session(get_engine(), autoflush=False) as db:
        zone = reporting_settings(db, get_settings()).app_timezone
        today = now.astimezone(ZoneInfo(zone)).date()
        try:
            first, last, weekdays = resolve_when(args.when, today)
        except (ValueError, TypeError, OverflowError) as error:
            return {"error": f"Invalid when selection: {error}. Use a date, named period, or start/end dates."}
        if (last - first).days + 1 > MAX_DAYS:
            return {"error": f"Untracked Gaps cover at most {MAX_DAYS} days per read. Shorten the range."}
        last_past = min(last, today)
        days = []
        if first <= last_past:
            range_start, _ = bounds(first, zone)
            _, range_end = bounds(last_past, zone)
            rows = db.execute(select(TimeBlock.start_at, TimeBlock.end_at).where(
                TimeBlock.lane == BlockLane.actual, TimeBlock.start_at.is_not(None), TimeBlock.start_at < range_end,
                or_(TimeBlock.end_at.is_(None), TimeBlock.end_at > range_start))).all()
            blocks = [(as_utc(start), as_utc(end) if end else None) for start, end in rows]
            day = first
            while day <= last_past:
                if weekdays is None or day.weekday() in weekdays:
                    a, b = bounds(day, zone)
                    gaps = day_gaps(blocks, a, b, now, day == today)
                    days.append({"date": day.isoformat(), "gaps": [
                        {"start_at": s.astimezone(ZoneInfo(zone)).isoformat(), "end_at": e.astimezone(ZoneInfo(zone)).isoformat(),
                         "minutes": int((e - s).total_seconds() // 60)} for s, e in gaps],
                        "untracked_minutes": sum(int((e - s).total_seconds() // 60) for s, e in gaps)})
                day += dt.timedelta(days=1)
        return {"kind": "untracked_gaps", "reporting_timezone": zone, "read_at": now.isoformat(),
                "start": first.isoformat(), "end": last.isoformat(), "minimum_gap_minutes": MIN_GAP_MINUTES,
                "days": days, "future_dates_excluded": last > today,
                "rule": "Gaps start after each date's first Actual Block and end at its latest Actual Block's end, "
                        "or now on Today. Dates without Actual Blocks have no Untracked Gaps."}


PROMPT = """
Use read_untracked_gaps for Untracked Gaps (stretches of at least 15 minutes without an Actual Block, after that
date's first Actual Block) over a date or range of up to 62 days; when takes the same values as read_activity.
It returns times only, never cards. A date with no Actual Blocks has no gaps, which does not mean it was fully tracked."""


def read_untracked_gaps_tool():
    """The LangChain tool, built lazily so this module stays importable without the agent stack."""
    import asyncio
    import json

    from langchain_core.tools import tool

    @tool("read_untracked_gaps", args_schema=ReadUntrackedGapsArgs)
    async def read_untracked_gaps_call(**arguments) -> dict:
        """Read Untracked Gaps (15+ minutes without an Actual Block) for a date or range, without writes."""
        try:
            return await asyncio.to_thread(read_untracked_gaps, ReadUntrackedGapsArgs.model_validate(arguments))
        except Exception:
            raise RuntimeError("Untracked Gaps could not be read. Please retry.") from None

    read_untracked_gaps_call.handle_validation_error = lambda error: json.dumps(
        {"error": "Invalid read_untracked_gaps arguments: " + "; ".join(e["msg"] for e in error.errors())})
    return read_untracked_gaps_call
