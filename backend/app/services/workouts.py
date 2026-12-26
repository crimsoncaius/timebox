"""Workouts share the planner's account boundary and Activity State transaction."""

import csv
import hashlib
import io
import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.core.config import get_settings
from app.models.activity import ActivityState
from app.models.battle_plan import RecurringTemplate
from app.schemas.task_type import TaskTypeCreate
from app.schemas.workouts import Command, Preferences, RecordedSet
from app.services import activity_service, task_type_service, workout_progress
from app.services.activity_reconciliation import instant, stamp
from app.services.exercise_library import LIBRARY
from app.services.task_type_paths import canonicalize_task_type_path
from app.services.workout_activity import (
    Journal,
    Timeline,
    available_plans,
    matching_types,
    new_session,
    require,
    resolve_links,
    source,
)


class Disabled(ValueError):
    def __init__(self):
        super().__init__("Enable Workouts in Settings under Plugins first.")


def enabled(state):
    return bool(state and state.workouts and state.workouts.get("settings", {}).get("enabled"))


def preferences(db, data):
    prefs = Preferences.model_validate(data.get("settings", {}))
    prefs.task_type_ids = resolve_links(db, prefs.task_type_ids)
    return prefs


def configure(db, data, patch):
    before = preferences(db, data)
    changes = patch.model_dump(exclude_unset=True, exclude={"create_type"})
    path = patch.create_type
    if patch.enabled and not before.task_type_ids and "task_type_ids" not in changes:
        path = path or "exercise/gym"
    if path:
        path = canonicalize_task_type_path(path)
        require(path != "unspecified", "Choose a specific workout Task Type.")
        row = next((t for t in task_type_service.list_task_types(db) if t.name == path), None)
        if not row:
            row = task_type_service.create_task_type(db, TaskTypeCreate(name=path), commit=False)
        changes["task_type_ids"] = [row.id, *changes.get("task_type_ids", [])]
    prefs = Preferences.model_validate(before.model_dump() | changes)
    ids = resolve_links(db, prefs.task_type_ids)
    if prefs.enabled:
        require(
            ids and len(ids) == len(set(prefs.task_type_ids)), "Link a workout Task Type before enabling."
        )
    prefs.task_type_ids = ids
    if prefs.habit_id is not None and prefs.enabled:
        habit = db.get(RecurringTemplate, prefs.habit_id)
        require(habit and habit.track_as_habit, "Select an existing Habit.")
    data["settings"] = prefs.model_dump()


def snapshot(db, timezone=None, *, external=False, export=False):
    result, _ = snapshot_with_timeline(db, timezone, external=external, export=export)
    return result


def snapshot_with_timeline(db, timezone=None, *, external=False, export=False):
    """Keep the source rows for server-side review without exposing them in the snapshot."""
    state = db.get(ActivityState, 1)
    if external and not enabled(state):
        raise Disabled()
    data = state.workouts if state and state.workouts else {}
    zone = (state and state.reporting_timezone) or timezone or get_settings().app_timezone
    prefs = preferences(db, data)
    types = task_type_service.list_task_types(db)
    choices = [dict(id=t.id, name=t.name) for t in types if t.name != "unspecified"]
    habits = (
        [
            dict(id=i, name=name)
            for i, name in db.execute(
                select(RecurringTemplate.id, RecurringTemplate.title)
                .where(RecurringTemplate.track_as_habit.is_(True))
                .order_by(RecurringTemplate.title)
            )
        ]
        if not external
        else []
    )
    result = dict(
        enabled=prefs.enabled,
        revision=data.get("revision", 0),
        timezone=zone,
        types=choices,
        settings=prefs.model_dump(exclude={"enabled"}),
        habits=habits,
        plans=[],
        library={},
        workouts={},
        current=None,
    )
    if not prefs.enabled and not export:
        return result, None
    allowed = matching_types(types, prefs.task_type_ids)
    now = datetime.now(UTC)
    timeline = Timeline(db, allowed, deepcopy(data), reading_at=now)
    result["current"] = timeline.current.id if timeline.current else None
    result["plans"] = available_plans(db, zone, allowed, now)
    result["library"] = LIBRARY | data.get("custom", {})
    for key, w in timeline.sessions.items():
        projected = timeline.project(w, now)
        for ex in projected["exercises"]:
            for entry in ex["sets"]:
                entry.setdefault("left_reps", None)
                entry.setdefault("right_reps", None)
        result["workouts"][key] = projected
    workout_progress.annotate(result["workouts"], result["library"], prefs.unit)
    return result, timeline


def start_session(data, c, key, timeline, journal, prefs):
    existing = timeline.sessions
    require(key not in existing, "Workout ID already in use.")
    name = c.name or "Workout"
    if c.resume:
        previous = existing.get(c.resume)
        require(
            previous and timeline.project(previous, journal.at)["resumable"],
            "This workout is no longer resumable.",
        )
        name = previous["name"]
    if c.attach is not None:
        require(
            c.action == "start"
            and timeline.current
            and timeline.current.id == c.attach
            and timeline.current.task_type_id in timeline.allowed,
            "Select a linked running activity.",
        )
        require(timeline.active() is None, "Open the workout already linked to this activity.")
        ref = source(timeline.current)
        started_type = timeline.current.task_type_id
        data["discarded"] = [s for s in data.get("discarded", []) if s != ref]
    else:
        type_id = c.task_type_id or next(iter(prefs.task_type_ids), None)
        ref = journal.begin(type_id, name)
        started_type = journal.started_type
    if c.resume:
        previous["sources"].append(ref)
        previous.setdefault("original_types", {})[ref] = started_type
        previous["updated"] = stamp(journal.at)
        data["workouts"][c.resume] = previous
        return
    session = new_session(key, name, c.start if c.action == "historical" else journal.at, [ref])
    session["original_types"] = {ref: started_type}
    session.update(notes=c.notes or "", partial=bool(c.partial), finished=c.action == "historical")
    if c.repeat:
        require(c.repeat in existing)
        session["exercises"] = [dict(id=e["id"], notes="", sets=[]) for e in existing[c.repeat]["exercises"]]
    if c.action == "historical" and c.sets:
        batch = c.model_copy(update={"action": "log", "add_if_missing": True})
        edit_exercises(session, batch, LIBRARY | data["custom"], journal.at)
    data["workouts"][key] = session


def merge_sessions(data, session, other):
    require(other and session["id"] != other["id"], "Choose another session.")
    session["sources"].extend(other["sources"])
    session.setdefault("original_types", {}).update(other.get("original_types", {}))
    session["notes"] = "\n".join(filter(None, [session["notes"], other["notes"]]))
    session["partial"] |= other["partial"]
    session["credited"] = session.get("credited") or other.get("credited") or False
    session["finished"] = other.get("finished", False)
    for exercise in other["exercises"]:
        match = next((e for e in session["exercises"] if e["id"] == exercise["id"]), None)
        if match:
            match["sets"].extend(exercise["sets"])
            match["notes"] = "\n".join(filter(None, [match["notes"], exercise["notes"]]))
        else:
            session["exercises"].append(exercise)
    data["workouts"].pop(other["id"], None)


def update_session(data, c, timeline, journal, prefs):
    session = timeline.sessions.get(c.workout)
    require(session)
    blocks = timeline.intervals(session)
    if c.action in ("finish", "discard"):
        if timeline.active() is session:
            journal.stop(session)
        else:
            require(c.action == "discard", "Already stopped.")
        if c.action == "discard":
            if c.delete_time:
                journal.delete_intervals(blocks)
            data.setdefault("discarded", []).extend(session["sources"])
            data["workouts"].pop(c.workout, None)
            return
        session["finished"] = True
    elif c.action == "relink":
        require(not blocks, "The workout is already linked.")
        if c.restore_type:
            journal.restore(session, c.task_type_id or next(iter(prefs.task_type_ids), None))
        else:
            block = timeline.blocks.get(c.attach)
            require(block and block.task_type_id in timeline.allowed, "Choose a linked activity.")
            ref = source(block)
            other = next((s for s in timeline.sessions.values() if ref in s["sources"]), None)
            if other:
                require(
                    not other["exercises"]
                    and len(other["sources"]) == 1
                    and len(timeline.intervals(other)) == 1,
                    "Choose a single activity without logged exercises.",
                )
                if other["name"] not in (session["name"], block.name):
                    other["notes"] = "\n".join(filter(None, [other["name"], other["notes"]]))
                merge_sessions(data, session, other)
            session["sources"] = [ref]
            session["original_types"] = {ref: block.task_type_id}
            data["discarded"] = [s for s in data.get("discarded", []) if s != ref]
    elif c.action == "merge":
        other = timeline.sessions.get(c.other)
        require(blocks and other and timeline.intervals(other), "Select two linked workouts.")
        merge_sessions(data, session, other)
    else:
        edit_exercises(session, c, LIBRARY | data["custom"], journal.at)
    session["updated"] = stamp(journal.at)
    data["workouts"][session["id"]] = session


def edit_exercises(w, c, library, at):
    items = w["exercises"]
    exercise = next((e for e in items if e["id"] == c.exercise), None)
    if c.action == "update":
        if c.exercise:
            require(exercise)
        if c.notes is not None:
            (exercise or w)["notes"] = c.notes
        if c.name:
            w["name"] = c.name
        if c.partial is not None:
            w["partial"] = c.partial
    elif c.action == "add":
        ids = c.exercises or [c.exercise]
        existing = {e["id"] for e in items}
        require(
            len(ids) == len(set(ids)) and all(i in library and i not in existing for i in ids),
            "Select exercises that aren't already in the workout.",
        )
        items.extend(dict(id=i, notes=c.notes or "", sets=[]) for i in ids)
    elif c.action in ("move", "remove"):
        require(exercise)
        items.remove(exercise)
        if c.action == "move":
            require(c.position is not None)
            items.insert(c.position, exercise)
    else:
        if c.add_if_missing and not exercise:
            require(c.exercise in library, "Select an exercise from the library.")
            exercise = dict(id=c.exercise, notes="", sets=[])
            items.append(exercise)
        require(exercise)
        edit_sets(exercise["sets"], c, library[c.exercise]["mode"], at)


def edit_sets(sets, c, mode, at):
    old = next((s for s in sets if s["id"] == c.set_id), None)
    if c.action in ("delete", "edit"):
        require(old)
        if c.expected_set:
            require(
                RecordedSet.model_validate(old) == c.expected_set,
                "This set changed elsewhere. Review both versions.",
            )
    if c.action == "delete":
        sets.remove(old)
        return
    for entry in c.sets:
        entry.validate_mode(mode)
        value = entry.model_dump(mode="json")
        previous = None
        if c.action == "edit":
            require(not entry.id or str(entry.id) == old["id"], "Editing cannot replace a set ID.")
            value["id"] = old["id"]
            previous = old["completed"]
        else:
            value["id"] = str(entry.id or uuid4())
            require(not any(s["id"] == value["id"] for s in sets), "This set ID is already in use.")
        value["completed"] = (previous or stamp(at)) if entry.done else None
        if c.action == "edit":
            sets[sets.index(old)] = value
        else:
            sets.append(value)


def execute(db, c: Command, timezone, *, external=False, commit=True, confirmed_at=None):
    state = activity_service._lock(db)
    require(not (state.cutover or {}).get("paused"), "Activity updates are paused.")
    if (not enabled(state) and c.action != "configure") or (external and c.action == "configure"):
        raise Disabled()
    data = deepcopy(state.workouts or dict(revision=0, receipts={}, custom={}, workouts={}))
    key = str(c.operation_id)
    payload = c.model_dump(mode="json")
    if not c.add_if_missing:
        payload.pop("add_if_missing")
    if c.settings:
        payload["settings"] = c.settings.model_dump(mode="json", exclude_unset=True)
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    if key in data["receipts"]:
        require(data["receipts"][key] == digest, "Operation ID reused with different content.")
        return snapshot(db, timezone, external=external)
    require(c.revision <= data["revision"], "Refresh the workout before retrying.")
    if data["revision"] != c.revision:
        require(
            (c.action == "log" and not c.add_if_missing)
            or (c.action in ("edit", "delete") and c.expected_set),
            "Workout changed. Refresh and review before retrying.",
        )
    now = datetime.now(UTC)
    at = instant(c.at) if c.at else (confirmed_at or now)
    require(at <= now + timedelta(seconds=5), "Check your device clock.")
    if c.action == "configure":
        configure(db, data, c.settings)
    elif c.action == "create":
        require(c.custom)
        data["custom"][key] = c.custom.model_dump()
    else:
        prefs = preferences(db, data)
        allowed = matching_types(task_type_service.list_task_types(db), prefs.task_type_ids)
        timeline = Timeline(db, allowed, data)
        journal = Journal(
            db, state, state.reporting_timezone or timezone, c, timeline, at, confirmed_at=confirmed_at
        )
        if c.action in ("start", "historical"):
            start_session(data, c, key, timeline, journal, prefs)
        else:
            update_session(data, c, timeline, journal, prefs)
    data["revision"] += 1
    data["receipts"][key] = digest
    state.workouts = data
    db.flush()
    if c.action == "finish" and prefs.habit_id:
        credit_habit(db, state, source(timeline.current), state.reporting_timezone or timezone)
    result = snapshot(db, timezone, external=external)
    if commit:
        db.commit()
    return result


def credit_habit(db, state, ref, timezone):
    """Award a configured Habit only on a live stop, in the same transaction."""
    from app.services.recurrence import habits

    if not enabled(state):
        return
    data = deepcopy(state.workouts)
    prefs = preferences(db, data)
    template = db.get(RecurringTemplate, prefs.habit_id)
    if not template or not template.track_as_habit:
        return
    allowed = matching_types(task_type_service.list_task_types(db), prefs.task_type_ids)
    timeline = Timeline(db, allowed, data)
    session = next((w for w in timeline.sessions.values() if ref in w["sources"]), None)
    if not session or session.get("credited"):
        return
    record = timeline.project(session, datetime.now(UTC))
    if record["status"] != "finished" or record["duration_seconds"] < prefs.habit_minutes * 60:
        return
    if not prefs.habit_time_only and not any(s["done"] for e in session["exercises"] for s in e["sets"]):
        return
    ended = instant(record["end"])
    settings = get_settings().model_copy(update={"app_timezone": timezone})
    try:
        with db.begin_nested():
            habits.tick(
                db,
                prefs.habit_id,
                ended.astimezone(ZoneInfo(timezone)).date(),
                settings,
                now=ended,
                commit=False,
            )
    except ValueError:
        # Paused, archived and unscheduled occurrences cannot accept credit.
        return
    session["credited"] = True
    data["workouts"][session["id"]] = session
    state.workouts = data
    db.flush()


def export_csv(result):
    out = io.StringIO()
    writer = csv.writer(out)
    fields = (
        "id",
        "weight",
        "unit",
        "reps",
        "left_reps",
        "right_reps",
        "seconds",
        "kind",
        "done",
        "completed",
        "notes",
    )
    writer.writerow(
        [
            "workout_id",
            "name",
            "start",
            "end",
            "duration_seconds",
            "partial",
            "workout_notes",
            "exercise_id",
            "exercise",
            "mode",
            "exercise_notes",
            "set_number",
            *fields,
        ]
    )
    for w in result["workouts"].values():
        for e in w["exercises"] or [{}]:
            definition = result["library"].get(e.get("id"), {})
            for i, s in enumerate(e.get("sets") or [{}], 1):
                row = [w[k] for k in ("id", "name", "start", "end", "duration_seconds", "partial", "notes")]
                row.extend(
                    [
                        e.get("id"),
                        definition.get("name"),
                        definition.get("mode"),
                        e.get("notes"),
                        i if s else None,
                    ]
                )
                row.extend(s.get(f) for f in fields)
                writer.writerow(
                    "'" + x if isinstance(x, str) and x.lstrip().startswith(("=", "+", "-", "@")) else x
                    for x in row
                )
    return out.getvalue()
