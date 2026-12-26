"""Day end-to-end policy and recovery checks, including scripts that misuse the tools."""

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.battle_plan import Task
from app.models.time_block import TimeBlock
from app.services import assistant_agent, assistant_ambient, assistant_plan_changes, assistant_reviews, planned_intervals
from scripts.assistant_baseline import NOW, TODAY
from scripts.day_ambient import CAPS, snapshot
from scripts.day_scenarios import setup
from scripts.presentation_eval import isolated_client
from scripts.presentation_fixtures import ZONE, instant
from scripts.presentation_replay import FixtureModel
from tests.test_assistant import decode

CREATE = dict(
    action="create_planned_block",
    date=dict(kind="day_offset", days=0),
    name="Lunch",
    task_type_id=None,
    start_minute=720,
    end_minute=750,
)
READ = dict(tool="read_activity", args=dict(lane="both", when=TODAY.isoformat()))


def plan(*items):
    change = items[0] if len(items) == 1 else dict(action="plan_sequence", changes=list(items))
    return dict(tool="change_plan", args=dict(change=change))


@pytest.fixture
def day(monkeypatch):
    with isolated_client(NOW.isoformat()) as (client, engine):
        client.headers["X-Timebox-Protocol"] = "activity-online-v1"
        monkeypatch.setattr(get_settings(), "subq_api_key", None)
        setup("DP4", client, engine)
        caps = [*CAPS, "day_actions_v1", "answer_reset_v1"]
        key = client.post("/assistant/conversations", json=dict(surface="ambient", capabilities=caps)).json()[
            "conversation_id"
        ]
        path = f"/assistant/conversations/{key}"

        def send(*steps, background=False, review=False, account=False, run_id=None, reply_to=None, continue_schedule=False, selected=None, message="Update my day"):
            model = FixtureModel(steps=[*steps, {"answer": "Review the change if needed."}])
            monkeypatch.setattr(assistant_agent, "create_models", lambda: [model])
            result = client.post(
                path + "/messages",
                json=dict(
                    run_id=run_id or str(uuid4()),
                    background_v1=background,
                    message=message,
                    reply_to=reply_to,
                    continue_day_scheduling=continue_schedule,
                    selected_range=selected,
                    capabilities=[*caps, "questions_v1", "day_ranges_v1"] + (["account_policy_v1"] if account else []),
                    screen=dict(page="day", date=TODAY.isoformat()),
                    tracking_mode="confirm" if review else "review_later",
                ),
            )
            if result.status_code == 409:
                return "duplicate"
            events = decode(result.raise_for_status())
            assert events[-1][0] == "completed", events
            return dict(events)

        yield client, engine, path, send


@pytest.mark.parametrize("matched", [True, False])
def test_range_question_is_a_preview_and_only_selected_times_can_save(day, matched):
    client, engine, path, send = day
    run = str(uuid4())
    draft = dict(name="Lunch", date=TODAY.isoformat(), start_minute=720, end_minute=780)
    question = dict(prompt="When is lunch?", kind="time_range", draft=draft)
    asked = send(dict(tool="ask_user", args=question), run_id=run, message="Plan lunch")
    assert asked["text_delta"]["ask_user"]["draft"] == draft
    assert client.get(path).json()["attempts"][-1]["ask_user"]["draft"] == draft
    assert not snapshot(engine)["blocks"]
    client.post(f"{path}/runs/{run}/ack").raise_for_status()
    selected = dict(draft, end_minute=750)
    reply = send(READ, plan(CREATE if matched else dict(CREATE, end_minute=780)), review=True,
                 reply_to=run, continue_schedule=True, selected=selected, message="Schedule lunch 12:00 to 12:30")
    if matched:
        assert reply["tracking_result"]["undo_available"]
        assert reply["tracking_result"]["block_targets"][0]["end_minute"] == 750
    else:
        assert "planning_proposal" in reply and "tracking_result" not in reply
        assert not snapshot(engine)["blocks"]


@pytest.mark.parametrize("review, opt_in", [(True, True), (False, False), (False, True)])
def test_day_scheduling_reply_respects_both_turns_and_keeps_undo(day, review, opt_in):
    client, engine, path, send = day
    reading = dict(CREATE, name="Reading", start_minute=600, end_minute=630)
    send(READ, plan(reading))
    before = snapshot(engine)
    first, second, final = (str(uuid4()) for _ in range(3))
    question = dict(prompt="How long?", kind="single", options=["30 mins", "1 hour"])
    send(dict(tool="ask_user", args=question), run_id=first, review=review, message="Schedule gym at 10")
    client.post(f"{path}/runs/{first}/ack").raise_for_status()
    conflict = dict(prompt="Reading overlaps. Which should move?", kind="single", options=["Gym", "Reading"])
    send(READ, dict(tool="ask_user", args=conflict), run_id=second, reply_to=first, review=True,
         continue_schedule=opt_in, message="30 mins")
    client.post(f"{path}/runs/{second}/ack").raise_for_status()
    gym = dict(CREATE, name="Gym work", start_minute=630, end_minute=660)
    reply = send(READ, plan(gym), review=True, reply_to=second, run_id=final, continue_schedule=True,
                 message="Gym work; keep Reading at 10:00 am")
    if review or not opt_in:
        assert "planning_proposal" in reply and "tracking_result" not in reply
        assert snapshot(engine) == before
        return
    result = reply["tracking_result"]
    assert result["undo_available"] and "planning_proposal" not in reply
    assert result["block_targets"] == [dict(id=result["planned_block_ids"][0], name="Gym work",
        lane="planned", date=TODAY.isoformat(), start_minute=630, end_minute=660)]
    assert len(snapshot(engine)["blocks"]) == 2
    client.post(f"/assistant/runs/{final}/undo").raise_for_status()
    assert snapshot(engine) == before


def test_scheduling_reply_cannot_silently_move_an_existing_block(day):
    client, engine, path, send = day
    saved = send(READ, plan(CREATE))
    key = saved["tracking_result"]["planned_block_ids"][0]
    before = snapshot(engine)
    run = str(uuid4())
    question = dict(prompt="Which should move?", kind="single", options=["Gym", "Lunch"])
    send(dict(tool="ask_user", args=question), run_id=run, message="Schedule gym at noon")
    client.post(f"{path}/runs/{run}/ack").raise_for_status()
    reply = send(READ, plan(dict(action="move_planned_block", block_id=key, start_minute=780)),
                 review=True, reply_to=run, continue_schedule=True, message="Gym, keep Lunch at noon")
    assert "confirmation_required" in reply and "planning_proposal" in reply
    assert "tracking_result" not in reply and snapshot(engine) == before


def test_later_failure_does_not_commit_first_plan_action(day):
    client, engine, _, send = day
    events = send(READ, plan(CREATE, {**CREATE, "start_minute": 745, "end_minute": 780}))
    assert not {"tracking_result", "planning_proposal"} & events.keys()
    assert not snapshot(engine)["blocks"]


def test_relative_resize_uses_the_target_end_after_a_move_and_undo_restores_it(day):
    client, engine, _, send = day
    created = send(READ, plan(CREATE, {**CREATE, "name": "Study", "start_minute": 1320, "end_minute": 1350}))
    before = snapshot(engine)
    assert created["tracking_result"]["planned_block_ids"] == sorted(before["blocks"])
    key = next(k for k, v in before["names"].items() if v[0] == "Lunch")
    run_id = str(uuid4())
    result = send(READ, plan(
        dict(action="move_planned_block", block_id=key, start_minute=1140),
        dict(action="resize_planned_block", block_id=key, delta_minutes=10),
    ), run_id=run_id)
    assert result["tracking_result"]["undo_available"]
    assert result["tracking_result"]["planned_block_ids"] == [key]
    assert result["tracking_result"]["block_targets"] == [
        dict(id=key, name="Lunch", lane="planned", date=TODAY.isoformat(), start_minute=1140, end_minute=1180)
    ]
    assert snapshot(engine)["blocks"][key][2:4] == (1140, 1180)
    client.post(f"/assistant/runs/{run_id}/undo").raise_for_status()
    assert snapshot(engine) == before


@pytest.mark.parametrize("delta", [0, -30, 800])
def test_invalid_relative_resize_cannot_save(day, delta):
    _, engine, _, send = day
    send(READ, plan(CREATE))
    before = snapshot(engine)
    (key,) = before["blocks"]
    result = send(READ, plan(dict(action="resize_planned_block", block_id=key, delta_minutes=delta)))
    assert "tracking_result" not in result and "planning_proposal" not in result
    assert snapshot(engine) == before


def test_plan_conflict_identifies_the_saved_block(day):
    _, engine, _, send = day
    send(READ, plan(CREATE))
    with Session(engine) as db, pytest.raises(ValueError, match=r"overlap.*Lunch.*12:00.*12:30"):
        assistant_plan_changes.prepare(db, {**CREATE, "name": "Walk", "date": TODAY.isoformat()}, NOW)


def test_relative_resize_preserves_exact_instants_across_midnight(day):
    client, engine, _, send = day
    send(READ, plan(CREATE))
    start = instant(TODAY, 1420) + timedelta(seconds=23)
    end = start + timedelta(minutes=30)
    with Session(engine) as db:
        block = db.scalars(select(TimeBlock)).one()
        key = block.id
        planned_intervals.set_interval(db, block, start, end, ZONE)
        db.commit()
    before = snapshot(engine)
    run_id = str(uuid4())
    result = send(READ, plan(dict(action="resize_planned_block", block_id=key, delta_minutes=-5)), run_id=run_id)
    assert result["tracking_result"]["undo_available"]
    with Session(engine) as db:
        assert planned_intervals.interval(db.get(TimeBlock, key), ZONE) == (start, end - timedelta(minutes=5))
    client.post(f"/assistant/runs/{run_id}/undo").raise_for_status()
    assert snapshot(engine) == before


def test_grouped_change_recovers_after_lost_reply_and_refuses_stale_undo(day):
    client, engine, path, send = day
    run_id = str(uuid4())
    steps = [READ, plan(CREATE, {**CREATE, "name": "Walk", "start_minute": 750, "end_minute": 780})]
    events = send(*steps, run_id=run_id)
    assert "planning_proposal" not in events
    assert events["tracking_result"]["undo_available"]
    assert send(*steps, run_id=run_id) == "duplicate"
    result = client.get(f"/assistant/tracking-results/{run_id}").raise_for_status().json()
    assert result["status"] == "recorded"
    assert result["planned_block_ids"] == sorted(snapshot(engine)["blocks"])
    transcript = client.get(path).raise_for_status().json()["attempts"][-1]
    assert transcript["tracking_result"] == result and not transcript["planning_proposal"]
    assert "day_undo" not in transcript
    with Session(engine) as db:
        blocks = list(db.scalars(select(TimeBlock).order_by(TimeBlock.start_minute)))
        assert len(blocks) == 2
        blocks[0].note = "A later edit"
        db.commit()
    before = snapshot(engine)
    assert client.post(f"/assistant/runs/{run_id}/undo").status_code == 409
    assert snapshot(engine) == before


def test_confirmation_override_holds_the_entire_sequence(day):
    client, engine, _, send = day
    events = send(READ, plan(CREATE, {**CREATE, "start_minute": 750, "end_minute": 780}), review=True)
    assert not snapshot(engine)["blocks"]
    key = events["planning_proposal"]["proposal_id"]
    url = f"/assistant/planning-proposals/{key}/confirm"
    receipt = client.post(url).raise_for_status().json()
    assert receipt["status"] == "applied"
    assert client.post(url).json() == receipt
    assert len(snapshot(engine)["blocks"]) == 2


def test_unseen_target_cannot_be_deleted_automatically(day):
    _, engine, _, send = day
    send(READ, plan(CREATE))
    before = snapshot(engine)
    (key,) = before["blocks"]
    events = send(plan(dict(action="delete_planned_block", block_id=key)))
    assert "planning_proposal" in events and "tracking_result" not in events
    assert snapshot(engine) == before


def test_mixed_and_failed_actions_never_partially_save(day):
    _, engine, _, send = day
    task = dict(tool="change_tasks", args=dict(operations=[dict(op="create_task", ref="one", title="Read")]))
    for args in [dict(action="track", task_type_paths=["Reading"]), dict(action="invalid")]:
        events = send(READ, task, dict(tool="record_activity", args=args))
        assert "tracking_result" not in events and "task_proposal" in events
        assert not snapshot(engine)["blocks"] and not snapshot(engine)["tasks"]


def test_linked_completion_still_needs_review(day):
    _, engine, _, send = day
    with Session(engine) as db:
        db.add(Task(title="Draft", ready_to_plan=True))
        db.commit()
    read = dict(tool="read_tasks", args=dict(mode="search"))
    schedule = {**CREATE, "date": dict(kind="day_offset", days=1), "task_id": 1}
    assert "tracking_result" in send(read, plan(schedule))
    before = snapshot(engine)
    finish = dict(tool="change_tasks", args=dict(operations=[dict(op="complete_now", target=dict(id=1))]))
    events = send(read, finish)
    assert "task_proposal" in events and "tracking_result" not in events
    assert snapshot(engine) == before


def test_backfill_receipt_points_at_the_stored_actual(day):
    _, _, _, send = day
    events = send(READ, dict(tool="record_activity", args=dict(
        action="backfill", task_type_paths=["Reading"], hour=10, end_hour=11, date="today",
    )))
    target, = events["tracking_result"]["block_targets"]
    assert target["lane"] == "actual"
    assert target["date"] == TODAY.isoformat()
    assert (target["start_minute"], target["end_minute"]) == (600, 660)


@pytest.mark.parametrize("action", [
    dict(action="track"), dict(action="backfill", hour=10, end_hour=11, date="today"),
])
def test_check_in_during_a_reply_keeps_the_day_action(day, monkeypatch, action):
    client, _, _, send = day
    read_cursor = assistant_reviews.activity_cursor

    def then_check_in():
        observed = read_cursor()
        state = client.get("/activity").json()
        saved = client.post("/activity/commands", json=dict(
            operation_id=str(uuid4()), device_id="web", sequence=1, kind="check_in", action_at=state["server_at"],
            calibration=dict(server_at=state["server_at"], offset_ms=0), base_cursor=state["cursor"],
            effective=dict(mode="server_now"), target_id=None,
            check_in=dict(action="observe", generation="old", rearm=0),
        )).raise_for_status().json()
        assert saved["cursor"] == observed + 1
        return observed

    monkeypatch.setattr(assistant_reviews, "activity_cursor", then_check_in)
    events = send(READ, dict(tool="record_activity", args=dict(task_type_paths=["Reading"], **action)))
    assert events["tracking_result"]["status"] == "recorded"
    record, = client.get("/activity").json()["records"]
    assert record["task_type"]["name"] == "Reading"


def test_day_live_history_has_one_result_without_a_review(day):
    client, _, path, send = day
    events = send(READ, dict(tool="record_activity", args=dict(action="track", task_type_paths=["Reading"])))
    assert "tracking_proposal" not in events
    transcript = client.get(path).raise_for_status().json()["attempts"][-1]
    assert transcript["tracking_result"]["status"] == "recorded"
    target, = transcript["tracking_result"]["block_targets"]
    assert target["lane"] == "actual" and target["date"] == TODAY.isoformat()
    assert not transcript["answer"] and not transcript["tracking_proposal"]


def test_task_set_has_one_receipt_and_one_undo(day):
    client, engine, _, send = day
    changes = [
        dict(op="create_task", ref="one", title="Read"),
        dict(op="create_task", ref="two", title="Write"),
    ]
    run_id = str(uuid4())
    events = send(dict(tool="change_tasks", args=dict(operations=changes)), run_id=run_id)
    assert "task_proposal" not in events and events["tracking_result"]["undo_available"]
    assert {task[0] for task in snapshot(engine)["tasks"].values()} == {"Read", "Write"}
    assert client.post(f"/assistant/runs/{run_id}/undo").raise_for_status().json()["status"] == "undone"
    assert not snapshot(engine)["tasks"]


@pytest.mark.parametrize("schedule", [False, True])
def test_day_reopen_undo_checks_for_a_new_linked_plan(day, schedule):
    client, _, _, send = day
    task_id = client.post("/tasks", json={"title": "Draft"}).raise_for_status().json()["id"]
    path = f"/tasks/{task_id}"
    done = client.post(path + "/complete").raise_for_status().json()["task"]
    run_id = str(uuid4())
    read = dict(tool="read_tasks", args=dict(mode="get", task_ids=[task_id]))
    reopen = dict(op="reopen_task", target=dict(id=task_id))
    events = send(read, dict(tool="change_tasks", args=dict(operations=[reopen])), run_id=run_id)
    assert events["tracking_result"]["undo_available"]
    if not schedule:
        client.post(f"/assistant/runs/{run_id}/undo").raise_for_status()
        assert client.get(path).json()["completed_at"] == done["completed_at"]
        return
    tomorrow = f"/days/{TODAY + timedelta(days=1)}"
    block = dict(task_id=task_id, start_minute=540, end_minute=585)
    saved = client.post(tomorrow + "/blocks", json=block).raise_for_status().json()["planned_blocks"]
    assert client.post(f"/assistant/runs/{run_id}/undo").status_code == 409
    assert client.get(path).json()["status"] == "open"
    assert client.get(tomorrow).json()["planned_blocks"] == saved


@pytest.mark.parametrize("destination", ["battle_plan", "internal"])
def test_routing_decisions_do_not_transfer_day_write_permission(day, monkeypatch, destination):
    _, engine, _, send = day
    stages = []

    async def decide(stage, state, questions):
        stages.append(stage)
        choices = {"stay": "route", "destination": destination, "action": "act", "day": "none"}
        return {q: choices[q] for q in questions}

    monkeypatch.setattr(get_settings(), "subq_api_key", "fixture-only")
    monkeypatch.setattr(assistant_ambient, "decision", decide)
    create = dict(op="create_task", ref="one", title="Draft")
    events = send(dict(tool="propose_task_changes", args=dict(operations=[create])))
    assert stages == ["stay", "redirect"]
    assert ("handoff" if destination == "internal" else "navigation") in events
    assert "task_proposal" in events and "tracking_result" not in events
    assert not snapshot(engine)["tasks"]


def test_undo_refuses_to_restore_into_a_new_booking(day):
    client, engine, _, send = day
    send(READ, plan(CREATE))
    (key,) = snapshot(engine)["blocks"]
    run = str(uuid4())
    move = dict(action="move_planned_block", block_id=key, start_minute=780)
    receipt = send(READ, plan(move), run_id=run)["tracking_result"]
    assert receipt["reschedule"]["previous"].endswith("12:00–12:30")
    assert receipt["reschedule"]["current"].endswith("13:00–13:30")
    assert receipt["reschedule"]["title"] == "Lunch"
    assert "tracking_result" in send(READ, plan({**CREATE, "name": "New appointment"}))
    before = snapshot(engine)
    assert client.post(f"/assistant/runs/{run}/undo").status_code == 409
    assert snapshot(engine) == before

def test_detached_day_save_replays_without_a_second_effect_and_keeps_guarded_undo(day):
    client, engine, path, send = day
    before = snapshot(engine)
    run = str(uuid4())
    saved = send(READ, plan(CREATE), background=True, run_id=run)
    after = snapshot(engine)
    assert after != before
    receipt = client.get(f"/assistant/commands/{run}").raise_for_status().json()
    assert receipt["status"] == "completed" and receipt["surface"] == "ambient"
    assert receipt["tracking_result"] == {k: v for k, v in saved["tracking_result"].items() if k not in ("run_id", "sequence")}
    assert receipt["summary"] == saved["tracking_result"]["message"]
    assert send(background=True, run_id=run) == saved
    assert snapshot(engine) == after
    client.post(f"/assistant/commands/{run}/stop").raise_for_status()
    assert client.get(f"/assistant/commands/{run}").json()["status"] == "completed"
    client.post(f"/assistant/runs/{run}/undo").raise_for_status()
    assert snapshot(engine) == before
    assert client.get(f"/assistant/commands/{run}").json()["tracking_result"]["status"] == "undone"


def test_centre_preserves_grouped_task_targets_and_checks_undo_version(day):
    client, engine, _, send = day
    run = str(uuid4())
    changes = [dict(op="create_task", ref="one", title="Read"), dict(op="create_task", ref="two", title="Write")]
    send(dict(tool="change_tasks", args=dict(operations=changes)), background=True, run_id=run)
    url = "/assistant/notifications"
    row, = client.get(url).raise_for_status().json()["items"]
    assert row["id"] == run and {t["name"] for t in row["targets"]} == {"Read", "Write"}
    assert {t["id"] for t in row["targets"]} == set(snapshot(engine)["tasks"])
    action = {"action": "undo", "items": [{"id": run, "version": row["version"]}]}
    updated, = client.post(url, json=action).raise_for_status().json()["items"]
    assert updated["status"] == "undone" and updated["id"] == run and not updated["targets"]
    assert not snapshot(engine)["tasks"]
    assert client.post(url, json=action).status_code == 409


def test_centre_stops_offering_undo_and_view_for_deleted_block(day):
    client, engine, _, send = day
    run = str(uuid4())
    send(READ, plan(CREATE), background=True, run_id=run)
    url = "/assistant/notifications"
    row, = client.get(url).raise_for_status().json()["items"]
    assert row["targets"][0]["name"] and "undo" in row["actions"]
    with engine.begin() as connection:
        connection.execute(TimeBlock.__table__.delete().where(TimeBlock.id == row["targets"][0]["id"]))
    updated, = client.get(url).raise_for_status().json()["items"]
    assert not updated["targets"] and "undo" not in updated["actions"]
    assert "no longer available" in updated["detail"] and updated["version"] > row["version"]


@pytest.mark.parametrize("count,mode,saved", [(5, "automatic", True), (6, "automatic", False),
                                             (1, "ask", False), (2, "custom", False)])
def test_automatic_limits_apply_before_any_write(day, count, mode, saved):
    client, engine, _, send = day
    changes = [dict(op="create_task", ref=f"task{i}", title=f"Task {i}") for i in range(count)]
    client.post("/assistant/preferences", json={"version": 0, "mode": mode, "categories": ["edit"]}).raise_for_status()
    events = send(dict(tool="change_tasks", args=dict(operations=changes)), background=True)
    assert ("tracking_result" in events) == saved
    assert ("task_proposal" in events) != saved
    assert len(snapshot(engine)["tasks"]) == (count if saved else 0)


def test_changed_task_needs_explicit_safe_selection(day):
    client, engine, _, send = day
    changes = [dict(op="create_task", ref="one", title="Read"), dict(op="create_task", ref="two", title="Write")]
    key = str(uuid4())
    send(dict(tool="change_tasks", args=dict(operations=changes)), run_id=key, background=True)
    with Session(engine) as db:
        first, second = list(db.scalars(select(Task).order_by(Task.id)))
        first.title = "Manually edited"
        first.version += 1
        safe_id = second.id
        db.commit()
    before = snapshot(engine)
    assert client.post(f"/assistant/runs/{key}/undo").status_code == 409
    assert snapshot(engine) == before
    row, = client.get("/assistant/notifications").json()["items"]
    assert "undo_selected" in row["actions"] and "undo" not in row["actions"]
    safe, = [entry for entry in row["undo_options"] if entry["safe"]]
    assert safe["key"] == f"task-{safe_id}"
    action = dict(action="undo_selected", items=[dict(id=row["id"], version=row["version"])], message=safe["key"])
    client.post("/assistant/notifications", json=action).raise_for_status()
    assert [t[0] for t in snapshot(engine)["tasks"].values()] == ["Manually edited"]
    assert client.post("/assistant/notifications", json=action).status_code == 409


@pytest.mark.parametrize("mode", ["automatic", "ask"])
def test_combined_tasks_and_plan_are_one_decision(day, monkeypatch, mode):
    monkeypatch.setenv("TIMEBOX_ASSISTANT_AUTOMATIC", "1")
    client, engine, _, send = day
    client.post("/assistant/preferences", json={"version": 0, "mode": mode}).raise_for_status()
    key = str(uuid4())
    before = snapshot(engine)
    change = dict(tool="change_tasks", args=dict(operations=[dict(op="create_task", ref="one", title="Pack")]))
    result = send(READ, plan(CREATE), change, account=True, background=True, run_id=key)
    if mode == "ask":
        assert snapshot(engine) == before
        row, = client.get("/assistant/notifications").json()["items"]
        assert "apply_group" in row["actions"], (result, row)
        client.post("/assistant/notifications", json=dict(action="apply_group",
            items=[dict(id=row["id"], version=row["version"])])).raise_for_status()
    else:
        assert "tracking_result" in result, result
    assert len(snapshot(engine)["blocks"]) == 1 and len(snapshot(engine)["tasks"]) == 1
    client.post(f"/assistant/runs/{key}/undo").raise_for_status()
    assert snapshot(engine) == before


@pytest.mark.parametrize("case", ["correct", "replacement", "edited"])
def test_followup_only_amends_the_single_unchanged_saved_block(day, case):
    _, engine, _, send = day
    first = send(READ, plan(CREATE), background=True, message="Schedule lunch")
    key, = first["tracking_result"]["planned_block_ids"]
    if case == "edited":
        with Session(engine) as db:
            db.get(TimeBlock, key).name = "Manual lunch"
            db.commit()
    before = snapshot(engine)
    action = (dict(CREATE, start_minute=1140, end_minute=1170) if case == "replacement"
              else dict(action="move_planned_block", block_id=key, start_minute=1140))
    result = send(READ, plan(action), background=True, message="Actually make it 7")
    if case == "correct":
        assert result["tracking_result"]["planned_block_ids"] == [key]
        assert snapshot(engine)["blocks"][key][2:4] == (1140, 1170)
    else:
        assert "planning_proposal" in result and "tracking_result" not in result
        assert snapshot(engine) == before


def test_partial_plan_requires_review_and_keeps_remaining_separate(day, monkeypatch):
    monkeypatch.setenv("TIMEBOX_ASSISTANT_AUTOMATIC", "1")
    client, engine, _, send = day
    with Session(engine) as db:
        db.add_all([Task(title=title, ready_to_plan=True) for title in ("Write", "Read", "Draw")])
        db.commit()
        first, second, last = db.scalars(select(Task.id).order_by(Task.id))
    changes = dict(action="commit_plan", placements=[
        dict(date={"kind": "day_offset", "days": 1}, task_id=key, start_minute=start, end_minute=start+30)
        for key, start in [(first, 720), (second, 750)]], remaining_task_ids=[last])
    run = str(uuid4())
    result = send(READ, plan(changes), background=True, account=True, run_id=run)
    assert "planning_proposal" in result, result
    assert not snapshot(engine)["blocks"]
    proposal = result["planning_proposal"]
    assert "Draw" in proposal["details"][-1]
    path = f"/assistant/planning-proposals/{proposal['proposal_id']}/confirm"
    receipt = client.post(path).raise_for_status().json()
    assert "Planned 2 of 3" in receipt["message"]
    assert client.post(path).json() == receipt
    assert len(snapshot(engine)["blocks"]) == 2
    row, = client.get("/assistant/notifications").raise_for_status().json()["items"]
    assert row["status"] == "partial" and "undo" in row["actions"]
    assert row["remaining"] == [{"lane": "task", "id": last, "name": "Draw"}]
    assert "retry" not in row["actions"] and len(row["targets"]) == 2
    client.post(f"/assistant/runs/{run}/undo").raise_for_status()
    assert not snapshot(engine)["blocks"]


def test_task_and_block_undo_failure_rolls_back_both(day, monkeypatch):
    from app.services import assistant_day

    monkeypatch.setenv("TIMEBOX_ASSISTANT_AUTOMATIC", "1")
    client, engine, _, send = day
    run = str(uuid4())
    change = dict(tool="change_tasks", args=dict(operations=[dict(op="create_task", ref="one", title="Pack")]))
    send(READ, plan(CREATE), change, account=True, background=True, run_id=run)
    saved = snapshot(engine)
    assert len(saved["blocks"]) == 1 and len(saved["tasks"]) == 1

    def fail_after_task_undo(*args):
        raise ValueError("Injected block reversal failure.")

    with monkeypatch.context() as patch:
        patch.setattr(assistant_day, "undo_plan", fail_after_task_undo)
        assert client.post(f"/assistant/runs/{run}/undo").status_code == 409
    assert snapshot(engine) == saved
    client.post(f"/assistant/runs/{run}/undo").raise_for_status()
    assert not snapshot(engine)["tasks"] and not snapshot(engine)["blocks"]


def test_invalid_second_proposal_cannot_leave_an_actionable_first_half(day, monkeypatch):
    monkeypatch.setenv("TIMEBOX_ASSISTANT_AUTOMATIC", "1")
    client, engine, _, send = day
    change = dict(tool="change_tasks", args=dict(operations=[dict(op="create_task", ref="one", title="Pack")]))
    events = send(READ, change, plan(dict(CREATE, end_minute=600)), account=True, background=True)
    assert "task_proposal" not in events and "tracking_result" not in events
    assert not snapshot(engine)["tasks"] and not snapshot(engine)["blocks"]
    row, = client.get("/assistant/notifications").json()["items"]
    assert "apply_group" not in row["actions"] and "review" not in row["actions"]


def test_permission_tightened_after_acceptance_returns_a_review(day, monkeypatch):
    from app.services import assistant_day, assistant_permissions

    client, engine, _, send = day
    finish = assistant_day.finish

    def tighten(*args, **kwargs):
        assistant_permissions.preferences(assistant_permissions.Update(version=0, mode="ask"))
        return finish(*args, **kwargs)

    monkeypatch.setattr(assistant_day, "finish", tighten)
    result = send(READ, plan(CREATE), background=True)
    assert "planning_proposal" in result and "tracking_result" not in result
    assert not snapshot(engine)["blocks"]
    client.post("/assistant/preferences", json=dict(version=1, mode="automatic")).raise_for_status()
    assert not snapshot(engine)["blocks"]
    key = result["planning_proposal"]["proposal_id"]
    client.post(f"/assistant/planning-proposals/{key}/confirm").raise_for_status()
    assert len(snapshot(engine)["blocks"]) == 1


def test_continue_ambient_carries_only_the_selected_completed_exchange(day):
    client, _, path, send = day
    first, second = str(uuid4()), str(uuid4())
    send(READ, plan(CREATE), run_id=first, background=True, message="Schedule lunch")
    send(READ, run_id=second, background=True, message="Read my other work")
    entries = client.get("/assistant/conversations?include_ambient=true").raise_for_status().json()["items"]
    assert [item["surface"] for item in entries] == ["ambient"]
    fresh = client.post(path + "/control", json=dict(action="continue", run_id=first)).raise_for_status().json()
    transcript = client.get("/assistant/conversations/" + fresh["conversation_id"]).raise_for_status().json()
    assert transcript["surface"] == "internal"
    item, = transcript["attempts"]
    assert item["question"] == "Schedule lunch" and item["run_id"] != first and item["acknowledged"]
    assert not item["tracking_result"] and not item["planning_proposal"]
    assert len(client.get(path).json()["attempts"]) == 2
