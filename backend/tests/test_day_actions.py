"""Day end-to-end policy and recovery checks, including scripts that misuse the tools."""

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.battle_plan import Task
from app.models.time_block import TimeBlock
from app.services import assistant_agent, assistant_ambient, assistant_plan_changes, planned_intervals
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

        def send(*steps, review=False, run_id=None, reply_to=None, message="Update my day"):
            model = FixtureModel(steps=[*steps, {"answer": "Review the change if needed."}])
            monkeypatch.setattr(assistant_agent, "create_models", lambda: [model])
            result = client.post(
                path + "/messages",
                json=dict(
                    run_id=run_id or str(uuid4()),
                    message=message,
                    reply_to=reply_to,
                    capabilities=[*caps, "questions_v1"],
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


def test_day_question_reply_requires_review_before_saving(day):
    client, engine, path, send = day
    run = str(uuid4())
    question = dict(prompt="When should lunch start?", kind="single", options=["Noon", "1 pm"])
    asked = send(dict(tool="ask_user", args=question), run_id=run, message="Schedule lunch today")
    assert asked["text_delta"]["ask_user"]["prompt"] == question["prompt"]
    client.post(f"{path}/runs/{run}/ack").raise_for_status()
    reply = send(READ, plan(CREATE), review=True, reply_to=run, message="Noon")
    assert "planning_proposal" in reply and "tracking_result" not in reply
    assert not snapshot(engine)["blocks"]


def test_later_failure_does_not_commit_first_plan_action(day):
    client, engine, _, send = day
    events = send(READ, plan(CREATE, {**CREATE, "start_minute": 745, "end_minute": 780}))
    assert not {"tracking_result", "planning_proposal"} & events.keys()
    assert not snapshot(engine)["blocks"]


def test_relative_resize_uses_the_target_end_after_a_move_and_undo_restores_it(day):
    client, engine, _, send = day
    send(READ, plan(CREATE, {**CREATE, "name": "Study", "start_minute": 1320, "end_minute": 1350}))
    before = snapshot(engine)
    key = next(k for k, v in before["names"].items() if v[0] == "Lunch")
    run_id = str(uuid4())
    result = send(READ, plan(
        dict(action="move_planned_block", block_id=key, start_minute=1140),
        dict(action="resize_planned_block", block_id=key, delta_minutes=10),
    ), run_id=run_id)
    assert result["tracking_result"]["undo_available"]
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


def test_day_live_history_has_one_result_without_a_review(day):
    client, _, path, send = day
    events = send(READ, dict(tool="record_activity", args=dict(action="track", task_type_paths=["Reading"])))
    assert "tracking_proposal" not in events
    transcript = client.get(path).raise_for_status().json()["attempts"][-1]
    assert transcript["tracking_result"]["status"] == "recorded"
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


@pytest.mark.parametrize("destination", ["battle_plan", "internal"])
def test_routing_decisions_do_not_transfer_day_write_permission(day, monkeypatch, destination):
    _, engine, _, send = day
    stages = []

    async def decide(stage, state, instructions, choices):
        stages.append(stage)
        return {"stay": "route", "destination": destination, "action": "act"}[stage]

    monkeypatch.setattr(get_settings(), "subq_api_key", "fixture-only")
    monkeypatch.setattr(assistant_ambient, "decision", decide)
    create = dict(op="create_task", ref="one", title="Draft")
    events = send(dict(tool="propose_task_changes", args=dict(operations=[create])))
    assert stages == ["stay", "destination", "action"]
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
