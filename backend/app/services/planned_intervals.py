"""Exact plan intervals, with wall-clock grid plans retained for ordinary Day planning.

An exact plan is one record even across midnight. Day positions are projections;
metadata edits never replace its instants with rounded display minutes.
"""
import datetime as dt
import math
from collections.abc import Iterator

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import contains_eager, joinedload, object_session

from app.core.time import get_zone
from app.models.activity import ActivityState
from app.models.day import Day
from app.models.time_block import BlockLane, TimeBlock


def utc(value):
    return value.replace(tzinfo=dt.UTC) if value.tzinfo is None else value.astimezone(dt.UTC)


def zone_name(db, fallback=None):
    from app.core.config import get_settings
    state = db.get(ActivityState, 1)
    return (state.reporting_timezone if state else None) or fallback or get_settings().app_timezone


def _wall_exists(naive, zone):
    """Return the UTC instant when this civil time occurs, else None.

    A spring-forward gap round-trips to a different clock, so it is not a real minute.
    """
    for fold in (0, 1):
        aware = naive.replace(tzinfo=zone, fold=fold)
        resolved = aware.astimezone(dt.UTC).astimezone(zone)
        if resolved.replace(tzinfo=None) == naive and resolved.utcoffset() == aware.utcoffset():
            return aware.astimezone(dt.UTC)
    return None


def _grid_instant(day, minutes, timezone):
    """Map a minute offset to an instant that stays ordered across a daylight-saving jump.

    A skipped civil time becomes the first later minute that does occur, so a plan
    drawn across the missing hour does not come back with its end before its start.
    Minute 1440 is the next local midnight.
    """
    zone = get_zone(timezone)
    if minutes >= 1440:
        return dt.datetime.combine(day + dt.timedelta(days=1), dt.time(), zone).astimezone(dt.UTC)
    hour, minute = divmod(int(minutes), 60)
    naive = dt.datetime(day.year, day.month, day.day, hour, minute)
    found = _wall_exists(naive, zone)
    if found is not None:
        return found
    cursor = naive
    for _ in range(180):
        cursor += dt.timedelta(minutes=1)
        found = _wall_exists(cursor, zone)
        if found is not None:
            return found
    return dt.datetime.combine(day + dt.timedelta(days=1), dt.time(), zone).astimezone(dt.UTC)


def interval(row, timezone):
    if row.start_at is not None:
        return utc(row.start_at), utc(row.end_at)
    return _grid_instant(row.day.date, row.start_minute, timezone), _grid_instant(row.day.date, row.end_minute, timezone)


def bounds(date, timezone):
    zone = get_zone(timezone)
    return dt.datetime.combine(date, dt.time(), zone).astimezone(dt.UTC), dt.datetime.combine(date + dt.timedelta(days=1), dt.time(), zone).astimezone(dt.UTC)


def rows(db):
    return list(db.scalars(select(TimeBlock).options(joinedload(TimeBlock.day)).where(TimeBlock.lane == BlockLane.planned).order_by(TimeBlock.id)))


def daily_minutes(
    db, first: dt.date, last: dt.date, timezone: str,
) -> Iterator[tuple[dt.date, float]]:
    start, _ = bounds(first, timezone)
    _, end = bounds(last, timezone)
    zone = get_zone(timezone)
    plans = db.scalars(
        select(TimeBlock).join(TimeBlock.day).options(contains_eager(TimeBlock.day)).where(
            TimeBlock.lane == BlockLane.planned,
            or_(
                and_(TimeBlock.start_at.is_(None), Day.date.between(first, last)),
                and_(TimeBlock.start_at < end, TimeBlock.end_at > start),
            ),
        )
    )
    for plan in plans:
        left, right = interval(plan, timezone)
        if plan.start_at is None:
            yield plan.day.date, max(0, (right - left).total_seconds() / 60)
            continue
        left, right = max(left, start), min(right, end)
        while left < right:
            date = left.astimezone(zone).date()
            _, day_end = bounds(date, timezone)
            split = min(right, day_end)
            yield date, (split - left).total_seconds() / 60
            left = split


def on_day(db, date, timezone):
    a, b = bounds(date, timezone)
    return sorted((p for p in rows(db) if interval(p, timezone)[0] < b and interval(p, timezone)[1] > a), key=lambda p: (interval(p, timezone)[0], p.id))


def positions(row, date, timezone):
    a, b = bounds(date, timezone)
    start, end = interval(row, timezone)
    left, right = max(a, start), min(b, end)
    zone = get_zone(timezone)
    def minute(value):
        local = value.astimezone(zone)
        return local.hour * 60 + local.minute + (local.second + local.microsecond / 1e6) / 60
    x = 0.0 if left == a else minute(left)
    y = 1440.0 if right == b else minute(right)
    # A second past a minute boundary still occupies that minute on the grid.
    if 0 < y < 1440:
        y = float(math.ceil(y - 1e-9))
    # A fall-back transition can repeat wall time. Keep the elapsed duration
    # authoritative even where the ordinary wall-clock timeline cannot expand it.
    return x, max(x, y), max(0, (right - left).total_seconds() / 60)


def project(row, date, timezone):
    from app.schemas.time_block import TimeBlockRead
    x, y, minutes = positions(row, date, timezone)
    start, end = interval(row, timezone)
    return TimeBlockRead.model_validate(row).model_copy(update={
        "start_minute": int(x), "end_minute": min(1440, int(y)),
        "start_position": x, "end_position": y, "duration_minutes": (end - start).total_seconds() / 60,
        "minutes_in_day": minutes,
        "start_at": start, "end_at": end,
    })


def set_interval(db, row, start, end, timezone):
    start, end = utc(start), utc(end)
    if end <= start:
        raise ValueError("Planned Block end must be after its start")
    zone = get_zone(timezone)
    first, last = start.astimezone(zone).date(), (end - dt.timedelta(microseconds=1)).astimezone(zone).date()
    day = db.scalar(select(Day).where(Day.date == first))
    if day is None:
        day = Day(date=first)
        db.add(day)
        db.flush()
    row.day = day
    row.start_at, row.end_at = start, end
    local = start.astimezone(zone)
    row.start_minute = local.hour * 60 + local.minute
    local_end = end.astimezone(zone)
    row.end_minute = 1440 if local_end.date() != first else local_end.hour * 60 + local_end.minute
    db.add(row)
    # Ensure Chronicle can discover every date occupied by this one plan.
    date = first
    while date <= last:
        if db.scalar(select(Day.id).where(Day.date == date)) is None:
            db.add(Day(date=date))
        date += dt.timedelta(days=1)
    db.flush()


def assert_no_overlap(db, start, end, timezone, exclude_ids=()):
    for other in rows(db):
        a, b = interval(other, timezone)
        if other.id not in exclude_ids and a < end and b > start:
            raise ValueError("Block overlaps another block in the same lane")


def grid_overlap(day, start, end, exclude_ids):
    db = object_session(day)
    if db is None:
        return False
    timezone = zone_name(db)
    midnight = dt.datetime.combine(day.date, dt.time(), get_zone(timezone))
    assert_no_overlap(db, (midnight + dt.timedelta(minutes=start)).astimezone(dt.UTC),
                      (midnight + dt.timedelta(minutes=end)).astimezone(dt.UTC), timezone, exclude_ids)
    return True
