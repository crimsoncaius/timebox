"""Review Project and Task Type changes using their existing lifecycle rules."""
from typing import Annotated, Literal

from pydantic import Field, model_validator
from sqlalchemy import func, select

from app.core.config import get_settings
from app.models.activity import ActivityState
from app.models.battle_plan import Project, RecurringTemplate, Task
from app.models.time_block import BlockLane, TimeBlock
from app.models.time_goal import TimeGoal
from app.schemas.battle_plan import ProjectCreate, ProjectPatch
from app.schemas.task_type import TaskTypeCreate, TaskTypePatch
from app.services import task_type_merge, task_type_service
from app.services.assistant_change_review import ChangeReview
from app.services.assistant_tasks import SavedId, Strict
from app.services.battle_plan import projects
from app.services.battle_plan._shared import _clean_name
from app.services.task_type_paths import canonicalize_task_type_path, path_prefixes

ProjectName = Annotated[str, Field(min_length=1, max_length=200)]
TypePath = Annotated[str, Field(min_length=1, max_length=500)]


class CreateProject(Strict):
    action: Literal["create_project"]
    name: ProjectName


class RenameProject(Strict):
    action: Literal["rename_project"]
    project_id: SavedId
    name: ProjectName


class DeleteProject(Strict):
    action: Literal["delete_project"]
    project_id: SavedId


class AnswerClassification(Strict):
    action: Literal["answer_classification"]
    name: TypePath
    task_type_id: SavedId | None
    new_root: TypePath | None = None


class CreateTaskType(Strict):
    action: Literal["create_task_type"]
    path: TypePath


class RenameTaskType(Strict):
    action: Literal["rename_task_type"]
    task_type_id: SavedId
    path: TypePath


class MergeTaskTypes(Strict):
    action: Literal["merge_task_types"]
    task_type_id: SavedId
    destination_id: SavedId


class DeleteTaskType(Strict):
    action: Literal["delete_task_type"]
    task_type_id: SavedId
    clear_task_references: bool = False
    block_resolution: Literal["delete", "move"] | None = None
    destination_id: SavedId | None = None

    @model_validator(mode="after")
    def valid_destination(self):
        if (self.block_resolution == "move") != (self.destination_id is not None):
            raise ValueError("Provide a destination Task Type only when moving Blocks")
        return self


def canonical(intent):
    command = intent.model_dump()
    if "path" in command:
        repaired = "/".join(" ".join(part.split()) for part in command["path"].split("/") if part.strip())
        command["path"] = canonicalize_task_type_path(repaired)
    if "name" in command:
        command["name"] = _clean_name(command["name"])
    return command


def prepare_project(db, command, *, apply=False):
    action = command["action"]
    project_id = command.get("project_id")
    project = db.get(Project, project_id) if project_id is not None else None
    if project_id is not None and project is None:
        raise ValueError("Project not found")
    if action == "delete_project":
        tasks = list(db.execute(select(Task.id, Task.title).where(Task.project_id == project.id).order_by(Task.id)))
        title = f"Delete Project {project.name}"
        details = [f"This permanently deletes the Project and all {len(tasks)} assigned Battle Plan Tasks."]
        if apply:
            projects.delete_project(db, project.id)
        return ChangeReview(title, details, "Delete Project and its Tasks", [project.name, [tuple(t) for t in tasks]])
    name = command["name"]
    conflict = select(Project.id).where(func.lower(Project.name) == name.lower())
    if project is not None:
        conflict = conflict.where(Project.id != project.id)
    if db.scalar(conflict) is not None:
        raise ValueError("A Project with this name already exists")
    if project is None:
        if apply:
            projects.create_project(db, ProjectCreate(name=name))
        return ChangeReview(f"Create Project {name}", [], "Create Project", name)
    if apply:
        projects.patch_project(db, project.id, ProjectPatch(name=name))
    return ChangeReview(f"Rename Project {project.name}", [f"New Project name · {name}"], "Rename Project", project.name)


def saved_type(rows, type_id):
    row = next((item for item in rows if item.id == type_id), None)
    if row is None:
        raise ValueError("Choose an existing Task Type")
    return row


def usage_details(task_counts, planned, actual, series):
    return f"{task_counts[0]} active, {task_counts[1]} archived, and {task_counts[2]} trashed Tasks · {planned} Planned Blocks · {actual} Actual Blocks · {series} Recurring Task Series"


def prepare_type_deletion(db, command, row, rows, *, apply):
    if any(r.name.startswith(row.name + "/") for r in rows):
        raise ValueError("Task Type still has saved subpaths")
    tasks = list(db.execute(select(Task.id, Task.archived_at, Task.deleted_at).where(Task.task_type_id == row.id).order_by(Task.id)))
    series = list(db.scalars(select(RecurringTemplate.id).where(RecurringTemplate.task_type_id == row.id).order_by(RecurringTemplate.id)))
    blocks = list(db.execute(select(TimeBlock.id, TimeBlock.lane).where(TimeBlock.task_type_id == row.id).order_by(TimeBlock.id)))
    if db.scalar(select(TimeGoal.id).where(TimeGoal.task_type_id == row.id).limit(1)) is not None:
        raise ValueError("Delete or retarget this Task Type’s Time Goals before deleting it")
    clear = command["clear_task_references"]
    if (tasks or series) and not clear:
        raise ValueError("Ask whether referencing Tasks and Recurring Task Series should become Unset")
    resolution = command["block_resolution"]
    if blocks and resolution is None:
        raise ValueError("Ask whether to delete referencing Blocks or move them to an existing Task Type")
    if resolution:
        activity = db.get(ActivityState, 1)
        if get_settings().activity_tracking_dev or (activity is not None and activity.enabled):
            raise ValueError("Block deletion and migration through Task Type deletion are unavailable while the activity journal is enabled")
    destination = saved_type(rows, command["destination_id"]) if resolution == "move" else None
    if destination and destination.id == row.id:
        raise ValueError("Choose another Task Type for these Blocks")
    inactive = [bool(t.archived_at and not t.deleted_at) for t in tasks]
    trashed = sum(t.deleted_at is not None for t in tasks)
    planned = sum(b.lane == BlockLane.planned for b in blocks)
    counts = (len(tasks) - sum(inactive) - trashed, sum(inactive), trashed)
    details = [usage_details(counts, planned, len(blocks) - planned, len(series))]
    if clear:
        details.append("Referencing Tasks and Recurring Task Series will become Unset, including archived and trashed Tasks. Restoring a Task will not restore its Task Type.")
    if resolution == "delete":
        details.append("Referencing Planned Blocks and Actual Blocks will be deleted permanently.")
    if destination:
        details.append(f"Referencing Planned Blocks and Actual Blocks will move to {destination.name}. This can detach linked Actual Blocks from their Planned Blocks.")
    if apply:
        task_type_service.delete_with_reference_resolution(
            db, row.id, clear_task_references=clear, cascade_blocks=resolution == "delete",
            migrate_blocks_to=destination.id if destination else None,
        )
    guard = [row.id, row.name, [tuple(t) for t in tasks], series, [tuple(b) for b in blocks], details]
    return ChangeReview(f"Delete Task Type {row.name}", details, "Delete Task Type", guard)


def prepare_task_type(db, command, *, apply=False):
    action = command["action"]
    task_type_id = command.get("task_type_id")
    if action == "answer_classification":
        from app.services.task_type_inference import Answer, answer_question
        title, guard = answer_question(db, Answer(name=command["name"], task_type_id=task_type_id, new_root=command.get("new_root")), apply=apply)
        return ChangeReview(title, ["Past entries stay unchanged."], "Save preference", guard)
    rows = task_type_service.list_task_types(db)
    if action == "merge_task_types":
        preview = task_type_merge.preview(db, task_type_id, command["destination_id"])
        details = ["This permanently combines the branches and their history."]
        counts = (preview.task_count - preview.archived_task_count - preview.trashed_task_count,
                  preview.archived_task_count, preview.trashed_task_count)
        details.append(usage_details(counts, preview.planned_block_count, preview.actual_block_count, preview.recurring_series_count))
        if preview.time_goal_count:
            details.append(f"{preview.time_goal_count} Time Goals will follow the surviving Task Types.")
        details += [f"{c.source_name} → {c.target_name} ({c.action})" for c in preview.changes if c.source_id != task_type_id]
        if apply:
            task_type_merge.merge(db, task_type_id, command["destination_id"], preview.preview_token)
        return ChangeReview(f"Merge {preview.source_name} into {preview.target_name}", details, "Merge Task Types",
                            preview.preview_token)
    row = saved_type(rows, task_type_id) if task_type_id is not None else None
    if row and row.name == task_type_service.UNSPECIFIED_TASK_TYPE:
        raise ValueError("The unspecified Task Type is protected")
    if action == "delete_task_type":
        return prepare_type_deletion(db, command, row, rows, apply=apply)

    path = command["path"]
    if row and path == task_type_service.UNSPECIFIED_TASK_TYPE:
        raise ValueError("The unspecified Task Type is protected")
    names = {r.name: r.id for r in rows}
    if row and path.startswith(row.name + "/"):
        raise ValueError("A Task Type cannot move inside its own branch")
    branch = [r for r in rows if row and (r.id == row.id or r.name.startswith(row.name + "/"))]
    replacements = {r.id: path + r.name[len(row.name):] for r in branch}
    for name in replacements.values() if row else [path]:
        if name in names and names[name] not in replacements:
            raise ValueError("That Task Type Path already exists. Ask before proposing a permanent Task Type Merge.")
    parents = [(prefix, names.get(prefix)) for prefix in path_prefixes(path)[:-1]]
    new_parents = [prefix for prefix, id_ in parents if id_ is None]
    details = [f"Also create the parent Task Type {prefix}." for prefix in new_parents]
    if row is None:
        if apply:
            task_type_service.create_task_type(db, TaskTypeCreate(name=path))
        return ChangeReview(f"Create Task Type {path}", details, "Create Task Type", parents)
    details.insert(0, f"New Task Type Path · {path}")
    details += [f"{child.name} → {replacements[child.id]}" for child in branch if child.id != row.id]
    if apply:
        task_type_service.patch_task_type(db, row.id, TaskTypePatch(name=path))
    return ChangeReview(f"Rename Task Type {row.name}", details, "Rename Task Type",
                        [parents, [(r.id, r.name) for r in branch]])
