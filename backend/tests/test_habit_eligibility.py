"""Only the currently tracked target of a Habit command can change a Task."""

import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_engine
from app.models.battle_plan import RecurringChecklistItem, RecurringTemplate, Task, TaskCompletionOperation
from app.models.day import Day
from app.services.recurrence import habits
from tests.test_activity_api import tracking as tracking
from tests.test_checklist_item_habits import items, patch, subtasks
from tests.test_completion_api import _task_type
from tests.test_habits import TODAY, create, day, occurrence_for, row, week
from tests.test_quick_habit_undo import TOMORROW, plans, routine, start, task


def assert_untracked(response):
    assert response.status_code == 409, response.text
    assert "Refresh Habits" in response.json()["detail"]


def test_obsolete_tick_and_retry_preserve_task_plan_and_recording(tracking):
    kind = _task_type(tracking)
    key, target = routine(tracking, task_type_id=kind["id"])
    path = f"/habits/{key}/days/{TODAY}"
    patch(tracking, key, track_as_habit=False)
    assert week(tracking, TODAY)["habits"] == []
    tracking.post(f"/days/{TOMORROW}/blocks", json={
        "lane": "planned", "task_id": target, "task_type_id": kind["id"],
        "start_minute": 720, "end_minute": 750, "note": "Bring the score",
    }).raise_for_status()
    planned = plans(tracking)
    assert planned[0]["note"] == "Bring the score"
    running = start(tracking, target, kind)
    before = task(tracking, target)
    history = tracking.get("/change-history").json()
    for _ in range(2):
        assert_untracked(tracking.post(path))
    assert task(tracking, target) == before
    assert plans(tracking) == planned
    assert tracking.get("/activity").json()["current"] == running
    assert tracking.get("/change-history").json() == history
    with Session(get_engine()) as db:
        assert db.scalar(select(TaskCompletionOperation)) is None


def test_untracked_heading_cannot_complete_but_its_tracked_item_can_change(client):
    key, root = routine(client, track_as_habit=False, checklist_titles=["Stretch"])
    item = items(client, key)["Stretch"]["id"]
    patch(client, key, habit_checklist_item_ids=[item])
    heading = row(week(client, TODAY), key)
    assert not heading["tracked"] and not any(cell["tickable"] for cell in heading["days"])
    assert heading["items"][0]["days"][TODAY.weekday()]["tickable"]
    assert_untracked(client.post(f"/habits/{key}/days/{TODAY}"))
    path = f"/habits/{key}/items/{item}/days/{TODAY}"
    assert client.post(path).is_success
    assert subtasks(key, TODAY)["Stretch"].checked
    assert client.delete(path).is_success
    assert not subtasks(key, TODAY)["Stretch"].checked
    assert task(client, root)["status"] == "open"


@pytest.mark.parametrize("checked", [False, True])
def test_item_opt_out_protects_the_check_on_a_completed_occurrence(client, checked):
    key, root = routine(client, checklist_titles=["Stretch", "Read"])
    checklist = items(client, key)
    path = f"/habits/{key}/items/{checklist['Stretch']['id']}/days/{TODAY}"
    if checked:
        assert client.post(path).is_success
    patch(client, key, habit_checklist_item_ids=[checklist["Read"]["id"]])
    assert client.post(f"/habits/{key}/days/{TODAY}").is_success
    before = task(client, root)
    assert before["completed_at"]
    assert_untracked(client.delete(path) if checked else client.post(path))
    assert task(client, root) == before
    assert subtasks(key, TODAY)["Stretch"].checked is checked
    assert client.post(f"/habits/{key}/items/{checklist['Read']['id']}/days/{TODAY}").is_success
    assert subtasks(key, TODAY)["Read"].checked
    assert task(client, root)["completed_at"] == before["completed_at"]


@pytest.mark.parametrize("quota", [False, True])
def test_opt_out_preserves_backdated_completions_and_extra_sessions(client, quota):
    key = create(client, mode="quota", weekdays=[], quota_count=1) if quota else create(client)
    path = f"/habits/{key}/days/{day(0)}"
    for _ in range(2 if quota else 1):
        assert client.post(path).is_success
    with Session(get_engine()) as db:
        target = occurrence_for(db, key, day(0)).task_id
    before = task(client, target)
    patch(client, key, track_as_habit=False)
    assert_untracked(client.delete(path))
    assert_untracked(client.post(path))
    assert task(client, target) == before
    assert client.post(f"/recurring-templates/{key}/end").is_success
    patch(client, key, track_as_habit=True)
    cell = row(week(client), key)["days"][0]
    if quota:
        assert cell["count"] == 2
    else:
        assert cell["state"] == "met"
    assert client.delete(path).is_success


def test_untracked_commands_are_rejected_before_recurrence_sync(client, monkeypatch):
    key, _ = routine(client, track_as_habit=False, checklist_titles=["Stretch"])
    item = items(client, key)["Stretch"]["id"]
    monkeypatch.setattr(habits, "synchronize", lambda *a, **kw: pytest.fail("Unexpected recurrence sync"))
    for suffix in ("", f"/items/{item}"):
        for method in (client.post, client.delete):
            assert_untracked(method(f"/habits/{key}{suffix}/days/{TODAY}"))


def test_a_cached_opt_in_cannot_authorize_a_later_service_call(client):
    key, root = routine(client, checklist_titles=["Stretch"])
    with Session(get_engine(), expire_on_commit=False) as db:
        cached = db.get(RecurringTemplate, key)
        item, = cached.checklist_items
        db.commit()
        patch(client, key, track_as_habit=False)
        assert cached.track_as_habit and item.track_as_habit
        with pytest.raises(ValueError, match="Refresh Habits"):
            habits.tick(db, key, TODAY, get_settings(), commit=False)
        with pytest.raises(ValueError, match="Refresh Habits"):
            habits.set_item_checked(db, key, item.id, TODAY, True, get_settings())
    assert task(client, root)["status"] == "open"
    assert not subtasks(key, TODAY)["Stretch"].checked


def test_failed_quota_tick_does_not_leave_an_extra_session_for_a_retry(client, monkeypatch):
    key, root = routine(client, quota=1)
    path = f"/habits/{key}/days/{TODAY}"
    assert client.post(path).is_success
    before = task(client, root)

    def reject(*args, **kwargs):
        raise ValueError("Could not complete the session")

    with monkeypatch.context() as failure:
        failure.setattr(habits.task_completion_service, "complete_task", reject)
        assert client.post(path).status_code == 422
    assert task(client, root) == before
    assert client.post(path).is_success
    assert task(client, root)["quota_completed"] == 2


@pytest.fixture
def postgres():
    engine = get_engine()
    if engine.dialect.name != "postgresql":
        pytest.skip("Requires concurrent PostgreSQL transactions")
    return engine


def wait_for_blocked_tick(writer, tick):
    waiting = text("""
        SELECT EXISTS (SELECT 1 FROM pg_locks WHERE NOT granted
                       AND pg_backend_pid() = ANY(pg_blocking_pids(pid)))
    """)
    deadline = time.monotonic() + 5
    while not writer.scalar(waiting):
        assert not tick.done() and time.monotonic() < deadline
        time.sleep(0.01)


@pytest.mark.parametrize("item", [False, True])
def test_tick_waits_for_pending_opt_out_and_rechecks(client, postgres, item):
    key, root = routine(client, checklist_titles=["Stretch"])
    target = items(client, key)["Stretch"]["id"] if item else key
    table = RecurringChecklistItem if item else RecurringTemplate
    suffix = f"/items/{target}" if item else ""
    before = task(client, root)
    with ThreadPoolExecutor(1) as pool:
        with postgres.begin() as writer:
            writer.execute(update(table).where(table.id == target).values(track_as_habit=False))
            tick = pool.submit(client.post, f"/habits/{key}{suffix}/days/{TODAY}")
            wait_for_blocked_tick(writer, tick)
        assert_untracked(tick.result(timeout=10))
    assert task(client, root) == before


def test_preplanned_tick_does_not_lock_the_day_ahead_of_the_task(client, postgres):
    key, root = routine(client, cycle_limit=1, preplanning_mode="planned_time",
                        preplanning_schedule={"slots": [{"start_minute": 600, "end_minute": 630}]})
    with ThreadPoolExecutor(1) as pool:
        with postgres.begin() as planner:
            planner.scalar(select(Task.id).where(Task.id == root).with_for_update())
            tick = pool.submit(client.post, f"/habits/{key}/days/{TODAY}")
            wait_for_blocked_tick(planner, tick)
            # A planner edit holding the Task must still be able to lock its Day.
            assert planner.scalar(select(Day.id).where(Day.date == TODAY).with_for_update(nowait=True))
        assert tick.result(timeout=10).is_success


@pytest.mark.parametrize("quota", [1, 3])
def test_two_concurrent_quota_edits_each_change_one_session(client, postgres, quota):
    key, root = routine(client, quota=quota)
    path = f"/habits/{key}/days/{TODAY}"
    baseline = 1 if quota == 1 else 0
    if baseline:
        client.post(path).raise_for_status()
    with ThreadPoolExecutor(2) as pool:
        for method, expected in [(client.post, baseline + 2), (client.delete, baseline)]:
            with postgres.begin() as writer:
                writer.scalar(select(RecurringTemplate.id).where(RecurringTemplate.id == key).with_for_update())
                requests = [pool.submit(method, path) for _ in range(2)]
                wait_for_blocked_tick(writer, requests[0])
            for request in requests:
                request.result(timeout=12).raise_for_status()
            saved = task(client, root)
            assert saved["quota_completed"] == expected
            assert sum(s["status"] == "completed" for s in saved["session_tasks"]) == expected
            if expected == 3:
                sessions = saved["session_tasks"]
                assert [s["session_index"] for s in sessions] == [1, 2, 3]
                assert len({s["title"] for s in sessions}) == 3
