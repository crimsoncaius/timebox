from __future__ import annotations

import datetime as dt
from collections.abc import Iterable

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.orm.attributes import flag_modified

from app.core.config import Settings
from app.core.time import as_utc, get_zone, utc_now
from app.models.activity import ActivityState
from app.models.battle_plan import Project, Task, TaskStatus
from app.models.task_type import TaskType
from app.models.time_block import BlockLane, TimeBlock
from app.schemas.battle_plan import ProjectRead, SubtaskRead, TaskOccurrenceIdentityRead, TaskRead
from app.services import activity_reconciliation, planned_intervals

TRASH_DAYS = 30


def _delete_with_tasks(db: Session, state: ActivityState, rows: Iterable[Task | Project]) -> None:
    """Include cascaded Tasks (notably Session Tasks) before the deletion flushes."""
    with db.no_autoflush:
        for row in rows:
            db.delete(row)
        deleted = [row for row in db.deleted if isinstance(row, Task)]
        activity_reconciliation.detach_tasks(db, state, {row.id for row in deleted})
        for task in deleted:
            for block in task.time_blocks:
                if block.lane == BlockLane.actual:
                    # ORM unlinking would otherwise replace the journal's timestamp.
                    flag_modified(block, "updated_at")


def _clean_name(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("Project name is required")
    return value


def _clean_title(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("Task title is required")
    return value


def _validate_deadline(deadline_date: dt.date | None, deadline_at: dt.datetime | None) -> None:
    if deadline_date is not None and deadline_at is not None:
        raise ValueError("Use either deadline_date or deadline_at, not both")


def _deadline_boundary(task: Task, settings: Settings) -> dt.datetime | None:
    if task.deadline_at is not None:
        return as_utc(task.deadline_at)
    if task.deadline_date is not None:
        return dt.datetime.combine(
            task.deadline_date + dt.timedelta(days=1),
            dt.time.min,
            tzinfo=get_zone(settings.app_timezone),
        )
    return None


def _validate_reminder(task: Task, settings: Settings) -> None:
    if task.reminder_at is None:
        return
    if as_utc(task.reminder_at) <= utc_now():
        raise ValueError("Reminder must be in the future")


def _task_detail_select(task_id: int, *, for_update: bool = False):
    statement = (
        select(Task)
        .options(
            selectinload(Task.subtasks),
            selectinload(Task.subtasks).selectinload(Task.occurrence),
            selectinload(Task.subtasks).selectinload(Task.time_blocks).selectinload(TimeBlock.day),
            selectinload(Task.subtasks)
            .selectinload(Task.time_blocks)
            .selectinload(TimeBlock.completion_actuals),
            selectinload(Task.project),
            selectinload(Task.occurrence),
            selectinload(Task.task_type),
            selectinload(Task.time_blocks).selectinload(TimeBlock.day),
            selectinload(Task.time_blocks)
            .selectinload(TimeBlock.completion_actuals),
        )
        .where(Task.id == task_id)
    )
    return (
        statement.execution_options(populate_existing=True).with_for_update()
        if for_update
        else statement
    )


def _load_task(db: Session, task_id: int, *, for_update: bool = False) -> Task:
    row = db.execute(
        _task_detail_select(task_id, for_update=for_update)
    ).scalar_one_or_none()
    if row is None:
        raise ValueError("Task not found")
    return row


def _validate_refs(db: Session, project_id: int | None, task_type_id: int | None) -> None:
    if project_id is not None and db.get(Project, project_id) is None:
        raise ValueError("Project not found")
    if task_type_id is not None and db.get(TaskType, task_type_id) is None:
        raise ValueError("Task type not found")


def _next_position(db: Session, status: TaskStatus) -> int:
    value = db.execute(
        select(func.max(Task.position)).where(Task.parent_id.is_(None), Task.status == status)
    ).scalar_one_or_none()
    return (value or 0) + 1


def _is_overdue(task: Task, settings: Settings, now: dt.datetime) -> bool:
    if task.status == TaskStatus.completed or task.archived_at is not None or task.deleted_at is not None:
        return False
    boundary = _deadline_boundary(task, settings)
    return boundary is not None and now >= boundary


def _to_read(
    task: Task,
    settings: Settings,
    now: dt.datetime,
    include_children: bool = True,
    include_deleted_children: bool = False,
    outstanding_occurrence_count: int = 1,
) -> TaskRead:
    visible_children = [
        child
        for child in sorted(task.subtasks, key=lambda item: (item.position, item.id))
        if child.deleted_at is None or include_deleted_children
    ] if include_children else []
    is_quota_tracker = task.recurrence_kind == "quota_parent"
    subtasks = (
        [
            SubtaskRead(
                id=child.id,
                parent_task_id=task.id,
                title=child.title,
                checked=child.checked,
                effectively_resolved=(task.status == TaskStatus.completed or child.checked),
                position=child.position,
                created_at=child.created_at,
                updated_at=child.updated_at,
            )
            for child in visible_children
        ]
        if not is_quota_tracker
        else []
    )
    session_tasks = (
        [_to_read(child, settings, now, False) for child in visible_children]
        if is_quota_tracker
        else []
    )
    return TaskRead(
        id=task.id,
        parent_id=task.parent_id,
        parent_title=task.parent.title if task.parent is not None else None,
        project_id=task.project_id,
        project=ProjectRead.model_validate(task.project) if task.project is not None else None,
        task_type_id=task.task_type_id,
        task_type=task.task_type,
        recurring_template_id=task.recurring_template_id,
        recurring_template_title=task.recurring_template.title if task.recurring_template is not None else None,
        occurrence_key=task.occurrence_key,
        recurrence_kind=task.recurrence_kind,
        quota_period_start=task.quota_period_start,
        quota_period_end=task.quota_period_end,
        expected_sessions=task.expected_sessions,
        session_index=task.session_index,
        quota_completed=(
            sum(child.deleted_at is None and child.status == TaskStatus.completed for child in task.subtasks)
            if task.recurrence_kind == "quota_parent" else None
        ),
        title=task.title,
        description=task.description,
        ready_to_plan=task.ready_to_plan,
        is_blocked=task.is_blocked,
        blocking_reason=task.blocking_reason,
        status=task.status,
        completed_at=task.completed_at,
        completion_precision=task.completion_precision,
        completion_local_date=task.completion_local_date,
        completion_timezone=task.completion_timezone,
        completion_generation=task.completion_generation,
        version=task.version,
        urgency=task.urgency,
        importance=task.importance,
        deadline_date=task.deadline_date,
        deadline_at=task.deadline_at,
        reminder_at=task.reminder_at,
        reminder_delivered_at=task.reminder_delivered_at,
        reminder_skipped_at=task.reminder_skipped_at,
        position=task.position,
        archived_at=task.archived_at,
        deleted_at=task.deleted_at,
        created_at=task.created_at,
        updated_at=task.updated_at,
        overdue=_is_overdue(task, settings, now),
        planned_dates=sorted(
            {
                date
                for block in task.time_blocks
                if block.lane == BlockLane.planned
                for date in planned_intervals.plan_dates(
                    block.day.date, block.start_at, block.end_at, settings.app_timezone
                )
            }
        ),
        occurrence=(
            TaskOccurrenceIdentityRead(
                id=task.occurrence.id,
                recurring_task_series_id=task.occurrence.template_id,
                occurrence_key=task.occurrence.occurrence_key,
            )
            if task.occurrence is not None and task.occurrence.template_id is not None
            else None
        ),
        subtasks=subtasks,
        session_tasks=session_tasks,
        outstanding_occurrence_count=outstanding_occurrence_count,
    )
