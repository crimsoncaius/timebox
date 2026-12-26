"""Apply a planner intent under the same transaction as its delivery receipt."""

import datetime as dt
from typing import Literal
from uuid import UUID

import sqlalchemy as sa
from fastapi import HTTPException
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, TypeAdapter
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.assistant import AssistantTaskProposal
from app.models.battle_plan import Project, Task, TaskCompletionOperation
from app.models.day import Day
from app.models.task_type import TaskType
from app.models.time_block import TimeBlock
from app.schemas.battle_plan import ProjectCreate, ProjectPatch, TaskCreate, TaskPatch, TaskReorder
from app.schemas.day import PlanningCommitCreate
from app.schemas.task_type import TaskTypeCreate, TaskTypePatch
from app.schemas.time_block import PlannedBlockCreate, TimeBlockPatch
from app.services import activity_journal, task_type_service
from app.services import day_service as days
from app.services import task_completion_service as completion
from app.services.battle_plan import projects, tasks
from app.services.google_calendar import linked
from app.services.task_type_paths import canonicalize_task_type_path, path_prefixes


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: UUID
    kind: Literal[
        "create",
        "edit",
        "check",
        "type_create",
        "type_edit",
        "project_create",
        "project_edit",
        "project_order",
        "trash",
        "undo_trash",
        "archive",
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


def assigned(rows, *fields):
    """Report server-chosen values of new records, in the order of their IDs.

    A client can queue an edit before it learns them. It replaces its guess in
    that edit's expected fields, so a later change by another device still conflicts.
    """
    return {"created": [{field: getattr(row, field) for field in fields} for row in rows]}


def matches(row, expected, fields):
    require(row is not None and fields == expected.keys())
    for field in fields:
        actual = getattr(row, field)
        value = expected[field]
        # An empty field on either side has no date to parse. Compare it as is, so
        # a value another device added or removed is a conflict, not bad input.
        if value is None or actual is None:
            pass
        elif isinstance(actual, dt.datetime):
            value = TypeAdapter(AwareDatetime).validate_python(value)
        elif isinstance(actual, dt.date):
            value = dt.date.fromisoformat(str(value))
        require(actual == value)


def matches_completion(db: Session, row: Task, expected: dict) -> None:
    fields = {"status", "completed_at"}
    if "completion_generation" in expected:
        require(type(expected["completion_generation"]) is int)
        matches(row, expected, fields | {"completion_generation"})
        return

    # Older queues didn't record a generation. Never infer one from the
    # snapshot at reconnect. Reopen left the previous status behind, while
    # Undo restored it but retained the original completion record.
    matches(row, expected, fields)
    require(row.completion_generation == 0)
    if row.completed_at is None:
        require(row.last_non_completed_status is None)
        prior = sa.exists().where(TaskCompletionOperation.root_task_id == row.id)
        # Dated Assistant completions used only a proposal receipt. Two
        # transitions since creation are needed to return to an open Task.
        if row.version >= 3:
            instants = AssistantTaskProposal.receipt["effects"]["completion_instants"]
            prior |= sa.exists().where(
                AssistantTaskProposal.undo_receipt["outcome"].as_string() == "applied",
                sa.cast(instants, JSONB).contains([{"target_id": row.id}]),
            )
        require(not db.scalar(sa.select(prior)))


def change_type(db: Session, body: Action):
    # A path may create several ancestors. Bind each provisional ID to its
    # named path, even if another device created an ancestor in the meantime.
    data = body.values
    require(data.keys() == {"name", "paths"} and isinstance(data["name"], str))
    name = canonicalize_task_type_path(data["name"])
    paths = data["paths"]
    creating = body.kind == "type_create"
    prefixes = path_prefixes(name)
    require(isinstance(paths, list) and all(isinstance(path, str) for path in paths))
    require(paths == [p for p in prefixes if p in paths])
    require((name in paths) == creating)
    task_type_service.lock_type_paths(db)
    rows = db.scalars(sa.select(TaskType).order_by(TaskType.id).with_for_update()).all()
    existing = {row.name for row in rows if not row.is_merged}
    require(all(p in existing or p in paths for p in prefixes[:-1]))
    if creating:
        require(not body.expected and body.target is None)
        row = task_type_service.create_task_type(db, TaskTypeCreate(name=name), commit=False)
    else:
        root = next((r for r in rows if r.id == body.target and not r.is_merged), None)
        require(root is not None and root.name == body.expected.get("name"))
        branch = {r.name: r.id for r in rows if not r.is_merged and r.name.startswith(root.name + "/")}
        children = body.expected.get("children")
        require(isinstance(children, list) and len(children) == len(branch))
        require(all(isinstance(child, dict) and isinstance(child.get("name"), str)
                    and child.get("task_type_id") == branch.get(child["name"]) and child["name"] in branch
                    for child in children))
        require(len({child["name"] for child in children}) == len(branch))
        require(not name.startswith(root.name + "/"))
        row = task_type_service.patch_task_type(db, root.id, TaskTypePatch(name=name), commit=False)
    resolved = dict(db.execute(sa.select(TaskType.name, TaskType.id).where(
        TaskType.name.in_(paths), TaskType.is_merged.is_(False)
    )).all())
    require(len(resolved) == len(paths))
    return row.id, {"ids": [resolved[p] for p in paths]}


def apply(db: Session, body: Action, settings: Settings, now: dt.datetime, owner: UUID):
    kind, target, data, expected = body.kind, body.target, body.values, body.expected
    if kind in ("edit", "check", "project_edit", "complete", "reopen", "undo", "block_edit", "block_delete"):
        require(target is not None)
    if kind == "create":
        require(data.keys() <= TaskCreate.model_fields.keys())
        row = tasks.create_task(db, TaskCreate(**data), settings, commit=False)
        return row.id, assigned([row], "position", "task_type_id")
    if kind in ("type_create", "type_edit"):
        return change_type(db, body)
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
    if kind == "archive":
        selected = data.get("placements")
        require(isinstance(selected, list) and selected)
        require(all(isinstance(p, dict) and type(p.get("task_id")) is int
                    and 0 < p["task_id"] < 2**31 and isinstance(p.get("title"), str) for p in selected))
        titles = {p["task_id"]: p["title"] for p in selected}
        require(len(titles) == len(selected))
        rows = db.scalars(sa.select(Task).where(Task.id.in_(titles)).order_by(Task.id).with_for_update()).all()
        require(len(rows) == len(titles) and all(
            not row.archived_at and not row.deleted_at and row.title == titles[row.id]
            and row.status == "completed" and row.parent_id is None for row in rows
        ))
        tasks.archive_tasks(db, list(titles), commit=False, now=now)
        return rows[0].id, {}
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
            blocks = [
                next(
                    b
                    for d in committed
                    if d.date == p.date
                    for b in d.time_blocks
                    if b.lane == "planned" and b.task_id == p.task_id and b.start_minute == p.start_minute
                )
                for p in placements
            ]
            ids = [b.id for b in blocks]
            return ids[0], {"ids": ids} | assigned(blocks, "task_type_id")
        require(body.date is not None)
        if kind == "block_create":
            create = PlannedBlockCreate(**data)
            if create.task_id:
                matches(db.get(Task, create.task_id, with_for_update=True), expected, {"ready_to_plan"})
            block = days.create_time_block(db, body.date, create, commit=False)
            return block.id, assigned([block], "task_type_id")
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
    if kind == "undo_trash":
        require(row and row.deleted_at and not row.archived_at)
        deleted = db.scalar(
            sa.text("""SELECT intent->'result'->>'trashed_at' FROM battle_plan_sync_receipts
            WHERE account_id=:owner AND operation_id=:op AND task_id=:task"""),
            {"owner": owner, "op": UUID(str(data.get("operation"))), "task": target},
        )
        require(deleted and row.deleted_at == dt.datetime.fromisoformat(deleted))
        tasks.restore_task(db, target, commit=False)
        return target, {}
    require(row and not row.deleted_at and not row.archived_at)
    if kind == "trash":
        matches(row, expected, {"title", "checked"} if parent else {"title", "status"})
        tasks.trash_task(db, target, commit=False, now=now)
        return target, {"trashed_at": now.isoformat()}
    if kind == "edit":
        fields = set(data)
        require(fields and fields <= TaskPatch.model_fields.keys())
        for group in ({"deadline_at", "deadline_date"}, {"is_blocked", "blocking_reason"}):
            if fields & group:
                fields |= group
        if (
            "task_type_id" in data
            and expected.get("task_type_id", target) is None
            and (row.inference_token or "").startswith("applied:")
        ):
            # Only automatic classification has set this type since the person saw
            # it empty. Their explicit choice, including Unset, takes precedence.
            expected = expected | {"task_type_id": row.task_type_id}
        matches(row, expected, fields)
        tasks.patch_task(db, target, TaskPatch(**data), settings, commit=False)
    elif kind == "check":
        # Newer clients also send the title the person saw. Queued checks from
        # older ones carry only the previous state.
        fields = {"checked"} | (expected.keys() & {"title"})
        if isinstance(expected.get("title"), str):
            expected = expected | {"title": expected["title"].strip()}
        matches(row, expected, fields)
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
        matches_completion(db, row, expected)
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
