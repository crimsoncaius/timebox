from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass

from sqlalchemy import delete, func, or_, select, text, update
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session, joinedload

from app.core.time import utc_now
from app.models.battle_plan import RecurringTemplate, Task
from app.models.day import Day
from app.models.task_type import TaskType
from app.models.time_block import ActualBlockRecordOperation, BlockLane, TimeBlock
from app.models.time_goal import TimeGoal
from app.schemas.task_type import (
    TaskTypeCreate,
    TaskTypeDeletePreview,
    TaskTypeListItem,
    TaskTypePatch,
    TaskTypeRead,
)
from app.services.task_type_paths import canonicalize_task_type_path, path_prefixes
from app.services.time_goal_review import goal_guard, goal_summary, goal_type_guard

#: The fixed neutral category for otherwise unclassified Blocks. Never renamed or deleted.
UNSPECIFIED_TASK_TYPE = "unspecified"


def _descendants_like(prefix: str) -> tuple[str, str]:
    """LIKE pattern for `prefix/...` children; escapes % and _ so SQLite LIKE is path-safe."""
    escaped = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"{escaped}/%", "\\"


def get_or_create_unspecified(db: Session) -> TaskType:
    """Materialize the neutral category without committing the caller's work."""

    dialect = db.get_bind().dialect.name
    insert = {"postgresql": postgresql.insert, "sqlite": sqlite.insert}.get(dialect)
    if insert is None:  # Keep non-native test adapters usable.
        existing = db.execute(
            select(TaskType).where(TaskType.name == UNSPECIFIED_TASK_TYPE)
        ).scalar_one_or_none()
        if existing is not None:
            return existing
        row = TaskType(name=UNSPECIFIED_TASK_TYPE)
        db.add(row)
        db.flush()
        return row

    db.execute(
        insert(TaskType)
        .values(name=UNSPECIFIED_TASK_TYPE)
        .on_conflict_do_nothing()
    )
    row = db.execute(
        select(TaskType).where(TaskType.name == UNSPECIFIED_TASK_TYPE)
    ).scalar_one_or_none()
    assert row is not None
    return row


def list_task_types(db: Session) -> list[TaskType]:
    stmt = select(TaskType).where(TaskType.is_merged.is_(False)).order_by(func.lower(TaskType.name), TaskType.id)
    return list(db.execute(stmt).scalars().all())


def block_counts_by_task_type(db: Session) -> dict[int, int]:
    """Number of time blocks per task type id; types with no blocks are absent."""
    stmt = select(TimeBlock.task_type_id, func.count(TimeBlock.id)).group_by(
        TimeBlock.task_type_id
    )
    return {type_id: count for type_id, count in db.execute(stmt).all()}


def get_task_type(db: Session, task_type_id: int) -> TaskType | None:
    row = db.get(TaskType, task_type_id)
    seen = set()
    while row is not None and row.is_merged:
        if row.id in seen or row.merged_into_id is None:
            return None
        seen.add(row.id)
        row = db.get(TaskType, row.merged_into_id)
    return row


def resolve_task_type_id(db: Session, task_type_id: int | None) -> int | None:
    if task_type_id is None:
        return None
    row = get_task_type(db, task_type_id)
    if row is None:
        raise ValueError("Task type not found")
    return row.id


def lock_type_paths(db: Session) -> None:
    # A row lock on existing descendants cannot see a child still being inserted.
    # Serialize path reads and writes per planner, including offline replay.
    # Delete and merge already hold exclusive request admission.
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("""
            SELECT pg_advisory_xact_lock(157147, hashtext(
                coalesce(current_setting('timebox.account_id', true), '')
            ))
        """))


def create_task_type(db: Session, body: TaskTypeCreate, *, commit: bool = True) -> TaskType:
    path = canonicalize_task_type_path(body.name)
    lock_type_paths(db)
    prefixes = path_prefixes(path)
    existing_rows = list(
        db.execute(select(TaskType).where(TaskType.name.in_(prefixes))).scalars().all()
    )
    existing_by_name = {r.name: r for r in existing_rows}
    if path in existing_by_name:
        raise ValueError("A task type with this name already exists")
    for prefix in prefixes:
        if prefix in existing_by_name:
            continue
        row = TaskType(name=prefix)
        db.add(row)
        db.flush()
        existing_by_name[prefix] = row
    leaf = existing_by_name[path]
    if commit:
        db.commit()
        db.refresh(leaf)
    return leaf


def patch_task_type(db: Session, task_type_id: int, body: TaskTypePatch, *, commit: bool = True) -> TaskType:
    lock_type_paths(db)
    row = db.get(TaskType, task_type_id, populate_existing=True)
    if row is None or row.is_merged:
        raise ValueError("Task type not found")
    if body.name is None:
        return row
    old_path = row.name
    new_path = canonicalize_task_type_path(body.name)
    if new_path == old_path:
        return row
    if UNSPECIFIED_TASK_TYPE in (old_path, new_path):
        raise ValueError("The unspecified task type cannot be renamed")

    child_pat, child_esc = _descendants_like(old_path)
    branch_rows = list(
        db.execute(
            select(TaskType)
            .where(or_(TaskType.name == old_path, TaskType.name.like(child_pat, escape=child_esc)))
            .order_by(func.length(TaskType.name), TaskType.id)
        ).scalars()
    )
    replacements: dict[int, str] = {}
    for br in branch_rows:
        if br.name == old_path:
            replacements[br.id] = new_path
        else:
            replacements[br.id] = new_path + br.name[len(old_path) :]

    collision_names = set(replacements.values())
    branch_ids = set(replacements.keys())
    conflict = db.execute(
        select(TaskType.id).where(TaskType.name.in_(collision_names), ~TaskType.id.in_(branch_ids)).limit(1)
    ).scalar_one_or_none()
    if conflict is not None:
        raise ValueError("A task type with this path already exists")

    now = utc_now()
    # Free all old paths before assigning overlapping destination paths.
    temporary_prefix = f"__rename_{uuid.uuid4().hex}"
    for br in branch_rows:
        br.name = f"{temporary_prefix}/{br.id}"
    db.flush()
    for br in branch_rows:
        br.name = replacements[br.id]
        br.updated_at = now
        db.add(br)
    db.flush()
    for prefix in path_prefixes(new_path)[:-1]:
        exists = db.execute(select(TaskType.id).where(TaskType.name == prefix).limit(1)).scalar_one_or_none()
        if exists is None:
            db.add(TaskType(name=prefix))
    db.commit() if commit else db.flush()
    db.refresh(row)
    return row


def _touch_days(db: Session, day_ids: list[int]) -> None:
    if not day_ids:
        return
    now = utc_now()
    db.execute(update(Day).where(Day.id.in_(day_ids)).values(updated_at=now))


class StaleDeletionPreview(ValueError):
    pass


@dataclass
class DeletionReview:
    row: TaskType
    goals: list[TimeGoal]
    planned_count: int
    preview: TaskTypeDeletePreview


def review_deletion(db: Session, task_type_id: int) -> DeletionReview:
    # A deletion never follows a merged ID to its survivor. Creation times
    # distinguish a new type or goal even when SQLite reuses an integer ID.
    row = db.get(TaskType, task_type_id)
    if row is None or row.is_merged:
        raise ValueError("Task type not found")
    if row.name == UNSPECIFIED_TASK_TYPE:
        raise ValueError("The unspecified task type cannot be deleted")

    tasks = db.execute(
        select(Task.id, Task.archived_at, Task.deleted_at)
        .where(Task.task_type_id == task_type_id).order_by(Task.id)
    ).all()
    series = db.execute(
        select(RecurringTemplate.id, RecurringTemplate.created_at)
        .where(RecurringTemplate.task_type_id == task_type_id).order_by(RecurringTemplate.id)
    ).all()
    blocks = db.execute(
        select(TimeBlock.id, TimeBlock.lane, TimeBlock.created_at, TimeBlock.updated_at)
        .where(TimeBlock.task_type_id == task_type_id).order_by(TimeBlock.id)
    ).all()
    goals = list(db.scalars(
        select(TimeGoal).options(joinedload(TimeGoal.targets))
        .where(TimeGoal.task_type_id == task_type_id).order_by(TimeGoal.id)
    ).unique())
    # Only the references being resolved belong here. In particular, target
    # edits live on separate rows and need not update the parent goal.
    facts = [
        goal_type_guard(row),
        [tuple(t) for t in tasks],
        [tuple(s) for s in series],
        [tuple(b) for b in blocks],
        [goal_guard(goal) for goal in goals],
    ]
    token = hashlib.sha256(json.dumps(facts, default=str).encode()).hexdigest()
    archived = sum(t.archived_at is not None and t.deleted_at is None for t in tasks)
    trashed = sum(t.deleted_at is not None for t in tasks)
    usage = TaskTypeListItem(
        **TaskTypeRead.model_validate(row).model_dump(),
        usage_count=len(blocks), task_usage_count=len(tasks),
        active_task_usage_count=len(tasks) - archived - trashed,
        archived_task_usage_count=archived, trashed_task_usage_count=trashed,
        recurring_template_usage_count=len(series), time_goal_usage_count=len(goals),
    )
    preview = TaskTypeDeletePreview(
        task_type=usage, preview_token=token, goal_summaries=[goal_summary(g) for g in goals],
    )
    return DeletionReview(row, goals, sum(b.lane == BlockLane.planned for b in blocks), preview)


def cleanup_affects_actuals(db: Session, task_type_id: int) -> bool:
    # Moving or removing a plan also detaches Actuals linked to it, even
    # when the recorded work has since been assigned a different type.
    plans = select(TimeBlock.id).where(
        TimeBlock.task_type_id == task_type_id, TimeBlock.lane == BlockLane.planned
    )
    return db.scalar(select(TimeBlock.id).where(
        TimeBlock.lane == BlockLane.actual,
        or_(TimeBlock.task_type_id == task_type_id, TimeBlock.planned_block_id.in_(plans)),
    ).limit(1)) is not None


def delete_with_reference_resolution(
    db: Session, task_type_id: int, *, preview_token: str | None, clear_task_references: bool,
    cascade_blocks: bool, migrate_blocks_to: int | None,
    migrate_goals_to: int | None = None, delete_goals: bool = False,
) -> None:
    """Recheck under exclusive writer admission before changing any references."""
    from app.services import battle_plan_service, recurrence_service

    review = review_deletion(db, task_type_id)
    if not preview_token:
        raise StaleDeletionPreview("Review this Task Type in the updated app before deleting it.")
    if preview_token != review.preview.preview_token:
        raise StaleDeletionPreview("The Task Type or its references changed. Review the updated details before deleting.")
    row, goals = review.row, review.goals
    usage = review.preview.task_type
    if cascade_blocks and migrate_blocks_to is not None:
        raise ValueError("Cannot use cascade_blocks and migrate_blocks_to together")
    if (usage.task_usage_count or usage.recurring_template_usage_count) and not clear_task_references:
        raise ValueError("TASK_TYPE_USED_BY_TASKS")
    if clear_task_references:
        battle_plan_service.clear_task_type_references(db, task_type_id)
        recurrence_service.clear_template_type_references(db, task_type_id)
    if delete_goals and migrate_goals_to is not None:
        raise ValueError("Choose either deleting or retargeting Time Goals")
    if migrate_goals_to is not None:
        target = get_task_type(db, migrate_goals_to)
        if target is None or target.id == task_type_id:
            raise ValueError("Choose another Task Type for these Time Goals")
        for goal in goals:
            goal.task_type_id = target.id
    elif delete_goals:
        for goal in goals:
            db.delete(goal)
    elif goals:
        raise ValueError("Delete or retarget this Task Type's Time Goals before deleting the Task Type")
    db.flush()
    desc_pat, desc_esc = _descendants_like(row.name)
    has_descendants = db.execute(
        select(TaskType.id).where(TaskType.name.like(desc_pat, escape=desc_esc)).limit(1)
    ).scalar_one_or_none()
    if has_descendants is not None:
        raise ValueError("TASK_TYPE_HAS_DESCENDANTS")

    if migrate_blocks_to is not None:
        target = get_task_type(db, migrate_blocks_to)
        if target is None:
            raise ValueError("Migrate target task type not found")
        migrate_blocks_to = target.id
        if migrate_blocks_to == task_type_id:
            raise ValueError("Cannot migrate blocks to the same task type")

    if cascade_blocks:
        affected_day_ids = list(
            db.execute(
                select(TimeBlock.day_id).where(TimeBlock.task_type_id == task_type_id).distinct()
            ).scalars().all()
        )
        block_ids = list(
            db.execute(select(TimeBlock.id).where(TimeBlock.task_type_id == task_type_id)).scalars().all()
        )
        if block_ids:
            db.execute(
                update(TimeBlock).where(TimeBlock.planned_block_id.in_(block_ids)).values(planned_block_id=None)
            )
            db.execute(delete(TimeBlock).where(TimeBlock.task_type_id == task_type_id))
            _touch_days(db, affected_day_ids)
    elif migrate_blocks_to is not None:
        affected_day_ids = list(
            db.execute(
                select(TimeBlock.day_id).where(TimeBlock.task_type_id == task_type_id).distinct()
            ).scalars().all()
        )
        if affected_day_ids:
            changed_block_ids = list(
                db.execute(
                    select(TimeBlock.id).where(TimeBlock.task_type_id == task_type_id)
                ).scalars()
            )
            affected_actual_ids = list(
                db.execute(
                    select(TimeBlock.id).where(
                        TimeBlock.lane == BlockLane.actual,
                        or_(
                            TimeBlock.task_type_id == task_type_id,
                            TimeBlock.planned_block_id.in_(changed_block_ids),
                        ),
                    )
                ).scalars()
            )
            if affected_actual_ids:
                db.execute(
                    update(TimeBlock)
                    .where(TimeBlock.id.in_(affected_actual_ids))
                    .values(planned_block_id=None)
                )
                db.execute(
                    update(ActualBlockRecordOperation)
                    .where(
                        ActualBlockRecordOperation.actual_block_id.in_(
                            affected_actual_ids
                        ),
                        ActualBlockRecordOperation.invalidated_at.is_(None),
                        ActualBlockRecordOperation.undone_at.is_(None),
                    )
                    .values(invalidated_at=utc_now())
                )
            db.execute(
                update(TimeBlock)
                .where(TimeBlock.task_type_id == task_type_id)
                .values(task_type_id=migrate_blocks_to)
            )
            _touch_days(db, affected_day_ids)
    elif usage.usage_count:
        raise ValueError("TASK_TYPE_IN_USE")

    db.delete(row)
