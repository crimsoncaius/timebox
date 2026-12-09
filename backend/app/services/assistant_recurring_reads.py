"""Read rules and date-specific projections without synchronizing recurring work."""
from __future__ import annotations

import datetime as dt
from typing import Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.orm import load_only, selectinload

from app.models.battle_plan import RecurrenceOccurrence, RecurringTemplate, Task
from app.services.recurrence.common import _json_list
from app.services.recurrence.windows import iter_windows


class ReadModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ChecklistItem(ReadModel):
    id: int
    title: str
    position: int
    track_as_habit: bool


class PreplanningSlot(ReadModel):
    key: str
    weekday: int | None
    start_minute: int
    end_minute: int


class UpcomingPeriod(ReadModel):
    kind: Literal["occurrence", "quota_period"]
    start: str
    end: str
    saved_task_id: int | None


class SeriesProjection(ReadModel):
    id: int
    kind: Literal["recurring_series"]
    availability: Literal["available", "unavailable"]
    title: str | None = None
    task_type_id: int | None = None
    urgency: Literal["low", "medium", "high"] | None = None
    importance: Literal["low", "medium", "high"] | None = None
    status: Literal["active", "paused", "ended"] | None = None
    mode: Literal["scheduled", "quota"] | None = None
    frequency: Literal["daily", "weekly", "monthly"] | None = None
    interval: int | None = None
    weekdays: list[int] | None = None
    month_day: int | None = None
    quota_count: int | None = None
    start_date: str | None = None
    generation_start_date: str | None = None
    end_date: str | None = None
    cycle_limit: int | None = None
    keep_unfinished_overdue: bool | None = None
    track_as_habit: bool | None = None
    preplanning_mode: str | None = None
    checklist_items: list[ChecklistItem] | None = None
    preplanning_slots: list[PreplanningSlot] | None = None
    upcoming: list[UpcomingPeriod] | None = None


def matching_series(args, title_pattern):
    query = select(RecurringTemplate.id)
    if args.series_ids:
        query = query.where(RecurringTemplate.id.in_(args.series_ids))
    if args.series_status:
        query = query.where(RecurringTemplate.status == args.series_status)
    if args.query:
        query = query.where(func.lower(RecurringTemplate.title).like(title_pattern(args.query), escape="\\"))
    return query.order_by(RecurringTemplate.position, RecurringTemplate.id)


def _upcoming(db, series, dates, today):
    start, end = (dt.date.fromisoformat(value) for value in (dates.start, dates.end))
    start = max(start, today, series.generation_start_date)
    if start >= end or series.status.value != "active":
        return []
    saved = {record.occurrence_key: record for record in db.execute(
        select(RecurrenceOccurrence.occurrence_key, RecurrenceOccurrence.task_id,
               RecurrenceOccurrence.suppressed, RecurrenceOccurrence.skipped,
               Task.deleted_at, Task.archived_at, Task.status)
        .outerjoin(Task, Task.id == RecurrenceOccurrence.task_id)
        .where(RecurrenceOccurrence.template_id == series.id, RecurrenceOccurrence.cycle_start >= start,
               RecurrenceOccurrence.cycle_start < end)
    )}
    result = []
    for window in iter_windows(series, end - dt.timedelta(days=1)):
        if window.start < start:
            continue
        record = saved.get(window.key)
        if record and (record.suppressed or record.skipped or record.deleted_at or record.archived_at or record.status == "completed"):
            continue
        result.append({"kind": "occurrence" if series.mode.value == "scheduled" else "quota_period",
                       "start": window.start.isoformat(), "end": window.end.isoformat(),
                       "saved_task_id": record.task_id if record else None})
    return result


def project_series(db, identities, args, today, title_pattern):
    ids = [item["id"] for item in identities]
    eligible = matching_series(args, title_pattern).where(RecurringTemplate.id.in_(ids))
    series_by_id = {row.id: row for row in db.scalars(
        select(RecurringTemplate).where(RecurringTemplate.id.in_(eligible))
        .options(load_only(RecurringTemplate.id, RecurringTemplate.title, RecurringTemplate.task_type_id,
                           RecurringTemplate.urgency, RecurringTemplate.importance, RecurringTemplate.track_as_habit,
                           RecurringTemplate.mode, RecurringTemplate.status, RecurringTemplate.frequency,
                           RecurringTemplate.interval, RecurringTemplate.weekdays_json, RecurringTemplate.month_day,
                           RecurringTemplate.quota_count, RecurringTemplate.start_date, RecurringTemplate.generation_start_date,
                           RecurringTemplate.end_date, RecurringTemplate.cycle_limit,
                           RecurringTemplate.keep_unfinished_overdue, RecurringTemplate.preplanning_mode),
                 selectinload(RecurringTemplate.checklist_items), selectinload(RecurringTemplate.preplanning_slots))
    )}
    rows = []
    for identity in ids:
        row = series_by_id.get(identity)
        if row is None:
            rows.append({"id": identity, "kind": "recurring_series", "availability": "unavailable"})
            continue
        item = {"id": row.id, "kind": "recurring_series", "availability": "available", "title": row.title, "task_type_id": row.task_type_id,
                "urgency": row.urgency.value if row.urgency else None,
                "importance": row.importance.value if row.importance else None, "track_as_habit": row.track_as_habit,
                "status": row.status.value, "mode": row.mode.value, "frequency": row.frequency.value,
                "interval": row.interval, "weekdays": _json_list(row.weekdays_json), "month_day": row.month_day,
                "quota_count": row.quota_count, "start_date": row.start_date.isoformat(),
                "generation_start_date": row.generation_start_date.isoformat(),
                "end_date": row.end_date.isoformat() if row.end_date else None, "cycle_limit": row.cycle_limit,
                "keep_unfinished_overdue": row.keep_unfinished_overdue, "preplanning_mode": row.preplanning_mode,
                "checklist_items": [{"id": i.id, "title": i.title, "position": i.position, "track_as_habit": i.track_as_habit}
                                    for i in row.checklist_items],
                "preplanning_slots": [{"key": s.slot_key, "weekday": s.weekday, "start_minute": s.start_minute,
                                       "end_minute": s.end_minute} for s in row.preplanning_slots if s.removed_at is None]}
        if args.upcoming:
            item["upcoming"] = _upcoming(db, row, args.upcoming, today)
        rows.append(item)
    return rows
