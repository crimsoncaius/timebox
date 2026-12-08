"""Review and apply ordinary Task lifecycle and ordering changes."""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select

from app.models.battle_plan import Task
from app.models.time_block import TimeBlock
from app.schemas.battle_plan import TaskPlacement
from app.services.battle_plan import tasks
from app.services.battle_plan._shared import TRASH_DAYS

LIFECYCLE_ACTIONS = {
    "trash_task": "deleted_at", "restore_task": "deleted_at", "delete_task": "deleted_at",
    "archive_task": "archived_at", "unarchive_task": "archived_at",
}
ORDER_ACTIONS = {"set_task_position", "move_subtask", "remove_subtask"}


def state_name(state):
    if state["deleted_at"]:
        return "trash"
    return "archived" if state["archived_at"] else "active"


def lifecycle_review(db, action, task_id, state, now, wire):
    before = state_name(state)
    if before == "trash" and datetime.fromisoformat(state["deleted_at"]) < now - timedelta(days=TRASH_DAYS):
        raise ValueError("This Task's Trash retention period has ended")
    if action == "trash_task" and before != "trash":
        after = "trash"
    elif action == "restore_task" and before == "trash":
        after = "archived" if state["archived_at"] else "active"
    elif action == "archive_task" and before == "active" and state["status"] == "completed":
        after = "archived"
    elif action == "unarchive_task" and before == "archived":
        after = "active"
    elif action == "delete_task" and before == "trash":
        after = "deleted"
    else:
        raise ValueError("Task must be eligible for the requested lifecycle action")
    children = list(db.scalars(select(Task).where(Task.parent_id == task_id).order_by(Task.id)))
    field = LIFECYCLE_ACTIONS[action]
    child_guards = []
    for child in children:
        values = {"id": child.id, field: wire(getattr(child, field))}
        if action == "trash_task":
            values.update(reminder_claim_token=child.reminder_claim_token,
                          reminder_claim_until=wire(child.reminder_claim_until))
        if action == "delete_task":
            values["version"] = child.version
        child_guards.append(values)
    if action == "delete_task" and db.scalar(select(TimeBlock.id).where(
            TimeBlock.task_id.in_([task_id, *(child.id for child in children)])).limit(1)) is not None:
        raise ValueError("Permanent deletion of Tasks linked to Blocks requires Battle Plan")
    effect = {"affected_subtask_ids": [c.id for c in children]} if children else {}
    return before, after, child_guards, effect


def apply(db, op, now, *, status=None):
    action = op["op"]
    if action in LIFECYCLE_ACTIONS:
        task_id = op["target"]["id"]
        if action == "trash_task":
            tasks.trash_task(db, task_id, commit=False, now=now)
        elif action == "archive_task":
            tasks.archive_tasks(db, [task_id], commit=False, now=now)
        else:
            mutate = {"restore_task": tasks.restore_task, "unarchive_task": tasks.unarchive_task,
                      "delete_task": tasks.permanently_delete_task}[action]
            mutate(db, task_id, commit=False)
    elif action == "set_task_position":
        task_id = op["target"]["id"]
        tasks.reorder_tasks(db, [TaskPlacement(task_id=task_id, status=status, position=op["position"])],
                            commit=False, position_only=True)
    elif action == "remove_subtask":
        tasks.trash_task(db, op["subtask_id"], commit=False, now=now)
    elif action == "move_subtask":
        child = db.get(Task, op["subtask_id"])
        parent = db.get(Task, op["destination_parent_id"])
        if child.parent_id != parent.id:
            child.parent = parent
            child.project_id = parent.project_id
        child.position = op["position"]
        db.flush()
