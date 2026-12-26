import datetime as dt
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import get_engine
from app.models.activity import ActivityOperation, ActivityState
from app.models.assistant import AssistantAttempt, AssistantTaskProposal
from app.models.task_type import TaskType
from app.schemas.activity import ActivityCommand
from app.services import activity_reconciliation, activity_service
from app.services import assistant_reviews as reviews
from app.services import assistant_storage as storage


@pytest.fixture
def task_type_id():
    with Session(get_engine()) as db:
        task_type = TaskType(name="Reading")
        db.add(task_type)
        db.commit()
        return task_type.id


def run_for(task_type_id, action="track", **fields):
    run_id, conversation_id = str(uuid4()), str(uuid4())
    now = dt.datetime.now(dt.UTC)
    proposal = {
        "proposal_id": str(uuid4()), "action": action,
        "task_types": [{"id": task_type_id, "path": "Reading"}] if action == "track" else [],
        "block_name": "Book" if action == "track" else None, "at": None,
        "proposed_at": now.isoformat(), "expires_at": (now + dt.timedelta(minutes=15)).isoformat(),
        "reporting_timezone": "UTC", **fields,
    }
    storage.create(conversation_id, ["tracking_proposal_v1"])
    storage.begin(conversation_id, run_id, "Track reading", "test")
    reviews.configure(run_id, "review_later")
    storage.capture(run_id, "", {}, None, "completed", proposal=proposal)
    return run_id


def snapshot():
    with Session(get_engine()) as db:
        return activity_service.read(db, "UTC")


def test_cursor_read_does_not_initialize_activity_tracking():
    assert reviews.activity_cursor() == 0
    with Session(get_engine()) as db:
        assert db.get(ActivityState, 1) is None


@pytest.mark.parametrize("action", ["start", "switch", "stop"])
def test_live_tracking_can_be_undone_once(task_type_id, action):
    if action != "start":
        assert reviews.execute_run(run_for(task_type_id, block_name="Original"))["status"] == "recorded"
    before = snapshot()
    run_id = run_for(task_type_id, "stop" if action == "stop" else "track")

    recorded = reviews.execute_run(run_id, expected_cursor=before.cursor)
    assert recorded["status"] == "recorded"
    assert recorded["action"] == action
    assert recorded["undo_available"] is True
    assert reviews.execute_run(run_id, expected_cursor=before.cursor) == recorded
    applied = snapshot()
    assert applied.cursor == before.cursor + 1
    assert (applied.current.name if applied.current else None) == (None if action == "stop" else "Book")

    assert reviews.undo_run(run_id) == reviews.undo_run(run_id) == {"status": "undone"}
    assert reviews.result(run_id) == {"status": "undone"}
    assert reviews.execute_run(run_id, expected_cursor=before.cursor) == {"status": "undone"}
    restored = snapshot()
    assert restored.cursor == applied.cursor + 1
    assert restored.records == before.records
    assert restored.current == before.current


def test_undo_refuses_to_change_newer_activity(task_type_id):
    run_id = run_for(task_type_id)
    result = reviews.execute_run(run_id, expected_cursor=0)
    assert result["undo_available"] is True
    before = snapshot()
    now = dt.datetime.now(dt.UTC)
    with Session(get_engine()) as db:
        activity_service.execute(db, ActivityCommand(
            operation_id=uuid4(), device_id="day-controls", sequence=1, action_at=now,
            calibration={"server_at": now, "offset_ms": 0}, base_cursor=before.cursor,
            kind="stop", target_id=before.current.id, effective={"mode": "instant", "at": now},
        ), "UTC")
    stopped = snapshot()

    with pytest.raises(HTTPException) as error:
        reviews.undo_run(run_id)
    assert error.value.status_code == 409
    assert reviews.result(run_id) == result
    after = snapshot()
    assert after.records == stopped.records
    assert after.cursor == stopped.cursor


def test_switch_undo_preserves_the_receipt_when_the_previous_task_is_done(client, task_type_id):
    task = client.post("/tasks", json={"title": "Draft", "task_type_id": task_type_id}).json()
    start = run_for(task_type_id, task={"id": task["id"]}, block_name="Draft")
    assert reviews.execute_run(start)["action"] == "start"
    run_id = run_for(task_type_id)
    recorded = reviews.execute_run(run_id, expected_cursor=reviews.activity_cursor())
    assert recorded["action"] == "switch" and recorded["undo_available"]
    assert client.post(f"/tasks/{task['id']}/complete").status_code == 200
    before = snapshot()

    with pytest.raises(HTTPException) as error:
        reviews.undo_run(run_id)
    assert error.value.status_code == 409 and "reopen" in error.value.detail
    assert reviews.result(run_id) == recorded
    after = snapshot()
    assert after.records == before.records and after.cursor == before.cursor


def test_legacy_recording_cannot_use_ambient_undo(task_type_id):
    run_id = run_for(task_type_id)
    assert "undo_available" not in reviews.execute_run(run_id)
    with pytest.raises(HTTPException) as error:
        reviews.undo_run(run_id)
    assert error.value.status_code == 409
    assert snapshot().current.name == "Book"


@pytest.mark.parametrize("guard", ["cursor", "stop", "task_proposal", "backdated", "overlap", "renamed_type"])
def test_live_tracking_refuses_stale_or_mixed_work(task_type_id, guard):
    cursor = reviews.activity_cursor()
    fields = {}
    if guard == "backdated":
        fields["at"] = (dt.datetime.now(dt.UTC) - dt.timedelta(minutes=1)).isoformat()
    if guard == "cursor":
        reviews.execute_run(run_for(task_type_id))
    if guard == "overlap":
        fields["proposed_at"] = (dt.datetime.now(dt.UTC) - dt.timedelta(minutes=1)).isoformat()
        reviews.execute_run(run_for(task_type_id))
        reviews.execute_run(run_for(task_type_id, "stop"))
        cursor = reviews.activity_cursor()
    run_id = run_for(task_type_id, **fields)
    with Session(get_engine()) as db:
        attempt = db.scalar(select(AssistantAttempt).where(AssistantAttempt.run_id == run_id))
        if guard == "stop":
            attempt.stop_requested_at = dt.datetime.now(dt.UTC)
        if guard == "task_proposal":
            db.add(AssistantTaskProposal(id=str(uuid4()), operation_id=str(uuid4()), run_id=run_id,
                conversation_id=attempt.conversation_id, created_at=dt.datetime.now(dt.UTC), review={}, guards={}))
        if guard == "renamed_type":
            db.get(TaskType, task_type_id).name = "Research"
        db.commit()
    before = snapshot()

    assert reviews.execute_run(run_id, expected_cursor=cursor)["status"] == "not_recorded"
    after = snapshot()
    assert after.cursor == before.cursor
    assert after.records == before.records


def test_missing_inverse_rolls_back_command_and_receipt(task_type_id, monkeypatch):
    run_id = run_for(task_type_id)
    prepare = activity_reconciliation.prepare

    def without_inverse(*args, **kwargs):
        intent, at = prepare(*args, **kwargs)
        intent.pop("switch_undo", None)
        return intent, at

    monkeypatch.setattr(activity_reconciliation, "prepare", without_inverse)
    assert reviews.execute_run(run_id, expected_cursor=0)["status"] == "not_recorded"

    assert reviews.activity_cursor() == 0
    with Session(get_engine()) as db:
        assert db.get(ActivityState, 1) is None
        assert db.scalar(select(ActivityOperation)) is None
    assert not snapshot().records
    assert not reviews.listing()["items"]


def check_in(action="observe", **fields):
    """What another open client sends while a response is being generated."""
    with Session(get_engine()) as db:
        state = activity_service.read(db, "UTC")
        now = dt.datetime.now(dt.UTC)
        event = {"action": action, "generation": state.check_in["generation"], "rearm": state.check_in["rearm"],
                 "observed": "active", "capability": "supported", "permission": "granted",
                 "coverage_start": now, "coverage_end": now, **fields}
        return activity_service.execute(db, ActivityCommand(
            operation_id=uuid4(), device_id="web", sequence=state.cursor + 1, action_at=now,
            calibration={"server_at": now, "offset_ms": 0}, base_cursor=state.cursor, kind="check_in",
            target_id=state.current.id, effective={"mode": "server_now"}, check_in=event), "UTC")


@pytest.mark.parametrize("action", ["switch", "stop"])
@pytest.mark.parametrize("day", [False, True])
@pytest.mark.parametrize("event,outcome", [
    ({}, "applied"), ({"generation": "old"}, "superseded"), ({"action": "confirm", "question_id": "old"}, "superseded"),
])
def test_check_ins_keep_a_live_request_against_the_same_recording(task_type_id, monkeypatch, action, day, event, outcome):
    from app.services import assistant_task_operations
    monkeypatch.setattr(assistant_task_operations, "gate", lambda *args, **kwargs: None)
    reviews.execute_run(run_for(task_type_id, block_name="Original"))
    check_in()
    cursor = reviews.activity_cursor()
    run_id = run_for(task_type_id, "track" if action == "switch" else "stop", block_name="Next")
    for _ in range(2):
        assert check_in(**event).acknowledgement.outcome == outcome
    result = reviews.execute_run(run_id, expected_cursor=cursor, day=day)
    assert (result["status"], result.get("action")) == ("recorded", action), result
    after = snapshot()
    assert [r.name for r in after.records] == (["Original", "Next"] if action == "switch" else ["Original"])
    assert after.records[0].end_at is not None
    assert (after.current.name if after.current else None) == ("Next" if action == "switch" else None)
    assert reviews.listing()["unchecked_count"] == 2


@pytest.mark.parametrize("order", ["before", "after", "both"])
def test_a_remote_switch_among_check_ins_is_never_stopped(task_type_id, order):
    reviews.execute_run(run_for(task_type_id, block_name="Original"))
    cursor = reviews.activity_cursor()
    run_id = run_for(task_type_id, "stop")
    if order != "after":
        check_in()
    assert reviews.execute_run(run_for(task_type_id, block_name="Remote"))["status"] == "recorded"
    if order != "before":
        check_in()
    assert reviews.execute_run(run_id, expected_cursor=cursor)["status"] == "not_recorded"
    assert snapshot().current.name == "Remote"


def test_a_change_without_a_receipt_is_not_mistaken_for_a_check_in(task_type_id):
    reviews.execute_run(run_for(task_type_id, block_name="Original"))
    cursor = reviews.activity_cursor()
    check_in()
    with Session(get_engine()) as db:
        db.get(ActivityState, 1).cursor += 1  # As when a linked plan or Task is deleted.
        db.commit()
    check_in()
    assert reviews.execute_run(run_for(task_type_id, "stop"), expected_cursor=cursor)["status"] == "not_recorded"
    assert snapshot().current.name == "Original"
