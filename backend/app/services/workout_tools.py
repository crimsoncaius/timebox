"""Workout changes use Assistant domain proposals and the existing tracking Undo button."""

import asyncio
from uuid import uuid4

from langchain_core.tools import tool
from sqlalchemy import select

from app.core.config import get_settings
from app.db.session import get_engine
from app.models.activity import ActivityState
from app.models.assistant import AssistantAttempt
from app.models.assistant_domain import AssistantDomainProposal
from app.schemas.workouts import Command
from app.services import activity_service, workouts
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


def propose(db, c):
    require(c.action != "configure", "Only the account holder can configure Workouts in Settings.")
    before, timeline = workouts.snapshot_with_timeline(db, external=True)
    require(c.revision == before["revision"], "Read Workouts again before making a change.")
    session = before["workouts"].get(c.workout or c.resume)
    if c.action not in {"start", "historical", "create"}:
        require(session, "Choose a workout.")
    details = []
    if session:
        details.append(f"{session['name']} · {session['start']}")
    if c.action == "start" and before["current"] is not None:
        require(c.expected_current == before["current"], "Check the current activity before switching.")
        details.append("Stop the current activity and start tracking this workout.")
    if c.action == "discard":
        details.append(
            "Delete workout and its tracked intervals."
            if c.delete_time
            else "Delete workout details and keep tracked time."
        )
    if c.action == "remove":
        details.append("Remove the exercise and its sets.")
    if c.other:
        other = before["workouts"].get(c.other)
        require(other)
        details.append(f"Merge with {other['name']} · {other['start']}")
    if c.custom:
        details.append(f"{c.custom.name} · {c.custom.equipment} · {c.custom.mode}")
    for key in c.exercises or ([c.exercise] if c.exercise else []):
        require(key in before["library"])
        details.append(before["library"][key]["name"])
    previous = []
    added = False
    live = bool(session and session["status"] == "active" and c.action in {"log", "edit"} and not c.at)
    if c.action in {"log", "edit", "delete"}:
        exercise = next((e for e in session["exercises"] if e["id"] == c.exercise), None)
        require(exercise or c.add_if_missing, "Add the exercise to this workout first.")
        if exercise:
            previous = exercise["sets"]
        else:
            added = True
            details.append("Add exercise to workout")
        if c.action != "log":
            number = next((i for i, s in enumerate(previous, 1) if s["id"] == c.set_id), None)
            require(number, "Choose a saved set.")
            if c.action == "edit" and previous[number - 1]["done"] != c.sets[0].done:
                live = False
            details.append(
                f"Set {number} · " + describe_set(workouts.RecordedSet.model_validate(previous[number - 1]))
            )
    details.extend(describe_set(s) for s in c.sets)
    details.extend(str(v) for v in [c.name, c.start, c.end, c.notes] if v)
    if c.partial is not None:
        details.append("Partial workout" if c.partial else "Full workout")
    if c.position is not None:
        details.append(f"Move to position {c.position + 1}")
    if c.action == "relink":
        details.append("Restore the workout Task Type" if c.restore_type else f"Link activity {c.attach}")
    if c.action == "finish":
        details.append("Stop the workout timer.")
    title = (
        c.action.capitalize() + " workout"
        if c.action not in {"log", "edit", "delete"}
        else c.action.capitalize() + " workout sets"
    )
    review = dict(title=title, changes=[{"summary": s} for s in details or [title]], notes=[], live_sets=live)
    guards = dict(
        command=c.model_dump(mode="json", exclude_unset=True),
        previous=previous,
        added=added,
        activity=session and session["activity"],
    )
    if c.action == "discard" and c.delete_time:
        guards["recordings"] = _discard_guard(timeline, c.workout)
    return review, guards


def apply(db, row, now):
    from app.services.assistant_domain_proposals import Stale

    c = Command.model_validate(row.guards["command"])
    activity_service._lock(db)
    before, timeline = workouts.snapshot_with_timeline(db, external=True)
    session = before["workouts"].get(c.workout or c.resume)
    if c.action == "discard" and c.delete_time:
        # Older pending reviews have no proof of which recordings they covered.
        if not session or row.guards.get("recordings") != _discard_guard(timeline, c.workout):
            raise Stale("The recorded time for this workout needs a fresh review.")
    require(
        before["revision"] == c.revision and (session and session["activity"]) == row.guards["activity"],
        "This workout changed. Read it again before confirming.",
    )
    if row.review["live_sets"]:
        require(session["status"] == "active", "The workout stopped before the sets could be saved.")
    after = workouts.execute(db, c, get_settings().app_timezone, external=True, commit=False)
    message = " · ".join(s["summary"] for s in row.review["changes"])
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
