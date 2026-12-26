from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.battle_plan import (
    PriorityLevel,
    RecurrenceFrequency,
    RecurrenceMode,
    RecurrenceStatus,
    TaskStatus,
)
from app.schemas.task_type import TaskTypeRead


class DeadlineFields(BaseModel):
    deadline_date: date | None = None
    deadline_at: datetime | None = None

    @model_validator(mode="after")
    def one_deadline_kind(self):
        if self.deadline_date is not None and self.deadline_at is not None:
            raise ValueError("Use either deadline_date or deadline_at, not both")
        return self


class ProjectRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    position: int

    id: int
    name: str
    created_at: datetime
    updated_at: datetime


class ProjectReorder(BaseModel):
    project_ids: list[int]


class ProjectCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)


class ProjectPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)


class TaskOccurrenceIdentityRead(BaseModel):
    """Stable identity for one Task Occurrence within a Recurring Task Series."""

    id: int
    recurring_task_series_id: int
    occurrence_key: str


class SubtaskRead(BaseModel):
    """Definitive Subtask contract, intentionally free of Task lifecycle state."""

    id: int
    parent_task_id: int
    title: str
    checked: bool
    effectively_resolved: bool
    position: int
    created_at: datetime
    updated_at: datetime


class TaskRead(BaseModel):
    model_config = ConfigDict(from_attributes=True, use_enum_values=True)

    id: int
    parent_id: int | None
    parent_title: str | None = None
    project_id: int | None
    project: ProjectRead | None = None
    task_type_id: int | None
    task_type: TaskTypeRead | None = None
    recurring_template_id: int | None = None
    recurring_template_title: str | None = None
    occurrence_key: str | None = None
    recurrence_kind: str | None = None
    quota_period_start: date | None = None
    quota_period_end: date | None = None
    expected_sessions: int | None = None
    session_index: int | None = None
    quota_completed: int | None = None
    title: str
    description: str
    ready_to_plan: bool
    is_blocked: bool
    blocking_reason: str | None
    status: TaskStatus
    completed_at: datetime | None
    completion_precision: Literal["date", "instant"] | None = None
    completion_local_date: date | None = None
    completion_timezone: str | None = None
    completion_generation: int
    version: int
    urgency: PriorityLevel | None
    importance: PriorityLevel | None
    deadline_date: date | None
    deadline_at: datetime | None
    reminder_at: datetime | None
    reminder_delivered_at: datetime | None
    reminder_skipped_at: datetime | None
    position: int
    archived_at: datetime | None
    deleted_at: datetime | None
    created_at: datetime
    updated_at: datetime
    overdue: bool = False
    planned_dates: list[date] = Field(default_factory=list)
    occurrence: TaskOccurrenceIdentityRead | None = None
    subtasks: list[SubtaskRead] = Field(default_factory=list)
    # Quota Session Tasks are independently completable Tasks, not Subtasks.
    session_tasks: list[TaskRead] = Field(default_factory=list)
    outstanding_occurrence_count: int = 1

    @field_validator("completed_at")
    @classmethod
    def expose_completion_instant_as_utc(
        cls, value: datetime | None
    ) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


class TaskListRead(BaseModel):
    items: list[TaskRead]
    timezone: str
    server_now_iso: str


class TaskCreate(DeadlineFields):
    title: str = Field(..., min_length=1, max_length=500)
    description: str = ""
    ready_to_plan: bool = False
    is_blocked: bool = False
    blocking_reason: str | None = Field(None, max_length=1000)
    status: TaskStatus = TaskStatus.open
    project_id: int | None = None
    parent_id: int | None = None
    task_type_id: int | None = None
    task_type_path: str | None = None
    urgency: PriorityLevel | None = None
    importance: PriorityLevel | None = None
    reminder_at: datetime | None = None


class CurrentTaskDescriptionPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    activity_id: int = Field(gt=0)
    start_at: AwareDatetime
    expected_description: str
    description: str


class TaskPatch(DeadlineFields):
    title: str | None = Field(None, min_length=1, max_length=500)
    description: str | None = None
    ready_to_plan: bool | None = None
    is_blocked: bool | None = None
    blocking_reason: str | None = Field(None, max_length=1000)
    status: TaskStatus | None = None
    project_id: int | None = None
    task_type_id: int | None = None
    urgency: PriorityLevel | None = None
    importance: PriorityLevel | None = None
    reminder_at: datetime | None = None


class TaskPlacement(BaseModel):
    task_id: int
    status: TaskStatus
    position: int = Field(..., ge=0)


class TaskReorder(BaseModel):
    placements: list[TaskPlacement]


class TaskIds(BaseModel):
    task_ids: list[int]


class TaskCompletionRead(BaseModel):
    task: TaskRead
    undo_token: str
    removed_planned_block_ids: list[int]


class SubtaskCheck(BaseModel):
    expected_title: str | None = None
    """The title the person saw. A renamed Subtask is left unchanged."""


class TaskCompletionUndo(BaseModel):
    undo_token: str = Field(..., min_length=1)


class ReminderRead(BaseModel):
    id: int
    title: str
    deadline_date: date | None
    deadline_at: datetime | None
    reminder_at: datetime


class ReminderClaimRequest(BaseModel):
    reminder_at: datetime


class ReminderClaimRead(BaseModel):
    token: str


class ReminderClaimAction(BaseModel):
    reminder_at: datetime
    token: str


class RecurrenceRuleFields(BaseModel):
    mode: RecurrenceMode
    frequency: RecurrenceFrequency
    interval: int = Field(1, ge=1, le=365)
    weekdays: list[int] = Field(default_factory=list)
    month_day: int | None = Field(None, ge=1, le=31)
    quota_count: int | None = Field(None, ge=1, le=100)
    start_date: date
    end_date: date | None = None
    cycle_limit: int | None = Field(None, ge=1, le=10000)

    @model_validator(mode="after")
    def validate_rule(self):
        if self.end_date is not None and self.end_date < self.start_date:
            raise ValueError("End date cannot be before the start date")
        if self.end_date is not None and self.cycle_limit is not None:
            raise ValueError("Use either an end date or cycle limit, not both")
        if self.mode == RecurrenceMode.quota:
            if self.interval != 1:
                raise ValueError("Quota intervals are always one calendar period")
            if self.quota_count is None:
                raise ValueError("Quota count is required")
        elif self.quota_count is not None:
            raise ValueError("Quota count is only valid for quota templates")
        if self.frequency == RecurrenceFrequency.weekly and self.mode == RecurrenceMode.scheduled:
            if not self.weekdays or any(day < 0 or day > 6 for day in self.weekdays):
                raise ValueError("Weekly schedules require weekdays from 0 (Monday) to 6 (Sunday)")
        elif self.weekdays:
            raise ValueError("Weekdays are only valid for weekly scheduled recurrence")
        if self.frequency == RecurrenceFrequency.monthly and self.mode == RecurrenceMode.scheduled:
            if self.month_day is None:
                raise ValueError("Monthly schedules require a month day")
        elif self.month_day is not None:
            raise ValueError("Month day is only valid for monthly scheduled recurrence")
        return self


class RecurringPreplanningSlotWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str | None = Field(None, min_length=1)
    start_minute: int = Field(..., ge=0, le=1440)
    end_minute: int = Field(..., ge=0, le=1440)
    weekday: int | None = Field(None, ge=0, le=6)

    @model_validator(mode="after")
    def validate_planned_block_interval(self):
        if self.start_minute >= self.end_minute:
            raise ValueError("Invalid range: require 0 <= start < end <= 1440")
        if self.end_minute - self.start_minute < 30:
            raise ValueError("Planned Blocks must be at least 30 minutes")
        return self


class RecurringPreplanningScheduleWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slots: list[RecurringPreplanningSlotWrite] = Field(..., min_length=1)

    @model_validator(mode="after")
    def validate_unique_keys(self):
        keys = [slot.key for slot in self.slots if slot.key is not None]
        if len(keys) != len(set(keys)):
            raise ValueError("Recurring Pre-planning Schedule slot keys must be unique")
        return self


class RecurringPreplanningSlotRead(RecurringPreplanningSlotWrite):
    id: int
    key: str
    position: int


class RecurringPreplanningUnavailableSlotRead(BaseModel):
    """An occupied configured slot for one eligible Task Occurrence."""

    date: date
    slot_key: str
    start_minute: int
    end_minute: int
    task_id: int
    task_title: str
    reason: Literal["planned_block_overlap"] = "planned_block_overlap"
    can_add_to_ready: bool


class RecurringPreplanningScheduleRead(BaseModel):
    slots: list[RecurringPreplanningSlotRead]
    unavailable_slots: list[RecurringPreplanningUnavailableSlotRead] = Field(
        default_factory=list
    )


def validate_preplanning_schedule(
    mode: RecurrenceMode,
    frequency: RecurrenceFrequency,
    weekdays: list[int],
    schedule: RecurringPreplanningScheduleWrite | None,
) -> None:
    if schedule is None:
        return
    if mode != RecurrenceMode.scheduled:
        raise ValueError("Recurring Pre-planning Schedules require a scheduled Recurring Task Series")
    for slot in schedule.slots:
        if frequency == RecurrenceFrequency.weekly:
            if slot.weekday is None or slot.weekday not in weekdays:
                raise ValueError("A weekly pre-planning slot must use a selected recurrence weekday")
        elif slot.weekday is not None:
            raise ValueError("Daily and monthly pre-planning slots follow the Task Occurrence date")
    for index, slot in enumerate(schedule.slots):
        for other in schedule.slots[index + 1:]:
            same_date_position = (
                frequency != RecurrenceFrequency.weekly
                or slot.weekday == other.weekday
            )
            overlaps = not (
                slot.end_minute <= other.start_minute
                or other.end_minute <= slot.start_minute
            )
            if same_date_position and overlaps:
                raise ValueError("Recurring Pre-planning Schedule slots cannot overlap")


PreplanningMode = Literal["none", "ready_to_plan", "planned_time"]


def validate_preplanning_mode(
    mode: RecurrenceMode,
    destination: PreplanningMode,
    schedule: RecurringPreplanningScheduleWrite | None,
) -> None:
    if mode == RecurrenceMode.quota and destination != "none":
        raise ValueError("Pre-planning requires a scheduled Recurring Task Series")
    if (destination == "planned_time") != (schedule is not None):
        raise ValueError("Only Planned time requires a pre-planning schedule")


class RecurringTemplateCreate(RecurrenceRuleFields):
    creation_id: UUID | None = None
    model_config = ConfigDict(extra="forbid")

    title: str = Field(..., min_length=1, max_length=500)
    description: str = ""
    task_type_id: int | None = None
    task_type_path: str | None = None
    urgency: PriorityLevel | None = None
    importance: PriorityLevel | None = None
    checklist_titles: list[str] = Field(default_factory=list)
    confirm_backfill: bool = False
    keep_unfinished_overdue: bool = False
    track_as_habit: bool = False
    preplanning_schedule: RecurringPreplanningScheduleWrite | None = None
    preplanning_mode: PreplanningMode = "none"

    @model_validator(mode="after")
    def validate_carry_over(self):
        if "preplanning_mode" not in self.model_fields_set and self.preplanning_schedule is not None:
            self.preplanning_mode = "planned_time"
        validate_preplanning_mode(self.mode, self.preplanning_mode, self.preplanning_schedule)
        if self.mode == RecurrenceMode.quota and self.keep_unfinished_overdue:
            raise ValueError("Quota shortfalls cannot carry into the next period")
        validate_preplanning_schedule(
            self.mode, self.frequency, self.weekdays, self.preplanning_schedule
        )
        return self


class RecurringTemplatePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(None, min_length=1, max_length=500)
    description: str | None = None
    task_type_id: int | None = None
    urgency: PriorityLevel | None = None
    importance: PriorityLevel | None = None
    frequency: RecurrenceFrequency | None = None
    interval: int | None = Field(None, ge=1, le=365)
    weekdays: list[int] | None = None
    month_day: int | None = Field(None, ge=1, le=31)
    quota_count: int | None = Field(None, ge=1, le=100)
    start_date: date | None = None
    end_date: date | None = None
    cycle_limit: int | None = Field(None, ge=1, le=10000)
    checklist_titles: list[str] | None = None
    confirm_backfill: bool = False
    keep_unfinished_overdue: bool | None = None
    track_as_habit: bool | None = None
    # The complete set of this series' Checklist Items tracked as Habits.
    habit_checklist_item_ids: list[int] | None = None
    # Editors cannot select IDs for lines being created in the same request.
    inherit_new_item_tracking: bool = False
    # Add one item without replacing other clients' tracking choices.
    track_checklist_item_id: int | None = Field(None, ge=1)
    preplanning_schedule: RecurringPreplanningScheduleWrite | None = None
    preplanning_mode: PreplanningMode = "none"


class RecurrencePreviewRequest(RecurrenceRuleFields):
    pass


class RecurrenceWindow(BaseModel):
    key: str
    start: date
    end: date


class RecurrencePreviewRead(BaseModel):
    upcoming: list[RecurrenceWindow]
    past_cycles: int
    past_tasks: int


class RecurringChecklistRead(BaseModel):
    id: int
    title: str
    position: int
    track_as_habit: bool = False


class RecurringTaskLink(BaseModel):
    id: int
    title: str
    deadline_date: date | None
    overdue: bool


class RecurringTemplateRead(BaseModel):
    model_config = ConfigDict(from_attributes=True, use_enum_values=True)

    id: int
    title: str
    description: str
    task_type_id: int | None
    task_type: TaskTypeRead | None = None
    mode: RecurrenceMode
    status: RecurrenceStatus
    frequency: RecurrenceFrequency
    interval: int
    weekdays: list[int]
    month_day: int | None
    quota_count: int | None
    start_date: date
    end_date: date | None
    cycle_limit: int | None
    keep_unfinished_overdue: bool
    track_as_habit: bool = False
    preplanning_schedule: RecurringPreplanningScheduleRead | None = None
    preplanning_mode: PreplanningMode = "none"
    urgency: PriorityLevel | None
    importance: PriorityLevel | None
    paused_at: datetime | None
    ended_at: datetime | None
    created_at: datetime
    updated_at: datetime
    checklist_items: list[RecurringChecklistRead] = Field(default_factory=list)
    upcoming: list[RecurrenceWindow] = Field(default_factory=list)
    current_tasks: list[RecurringTaskLink] = Field(default_factory=list)
    cadence: str
    next_occurrence: date | None = None

class RoutineCalendarCompletion(BaseModel):
    id: int
    title: str
    date: date


HabitDayState = Literal[
    "not_due", "excused", "upcoming", "open", "met", "missed", "partial", "count", "empty"
]


class HabitDayRead(BaseModel):
    """One day of a Habit row. ``count`` is completed sessions for quota Habits."""

    date: date
    state: HabitDayState
    count: int = 0
    target: int | None = None
    tickable: bool = False


class HabitTotalRead(BaseModel):
    """``done`` out of ``target``: days for scheduled and daily quotas, sessions for
    weekly quotas, and month-to-date sessions (``month``) for monthly quotas."""

    done: int
    target: int
    unit: Literal["days", "sessions", "month"]
    month: date | None = None
    tone: Literal["met", "missed", "open"]


class HabitItemRead(BaseModel):
    """A Checklist Item Habit, nested under its series."""

    item_id: int
    title: str
    days: list[HabitDayRead]
    total: HabitTotalRead


class HabitRead(BaseModel):
    """A series' row. When ``tracked`` is false the series is not itself a Habit: it only
    heads its tracked ``items``, and its ``days`` and ``total`` carry no verdict to show."""

    template_id: int
    title: str
    mode: RecurrenceMode
    status: RecurrenceStatus
    frequency: RecurrenceFrequency
    interval: int
    weekdays: list[int]
    month_day: int | None
    quota_count: int | None
    days: list[HabitDayRead]
    total: HabitTotalRead
    tracked: bool = True
    items: list[HabitItemRead] = Field(default_factory=list)


class HabitsWeekRead(BaseModel):
    today: date
    week_start: date
    earliest_week_start: date
    habits: list[HabitRead]


class RoutineCalendarRead(BaseModel):
    today: date
    month: date
    first_month: date | None
    last_month: date | None
    has_dates: bool
    upcoming: list[date]
    completed: list[RoutineCalendarCompletion]
