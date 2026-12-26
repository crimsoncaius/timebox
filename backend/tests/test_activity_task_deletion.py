"""Deleting work must leave both recorded time and its replay usable."""

import datetime as dt
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy.orm import Session

from app.db.session import get_engine
from app.models.activity import ActivityState
from app.models.battle_plan import Task
from app.services import activity_cutover
from app.services.battle_plan import tasks
from tests.test_activity_reconciliation import at, correction, make, send, tracking  # noqa: F401
from tests.test_actual_blocks_api import _planned_block
from tests.test_completion_tracking import assert_replay_agrees
from tests.test_quick_tracking import execute, interpreted


def linked_task(client):
    project = client.post("/projects", json={"name": "Book"}).json()
    kind = client.post("/task-types", json={"name": "Writing"}).json()
    return client.post("/tasks", json={
        "title": "Draft", "task_type_id": kind["id"], "project_id": project["id"],
    }).json()


def replace_task(task):
    # Exercise reuse independently of the database's allocation policy.
    with Session(get_engine()) as db:
        db.add(Task(id=task["id"], title="Unrelated", task_type_id=task["task_type_id"]))
        db.commit()


def delete_task(client, task):
    url = f"/tasks/{task['id']}"
    assert client.delete(url).status_code == 200
    assert client.delete(f"{url}/permanent").status_code == 204


def old_deletion(task):
    # Reproduce an older journal where deletion cleared only the relational link.
    with Session(get_engine()) as db:
        db.delete(db.get(Task, task["id"]))
        state = db.get(ActivityState, 1)
        state.reconciliation = {k: v for k, v in state.reconciliation.items() if k != "task_links_checked"}
        db.commit()


def remove(client, task, how, monkeypatch):
    if how == "legacy":
        old_deletion(task)
        return
    if how == "project":
        assert client.delete(f"/projects/{task['project_id']}").status_code == 204
        return
    if how == "delete":
        delete_task(client, task)
        return
    assert client.delete(f"/tasks/{task['id']}").status_code == 200
    now = dt.datetime.now(dt.UTC)
    with monkeypatch.context() as clock:
        clock.setattr(tasks, "now_in_tz", lambda zone: now + dt.timedelta(days=29))
        assert [row["id"] for row in client.get("/tasks?state=trash").json()["items"]] == [task["id"]]
        assert client.get("/activity").json()["records"][0]["task_id"] == task["id"]
        clock.setattr(tasks, "now_in_tz", lambda zone: now + dt.timedelta(days=31))
        assert client.get("/tasks?state=trash").json()["items"] == []


@pytest.mark.parametrize("how", ["delete", "expire", "project", "legacy"])
@pytest.mark.parametrize("transition", ["stop", "switch"])
def test_running_record_survives_task_removal(tracking, monkeypatch, how, transition):
    task = linked_task(tracking)
    start = make(tracking.get("/activity").json(), "start", 10, task_id=task["id"], note="Outline")
    before = send(tracking, start)
    remove(tracking, task, how, monkeypatch)
    detached = tracking.get("/activity").json()
    assert detached["current"]["task_id"] is detached["current"]["task"] is None
    # A device may have observed the running activity before the deletion.
    fields = {"name": "Walk"} if transition == "switch" else {}
    after = send(tracking, make(before, transition, 11, sequence=2, **fields))
    if how != "legacy":
        assert detached["cursor"] == before["cursor"] + 1
    ended = after["records"][0]
    assert ended == {**before["current"], "task_id": None, "task": None, "end_at": "2026-09-10T11:00:00Z"}
    if transition == "switch":
        assert after["current"]["name"] == "Walk"
    else:
        assert after["current"] is None
    assert send(tracking, start)["records"] == after["records"]
    assert_replay_agrees(tracking)


@pytest.mark.parametrize("how", ["delete", "expire", "project"])
@pytest.mark.parametrize("origin", ["direct", "plan", "as_planned"])
def test_historical_task_removal_allows_other_recordings(tracking, monkeypatch, how, origin):
    task = linked_task(tracking)
    kind = task["task_type_id"]
    initial = tracking.get("/activity").json()
    if origin == "direct":
        send(tracking, correction(initial, "add", 10, 11, 12, task_type_id=kind,
                                  task_id=task["id"], name="Draft", note="Keep me"))
    else:
        plan = _planned_block(tracking, kind, date="2026-09-10", task_id=task["id"],
                              start_minute=600, end_minute=660, name="Chapter one", note="Keep me")
        if origin == "plan":
            started = send(tracking, make(initial, "start", 10, planned_block_id=plan["id"]))
            send(tracking, make(started, "stop", 11, sequence=2))
        else:
            recorded = tracking.post(f"/planned-blocks/{plan['id']}/record-actual-as-planned")
            assert recorded.json()["status"] == "recorded"
    original, = tracking.get("/activity").json()["records"]
    remove(tracking, task, how, monkeypatch)
    detached = tracking.get("/activity").json()
    added = send(tracking, correction(detached, "add", 6, 7, 13, sequence=3, name="Earlier"))
    after = send(tracking, make(added, "start", 14, sequence=4, name="Later"))
    assert after["records"][1] == {**original, "task_id": None, "task": None}
    assert [r["name"] for r in after["records"]] == ["Earlier", original["name"], "Later"]
    if origin != "direct":
        plan, = tracking.get("/days/2026-09-10").json()["planned_blocks"]
        assert plan["task_id"] is None
        assert plan["actual_block_ids"] == [original["id"]]
    assert_replay_agrees(tracking)


@pytest.mark.parametrize("legacy", [False, True])
@pytest.mark.parametrize("reuse", [False, True])
def test_detached_record_stays_detached_and_new_task_links_work(tracking, legacy, reuse):
    task = linked_task(tracking)
    initial = tracking.get("/activity").json()
    start = make(initial, "start", 10, task_id=task["id"], note="Original")
    before = send(tracking, make(send(tracking, start), "stop", 11, sequence=2))
    if legacy:
        old_deletion(task)
    else:
        delete_task(tracking, task)
    if reuse:
        replace_task(task)
    snapshot = tracking.get("/activity").json()
    assert snapshot["records"][0]["task_id"] is None
    after = send(tracking, make(snapshot, "start", 12, sequence=3,
                                **({"task_id": task["id"]} if reuse else {"name": "Unrelated"})))
    assert after["records"][0] == {**before["records"][0], "task_id": None, "task": None}
    assert after["current"]["task_id"] == (task["id"] if reuse else None)
    assert after["current"]["name"] == "Unrelated"
    assert send(tracking, start)["records"] == after["records"]
    assert_replay_agrees(tracking)


def test_imported_baseline_stays_unlinked_and_can_be_deliberately_relinked(client):
    task = linked_task(client)
    original = client.post("/actual-blocks", json={
        "task_id": task["id"], "task_type_id": task["task_type_id"], "name": "Legacy", "note": "Keep",
        "start_at": at(10), "end_at": at(11),
    }).json()
    activity_cutover.apply(get_engine(), "UTC")
    client.headers["X-Timebox-Protocol"] = "activity-online-v1"
    delete_task(client, task)
    replace_task(task)
    detached = assert_replay_agrees(client)
    assert detached["records"] == [{**original, "task_id": None, "task": None}]
    edited = send(client, correction(detached, "edit", 10, 11, 12, target_id=original["id"],
                                     task_id=task["id"], note="Reassigned by hand"))
    send(client, make(edited, "start", 13, sequence=2, name="Later"))
    linked = assert_replay_agrees(client)["records"][0]
    assert linked["task"]["title"] == "Unrelated"
    assert linked["note"] == "Reassigned by hand"


@pytest.mark.parametrize("superseded", [False, True])
def test_deletion_preserves_applied_undo_and_respects_later_edit(tracking, superseded):
    task = linked_task(tracking)
    first = send(tracking, make(tracking.get("/activity").json(), "start", 8, task_id=task["id"]))
    switch = make(first, "switch", 9, sequence=2, name="Break")
    switched = send(tracking, switch)
    undo = make(switched, "undo_switch", 10, sequence=3, undo_operation_id=switch["operation_id"])
    before = send(tracking, undo)
    if superseded:
        before = send(tracking, make(switched, "edit", 9, device="phone", action_at=at(9, 30),
                                     effective={"mode": "range", "at": at(9)}, note="Phone edit"))
    assert before["operation_outcomes"][undo["operation_id"]]["outcome"] == (
        "superseded" if superseded else "applied"
    )
    delete_task(tracking, task)
    after = assert_replay_agrees(tracking)
    assert after["operation_outcomes"] == before["operation_outcomes"]
    assert after["records"] == [{**record, "task_id": None, "task": None} for record in before["records"]]
    assert send(tracking, make(after, "stop", 11, sequence=4))["current"] is None


def test_deletion_preserves_quick_start_time_correction(tracking, monkeypatch):
    task = tracking.post("/tasks", json={"title": "Write release notes"}).json()
    phrase = 'Working on "Write release notes" in a block named "First draft"'
    first, _ = execute(interpreted(monkeypatch, message=phrase, minutes=1), "start", 1)
    earlier = interpreted(monkeypatch, message=phrase, minutes=5)
    edited, command = execute(earlier, "edit", 2, first.provenance[first.current.id])
    assert edited.current.start_at < first.current.start_at
    assert edited.current.task_id == task["id"]
    delete_task(tracking, task)
    after = assert_replay_agrees(tracking)
    assert after["operation_outcomes"][str(command.operation_id)]["outcome"] == "applied"
    assert after["current"]["task_id"] is None
    assert after["current"]["start_at"] == edited.current.model_dump(mode="json")["start_at"]


@pytest.mark.parametrize("legacy", [False, True])
@pytest.mark.parametrize("replacement", ["switch", "as_planned"])
def test_undo_cannot_resurrect_a_link_hidden_at_deletion(tracking, replacement, legacy):
    task = linked_task(tracking)
    first = send(tracking, make(tracking.get("/activity").json(), "start", 10,
                                task_id=task["id"], note="Restore me"))
    if replacement == "switch":
        switch = make(first, "switch", 10, action_at=at(11), sequence=2, name="Replacement")
        send(tracking, switch)
    else:
        send(tracking, make(first, "stop", 11, sequence=2))
        plan = _planned_block(tracking, task["task_type_id"], date="2026-09-10", start_minute=600,
                              end_minute=660, name="Replacement")
        url = f"/planned-blocks/{plan['id']}"
        preview = tracking.post(f"{url}/record-actual-as-planned").json()
        recorded = tracking.post(f"{url}/record-actual-as-planned",
                                 json={"fingerprint": preview["fingerprint"]}).json()
    assert [r["name"] for r in tracking.get("/activity").json()["records"]] == ["Replacement"]
    if legacy:
        old_deletion(task)
    else:
        delete_task(tracking, task)
        replace_task(task)
    if replacement == "switch":
        send(tracking, make(tracking.get("/activity").json(), "undo_switch", 12, sequence=3,
                            undo_operation_id=switch["operation_id"]))
    else:
        response = tracking.post(f"{url}/undo-record-actual-as-planned", json={"undo_token": recorded["undo_token"]})
        assert response.status_code == 204, response.text
    restored, = assert_replay_agrees(tracking)["records"]
    assert restored["id"] == first["current"]["id"]
    assert restored["note"] == "Restore me"
    assert restored["task_id"] is restored["task"] is None


def test_trash_restore_and_deleting_another_task_preserve_tracking(tracking):
    task = linked_task(tracking)
    before = send(tracking, make(tracking.get("/activity").json(), "start", 10, task_id=task["id"]))
    assert tracking.delete(f"/tasks/{task['id']}").status_code == 200
    assert tracking.post(f"/tasks/{task['id']}/restore").status_code == 204
    delete_task(tracking, tracking.post("/tasks", json={"title": "Other"}).json())
    after = assert_replay_agrees(tracking)
    assert after["cursor"] == before["cursor"]
    assert after["records"] == before["records"]


def test_project_removal_keeps_an_explicit_reassignment_to_a_surviving_task(tracking):
    task = linked_task(tracking)
    kind = task["task_type_id"]
    survivor = tracking.post("/tasks", json={"title": "Review", "task_type_id": kind}).json()
    first = send(tracking, correction(tracking.get("/activity").json(), "add", 8, 9, 10,
                                      task_type_id=kind, task_id=task["id"], name="Morning"))
    edited = send(tracking, correction(first, "edit", 8, 9, 11, sequence=2, target_id=first["records"][0]["id"],
                                       task_id=survivor["id"], note="Corrected"))
    current = send(tracking, make(edited, "start", 12, sequence=3, task_id=task["id"]))
    assert tracking.delete(f"/projects/{task['project_id']}").status_code == 204
    after = send(tracking, make(current, "stop", 13, sequence=4))
    assert after["records"][0] == edited["records"][0]
    assert after["records"][0]["task_id"] == survivor["id"]
    assert after["records"][1]["task_id"] is None
    assert_replay_agrees(tracking)


def test_deleting_quota_parent_detaches_session_time(tracking):
    today = tracking.get("/health").json()["today"]
    tracking.post("/recurring-templates", json={"title": "Run", "mode": "quota", "frequency": "weekly",
                                               "interval": 1, "quota_count": 2, "start_date": today}).raise_for_status()
    parent, = tracking.get("/tasks").json()["items"]
    task = parent["session_tasks"][0]
    first = send(tracking, make(tracking.get("/activity").json(), "start", 10, task_id=task["id"]))
    delete_task(tracking, parent)
    after = send(tracking, make(first, "stop", 11, sequence=2))
    assert after["records"][0]["name"] == task["title"]
    assert after["records"][0]["task_id"] is None


def test_deletion_rolls_back_with_its_journal(tracking):
    task = linked_task(tracking)
    send(tracking, make(tracking.get("/activity").json(), "start", 10, task_id=task["id"]))
    tracking.delete(f"/tasks/{task['id']}").raise_for_status()
    before = tracking.get("/activity").json()
    with Session(get_engine()) as db:
        tasks.permanently_delete_task(db, task["id"], commit=False)
        db.rollback()
    after = assert_replay_agrees(tracking)
    assert after["cursor"] == before["cursor"]
    assert after["records"] == before["records"]


def test_postgres_deletion_and_stop_serialize(tracking):
    if get_engine().dialect.name != "postgresql":
        pytest.skip("Requires PostgreSQL row locks")
    task = linked_task(tracking)
    first = send(tracking, make(tracking.get("/activity").json(), "start", 10, task_id=task["id"]))
    tracking.delete(f"/tasks/{task['id']}").raise_for_status()
    barrier = Barrier(2)

    def stop():
        barrier.wait(timeout=10)
        return send(tracking, make(first, "stop", 11, sequence=2))

    with ThreadPoolExecutor(1) as pool:
        stopped = pool.submit(stop)
        barrier.wait(timeout=10)
        assert tracking.delete(f"/tasks/{task['id']}/permanent").status_code == 204
        assert stopped.result(timeout=15)["current"] is None
    ended, = assert_replay_agrees(tracking)["records"]
    assert ended["task_id"] is None
    assert ended["end_at"] == "2026-09-10T11:00:00Z"
