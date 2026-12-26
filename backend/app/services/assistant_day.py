"""Day execution policy. Admit the complete turn once, under the domain writer lock."""

from zoneinfo import ZoneInfo

from sqlalchemy import event, select

from app.core.config import get_settings
from app.core.time import utc_now
from app.models.activity import ActivityOperation
from app.models.assistant import (
    AssistantAmbientTurn,
    AssistantAttempt,
    AssistantCommand,
    AssistantConversation,
    AssistantTaskProposal,
)
from app.models.assistant_change import AssistantChange
from app.models.assistant_domain import AssistantDomainProposal
from app.models.battle_plan import RecurringPlannedBlockRealization, Task
from app.models.day import Day
from app.models.task_type import TaskType
from app.models.time_block import BlockLane, TimeBlock
from app.services import (
    activity_service,
    assistant_changes,
    assistant_domain_proposals,
    assistant_permissions,
    assistant_plan_changes,
    assistant_reviews,
    assistant_runs,
    assistant_storage,
    day_service,
    google_calendar,
    plan_now,
    planned_intervals,
)
from app.services import (
    assistant_task_operations as tasks,
)
from app.services.activity_reconciliation import instant
from app.services.assistant_plan import option_block_guard
from app.services.change_history import assistant_group
from app.services.reporting import reporting_settings


class NeedsReview(Exception):
    """Rollback the trial and return the ordinary review to the caller."""


def require(condition):
    if not condition:
        raise NeedsReview


def local_block(db, block):
    return (
        block.lane == BlockLane.planned
        and not google_calendar.linked(db, block.id)
        and not assistant_plan_changes.correspondence(db, block.id)
        and not db.scalar(
            select(RecurringPlannedBlockRealization.id).where(
                RecurringPlannedBlockRealization.planned_block_id == block.id
            )
        )
    )


def plan_state(block):
    return {
        **plan_now.saved_plan(block),
        "created_at": tasks.wire(block.created_at),
        "updated_at": tasks.wire(block.updated_at),
    }


def observed_blocks(reads, zone):
    # Clock times in an option or a grouped review belong to the original Reporting Time Zone.
    return {
        b["id"]: b for read in reads.values() if read.get("reporting_timezone") == zone
        for b in read.get("blocks", [])
    }


def require_observed_block(block, observed, start, end, bound_option):
    # A direct option rebuilds its proposal on reply. Compare the original read as well.
    require(observed and observed.get("start_at") and observed.get("end_at"))
    expected = dict(
        lane=block.lane.value, running=False, name=block.name, task_id=block.task_id,
        task_type=block.task_type.name, planned_block_id=block.planned_block_id,
    )
    require(
        expected.items() <= observed.items()
        and start == instant(observed["start_at"])
        and end == instant(observed["end_at"])
    )
    if bound_option is not None:
        # Older choices cannot establish the original Task Type ID or full Supporting Note.
        require(bound_option.get("block_guard") == option_block_guard(block))


def apply_plan(db, row, now, seen_blocks, seen_tasks, bound_option):
    require(not row.proposal.get("review_task_type"))
    commands = row.command.get("changes", [row.command])
    before, linked = {}, {}
    for item in commands:
        if key := item.get("block_id"):
            block = assistant_plan_changes.get_block(db, key)
            require(local_block(db, block))
            zone = planned_intervals.zone_name(db)
            start, end = planned_intervals.interval(block, zone)
            touches_note = item["action"] == "delete_planned_block" or "note" in item
            require_observed_block(block, seen_blocks.get(key), start, end, bound_option if touches_note else None)
            require(not ("note" in item and block.note))
            require(not (block.task_id and (item["action"] == "delete_planned_block" or "task_id" in item)))
            before[key] = plan_state(block)
            if block.task_id:
                linked[block.task_id] = block.task
        for placement in item.get("placements", [item]):
            if key := placement.get("task_id"):
                linked[key] = db.get(Task, key)
                require(linked[key] and seen_tasks.get(key) == linked[key].title)
    require(all(task and not task.recurring_template_id for task in linked.values()))
    ready = {key: task.ready_to_plan for key, task in linked.items()}
    require(assistant_changes.status(db, row, now)["status"] == "pending")
    review = assistant_changes.prepare(db, row.command, now)
    require(google_calendar.digest(review.guard) == row.guard)
    added = []

    @event.listens_for(db, "pending_to_persistent")
    def collect(session, obj):
        if isinstance(obj, TimeBlock) and obj.lane == BlockLane.planned:
            added.append(obj.id)

    assistant_changes.prepare(db, row.command, now, apply=True)
    db.flush()
    db.expire_all()
    ids = set(before) | set(added)
    after = [plan_state(block) for block in db.scalars(select(TimeBlock).where(TimeBlock.id.in_(ids)))]
    undo = dict(
        before=list(before.values()),
        after=after,
        ids=sorted(ids),
        zone=planned_intervals.zone_name(db),
        tasks=[[key, ready[key], task.version] for key, task in linked.items()],
    )
    row.receipt = assistant_changes.result(row, "applied", "Saved from Day.", now.isoformat())
    reschedule = None
    if len(commands) > 1:
        message = f"Saved {len(commands)} plan changes."
    elif row.command["action"] == "commit_plan":
        count = len(row.command["placements"])
        message = f"Scheduled {count} task{'s' if count != 1 else ''}."
    elif not after:
        message = f"Removed {review.title.removeprefix('Delete Planned Block ')} from the plan."
    else:
        block = db.get(TimeBlock, after[0]["id"])
        start, end = planned_intervals.interval(block, undo["zone"])
        zone = ZoneInfo(undo["zone"])
        message = (
            f"Saved {assistant_plan_changes.block_title(block)} · "
            f"{start.astimezone(zone):%a %d %b, %H:%M}–{end.astimezone(zone):%H:%M}."
        )
        if block.id in before:
            original = seen_blocks[block.id]
            previous = instant(original["start_at"]), instant(original["end_at"])
            if previous != (start, end):
                def interval_label(left, right):
                    left, right = left.astimezone(zone), right.astimezone(zone)
                    finish = "%H:%M" if left.date() == right.date() else "%a %d %b, %H:%M"
                    return f"{left:%a %d %b, %H:%M}–{right.strftime(finish)}"

                reschedule = dict(title=assistant_plan_changes.block_title(block),
                                  previous=interval_label(*previous), current=interval_label(start, end))
    return undo, message, reschedule


def undo_plan(db, saved):
    zone = planned_intervals.zone_name(db)
    if zone != saved["zone"]:
        raise ValueError("The reporting time zone changed.")
    ids = saved["ids"]
    current = {b.id: b for b in db.scalars(select(TimeBlock).where(TimeBlock.id.in_(ids)))}
    if {key: plan_state(row) for key, row in current.items()} != {
        v["id"]: v for v in saved["after"]
    } or not all(local_block(db, row) for row in current.values()):
        raise ValueError("The affected plan changed. Nothing was undone.")
    for key, ready, version in saved["tasks"]:
        task = db.get(Task, key)
        if not task or task.version != version:
            raise ValueError("A linked Task changed. Nothing was undone.")
        task.ready_to_plan = ready
    for row in current.values():
        day_service._touch_day(row.day)
    for original in saved["before"]:
        row = current.pop(original["id"], None) or TimeBlock(lane=BlockLane.planned)
        day = db.get(Day, original["day_id"])
        category = db.get(TaskType, original["task_type_id"])
        if not day or not category or category.is_merged:
            raise ValueError("The original day or Task Type is unavailable.")
        for field, value in original.items():
            if field != "updated_at":
                setattr(row, field, instant(value) if field.endswith("_at") and value else value)
        row.day = day
        db.add(row)
        day_service._touch_day(day)
        start, end = planned_intervals.interval(row, zone)
        planned_intervals.assert_no_overlap(db, start, end, zone, ids)
    for row in current.values():
        db.delete(row)
    db.flush()


def apply_tasks(db, row, now, seen_tasks, *, expanded=False):
    require(row.status == "pending" and instant(row.review["expires_at"]) > now)
    tasks.lock_domain(db, row)
    operations = row.review["operations"]
    for op in operations:
        if expanded and op["op"] == "trash_task":
            target = db.get(Task, op["target"].get("id"))
            require(target and not target.reminder_at and target.parent_id is None and not target.recurring_template_id)
            require(not db.scalar(select(Task.id).where(Task.parent_id == target.id)))
            require(not db.scalar(select(TimeBlock.id).where(TimeBlock.task_id == target.id)))
            continue
        require(
            op["op"]
            in {
                "create_task",
                "patch_task",
                "complete_now",
                "add_subtask",
                "rename_subtask",
                "set_subtask_checked",
                "reopen_task",
            }
        )
        require(not {"description", "reminder_at"} & op.get("set", op).keys())
        if op["op"] == "complete_now":
            require("id" in op["target"])
            effect = row.review["side_effects"][str(op["target"]["id"])]
            target = db.get(Task, op["target"]["id"])
            require(target and not target.reminder_at and not target.is_blocked)
            require(
                not (effect["running_actual"] or effect["removed_plans"] or effect["detached_actual_ids"])
            )
    for key in row.guards["tasks"]:
        task = db.get(Task, int(key))
        require(task and seen_tasks.get(task.id) == task.title and not task.recurring_template_id)
    anchor = row.review["request_anchor"]
    _, _, guards, _ = tasks.build_review(
        db, operations, instant(anchor["received_at"]), now, anchor["reporting_timezone"]
    )
    require(guards == row.guards)
    receipt = tasks.apply_operations(db, row, now, reporting_settings(db, get_settings()))
    require(row.undo_token and len(tasks.encoded(receipt)) <= tasks.MAX_TASK_RECEIPT_BYTES)
    tasks.transition(row, "applied", now)
    row.receipt = {**receipt, "status_events": row.events[-1:]}
    title = row.review["review_targets"][0]["title"]
    if len(operations) > 1:
        return {"task": row.id}, f"Saved {len(operations)} task changes."
    action = operations[0]["op"]
    verb = {"create_task": "Created", "complete_now": "Completed", "reopen_task": "Reopened", "trash_task": "Moved to Trash ·"}.get(
        action, "Updated"
    )
    return {"task": row.id}, f"{verb} {title}."


def apply_recording(db, proposal, cursor, now, seen_blocks, bound_option):
    require(
        proposal["action"] in {"backfill", "edit"}
        and not proposal.get("planned_block")
        and not proposal.get("task")
        and not proposal.get("clear")
        and instant(proposal["expires_at"]) > now
    )
    state = activity_service._lock(db)
    require(state.enabled and cursor is not None and
            activity_service.timeline_cursor(db, state.cursor) == activity_service.timeline_cursor(db, cursor))
    target = proposal["target"]
    fields = {}
    block = None
    if target:
        block = db.get(TimeBlock, target["id"])
        require(
            block
            and block.lane == BlockLane.actual
            and block.end_at
            and not block.task_id
            and not block.planned_block_id
            and not target["task"]
            and target["name"] == block.name
            and target["task_type"]["id"] == block.task_type_id
            and target["task_type"]["path"] == block.task_type.name
            and target["end_at"]
            and instant(block.start_at) == instant(target["start_at"])
            and instant(block.end_at) == instant(target["end_at"])
        )
        require_observed_block(
            block, seen_blocks.get(block.id), instant(block.start_at), instant(block.end_at), bound_option,
        )
    choices = proposal["task_types"]
    require(len(choices) == 1 or (block and not choices))
    if choices:
        category = db.get(TaskType, choices[0]["id"])
        require(category and not category.is_merged and category.name == choices[0]["path"])
        fields["task_type_id"] = category.id
    if proposal["block_name"] is not None:
        fields["name"] = proposal["block_name"]
    if proposal["note"] is not None:
        require(not block or not block.note or proposal["note_mode"] == "append")
        fields["note"] = "\n".join(filter(None, [block and block.note, proposal["note"]]))
    start = instant(proposal["start"] or target["start_at"])
    end = instant(proposal["end"] or target["end_at"])
    require(start < end <= now)
    command = assistant_reviews._command(
        db,
        state,
        kind="edit" if block else "add",
        target=block,
        operation_id=proposal["proposal_id"],
        at=start,
        end=end,
        **fields,
    )
    result = activity_service.execute(db, command, get_settings().app_timezone, commit=False)
    op = db.get(ActivityOperation, str(command.operation_id))
    require(result.acknowledgement.outcome == "applied" and op.intent.get("switch_undo"))
    targets = [
        assistant_reviews.block_target(item, "actual", start, end, result.reporting_timezone)
        for item in result.records
        if item.end_at and instant(item.start_at) == start and instant(item.end_at) == end
    ]
    return {"recording": op.operation_id}, "Updated recorded time." if block else "Recorded activity.", targets


def finish(run_id, reads, proposal, protocol, cursor, selected_range=None, *, seen_screen_tasks=None, bound_option=None):
    """Publish neither a review nor a success claim until the entire action has been checked."""
    try:
        with assistant_changes.transaction() as db:
            from app.services.command_receipts import require_claim
            require_claim(db, run_id)
            now = utc_now()
            run = db.scalar(
                select(AssistantAttempt).where(AssistantAttempt.run_id == run_id).with_for_update()
            )
            turn = db.get(AssistantAmbientTurn, run_id)
            job = db.get(AssistantCommand, run_id)
            expanded = assistant_permissions.may_expand(job)
            if not run or not assistant_runs.is_live(run, now) or run.stop_requested_at is not None:
                raise assistant_storage.OwnershipLost()
            require(
                (expanded or (turn and turn.destination == "day" and turn.screen["page"] == "day"))
                and (not turn or turn.origin_id == run.conversation_id)
                and run.tracking_mode == "review_later"
                and db.get(AssistantConversation, run.conversation_id).closed_at is None
            )
            tasks.gate(db, protocol, write=True)
            plan = db.scalar(select(AssistantChange).where(AssistantChange.run_id == run_id))
            task = db.scalar(select(AssistantTaskProposal).where(AssistantTaskProposal.run_id == run_id))
            habit = db.scalar(select(AssistantDomainProposal).where(AssistantDomainProposal.run_id == run_id))
            paired = expanded and plan and task and not proposal and not habit
            require(paired or sum(item is not None for item in (plan, task, proposal, habit)) == 1)
            require(assistant_permissions.eligible(db, run_id, task, plan, proposal, habit))
            screen = turn.screen if turn else job.request["body"].get("screen") or {}
            zone = planned_intervals.zone_name(db)
            seen_blocks = observed_blocks(reads, zone)
            if proposal and proposal.get("target"):
                require(proposal["reporting_timezone"] == zone)
            seen_tasks = {
                int(t["id"]): t["label"]
                for t in [*screen.get("tasks", []), *(seen_screen_tasks or [])]
                if str(t["id"]).isdigit()
            }
            for read in reads.values():
                if read.get("kind") == "tasks":
                    for item in read["rows"]:
                        if item.get("availability") == "available":
                            seen_tasks[item["id"]] = item["title"]
                            for child in item.get("subtasks") or []:
                                if child.get("title"):
                                    seen_tasks[child["id"]] = child["title"]
            run.status = "completed"
            tasks.finish_source(db, run_id, "completed")
            db.flush()
            with assistant_group(db):
                targets = []
                if plan:
                    undo, message, reschedule = apply_plan(db, plan, now, seen_blocks, seen_tasks, bound_option)
                    for saved in undo["after"]:
                        block = db.get(TimeBlock, saved["id"])
                        start, end = planned_intervals.interval(block, undo["zone"])
                        targets.append(assistant_reviews.block_target(block, "planned", start, end, undo["zone"]))
                    if paired:
                        require(not undo["tasks"])
                        sub, change = apply_tasks(db, task, now, seen_tasks, expanded=True)
                        undo.update(sub)
                        message = f"{change} {message}"
                elif task:
                    undo, message = apply_tasks(db, task, now, seen_tasks, expanded=expanded)
                elif habit:
                    require(expanded and habit.status == "pending" and tasks.as_utc(habit.expires_at) > now)
                    changes = habit.review["changes"]
                    require(len(changes) == 1 and changes[0].get("count", 1) == 1)
                    change = changes[0]
                    domain = assistant_domain_proposals
                    require(change["date"] == domain.today_for(domain.reporting(db), now).isoformat())
                    require(change["before"]["state"] in ("open", "met"))
                    applied = domain.apply_habit_ticks(db, habit, now)
                    habit.status, habit.decided_at = "applied", now
                    habit.receipt = dict(outcome="applied", committed_at=now.isoformat(), **applied)
                    undo, message = {"habit": habit.id}, change["summary"]
                else:
                    undo, message, targets = apply_recording(db, proposal, cursor, now, seen_blocks, bound_option)
                if selected_range:
                    # Roll back to review if the model interpreted the edited range differently.
                    require(plan and len(targets) == 1 and plan.proposal["action"] == "create_planned_block")
                    require(all(targets[0][k] == v for k, v in selected_range.model_dump(mode="json").items()))
                assistant_permissions.bind_result(db, job, task, undo)
                if turn:
                    turn.day_undo = undo
                else:
                    job.request = {**job.request, "inverse": undo}
                run.answer, run.snapshots, run.displayed_plan = message, reads, None
                run.tracking_proposal = None
                run.tracking_result = dict(
                    status="recorded", action="day", message=message, undo_available=True
                )
                if habit:
                    run.tracking_result.update(action="habit", label=change["label"], date=change["date"])
                if targets:
                    run.tracking_result["block_targets"] = targets
                if plan:
                    # Only surviving blocks from this transaction may be highlighted on Day.
                    run.tracking_result["planned_block_ids"] = sorted(block["id"] for block in undo["after"])
                if plan and reschedule:
                    run.tracking_result = {**run.tracking_result, "reschedule": reschedule}
                return run.tracking_result
    except (NeedsReview, ValueError, assistant_domain_proposals.Stale):
        return None


def undo(db, run, protocol):
    tasks.gate(db, protocol, write=True)
    turn = db.get(AssistantAmbientTurn, run.run_id)
    job = db.get(AssistantCommand, run.run_id)
    saved = turn.day_undo if turn else job and job.request.get("inverse")
    if not saved:
        raise ValueError("This change cannot be undone.")
    if "recording" in saved:
        return saved["recording"]
    if "task" in saved:
        row = db.get(AssistantTaskProposal, saved["task"])
        if not row or row.run_id != run.run_id or not row.undo_token or row.undo_receipt:
            raise ValueError("This Task change cannot be undone.")
        tasks.apply_undo(db, row, utc_now())
    if "ids" in saved:
        with assistant_group(db):
            undo_plan(db, saved)
            plan = db.scalar(select(AssistantChange).where(AssistantChange.run_id == run.run_id))
            plan.receipt = {**plan.receipt, "undone": True}
    return None
