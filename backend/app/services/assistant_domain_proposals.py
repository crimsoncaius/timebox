"""Habit, Time Goal and settings proposals: immutable reviews, guarded confirmation (ADR 0028).

A proposal records what the user reviews (``review``) and the state it was computed
from (``guards``). Server-applied proposals are confirmed once, under exclusive writer
admission, in one database transaction: domain services that commit internally run on
savepoints, so a later failure rolls every change back with the claim. Device-applied
proposals (device-local settings) are never executed here.
"""
from __future__ import annotations

import datetime as dt
from typing import Literal
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.time import as_utc, utc_now
from app.db.activity_admission import admission
from app.db.session import get_engine
from app.models.assistant import AssistantAttempt, AssistantConversation
from app.models.assistant_domain import AssistantDomainProposal
from app.models.task_type import TaskType
from app.models.time_goal import TimeGoal
from app.schemas.time_goal import TimeGoalCreate
from app.services import activity_service, time_goals, workout_tools
from app.services.assistant_db import assistant_session
from app.services.assistant_domain_reads import OUTCOMES, PLANNED_BLOCK_LEADS, DeviceSettings, SettingName
from app.services.assistant_limits import DOMAIN_PROPOSAL_SECONDS, MAX_HABIT_CHANGES, TASK_ADMISSION_SECONDS
from app.services.assistant_task_intents import DateIntent, resolve_date
from app.services.assistant_task_operations import digest, effects_for, wire
from app.services.change_history import assistant_group
from app.services.recurrence import habits
from app.services.reporting import reporting_settings
from app.services.time_goal_review import goal_guard, goal_type_guard, minutes_label, period_label

SCHEMA_VERSION = 1
TERMINAL = {"applied", "dismissed", "stale", "rejected", "expired"}
DEVICE_SETTINGS = {"focus_keep_awake", "inactivity_prompts", "day_planning_reminder", "day_review_reminder",
                   "planned_block_reminders"}


class Stale(Exception):
    """The reviewed state changed; the user needs a new proposal."""


class Refused(Exception):
    def __init__(self, status, message, code=409):
        super().__init__(message)
        self.status, self.code = status, code


# Model-authored arguments ------------------------------------------------------------

class HabitTickChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    template_id: int = Field(gt=0, description="Habit template_id from read_habits.")
    item_id: int | None = Field(default=None, gt=0, description="Checklist Item Habit item_id; omit for the series itself.")
    date: DateIntent
    action: Literal["tick", "untick"]
    count: int = Field(default=1, strict=True, ge=1, le=MAX_HABIT_CHANGES,
                       description="Number of sessions to add or remove on this date for a quota Habit. Use 1 for other Habits.")


class ProposeHabitTicksArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    changes: list[HabitTickChange] = Field(min_length=1, max_length=MAX_HABIT_CHANGES)

    @model_validator(mode="after")
    def bound_total_changes(self):
        if sum(change.count for change in self.changes) > MAX_HABIT_CHANGES:
            raise ValueError(f"A proposal can add or remove at most {MAX_HABIT_CHANGES} Habit ticks or sessions in total.")
        return self


class ProposeTimeGoalArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["create", "change_target", "replace", "delete"]
    goal_id: int | None = Field(default=None, gt=0)
    task_type_path: str | None = Field(default=None, min_length=1, max_length=500)
    unit: Literal["day", "week", "month"] | None = None
    interval: int | None = Field(default=None, ge=1, le=100)
    target_minutes: int | None = Field(default=None, ge=1, le=525600)
    start: DateIntent | None = None

    @model_validator(mode="after")
    def fields_for_action(self):
        given = {name for name in ("goal_id", "task_type_path", "unit", "interval", "target_minutes", "start")
                 if getattr(self, name) is not None}
        allowed = {"create": {"task_type_path", "unit", "interval", "target_minutes", "start"},
                   "change_target": {"goal_id", "target_minutes"},
                   "replace": {"goal_id", "task_type_path", "unit", "interval", "target_minutes"},
                   "delete": {"goal_id"}}[self.action]
        required = {"create": {"task_type_path", "target_minutes"}, "change_target": {"goal_id", "target_minutes"},
                    "replace": {"goal_id"}, "delete": {"goal_id"}}[self.action]
        if given - allowed:
            raise ValueError(f"{self.action} does not accept {', '.join(sorted(given - allowed))}")
        if required - given:
            raise ValueError(f"{self.action} requires {', '.join(sorted(required - given))}")
        if self.action == "replace" and len(given) == 1:
            raise ValueError("replace requires at least one changed field")
        return self


class ProposeSettingArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    setting: SettingName
    enabled: bool | None = None
    timezone: str | None = Field(default=None, max_length=64, description="IANA time zone, e.g. Europe/London.")
    threshold_minutes: int | None = Field(default=None, ge=15, le=480)
    time: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$", description="24-hour HH:MM.")
    lead_minutes: int | None = None

    @model_validator(mode="after")
    def fields_for_setting(self):
        given = {name for name in ("enabled", "timezone", "threshold_minutes", "time", "lead_minutes")
                 if getattr(self, name) is not None}
        allowed = {"reporting_timezone": {"timezone"}, "focus_keep_awake": {"enabled"},
                   "inactivity_prompts": {"enabled", "threshold_minutes"},
                   "day_planning_reminder": {"enabled", "time"}, "day_review_reminder": {"enabled", "time"},
                   "planned_block_reminders": {"enabled", "lead_minutes"}}[self.setting]
        if given - allowed:
            raise ValueError(f"{self.setting} does not accept {', '.join(sorted(given - allowed))}")
        if not given:
            raise ValueError(f"{self.setting} requires one of {', '.join(sorted(allowed))}")
        if self.lead_minutes is not None and self.lead_minutes not in PLANNED_BLOCK_LEADS:
            raise ValueError(f"lead_minutes must be one of {', '.join(map(str, PLANNED_BLOCK_LEADS))}")
        return self


# Shared helpers -----------------------------------------------------------------------

def date_label(day: dt.date) -> str:
    return f"{day:%a} {day.day} {day:%b}"


def reporting(db):
    return reporting_settings(db, get_settings())


def today_for(settings, now) -> dt.date:
    return as_utc(now).astimezone(ZoneInfo(settings.app_timezone)).date()


def _status(row, closed_at):
    # Conversations closed by older workers can still have pending rows.
    if closed_at is not None and row.applier == "server" and row.status == "pending":
        return "dismissed"
    return row.status


def public(row: AssistantDomainProposal, *, closed_at=None) -> dict:
    return {"schema_version": SCHEMA_VERSION, "proposal_id": row.id, "conversation_id": row.conversation_id,
            "run_id": row.run_id, "kind": row.kind, "applier": row.applier, "status": _status(row, closed_at),
            **row.review, "proposed_at": as_utc(row.created_at).isoformat(),
            "expires_at": as_utc(row.expires_at).isoformat(), "receipt": row.receipt}


def close_pending(db, conversation_id, closed_at):
    # As with a spoken cancellation, dismissal ends review. Device settings
    # have no server-side decision to cancel (ADR 0028).
    db.execute(update(AssistantDomainProposal).where(
        AssistantDomainProposal.conversation_id == conversation_id,
        AssistantDomainProposal.applier == "server",
        AssistantDomainProposal.status == "pending",
    ).values(status="dismissed", decided_at=closed_at))


def _save(db, conversation_id, run_id, kind, applier, review, guards, now):
    # Proposal preparation and close can run under shared admission on different workers.
    source = db.scalar(select(AssistantAttempt.id).join(AssistantConversation).where(
        AssistantAttempt.conversation_id == conversation_id, AssistantAttempt.run_id == run_id,
        AssistantAttempt.status == "running", AssistantConversation.closed_at.is_(None),
    ).with_for_update(of=AssistantConversation))
    if source is None:
        raise ValueError("An active response in an open conversation is required.")
    row = AssistantDomainProposal(id=str(uuid4()), conversation_id=conversation_id, run_id=run_id, kind=kind,
                                  applier=applier, status="pending", review=review, guards=guards,
                                  created_at=now, expires_at=now + dt.timedelta(seconds=DOMAIN_PROPOSAL_SECONDS))
    db.add(row)
    db.flush()
    return public(row)


# Habits ---------------------------------------------------------------------------------

def habit_cell(db, settings, today, template_id, item_id, day):
    result = habits.read_for_review(db, template_id, day, settings, today=today)
    if result is None:
        raise ValueError(f"No Habit {template_id} has a Habit Period in the week of {day}. Use read_habits for IDs.")
    source, habit = result
    if item_id is None:
        if not habit.tracked:
            raise ValueError(f"{habit.title} is not itself a Habit; tick one of its Checklist Item Habits.")
        title, cells = habit.title, habit.days
    else:
        item = next((i for i in habit.items if i.item_id == item_id), None)
        if item is None:
            raise ValueError(f"Checklist Item Habit {item_id} is not tracked under {habit.title} that week.")
        title, cells = f"{habit.title} · {item.title}", item.days
    cell = next((c for c in cells if c.date == day), None)
    if cell is None:
        raise ValueError(f"{title} has no Habit Period on {day}.")
    return source, title, cell


def _plan_time(plan, zone):
    if plan["start_at"]:
        start, end = (dt.datetime.fromisoformat(plan[k]).astimezone(zone) for k in ("start_at", "end_at"))
        precision = "seconds" if start.second or end.second else "minutes"
        until = "" if start.date() == end.date() else f"{end.date()} "
        return f"{start.date()} {start.time().isoformat(precision)}–{until}{end.time().isoformat(precision)}"
    start, end = plan["start_minute"], plan["end_minute"]
    return f"{plan['day_date']} {start // 60:02}:{start % 60:02}–{end // 60:02}:{end % 60:02}"


def _habit_completion(db, task, settings, now, *, dated):
    # Dated completions clear Task fields too, but keep plans and recording (ADR 0015).
    guard = {key: wire(getattr(task, key)) for key in (
        "ready_to_plan", "is_blocked", "reminder_at", "reminder_delivered_at", "reminder_skipped_at",
    )}
    guard["blocking_reason_hash"] = digest(task.blocking_reason)
    if not dated:
        _, guard["blocks"] = effects_for(db, task.id, now, settings, dated=False)
    return guard


def _completion_notes(label, completion, zone):
    if completion["reminder_at"]:
        reminder = dt.datetime.fromisoformat(completion["reminder_at"]).astimezone(zone)
        yield f"{label} clears the Task Reminder for {reminder:%Y-%m-%d %H:%M}."
    if completion["is_blocked"]:
        yield f"{label} clears the blocked status and its reason."
    if completion["ready_to_plan"]:
        yield f"{label} removes the Task from Ready to Plan."
    if blocks := completion.get("blocks"):
        for plan in blocks["plans"]:
            name = f" “{plan['name']}”" if plan["name"] else ""
            note = " and its Supporting Note" if plan["has_note"] else ""
            yield f"{label} removes the Planned Block{name} ({_plan_time(plan, zone)}){note}."
        if blocks["actuals"]:
            yield f"{label} detaches linked Actual Blocks and keeps their recorded time."
        if running := blocks["running_actual"]:
            start = dt.datetime.fromisoformat(running["start_at"]).astimezone(zone)
            name = f" “{running['name']}”" if running["name"] else ""
            yield f"{label} stops the recording{name} that started at {start:%Y-%m-%d %H:%M}."


def habit_guard(db, settings, now, change, habit, cell, *, availability=None):
    item_id, day = change["item_id"], cell.date
    tick = change["action"] == "tick"
    root, targets = habit.review_targets(day, item_id, tick, change["count"], availability)
    guard = {"template_id": habit.template.id, "item_id": item_id, "date": day.isoformat(),
             "state": cell.state, "count": cell.count, "mode": habit.template.mode.value, "target": cell.target,
             "series": habit.template.title, "root_id": root.id, "root_title": root.title}
    if item_id is not None:
        # A reorder can rebuild unprotected Subtasks. The occurrence and stable
        # Checklist Item identify the work, even when the Subtask has its own title.
        item, = targets
        guard["subtask"] = item.title
        return guard
    guard["tasks"] = []
    for task in targets:
        # A completed Session Task is available for a tick only if an earlier
        # untick in this proposal will reopen it and advance its generation.
        generation = task.completion_generation
        if tick and task.completed_at is not None:
            generation += 1
        target = {"id": task.id, "title": task.title, "completion_generation": generation}
        if tick:
            target["completion"] = _habit_completion(db, task, settings, now, dated=day < habit.today)
        else:
            target["completed_at"] = wire(task.completed_at)
            target["extra"] = not habit.scheduled and habit.is_extra(task)
        guard["tasks"].append(target)
    return guard


def _habit_notes(change, guard, zone):
    label = f"{change['label']} on {change['date_label']}"
    if guard["root_title"] != guard["series"]:
        yield f"{label} applies to “{guard['root_title']}”."
    if change["item_id"] is not None:
        if change["label"] != f"{guard['series']} · {guard['subtask']}":
            yield f"{label} changes the Subtask “{guard['subtask']}”."
        yield "Checking a Checklist Item never completes its Task Occurrence or reverses a skip."
        return
    if guard["mode"] == "quota" and guard["tasks"]:
        sessions = ", ".join(f"“{task['title']}”" for task in guard["tasks"])
        yield f"{label} includes {sessions}."
    for task in guard["tasks"]:
        if "completion" in task:
            action = f"Completing {task['title']} for {label}" if guard["mode"] == "quota" else f"Ticking {label}"
            yield from _completion_notes(action, task["completion"], zone)


def habit_transition(habit, title, cell, requested, day, today):
    action, count = requested.action, requested.count
    if not cell.tickable:
        raise ValueError(f"{title}: {date_label(day)} has no recordable Habit Period ({OUTCOMES.get(cell.state, cell.state)}).")
    before = {"state": cell.state, "outcome": OUTCOMES.get(cell.state, cell.state), "count": cell.count}
    if not habit.scheduled and requested.item_id is None:
        if action == "untick" and count > cell.count:
            raise ValueError(f"{title} on {date_label(day)}: requested removals ({count}) exceed the recorded session count ({cell.count}).")
        after_count = cell.count + (count if action == "tick" else -count)
        return before, {"count": after_count}, f"{title} · {date_label(day)}: sessions {cell.count} → {after_count}"
    if count != 1:
        raise ValueError("Only quota Habits can add or remove more than one session per day.")
    if action == "tick":
        if cell.state == "met":
            raise ValueError(f"{title} is already Met on {date_label(day)}.")
        if cell.state not in {"missed", "open"}:
            raise ValueError(f"{title}: {date_label(day)} cannot be ticked.")
        after = "met"
    else:
        if cell.state != "met":
            raise ValueError(f"{title} is not ticked on {date_label(day)}.")
        after = "open" if day == today else "missed"
    return before, {"state": after, "outcome": OUTCOMES[after]}, \
        f"{title} · {date_label(day)}: {before['outcome']} → {OUTCOMES[after]}"


def propose_habit_ticks(db, args: ProposeHabitTicksArgs, anchor, now):
    settings = reporting(db)
    today = today_for(settings, now)
    zone = ZoneInfo(settings.app_timezone)
    changes, guards, seen = [], [], set()
    notes = set()
    availability = {}
    for requested in args.changes:
        day = resolve_date(requested.date.model_dump(), anchor, settings.app_timezone)
        key = (requested.template_id, requested.item_id, day)
        if key in seen:
            raise ValueError("Each Habit day may appear only once in a proposal.")
        seen.add(key)
        if day > today:
            raise ValueError("Future days cannot be recorded.")
        habit, title, cell = habit_cell(db, settings, today, requested.template_id, requested.item_id, day)
        before, after, summary = habit_transition(habit, title, cell, requested, day, today)
        change = {"template_id": requested.template_id, "item_id": requested.item_id, "date": day.isoformat(),
                  "date_label": date_label(day), "action": requested.action, "count": requested.count, "label": title,
                  "before": before, "after": after, "summary": summary}
        changes.append(change)
        guard = habit_guard(db, settings, now, change, habit, cell, availability=availability)
        guards.append(guard)
        notes.update(_habit_notes(change, guard, zone))
        if requested.item_id is None and requested.action == "tick":
            notes.add("A backdated tick records a Task Completion dated that day and can reverse a Skipped Task Occurrence."
                      if day < today else "Ticks for today complete Task Occurrences or Session Tasks.")
    days = sum("state" in c["after"] for c in changes)
    sessions = sum(c["count"] for c in changes if "count" in c["after"])
    day_label = f"{days} Habit day{'s' if days != 1 else ''}"
    session_label = f"{sessions} Habit session{'s' if sessions != 1 else ''}"
    action = changes[0]["action"]
    same_action = all(c["action"] == action for c in changes)
    if not sessions:
        verb = action.capitalize() if same_action else "Change"
        title = f"{verb} {day_label}"
    elif not days:
        verb = {"tick": "Add", "untick": "Remove"}[action] if same_action else "Change"
        title = f"{verb} {session_label}"
    else:
        title = f"Change {day_label} and {session_label}"
    review = {"title": title, "changes": changes, "notes": sorted(notes)}
    return review, {"today": today.isoformat(), "timezone": settings.app_timezone, "habits": guards}


def apply_habit_ticks(db, row, now, *, mutations: list[habits.HabitMutation] | None = None):
    settings = reporting(db)
    today = today_for(settings, now)
    if row.guards.get("today") != today.isoformat():
        raise Stale("Today changed since this proposal was made.")
    # A legacy review cannot establish which Tasks and effects were reviewed.
    if (row.guards.get("timezone") != settings.app_timezone
            or len(row.guards.get("habits", [])) != len(row.review["changes"])):
        raise Stale("These Habit changes need a fresh review.")
    for guard, change in zip(row.guards["habits"], row.review["changes"], strict=True):
        day = dt.date.fromisoformat(change["date"])
        template_id, item_id = change["template_id"], change["item_id"]
        message = f"{change['label']} on {change['date_label']} needs a fresh review."
        try:
            habit, title, cell = habit_cell(db, settings, today, template_id, item_id, day)
            current = habit_guard(db, settings, now, change, habit, cell)
        except ValueError:
            raise Stale(message) from None
        if not cell.tickable or title != change["label"] or current != guard:
            raise Stale(message)
        tick = change["action"] == "tick"
        for _ in range(change["count"]):
            if item_id is not None:
                saved = habits.set_item_checked(db, template_id, item_id, day, tick, settings, today=today)
            elif tick:
                saved = habits.tick(db, template_id, day, settings, today=today, now=now)
            else:
                saved = habits.untick(db, template_id, day, settings, today=today, match_daily_tracker=True)
            if mutations is not None and saved is not None:
                mutations.append(saved)
        if "count" in change["after"]:
            _, _, updated = habit_cell(db, settings, today, template_id, item_id, day)
            if updated.count != change["after"]["count"]:
                raise ValueError(f"{change['label']} did not reach the reviewed session count on {change['date_label']}.")
    return {"changes": [c["summary"] for c in row.review["changes"]]}


# Time Goals -----------------------------------------------------------------------------

def task_type_by_path(db, path):
    row = db.scalar(select(TaskType).where(func.lower(TaskType.name) == path.strip().lower(),
                                           TaskType.is_merged.is_(False)))
    if row is None:
        raise ValueError(f"No existing Task Type matches {path}. Ask which existing Task Type to use.")
    return row


def require_reviewed_goal_type(db: Session, task_type_id: int, expected: dict | None) -> None:
    # Ordinary writes can follow merge aliases. A review authorizes only the
    # original, still-visible Task Type. Older proposals lack this snapshot.
    kind = db.get(TaskType, task_type_id)
    if kind is None or kind.is_merged or goal_type_guard(kind) != expected:
        raise Stale("The Task Type for this Time Goal needs a fresh review.")


def goal_label(goal: TimeGoal, minutes: int | None = None):
    target = minutes_label(minutes) + " " if minutes else ""
    return f"{target}{period_label(goal.unit, goal.interval)} of {goal.task_type.name}"


def propose_time_goal(db, args: ProposeTimeGoalArgs, anchor, now):
    settings = reporting(db)
    today = today_for(settings, now)
    guards = {"today": today.isoformat()}
    notes = ["Progress counts Actual Blocks of the Task Type and its descendants."]
    if args.action == "create":
        kind = task_type_by_path(db, args.task_type_path)
        start = resolve_date(args.start.model_dump(), anchor, settings.app_timezone) if args.start else today
        unit, interval = args.unit or "week", args.interval or 1
        body = TimeGoalCreate(task_type_id=kind.id, unit=unit, interval=interval, start_date=start,
                              target_minutes=args.target_minutes)
        summary = (f"New Time Goal: {minutes_label(args.target_minutes)} {period_label(unit, interval)} of {kind.name}, "
                   f"starting {date_label(start)}")
        change = {"action": "create", "summary": summary, "task_type": kind.name, "task_type_id": kind.id,
                  "unit": unit, "interval": interval, "target_minutes": args.target_minutes,
                  "start_date": start.isoformat()}
        guards |= {"create": body.model_dump(mode="json"), "destination": goal_type_guard(kind)}
        return {"title": "Create Time Goal", "changes": [change], "notes": notes}, guards
    goal = db.get(TimeGoal, args.goal_id)
    if goal is None:
        raise ValueError(f"Time Goal {args.goal_id} was not found. Use read_time_goals for IDs.")
    guards |= {"goal": goal_guard(goal), "source": goal_type_guard(goal.task_type)}
    current_start, current_end = time_goals.period_bounds(goal, today)
    current = time_goals.target_at(goal, current_start)
    if args.action == "delete":
        change = {"action": "delete", "goal_id": goal.id, "summary": f"Delete Time Goal: {goal_label(goal, current)}",
                  "task_type": goal.task_type.name, "lifecycle": "ended" if goal.end_date else "active"}
        notes = ["Deleting removes the goal and its target history from every week. Actual Blocks are unaffected.",
                 *([] if goal.end_date else ["To keep past results, replace the goal instead."])]
        return {"title": "Delete Time Goal", "changes": [change], "notes": notes}, guards
    time_goals.require_active(goal)
    if args.action == "change_target":
        effective = current_end + dt.timedelta(days=1)
        if args.target_minutes == current and not any(t.effective_date == effective for t in goal.targets):
            raise ValueError(f"The target is already {minutes_label(current)}.")
        change = {"action": "change_target", "goal_id": goal.id, "task_type": goal.task_type.name,
                  "before_target_minutes": current, "target_minutes": args.target_minutes,
                  "effective_date": effective.isoformat(),
                  "summary": (f"{goal.task_type.name} target: {minutes_label(current)} → "
                              f"{minutes_label(args.target_minutes)} from {date_label(effective)}")}
        notes.append("Target changes take effect next period; earlier periods keep their targets.")
        return {"title": "Change Time Goal target", "changes": [change], "notes": notes}, guards
    if today < goal.start_date:
        raise ValueError("This Time Goal has not started; delete it and create a new one instead.")
    kind = task_type_by_path(db, args.task_type_path) if args.task_type_path else goal.task_type
    unit, interval = args.unit or goal.unit, args.interval or goal.interval
    target = args.target_minutes or current
    if (kind.id, unit, interval, target) == (goal.task_type_id, goal.unit, goal.interval, current):
        raise ValueError("The replacement is identical to the current Time Goal.")
    change = {"action": "replace", "goal_id": goal.id, "summary": (
        f"Replace {goal_label(goal, current)} with {minutes_label(target)} {period_label(unit, interval)} "
        f"of {kind.name}, from {date_label(today)}"),
        "task_type": kind.name, "task_type_id": kind.id, "unit": unit, "interval": interval,
        "target_minutes": target, "start_date": today.isoformat()}
    notes.append("The current goal ends today and stays in past weeks as an Ended Time Goal.")
    guards |= {"replace": {"task_type_id": kind.id, "unit": unit, "interval": interval, "target_minutes": target},
               "destination": goal_type_guard(kind)}
    return {"title": "Replace Time Goal", "changes": [change], "notes": notes}, guards


def apply_time_goal(db, row, now):
    settings = reporting(db)
    today = today_for(settings, now)
    guards, change = row.guards, row.review["changes"][0]
    action = change["action"]
    if guards["today"] != today.isoformat():
        raise Stale("Today changed since this proposal was made.")
    if action in ("create", "replace"):
        require_reviewed_goal_type(db, guards[action]["task_type_id"], guards.get("destination"))
    if action == "create":
        goal = time_goals.create(db, TimeGoalCreate.model_validate(guards["create"]))
        return {"goal_id": goal.id, "summary": change["summary"]}
    require_reviewed_goal_type(db, guards["goal"]["task_type_id"], guards.get("source"))
    goal = db.get(TimeGoal, guards["goal"]["id"])
    if goal is None or goal_guard(goal) != guards["goal"]:
        raise Stale("The Time Goal changed since this proposal was made.")
    if action == "delete":
        db.delete(goal)
        db.flush()
        return {"goal_id": goal.id, "summary": change["summary"]}
    if action == "change_target":
        time_goals.change_target(db, goal, change["target_minutes"], today)
        return {"goal_id": goal.id, "summary": change["summary"], "effective_date": change["effective_date"]}
    time_goals.end_goal(goal, today)
    created = time_goals.create(db, TimeGoalCreate(**guards["replace"], start_date=today))
    return {"ended_goal_id": goal.id, "goal_id": created.id, "summary": change["summary"]}


# Settings -------------------------------------------------------------------------------

def _reminder_text(enabled, time):
    if enabled is False:
        return "Off"
    return ("On" if enabled else "") + (f" at {time}" if time else "") or "unchanged"


def propose_setting(db, args: ProposeSettingArgs, device: dict | None):
    if args.setting == "reporting_timezone":
        try:
            ZoneInfo(args.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("Choose a valid IANA time zone, such as Europe/London.") from None
        current = reporting(db).app_timezone
        if current == args.timezone:
            raise ValueError(f"The Reporting Time Zone is already {current}.")
        change = {"setting": "reporting_timezone", "scope": "all devices", "before": current, "after": args.timezone,
                  "summary": f"Reporting Time Zone: {current} → {args.timezone}"}
        notes = ["Changes which day recorded time belongs to on every device; elapsed time is unchanged."]
        return "server", {"title": "Change Reporting Time Zone", "changes": [change], "notes": notes}, {"timezone": current}
    report = DeviceSettings.model_validate(device or {})
    requested = args.model_dump(exclude_none=True, exclude={"setting"})
    names = {"focus_keep_awake": "Keep display awake in Focus", "inactivity_prompts": "Inactivity check-ins",
             "day_planning_reminder": "Day planning reminder", "day_review_reminder": "Day review reminder",
             "planned_block_reminders": "Planned Block Reminders"}
    before = None
    if args.setting == "focus_keep_awake":
        before = {"enabled": report.focus_keep_awake} if report.focus_keep_awake is not None else None
        after_text = "On" if args.enabled else "Off"
    elif args.setting == "inactivity_prompts":
        before = report.inactivity_prompts.model_dump() if report.inactivity_prompts else None
        after_text = "Off" if args.enabled is False else " ".join(filter(None, [
            "On" if args.enabled else None,
            f"after {minutes_label(args.threshold_minutes)} idle" if args.threshold_minutes else None]))
    elif args.setting == "planned_block_reminders":
        before = report.planned_block_reminders.model_dump() if report.planned_block_reminders else None
        after_text = "Off" if args.enabled is False else " ".join(filter(None, [
            "On" if args.enabled else None,
            f"{args.lead_minutes} min before" if args.lead_minutes is not None else None]))
    else:
        which = "planning" if args.setting == "day_planning_reminder" else "review"
        reminder = getattr(report.daily_reminders, which, None) if report.daily_reminders else None
        before = {"enabled": reminder.enabled, "time": reminder.time[:5]} if reminder else None
        after_text = _reminder_text(args.enabled, args.time)
    if before is not None and all(before.get(key) == value for key, value in requested.items()):
        raise ValueError(f"{names[args.setting]} already has that value on this device.")
    summary = f"{names[args.setting]}: " + (f"{_describe(args.setting, before)} → " if before else "") + after_text
    change = {"setting": args.setting, "scope": "this device", "label": names[args.setting], "before": before,
              "after": requested, "summary": summary}
    notes = ["Applies only on the device where you confirm it; other devices keep their own setting."]
    return "device", {"title": f"Change {names[args.setting]}", "changes": [change], "notes": notes,
                      "device_change": {"setting": args.setting, **requested}}, {"device_before": before}


def _describe(setting, before):
    if setting == "focus_keep_awake":
        return "On" if before["enabled"] else "Off"
    if setting == "inactivity_prompts":
        return f"On after {minutes_label(before['threshold_minutes'])} idle" if before["enabled"] else "Off"
    if setting == "planned_block_reminders":
        return f"On {before['lead_minutes']} min before" if before["enabled"] else "Off"
    return f"On at {before['time']}" if before["enabled"] else "Off"


def apply_setting(db, row, now):
    current = reporting(db).app_timezone
    if current != row.guards["timezone"]:
        raise Stale("The Reporting Time Zone changed since this proposal was made.")
    after = row.review["changes"][0]["after"]
    activity_service.set_reporting_timezone(db, after, get_settings().app_timezone, initialize=False)
    return {"summary": row.review["changes"][0]["summary"], "reporting_timezone": after}


APPLY = {"workout": workout_tools.apply, "habit_ticks": apply_habit_ticks, "time_goal": apply_time_goal, "setting": apply_setting}


# Proposal lifecycle ----------------------------------------------------------------------

def propose(kind, args, conversation_id, run_id, anchor, *, device=None, now=None):
    """Validate against current state and save an immutable pending proposal."""
    now = now or utc_now()
    with admission(get_engine()) as connection, assistant_session(connection, autoflush=False, expire_on_commit=False) as db:
        if kind == "workout":
            applier, (review, guards) = "server", workout_tools.propose(db, args)
        elif kind == "habit_ticks":
            applier, (review, guards) = "server", propose_habit_ticks(db, args, anchor, now)
        elif kind == "time_goal":
            applier, (review, guards) = "server", propose_time_goal(db, args, anchor, now)
        else:
            applier, review, guards = propose_setting(db, args, device)
        # Habit reads synchronize recurring occurrences like the Habits view; keep that work.
        db.commit()
        result = _save(db, conversation_id, run_id, kind, applier, review, guards, now)
        db.commit()
        return result


def validate_event(data, conversation_id, run_id):
    with assistant_session(get_engine()) as db:
        row = db.get(AssistantDomainProposal, data.get("proposal_id"))
        if row is None or row.conversation_id != conversation_id or row.run_id != run_id or public(row) != data:
            raise RuntimeError("Invalid domain proposal")
        return public(row)


def _load(db, proposal_id):
    review = db.execute(select(AssistantDomainProposal, AssistantConversation.closed_at)
                        .join(AssistantConversation).where(AssistantDomainProposal.id == proposal_id)).one_or_none()
    if review is None:
        raise Refused("missing", "Proposal not found.", 404)
    return review


def get(proposal_id):
    with assistant_session(get_engine()) as db:
        row, closed_at = _load(db, proposal_id)
        return public(row, closed_at=closed_at)


def _decide(db, proposal_id, status, receipt=None, now=None):
    db.execute(update(AssistantDomainProposal).where(AssistantDomainProposal.id == proposal_id,
                                                     AssistantDomainProposal.status == "pending")
               .values(status=status, receipt=receipt, decided_at=now or utc_now()))
    db.commit()


def dismiss(proposal_id):
    with admission(get_engine(), exclusive=True, timeout=TASK_ADMISSION_SECONDS) as connection:
        with assistant_session(connection) as db:
            if db.get(AssistantDomainProposal, proposal_id) is None:
                raise Refused("missing", "Proposal not found.", 404)
            _decide(db, proposal_id, "dismissed")
    return get(proposal_id)


def confirm(proposal_id, *, now=None):
    """Apply a pending server proposal once; repeating returns the saved outcome."""
    now = now or utc_now()
    with (admission(get_engine(), exclusive=True, timeout=TASK_ADMISSION_SECONDS) as connection,
          assistant_session(connection, autoflush=False) as outer):
        row, closed_at = _load(outer, proposal_id)
        status = _status(row, closed_at)
        if status == "applied":
            return public(row)
        if status in TERMINAL:
            raise Refused(status, "This proposal is no longer pending. Ask the Assistant again.")
        if row.applier != "server":
            raise Refused("pending", "Apply this change on the device that received it.")
        attempt = outer.scalar(select(AssistantAttempt.status).where(AssistantAttempt.run_id == row.run_id))
        if attempt != "completed":
            raise Refused("pending", "The response that proposed this did not finish. Ask the Assistant again.")
        if as_utc(row.expires_at) <= now:
            _decide(outer, proposal_id, "expired", now=now)
            raise Refused("expired", "This proposal expired. Ask the Assistant again.")
        try:
            claimed = outer.execute(update(AssistantDomainProposal).where(
                AssistantDomainProposal.id == proposal_id, AssistantDomainProposal.status == "pending")
                .values(status="applying")).rowcount
            if claimed != 1:
                return public(row)
            with Session(bind=outer.connection(), join_transaction_mode="create_savepoint", autoflush=False,
                         expire_on_commit=False) as db:
                fresh = db.get(AssistantDomainProposal, proposal_id)
                with assistant_group(db):
                    result = APPLY[fresh.kind](db, fresh, now)
                db.commit()
            receipt = {"outcome": "applied", "committed_at": now.isoformat(), **result}
            outer.execute(update(AssistantDomainProposal).where(AssistantDomainProposal.id == proposal_id)
                          .values(status="applied", receipt=receipt, decided_at=now))
            outer.commit()
        except Stale as error:
            outer.rollback()
            _decide(outer, proposal_id, "stale", {"outcome": "stale", "message": str(error)}, now)
            raise Refused("stale", f"{error} Nothing was changed; ask the Assistant again.") from None
        except (ValueError, OverflowError) as error:
            outer.rollback()
            _decide(outer, proposal_id, "rejected", {"outcome": "rejected", "message": str(error)}, now)
            raise Refused("rejected", f"{error} Nothing was changed.", 422) from None
    return get(proposal_id)
