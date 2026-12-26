"""One decision and one reversal for a Task and Planned Block response."""

from __future__ import annotations

import json

from fastapi import HTTPException
from sqlalchemy import select

from app.core.time import utc_now
from app.models.assistant import (
    AssistantAmbientTurn,
    AssistantAttempt,
    AssistantCommand,
    AssistantTaskProposal,
)
from app.models.assistant_change import AssistantChange
from app.models.assistant_domain import AssistantDomainProposal
from app.models.battle_plan import Task
from app.models.time_block import TimeBlock
from app.services import (
    assistant_changes,
    assistant_day,
    assistant_permissions,
    assistant_reviews,
    planned_intervals,
)
from app.services import assistant_task_operations as tasks
from app.services.change_history import assistant_group


def supports_group():
    from app.services import assistant_notifications
    from app.services.command_receipts import active_command

    job = active_command.get()
    if (
        not assistant_notifications.enabled()
        or not job
        or not job.request.get("expanded")
        or not assistant_permissions.expanded()
    ):
        return False
    body = job.request["body"]
    return (
        "account_policy_v1" in (body.get("capabilities") or [])
        and not body.get("reply_to")
        and not body.get("direct_internal")
        and not body.get("quick_request_id")
    )


def require_separate(db, run_id):
    job = db.get(AssistantCommand, run_id)
    if not job:
        return
    saved = inverse(db, run_id)
    if job.request.get("review_group") or ("ids" in saved and "task" in saved):
        raise HTTPException(409, "Review or undo this command together in Notifications.")


def discard_incomplete(run_id):
    """Prevent a successful first proposal from becoming actionable on its own."""
    from app.services.command_receipts import require_claim

    with assistant_changes.transaction() as db:
        require_claim(db, run_id)
        now = utc_now()
        for row in db.scalars(select(AssistantTaskProposal).where(AssistantTaskProposal.run_id == run_id)):
            if row.status == "draft":
                tasks.transition(row, "invalid", now)
        for change in db.scalars(select(AssistantChange).where(AssistantChange.run_id == run_id)):
            if not change.receipt:
                change.receipt = assistant_changes.result(change, "dismissed", "Incomplete request.")
        for domain in db.scalars(
            select(AssistantDomainProposal).where(AssistantDomainProposal.run_id == run_id)
        ):
            if domain.status == "pending":
                domain.status, domain.decided_at = "dismissed", now
    return "I couldn't prepare the whole request. Nothing was saved. Please revise it."


def prepare(run_id, complete):
    from app.services.command_receipts import require_claim

    with assistant_changes.transaction() as db:
        require_claim(db, run_id)
        job = db.get(AssistantCommand, run_id)
        plan = db.scalar(select(AssistantChange).where(AssistantChange.run_id == run_id))
        task = db.scalar(select(AssistantTaskProposal).where(AssistantTaskProposal.run_id == run_id))
        if not plan or not task:
            raise ValueError("The complete review is unavailable.")
        # The same scope is enforced even for a stale client using a single-card route.
        details = [plan.proposal["title"], *plan.proposal["details"]]
        for target in task.review["review_targets"]:
            changes = ", ".join(
                f"{name.replace('_', ' ')} = {value}" for name, value in target["after"].items()
            )
            details.append(f"{target['title']} · {changes}")
        supported = (
            complete
            and all(
                item["action"]
                in (
                    "create_planned_block",
                    "move_planned_block",
                    "edit_planned_block",
                    "commit_plan",
                    "delete_planned_block",
                )
                for item in plan.command.get("changes", [plan.command])
            )
            and not task.guards.get("series")
            and not plan.command.get("remaining_task_ids")
            and "unsupported" not in assistant_permissions.task_categories(task.review["operations"])
        )
        job.request = {**job.request, "review_group": details, "group_supported": supported}
        message = (
            "Review all changes in Notifications before saving."
            if supported
            else "I couldn't prepare the whole request. Nothing was saved. Please revise it."
        )
        return message + "\n\n" + "\n".join("• " + text for text in details)


def decide(run_id, protocol, dismiss=False):
    with assistant_changes.transaction() as db, assistant_group(db):
        tasks.gate(db, protocol, write=True)
        job = db.get(AssistantCommand, run_id, with_for_update=True)
        run = db.scalar(select(AssistantAttempt).where(AssistantAttempt.run_id == run_id).with_for_update())
        if not (
            job
            and job.request.get("review_group")
            and run
            and run.status == "completed"
            and not job.stop_requested
            and not run.tracking_result
        ):
            raise HTTPException(409, "This request is no longer pending.")
        plan = db.scalar(select(AssistantChange).where(AssistantChange.run_id == run_id))
        task = db.scalar(select(AssistantTaskProposal).where(AssistantTaskProposal.run_id == run_id))
        now = utc_now()
        if (
            not task
            or task.status != "pending"
            or not plan
            or assistant_changes.status(db, plan, now)["status"] != "pending"
        ):
            raise HTTPException(409, "This proposal changed. Review the latest state.")
        if dismiss:
            tasks.transition(task, "dismissed", now)
            plan.receipt = assistant_changes.result(plan, "dismissed", "Proposal dismissed.")
            run.answer = "Changes dismissed."
            return
        if not job.request.get("group_supported"):
            raise HTTPException(409, "Please revise this request before saving.")
        try:
            observations = assistant_day.observed_blocks(run.snapshots, planned_intervals.zone_name(db))
            seen = {
                t.id: t.title
                for t in db.scalars(
                    select(Task).where(Task.id.in_([int(key) for key in task.guards["tasks"]]))
                )
            }
            for read in run.snapshots.values():
                for target in read.get("rows", []):
                    if target.get("title"):
                        seen[target["id"]] = target["title"]
            original, description, _ = assistant_day.apply_plan(db, plan, now, observations, seen, bound_option=None)
            task_undo, change = assistant_day.apply_tasks(db, task, now, seen, expanded=True)
        except (ValueError, assistant_day.NeedsReview):
            raise HTTPException(409, "The group cannot be safely applied. Nothing was saved.") from None
        inverse = {**original, **task_undo}
        save_plan_result(db, job, run, task, inverse, f"{change} {description}")


def save_plan_result(db, job, run, task, inverse, message):
    turn = db.get(AssistantAmbientTurn, run.run_id)
    if turn:
        turn.day_undo = inverse
    else:
        job.request = {**job.request, "inverse": inverse}
    targets = []
    for item in inverse["after"]:
        block = db.get(TimeBlock, item["id"])
        start, end = planned_intervals.interval(block, inverse["zone"])
        targets.append(assistant_reviews.block_target(block, "planned", start, end, inverse["zone"]))
    run.answer = message
    run.tracking_mode = "review_later"
    run.tracking_result = dict(
        status="recorded",
        action="day",
        message=message,
        undo_available=True,
        block_targets=targets,
        planned_block_ids=[item["id"] for item in targets],
    )
    if not job.request.get("remaining"):
        assistant_permissions.bind_result(db, job, task, inverse)


def confirm_partial(db, plan, now):
    """An explicit, guarded review is required even when only one time is missing."""
    job = db.get(AssistantCommand, plan.run_id, with_for_update=True)
    run = assistant_changes.source(db, plan.run_id)
    if not job or not run or run.tracking_result or run.status != "completed":
        raise HTTPException(409, "This plan is no longer pending.")
    remaining = [
        dict(lane="task", id=key, name=db.get(Task, key).title) for key in plan.command["remaining_task_ids"]
    ]
    seen = {p["task_id"]: db.get(Task, p["task_id"]).title for p in plan.command["placements"]}
    try:
        inverse, _, _ = assistant_day.apply_plan(db, plan, now, {}, seen, bound_option=None)
    except (ValueError, assistant_day.NeedsReview):
        raise HTTPException(409, "This plan changed. Nothing was saved.") from None
    count = len(inverse["after"])
    message = f"Planned {count} of {count + len(remaining)} tasks. Still need a time: " + ", ".join(
        item["name"] for item in remaining
    )
    job.request = {**job.request, "remaining": remaining}
    save_plan_result(db, job, run, None, inverse, message)
    plan.receipt = assistant_changes.result(plan, "applied", message, now.isoformat())
    return plan.receipt


def inverse(db, key):
    turn = db.get(AssistantAmbientTurn, key)
    if turn:
        return turn.day_undo or {}
    job = db.get(AssistantCommand, key)
    return job.request.get("inverse", {}) if job else {}


def choices(db, key):
    """Only independent rows may be selected. The domain guard runs again on apply."""
    saved = inverse(db, key)
    result = []
    if "task" in saved:
        task = db.get(AssistantTaskProposal, saved["task"])
        if not task or task.undo_receipt or not (task.undo_token or "").startswith("{"):
            return []
        undo = json.loads(task.undo_token)
        if (
            undo["completions"]
            or any(undo["children"].values())
            or any(op["op"] not in ("create_task", "patch_task") for op in task.review["operations"])
        ):
            return []
        for item in undo["created"] + undo["inverse"]:
            row = db.get(Task, item["id"])
            safe = bool(
                row
                and not row.parent_id
                and row.version == item["version"]
                and tasks.wire(row.created_at) == item["created_at"]
            )
            result.append(
                dict(key=f"task-{item['id']}", label=row.title if row else "Missing task", safe=safe)
            )
    if saved.get("tasks") or any(b.get("task_id") for b in saved.get("after", [])):
        return []
    for item in saved.get("after", []):
        block = db.get(TimeBlock, item["id"])
        safe = bool(
            block and assistant_day.plan_state(block) == item and assistant_day.local_block(db, block)
        )
        result.append(dict(key=f"block-{item['id']}", label=item.get("name") or "Planned block", safe=safe))
    return result if len(result) > 1 and any(not row["safe"] for row in result) else []


def undo_selected(run_id, selected, protocol):
    if not selected:
        raise HTTPException(422, "Select changes to undo.")
    try:
        with assistant_changes.transaction() as db, assistant_group(db):
            tasks.gate(db, protocol, write=True)
            run = db.scalar(
                select(AssistantAttempt).where(AssistantAttempt.run_id == run_id).with_for_update()
            )
            if not run or (run.tracking_result or {}).get("undo_available") is not True:
                raise ValueError
            items = choices(db, run_id)
            if not selected <= {item["key"] for item in items if item["safe"]}:
                raise ValueError
            saved = inverse(db, run_id)
            if any(k.startswith("task-") for k in selected):
                task = db.get(AssistantTaskProposal, saved["task"])
                record = json.loads(task.undo_token)
                for group in ("inverse", "created"):
                    record[group] = [i for i in record[group] if f"task-{i['id']}" in selected]
                record["children"] = {k: v for k, v in record["children"].items() if f"task-{k}" in selected}
                tasks.apply_undo(db, task, utc_now(), token=json.dumps(record))
            ids = [key for key in saved.get("ids", []) if f"block-{key}" in selected]
            if ids:
                subset = {field: [i for i in saved[field] if i["id"] in ids] for field in ("before", "after")}
                assistant_day.undo_plan(db, {**saved, **subset, "ids": ids})
            run.answer = f"Undid {len(selected)} of {len(items)} changes. Other changes were left in place."
            run.tracking_result = dict(
                status="undone", action="day", message=run.answer, reversed=sorted(selected)
            )
    except ValueError:
        raise HTTPException(
            409, "The selected changes are no longer safe to undo. Nothing was undone."
        ) from None
