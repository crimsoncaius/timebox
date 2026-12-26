from __future__ import annotations

import datetime as dt
from collections import Counter
from collections.abc import Callable

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, selectinload

from app.core.config import Settings
from app.core.time import get_zone, isoformat_with_timezone, now_in_tz, today_in_tz, utc_now
from app.models.battle_plan import (
    RecurringPlannedBlockRealization,
    RecurringPlannedBlockState,
    Task,
)
from app.models.day import Day
from app.models.task_type import TaskType
from app.models.time_block import BlockLane, TimeBlock
from app.schemas.day import (
    DayListItem,
    DayMeta,
    DayPreviewRead,
    DayRead,
    DaySummaryRead,
    DaySummaryRow,
    PlanningPlacementCreate,
)
from app.schemas.time_block import PlannedBlockCreate, PlannedBlockRead, TimeBlockPatch, TimeBlockRead
from app.services import activity_selection, actual_block_service, planned_intervals, task_type_service
from app.services.recurrence.protection import protect_task_occurrence
from app.services.recurrence.task_overrides import record_task_overrides
from app.services.task_queries import task_select

MIN_PLANNED_BLOCK_MINUTES = 1
DAY_END = 24 * 60  # 1440


def _assert_schedulable_task(task: Task, *, allow_completed: bool) -> None:
    if task.archived_at is not None or task.deleted_at is not None:
        raise ValueError("Only active tasks can be scheduled")
    if task.parent_id is not None and task.recurrence_kind != "quota_session":
        raise ValueError("Subtasks cannot be scheduled")
    if task.recurrence_kind == "quota_parent":
        raise ValueError("Schedule quota sessions individually")
    if task.status.value == "completed" and not allow_completed:
        raise ValueError("Completed Tasks cannot receive new Planned Blocks")


def _touch_day(day: Day) -> None:
    day.updated_at = utc_now()


def _validate_minutes(start: int, end: int) -> None:
    if not (0 <= start < end <= DAY_END):
        raise ValueError("Invalid range: require 0 <= start < end <= 1440")
    if end - start < MIN_PLANNED_BLOCK_MINUTES:
        raise ValueError(
            f"Planned Blocks must be at least {MIN_PLANNED_BLOCK_MINUTES} minutes"
        )


def _active_task(
    db: Session,
    task_id: int | None,
    *,
    for_update: bool = False,
    allow_completed: bool = False,
) -> Task | None:
    if task_id is None:
        return None
    task = db.execute(
        task_select(task_id, for_update=for_update)
    ).scalar_one_or_none()
    if task is None:
        raise ValueError("Task not found")
    _assert_schedulable_task(task, allow_completed=allow_completed)
    return task


def _resolve_planned_block_task_type(
    db: Session,
    *,
    task: Task | None,
    requested_task_type_id: int | None,
) -> TaskType:
    """Resolve the Task Type behind the Planned Block creation interface.

    Explicit values remain valid for older callers and intentional overrides. New
    linked-task callers can omit the value: the Battle Plan Task's Task Type wins,
    with one canonical fallback for untyped tasks.
    """

    return _requested_planned_type(db, task, requested_task_type_id) or task_type_service.get_or_create_unspecified(db)


def _requested_planned_type(db: Session, task: Task | None, type_id: int | None) -> TaskType | None:
    if type_id is None and task is not None:
        type_id = task.task_type_id
    if type_id is None:
        return None
    task_type = task_type_service.get_task_type(db, type_id)
    if task_type is None:
        raise ValueError("Task type not found")
    return task_type


def _validate_recurrence_schedule(task: Task | None, day: Day) -> None:
    if task is None:
        return
    if task.recurrence_kind == "quota_parent":
        raise ValueError("Schedule quota sessions individually")
    if task.recurrence_kind == "quota_session" and task.quota_period_start is not None:
        if day.date < task.quota_period_start:
            raise ValueError("Quota sessions cannot be scheduled before their period starts")
        if task.quota_period_end is not None and day.date > task.quota_period_end:
            raise ValueError("Quota sessions cannot be scheduled after their period ends")


def _intervals_overlap(a0: int, a1: int, b0: int, b1: int) -> bool:
    """[a0,a1) and [b0,b1) overlap if not disjoint."""
    return not (a1 <= b0 or b1 <= a0)


def _lane_blocks(
    day: Day,
    lane: BlockLane,
    exclude_id: int | None = None,
    exclude_ids: set[int] | None = None,
) -> list[TimeBlock]:
    excluded = set(exclude_ids or ())
    if exclude_id is not None:
        excluded.add(exclude_id)
    return [
        b
        for b in day.time_blocks
        if b.lane == lane and b.id not in excluded
    ]


def _assert_no_overlap(
    day: Day,
    lane: BlockLane,
    start: int,
    end: int,
    exclude_id: int | None = None,
    exclude_ids: set[int] | None = None,
) -> None:
    if lane == BlockLane.planned and planned_intervals.grid_overlap(day, start, end, set(exclude_ids or ()) | ({exclude_id} if exclude_id else set())):
        return
    for other in _lane_blocks(
        day, lane, exclude_id=exclude_id, exclude_ids=exclude_ids
    ):
        if _intervals_overlap(start, end, other.start_minute, other.end_minute):
            raise ValueError("Block overlaps another block in the same lane")


def get_day_by_date(db: Session, d: dt.date) -> Day | None:
    stmt = (
        select(Day)
        .where(Day.date == d)
        .options(
            selectinload(Day.time_blocks).selectinload(TimeBlock.task_type),
            selectinload(Day.time_blocks).selectinload(TimeBlock.task),
            selectinload(Day.time_blocks).selectinload(TimeBlock.completion_actuals),
        )
    )
    return db.execute(stmt).scalar_one_or_none()


def create_day(db: Session, d: dt.date) -> Day:
    if db.get_bind().dialect.name == "postgresql":
        # An absent date cannot be locked. Let the unique index arbitrate the
        # first insert, then lock the winner before validating any intervals.
        db.execute(pg_insert(Day).values(date=d).on_conflict_do_nothing(constraint="uq_days_date"))
        return db.scalars(select(Day).where(Day.date == d).with_for_update()).one()
    day = Day(date=d)
    db.add(day)
    db.flush()
    db.refresh(day)
    return day


def get_or_create_day(db: Session, d: dt.date) -> Day:
    day = get_day_by_date(db, d)
    if day is None:
        day = create_day(db, d)
        db.commit()
        db.refresh(day)
        day = get_day_by_date(db, d)
        assert day is not None
    return day


def to_day_read(db: Session, day: Day, settings: Settings) -> DayRead:
    preview = build_day_preview(db, day, day.date, settings)
    actual = actual_block_service.project_actual_blocks_for_day(db, day.date, settings)
    meta = _day_meta(settings)
    return DayRead(
        id=day.id,
        date=day.date,
        created_at=day.created_at,
        updated_at=day.updated_at,
        time_blocks=preview.time_blocks,
        planned_blocks=preview.planned_blocks,
        actual_blocks=actual.actual_blocks,
        planned_minutes=preview.planned_minutes,
        actual_minutes=actual.actual_minutes,
        meta=meta,
    )


def read_day(db: Session, day: Day | None, d: dt.date, settings: Settings) -> DayRead:
    """Render an unsaved date without changing storage."""
    if day is not None:
        return to_day_read(db, day, settings)
    preview = build_day_preview(db, None, d, settings)
    return DayRead(id=None, created_at=None, updated_at=None, **preview.model_dump())


def planner_window(db: Session, dates: list[dt.date], settings: Settings) -> tuple[list[DayRead], list[int]]:
    """Load the grid and crossing exact intervals once for the entire sync window."""
    if not dates:
        return [], []
    zone = settings.app_timezone
    start = planned_intervals.bounds(min(dates), zone)[0]
    end = planned_intervals.bounds(max(dates), zone)[1]
    by_date = {d.date: d for d in db.scalars(select(Day).where(Day.date.in_(dates)))}
    blocks = list(db.scalars(
        select(TimeBlock).join(TimeBlock.day).where(
            TimeBlock.lane == BlockLane.planned,
            (Day.date.in_(dates) & TimeBlock.start_at.is_(None))
            | ((TimeBlock.start_at < end) & (TimeBlock.end_at > start)),
        ).options(selectinload(TimeBlock.day), selectinload(TimeBlock.task_type),
                  selectinload(TimeBlock.task), selectinload(TimeBlock.completion_actuals))
    ))
    online = [b.id for b in blocks if b.start_at or b.google_calendar]
    intervals = [(b, *planned_intervals.interval(b, zone)) for b in blocks]
    result = []
    for date in dates:
        a, b = planned_intervals.bounds(date, zone)
        selected = [row for row, left, right in intervals if left < b and right > a]
        selected.sort(key=lambda row: (planned_intervals.interval(row, zone)[0], row.id))
        day = by_date.get(date)
        preview = build_day_preview(db, day, date, settings, window_blocks=selected)
        result.append(DayRead(id=day.id if day else None, created_at=day.created_at if day else None,
                              updated_at=day.updated_at if day else None, **preview.model_dump()))
    return result, online


def build_day_preview(
    db: Session,
    day: Day | None,
    d: dt.date,
    settings: Settings,
    *, window_blocks: list[TimeBlock] | None = None,
) -> DayPreviewRead:
    """Return a renderable day without materialising a missing date."""

    if day is None or window_blocks is not None:
        blocks: list[TimeBlock] = []
    else:
        blocks = sorted(day.time_blocks, key=lambda b: (b.lane.value, b.start_minute, b.id))

    planned = window_blocks if window_blocks is not None else planned_intervals.on_day(db, d, settings.app_timezone)
    projected = [planned_intervals.project(p, d, settings.app_timezone) for p in planned]
    actual = actual_block_service.project_actual_blocks_for_day(db, d, settings)

    return DayPreviewRead(
        date=d,
        time_blocks=sorted([*[TimeBlockRead.model_validate(b) for b in blocks if b.lane != BlockLane.planned], *projected], key=lambda b: (b.lane, b.start_minute, b.id)),
        planned_blocks=[PlannedBlockRead.model_validate(block).model_copy(update={"start_minute": projection.start_minute, "end_minute": projection.end_minute}) for block, projection in zip(planned, projected, strict=True)],
        actual_blocks=actual.actual_blocks,
        planned_minutes=int(sum(p.minutes_in_day for p in projected)),
        actual_minutes=actual.actual_minutes,
        meta=_day_meta(settings),
    )


def _day_meta(settings: Settings) -> DayMeta:
    tz_name = settings.app_timezone
    return DayMeta(
        timezone=tz_name,
        today=today_in_tz(tz_name),
        server_now_iso=isoformat_with_timezone(now_in_tz(tz_name)),
    )


def build_day_summary(
    db: Session, day: Day | None, d: dt.date, settings: Settings
) -> DaySummaryRead:
    """Aggregate a day's blocks into planned/actual totals and per-task-type rows.

    `day` may be None for a date that was never opened; that yields an empty summary
    rather than creating the day, so viewing the review does not add it to the archive.
    """
    planned_by_type: dict[int, int] = {}
    actual_by_type: dict[int, int] = {}
    names: dict[int, str] = {}

    blocks = [b for b in (day.time_blocks if day else []) if b.lane != BlockLane.planned]
    blocks += planned_intervals.on_day(db, d, settings.app_timezone)
    for block in blocks:
        if block.start_minute is None or block.end_minute is None:
            continue
        minutes = planned_intervals.positions(block, d, settings.app_timezone)[2] if block.lane == BlockLane.planned else block.end_minute - block.start_minute
        names[block.task_type_id] = block.task_type.name
        bucket = planned_by_type if block.lane == BlockLane.planned else actual_by_type
        bucket[block.task_type_id] = bucket.get(block.task_type_id, 0) + minutes

    definitive_actual = actual_block_service.project_actual_blocks_for_day(db, d, settings)
    for projection in definitive_actual.actual_blocks:
        block = projection.actual_block
        names[block.task_type_id] = block.task_type.name
        actual_by_type[block.task_type_id] = (
            actual_by_type.get(block.task_type_id, 0) + projection.duration_minutes
        )

    rows = [
        DaySummaryRow(
            task_type_id=type_id,
            task_type_name=names[type_id],
            planned_minutes=int(planned_by_type.get(type_id, 0)),
            actual_minutes=actual_by_type.get(type_id, 0),
        )
        for type_id in names
    ]
    # Busiest first, so the review screen leads with where the day actually went.
    rows.sort(
        key=lambda r: (-(r.actual_minutes + r.planned_minutes), r.task_type_name.lower())
    )

    return DaySummaryRead(
        date=d,
        planned_minutes=int(sum(planned_by_type.values())),
        actual_minutes=sum(actual_by_type.values()),
        rows=rows,
        meta=_day_meta(settings),
    )


def to_day_list_item(
    db: Session, day: Day, block_count: int, settings: Settings
) -> DayListItem:
    actual = actual_block_service.project_actual_blocks_for_day(db, day.date, settings)
    return DayListItem(
        id=day.id,
        date=day.date,
        updated_at=day.updated_at,
        block_count=block_count + len(actual.actual_blocks),
        actual_blocks=actual.actual_blocks,
    )


def _day_block_select(day_id: int, block_id: int, *, for_update: bool = False):
    stmt = (
        select(TimeBlock)
        .where(TimeBlock.id == block_id, (TimeBlock.day_id == day_id) | ((TimeBlock.lane == BlockLane.planned) & TimeBlock.start_at.is_not(None)))
        .limit(1)
    )
    # An overnight plan can change under the other date's lock after this
    # Day loaded it. Use the row returned by FOR UPDATE for the time check.
    return stmt.with_for_update().execution_options(populate_existing=True) if for_update else stmt


def get_block(
    db: Session,
    day: Day,
    block_id: int,
    *,
    for_update: bool = False,
) -> TimeBlock | None:
    block = db.execute(
        _day_block_select(day.id, block_id, for_update=for_update)
    ).scalar_one_or_none()
    if block is not None and block.lane == BlockLane.planned and block.start_at is not None:
        timezone = planned_intervals.zone_name(db)
        a, b = planned_intervals.bounds(day.date, timezone)
        start, end = planned_intervals.interval(block, timezone)
        if start >= b or end <= a:
            return None
    return block


def _mark_generated_planned_block(
    db: Session,
    block: TimeBlock,
    state: RecurringPlannedBlockState,
) -> None:
    realization = db.execute(
        select(RecurringPlannedBlockRealization)
        .where(RecurringPlannedBlockRealization.planned_block_id == block.id)
        .with_for_update()
    ).scalar_one_or_none()
    if realization is None:
        return
    realization.state = state
    if state == RecurringPlannedBlockState.deleted:
        realization.planned_block = None


def try_create_generated_planned_block(
    db: Session,
    *,
    date: dt.date,
    task: Task,
    start_minute: int,
    end_minute: int,
) -> TimeBlock | None:
    """Create one generated Planned Block inside the caller's transaction.

    A conflicting slot is unavailable, so callers receive ``None`` and can retain
    ownership of any higher-level reconciliation policy.
    """

    _validate_minutes(start_minute, end_minute)
    day = get_day_by_date(db, date)
    if day is None:
        day = create_day(db, date)
    else:
        day = db.execute(
            select(Day)
            .where(Day.id == day.id)
            .options(selectinload(Day.time_blocks))
            .execution_options(populate_existing=True)
            .with_for_update()
        ).scalar_one()
    try:
        _assert_no_overlap(day, BlockLane.planned, start_minute, end_minute)
    except ValueError:
        return None
    task_type = _resolve_planned_block_task_type(
        db,
        task=task,
        requested_task_type_id=None,
    )
    block = TimeBlock(
        day=day,
        lane=BlockLane.planned,
        task_type_id=task_type.id,
        task_id=task.id,
        start_minute=start_minute,
        end_minute=end_minute,
    )
    db.add(block)
    db.flush()
    _touch_day(day)
    return block


def try_update_generated_planned_blocks(
    db: Session,
    updates: list[tuple[TimeBlock, int, int]],
) -> set[int]:
    """Move peer generated Planned Blocks without treating peers as conflicts."""

    for _, start_minute, end_minute in updates:
        _validate_minutes(start_minute, end_minute)
    updated_ids: set[int] = set()
    day_ids = sorted({block.day_id for block, _, _ in updates})
    for day_id in day_ids:
        day_updates = [update for update in updates if update[0].day_id == day_id]
        peer_block_ids = {block.id for block, _, _ in day_updates}
        day = db.execute(
            select(Day)
            .where(Day.id == day_id)
            .options(selectinload(Day.time_blocks))
            .execution_options(populate_existing=True)
            .with_for_update()
        ).scalar_one()
        for block, start_minute, end_minute in day_updates:
            try:
                _assert_no_overlap(
                    day,
                    BlockLane.planned,
                    start_minute,
                    end_minute,
                    exclude_ids=peer_block_ids,
                )
            except ValueError:
                continue
            block.start_minute = start_minute
            block.end_minute = end_minute
            updated_ids.add(block.id)
        if any(block.id in updated_ids for block, _, _ in day_updates):
            _touch_day(day)
    return updated_ids


def _lock_schedule(db: Session, *dates: dt.date) -> dict[dt.date, Day]:
    # Lock in calendar order even for opposite moves. A route may have loaded
    # the old blocks before waiting, so refresh them after acquiring each lock.
    days = {}
    for date in sorted(set(dates)):
        day = db.scalar(
            select(Day).where(Day.date == date).with_for_update()
            .options(selectinload(Day.time_blocks))
            .execution_options(populate_existing=True)
        )
        days[date] = day or create_day(db, date)
    return days


def create_time_block(
    db: Session, date: dt.date, body: PlannedBlockCreate, *, commit: bool = True,
    interval: tuple[dt.datetime, dt.datetime] | None = None,
) -> TimeBlock:
    """Create a wall-clock plan, or an exact one on ``date`` when its minutes cannot express ``interval``."""
    if interval is None:
        _validate_minutes(body.start_minute, body.end_minute)
    task = _active_task(db, body.task_id, for_update=True)
    # Keep creation of a missing Day in the block transaction. An earlier
    # commit would reset the change history source before the first write.
    day = _lock_schedule(db, date)[date]
    if interval is None:
        _assert_no_overlap(day, body.lane, body.start_minute, body.end_minute)
    else:
        timezone = planned_intervals.zone_name(db)
        planned_intervals.assert_no_overlap(db, *interval, timezone)
    _validate_recurrence_schedule(task, day)
    from app.services.task_type_inference import agent, preview_id
    clear = agent(db) and "task_type_id" in body.model_fields_set and body.task_type_id is None
    task_type = _resolve_planned_block_task_type(
        db,
        task=None if clear else task,
        requested_task_type_id=preview_id(db, body),
    )
    note_val = (body.note or "").strip() or None
    block = TimeBlock(
        day_id=day.id,
        lane=body.lane,
        task_type_id=task_type.id,
        task_id=body.task_id,
        name=body.name,
        note=note_val,
        start_minute=body.start_minute,
        end_minute=body.end_minute,
    )
    db.add(block)
    if interval is not None:
        planned_intervals.set_interval(db, block, *interval, timezone)
    if task is None and body.lane == BlockLane.planned:
        from app.services.task_type_inference import enqueue
        enqueue(db, block, body)
    if task is not None and body.lane == BlockLane.planned:
        task.ready_to_plan = False
        record_task_overrides(task, {"ready_to_plan"})
        protect_task_occurrence(db, task)
    _touch_day(day)
    db.commit() if commit else db.flush()
    db.refresh(block)
    db.refresh(day)
    return block


def _planning_session_tasks(db, placements, *, lock=False):
    task_ids = [placement.task_id for placement in placements]
    if len(task_ids) != len(set(task_ids)):
        raise ValueError("Each task can only be planned once per session")

    query = select(Task).where(Task.id.in_(task_ids)).order_by(Task.id)
    tasks = {task.id: task for task in db.scalars(query.with_for_update() if lock else query)}
    if len(tasks) != len(task_ids):
        raise ValueError("Task not found")
    for task in tasks.values():
        _assert_schedulable_task(task, allow_completed=False)
    return tasks


def _validate_planning_session(db, placements, tasks):
    zone = planned_intervals.zone_name(db)
    staged_intervals: list[tuple[dt.datetime, dt.datetime]] = []
    resolved: list[tuple[PlanningPlacementCreate, Task, TaskType | None]] = []
    for placement in placements:
        _validate_minutes(placement.start_minute, placement.end_minute)
        task = tasks[placement.task_id]
        if task.is_blocked:
            raise ValueError(f"Task {task.id} is blocked")
        _validate_recurrence_schedule(task, Day(date=placement.date))
        from app.services.task_type_inference import agent
        clear = (agent(db) or "inference_commit" in db.info) and "task_type_id" in placement.model_fields_set and placement.task_type_id is None
        task_type = _requested_planned_type(db, None if clear else task, placement.task_type_id)
        start, end = planned_intervals.grid_interval(
            placement.date, placement.start_minute, placement.end_minute, zone,
        )
        planned_intervals.assert_no_overlap(db, start, end, zone)
        if any(start < right and left < end for left, right in staged_intervals):
            raise ValueError("Planned tasks overlap each other")
        staged_intervals.append((start, end))
        resolved.append((placement, task, task_type))
    return resolved


def preview_planning_session(db, placements):
    """Validate and resolve placements without creating Days or the neutral Task Type."""
    return _validate_planning_session(db, placements, _planning_session_tasks(db, placements))


def commit_planning_session(
    db: Session,
    placements: list[PlanningPlacementCreate],
    *, commit: bool = True,
) -> list[Day]:
    """Atomically turn one Plan-mode session into linked Planned blocks."""
    tasks = _planning_session_tasks(db, placements, lock=True)
    days: dict[dt.date, Day] = {}
    for date in sorted({placement.date for placement in placements}):
        day = db.execute(
            select(Day).where(Day.date == date).with_for_update()
        ).scalar_one_or_none()
        days[date] = day or create_day(db, date)

    try:
        for placement, task, task_type in _validate_planning_session(db, placements, tasks):
            day = days[placement.date]
            if task_type is None:
                task_type = task_type_service.get_or_create_unspecified(db)
            db.add(
                TimeBlock(
                    day_id=day.id,
                    lane=BlockLane.planned,
                    task_type_id=task_type.id,
                    task_id=task.id,
                    note=None,
                    start_minute=placement.start_minute,
                    end_minute=placement.end_minute,
                )
            )
            task.ready_to_plan = False
            record_task_overrides(task, {"ready_to_plan"})
            protect_task_occurrence(db, task)
            _touch_day(day)
        db.commit() if commit else db.flush()
    except Exception:
        db.rollback()
        raise

    committed: list[Day] = []
    for date in sorted(days):
        day = get_day_by_date(db, date)
        assert day is not None
        committed.append(day)
    return committed


def patch_time_block(
    db: Session, day: Day, block_id: int, patch: TimeBlockPatch,
    *, commit: bool = True,
    check_locked: Callable[[TimeBlock | None], None] | None = None,
) -> TimeBlock:
    activity_selection.lock_if_enabled(db)
    data = patch.model_dump(exclude_unset=True)
    exact_interval = (data.pop("start_at"), data.pop("end_at")) if "start_at" in data else None
    target_date = data.pop("date", None) or day.date
    target_task = None
    if "task_id" in data:
        target_task = _active_task(
            db, data["task_id"], for_update=True, allow_completed=True
        )
    timezone = planned_intervals.zone_name(db)
    # Lock every date the new interval covers so its overlap check holds there too.
    covered = planned_intervals.local_dates(*exact_interval, timezone) if exact_interval else []
    target_day = _lock_schedule(db, day.date, target_date, *covered)[target_date]
    # Task eligibility is locked before Planned; correspondence mutations then
    # retain the Planned -> Actual order.
    block = get_block(db, day, block_id, for_update=True)
    if check_locked:
        check_locked(block)
    if block is None:
        raise ValueError("Block not found")
    if {"name", "task_id", "task_type_id"} & data.keys():
        block.inference_token = None
    if target_date != day.date and block.lane != BlockLane.planned:
        raise ValueError("Only Planned Blocks can move to another Day")
    from app.services.google_calendar import linked
    google = linked(db, block.id)
    if google and (exact_interval is not None or "name" in data and data["name"] != block.name or target_date != day.date or "start_minute" in data or "end_minute" in data):
        raise ValueError("Change Google meeting names and times in Google Calendar.")
    original_item = (block.task_type_id, block.task_id)
    exact = block.lane == BlockLane.planned and block.start_at is not None
    if exact_interval is not None:
        if block.lane != BlockLane.planned:
            raise ValueError("Only Planned Blocks can take an exact interval")
        # This also converts a grid plan into one exact record, even across midnight.
        planned_intervals.assert_no_overlap(db, *exact_interval, timezone, {block.id})
        planned_intervals.set_interval(db, block, *exact_interval, timezone)
        exact = True
        target_day = block.day
        target_date = target_day.date
    elif exact and (target_date != day.date or "start_minute" in data or "end_minute" in data):
        a, b = planned_intervals.interval(block, timezone)
        projection = planned_intervals.project(block, day.date, timezone)
        midnight = dt.datetime.combine(target_date, dt.time(), get_zone(timezone))
        changed_start = "start_minute" in data and data["start_minute"] != projection.start_minute
        changed_end = "end_minute" in data and data["end_minute"] != projection.end_minute
        if target_date != day.date:
            delta = target_date - day.date
            a = (a.astimezone(get_zone(timezone)) + delta).astimezone(dt.UTC)
            b = (b.astimezone(get_zone(timezone)) + delta).astimezone(dt.UTC)
        if changed_start and changed_end and data["start_minute"] - projection.start_minute == data["end_minute"] - projection.end_minute:
            delta = dt.timedelta(minutes=data["start_minute"] - projection.start_minute)
            a, b = a + delta, b + delta
        else:
            if changed_start:
                a = (midnight + dt.timedelta(minutes=data["start_minute"])).astimezone(dt.UTC)
            if changed_end:
                b = (midnight + dt.timedelta(minutes=data["end_minute"])).astimezone(dt.UTC)
        if b <= a:
            raise ValueError("Planned Block end must be after its start")
        planned_intervals.assert_no_overlap(db, a, b, timezone, {block.id})
        planned_intervals.set_interval(db, block, a, b, timezone)
    if block.lane == BlockLane.planned and block.task_id is not None:
        protect_task_occurrence(db, block.task_id)
    start = data.get("start_minute", block.start_minute)
    end = data.get("end_minute", block.end_minute)
    if not exact and (target_date != day.date or "start_minute" in data or "end_minute" in data):
        _validate_minutes(start, end)
        _assert_no_overlap(target_day, block.lane, start, end, exclude_id=block.id)
    if "task_type_id" in data:
        tid = task_type_service.resolve_task_type_id(db, data["task_type_id"])
        if tid is None:
            tid = task_type_service.get_or_create_unspecified(db).id
        if task_type_service.get_task_type(db, tid) is None:
            raise ValueError("Task type not found")
        block.inference_token = None
        block.task_type_id = tid
    if target_date != day.date or "task_id" in data:
        _validate_recurrence_schedule(
            target_task if "task_id" in data else block.task,
            target_day,
        )
    if "task_id" in data:
        if target_task is not None and block.lane == BlockLane.planned:
            target_task.ready_to_plan = False
            record_task_overrides(target_task, {"ready_to_plan"})
            protect_task_occurrence(db, target_task)
    if (data or target_date != day.date or exact_interval is not None) and block.lane == BlockLane.planned:
        _mark_generated_planned_block(
            db, block, RecurringPlannedBlockState.customized
        )
    if "task_id" in data:
        block.task_id = data["task_id"]
    if block.lane == BlockLane.planned and block.task_id is not None:
        protect_task_occurrence(db, block.task_id)
    if "note" in data:
        block.note = str(data["note"] or "").strip() or None
    if "name" in data:
        block.name = data["name"]
    if "start_minute" in data and not exact:
        block.start_minute = data["start_minute"]
    if "end_minute" in data and not exact:
        block.end_minute = data["end_minute"]
    if target_day.id != day.id and not exact:
        block.day = target_day
    if block.lane == BlockLane.planned and original_item != (
        block.task_type_id,
        block.task_id,
    ):
        activity_selection.detach_plan(db, block.id)
    _touch_day(day)
    if target_day.id != day.id:
        _touch_day(target_day)
    try:
        db.commit() if commit else db.flush()
    except Exception:
        db.rollback()
        raise
    db.refresh(block)
    db.refresh(day)
    return block


def delete_time_block(
    db: Session, day: Day, block_id: int, *, commit: bool = True,
    check_locked: Callable[[TimeBlock | None], None] | None = None,
) -> None:
    activity_selection.lock_if_enabled(db)
    # Match patch order. Taking the block first can deadlock on _touch_day.
    _lock_schedule(db, day.date)
    block = get_block(db, day, block_id, for_update=True)
    if check_locked:
        check_locked(block)
    if block is None:
        raise ValueError("Block not found")
    from app.services.google_calendar import exclude, linked
    google = linked(db, block.id)
    if google:
        now = utc_now()
        if planned_intervals.interval(block, planned_intervals.zone_name(db))[0] > now and not google.data.get("frozen"):
            exclude(db, google, now)
            db.commit() if commit else db.flush()
            return
        google.data = {**google.data, "frozen": True, "status": "frozen"}
    if block.lane == BlockLane.planned:
        if block.task_id is not None:
            protect_task_occurrence(db, block.task_id)
        _mark_generated_planned_block(db, block, RecurringPlannedBlockState.deleted)
        activity_selection.detach_plan(db, block.id)
    db.delete(block)
    _touch_day(day)
    db.commit() if commit else db.flush()
    db.refresh(day)


def list_recent_days(db: Session, limit: int = 60) -> list[tuple[Day, int]]:
    """Recent days, newest first, each paired with how many blocks it holds.

    Grid and legacy blocks count on their owning Day. Exact plans count on
    each reporting date they touch, even after a time zone change.
    """
    block_count = (
        select(func.count(TimeBlock.id))
        .where(TimeBlock.day_id == Day.id,
               (TimeBlock.lane != BlockLane.planned) | TimeBlock.start_at.is_(None))
        .correlate(Day)
        .scalar_subquery()
    )
    stmt = select(Day, block_count).order_by(Day.date.desc()).limit(limit)
    days = db.execute(stmt).all()
    if not days:
        return []
    timezone = planned_intervals.zone_name(db)
    start, _ = planned_intervals.bounds(days[-1][0].date, timezone)
    _, end = planned_intervals.bounds(days[0][0].date, timezone)
    exact = db.execute(select(TimeBlock.start_at, TimeBlock.end_at).where(
        TimeBlock.lane == BlockLane.planned, TimeBlock.start_at < end, TimeBlock.end_at > start,
    ))
    counts = Counter(
        date for left, right in exact
        for date in planned_intervals.local_dates(left, right, timezone)
    )
    return [(day, count + counts[day.date]) for day, count in days]


def validate_timezone(tz_name: str) -> None:
    get_zone(tz_name)
