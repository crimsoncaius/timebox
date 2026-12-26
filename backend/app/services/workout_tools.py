"""Workout changes use Assistant domain proposals and the existing tracking Undo button."""

import asyncio
from copy import deepcopy
from uuid import uuid4

from langchain_core.tools import tool
from sqlalchemy import select

from app.core.config import get_settings
from app.core.time import utc_now
from app.db.session import get_engine
from app.models.activity import ActivityState
from app.models.assistant import AssistantAttempt
from app.models.assistant_domain import AssistantDomainProposal
from app.schemas.workouts import Command
from app.services import activity_service, workouts
from app.services.activity_reconciliation import instant, stamp
from app.services.assistant_db import assistant_session
from app.services.assistant_task_operations import digest, wire
from app.services.workout_activity import require, source


def available():
    with assistant_session(get_engine()) as db:
        active = db.execute(
            select(ActivityState.enabled, ActivityState.workouts["settings"]["enabled"].as_boolean()).where(
                ActivityState.id == 1
            )
        ).first()
        return bool(active and active[1] and (active[0] or get_settings().activity_tracking_dev))


def read():
    with assistant_session(get_engine()) as db:
        try:
            return workouts.snapshot(db, external=True)
        except workouts.Disabled as exc:
            return {"error": str(exc)}


@tool
async def read_workouts() -> dict:
    """Read exercise IDs, revision, workouts, sets, notes, records and metrics in settings.unit."""
    return await asyncio.to_thread(read)


def describe_set(entry):
    parts = [entry.kind]
    if entry.weight is not None:
        parts.append(f"{entry.weight} {entry.unit}")
    if entry.reps:
        parts.append(f"{entry.reps} reps")
    if entry.left_reps or entry.right_reps:
        parts.append(f"{entry.left_reps or '–'} left / {entry.right_reps or '–'} right")
    if entry.seconds:
        parts.append(f"{entry.seconds} s")
    if not entry.done:
        parts.append("incomplete")
    if entry.notes:
        parts.append(entry.notes)
    return " · ".join(parts)


def _discard_guard(timeline, workout):
    # Activity edits don't increment the workout revision. Bind the review to
    # the exact records, without retaining Supporting Notes or elapsed time.
    return digest(
        [
            (
                b.id,
                source(b),
                wire(b.created_at),
                wire(b.start_at),
                wire(b.end_at),
                b.task_type_id,
                b.task_id,
                b.planned_block_id,
                b.name,
                b.note,
            )
            for b in timeline.intervals(timeline.sessions[workout])
        ]
    )


# App outboxes also use Command and timestamp every offline write. The Assistant
# can only propose fields with a defined effect for the requested action.
_NEW_WORKOUT = {"name", "notes", "partial", "task_type_id", "planned_block_id", "repeat"}
_ACTION_FIELDS = {
    "start": _NEW_WORKOUT | {"at", "expected_current", "resume", "attach"},
    "historical": _NEW_WORKOUT | {"start", "end", "exercise", "sets"},
    "finish": {"workout", "at"},
    "discard": {"workout", "at", "delete_time"},
    "merge": {"workout", "other"},
    "relink": {"workout", "attach", "restore_type", "task_type_id"},
    "create": {"custom"},
    "add": {"workout", "exercises", "notes"},
    "remove": {"workout", "exercise"},
    "move": {"workout", "exercise", "position"},
    "log": {"workout", "exercise", "sets", "add_if_missing", "at"},
    "edit": {"workout", "exercise", "sets", "set_id", "expected_set", "at"},
    "delete": {"workout", "exercise", "set_id", "expected_set", "at"},
    "update": {"workout", "exercise", "name", "notes", "partial"},
}


def _review_command(c: Command) -> Command:
    """Resolve aliases once, before selecting a target or describing any effects."""
    require(c.action != "configure", "Only the account holder can configure Workouts in Settings.")
    fields = c.model_dump(exclude_defaults=True)
    if c.exercise and c.exercises:
        require(c.exercises == [c.exercise], "Choose one exercise or one batch to add.")
        fields.pop("exercises")
    if c.action == "add" and c.exercise:
        fields["exercises"] = [fields.pop("exercise")]
    if c.action == "start" and c.start:
        require(c.at is None or c.at == c.start, "Choose one start time for the workout.")
        fields["at"] = fields.pop("start")
    extra = fields.keys() - {"operation_id", "revision", "action"} - _ACTION_FIELDS[c.action]
    require(not extra, f"{c.action} does not accept {', '.join(sorted(extra))}.")
    if c.action == "historical":
        require(bool(c.exercise) == bool(c.sets), "Provide the exercise and its sets together.")
    if c.action == "update":
        require(c.name or c.notes is not None or c.partial is not None, "Choose a workout change.")
        require(not c.exercise or c.notes is not None, "Include notes when updating an exercise.")
    if c.resume is not None:
        require(
            c.resume and {"name", "notes", "partial"}.isdisjoint(fields),
            "Resume without editing workout details.",
        )
    if c.action == "start" and c.attach is not None:
        require(
            {"at", "task_type_id", "planned_block_id"}.isdisjoint(fields),
            "Use the running activity's time and Task Type.",
        )
    if c.action == "relink":
        require(c.restore_type != (c.attach is not None), "Restore the Task Type or attach one activity.")
        require(c.restore_type or c.task_type_id is None, "Use the selected activity's Task Type.")
    return Command.model_validate(fields)


def _start_summary(c, before, timeline, session):
    require(c.expected_current == before["current"], "Check the current activity before switching.")
    require(not timeline.active(), "Open the active workout first.")
    if c.resume:
        require(session["resumable"], "This workout is no longer resumable.")
    current = timeline.current
    if c.attach is not None:
        require(
            current and c.attach == current.id and current.task_type_id in timeline.allowed,
            "Select a linked running activity.",
        )
        return f"Link the running activity from {stamp(current.start_at)}."
    if c.at and current:
        require(c.at > instant(current.start_at), "Start after the current activity began.")
    when = f"at {stamp(c.at)}" if c.at else "on confirmation"
    if current:
        return f"Stop the current activity and start tracking this workout {when}."
    return f"Start tracking this workout {when}."


def _set_review(c, session, details):
    exercise = next((e for e in session["exercises"] if e["id"] == c.exercise), None)
    previous = exercise["sets"] if exercise else []
    live = session["status"] == "active" and c.action in {"log", "edit"} and not c.at
    if not exercise:
        details.append("Add exercise to workout")
    if c.action != "log":
        number = next(i for i, s in enumerate(previous, 1) if s["id"] == c.set_id)
        old = workouts.RecordedSet.model_validate(previous[number - 1])
        details.append(f"Set {number} · {describe_set(old)}")
        if c.action == "edit":
            live = live and old.done == c.sets[0].done
            if old.notes and not c.sets[0].notes:
                details.append("Clear set notes.")
    if c.at:
        details.append(f"Record change at {stamp(c.at)}")
    return previous, exercise is None, live


def propose(db, c):
    return _review(db, _review_command(c))


def _review(db, c):
    before, timeline = workouts.snapshot_with_timeline(db, external=True)
    require(c.revision == before["revision"], "Read Workouts again before making a change.")
    session = before["workouts"].get(c.workout or c.resume)
    if c.resume or c.action not in {"start", "historical", "create"}:
        require(session, "Choose a workout.")
    now = utc_now()
    if c.at:
        require(c.at <= now, "Choose a time that has already passed.")
    library = before["library"]
    details = []
    if session:
        details.append(f"{session['name']} · {session['start']}")
    if c.action == "start":
        details.append(_start_summary(c, before, timeline, session))
    elif c.action == "historical":
        require(c.end <= now, "Provide a completed time range.")
        details.append(f"From {stamp(c.start)} to {stamp(c.end)}")
        if c.sets:
            require(c.exercise in library, "Choose an exercise from the library.")
            workouts.edit_sets([], c, library[c.exercise]["mode"], now)
    elif c.action in {"finish", "discard"}:
        if session["status"] == "active":
            require(
                not c.at or c.at > instant(timeline.current.start_at), "Finish time must follow start time."
            )
            details.append(f"Stop the workout timer at {stamp(c.at)}." if c.at else "Stop the workout timer.")
        else:
            require(c.action == "discard" and not c.at, "This workout has already stopped.")
        if c.action == "discard":
            details.append(
                "Delete workout and its tracked intervals."
                if c.delete_time
                else "Delete workout details and keep tracked time."
            )
    elif c.action == "merge":
        other = before["workouts"].get(c.other)
        require(other and c.other != c.workout, "Choose a different workout to merge.")
        details.append(f"Merge with {other['name']} · {other['start']}")
    elif c.action == "relink":
        details.append("Restore the workout Task Type" if c.restore_type else f"Link activity {c.attach}")
    elif c.action == "create":
        require(c.custom, "Provide the custom exercise.")
        details.append(f"{c.custom.name} · {c.custom.equipment} · {c.custom.mode}")
        if c.custom.muscle:
            details.append(f"Muscle · {c.custom.muscle}")
        if c.custom.aliases:
            details.append("Aliases · " + ", ".join(c.custom.aliases))
    else:
        # Check the same exercise membership, set IDs, expected values and
        # measurement modes as execution without mutating the reviewed snapshot.
        workouts.edit_exercises(deepcopy(session), c, library, c.at or now)
    if c.action in {"start", "historical"} and not c.resume:
        details.append(c.name or "Workout")
    if c.repeat is not None:
        prior = before["workouts"].get(c.repeat)
        require(prior, "Choose a workout to repeat.")
        details.append(f"Copy exercises without sets from {prior['name']} · {prior['start']}")
        details.extend(library[item["id"]]["name"] for item in prior["exercises"])
    if c.planned_block_id is not None:
        require(c.planned_block_id > 0 and c.task_type_id is None, "Choose a workout plan or a Task Type.")
        details.append(f"Link planned block {c.planned_block_id}")
    if c.task_type_id is not None:
        require(c.task_type_id in timeline.allowed, "Choose a linked workout Task Type.")
        name = next(t["name"] for t in before["types"] if t["id"] == c.task_type_id)
        label = "Fallback Task Type" if c.restore_type else "Task Type"
        details.append(f"{label} · {name}")
    if c.action == "add":
        details.extend(library[key]["name"] for key in c.exercises)
    elif c.exercise and c.action != "update":
        details.append(library[c.exercise]["name"])
    if c.action == "remove":
        details.append("Remove the exercise, its notes and its sets.")
    previous, added, live = [], False, False
    if c.action in {"log", "edit", "delete"}:
        previous, added, live = _set_review(c, session, details)
    details.extend(describe_set(s) for s in c.sets)
    if c.action == "update" and c.name:
        details.append(f"Rename workout to {c.name}")
    if c.action == "update" and c.notes is not None:
        target = f"exercise notes for {library[c.exercise]['name']}" if c.exercise else "workout notes"
        details.append(f"Set {target} to “{c.notes}”" if c.notes else f"Clear {target}.")
    elif c.notes:
        target = "Exercise" if c.action == "add" else "Workout"
        details.append(f"{target} notes · {c.notes}")
    if c.partial is not None:
        details.append("Partial workout" if c.partial else "Full workout")
    if c.position is not None:
        require(c.position < len(session["exercises"]), "Choose a position in this workout.")
        details.append(f"Move to position {c.position + 1}")
    title = {
        "create": "Create exercise",
        "add": "Add exercises",
        "remove": "Remove exercise",
        "move": "Move exercise",
        "log": "Log workout sets",
        "edit": "Edit workout set",
        "delete": "Delete workout set",
        "historical": "Log past workout",
    }.get(c.action, c.action.capitalize() + " workout")
    review = dict(title=title, changes=[{"summary": s} for s in details or [title]], notes=[], live_sets=live)
    guards = dict(
        command=c.model_dump(mode="json", exclude_defaults=True),
        previous=previous,
        added=added,
        activity=session and session["activity"],
    )
    if c.action == "discard" and c.delete_time:
        guards["recordings"] = _discard_guard(timeline, c.workout)
    return review, guards


def apply(db, row, now):
    from app.services.assistant_domain_proposals import Stale

    activity_service._lock(db)
    # Old pending proposals may have described a different target or omitted
    # an effect. Already committed receipts replay before reaching this path.
    try:
        c = _review_command(Command.model_validate(row.guards.get("command")))
        review, guards = _review(db, c)
    except ValueError:
        raise Stale("This workout change needs a fresh review.") from None
    if guards.get("recordings") != row.guards.get("recordings"):
        raise Stale("The recorded time for this workout needs a fresh review.")
    if review != row.review or any(guards[k] != row.guards.get(k) for k in ("activity", "previous", "added")):
        raise Stale("This workout change needs a fresh review.")
    after = workouts.execute(
        db, c, get_settings().app_timezone, external=True, commit=False, confirmed_at=now
    )
    message = " · ".join([review["title"], *(s["summary"] for s in review["changes"])])
    if row.review["live_sets"]:
        attempt = db.scalar(select(AssistantAttempt).where(AssistantAttempt.run_id == row.run_id))
        if attempt.tracking_mode == "review_later":
            exercise = next(e for e in after["workouts"][c.workout]["exercises"] if e["id"] == c.exercise)
            row.guards = row.guards | {"saved": exercise["sets"]}
            attempt.tracking_result = dict(
                status="recorded",
                action="workout",
                name=message,
                message=message,
                at=now.isoformat(),
                undo_available=True,
                proposal_id=row.id,
            )
            attempt.answer = message
    return {"summary": message}


def undo(db, result):
    row = db.get(AssistantDomainProposal, result["proposal_id"])
    c = Command.model_validate(row.guards["command"])
    activity_service._lock(db)
    snapshot = workouts.snapshot(db, external=True)
    session = snapshot["workouts"].get(c.workout)
    require(session)
    exercise = next((e for e in session["exercises"] if e["id"] == c.exercise), None)
    require(
        exercise and exercise["sets"] == row.guards["saved"],
        "These sets changed after logging. Review them in Workouts.",
    )
    if row.guards.get("added"):
        require(not exercise["notes"], "The exercise has new notes. Review it in Workouts.")
        commands = [dict(action="remove")]
    elif c.action == "edit":
        old = next(s for s in row.guards["previous"] if s["id"] == c.set_id)
        commands = [
            dict(action="edit", set_id=c.set_id, sets=[{k: v for k, v in old.items() if k != "completed"}])
        ]
    else:
        commands = [
            dict(action="delete", set_id=s["id"]) for s in exercise["sets"][len(row.guards["previous"]) :]
        ]
    for fields in commands:
        command = Command(
            operation_id=uuid4(),
            revision=snapshot["revision"],
            workout=c.workout,
            exercise=c.exercise,
            **fields,
        )
        snapshot = workouts.execute(db, command, get_settings().app_timezone, external=True, commit=False)
