"""A Quick command starts when submitted, even when interpretation or delivery is slow."""

import datetime as dt
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import get_engine
from app.models.assistant import AssistantTrackingReview
from app.services import quick_tracking
from tests.test_activity_reconciliation import at, make, send, tracking  # noqa: F401
from tests.test_completion_tracking import assert_replay_agrees
from tests.test_task_type_merge import category


@pytest.fixture
def planner(tracking, monkeypatch):
    # Exercise the public interpretation and journal routes with no provider.
    monkeypatch.setattr(quick_tracking, "utc_now", lambda: dt.datetime.fromisoformat(at(10, 5)))

    async def interpret(state, message, reference, phone, request_id):
        action = "stop" if message == "Stop" else "track"
        decision = quick_tracking.language.Decision(action=action, task_type=message.lower() if action == "track" else None)
        return decision, {}, {"timing": "now", "effective_at": reference.isoformat()}

    monkeypatch.setattr(quick_tracking.quick_tracking_fast, "interpret", interpret)
    warmup = category(tracking, "Warmup")
    category(tracking, "Early")
    category(tracking, "Later")
    return send(tracking, make(tracking.get("/activity").json(), "start", 9, device="initial",
                               task_type_id=warmup, name="Warmup"))


def quick(client, base, message, submitted, saved, device="first", *, web=False):
    current = base["current"]
    request = {"request_id": str(uuid4()), "source": "app", "message": message, "ambient_v1": True,
               "reference_at": at(10, submitted),
               "current": current and {"task_type_id": current["task_type_id"], "name": current["name"]}}
    result = client.post("/assistant/quick-tracking", json=request).raise_for_status().json()
    kind = "stop" if message == "Stop" else "switch" if current else "start"
    return make(base, kind, 10, submitted if web else saved, device=device,
                **({"quick_journaled_at": at(10, saved)} if web else {}),
                operation_id=request["request_id"], quick_tracking_id=request["request_id"],
                selection_snapshot=True, task_type_id=result["task_type_id"], name=result["block_name"],
                effective={"mode": "instant", "at": result["effective_at"]})


@pytest.mark.parametrize("early", ["Early", "Stop"])
@pytest.mark.parametrize("later", ["Later", "Stop"])
@pytest.mark.parametrize("web", [False, True])
def test_delayed_quick_reply_cannot_replace_a_newer_decision(tracking, planner, early, later, web):
    delayed = quick(tracking, planner, early, 0, 4, web=web)
    newer = (make(planner, "stop", 10, 2, device="second") if later == "Stop"
             else quick(tracking, planner, later, 2, 3, "second", web=web))
    saved = send(tracking, newer)
    rejected = send(tracking, delayed)
    assert rejected["acknowledgement"]["outcome"] == "conflict"
    assert rejected["current"] == saved["current"]
    assert rejected["records"] == saved["records"]
    assert rejected["operation_outcomes"][newer["operation_id"]]["outcome"] == "applied"
    retry = send(tracking, delayed)
    assert retry["cursor"] == rejected["cursor"]
    assert retry["acknowledgement"] == rejected["acknowledgement"]
    assert tracking.post("/activity/commands", json={**delayed, "action_at": at(10, 5)}).status_code == 422
    undo = make(rejected, "undo_switch", 10, 5, device="first", sequence=2,
                undo_operation_id=delayed["operation_id"])
    assert tracking.post("/activity/commands", json=undo).status_code == 422
    correction = tracking.post(f"/assistant/quick-tracking/{delayed['operation_id']}/type", json={
        "operation_id": str(uuid4()), "task_type_id": planner["current"]["task_type_id"],
        "task_type_name": planner["current"]["task_type"]["name"]})
    assert correction.status_code == 404
    with Session(get_engine()) as db:
        assert not db.scalar(select(AssistantTrackingReview).where(
            AssistantTrackingReview.run_id == delayed["operation_id"]))
    assert tracking.get("/activity").json()["records"] == saved["records"]
    assert_replay_agrees(tracking)


@pytest.mark.parametrize("early", ["Early", "Stop"])
@pytest.mark.parametrize("web", [False, True])
def test_newer_switch_arriving_offline_still_wins_over_a_delayed_interpretation(tracking, planner, early, web):
    delayed = quick(tracking, planner, early, 0, 4, web=web)
    newer = quick(tracking, planner, "Later", 2, 3, "second")
    assert send(tracking, delayed)["acknowledgement"]["outcome"] == "applied"
    final = send(tracking, newer)
    assert final["current"]["task_type"]["name"] == "later"
    assert final["current"]["start_at"] == "2026-09-10T10:02:00Z"
    assert final["records"][0]["end_at"] == final["current"]["start_at"]
    assert final["provenance"][str(final["current"]["id"])] == newer["operation_id"]
    assert final["operation_outcomes"][delayed["operation_id"]]["outcome"] == "superseded"
    assert send(tracking, delayed)["records"] == final["records"]
    assert_replay_agrees(tracking)


@pytest.mark.parametrize("web", [False, True])
def test_already_journaled_quick_switch_replays_until_newer_stop(tracking, planner, web):
    queued = quick(tracking, planner, "Early", 0, 1, web=web)
    send(tracking, make(planner, "stop", 10, 2, device="other"))
    saved = send(tracking, queued)
    assert saved["acknowledgement"]["outcome"] == "superseded"
    assert saved["current"] is None
    assert saved["records"][-1]["task_type"]["name"] == "early"
    assert saved["records"][-1]["end_at"] == "2026-09-10T10:02:00Z"
    assert send(tracking, queued)["records"] == saved["records"]
    assert_replay_agrees(tracking)


def test_delayed_quick_start_cannot_fill_a_newer_stop_when_both_snapshots_are_idle(tracking, planner):
    idle = send(tracking, make(planner, "stop", 9, 30, device="other"))
    delayed = quick(tracking, idle, "Early", 0, 4, web=True)
    later = send(tracking, make(idle, "start", 10, 1, device="other", sequence=2, name="Later"))
    stopped = send(tracking, make(later, "stop", 10, 2, device="other", sequence=3))
    result = send(tracking, delayed)
    assert result["acknowledgement"]["outcome"] == "conflict"
    assert result["current"] is None
    assert result["records"] == stopped["records"]
    assert_replay_agrees(tracking)


@pytest.mark.parametrize("device", ["first", "second"])
def test_refresh_cannot_retarget_a_pending_quick_stop(tracking, planner, device):
    delayed = quick(tracking, planner, "Stop", 0, 4)
    newer = quick(tracking, planner, "Later", 2, 3, device)
    saved = send(tracking, newer)
    # A client can refresh its snapshot before it receives the interpretation.
    delayed.update(base_cursor=saved["cursor"], target_id=saved["current"]["id"], sequence=2)
    result = send(tracking, delayed)
    assert result["acknowledgement"]["outcome"] == "conflict"
    assert result["records"] == saved["records"]


def test_newer_quick_can_replace_an_earlier_request_that_also_took_time(tracking, planner):
    early = quick(tracking, planner, "Early", 0, 3)
    later = quick(tracking, planner, "Later", 2, 4, "second")
    send(tracking, early)
    final = send(tracking, later)
    assert final["acknowledgement"]["outcome"] == "applied"
    assert final["current"]["task_type"]["name"] == "later"
    assert final["current"]["start_at"] == "2026-09-10T10:02:00Z"
    assert_replay_agrees(tracking)


def test_historical_write_during_interpretation_does_not_cancel_a_live_action(tracking, planner):
    delayed = quick(tracking, planner, "Early", 0, 4)
    saved = send(tracking, make(planner, "add", 10, 2, device="other", target_id=None, name="Walk",
                                effective={"mode": "range", "at": at(7), "end": at(8)}))
    final = send(tracking, delayed)
    assert final["acknowledgement"]["outcome"] == "applied"
    assert final["records"][0] == saved["records"][0]
    assert final["current"]["task_type"]["name"] == "early"
    assert_replay_agrees(tracking)


def test_delayed_quick_stop_respects_an_edit_that_keeps_the_same_id(tracking, planner):
    delayed = quick(tracking, planner, "Stop", 0, 4, web=True)
    saved = send(tracking, make(planner, "edit", 10, 2, device="other", name="Renamed",
                                effective={"mode": "range", "at": at(9)}))
    assert saved["current"]["id"] == planner["current"]["id"]
    final = send(tracking, delayed)
    assert final["acknowledgement"]["outcome"] == "conflict"
    assert final["records"] == saved["records"]


def test_ordinary_backdated_switch_keeps_its_own_action_time(tracking, planner):
    send(tracking, make(planner, "stop", 10, 2, device="other"))
    switch = make(planner, "switch", 10, 4, name="Chosen later", effective={"mode": "instant", "at": at(10)})
    assert tracking.post("/activity/commands", json={**switch, "quick_journaled_at": at(10, 5)}).status_code == 422
    saved = send(tracking, switch)
    assert saved["current"]["name"] == "Chosen later"
    assert saved["current"]["start_at"] == "2026-09-10T10:00:00Z"


def test_quick_save_time_is_checked_even_if_submission_was_on_time(tracking, planner):
    delayed = quick(tracking, planner, "Stop", 0, 4, web=True)
    for invalid in (at(9, 59), at(23)):
        assert tracking.post("/activity/commands", json={**delayed, "quick_journaled_at": invalid}).status_code == 422
    assert send(tracking, delayed)["acknowledgement"]["outcome"] == "applied"
