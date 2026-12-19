from datetime import date
from typing import Any, Literal

from pydantic import AwareDatetime, Field
from tool_inputs import ADD, CHANGE, READ, Fields, Id, Name, Priority, Title


class TaskFields(Fields):
    project_id: Id | None = None
    task_type_id: Id | None = Field(None, description="Omit to infer from title on create or preserve on edit. Null clears. An existing ID overrides inference.")
    deadline_date: date | None = None
    deadline_at: AwareDatetime | None = None
    reminder_at: AwareDatetime | None = None
    urgency: Priority | None = None
    importance: Priority | None = None
    ready_to_plan: bool = False
    is_blocked: bool = False
    blocking_reason: str | None = None
    status: Literal["open", "in_progress"] = "open"
    description: str = ""


class TaskPatch(TaskFields):
    title: Title | None = None


def register(server, request, task_details):
    @server.tool(annotations=READ)
    async def get_classification_questions() -> dict[str, Any]:
        """Read optional reporting questions on request. Never delay a capture to ask."""
        return await request("GET", "/task-types/clarifications")

    @server.tool(annotations=CHANGE)
    async def answer_classification_question(
        name: Title, task_type_id: Id | None, new_root: Name | None = None
    ) -> dict[str, Any]:
        """Only with explicit permission, remember an offered ID for future exact names.
        For an offered path without an ID, pass its exact new_root and null task_type_id to create and remember it.
        Null alone skips. Prior records stay unchanged.
        """
        return await request("PUT", "/task-types/clarifications",
                             json={"name": name, "task_type_id": task_type_id, "new_root": new_root})

    @server.tool(annotations=READ)
    async def get_task(task_id: Id, include_description: bool = False) -> dict[str, Any]:
        """Read one task by ID. Include its Task Description only when the user specifically asks for it."""
        row = await request("GET", f"/tasks/{task_id}")
        details = task_details(row)
        if include_description:
            details["description"] = row["description"]
        return details

    @server.tool(annotations=ADD)
    async def create_task(title: Title, fields: TaskFields | None = None) -> dict[str, Any]:
        """Create a Battle Plan Task. Use in_progress for Active, open for To Do. Use either a deadline_date or an offset-aware deadline_at."""
        body = fields.body() if fields else {}
        return task_details(await request("POST", "/tasks", json={**body, "title": title}))

    @server.tool(annotations=CHANGE)
    async def update_task(task_id: Id, changes: TaskPatch) -> dict[str, Any]:
        """Edit only supplied fields. Null clears a project, Task Type, deadline, priority or reminder.
        Use title alone to rename a Subtask. Use complete_task or reopen_task to change completion.
        """
        return task_details(await request("PATCH", f"/tasks/{task_id}", json=changes.body()))

    @server.tool(annotations=ADD)
    async def create_subtask(task_id: Id, title: Title) -> dict[str, Any]:
        """Add a first-level checklist entry to an incomplete Battle Plan Task."""
        return task_details(await request("POST", "/tasks", json={"parent_id": task_id, "title": title}))

    @server.tool(annotations=CHANGE)
    async def set_subtask_checked(subtask_id: Id, checked: bool) -> dict[str, Any]:
        """Check or uncheck a Subtask without completing its parent."""
        action = "check" if checked else "uncheck"
        return await request("POST", f"/subtasks/{subtask_id}/{action}")

    @server.tool(annotations=CHANGE)
    async def complete_task(task_id: Id) -> dict[str, Any]:
        """Complete a task now. For duplicate titles, ask which Project and use the task ID from the matching row.
        May stop linked tracking and remove future plans. Returns an undo token.
        """
        result = await request("POST", f"/tasks/{task_id}/complete")
        return {**result, "task": task_details(result["task"])}

    @server.tool(annotations=CHANGE)
    async def undo_task_completion(task_id: Id, undo_token: str) -> dict[str, Any]:
        """Undo the specific completion identified by the token returned by complete_task."""
        return task_details(
            await request("POST", f"/tasks/{task_id}/undo-completion", json={"undo_token": undo_token})
        )

    @server.tool(annotations=CHANGE)
    async def reopen_task(task_id: Id) -> dict[str, Any]:
        """Reopen a completed task."""
        return task_details(await request("POST", f"/tasks/{task_id}/reopen"))

    @server.tool(annotations=CHANGE)
    async def trash_task(task_id: Id) -> dict[str, Any]:
        """Move a task to Trash. Use restore_task to recover it."""
        return task_details(await request("DELETE", f"/tasks/{task_id}"))

    @server.tool(annotations=CHANGE)
    async def restore_task(task_id: Id) -> dict[str, Any]:
        """Restore a task from Trash."""
        return await request("POST", f"/tasks/{task_id}/restore")

    @server.tool(annotations=CHANGE)
    async def archive_completed_tasks(task_ids: list[Id]) -> dict[str, Any]:
        """Archive the selected completed tasks."""
        return await request("POST", "/tasks/archive-completed", json={"task_ids": task_ids})

    @server.tool(annotations=CHANGE)
    async def unarchive_task(task_id: Id) -> dict[str, Any]:
        """Return an archived task to the active Battle Plan."""
        return await request("POST", f"/tasks/{task_id}/unarchive")

    @server.tool(annotations=ADD)
    async def create_project(name: Name) -> dict[str, Any]:
        """Create a named Project for Battle Plan Tasks."""
        return await request("POST", "/projects", json={"name": name})

    @server.tool(annotations=CHANGE)
    async def rename_project(project_id: Id, name: Name) -> dict[str, Any]:
        """Rename a Project."""
        return await request("PATCH", f"/projects/{project_id}", json={"name": name})

    @server.tool(annotations=CHANGE)
    async def delete_project(project_id: Id, confirm_delete_project_and_tasks: bool) -> dict[str, Any]:
        """Permanently delete a Project and every assigned task. Obtain explicit confirmation of both effects."""
        if not confirm_delete_project_and_tasks:
            raise ValueError("Confirm deletion of both the project and its tasks.")
        return await request("DELETE", f"/projects/{project_id}")

    @server.tool(annotations=ADD)
    async def create_task_type(name: Name) -> dict[str, Any]:
        """Create the full Task Type path requested or approved by the user.
        If you suggest a new category, ask before creating it.
        """
        return await request("POST", "/task-types", json={"name": name})

    @server.tool(annotations=CHANGE)
    async def rename_task_type(task_type_id: Id, name: Name) -> dict[str, Any]:
        """Rename or reparent to an unused full path. An existing destination requires a merge in the Timebox app."""
        return await request("PATCH", f"/task-types/{task_type_id}", json={"name": name})

    @server.tool(annotations=READ)
    async def preview_task_type_merge(source_id: Id, target_id: Id) -> dict[str, Any]:
        """Preview a Task Type merge. Explain the permanent effects and how the user can confirm in Timebox."""
        preview = await request("POST", f"/task-types/{source_id}/merge-preview", json={"target_id": target_id})
        preview.pop("preview_token")
        preview["confirmation_location"] = "timebox_app"
        preview["next_step"] = (
            "Keep the whole branch intact for review, including descendants listed as moves. Only the user can "
            "apply this preview. A chat confirmation still requires the user to finish in Timebox. "
            "The merge is permanent and has no undo. In the Timebox app, open Task Types, "
            f"open the path editor for {preview['source_name']}, and enter {preview['target_name']}. "
            "Choose Review merge, check the affected work, then choose Confirm merge to apply it."
        )
        return preview
