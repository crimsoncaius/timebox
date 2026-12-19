"""Actual-time reporting, clipped once before aggregation into the type hierarchy."""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, joinedload

from app.models.time_block import BlockLane, TimeBlock
from app.schemas.trends import TrendNode, TrendsRead
from app.services import planned_intervals


def actual_segments(db: Session, start: dt.date, end: dt.date, timezone: str, now: dt.datetime):
    """Yield each Actual Block's credited interval, split at Reporting Time Zone midnight."""
    zone = ZoneInfo(timezone)
    def midnight(date):
        return dt.datetime.combine(date, dt.time(), zone).astimezone(dt.UTC)
    def utc(value):
        return value.replace(tzinfo=dt.UTC) if value.tzinfo is None else value.astimezone(dt.UTC)

    lower = midnight(start)
    upper = min(midnight(end + dt.timedelta(days=1)), now)
    if upper > lower:
        records = db.scalars(select(TimeBlock).options(joinedload(TimeBlock.task_type)).where(
            TimeBlock.lane == BlockLane.actual, TimeBlock.start_at < upper,
            or_(TimeBlock.end_at.is_(None), TimeBlock.end_at > lower),
        )).all()
        for record in records:
            left = max(utc(record.start_at), lower)
            right = min(utc(record.end_at) if record.end_at else now, upper)
            while left < right:
                day = left.astimezone(zone).date()
                boundary = min(midnight(day + dt.timedelta(days=1)), right)
                yield record, day, left, boundary
                left = boundary


def report(db: Session, start: dt.date, end: dt.date, timezone: str, now: dt.datetime) -> TrendsRead:
    zone = ZoneInfo(timezone)
    today = now.astimezone(zone).date()
    planned_minutes: dict[dt.date, float] = defaultdict(float)
    if start <= today:
        for day, minutes in planned_intervals.daily_minutes(db, start, min(end, today), timezone):
            planned_minutes[day] += minutes
    direct = defaultdict(lambda: defaultdict(float))
    for record, day, left, right in actual_segments(db, start, end, timezone, now):
        direct[record.task_type.name][day] += (right - left).total_seconds()
    nodes = {}
    for path, days in direct.items():
        segments = path.split('/')
        for depth in range(1, len(segments) + 1):
            prefix = '/'.join(segments[:depth])
            if prefix not in nodes:
                nodes[prefix] = TrendNode(path=prefix, name=segments[depth - 1], duration_seconds=0,
                                         direct_seconds=0, days={}, direct_days={})
            node = nodes[prefix]
            for day, seconds in days.items():
                node.days[day] = node.days.get(day, 0) + seconds
                node.duration_seconds += seconds
        nodes[path].direct_days = dict(days)
        nodes[path].direct_seconds = sum(days.values())
    roots = []
    for path, node in nodes.items():
        if '/' in path:
            nodes[path.rsplit('/', 1)[0]].children.append(node)
        else:
            roots.append(node)
    def sort(children):
        children.sort(key=lambda node: (-node.duration_seconds, node.path))
        for node in children:
            sort(node.children)
    sort(roots)
    has_recorded_time = bool(roots) or db.scalar(select(TimeBlock.id).where(
        TimeBlock.lane == BlockLane.actual, TimeBlock.start_at < now,
        or_(TimeBlock.end_at.is_(None), TimeBlock.end_at > TimeBlock.start_at),
    ).limit(1)) is not None
    return TrendsRead(has_recorded_time=has_recorded_time, start=start, end=end, today=today, timezone=timezone, captured_at=now,
                      duration_seconds=sum(n.duration_seconds for n in roots), types=roots,
                      planned_minutes=planned_minutes)
