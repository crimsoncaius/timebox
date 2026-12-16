"""Apply a planner intent under the same transaction as its delivery receipt."""

import datetime as dt
from typing import Literal
from uuid import UUID

import sqlalchemy as sa
from fastapi import HTTPException
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, TypeAdapter
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.battle_plan import Project, Task
from app.models.day import Day
from app.models.time_block import TimeBlock
from app.schemas.battle_plan import ProjectCreate, ProjectPatch, TaskCreate, TaskPatch, TaskReorder
from app.schemas.day import PlanningCommitCreate
from app.schemas.time_block import PlannedBlockCreate, TimeBlockPatch
from app.services import activity_journal
from app.services import day_service as days
from app.services import task_completion_service as completion
from app.services.battle_plan import projects, tasks
from app.services.google_calendar import linked


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: UUID
    kind: Literal[
        "create",
        "edit",
        "check",
        "project_create",
        "project_edit",
        "project_order",
        "order",
        "complete",
        "reopen",
        "undo",
        "plan",
        "block_create",
        "block_edit",
        "block_delete",
    ]
    target: int | None = Field(None, gt=0, le=2**31 - 1, strict=True)
    date: dt.date | None = None
    timezone: str | None = None
    values: dict = Field(default_factory=dict)
    expected: dict = Field(default_factory=dict)


def require(condition):
    if not condition:
        raise HTTPException(409, "The planner changed. Review the saved change.")


def matches(row, expected, fields):
    require(row is not None and fields == expected.keys())
    for field in fields:
        actual = getattr(row, field)
        value = expected[field]
        if isinstance(actual, dt.datetime):
            value = TypeAdapter(AwareDatetime).validate_python(value)
        elif isinstance(actual, dt.date):
            value = dt.date.fromisoformat(str(value))
        require(actual == value)


def apply(db: Session, body: Action, settings: Settings, now: dt.datetime, owner: UUID):
    kind, target, data, expected = body.kind, body.target, body.values, body.expected
    if kind in ("edit", "check", "project_edit", "complete", "reopen", "undo", "block_edit", "block_delete"):
        require(target is not None)
    if kind == "create":
        require(data.keys() <= TaskCreate.model_fields.keys())
        return tasks.create_task(db, TaskCreate(**data), settings, commit=False).id, {}
    if kind == "project_create":
        return projects.create_project(db, ProjectCreate(**data), commit=False).id, {}
    if kind == "project_edit":
        matches(db.get(Project, target, with_for_update=True), expected, {"name"})
        return projects.patch_project(db, target, ProjectPatch(**data), commit=False).id, {}
    if kind == "project_order":
        rows = db.scalars(sa.select(Project).order_by(Project.position, Project.id).with_for_update())
        require(isinstance(data.get("ids"), list) and all(type(n) is int for n in data["ids"]))
        require([p.id for p in rows] == expected.get("ids") and data.get("ids"))
        projects.reorder_projects(db, data["ids"], commit=False)
        return data["ids"][0], {}
    if kind == "order":
        placements = TaskReorder(**data).placements
        require(
            isinstance(expected.get("placements"), list)
            and all(isinstance(p, dict) for p in expected["placements"])
        )
        require(placements and len(placements) == len(expected.get("placements", [])))
        for item, old in sorted(
            zip(placements, expected["placements"], strict=True), key=lambda pair: pair[0].task_id
        ):
            require(item.task_id == old.get("task_id"))
            matches(
                db.get(Task, item.task_id, with_for_update=True),
                {key: old.get(key) for key in ("status", "position", "is_blocked")},
                {"status", "position", "is_blocked"},
            )
        if data.get("change"):
            require(
                isinstance(data["change"], dict)
                and target in {p.task_id for p in placements}
                and data["change"].keys() <= {"status", "is_blocked"}
            )
            tasks.patch_task(db, target, TaskPatch(**data["change"]), settings, commit=False)
        tasks.reorder_tasks(db, placements, commit=False, position_only=bool(data.get("change")))
        return placements[0].task_id, {}
    if kind.startswith("block_") or kind == "plan":
        require(body.timezone == settings.app_timezone)
        if kind == "plan":
            placements = PlanningCommitCreate(**data).placements
            committed = days.commit_planning_session(db, placements, commit=False)
            ids = [
                next(
                    b.id
                    for d in committed
                    if d.date == p.date
                    for b in d.time_blocks
                    if b.lane == "planned" and b.task_id == p.task_id and b.start_minute == p.start_minute
                )
                for p in placements
            ]
            return ids[0], {"ids": ids}
        require(body.date is not None)
        if kind == "block_create":
            create = PlannedBlockCreate(**data)
            if create.task_id:
                matches(db.get(Task, create.task_id, with_for_update=True), expected, {"ready_to_plan"})
            day = db.scalar(sa.select(Day).where(Day.date == body.date).with_for_update())
            return days.create_time_block(
                db, day or days.create_day(db, body.date), create, commit=False
            ).id, {}
        activity_journal.lock(db)
        day = db.scalar(sa.select(Day).where(Day.date == body.date))
        require(day is not None and target)

        def check_block(block):
            matches(block, expected, {"start_minute", "end_minute", "name", "note", "task_id", "task_type_id"})
            require(block.lane == "planned" and block.start_at is None and not linked(db, target))

        if kind == "block_delete":
            days.delete_time_block(db, day, target, commit=False, check_locked=check_block)
        else:
            require(data.keys() <= TimeBlockPatch.model_fields.keys())
            require(all(data[k] is not None for k in {"start_minute", "end_minute"} & data.keys()))
            days.patch_time_block(
                db, day, target, TimeBlockPatch(**data), commit=False, check_locked=check_block
            )
        return target, {}
    require(target)
    if kind in ("complete", "undo"):
        activity_journal.lock(db)
    parent = db.scalar(sa.select(Task.parent_id).where(Task.id == target))
    if parent:
        db.get(Task, parent, with_for_update=True)
    row = db.get(Task, target, with_for_update=True)
    require(row and not row.deleted_at and not row.archived_at)
    if kind == "edit":
        fields = set(data)
        require(fields and fields <= TaskPatch.model_fields.keys())
        for group in ({"deadline_at", "deadline_date"}, {"is_blocked", "blocking_reason"}):
            if fields & group:
                fields |= group
        matches(row, expected, fields)
        tasks.patch_task(db, target, TaskPatch(**data), settings, commit=False)
    elif kind == "check":
        matches(row, expected, {"checked"})
        require(isinstance(data.get("checked"), bool))
        completion.set_subtask_checked(db, target, checked=data["checked"], commit=False)
    elif kind == "undo":
        token = db.scalar(
            sa.text("""SELECT intent->'result'->>'undo_token' FROM battle_plan_sync_receipts
            WHERE account_id=:owner AND operation_id=:op AND task_id=:task"""),
            {"owner": owner, "op": UUID(str(data.get("operation"))), "task": target},
        )
        require(token)
        completion.undo_task_completion(db, target, token, commit=False)
    else:
        require(not row.parent_id and not row.recurring_template_id and not row.recurrence_kind)
        matches(row, expected, {"status", "completed_at"})
        if kind == "reopen":
            completion.reopen_task(db, target, commit=False)
        else:
            captured = TypeAdapter(AwareDatetime).validate_python(data.get("captured_at"))
            require(captured <= now + dt.timedelta(minutes=2))
            # A delayed completion must never end a different device's newly started recording.
            running = db.scalar(
                sa.select(TimeBlock.id).where(
                    TimeBlock.lane == "actual", TimeBlock.task_id == target, TimeBlock.end_at.is_(None)
                )
            )
            require(running == data.get("running_id"))
            _, token, removed = completion.complete_task(db, target, captured, settings, commit=False)
            return target, {"undo_token": token, "removed": removed}
    return target, {}
