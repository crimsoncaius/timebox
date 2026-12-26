"""The model cannot authorize a save. Intersect the original grant with live policy."""

import datetime as dt
import os
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.core.time import as_utc, utc_now
from app.models.assistant import (
    AssistantAttempt,
    AssistantCommand,
    AssistantConversation,
    AssistantPreferences,
)
from app.models.battle_plan import Task
from app.models.time_block import TimeBlock
from app.services import assistant_storage

Category = Literal["create", "edit", "complete", "trash", "schedule", "recording", "tracking", "habits"]
CATEGORIES = ("create", "edit", "complete", "trash", "schedule", "recording", "tracking", "habits")


class Update(BaseModel, extra="forbid"):
    version: int = Field(ge=0)
    mode: Literal["ask", "automatic", "custom"] | None = None
    categories: set[Category] | None = None
    pause: bool | None = None


def expanded():
    return os.getenv("TIMEBOX_ASSISTANT_AUTOMATIC", "0") == "1"


def defaults():
    return AssistantPreferences(id=1, mode="automatic", categories=list(CATEGORIES), version=0)


def public(row):
    until = as_utc(row.paused_until) if row.paused_until else None
    return dict(
        mode=row.mode,
        categories=row.categories,
        version=row.version,
        expanded=expanded(),
        paused_until=until if until and until > utc_now() else None,
    )


def preferences(change=None):
    with assistant_storage.write_session("assistant-policy") as db:
        row = db.get(AssistantPreferences, 1, with_for_update=True) or defaults()
        if change:
            if change.version != row.version:
                raise HTTPException(409, "Assistant settings changed. Refresh before saving.")
            if change.mode:
                row.mode = change.mode
            if change.categories is not None:
                row.categories = sorted(change.categories)
            if change.pause is not None:
                row.paused_until = utc_now() + dt.timedelta(hours=1) if change.pause else None
            row.version += 1
            db.add(row)
            db.commit()
        return public(row)


def grant(db, thread=None):
    row = db.get(AssistantPreferences, 1) or defaults()
    if (
        (thread and (thread.ask_before or thread.deleted_at))
        or row.mode == "ask"
        or public(row)["paused_until"]
    ):
        return set()
    return set(row.categories if row.mode == "custom" else CATEGORIES)


def allows(db, key, *categories):
    job = db.get(AssistantCommand, key)
    attempt = db.scalar(select(AssistantAttempt).where(AssistantAttempt.run_id == key))
    thread_id = attempt.conversation_id if attempt else job.conversation_id if job else None
    thread = db.get(AssistantConversation, thread_id) if thread_id else None
    allowed = grant(db, thread)
    if job:
        allowed.intersection_update(job.request.get("allowed", CATEGORIES))
        if job.conversation_id and job.conversation_id != thread_id:
            allowed.intersection_update(grant(db, db.get(AssistantConversation, job.conversation_id)))
    return bool(categories) and set(categories) <= allowed


def may_expand(job):
    return bool(
        job
        and job.request.get("expanded")
        and expanded()
        and "account_policy_v1" in (job.request["body"].get("capabilities") or ())
        and job.request.get("allowed")
        and not job.request["body"].get("reply_to")
    )


def task_categories(operations):
    kinds = {
        "create_task": "create",
        "add_subtask": "create",
        "complete_now": "complete",
        "set_subtask_checked": "complete",
        "reopen_task": "complete",
        "trash_task": "trash",
        "patch_task": "edit",
        "rename_subtask": "edit",
    }
    return {kinds.get(item["op"], "unsupported") for item in operations}


def eligible(db, key, task, plan, recording, habit):
    """Count effects across the instruction. Domain guards can further narrow this."""
    categories = set()
    count = 0
    task_ids, block_ids = set(), set()
    if task:
        operations = task.review["operations"]
        categories.update(task_categories(operations))
        task_ids.update(int(key) for key in task.guards["tasks"])
        for target in task.review["review_targets"]:
            if "id" in target["target"]:
                task_ids.add(target["target"]["id"])
            else:
                count += 1
        count += len(task_ids)
        if task.guards.get("series"):
            return False
    if plan:
        categories.add("schedule")
        for command in plan.command.get("changes", [plan.command]):
            if command.get("remaining_task_ids"):
                return False
            if command["action"] not in (
                "create_planned_block",
                "edit_planned_block",
                "move_planned_block",
                "delete_planned_block",
                "commit_plan",
            ):
                return False
            if command.get("block_id"):
                block_ids.add(command["block_id"])
            else:
                count += len(command.get("placements", [command]))
        count += len(block_ids)
    if recording:
        categories.add("recording")
        count += 1
    if habit:
        if habit.kind != "habit_ticks" or habit.applier != "server":
            return False
        categories.add("habits")
        count += sum(item.get("count", 1) for item in habit.review["changes"])
    if not 0 < count <= 5 or not allows(db, key, *categories):
        return False
    job = db.get(AssistantCommand, key)
    if not job:
        return True
    # Corrections must amend a single verified result, even if the model read
    # a different row or proposed a new item with the same name.
    if job.request.get("parent"):
        binding = job.request.get("binding", {})
        if count != 1 or len(task_ids) + len(block_ids) != 1:
            return False
        return binding == target_state(db, task_ids, block_ids) and bool(binding)
    if job.request.get("db_time"):
        start = as_utc(dt.datetime.fromisoformat(job.request["db_time"]))
        for model, keys in ((Task, task_ids), (TimeBlock, block_ids)):
            for target in keys:
                row = db.get(model, target)
                if not row or as_utc(row.updated_at) > start:
                    return False
    return True


def target_state(db, task_ids, block_ids):
    from app.services.assistant_day import plan_state

    if len(task_ids) + len(block_ids) != 1:
        return {}
    if task_ids:
        task = db.get(Task, next(iter(task_ids)))
        return (
            {"task_id": task.id, "created": as_utc(task.created_at).isoformat(), "version": task.version}
            if task
            else {}
        )
    block = db.get(TimeBlock, next(iter(block_ids)))
    return {"block_id": block.id, "state": plan_state(block)} if block else {}


def bind_result(db, job, task, undo):
    if job:
        task_ids = {item["target_id"] for item in task.receipt["changes"]} if task else set()
        block_ids = {block["id"] for block in undo.get("after", [])}
        binding = target_state(db, task_ids, block_ids)
        job.request = {**job.request, "effect_count": len(task_ids) + len(block_ids)}
        if binding:
            job.request = {**job.request, "saved_target": binding}
