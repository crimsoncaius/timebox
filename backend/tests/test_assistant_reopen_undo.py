"""Undo of an Assistant reopen must respect work saved outside the Task row."""

import datetime as dt
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import uuid4

import pytest
from sqlalchemy import event

from app.core.time import utc_now
from app.db.scoped_admission import Admitted
from app.db.session import get_engine
from app.models.time_block import TimeBlock
from tests.test_activity_api import command
from tests.test_activity_api import tracking as tracking
from tests.test_assistant_task_operations import confirm, draft, patch
from tests.test_completion_api import _task
from tests.test_completion_tracking import assert_replay_agrees


def reopen(client, task_id, *other_changes):
    proposal = draft([*other_changes, {"op": "reopen_task", "target": {"id": task_id}}])
    response = client.post(f"/assistant/task-proposals/{proposal['proposal_id']}/confirm", json={
        "revision": 1, "operation_id": proposal["operation_id"], "submission_id": str(uuid4()),
    }).raise_for_status().json()
    assert response["undo_result"]["status"] == "available"
    return response["receipt"]


def undo(client, receipt, submission=None):
    return client.post(f"/assistant/task-operations/{receipt['operation_id']}/undo", json={
        "undo_operation_id": receipt["undo"]["undo_operation_id"], "submission_id": submission or str(uuid4()),
    })


def plan(client, task_id, day):
    return client.post(f"/days/{day}/blocks", json={
        "task_id": task_id, "start_minute": 540, "end_minute": 585, "note": "Private revisions",
    }).raise_for_status().json()["planned_blocks"]


def track(client, task_id):
    snapshot = client.get("/activity").raise_for_status().json()
    body = command(snapshot, "start", task_id=task_id, sequence=snapshot["cursor"] + 1)
    saved = client.post("/activity/commands", json=body).raise_for_status().json()
    assert saved["current"]["task_id"] == task_id
    return saved


def stop(client, saved):
    body = command(saved, "stop", sequence=saved["cursor"] + 1)
    stopped = client.post("/activity/commands", json=body).raise_for_status().json()
    assert stopped["current"] is None and stopped["records"][0]["end_at"]


@pytest.mark.parametrize("work", ["plan", "running", "both"])
def test_reopen_undo_conflict_keeps_new_work_and_receipt_on_retry(tracking, work):
    client = tracking
    target = _task(client)["id"]
    path = f"/tasks/{target}"
    client.post(path + "/complete").raise_for_status()
    receipt = reopen(client, target)
    reopened = client.get(path).json()
    tomorrow = utc_now().date() + dt.timedelta(days=1)
    planned = plan(client, target, tomorrow) if work != "running" else []
    activity = track(client, target) if work != "plan" else client.get("/activity").json()
    saved = client.get(path).json()
    assert saved["version"] == reopened["version"] and saved["completion_generation"] == 1
    assert saved["status"] == "open" and saved["completed_at"] is None
    assert saved["planned_dates"] == ([tomorrow.isoformat()] if planned else [])
    history = client.get("/change-history").json()["items"]

    submission = str(uuid4())
    for attempt in (submission, submission, str(uuid4())):
        response = undo(client, receipt, attempt)
        assert response.status_code == 409, response.text
        result = response.json()
        assert result["receipt"] is None and result["submission"]["state"] == "rejected"
        assert result["submission"]["reason"] == "undo_conflict"
        assert "Private revisions" not in response.text
    undo_id = receipt["undo"]["undo_operation_id"]
    original, rejected = client.post("/assistant/task-operations/status", json={"operations": [
        {"operation_id": receipt["operation_id"]}, {"operation_id": undo_id, "submission_id": submission},
    ]}).raise_for_status().json()["operations"]
    assert original["receipt"] == receipt
    assert original["undo_result"] == {"operation_id": undo_id, "status": "conflict", "receipt": None}
    assert rejected["submission"]["reason"] == "undo_conflict" and rejected["receipt"] is None
    assert client.get(path).json() == saved
    assert client.get(f"/days/{tomorrow}").json()["planned_blocks"] == planned
    assert client.get("/change-history").json()["items"] == history
    replayed = assert_replay_agrees(client) if activity["current"] else client.get("/activity").json()
    assert replayed["current"] == activity["current"] and replayed["cursor"] == activity["cursor"]


@pytest.mark.parametrize("work", ["none", "unrelated", "stopped", "stopped_by_completion"])
def test_reopen_undo_restores_original_completion_without_touching_recordings(tracking, work):
    client = tracking
    target = _task(client)["id"]
    path = f"/tasks/{target}"
    yesterday = utc_now().date() - dt.timedelta(days=1)
    plan(client, target, yesterday)
    if work == "stopped_by_completion":
        track(client, target)
    completed = client.post(path + "/complete").raise_for_status().json()["task"]
    receipt = reopen(client, target)
    if work == "unrelated":
        other = _task(client, "Another Task")["id"]
        plan(client, other, yesterday + dt.timedelta(days=2))
        track(client, other)
    elif work == "stopped":
        stop(client, track(client, target))
    before = client.get("/activity").json()
    if work == "stopped_by_completion":
        assert before["current"] is None and before["records"][0]["end_at"] == completed["completed_at"]
    result = undo(client, receipt).raise_for_status().json()["receipt"]
    assert undo(client, receipt).raise_for_status().json()["receipt"] == result
    restored = client.get(path).json()
    assert restored["status"] == "completed" and restored["completed_at"] == completed["completed_at"]
    assert restored["completion_generation"] == 1
    after = client.get("/activity").json()
    assert after["cursor"] == before["cursor"] and after["plans"] == before["plans"]
    assert after["current"] == before["current"]
    assert [(r["id"], r["end_at"]) for r in after["records"]] == [(r["id"], r["end_at"]) for r in before["records"]]


def test_undo_detects_a_past_plan_moved_after_completion_across_midnight(client):
    target = _task(client)["id"]
    yesterday = utc_now().date() - dt.timedelta(days=1)
    block, = plan(client, target, yesterday)
    client.post(f"/tasks/{target}/complete").raise_for_status()
    receipt = reopen(client, target)
    tomorrow = yesterday + dt.timedelta(days=2)
    following = tomorrow + dt.timedelta(days=1)
    client.patch(f"/days/{yesterday}/blocks/{block['id']}", json={
        "start_at": f"{tomorrow}T23:45:00Z", "end_at": f"{following}T00:15:00Z",
    }).raise_for_status()
    assert undo(client, receipt).status_code == 409
    assert client.get(f"/tasks/{target}").json()["status"] == "open"
    for day in (tomorrow, following):
        saved, = client.get(f"/days/{day}").json()["planned_blocks"]
        assert saved["id"] == block["id"] and saved["note"] == block["note"]


def test_new_link_rejects_the_whole_inverse_even_when_the_reopen_is_last(client):
    first, target = _task(client)["id"], _task(client)["id"]
    client.post(f"/tasks/{target}/complete").raise_for_status()
    receipt = reopen(client, target, patch(first, title="Keep this title"))
    plan(client, target, utc_now().date() + dt.timedelta(days=1))
    assert undo(client, receipt).status_code == 409
    assert client.get(f"/tasks/{first}").json()["title"] == "Keep this title"
    assert client.get(f"/tasks/{target}").json()["status"] == "open"


@pytest.mark.parametrize("stop_after_reopen", [False, True])
def test_undo_reopen_of_dated_completion_keeps_its_existing_links(tracking, stop_after_reopen):
    client = tracking
    target = _task(client)["id"]
    tomorrow = utc_now().date() + dt.timedelta(days=1)
    plan(client, target, tomorrow)
    running = track(client, target)
    earlier = draft([{"op": "complete_at", "target": {"id": target}, "when": {"kind": "day_offset", "days": -1}}])
    assert confirm(earlier)[0] == 200
    path = f"/tasks/{target}"
    original = client.get(path).json()
    receipt = reopen(client, target)
    if stop_after_reopen:
        stop(client, running)
    undo(client, receipt).raise_for_status()
    restored = client.get(path).json()
    for field in ("status", "completed_at", "completion_precision", "completion_local_date", "planned_dates"):
        assert restored[field] == original[field]
    current = client.get("/activity").json()["current"]
    assert current is None if stop_after_reopen else current["id"] == running["current"]["id"]


@pytest.mark.skipif(get_engine().dialect.name != "postgresql", reason="Concurrent PostgreSQL writers")
@pytest.mark.parametrize("work", ["plan", "running"])
def test_reopen_undo_rechecks_a_concurrent_save_under_writer_admission(tracking, monkeypatch, work):
    client = tracking
    target = _task(client)["id"]
    path = f"/tasks/{target}"
    client.post(path + "/complete").raise_for_status()
    receipt = reopen(client, target)
    tomorrow = utc_now().date() + dt.timedelta(days=1)
    inserted, claimed = Event(), Event()
    escalate = Admitted.escalate

    def pause_save(_mapper, _connection, block):
        if block.task_id == target:
            inserted.set()
            assert claimed.wait(5)

    def after_claim(admitted, timeout):
        claimed.set()
        return escalate(admitted, timeout)

    # The Block is still uncommitted when the Undo submission is claimed.
    monkeypatch.setattr(Admitted, "escalate", after_claim)
    event.listen(TimeBlock, "after_insert", pause_save)
    try:
        with ThreadPoolExecutor(1) as pool:
            writer = pool.submit(plan, client, target, tomorrow) if work == "plan" else pool.submit(track, client, target)
            assert inserted.wait(5)
            response = undo(client, receipt)
            saved = writer.result(timeout=5)
    finally:
        event.remove(TimeBlock, "after_insert", pause_save)
    assert response.status_code == 409 and response.json()["submission"]["reason"] == "undo_conflict"
    assert client.get(path).json()["status"] == "open"
    if work == "plan":
        assert client.get(f"/days/{tomorrow}").json()["planned_blocks"] == saved
    else:
        assert client.get("/activity").json()["current"] == saved["current"]
