"""Habit confirmation must act on the reviewed work and its reviewed side effects."""
import datetime as dt
import json
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_engine
from app.models.assistant_domain import AssistantDomainProposal
from app.services import assistant_agent, assistant_domain_proposals
from tests.test_activity_api import command
from tests.test_assistant import decode
from tests.test_assistant import isolated_assistant as isolated_assistant
from tests.test_assistant_domain import TODAY, confirm, draft, ticks
from tests.test_assistant_reliability import answer, model, tool_call
from tests.test_checklist_item_habits import items, patch, subtasks
from tests.test_completion_api import _task_type
from tests.test_completion_api import actual_instants as actual_instants
from tests.test_habits import create, day, occurrence_for, row, week
from tests.test_quick_habit_undo import TOMORROW, plans, routine, start, task

PRIVATE = "Private instructions for practice"


@pytest.fixture
def kind(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "activity_tracking_dev", True)
    return _task_type(client)


def plan(client, task_id, kind, on=TOMORROW):
    response = client.post(f"/days/{on}/blocks", json={
        "lane": "planned", "task_id": task_id, "task_type_id": kind["id"],
        "start_minute": 1290, "end_minute": 1335, "name": "Warm up", "note": PRIVATE,
    })
    assert response.is_success, response.text
    return plans(client, on)[0]["id"]


def review(key, *, item=None, action="tick", count=1, on=TODAY):
    return draft("habit_ticks", ticks((key, on, action, item), count=count))


def assert_stale(client, proposal):
    history = client.get("/change-history").json()["items"]
    for _ in range(2):
        response = confirm(client, proposal)
        assert response.status_code == 409 and response.json()["status"] == "stale", response.text
    saved = client.get(f"/assistant/domain-proposals/{proposal['proposal_id']}").json()
    assert saved["status"] == saved["receipt"]["outcome"] == "stale"
    assert "fresh review" in saved["receipt"]["message"]
    assert saved["changes"] == proposal["changes"] and saved["notes"] == proposal["notes"]
    assert "guards" not in saved and PRIVATE not in json.dumps(saved)
    assert client.get("/change-history").json()["items"] == history


@pytest.mark.parametrize("review_item", [False, True])
def test_opt_out_invalidates_the_review_even_if_the_series_stays_visible(client, review_item):
    key, root = routine(client, checklist_titles=["Stretch"])
    item = items(client, key)["Stretch"]["id"]
    proposal = review(key, item=item if review_item else None)
    if review_item:
        patch(client, key, habit_checklist_item_ids=[])
    else:
        patch(client, key, track_as_habit=False, habit_checklist_item_ids=[item])
    before = task(client, root)
    assert_stale(client, proposal)
    assert task(client, root) == before


def test_streamed_tick_cannot_remove_a_new_plan_and_stop_tracking(client, kind, monkeypatch):
    key, target = routine(client, task_type_id=kind["id"])
    scripted = model(tool_call("propose_habit_ticks", {"changes": [
        {"template_id": key, "date": {"kind": "day_offset", "days": 0}, "action": "tick"},
    ]}), answer("Confirm below."))
    monkeypatch.setattr(assistant_agent, "create_models", lambda: [scripted])
    conversations = "/assistant/conversations"
    conversation = client.post(conversations).json()["conversation_id"]
    events = decode(client.post(f"{conversations}/{conversation}/messages", json={
        "message": "Tick Practice today.", "run_id": str(uuid4()),
        "capabilities": ["internal_v1", "domain_proposals_v1"],
    }))
    assert events[-1][0] == "completed", events
    proposal, = [data for event, data in events if event == "domain_proposal"]
    plan(client, target, kind)
    planned = plans(client)
    running = start(client, target, kind)
    assert_stale(client, proposal)
    restored, = client.get(f"{conversations}/{conversation}").json()["attempts"][0]["domain_proposals"]
    assert restored["status"] == "stale" and restored["changes"] == proposal["changes"]
    assert row(week(client, TODAY), key)["days"][TODAY.weekday()]["state"] == "open"
    assert task(client, target)["completed_at"] is None
    assert plans(client) == planned and planned[0]["note"] == PRIVATE
    assert client.get("/activity").json()["current"] == running

    fresh = review(key)
    notes = " ".join(fresh["notes"])
    assert "Planned Block" in notes and "21:30" in notes and "22:15" in notes and "Supporting Note" in notes
    assert "stop" in notes.lower() and "recording" in notes.lower()
    assert PRIVATE not in json.dumps(fresh) and "guards" not in fresh
    applied = confirm(client, fresh).json()
    assert applied["status"] == "applied" and PRIVATE not in json.dumps(applied)
    assert task(client, target)["completed_at"] and plans(client) == []
    assert client.get("/activity").json()["current"] is None
    assert client.delete(f"/habits/{key}/days/{TODAY}").is_success
    patch(client, key, title="Write")
    assert confirm(client, fresh).json() == applied
    assert task(client, target)["completed_at"] is None


@pytest.mark.parametrize("edit", ["series", "occurrence", "item", "subtask", "parent"])
def test_renamed_work_needs_a_fresh_review_even_when_the_old_label_is_reused(client, edit):
    key, root = routine(client, checklist_titles=["Read", "Stretch"])
    item = items(client, key)["Stretch"]["id"] if edit in {"item", "subtask", "parent"} else None
    proposal = review(key, item=item)
    if edit == "series":
        patch(client, key, title="Email coach")
        replacement, other = routine(client)
    elif edit == "item":
        patch(client, key, checklist_titles=["Read", "Email coach"])
    else:
        target = subtasks(key, TODAY)["Stretch"].id if edit == "subtask" else root
        assert client.patch(f"/tasks/{target}", json={"title": "Email coach"}).is_success
    assert_stale(client, proposal)
    assert task(client, root)["completed_at"] is None
    if edit == "series":
        assert replacement != key and task(client, other)["completed_at"] is None
    if item:
        assert not any(s.checked for s in subtasks(key, TODAY).values())
    fresh = review(key, item=item)
    assert "Email coach" in json.dumps([fresh["changes"], fresh["notes"]])
    assert confirm(client, fresh).json()["status"] == "applied"


def test_reordering_checklist_and_unrelated_changes_preserve_the_reviewed_item(client, kind):
    key, root = routine(client, checklist_titles=["Read", "Stretch"], task_type_id=kind["id"])
    item = items(client, key)["Stretch"]["id"]
    proposal = review(key, item=item)
    patch(client, key, checklist_titles=["Stretch", "Read"])
    plan(client, root, kind)
    running = start(client, root, kind)
    assert confirm(client, proposal).json()["status"] == "applied"
    saved = subtasks(key, TODAY)
    assert saved["Stretch"].checked and not saved["Read"].checked
    assert task(client, root)["completed_at"] is None and plans(client)[0]["note"] == PRIVATE
    assert client.get("/activity").json()["current"] == running


def test_same_named_replacement_occurrence_requires_new_review(client):
    key, original = routine(client)
    proposal = review(key)
    for action in ("pause", "resume"):
        assert client.post(f"/recurring-templates/{key}/{action}").is_success
    with Session(get_engine()) as db:
        replacement = occurrence_for(db, key, TODAY).task_id
    assert replacement != original
    assert_stale(client, proposal)
    assert task(client, replacement)["completed_at"] is None


@pytest.mark.parametrize("quota", [None, 2])
def test_old_tick_cannot_complete_a_task_the_user_has_since_reopened(client, quota):
    key, root = routine(client, quota=quota)
    proposal = review(key)
    target = task(client, root)["session_tasks"][0]["id"] if quota else root
    assert client.post(f"/tasks/{target}/complete").is_success
    assert client.post(f"/tasks/{target}/reopen").is_success
    assert_stale(client, proposal)
    assert task(client, target)["completed_at"] is None


@pytest.mark.parametrize("edit", ["rename", "replace_completion"])
def test_untick_requires_the_reviewed_label_and_dated_completion(client, edit):
    key = create(client)
    path = f"/habits/{key}/days/{day(0)}"
    assert client.post(path).is_success
    proposal = review(key, on=day(0), action="untick")
    if edit == "rename":
        patch(client, key, title="Email coach")  # The completed occurrence still has the original title.
    else:
        assert client.delete(path).is_success
        assert client.post(path).is_success  # Same Task, completion date and local noon.
    assert_stale(client, proposal)
    assert row(week(client), key)["days"][0]["state"] == "met"


@pytest.mark.parametrize("edit", ["add", "note", "move", "rename", "replace", "remove"])
def test_each_changed_plan_requires_review(client, kind, edit):
    key, target = routine(client, task_type_id=kind["id"])
    if edit != "add":
        block = plan(client, target, kind)
        path = f"/days/{TOMORROW}/blocks/{block}"
    proposal = review(key)
    patches = {"note": {"note": "Updated private text"}, "move": {"start_minute": 1260, "end_minute": 1305},
               "rename": {"name": "New warm up"}}
    if edit in patches:
        assert client.patch(path, json=patches[edit]).is_success
    if edit in {"replace", "remove"}:
        assert client.delete(path).is_success
    if edit in {"add", "replace"}:
        plan(client, target, kind)
    planned = plans(client)
    assert_stale(client, proposal)
    assert task(client, target)["completed_at"] is None and plans(client) == planned


@pytest.mark.parametrize("restart", [False, True])
def test_starting_or_replacing_a_recording_requires_review(client, kind, restart):
    key, target = routine(client, task_type_id=kind["id"])
    if restart:
        start(client, target, kind)
    proposal = review(key)
    if not restart:
        start(client, target, kind)
    else:
        for seq, action in enumerate(("stop", "start"), start=2):
            fields = {"task_id": target, "task_type_id": kind["id"], "selection_snapshot": True} if action == "start" else {}
            body = command(client.get("/activity").json(), action, sequence=seq, **fields)
            assert client.post("/activity/commands", json=body).is_success
    activity = client.get("/activity").json()
    assert_stale(client, proposal)
    assert task(client, target)["completed_at"] is None
    assert client.get("/activity").json()["records"] == activity["records"]


@pytest.mark.parametrize("fields, changed, warning", [
    ({"reminder_at": "2099-01-05T11:00:00Z"}, {"reminder_at": "2099-01-05T12:00:00Z"}, "11:00"),
    ({"is_blocked": True, "blocking_reason": PRIVATE}, {"blocking_reason": "New reason"}, "blocked"),
    ({"ready_to_plan": True}, {"ready_to_plan": False}, "Ready to Plan"),
])
def test_changes_to_fields_that_completion_clears_require_review(client, fields, changed, warning):
    key, target = routine(client)
    assert client.patch(f"/tasks/{target}", json=fields).is_success
    proposal = review(key)
    assert any(warning in n for n in proposal["notes"])
    assert client.patch(f"/tasks/{target}", json=changed).is_success
    before = task(client, target)
    assert_stale(client, proposal)
    assert task(client, target) == before


def test_new_actual_link_requires_review_before_detaching_but_keeps_recorded_time(client, actual_instants, monkeypatch):
    now = dt.datetime.combine(TODAY, dt.time(21), tzinfo=dt.UTC)
    monkeypatch.setattr(assistant_domain_proposals, "utc_now", lambda: now)
    kind = _task_type(client)
    key, target = routine(client, task_type_id=kind["id"])
    block = plan(client, target, kind, TODAY)
    proposal = review(key)
    actual_instants.append(now + dt.timedelta(hours=2))
    recorded = client.post(f"/planned-blocks/{block}/record-actual-as-planned")
    assert recorded.status_code == 201, recorded.text
    actual = f"/actual-blocks/{recorded.json()['actual_block']['id']}"
    before = client.get(actual).json()
    assert_stale(client, proposal)
    assert client.get(actual).json() == before and before["planned_block_id"] == block
    fresh = review(key)
    assert any("detaches linked Actual Blocks" in note for note in fresh["notes"])
    assert confirm(client, fresh).json()["status"] == "applied"
    after = client.get(actual).json()
    assert after["planned_block_id"] is None and plans(client, TODAY) == []
    assert (after["start_at"], after["end_at"]) == (before["start_at"], before["end_at"])


def test_late_stale_change_rolls_back_first_completion_its_plan_reminder_and_recording(client, kind):
    first, target = routine(client, task_type_id=kind["id"])
    second, other = routine(client)
    plan(client, target, kind)
    running = start(client, target, kind)
    assert client.patch(f"/tasks/{target}", json={"reminder_at": "2099-01-05T11:00:00Z"}).is_success
    proposal = draft("habit_ticks", ticks((first, TODAY, "tick", None), (second, TODAY, "tick", None)))
    patch(client, second, title="Write")
    before, planned = task(client, target), plans(client)
    assert_stale(client, proposal)
    assert task(client, other)["completed_at"] is None
    assert task(client, target) == before and plans(client) == planned
    assert client.get("/activity").json()["current"]["id"] == running["id"]


def test_exact_overnight_plan_crossing_its_start_needs_review_then_is_preserved(client, kind, monkeypatch):
    now = dt.datetime.combine(TODAY, dt.time(21, 29), tzinfo=dt.UTC)
    monkeypatch.setattr(assistant_domain_proposals, "utc_now", lambda: now)
    key, target = routine(client, task_type_id=kind["id"])
    block = plan(client, target, kind, TODAY)
    path = f"/days/{TODAY}/blocks/{block}"
    assert client.patch(path, json={
        "start_at": f"{TODAY}T21:30:15Z", "end_at": f"{TOMORROW}T01:15:15Z",
    }).is_success
    proposal = review(key)
    assert any(f"{TODAY} 21:30:15" in n and f"{TOMORROW} 01:15:15" in n for n in proposal["notes"])
    now += dt.timedelta(minutes=2)
    assert_stale(client, proposal)
    fresh = review(key)
    assert "Planned Block" not in str(fresh["notes"])
    assert client.patch(path, json={"note": "Kept"}).is_success
    assert confirm(client, fresh).json()["status"] == "applied"
    assert plans(client, TODAY)[0]["note"] == "Kept"


def test_unrelated_work_and_edits_that_completion_preserves_do_not_invalidate_review(client, kind):
    key, target = routine(client)
    proposal = review(key)
    other, other_task = routine(client, task_type_id=kind["id"])
    patch(client, other, title="Read")
    plan(client, other_task, kind)
    running = start(client, other_task, kind)
    assert client.patch(f"/tasks/{target}", json={"description": PRIVATE}).is_success
    assert confirm(client, proposal).json()["status"] == "applied"
    assert task(client, target)["description"] == PRIVATE
    assert plans(client)[0]["note"] == PRIVATE and client.get("/activity").json()["current"] == running


def test_a_backdated_tick_only_guards_the_reminder_not_plans_or_tracking(client, kind):
    yesterday = TODAY - dt.timedelta(days=1)
    key = create(client, frequency="daily", weekdays=[], task_type_id=kind["id"], keep_unfinished_overdue=True)
    with Session(get_engine()) as db:
        target = occurrence_for(db, key, yesterday).task_id
    proposal = review(key, on=yesterday)
    assert client.patch(f"/tasks/{target}", json={"reminder_at": "2099-01-05T11:00:00Z"}).is_success
    assert_stale(client, proposal)
    fresh = review(key, on=yesterday)
    assert any("Task Reminder" in n for n in fresh["notes"])
    plan(client, target, kind)
    running = start(client, target, kind)
    assert confirm(client, fresh).json()["status"] == "applied"
    assert task(client, target)["reminder_at"] is None
    assert plans(client)[0]["note"] == PRIVATE
    assert client.get("/activity").json()["current"]["id"] == running["id"]


def test_counted_tick_guards_only_sessions_it_will_complete(client, kind, monkeypatch):
    now = dt.datetime.combine(TODAY, dt.time(12), tzinfo=dt.UTC)
    monkeypatch.setattr(assistant_domain_proposals, "utc_now", lambda: now)
    key, tracker = routine(client, quota=3, task_type_id=kind["id"])
    first, second, third = [s["id"] for s in task(client, tracker)["session_tasks"]]
    proposal = review(key, count=2)
    plan(client, second, kind, TODAY)
    assert_stale(client, proposal)
    assert task(client, tracker)["quota_completed"] == 0 and plans(client, TODAY)[0]["note"] == PRIVATE
    fresh = review(key, count=2)
    assert any("Session 2" in n and "Supporting Note" in n for n in fresh["notes"])
    running = start(client, third, kind)
    assert confirm(client, fresh).json()["status"] == "applied"
    assert task(client, first)["completed_at"] and task(client, second)["completed_at"]
    assert plans(client, TODAY) == [] and client.get("/activity").json()["current"]["id"] == running["id"]


def test_multi_day_quota_review_follows_session_order_and_reopens_before_reuse(client):
    key = create(client, mode="quota", weekdays=[], quota_count=2)
    with Session(get_engine()) as db:
        tracker = occurrence_for(db, key, day(0)).task_id
    first, second = [s["id"] for s in task(client, tracker)["session_tasks"]]
    proposal = draft("habit_ticks", ticks((key, day(0), "tick", None), (key, day(1), "tick", None)))
    assert confirm(client, proposal).json()["status"] == "applied"
    assert task(client, second)["completed_at"][:10] == day(1).isoformat()
    move = draft("habit_ticks", ticks((key, day(0), "untick", None), (key, day(2), "tick", None)))
    assert confirm(client, move).json()["status"] == "applied"
    assert task(client, first)["completed_at"][:10] == day(2).isoformat()


@pytest.mark.parametrize("action", ["tick", "untick"])
def test_same_count_different_quota_session_cannot_redirect_a_review(client, action):
    key, tracker = routine(client, quota=2)
    first, second = [s["id"] for s in task(client, tracker)["session_tasks"]]
    assert client.post(f"/tasks/{second}/complete").is_success
    proposal = review(key, action=action)
    assert client.post(f"/tasks/{second}/reopen").is_success
    assert client.post(f"/tasks/{first}/complete").is_success
    before = task(client, tracker)
    assert_stale(client, proposal)
    assert task(client, tracker) == before


@pytest.mark.parametrize("applied", [False, True])
def test_legacy_reviews_require_fresh_approval_but_replay_saved_receipts(client, kind, applied):
    key, target = routine(client, task_type_id=kind["id"])
    proposal = review(key)
    if applied:
        result = confirm(client, proposal).json()
        assert result["status"] == "applied"
        assert client.delete(f"/habits/{key}/days/{TODAY}").is_success
    with Session(get_engine()) as db:
        saved = db.get(AssistantDomainProposal, proposal["proposal_id"])
        keys = ("template_id", "item_id", "date", "state", "count", "mode", "target")
        saved.guards = {"today": saved.guards["today"], "habits": [{k: saved.guards["habits"][0][k] for k in keys}]}
        db.commit()
    plan(client, target, kind)
    if applied:
        assert confirm(client, proposal).json() == result
    else:
        assert_stale(client, proposal)
    assert task(client, target)["completed_at"] is None and plans(client)[0]["note"] == PRIVATE
