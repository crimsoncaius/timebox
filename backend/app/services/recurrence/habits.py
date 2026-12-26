"""The Habits view: each Habit's Habit Periods across one Calendar Week.

A Habit is a Recurring Task Series or a Checklist Item with ``track_as_habit`` set.
Everything shown here is derived from the occurrence ledger, Task Completions and
checked Subtasks. Ticking a series day records an ordinary Task Completion dated that
day (ADR 0015); ticking an item day checks that occurrence's Subtask (ADR 0016).
"""

from __future__ import annotations

import datetime as dt
from collections import Counter
from dataclasses import dataclass

from pydantic import BaseModel
from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.time import get_zone, today_in_tz, utc_now
from app.models.activity import ActivityState
from app.models.battle_plan import (
    RecurrenceFrequency,
    RecurrenceMode,
    RecurrenceOccurrence,
    RecurrenceStatus,
    RecurringChecklistItem,
    RecurringTemplate,
    Task,
    TaskStatus,
)
from app.schemas.battle_plan import (
    HabitDayRead,
    HabitItemRead,
    HabitRead,
    HabitsWeekRead,
    HabitTotalRead,
)
from app.services import task_completion_service
from app.services.recurrence.common import Window, _date_in_tz, _json_list
from app.services.recurrence.helpers import _task_kwargs
from app.services.recurrence.protection import protect_task_occurrence
from app.services.recurrence.synchronization import _derive_quota_parents, synchronize
from app.services.recurrence.windows import iter_windows

NO_PERIOD = "No Habit Period on this day"
ITEM_NOT_FOUND = "Checklist item not found"
NOT_TRACKED = "This is not tracked as a habit. Refresh Habits."


class ReopenedCompletion(BaseModel):
    """Fields cleared by reopen or changed by the following recurrence sync."""

    completed_at: dt.datetime | None
    completion_precision: str | None
    completion_local_date: dt.date | None
    completion_timezone: str | None
    ready_to_plan: bool


class HabitMutation(BaseModel):
    """The actual write, including the identity chosen by the Habit rules."""

    task_id: int
    completion_token: str | None = None
    extra_session: bool = False
    reopened: ReopenedCompletion | None = None
    previous_check: bool | None = None


def _monday(day: dt.date) -> dt.date:
    return day - dt.timedelta(days=day.weekday())


def _habit_start(template: RecurringTemplate) -> dt.date:
    return max(template.start_date, template.generation_start_date)


def _done(task: Task | None) -> bool:
    return task is not None and task.deleted_at is None and task.status == TaskStatus.completed


@dataclass
class _Habit:
    """One template's ledger, Tasks and lifecycle bounds, read once per request."""

    template: RecurringTemplate
    tz: str
    today: dt.date
    windows: list[Window]
    ledger: dict[str, RecurrenceOccurrence]
    tasks: dict[int, Task]
    sessions: dict[int, list[Task]]
    paused_on: dt.date | None
    ended_on: dt.date | None

    @classmethod
    def load(cls, db: Session, template: RecurringTemplate, through: dt.date, tz: str, today: dt.date) -> _Habit:
        windows = [
            window for window in iter_windows(template, through)
            if window.start >= template.generation_start_date
        ]
        ledger = {
            row.occurrence_key: row
            for row in db.scalars(
                select(RecurrenceOccurrence).where(RecurrenceOccurrence.template_id == template.id)
            )
        }
        # A cadence edit changes future generation, not the dates already issued.
        # Clip a previous quota at the cutover so it cannot own a new rule's cell.
        cutover = template.generation_start_date
        history = [
            Window(key, row.cycle_start, min(row.cycle_end, cutover - dt.timedelta(days=1)))
            for key, row in ledger.items()
            if row.cycle_start < cutover and row.cycle_start <= through
        ]
        windows = sorted(history, key=lambda w: w.start) + windows
        tasks = {
            row.id: row
            for row in db.scalars(select(Task).where(Task.recurring_template_id == template.id))
        }
        sessions: dict[int, list[Task]] = {}
        for task in tasks.values():
            if task.recurrence_kind == "quota_session" and task.deleted_at is None and task.parent_id is not None:
                sessions.setdefault(task.parent_id, []).append(task)
        for children in sessions.values():
            children.sort(key=lambda task: (task.session_index or 0, task.id))
        return cls(
            template=template,
            tz=tz,
            today=today,
            windows=windows,
            ledger=ledger,
            tasks=tasks,
            sessions=sessions,
            paused_on=(
                _date_in_tz(template.paused_at, tz)
                if template.status == RecurrenceStatus.paused and template.paused_at
                else None
            ),
            ended_on=(
                _date_in_tz(template.ended_at, tz)
                if template.status == RecurrenceStatus.ended and template.ended_at
                else None
            ),
        )

    @property
    def scheduled(self) -> bool:
        return self.template.mode == RecurrenceMode.scheduled

    def window_for(self, day: dt.date) -> Window | None:
        return next((w for w in self.windows if w.start <= day <= w.end), None)

    def outside_lifecycle(self, day: dt.date) -> bool:
        template = self.template
        return (
            (day < _habit_start(template) and self.window_for(day) is None)
            or (template.end_date is not None and day > template.end_date)
            or (self.paused_on is not None and day >= self.paused_on)
            or (self.ended_on is not None and day > self.ended_on)
        )

    def excused(self, day: dt.date, window: Window | None) -> bool:
        if window is None or self.outside_lifecycle(day):
            return True
        occurrence = self.ledger.get(window.key)
        if occurrence is None:
            # Past cycles that were never generated have nothing to record.
            return window.start <= self.today
        return occurrence.suppressed

    def root_task(self, window: Window) -> Task | None:
        occurrence = self.ledger.get(window.key)
        if occurrence is None or occurrence.task_id is None:
            return None
        task = self.tasks.get(occurrence.task_id)
        if task is None or task.deleted_at is not None:
            return None
        return task

    def subtask(self, root: Task, item_id: int) -> Task | None:
        """The occurrence's Subtask for a Checklist Item, if it has one."""

        return next(
            (
                task for task in self.tasks.values()
                if task.parent_id == root.id and task.checklist_item_id == item_id and task.deleted_at is None
            ),
            None,
        )

    def completed_sessions(self, tracker: Task | None) -> list[Task]:
        if tracker is None:
            return []
        return [task for task in self.sessions.get(tracker.id, []) if _done(task)]

    def open_sessions(self, tracker: Task, availability: dict[int, bool] | None = None) -> list[Task]:
        projected = availability or {}
        return [task for task in self.sessions.get(tracker.id, []) if projected.get(task.id, not _done(task))]

    def is_extra(self, task: Task) -> bool:
        parent = self.tasks.get(task.parent_id) if task.parent_id else None
        return (task.session_index or 0) > ((parent.expected_sessions if parent else None) or 0)

    def sessions_to_remove(self, tracker: Task, day: dt.date) -> list[Task]:
        completed = self.completed_sessions(tracker)
        if self.template.frequency != RecurrenceFrequency.daily:
            completed = [
                task for task in completed
                if task.completed_at is not None and _date_in_tz(task.completed_at, self.tz) == day
            ]
        return sorted(completed, key=lambda task: (self.is_extra(task), task.session_index or 0, task.id), reverse=True)

    def review_targets(self, day: dt.date, item_id: int | None, tick: bool, count: int,
                       availability: dict[int, bool] | None) -> tuple[Task, list[Task]]:
        """Resolve the existing Tasks this change will touch, in mutation order."""
        window = self.window_for(day)
        root = self.root_task(window) if window else None
        if root is None:
            raise ValueError(NO_PERIOD)
        if item_id is not None:
            subtask = self.subtask(root, item_id)
            if subtask is None:
                raise ValueError(NO_PERIOD)
            return root, [subtask]
        if self.scheduled:
            return root, [root]
        # Several dates can use one tracker. Each date appears only once, so
        # earlier changes affect which sessions can be added, never which of
        # this day's completions can be removed. New extras have no prior work.
        sessions = self.open_sessions(root, availability) if tick else self.sessions_to_remove(root, day)
        targets = sessions[:count]
        if availability is not None:
            for task in targets:
                availability[task.id] = not tick and not self.is_extra(task)
        return root, targets

    def target(self, tracker: Task | None) -> int:
        return (tracker.expected_sessions if tracker else None) or self.template.quota_count or 0

    def visible_in(self, week_start: dt.date) -> bool:
        """Shown only in weeks where the series was active on at least one day."""

        days = [week_start + dt.timedelta(days=offset) for offset in range(7)]
        if all(self.outside_lifecycle(day) for day in days):
            return False
        week_end = days[-1]
        in_week = [w for w in self.windows if w.end >= week_start and w.start <= week_end]
        if in_week and all(
            self.ledger.get(w.key) is not None and self.ledger[w.key].suppressed for w in in_week
        ):
            return False
        limit = self.template.cycle_limit
        if limit is not None and len(self.windows) >= limit and self.windows[-1].end < week_start:
            return False
        return True


def _period_total(cells: list[HabitDayRead], week_ended: bool) -> HabitTotalRead:
    periods = [cell for cell in cells if cell.state in {"met", "missed", "open", "upcoming", "partial"}]
    done = sum(cell.state == "met" for cell in periods)
    target = len(periods)
    tone = "met" if target and done >= target else "missed" if week_ended else "open"
    return HabitTotalRead(done=done, target=target, unit="days", tone=tone)


def _scheduled_row(habit: _Habit, days: list[dt.date]) -> tuple[list[HabitDayRead], HabitTotalRead]:
    today = habit.today
    by_start = {w.start: w for w in habit.windows}
    cells: list[HabitDayRead] = []
    for day in days:
        window = by_start.get(day)
        if window is None:
            cells.append(HabitDayRead(date=day, state="not_due"))
            continue
        if habit.excused(day, window):
            cells.append(HabitDayRead(date=day, state="excused"))
            continue
        task = habit.root_task(window)
        recordable = (
            habit.template.track_as_habit and task is not None and task.archived_at is None and day <= today
        )
        if _done(task):
            state = "met"
        elif day > today:
            state = "upcoming"
        elif day == today:
            state = "open"
        else:
            state = "missed"
        cells.append(HabitDayRead(date=day, state=state, tickable=recordable))
    return cells, _period_total(cells, days[-1] < today)


def _quota_row(habit: _Habit, days: list[dt.date]) -> tuple[list[HabitDayRead], HabitTotalRead]:
    today = habit.today
    frequency = habit.template.frequency
    cells: list[HabitDayRead] = []
    per_day = Counter(
        (task.parent_id, _date_in_tz(task.completed_at, habit.tz))
        for children in habit.sessions.values()
        for task in children
        if _done(task) and task.completed_at is not None
    )
    for day in days:
        window = habit.window_for(day)
        if habit.excused(day, window):
            cells.append(HabitDayRead(date=day, state="excused"))
            continue
        assert window is not None
        if day > today:
            cells.append(HabitDayRead(date=day, state="upcoming"))
            continue
        tracker = habit.root_task(window)
        recordable = tracker is not None and tracker.archived_at is None
        if frequency == RecurrenceFrequency.daily:
            count = len(habit.completed_sessions(tracker))
            target = habit.target(tracker)
            if count >= target > 0:
                state = "met"
            elif day == today:
                state = "open"
            elif count:
                state = "partial"
            else:
                state = "missed"
            cells.append(HabitDayRead(date=day, state=state, count=count, target=target, tickable=recordable))
            continue
        count = per_day[tracker.id, day] if tracker else 0
        state = "count" if count else "open" if day == today else "empty"
        cells.append(HabitDayRead(date=day, state=state, count=count, tickable=recordable))

    if frequency == RecurrenceFrequency.daily:
        return cells, _period_total(cells, days[-1] < today)

    week_end = days[-1]
    anchor = min(week_end, today) if days[0] <= today else days[0]
    if frequency == RecurrenceFrequency.monthly:
        # A split week can extend into a month after the final active period.
        anchor = next((cell.date for cell in reversed(cells)
                       if cell.date <= anchor and cell.state != "excused"), anchor)
    window = habit.window_for(anchor)
    tracker = habit.root_task(window) if window else None
    target = habit.target(tracker)
    if frequency == RecurrenceFrequency.weekly:
        done = len(habit.completed_sessions(tracker))
        ended = window is not None and window.end < today
        tone = "met" if done >= target > 0 else "missed" if ended else "open"
        return cells, HabitTotalRead(done=done, target=target, unit="sessions", tone=tone)

    # Monthly: month-to-date as of the viewed week.
    through = min(week_end, today)
    done = sum(
        1 for task in habit.completed_sessions(tracker)
        if task.completed_at is not None and _date_in_tz(task.completed_at, habit.tz) <= through
    )
    ended = window is not None and window.end < today and window.end <= week_end
    tone = "met" if done >= target > 0 else "missed" if ended else "open"
    return cells, HabitTotalRead(
        done=done, target=target, unit="month", month=anchor.replace(day=1), tone=tone
    )


def _item_row(habit: _Habit, item: RecurringChecklistItem, days: list[dt.date]) -> HabitItemRead:
    """A Checklist Item's Habit Periods follow its series' occurrences (ADR 0016)."""

    today = habit.today
    by_start = {w.start: w for w in habit.windows}
    cells: list[HabitDayRead] = []
    for day in days:
        window = by_start.get(day)
        if window is None:
            cells.append(HabitDayRead(date=day, state="not_due"))
            continue
        if habit.excused(day, window):
            cells.append(HabitDayRead(date=day, state="excused"))
            continue
        root = habit.root_task(window)
        if root is None:
            # An occurrence not generated yet is still upcoming; a past one has nothing to judge.
            cells.append(HabitDayRead(date=day, state="upcoming" if day > today else "excused"))
            continue
        subtask = habit.subtask(root, item.id)
        if subtask is None:
            # The occurrence has no Subtask for this item, so there is nothing to judge.
            cells.append(HabitDayRead(date=day, state="excused"))
            continue
        if subtask.checked:
            state = "met"
        elif day > today:
            state = "upcoming"
        elif day == today:
            state = "open"
        else:
            state = "missed"
        cells.append(HabitDayRead(date=day, state=state, tickable=day <= today and root.archived_at is None))
    return HabitItemRead(
        item_id=item.id, title=item.title, days=cells, total=_period_total(cells, days[-1] < today)
    )


def _item_rows(habit: _Habit, days: list[dt.date]) -> list[HabitItemRead]:
    if not habit.scheduled:
        return []
    rows = [
        _item_row(habit, item, days)
        for item in sorted(habit.template.checklist_items, key=lambda value: value.position)
        if item.track_as_habit
    ]
    # An item row appears only in weeks where some occurrence carries its Subtask.
    return [row for row in rows if any(cell.state not in {"not_due", "excused"} for cell in row.days)]


def _to_read(habit: _Habit, week_start: dt.date, items: list[HabitItemRead]) -> HabitRead:
    days = [week_start + dt.timedelta(days=offset) for offset in range(7)]
    cells, total = (_scheduled_row if habit.scheduled else _quota_row)(habit, days)
    template = habit.template
    return HabitRead(
        template_id=template.id,
        title=template.title,
        mode=template.mode,
        status=template.status,
        frequency=template.frequency,
        interval=template.interval,
        weekdays=_json_list(template.weekdays_json),
        month_day=template.month_day,
        quota_count=template.quota_count,
        days=cells,
        total=total,
        tracked=template.track_as_habit,
        items=items,
    )


def _week_row(db, template, week_start, tz, today) -> tuple[_Habit, HabitRead] | None:
    habit = _Habit.load(db, template, week_start + dt.timedelta(days=6), tz, today)
    if not habit.visible_in(week_start):
        return None
    items = _item_rows(habit, [week_start + dt.timedelta(days=offset) for offset in range(7)])
    # A series that is not a Habit only appears to head its tracked items.
    if template.track_as_habit or items:
        return habit, _to_read(habit, week_start, items)
    return None


def read_for_review(db, template_id, day, settings, *, today) -> tuple[_Habit, HabitRead] | None:
    """Use the same ledger for the reviewed Habit row and the Tasks behind it."""
    synchronize(db, settings, today=today)
    template = db.get(RecurringTemplate, template_id)
    return _week_row(db, template, _monday(day), settings.app_timezone, today) if template else None


def read_week(
    db: Session, week: dt.date | None, settings: Settings, *, today: dt.date | None = None, refresh: bool = True
) -> HabitsWeekRead:
    tz = settings.app_timezone
    today = today or today_in_tz(tz)
    if refresh:
        synchronize(db, settings, today=today)
    tracked_item = exists().where(
        RecurringChecklistItem.template_id == RecurringTemplate.id,
        RecurringChecklistItem.track_as_habit.is_(True),
    )
    templates = db.scalars(
        select(RecurringTemplate)
        .where(or_(RecurringTemplate.track_as_habit.is_(True), tracked_item))
        .order_by(RecurringTemplate.position, RecurringTemplate.id)
    ).all()
    current = _monday(today)
    earliest = min([_monday(_habit_start(t)) for t in templates] + [current])
    first_saved = db.scalar(
        select(func.min(RecurrenceOccurrence.cycle_start)).where(
            RecurrenceOccurrence.template_id.in_([t.id for t in templates]),
            RecurrenceOccurrence.task_id.is_not(None),
        )
    )
    if first_saved:
        earliest = min(earliest, _monday(first_saved))
    week_start = min(max(_monday(week or today), earliest), current)
    habits = []
    for template in templates:
        if row := _week_row(db, template, week_start, tz, today):
            habits.append(row[1])
    return HabitsWeekRead(today=today, week_start=week_start, earliest_week_start=earliest, habits=habits)


def _recordable(
    db: Session, template_id: int, day: dt.date, settings: Settings, today: dt.date, *, item_id: int | None = None,
) -> tuple[_Habit, Window, Task]:
    # Hold the saved tracking choice from before sync through the mutation.
    # PostgreSQL FOR NO KEY UPDATE also serializes quota session selection
    # without blocking foreign key checks when another read creates occurrences.
    template = db.get(RecurringTemplate, template_id, populate_existing=True, with_for_update={"key_share": True})
    if template is None:
        raise ValueError("Recurring template not found")
    tracked = template.track_as_habit
    if item_id is not None:
        # An item can be tracked independently of the series in either direction.
        tracked = db.scalar(
            select(RecurringChecklistItem.track_as_habit)
            .where(RecurringChecklistItem.template_id == template_id, RecurringChecklistItem.id == item_id)
            .with_for_update(read=True)
        )
        if tracked is None:
            raise ValueError(ITEM_NOT_FOUND)
    if not tracked:
        raise ValueError(NOT_TRACKED)
    if day > today:
        raise ValueError("Future days cannot be recorded")
    if template.preplanning_mode == "planned_time":
        # Sync locks Days while refreshing generated plans. Lock the existing
        # occurrence Task first, in the same order as planning and completion.
        db.scalar(
            select(Task.id)
            .join(RecurrenceOccurrence, RecurrenceOccurrence.task_id == Task.id)
            .where(RecurrenceOccurrence.template_id == template_id, RecurrenceOccurrence.cycle_start == day)
            .with_for_update(of=Task, key_share=True)
        )
    synchronize(db, settings, today=today, template_id=template_id, commit=False)
    habit = _Habit.load(db, template, max(day, today), settings.app_timezone, today)
    window = habit.window_for(day)
    if habit.scheduled and (window is None or window.start != day):
        raise ValueError(NO_PERIOD)
    if habit.excused(day, window):
        raise ValueError(NO_PERIOD)
    assert window is not None
    root = habit.root_task(window)
    if root is None:
        raise ValueError(NO_PERIOD)
    if root.archived_at is not None:
        raise ValueError("Restore the archived Task before changing its Habit history")
    return habit, window, root


def _completion_instant(day: dt.date, tz: str) -> dt.datetime:
    """A past day's completion is recorded at local noon: the date is what counts."""

    return dt.datetime.combine(day, dt.time(12), tzinfo=get_zone(tz))


def _extra_session(db: Session, habit: _Habit, window: Window, tracker: Task) -> Task:
    siblings = habit.sessions.get(tracker.id, [])
    index = max([task.session_index or 0 for task in siblings] + [tracker.expected_sessions or 0]) + 1
    extra = Task(
        **{**_task_kwargs(habit.template, window), "title": f"Session {index}"},
        parent_id=tracker.id,
        ready_to_plan=False,
        recurrence_kind="quota_session",
        expected_sessions=None,
        session_index=index,
        position=index - 1,
    )
    db.add(extra)
    db.flush()
    return extra


def tick(
    db: Session,
    template_id: int,
    day: dt.date,
    settings: Settings,
    *,
    today: dt.date | None = None,
    now: dt.datetime | None = None,
    commit: bool = True,
) -> HabitMutation | None:
    """Record the Habit as done on ``day``: one occurrence, or one more session."""

    tz = settings.app_timezone
    today = today or today_in_tz(tz)
    if day == today:
        # A live completion and workout credit both lock Activity State first.
        # Do not create or update it for a rejected tick.
        db.scalar(select(ActivityState.id).where(ActivityState.id == 1).with_for_update())
    habit, window, root = _recordable(db, template_id, day, settings, today)
    created = False
    if habit.scheduled:
        if _done(root):
            if commit:
                db.commit()
            return
        target_id = root.id
    else:
        open_sessions = habit.open_sessions(root)
        created = not open_sessions
        target_id = (open_sessions[0] if open_sessions else _extra_session(db, habit, window, root)).id

    token = None
    if day == today:
        _, token, _ = task_completion_service.complete_task(db, target_id, now or utc_now(), settings, commit=False)
    else:
        task_completion_service.record_dated_completion(db, target_id, _completion_instant(day, tz), commit=False)

    occurrence = habit.ledger[window.key]
    if occurrence.skipped and _done(root):
        # A completion dated inside the period reverses the skip (CONTEXT.md).
        occurrence.skipped = False
    db.commit() if commit else db.flush()
    return HabitMutation(task_id=target_id, completion_token=token, extra_session=created)


def untick(
    db: Session,
    template_id: int,
    day: dt.date,
    settings: Settings,
    *,
    today: dt.date | None = None,
) -> HabitMutation | None:
    """Remove the Habit's record on ``day``: reopen the occurrence, or one session."""

    tz = settings.app_timezone
    today = today or today_in_tz(tz)
    habit, _, root = _recordable(db, template_id, day, settings, today)
    target = None
    extra = False
    if habit.scheduled:
        if _done(root):
            target = root
    else:
        completed = habit.sessions_to_remove(root, day)
        if completed:
            target = completed[0]
            extra = habit.is_extra(target)

    change = None
    if target is not None:
        if extra:
            # Extra Session Tasks exist only once recorded as done.
            change = HabitMutation(task_id=target.id, extra_session=True)
            target.deleted_at = utc_now()
            _derive_quota_parents(db, template_id)
            db.flush()
        else:
            change = HabitMutation(
                task_id=target.id, reopened=ReopenedCompletion.model_validate(target, from_attributes=True),
            )
            task_completion_service.reopen_task(db, target.id, commit=False)
    # An ended period that is no longer met becomes skipped again.
    synchronize(db, settings, today=today, template_id=template_id)
    return change


def set_item_checked(
    db: Session,
    template_id: int,
    item_id: int,
    day: dt.date,
    checked: bool,
    settings: Settings,
    *,
    today: dt.date | None = None,
) -> HabitMutation | None:
    """Tick or untick a Checklist Item Habit: check its Subtask on that day's occurrence.

    Unlike a Battle Plan check, this works on a completed occurrence. It never completes
    the occurrence and never reverses a Skipped Task Occurrence (ADR 0016).
    """

    today = today or today_in_tz(settings.app_timezone)
    habit, _, root = _recordable(db, template_id, day, settings, today, item_id=item_id)
    subtask = habit.subtask(root, item_id) if habit.scheduled else None
    if subtask is None:
        raise ValueError(NO_PERIOD)
    if subtask.checked == checked:
        db.commit()
        return
    change = HabitMutation(task_id=subtask.id, previous_check=subtask.checked)
    subtask.checked = checked
    # A checked Subtask customizes its occurrence, so a checklist edit must not rebuild it.
    protect_task_occurrence(db, subtask)
    db.commit()
    return change
