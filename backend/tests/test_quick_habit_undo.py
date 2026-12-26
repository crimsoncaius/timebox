"""Exercise the saved Quick Habit command and Undo through fresh API reads."""
import datetime as dt
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_engine
from app.models.assistant import AssistantAttempt
from app.models.assistant_domain import AssistantDomainProposal
from app.models.battle_plan import RecurringPlannedBlockRealization, Task, TaskCompletionOperation
from app.services import quick_tracking as quick
from app.services.assistant_habit_decisions import HabitTickDecision
from tests.test_activity_api import command
from tests.test_change_history import history
from tests.test_completion_api import (  # noqa: F401 - fixture
    _planned_block,
    _task,
    _task_type,
    actual_instants,
)
from tests.test_habits import TODAY, create, occurrence_for, row, week

QUICK = "/assistant/quick-tracking"
TOMORROW = TODAY + dt.timedelta(days=1)


@pytest.fixture
def save(client, monkeypatch):
    # Only script interpretation. Use real admission, proposals, recurrence and journal writes.
    async def interpret(*args):
        return quick.language.Decision(action=None), {}, {"choice": "habit_quick", "habit_decision": decision}

    monkeypatch.setattr(quick.quick_tracking_fast, "interpret", interpret)
    decision = None

    def submit(key, action="tick", *, item=None, source="tile", expected="recorded"):
        nonlocal decision
        decision = HabitTickDecision(status="propose", template_id=key, item_id=item, date=TODAY.isoformat(),
                                     action=action, count=1, label="Practice")
        body = {"request_id": str(uuid4()), "attempt_id": str(uuid4()), "device_id": str(uuid4()),
                "reference_at": quick.utc_now().isoformat(), "message": f"{action} Practice", "source": source,
                "ambient_v1": True, "allow_assistant": True, "quick_habits_v1": True}
        result = client.post(QUICK, json=body)
        assert result.status_code == 200, result.text
        receipt = result.json()["habit_result"]
        assert receipt["status"] == expected, result.text
        assert receipt["undo_available"] == (expected == "recorded")
        assert client.post(QUICK, json=body).json() == result.json()
        return f"{QUICK}/{body['request_id']}/undo"

    return submit


def routine(client, *, frequency="daily", quota=None, **options):
    key = create(client, title="Practice", start_date=TODAY.isoformat(), weekdays=[], frequency=frequency,
                 mode="quota" if quota else "scheduled", quota_count=quota, **options)
    with Session(get_engine()) as db:
        return key, occurrence_for(db, key, TODAY).task_id


def task(client, task_id):
    result = client.get(f"/tasks/{task_id}")
    assert result.status_code == 200, result.text
    return result.json()


def complete(client, task_id):
    result = client.post(f"/tasks/{task_id}/complete")
    assert result.status_code == 200, result.text
    return result.json()["task"]


def start(client, task_id, task_type):
    snapshot = client.get("/activity").json()
    result = client.post("/activity/commands", json=command(
        snapshot, "start", task_id=task_id, task_type_id=task_type["id"], selection_snapshot=True,
    ))
    assert result.status_code == 200, result.text
    assert result.json()["current"]["task_id"] == task_id
    return result.json()["current"]


def plans(client, day=TOMORROW):
    return client.get(f"/days/{day}").json()["planned_blocks"]


@pytest.mark.parametrize("frequency", ["daily", "weekly", "monthly"])
@pytest.mark.parametrize("action", ["tick", "untick"])
def test_quota_undo_preserves_each_session_and_unrelated_recording(client, save, monkeypatch, frequency, action):
    monkeypatch.setattr(get_settings(), "activity_tracking_dev", True)
    kind = _task_type(client)
    key, tracker = routine(client, quota=3, frequency=frequency, task_type_id=kind["id"])
    first, second, third = [t["id"] for t in task(client, tracker)["session_tasks"]]
    original = complete(client, third)
    other = first if action == "untick" else second
    _planned_block(client, TODAY, task(client, other), kind, start=1380)
    planned = plans(client, TODAY)
    running = start(client, other, kind)
    undo = save(key, action)
    expected = [first, third] if action == "tick" else []
    assert [t["id"] for t in task(client, tracker)["session_tasks"] if t["completed_at"]] == expected
    assert client.patch(f"/recurring-templates/{key}", json={"end_date": (TODAY + dt.timedelta(days=45)).isoformat()}).is_success

    reply = client.post(undo)
    assert reply.status_code == 200, reply.text
    assert client.post(undo).json() == reply.json()
    restored = task(client, tracker)
    assert restored["quota_completed"] == 1
    assert [(t["id"], t["completed_at"]) for t in restored["session_tasks"]] == [
        (first, None), (second, None), (third, original["completed_at"]),
    ]
    assert plans(client, TODAY) == planned
    assert client.get("/activity").json()["current"] == running
    assert [c["id"] for c in client.get(f"/recurring-templates/{key}/calendar").json()["completed"]] == [third]


@pytest.mark.parametrize("quota", [None, 3])
def test_tick_restores_completion_snapshot_and_keeps_it_private(client, save, actual_instants, monkeypatch, quota):
    monkeypatch.setattr(quick, "utc_now", lambda: dt.datetime.combine(TODAY, dt.time(8), tzinfo=dt.UTC))
    kind = _task_type(client)
    key, root = routine(client, task_type_id=kind["id"], quota=quota)
    target = task(client, root)["session_tasks"][0]["id"] if quota else root
    fields = {"status": "in_progress", "is_blocked": True, "blocking_reason": "Awaiting vendor quote",
              "reminder_at": "2099-01-05T11:00:00Z", "ready_to_plan": True}
    patched = client.patch(f"/tasks/{target}", json=fields)
    assert patched.is_success, patched.text
    plan = _planned_block(client, TODAY, patched.json(), kind, name="Reserved practice")
    actual_instants.append(dt.datetime.combine(TODAY, dt.time(10), tzinfo=dt.UTC))
    recorded = client.post(f"/planned-blocks/{plan['id']}/record-actual-as-planned")
    assert recorded.status_code == 201, recorded.text
    actual = f"/actual-blocks/{recorded.json()['actual_block']['id']}"
    assert client.patch(f"/tasks/{target}", json={"ready_to_plan": True}).is_success
    planned = plans(client, TODAY)
    before = task(client, target)
    assert before["ready_to_plan"]
    undo = save(key, source="app")
    assert task(client, target)["status"] == "completed"
    assert plans(client, TODAY) == []
    assert client.get(actual).json()["planned_block_id"] is None
    with Session(get_engine()) as db:
        operation = db.scalars(select(TaskCompletionOperation)).one()
        proposal = db.scalars(select(AssistantDomainProposal)).one()
        public = client.get(f"/assistant/domain-proposals/{proposal.id}")
        assert public.status_code == 200, public.text
        assert operation.token not in public.text and fields["blocking_reason"] not in public.text

    result = client.post(undo)
    assert result.status_code == 200, result.text
    restored = task(client, target)
    assert {k: restored[k] for k in fields} == {k: before[k] for k in fields}
    assert plans(client, TODAY) == planned
    assert client.get(actual).json()["planned_block_id"] == plan["id"]
    with Session(get_engine()) as db:
        assert db.scalars(select(TaskCompletionOperation)).one().undone_at is not None


@pytest.mark.parametrize("quota", [None, 3])
@pytest.mark.parametrize("edit", ["block", "plan", "start", "plan_and_start", "complete_and_reopen"])
def test_untick_undo_rejects_later_work_even_if_cell_is_still_open(client, save, monkeypatch, quota, edit):
    monkeypatch.setattr(get_settings(), "activity_tracking_dev", True)
    kind = _task_type(client)
    key, root = routine(client, task_type_id=kind["id"], quota=quota)
    target = task(client, root)["session_tasks"][-1]["id"] if quota else root
    complete(client, target)
    undo = save(key, "untick")
    if edit == "block":
        assert client.patch(f"/tasks/{target}", json={"is_blocked": True, "blocking_reason": "New reason"}).is_success
    if edit == "complete_and_reopen":
        complete(client, target)
        assert client.post(f"/tasks/{target}/reopen").is_success
    if "plan" in edit:
        _planned_block(client, TODAY, task(client, target), kind, start=1380)
    if "start" in edit:
        start(client, target, kind)
    before, planned, current = task(client, target), plans(client, TODAY), client.get("/activity").json()["current"]
    assert before["status"] == "open"
    for _ in range(2):
        assert client.post(undo).status_code == 409
    assert task(client, target) == before
    assert plans(client, TODAY) == planned
    assert client.get("/activity").json()["current"] == current


@pytest.mark.parametrize("quota", [None, 3])
def test_tick_undo_rejects_replacement_completion_with_same_cell(client, save, quota):
    key, root = routine(client, quota=quota)
    target = task(client, root)["session_tasks"][0]["id"] if quota else root
    undo = save(key)
    assert client.delete(f"/habits/{key}/days/{TODAY}").is_success
    replacement = complete(client, target)
    assert client.patch(f"/recurring-templates/{key}", json={"title": "Renamed"}).is_success
    assert client.post(undo).status_code == 409
    assert task(client, target)["completed_at"] == replacement["completed_at"]


def test_quota_undo_rejects_added_session(client, save):
    key, tracker = routine(client, quota=3)
    undo = save(key)
    assert client.post(f"/habits/{key}/days/{TODAY}").is_success
    before = task(client, tracker)
    assert client.post(undo).status_code == 409
    assert task(client, tracker) == before


def test_extra_session_is_restored_by_identity_then_new_extra_is_removed(client, save):
    key, tracker = routine(client, quota=1)
    for _ in range(2):
        assert client.post(f"/habits/{key}/days/{TODAY}").is_success
    original = task(client, tracker)["session_tasks"]
    undo = save(key, "untick")
    assert task(client, tracker)["quota_completed"] == 1
    assert client.post(undo).is_success
    assert [(s["id"], s["completed_at"]) for s in task(client, tracker)["session_tasks"]] == [
        (s["id"], s["completed_at"]) for s in original
    ]
    undo = save(key)
    assert task(client, tracker)["quota_completed"] == 3
    assert client.post(undo).is_success
    assert [s["id"] for s in task(client, tracker)["session_tasks"]] == [s["id"] for s in original]


def test_undo_cannot_resurrect_an_extra_after_its_session_number_was_reused(client, save):
    key, tracker = routine(client, quota=1)
    day = f"/habits/{key}/days/{TODAY}"
    first = task(client, tracker)["session_tasks"][0]
    complete(client, first["id"])
    assert client.post(day).is_success
    undo = save(key, "untick")
    assert client.post(day).is_success  # A new extra Session 2.
    assert client.post(f"/tasks/{first['id']}/reopen").is_success
    before = task(client, tracker)
    assert before["quota_completed"] == 1  # Same total as immediately after Quick.
    assert client.post(undo).status_code == 409
    assert task(client, tracker) == before


def test_untick_undo_restores_original_completion_metadata_and_ready_state(client, save):
    key, target = routine(client, preplanning_mode="ready_to_plan")
    complete(client, target)
    with Session(get_engine()) as db:
        saved = db.get(Task, target)
        saved.completion_precision = "date"
        saved.completion_local_date = TODAY
        saved.completion_timezone = "UTC"
        db.commit()
    original = task(client, target)
    undo = save(key, "untick")
    assert task(client, target)["ready_to_plan"]
    assert client.post(undo).is_success
    restored = task(client, target)
    for field in ("status", "completed_at", "completion_precision", "completion_local_date",
                  "completion_timezone", "ready_to_plan"):
        assert restored[field] == original[field]
    assert row(week(client, TODAY), key)["days"][TODAY.weekday()]["state"] == "met"
    with Session(get_engine()) as db:
        assert len(db.scalars(select(TaskCompletionOperation)).all()) == 1


def test_undo_keeps_stopped_tracking_ended_and_explains_on_retry(client, save, monkeypatch):
    monkeypatch.setattr(get_settings(), "activity_tracking_dev", True)
    kind = _task_type(client)
    key, target = routine(client, task_type_id=kind["id"])
    running = start(client, target, kind)
    undo = save(key)
    ended = client.get("/activity").json()["records"]
    assert ended[0]["id"] == running["id"] and ended[0]["end_at"]
    result = client.post(undo)
    assert result.is_success and "stopped" in result.json()["message"].lower()
    assert client.post(undo).json() == result.json()
    after = client.get("/activity").json()
    assert after["current"] is None
    assert after["records"] == [{**ended[0], "task": {**ended[0]["task"], "status": "open"}}]
    assert task(client, target)["status"] == "open"


def test_restore_conflict_keeps_later_plan_and_original_completion_intact(client, save):
    kind = _task_type(client)
    key, target = routine(client, task_type_id=kind["id"])
    _planned_block(client, TOMORROW, task(client, target), kind)
    undo = save(key)
    completed = task(client, target)
    _planned_block(client, TOMORROW, _task(client, "New work"), kind)
    reserved = plans(client)
    assert client.post(undo).status_code == 409
    assert plans(client) == reserved
    assert task(client, target) == completed
    with Session(get_engine()) as db:
        assert db.scalars(select(TaskCompletionOperation)).one().undone_at is None
        assert db.scalars(select(AssistantDomainProposal)).one().status == "applied"


@pytest.mark.parametrize("edit", [False, True])
def test_generated_plan_link_is_restored_and_only_the_reopen_plan_can_be_removed(client, save, monkeypatch, edit):
    now = dt.datetime.combine(TODAY, dt.time(8), tzinfo=dt.UTC)
    monkeypatch.setattr(quick, "utc_now", lambda: now)
    key, target = routine(client, cycle_limit=1, preplanning_mode="planned_time",
                          preplanning_schedule={"slots": [{"start_minute": 600, "end_minute": 630}]})
    original = plans(client, TODAY)
    undo = save(key)
    assert plans(client, TODAY) == []
    assert client.post(undo).is_success
    assert plans(client, TODAY) == original
    with Session(get_engine()) as db:
        assert db.scalars(select(RecurringPlannedBlockRealization)).one().planned_block_id == original[0]["id"]

    save(key)
    before = task(client, target)
    undo = save(key, "untick")
    generated, = plans(client, TODAY)
    if edit:
        assert client.patch(f"/days/{TODAY}/blocks/{generated['id']}", json={"note": "New note"}).is_success
        assert client.post(undo).status_code == 409
        assert task(client, target)["status"] == "open"
        assert plans(client, TODAY)[0]["note"] == "New note"
    else:
        assert client.post(undo).is_success
        assert task(client, target)["completed_at"] == before["completed_at"]
        assert plans(client, TODAY) == []


def test_undo_cannot_restore_a_generated_plan_after_its_slot_was_removed(client, save, monkeypatch):
    monkeypatch.setattr(quick, "utc_now", lambda: dt.datetime.combine(TODAY, dt.time(8), tzinfo=dt.UTC))
    key, target = routine(client, cycle_limit=1, preplanning_mode="planned_time",
                          preplanning_schedule={"slots": [{"start_minute": 600, "end_minute": 630}]})
    undo = save(key)
    assert client.patch(f"/recurring-templates/{key}", json={"preplanning_mode": "none"}).is_success
    assert client.post(undo).status_code == 409
    assert task(client, target)["status"] == "completed"
    assert plans(client, TODAY) == []


@pytest.mark.parametrize("action", ["tick", "untick"])
def test_checklist_undo_guards_the_exact_subtask_even_on_completed_parent(client, save, action):
    key, parent = routine(client, checklist_titles=["Stretch", "Read"])
    item = client.get(f"/recurring-templates/{key}").json()["checklist_items"][0]["id"]
    path = f"/habits/{key}/items/{item}/days/{TODAY}"
    completed = complete(client, parent)
    if action == "untick":
        assert client.post(path).is_success
    undo = save(key, action, item=item)
    assert client.post(undo).is_success
    restored = task(client, parent)
    assert restored["completed_at"] == completed["completed_at"]
    assert [s["checked"] for s in restored["subtasks"]] == [action == "untick", False]

    undo = save(key, action, item=item)
    for method in (["DELETE", "POST"] if action == "tick" else ["POST", "DELETE"]):
        assert client.request(method, path).is_success
    before = task(client, parent)
    assert client.post(undo).status_code == 409
    assert task(client, parent) == before


@pytest.mark.parametrize("stale", ["old_receipt", "day", "untracked", "zone"])
def test_undo_requires_a_current_recordable_habit_and_private_inverse(client, save, monkeypatch, stale):
    key, target = routine(client)
    undo = save(key)
    if stale == "old_receipt":
        with Session(get_engine()) as db:
            proposal = db.scalars(select(AssistantDomainProposal)).one()
            proposal.guards = {k: v for k, v in proposal.guards.items() if k != "undo"}
            db.commit()
    elif stale == "day":
        monkeypatch.setattr(quick, "utc_now", lambda: dt.datetime.combine(TOMORROW, dt.time(), tzinfo=dt.UTC))
    elif stale == "zone":
        monkeypatch.setattr(get_settings(), "app_timezone", "Etc/UTC")
    else:
        assert client.patch(f"/recurring-templates/{key}", json={"track_as_habit": False}).is_success
    before = task(client, target)
    conflict = client.post(undo)
    assert conflict.status_code == 409 and "Habits" in conflict.json()["detail"]
    if stale == "day":
        assert "earlier day" in conflict.json()["detail"]
    assert task(client, target) == before


def test_failed_save_after_completion_does_not_commit_part_of_a_noop(client, save, monkeypatch):
    key, target = routine(client)
    before = task(client, target)
    apply = quick.domain.apply_habit_ticks

    def fail_after_write(*args, **kwargs):
        apply(*args, **kwargs)
        raise ValueError("Could not verify the change.")

    monkeypatch.setattr(quick.domain, "apply_habit_ticks", fail_after_write)
    undo = save(key, expected="noop")
    assert client.post(undo).status_code == 404
    assert task(client, target) == before
    assert history(client, source="assistant") == []
    with Session(get_engine()) as db:
        assert db.scalar(select(TaskCompletionOperation)) is None


@pytest.mark.parametrize("source", ["tile", "app"])
def test_undo_rollback_and_retry_do_not_consume_the_token_or_duplicate_history(client, save, monkeypatch, source):
    key, target = routine(client)
    undo = save(key, source=source)
    run_id = undo.split("/")[-2]
    with Session(get_engine()) as db:
        command = db.scalar(select(AssistantAttempt).where(AssistantAttempt.run_id == run_id)).context_inputs
    original = task(client, target)
    reverse = quick.quick_habit_undo.undo

    def fail_after_write(*args):
        reverse(*args)
        raise ValueError("Could not finish Undo.")

    with monkeypatch.context() as failure:
        failure.setattr(quick.quick_habit_undo, "undo", fail_after_write)
        assert client.post(undo).status_code == 409
    assert task(client, target) == original
    assert len(history(client, source="assistant")) == 1
    result = client.post(undo)
    assert result.is_success and task(client, target)["status"] == "open"
    assert client.post(QUICK, json=command["request"]).json() == command["result"]
    assert client.post(QUICK, json={**command["request"], "message": "untick Practice"}).status_code == 409
    assert task(client, target)["status"] == "open"
    replacement = complete(client, target)
    assert client.post(undo).json() == result.json()
    assert task(client, target)["completed_at"] == replacement["completed_at"]
    assert len(history(client, source="assistant")) == 2
    receipt = client.get(f"/assistant/tracking-results/{run_id}").json()
    assert receipt["status"] == "undone" and receipt["undo_available"] is False


@pytest.mark.skipif(get_engine().dialect.name != "postgresql", reason="Concurrent PostgreSQL writers")
def test_duplicate_post_and_undo_converge_on_one_commit_each(client, save, monkeypatch):
    key, tracker = routine(client, quota=3)
    post = client.post

    def race(path, **kwargs):
        barrier = Barrier(2, timeout=10)

        def submit():
            barrier.wait()
            return post(path, **kwargs)

        with ThreadPoolExecutor(max_workers=2) as pool:
            calls = [pool.submit(submit) for _ in range(2)]
            first, second = [call.result() for call in calls]
        assert first.status_code == second.status_code == 200
        assert first.json() == second.json()
        return first

    monkeypatch.setattr(client, "post", race)
    undo = save(key)
    assert task(client, tracker)["quota_completed"] == 1
    assert client.post(undo).json()["status"] == "undone"
    assert task(client, tracker)["quota_completed"] == 0
    assert len(history(client, source="assistant")) == 2
