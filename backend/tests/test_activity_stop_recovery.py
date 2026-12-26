"""A Stop separated from a rejected edit may close only its original open recording."""

from datetime import timedelta

import pytest

from tests.test_activity_api import command
from tests.test_activity_reconciliation import at, correction, make, send, tracking  # noqa: F401
from tests.test_activity_task_deletion import delete_task, linked_task
from tests.test_activity_type_merge import quick_command  # noqa: F401
from tests.test_quick_tracking import interpreted


def test_rejected_edit_does_not_prevent_an_exactly_once_stop(tracking):
    task = linked_task(tracking)
    past = send(tracking, correction(tracking.get("/activity").json(), "add", 7, 8, 9,
                                    task_id=task["id"], task_type_id=task["task_type_id"], note="Original"))
    base = send(tracking, make(past, "start", 10, sequence=2, name="Reading"))
    edit = correction(base, "edit", 7, 8, 11, sequence=3, target_id=past["records"][0]["id"],
                      task_id=task["id"], note="Unsynced")
    end = "2026-09-10T11:10:09.123456Z"
    stop = make(base, "stop", 12, sequence=4, effective={"mode": "instant", "at": end},
                stop_if_unchanged=True)
    delete_task(tracking, task)
    rejected = tracking.post("/activity/commands", json=edit)
    assert rejected.status_code == 422 and "Task not found" in rejected.text
    saved = send(tracking, stop)
    assert saved["current"] is None
    assert saved["records"][0] == {**past["records"][0], "task_id": None, "task": None}
    assert saved["records"][1] == {**base["current"], "end_at": end}
    assert send(tracking, stop)["cursor"] == saved["cursor"]
    assert tracking.get("/activity").json()["records"] == saved["records"]


def test_recovered_stop_survives_a_rejected_quick_undo_and_keeps_its_receipt(tracking, quick_command, monkeypatch):
    tracking.post("/task-types", json={"name": "work"})
    running = send(tracking, quick_command(tracking.get("/activity").json(), "start", 30, 1))
    result = interpreted(monkeypatch, task_type="work", minutes=1440, duration=timedelta(hours=1))
    request = result["request_id"]
    interval = {"mode": "range", "at": result["effective_at"], "end": result["effective_end"]}
    base = send(tracking, make(running, "add", 10, 2, sequence=2, target_id=None, effective=interval,
                               operation_id=request, quick_tracking_id=request, selection_snapshot=True,
                               task_type_id=result["task_type_id"], name=result["block_name"]))
    undo = make(base, "undo_switch", 10, 3, sequence=3, undo_operation_id=request)
    stop = make(base, "stop", 10, 4, sequence=4, stop_if_unchanged=True)
    remote = send(tracking, make(base, "edit", 10, 5, device="other", effective=interval,
                                 target_id=base["records"][0]["id"], name="Renamed"))
    assert tracking.post("/activity/commands", json=undo).status_code == 422
    ended = send(tracking, stop)
    assert ended["records"][0] == remote["records"][0]
    assert ended["records"][1] == {**base["current"], "end_at": "2026-09-10T10:04:00Z"}
    latest = send(tracking, make(ended, "start", 14, device="other", sequence=2, name="New"))
    assert send(tracking, stop)["records"] == latest["records"]
    assert tracking.post("/activity/commands", json={**stop, "stop_if_unchanged": False}).status_code == 422


@pytest.mark.parametrize("change", ["stop", "switch", "edit"])
@pytest.mark.parametrize("hour", [11, 13])
def test_recovered_stop_cannot_overwrite_a_changed_current_activity(tracking, change, hour):
    base = send(tracking, make(tracking.get("/activity").json(), "start", 10, name="Writing"))
    stop = make(base, "stop", 12, sequence=3, stop_if_unchanged=True)
    fields = {"name": "Lunch"} if change == "switch" else {}
    if change == "edit":
        fields = {"effective": {"mode": "range", "at": at(9)}, "name": "Writing"}
    remote = send(tracking, make(base, change, hour, device="other", **fields))
    assert tracking.post("/activity/commands", json=stop).status_code == 422
    assert tracking.get("/activity").json()["records"] == remote["records"]


def test_late_switch_invalidates_a_recovered_stop_during_replay(tracking):
    base = send(tracking, make(tracking.get("/activity").json(), "start", 10, name="Writing"))
    stop = make(base, "stop", 12, sequence=3, stop_if_unchanged=True)
    assert send(tracking, stop)["current"] is None
    remote = send(tracking, make(base, "switch", 11, device="other", name="Lunch"))
    assert remote["current"]["name"] == "Lunch"
    assert remote["operation_outcomes"][stop["operation_id"]]["outcome"] == "superseded"


@pytest.mark.parametrize("late", [False, True])
def test_quick_start_correction_is_protected_even_when_the_id_is_unchanged(tracking, quick_command, late):
    tracking.post("/task-types", json={"name": "work"})
    base = send(tracking, quick_command(tracking.get("/activity").json(), "start", 30, 1))
    corrected = {**quick_command(base, "edit", 15, 2), "device_id": "phone"}
    stop = make(base, "stop", 10, 3, sequence=3, stop_if_unchanged=True)
    if late:
        assert send(tracking, stop)["current"] is None
    latest = send(tracking, corrected)
    assert latest["current"]["id"] == base["current"]["id"]
    assert latest["current"]["start_at"] != base["current"]["start_at"]
    if late:
        assert latest["operation_outcomes"][stop["operation_id"]]["outcome"] == "superseded"
    else:
        assert tracking.post("/activity/commands", json=stop).status_code == 422
    assert tracking.get("/activity").json()["records"] == latest["records"]


def test_recovery_requires_a_direct_synced_stop(tracking):
    initial = tracking.get("/activity").json()
    start = make(initial, "start", 10, name="Writing")
    base = send(tracking, start)
    stop = make(base, "stop", 12, sequence=3, stop_if_unchanged=True)
    for changes in ({"base_cursor": initial["cursor"]}, {"kind": "switch", "name": "Wrong"},
                    {"predecessor_id": start["operation_id"]}, {"target_id": None},
                    {"effective": {"mode": "server_now"}}):
        assert tracking.post("/activity/commands", json={**stop, **changes}).status_code == 422
    assert tracking.get("/activity").json()["current"] == base["current"]


def test_recovered_stop_cannot_claim_an_unobserved_legacy_start(tracking):
    initial = tracking.get("/activity").json()
    base = send(tracking, command(initial, "start"))
    stop = command(base, "stop", sequence=3, stop_if_unchanged=True,
                   effective={"mode": "instant", "at": base["server_at"]})
    stale = {**stop, "base_cursor": initial["cursor"]}
    assert tracking.post("/activity/commands", json=stale).status_code == 422
    assert send(tracking, stop)["current"] is None
