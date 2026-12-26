"""A delayed workout keeps its identity when a linked Task Type merges."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from tests.test_activity_type_merge import consolidate
from tests.test_actual_blocks_api import _planned_block
from tests.test_task_type_merge import category
from tests.test_task_types_api import delete_type
from tests.test_workout_plugin import URL, change, configure, planner, read, track  # noqa: F401


def test_delayed_start_and_dependent_sets_replay_once_after_merge(planner):
    gym = category(planner, "gym")
    strength = category(planner, "strength")
    other = category(planner, "cardio")
    before = configure(planner, enabled=True, task_type_ids=[other, gym])
    start = datetime.now(UTC) - timedelta(hours=1)
    workout = str(uuid4())
    queued = dict(
        action="start",
        operation_id=workout,
        revision=before["revision"],
        task_type_id=gym,
        at=start.isoformat(),
        expected_current=None,
    )
    consolidate(planner, gym, strength)
    assert read(planner)["settings"]["task_type_ids"] == [other, strength]
    saved = planner.post(URL, json=queued).raise_for_status().json()
    assert saved["revision"] == before["revision"] + 1
    change(
        planner, "add", workout=workout, exercises=["bench"], at=(start + timedelta(minutes=1)).isoformat()
    )
    expected = []
    for minute, reps in [(5, 8), (8, 7)]:
        at = (start + timedelta(minutes=minute)).isoformat()
        entry = dict(id=str(uuid4()), weight=45, reps=reps)
        change(planner, "log", workout=workout, exercise="bench", sets=[entry], at=at)
        expected.append((entry["id"], "45", reps, at))

    # The receipt still identifies the original command, even after later writes.
    replay = planner.post(URL, json=queued).raise_for_status().json()
    assert replay["revision"] == before["revision"] + 4
    assert replay["current"] == saved["current"]
    changed = planner.post(URL, json=queued | {"task_type_id": strength})
    assert changed.status_code == 409 and "Operation ID reused" in changed.json()["detail"]
    result = read(planner)
    assert list(result["workouts"]) == [workout]
    session = result["workouts"][workout]
    assert session["status"] == "active" and session["task_type_id"] == strength
    assert session["start"] == queued["at"]
    (bench,) = session["exercises"]
    assert bench["id"] == "bench"
    assert [(s["id"], s["weight"], s["reps"], s["completed"]) for s in bench["sets"]] == expected
    (block,) = planner.get("/activity").raise_for_status().json()["records"]
    assert block["id"] == session["activity"] == result["current"]
    assert block["task_type_id"] == strength and datetime.fromisoformat(block["start_at"]) == start


def test_historical_workout_follows_a_merged_child_through_two_merges(planner):
    gym = category(planner, "gym")
    bench = category(planner, "gym/bench")
    strength = category(planner, "strength")
    category(planner, "strength/bench")
    training = category(planner, "training")
    survivor = category(planner, "training/bench")
    configure(planner, enabled=True, task_type_ids=[gym])
    consolidate(planner, gym, strength)
    consolidate(planner, strength, training)
    start, end = "2025-11-10T09:00:00+00:00", "2025-11-10T10:00:00+00:00"
    saved = change(
        planner,
        "historical",
        task_type_id=bench,
        start=start,
        end=end,
        exercise="bench",
        sets=[dict(weight=45, reps=8)],
        at=end,
    )
    assert saved["current"] is None and saved["settings"]["task_type_ids"] == [training]
    (session,) = saved["workouts"].values()
    assert (session["task_type_id"], session["start"], session["end"]) == (survivor, start, end)
    assert session["exercises"][0]["sets"][0]["completed"] == end


def test_planned_workout_keeps_the_planned_block_and_task_after_merge(planner):
    gym = category(planner, "gym")
    strength = category(planner, "strength")
    configure(planner, enabled=True, task_type_ids=[gym])
    task = planner.post("/tasks", json={"title": "Lift", "task_type_id": gym}).raise_for_status().json()
    plan = _planned_block(planner, gym, task_id=task["id"])
    other = _planned_block(planner, category(planner, "commute"), start_minute=630, end_minute=660)
    consolidate(planner, gym, strength)
    wrong_plan = dict(
        action="start",
        operation_id=str(uuid4()),
        revision=read(planner)["revision"],
        task_type_id=gym,
        planned_block_id=other["id"],
    )
    rejected = planner.post(URL, json=wrong_plan)
    assert rejected.status_code == 409 and "matching workout plan" in rejected.json()["detail"]
    change(planner, "start", task_type_id=gym, planned_block_id=plan["id"], at="2026-08-30T09:05Z")
    block = planner.get("/activity").raise_for_status().json()["current"]
    assert (block["task_type_id"], block["planned_block_id"], block["task_id"]) == (
        strength,
        plan["id"],
        task["id"],
    )


def test_delayed_workout_still_requires_a_linked_type_and_current_revision(planner):
    gym = category(planner, "gym")
    child = category(planner, "gym/studio")
    unrelated = category(planner, "commute")
    before = configure(planner, enabled=True, task_type_ids=[gym])
    queued = dict(action="start", operation_id=str(uuid4()), revision=before["revision"], task_type_id=child)
    consolidate(planner, child, unrelated)
    rejected = planner.post(URL, json=queued)
    assert rejected.status_code == 409 and "linked workout Task Type" in rejected.json()["detail"]
    assert read(planner)["revision"] == before["revision"]
    updated = configure(planner, task_type_ids=[gym, unrelated])
    stale = planner.post(URL, json=queued)
    assert stale.status_code == 409 and "Workout changed" in stale.json()["detail"]
    assert read(planner)["workouts"] == {}
    assert planner.get("/activity").raise_for_status().json()["records"] == []
    retried = planner.post(URL, json=queued | {"revision": updated["revision"]}).raise_for_status().json()
    assert retried["workouts"][queued["operation_id"]]["task_type_id"] == unrelated


def test_deleted_survivor_does_not_redirect_a_workout_to_the_default(planner):
    gym = category(planner, "gym")
    strength = category(planner, "strength")
    other = category(planner, "cardio")
    before = configure(planner, enabled=True, task_type_ids=[other, gym])
    consolidate(planner, gym, strength)
    delete_type(planner, strength).raise_for_status()
    assert read(planner)["settings"]["task_type_ids"] == [other]
    queued = dict(action="start", operation_id=str(uuid4()), revision=before["revision"], task_type_id=gym)
    rejected = planner.post(URL, json=queued)
    assert rejected.status_code == 409 and "linked workout Task Type" in rejected.json()["detail"]
    assert read(planner)["current"] is None


def test_retry_after_merge_cannot_overwrite_intervening_activity(planner):
    gym = category(planner, "gym")
    before = configure(planner, enabled=True, task_type_ids=[gym])
    start = dict(
        action="start",
        operation_id=str(uuid4()),
        revision=before["revision"],
        task_type_id=gym,
        at=(datetime.now(UTC) - timedelta(minutes=10)).isoformat(),
    )
    consolidate(planner, gym, category(planner, "strength"))
    current = track(planner, "start", name="Call")["current"]
    rejected = planner.post(URL, json=start)
    assert rejected.status_code == 409 and "current activity changed" in rejected.json()["detail"]
    retry = planner.post(URL, json=start | {"expected_current": current["id"]})
    assert retry.status_code == 409 and "Activity time changed" in retry.json()["detail"]
    assert planner.get("/activity").raise_for_status().json()["records"] == [current]
    assert read(planner)["revision"] == before["revision"]


def test_restoring_a_detached_workout_resolves_the_queued_fallback(planner):
    gym = category(planner, "gym")
    strength = category(planner, "strength")
    old = category(planner, "studio")
    configure(planner, enabled=True, task_type_ids=[old, gym])
    saved = change(planner, "historical", start="2025-11-10T09:00Z", end="2025-11-10T10:00Z")
    (workout,) = saved["workouts"].values()
    detached = configure(planner, task_type_ids=[gym])
    assert detached["workouts"][workout["id"]]["status"] == "detached"
    consolidate(planner, gym, strength)
    restored = change(planner, "relink", workout=workout["id"], restore_type=True, task_type_id=gym)
    session = restored["workouts"][workout["id"]]
    assert session["task_type_id"] == strength and session["intervals"] == workout["intervals"]
