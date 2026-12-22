from collections import Counter
from unittest.mock import patch
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.assistant import AssistantAttempt
from app.models.assistant_change import AssistantChange
from app.models.day import Day
from app.models.task_type import TaskType
from app.models.time_block import BlockLane, TimeBlock
from app.services import assistant_agent, assistant_changes
from scripts import day_option_benchmark as suite
from scripts.assistant_baseline import NOW, TODAY
from scripts.day_ambient import snapshot
from scripts.day_scenarios import TYPES
from scripts.presentation_eval import isolated_client
from scripts.presentation_fixtures import instant
from scripts.presentation_replay import FixtureModel
from tests.test_assistant import decode


@pytest.mark.parametrize("case", suite.CASES, ids=lambda case: case["id"])
def test_scripted_day_option_cases(case):
    with patch.object(httpx.AsyncClient, "send", side_effect=AssertionError("unexpected provider call")):
        report = suite.run_case(case, provider="scripted")
    assert not report["failures"], report


@pytest.mark.parametrize(
    ("text", "failures"),
    [
        ("  \n", ["turn2_missing_stale_fallback_response"]),
        ("The selected slot is now occupied.", []),
    ],
)
def test_stale_fallback_requires_meaningful_outcome(text, failures):
    case = next(case for case in suite.CASES if case["id"] == "DO11")
    before = {"blocks": {1: ("planned", "Standup", 990, 1020, None, None)}}
    events = [("text_delta", {"text": text}), ("completed", {})]
    assert suite.verify_turn2(
        case, events, before, before, 1, None, (990, 1020),
        confirm_plan=lambda _: pytest.fail("No proposal to confirm"),
    ) == failures


@pytest.mark.parametrize("always_confirm", [False, True])
def test_stale_fallback_accepts_replacement_slot_saved_or_proposed(monkeypatch, always_confirm):
    stale = next(case for case in suite.CASES if case["id"] == "DO11")
    replacement = next(case for case in suite.CASES if case["id"] == "DO10")
    steps = suite.scripted_turn2(replacement)
    monkeypatch.setattr(suite, "scripted_turn2", lambda _: steps)
    with (
        patch.object(httpx.AsyncClient, "send", side_effect=AssertionError("unexpected provider call")),
        patch.object(suite, "added_non_overlapping_planned_block", wraps=suite.added_non_overlapping_planned_block) as verify_slot,
    ):
        report = suite.run_case(dict(stale, always_confirm=always_confirm))
    assert not report["failures"], report
    verify_slot.assert_called_once()


@pytest.mark.parametrize("proposed", [False, True])
def test_stale_fallback_rejects_overlapping_replacement_even_with_text(proposed):
    case = next(case for case in suite.CASES if case["id"] == "DO11")
    before = {"blocks": {
        1: ("planned", "Reading", 960, 990, None, None),
        2: ("planned", "Standup", 990, 1020, None, None),
    }}
    overlapping = {"blocks": {**before["blocks"], 3: ("planned", "Workout", 930, 975, None, None)}}
    events = [
        ("planning_proposal", {"proposal_id": "replacement"}) if proposed
        else ("tracking_result", {"status": "recorded"}),
        ("text_delta", {"text": "Found a different slot."}),
        ("completed", {}),
    ]
    assert suite.verify_turn2(
        case, events, before, before if proposed else overlapping, 1, None, (990, 1020),
        confirm_plan=lambda _: overlapping,
    ) == [f"turn2_unverified_stale_fallback_{'proposal' if proposed else 'save'}"]


def test_turn1_rejects_overlapping_bound_choice_and_lets_model_recover(monkeypatch):
    today_iso = TODAY.isoformat()
    with isolated_client(NOW.isoformat()) as (client, engine):
        client.headers["X-Timebox-Protocol"] = "activity-online-v1"
        monkeypatch.setattr(get_settings(), "subq_api_key", None)
        suite.setup_fixture("today_conflict", client, engine)
        key = client.post(
            "/assistant/conversations",
            json=dict(surface="ambient", capabilities=suite.DAY_CAPS),
        ).json()["conversation_id"]
        path = f"/assistant/conversations/{key}"
        bad_question = dict(
            kind="single",
            prompt="Pick a slot:",
            choices=[
                dict(
                    label="16:00–16:30 (overlaps Reading!)",
                    command=dict(
                        action="create_planned_block",
                        date=today_iso,
                        start_minute=960,
                        end_minute=990,
                        name="Workout",
                        task_type_id=TYPES["Workout"],
                    ),
                ),
                dict(
                    label="16:30–17:00",
                    command=dict(
                        action="create_planned_block",
                        date=today_iso,
                        start_minute=990,
                        end_minute=1020,
                        name="Workout",
                        task_type_id=TYPES["Workout"],
                    ),
                ),
            ],
        )
        good_question = dict(
            kind="single",
            prompt="Reading overlaps 16:00–16:30. Pick a free slot:",
            choices=[
                dict(
                    label="16:30–17:00",
                    command=dict(
                        action="create_planned_block",
                        date=today_iso,
                        start_minute=990,
                        end_minute=1020,
                        name="Workout",
                        task_type_id=TYPES["Workout"],
                    ),
                ),
                dict(
                    label="17:00–17:30",
                    command=dict(
                        action="create_planned_block",
                        date=today_iso,
                        start_minute=1020,
                        end_minute=1050,
                        name="Workout",
                        task_type_id=TYPES["Workout"],
                    ),
                ),
            ],
        )
        model = FixtureModel(
            steps=[
                dict(tool="read_activity", args=dict(lane="planned", when=today_iso)),
                dict(tool="ask_user", args=bad_question),
                dict(tool="ask_user", args=good_question),
            ]
        )
        monkeypatch.setattr(assistant_agent, "create_models", lambda: [model])
        run1 = str(uuid4())
        events = decode(
            client.post(
                path + "/messages",
                json=dict(
                    run_id=run1,
                    message="Plan Workout 16:00 to 16:30",
                    screen=dict(page="day", date=today_iso),
                    capabilities=suite.DAY_CAPS,
                    tracking_mode="review_later",
                ),
            ).raise_for_status()
        )
        assert events[-1][0] == "completed"
        asked = [data["ask_user"] for _, data in events if data.get("ask_user")][0]
        assert asked["options"] == ["16:30–17:00", "17:00–17:30"]
        assert asked["direct_actions"] is True


def test_keep_unchanged_choice_executes_with_zero_llm_calls(monkeypatch):
    tomorrow_iso = suite.date(1).isoformat()
    with isolated_client(NOW.isoformat()) as (client, engine):
        client.headers["X-Timebox-Protocol"] = "activity-online-v1"
        monkeypatch.setattr(get_settings(), "subq_api_key", None)
        suite.setup_fixture("DP2", client, engine)
        before = snapshot(engine)
        key = client.post(
            "/assistant/conversations",
            json=dict(surface="ambient", capabilities=suite.DAY_CAPS),
        ).json()["conversation_id"]
        path = f"/assistant/conversations/{key}"
        run1 = str(uuid4())
        monkeypatch.setattr(
            assistant_agent,
            "create_models",
            lambda: [FixtureModel(steps=suite.scripted_turn1(suite.CASES[1]))],
        )
        client.post(
            path + "/messages",
            json=dict(
                run_id=run1,
                message="Move workout to 6 pm",
                screen=dict(page="day", date=tomorrow_iso),
                capabilities=suite.DAY_CAPS,
                tracking_mode="review_later",
            ),
        ).raise_for_status()
        client.post(f"{path}/runs/{run1}/ack").raise_for_status()

        def fail_if_called():
            raise AssertionError("LLM must not be called for keep_unchanged")

        monkeypatch.setattr(assistant_agent, "create_models", fail_if_called)
        events = decode(
            client.post(
                path + "/messages",
                json=dict(
                    run_id=str(uuid4()),
                    message="Keep 16:00–16:45",
                    reply_to=run1,
                    continue_day_scheduling=True,
                    screen=dict(page="day", date=tomorrow_iso),
                    capabilities=suite.DAY_CAPS,
                    tracking_mode="confirm",
                ),
            ).raise_for_status()
        )
        assert events[-1][0] == "completed"
        assert any("unchanged" in data.get("text", "").lower() for k, data in events if k == "text_delta")
        assert snapshot(engine) == before


@pytest.fixture
def options_day(monkeypatch):
    with isolated_client(NOW.isoformat()) as (client, engine):
        client.headers["X-Timebox-Protocol"] = "activity-online-v1"
        monkeypatch.setattr(get_settings(), "subq_api_key", None)
        monkeypatch.setattr(httpx.AsyncClient, "send", lambda *a, **k: pytest.fail("unexpected provider call"))
        key = client.post(
            "/assistant/conversations", json=dict(surface="ambient", capabilities=suite.DAY_CAPS),
        ).raise_for_status().json()["conversation_id"]
        path = f"/assistant/conversations/{key}"

        def send(message, *, steps=None, **data):
            run = str(uuid4())
            model = patch.object(
                assistant_agent, "create_models",
                **(
                    {"return_value": [FixtureModel(steps=steps)]} if steps is not None
                    else {"side_effect": AssertionError("Turn 2 must not call a model")}
                ),
            )
            with model as create_models:
                events = decode(client.post(path + "/messages", json={
                    "run_id": run,
                    "message": message,
                    "screen": dict(page="day", date=TODAY.isoformat()),
                    "capabilities": suite.DAY_CAPS,
                    "tracking_mode": "review_later",
                    **data,
                }).raise_for_status())
            if steps is None:
                create_models.assert_not_called()
            return run, events

        def reply(run, message, **data):
            client.post(f"{path}/runs/{run}/ack").raise_for_status()
            return send(message, reply_to=run, continue_day_scheduling=True, tracking_mode="confirm", **data)

        yield client, engine, send, reply


def ask_range(draft):
    return [dict(tool="ask_user", args=dict(kind="time_range", prompt="When should this go?", draft=draft))]


def asked_question(events):
    assert events[-1][0] == "completed", events
    question, = [data["ask_user"] for _, data in events if "ask_user" in data]
    return question


def test_overlapping_editable_range_previews_then_saves_adjusted_range(options_day):
    client, engine, send, reply = options_day
    suite.setup_fixture("today_conflict", client, engine)
    before = snapshot(engine)
    draft = dict(name="Workout", date=TODAY.isoformat(), start_minute=960, end_minute=990)
    run, events = send("Plan a workout around 4", steps=ask_range(draft))
    question = asked_question(events)
    assert question["direct_actions"] and question["draft"] == draft
    assert snapshot(engine) == before

    selected = dict(draft, start_minute=990, end_minute=1020)
    _, events = reply(run, "Schedule Workout 16:30 to 17:00", selected_range=selected)
    assert events[-1][0] == "completed", events
    result = dict(events)["tracking_result"]
    block_id, = result["planned_block_ids"]
    assert result["status"] == "recorded"
    assert result["block_targets"] == [dict(selected, id=block_id, lane="planned")]
    after = snapshot(engine)
    assert after["blocks"].pop(block_id)[2:4] == (990, 1020)
    assert after["blocks"] == before["blocks"]


def test_direct_range_scheduler_uses_task_visible_only_on_turn_one(options_day):
    client, engine, send, reply = options_day
    suite.setup_fixture("ready_task", client, engine)
    draft = dict(name="Draft report", date=TODAY.isoformat(), start_minute=960, end_minute=1020)
    run, events = send(
        "Schedule this Task", steps=ask_range(dict(draft, task_id=1)),
        screen=dict(page="day", date=TODAY.isoformat(), tasks=[dict(id="1", label=draft["name"])]),
    )
    assert asked_question(events)["direct_actions"]
    _, events = reply(run, "Schedule Draft report 16:00 to 17:00", selected_range=draft)
    assert events[-1][0] == "completed", events
    result = dict(events)["tracking_result"]
    block_id, = result["planned_block_ids"]
    assert result["status"] == "recorded"
    assert snapshot(engine)["blocks"][block_id] == ("planned", "Writing", 960, 1020, None, 1)


def test_bound_track_choice_switches_live_activity_and_undo_restores_it(options_day):
    client, engine, send, reply = options_day
    suite.setup_fixture("DP4", client, engine)
    with Session(engine) as db:
        db.add(TimeBlock(
            lane=BlockLane.actual, task_type_id=TYPES["Reading"],
            start_at=instant(TODAY, 880), activity_source="fixture-reading",
        ))
        db.commit()
    before = snapshot(engine)
    question = dict(kind="single", prompt="Start tracking which activity?", choices=[
        dict(label="Writing", command=dict(action="track_actual", task_type_paths=["Writing"])),
        dict(label="Study", command=dict(action="track_actual", task_type_paths=["Study"])),
    ])
    run, events = send("Switch tracking to Writing or Study", steps=[dict(tool="ask_user", args=question)])
    assert asked_question(events)["direct_actions"]
    assert snapshot(engine) == before

    run, events = reply(run, "Writing")
    assert events[-1][0] == "completed", events
    receipt = dict(events)["tracking_result"]
    assert (receipt["status"], receipt["action"], receipt["undo_available"]) == ("recorded", "switch", True)
    blocks = snapshot(engine)["blocks"].values()
    assert ("actual", "Reading", 880, 900, None, None) in blocks
    assert ("actual", "Writing", 900, None, None, None) in blocks
    assert client.post(f"/assistant/runs/{run}/undo").raise_for_status().json()["status"] == "undone"
    after = snapshot(engine)
    assert Counter(after["blocks"].values()) == Counter(before["blocks"].values())
    assert len(after["journal"]) == len(before["journal"]) + 2


def test_bound_choice_completes_when_slot_is_taken_after_preflight(options_day, monkeypatch):
    client, engine, send, reply = options_day
    suite.setup_fixture("today_conflict", client, engine)
    run, events = send("Plan Workout at 4", steps=suite.scripted_turn1(suite.CASES[0]))
    choice = asked_question(events)["options"][0]
    before = snapshot(engine)
    propose = assistant_changes.propose_command

    def book_slot_then_propose(command, conversation_id, run_id):
        with Session(engine) as db:
            day_id = db.scalar(select(Day.id).where(Day.date == TODAY))
            db.add(TimeBlock(
                day_id=day_id, lane=BlockLane.planned, task_type_id=TYPES["Standup"],
                start_minute=990, end_minute=1020,
            ))
            db.commit()
        return propose(command, conversation_id, run_id)

    monkeypatch.setattr(assistant_changes, "propose_command", book_slot_then_propose)
    run, events = reply(run, choice)
    assert [kind for kind, _ in events] == ["started", "text_delta", "completed"], events
    assert "schedule changed" in dict(events)["text_delta"]["text"]
    after = snapshot(engine)
    assert Counter(after["blocks"].values()) == Counter([
        *before["blocks"].values(), ("planned", "Standup", 990, 1020, None, None),
    ])
    with Session(engine) as db:
        assert db.scalar(select(AssistantAttempt.status).where(AssistantAttempt.run_id == run)) == "completed"
        assert db.scalar(select(AssistantChange.id).where(AssistantChange.run_id == run)) is None


@pytest.mark.parametrize("kind", ["time_range", "time"])
def test_editable_question_rejects_merged_task_type(options_day, kind):
    client, engine, send, _ = options_day
    suite.setup_fixture("DP4", client, engine)
    with Session(engine) as db:
        db.add(TaskType(id=999, name="Old Workout", is_merged=True, merged_into_id=TYPES["Workout"]))
        db.commit()
    if kind == "time_range":
        steps = ask_range(dict(name="Workout", date=TODAY.isoformat(), start_minute=960, end_minute=990, task_type_id=999))
    else:
        steps = [dict(tool="ask_user", args=dict(kind=kind, prompt="When?", template=dict(
            action="create_planned_block", date=TODAY.isoformat(), duration_minutes=30, task_type_id=999,
        )))]
    _, events = send("Plan Workout", steps=[*steps, dict(answer="That Task Type is unavailable.")])
    assert events[-1][0] == "completed", events
    assert not any("ask_user" in data for _, data in events)


def test_fixed_tracking_choice_rejects_an_occupied_recording_slot(options_day):
    client, engine, send, _ = options_day
    suite.setup_fixture("morning_gaps", client, engine)
    question = dict(kind="single", prompt="Which slot should I record?", choices=[
        dict(label="09:00", command=dict(
            action="backfill_actual", date=TODAY.isoformat(), start_minute=540, end_minute=570,
            task_type_paths=["Reading"],
        )),
        dict(label="Leave alone", command=dict(action="keep_unchanged")),
    ])
    _, events = send("Log 30 minutes of Reading", steps=[
        dict(tool="ask_user", args=question), dict(answer="That slot is occupied."),
    ])
    assert events[-1][0] == "completed", events
    assert not any("ask_user" in data for _, data in events)


def test_time_template_accepts_picker_time_with_zero_seconds():
    case = next(case for case in suite.CASES if case["id"] == "DO05")
    with patch.object(httpx.AsyncClient, "send", side_effect=AssertionError("unexpected provider call")):
        report = suite.run_case(dict(case, reply=dict(message="18:00:00")))
    assert not report["failures"], report


@pytest.mark.parametrize("args", [
    ["--provider", "chatgpt_plan"],
    ["--provider", "openai", "--model", "gpt-6.3-astra"],
    ["--provider", "openrouter", "--model", "openai/GPT-6.3-ASTRA"],
])
def test_benchmark_expensive_model_requires_explicit_opt_in(monkeypatch, capsys, args):
    argv = ["day_option_benchmark", "--case", "DO01", *args]
    monkeypatch.setattr("sys.argv", argv)
    with patch.object(suite, "run_case", return_value={"failures": []}) as run_case:
        with pytest.raises(SystemExit) as error:
            suite.main()
        assert error.value.code == 2
        assert "Refusing to run expensive model (gpt-6.3-astra) without --allow-expensive" in capsys.readouterr().err
        run_case.assert_not_called()

        monkeypatch.setattr("sys.argv", [*argv, "--allow-expensive"])
        assert suite.main() == 0
        run_case.assert_called_once()
