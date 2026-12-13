from __future__ import annotations

import datetime as dt
from collections import defaultdict

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.time import as_utc, get_zone, utc_now
from app.models.battle_plan import Task, TaskStatus
from app.models.day import Day
from app.models.time_block import BlockLane, TimeBlock
from app.schemas.day import ChronicleDayRead, ChronicleMonthRead
from app.services import actual_block_service, planned_intervals


def read_month(
    db: Session, first: dt.date, settings: Settings, *,
    now: dt.datetime | None = None, include_planned_minutes: bool = False,
) -> ChronicleMonthRead:
    """Return every date with saved activity in one reporting-zone month."""
    zone = get_zone(settings.app_timezone)
    now = now or utc_now()
    today = now.astimezone(zone).date()
    next_month = (first.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    last_visible = min(today, next_month - dt.timedelta(days=1))
    result = ChronicleMonthRead(month=first.strftime("%Y-%m"), today=today, days=[])
    if last_visible < first:
        return result

    start_utc = dt.datetime.combine(first, dt.time.min, tzinfo=zone).astimezone(dt.UTC)
    end_utc = dt.datetime.combine(
        last_visible + dt.timedelta(days=1), dt.time.min, tzinfo=zone
    ).astimezone(dt.UTC)
    counts: dict[dt.date, list[int]] = defaultdict(lambda: [0, 0])
    planned_minutes: dict[dt.date, float] = defaultdict(float)
    legacy_actual_dates = db.scalars(
        select(Day.date).join(Day.time_blocks).where(
            Day.date.between(first, last_visible), TimeBlock.lane == BlockLane.actual,
            TimeBlock.start_at.is_(None),
        )
    )
    for date in legacy_actual_dates:
        counts[date][1] += 1

    for date, minutes in planned_intervals.daily_minutes(db, first, last_visible, settings.app_timezone):
        counts[date][0] += 1
        planned_minutes[date] += minutes

    candidate_actual_dates: set[dt.date] = set()
    intervals = db.execute(
        select(TimeBlock.start_at, TimeBlock.end_at).where(
            TimeBlock.lane == BlockLane.actual,
            TimeBlock.start_at.is_not(None),
            TimeBlock.start_at < end_utc,
            or_(TimeBlock.end_at.is_(None), TimeBlock.end_at > start_utc),
        )
    ).all()
    for start_at, end_at in intervals:
        end = min(as_utc(end_at) if end_at is not None else now, now, end_utc)
        start = max(as_utc(start_at), start_utc)
        if end <= start:
            continue
        date = start.astimezone(zone).date()
        last = (end - dt.timedelta(microseconds=1)).astimezone(zone).date()
        while date <= last:
            candidate_actual_dates.add(date)
            date += dt.timedelta(days=1)

    projections = {
        date: actual_block_service.project_actual_blocks_for_day(db, date, settings, now=now)
        for date in candidate_actual_dates
    }
    for date, actual in projections.items():
        if actual.actual_blocks:
            counts[date][1] += len(actual.actual_blocks)

    completed_dates = {
        as_utc(completed_at).astimezone(zone).date()
        for (completed_at,) in db.execute(
            select(Task.completed_at).where(
                Task.status == TaskStatus.completed,
                Task.completed_at.is_not(None),
                Task.deleted_at.is_(None),
                Task.completed_at >= start_utc,
                Task.completed_at < end_utc,
            )
        )
    }

    dates = sorted(set(counts) | completed_dates)
    result.days = [
        ChronicleDayRead(
            date=date,
            planned_count=counts[date][0],
            planned_minutes=planned_minutes[date] if include_planned_minutes else None,
            actual_count=counts[date][1],
            has_completion=date in completed_dates,
            actual_blocks=projections[date].actual_blocks if date in projections else [],
        )
        for date in dates
        if first <= date <= last_visible
    ]
    return result
