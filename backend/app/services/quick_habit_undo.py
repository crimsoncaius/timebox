"""Private inverses for a single Quick Access Habit change, under writer admission."""

import datetime as dt

from sqlalchemy import select

from app.models.battle_plan import (
    RecurrenceOccurrence,
    RecurringPlannedBlockRealization,
    RecurringPreplanningSlot,
    Task,
    TaskStatus,
)
from app.models.time_block import BlockLane, TimeBlock
from app.services import assistant_domain_proposals as domain
from app.services import task_completion_service as completion
from app.services.assistant_task_operations import digest, wire
from app.services.recurrence.habits import HabitMutation
from app.services.recurrence.synchronization import _derive_quota_parents


def _schedule(db, change):
    """Completion can unlink a generated plan. Reopening can materialize one."""
    if change["item_id"] is not None or "count" in change["after"]:
        return []
    link = RecurringPlannedBlockRealization
    slot = RecurringPreplanningSlot
    rows = db.execute(
        select(link.id, link.planned_block_id, link.state, link.slot_id, link.slot_key, slot.weekday,
               slot.start_minute, slot.end_minute, slot.removed_at)
        .join(RecurrenceOccurrence, RecurrenceOccurrence.id == link.occurrence_id)
        .outerjoin(slot, slot.id == link.slot_id)
        .where(RecurrenceOccurrence.template_id == change["template_id"],
               RecurrenceOccurrence.cycle_start == dt.date.fromisoformat(change["date"]))
        .order_by(link.id)
    )
    return [{key: wire(value) for key, value in row.items()} for row in rows.mappings()]


def _guard(db, task):
    # Saving a plan or starting an Actual Block need not advance the Task version.
    # Keep the guard local to this Task, without copying notes into the proposal.
    plans = select(TimeBlock.id).where(TimeBlock.task_id == task.id, TimeBlock.lane == BlockLane.planned)
    blocks = db.execute(
        select(TimeBlock.__table__)
        .where((TimeBlock.task_id == task.id) | TimeBlock.planned_block_id.in_(plans))
        .order_by(TimeBlock.id)
    )
    guard = {
        "version": task.version, "created_at": wire(task.created_at), "parent_id": task.parent_id,
        "occurrence_key": task.occurrence_key, "completed_at": wire(task.completed_at),
        "deleted_at": wire(task.deleted_at), "checked": task.checked, "status": task.status.value,
        "blocks": digest([[wire(value) for value in row] for row in blocks]),
    }
    if task.recurrence_kind == "quota_session":
        # The count can stay the same while another extra takes the removed
        # session's number. Guard membership without locking sibling plans.
        sessions = db.execute(
            select(Task.id, Task.session_index, Task.completed_at)
            .where(Task.parent_id == task.parent_id, Task.deleted_at.is_(None))
            .order_by(Task.id)
        )
        guard["sessions"] = digest([[key, index, wire(at)] for key, index, at in sessions])
    return guard


def apply(db, proposal, now):
    """Persist the inverse alongside the proposal, outside its public review and receipt."""
    change, = proposal.review["changes"]
    if change["count"] != 1 or change["date"] != proposal.guards["today"]:
        raise domain.Stale("Quick Access can only change one Habit for today.")
    before = [[s["id"], s["planned_block_id"]] for s in _schedule(db, change)]
    running = db.scalar(select(TimeBlock.task_id).where(
        TimeBlock.lane == BlockLane.actual, TimeBlock.start_at.is_not(None), TimeBlock.end_at.is_(None),
    ))
    mutations = []
    result = domain.apply_habit_ticks(db, proposal, now, mutations=mutations)
    if len(mutations) != 1:
        raise domain.Stale("This Habit changed. Check it in Habits.")
    saved = mutations[0]
    task = db.get(Task, saved.task_id)
    proposal.guards = {**proposal.guards, "undo": {
        "change": saved.model_dump(mode="json"), "task": _guard(db, task),
        "schedule_before": before, "schedule_after": _schedule(db, change),
        "stopped_tracking": saved.completion_token is not None and running == saved.task_id,
        "timezone": domain.reporting(db).app_timezone,
    }}
    return result


def _restore_schedule(db, undo, task, now):
    before = dict(undo["schedule_before"])
    for link in undo["schedule_after"]:
        original = before.get(link["id"])
        block = link["planned_block_id"]
        if original == block:
            continue
        slot = db.get(RecurringPlannedBlockRealization, link["id"])
        if block is not None:
            # Only a slot filled by this reopen may disappear. The guard covers
            # its interval, contents, ownership and any linked Actual Blocks.
            generated = db.get(TimeBlock, block)
            if original is not None or generated is None or generated.task_id != task.id:
                raise ValueError("Recurring plan changed")
            generated.day.updated_at = now
            db.delete(generated)
        slot.planned_block_id = original


def undo(db, proposal, now):
    """Reverse the recorded mutation without executing another Habit command."""
    change, = proposal.review["changes"]
    saved = proposal.guards.get("undo")
    settings = domain.reporting(db)
    today = domain.today_for(settings, now)
    if change["date"] != today.isoformat():
        raise domain.Stale("This Habit tick is from an earlier day. Change it in Habits.")
    if not saved or saved.get("timezone") != settings.app_timezone:
        raise domain.Stale("This Habit change can no longer be undone. Check it in Habits.")
    habit, _, cell = domain.habit_cell(db, settings, today, change["template_id"], change["item_id"], today)
    guard = proposal.guards["habits"][0]
    after = change["after"]
    if (not cell.tickable or habit.template.mode.value != guard["mode"] or cell.target != guard["target"]
            or ("count" in after and cell.count != after["count"])
            or ("state" in after and cell.state != after["state"])):
        raise ValueError("Habit changed")

    mutation = HabitMutation.model_validate(saved.get("change"))
    task = db.get(Task, mutation.task_id)
    if (task is None or task.recurring_template_id != change["template_id"]
            or task.checklist_item_id != change["item_id"] or _guard(db, task) != saved.get("task")
            or _schedule(db, change) != saved.get("schedule_after")):
        raise ValueError("Habit Task changed")

    if mutation.completion_token:
        completion.undo_task_completion(db, task.id, mutation.completion_token, commit=False)
        if mutation.extra_session:
            task.deleted_at = now
    elif mutation.reopened:
        # Restore the original dated fact. A fresh completion would end tracking,
        # remove plans, clear Task fields and manufacture another completion token.
        task.status = TaskStatus.completed
        for name, value in mutation.reopened.model_dump().items():
            setattr(task, name, value)
    elif mutation.extra_session:
        task.deleted_at = None
    elif mutation.previous_check is not None:
        task.checked = mutation.previous_check
    else:
        raise ValueError("Unknown Habit change")
    _restore_schedule(db, saved, task, now)
    db.flush()
    if task.recurrence_kind == "quota_session":
        _derive_quota_parents(db, task.recurring_template_id)
    return "Habit tick undone. Tracking stays stopped." if saved["stopped_tracking"] else "Habit tick undone."
