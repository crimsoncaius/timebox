from collections import Counter
from datetime import timedelta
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
from app.services import assistant_agent, assistant_changes, assistant_day_options, assistant_storage
from app.services.assistant_sessions import conversations
from scripts import day_option_benchmark as suite
from scripts.assistant_baseline import NOW, TODAY
from scripts.day_ambient import snapshot
from scripts.day_scenarios import TYPES, setup
from scripts.presentation_eval import isolated_client
from scripts.presentation_fixtures import instant
from scripts.presentation_replay import FixtureModel
from tests.test_activity_api import command
from tests.test_assistant import decode

LEGACY_DAY_CAPS = [cap for cap in suite.DAY_CAPS if cap != "day_option_actions_v1"]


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


def ask_about_block(send, lane, label, action, alternative=None, *, include_text=False):
    choices = [
        dict(label=label, command=action),
        alternative or dict(label="Keep it", command=dict(action="keep_unchanged")),
    ]
    run, events = send("Change my Reading session", steps=[
        dict(tool="read_activity", args=dict(lane=lane, when=TODAY.isoformat(), include_text=include_text)),
        dict(tool="ask_user", args=dict(kind="single", prompt="Which session?", choices=choices)),
    ])
    assert asked_question(events)["direct_actions"]
    assert "block_guard" not in str(events)
    return run


def reload_ambient(client, capabilities):
    conversations.items.clear()
    key = client.post("/assistant/conversations", json=dict(
        surface="ambient", capabilities=capabilities,
    )).raise_for_status().json()["conversation_id"]
    path = f"/assistant/conversations/{key}"
    return path, client.get(path).raise_for_status().json()


def plan_steps(change):
    return [
        dict(tool="read_activity", args=dict(lane="planned", when=TODAY.isoformat())),
        dict(tool="change_plan", args=dict(change=change)),
        dict(answer="Review your change."),
    ]


@pytest.mark.parametrize(("label", "change", "expected_starts"), [
    ("Remove Reading", dict(action="delete_planned_block", block_id=1), []),
    ("Move Reading to 17:00", dict(action="move_planned_block", block_id=1, start_minute=1020), [1020]),
])
def test_older_day_client_resuming_a_direct_choice_reviews_existing_plan(options_day, label, change, expected_starts):
    client, engine, send, reply = options_day
    suite.setup_fixture("today_conflict", client, engine)
    run = ask_about_block(send, "planned", label, change)
    before = client.get(f"/days/{TODAY}").raise_for_status().json()["planned_blocks"]

    _, saved = reload_ambient(client, LEGACY_DAY_CAPS)
    pending = saved["attempts"][-1]
    assert pending["run_id"] == run and pending["ask_user"]["options"][0] == label
    _, events = reply(run, label, capabilities=LEGACY_DAY_CAPS, steps=plan_steps(change))
    assert events[-1][0] == "completed", events
    assert "confirmation_required" in dict(events) and "tracking_result" not in dict(events)
    proposal = dict(events)["planning_proposal"]
    assert proposal["action"] == change["action"]
    assert client.get(f"/days/{TODAY}").raise_for_status().json()["planned_blocks"] == before
    url = f"/assistant/planning-proposals/{proposal['proposal_id']}/confirm"
    assert client.post(url).raise_for_status().json()["status"] == "applied"
    after = client.get(f"/days/{TODAY}").raise_for_status().json()["planned_blocks"]
    assert [block["start_minute"] for block in after] == expected_starts


def test_older_day_client_can_still_schedule_one_new_block_from_a_range(options_day):
    client, engine, send, reply = options_day
    suite.setup_fixture("today_conflict", client, engine)
    before = snapshot(engine)
    draft = dict(name="Workout", date=TODAY.isoformat(), start_minute=990, end_minute=1020)
    run, events = send("Plan a workout after Reading", steps=ask_range(draft))
    assert asked_question(events)["direct_actions"]
    change = dict(draft, action="create_planned_block", date=dict(kind="absolute", date=draft["date"]),
                  task_type_id=TYPES["Workout"])
    answer, events = reply(run, "Schedule Workout 16:30 to 17:00", capabilities=LEGACY_DAY_CAPS,
                           selected_range=draft, steps=plan_steps(change))
    assert events[-1][0] == "completed" and "tool_started" in dict(events), events
    result = dict(events)["tracking_result"]
    assert result["undo_available"] and result["block_targets"] == [
        dict(draft, id=result["planned_block_ids"][0], lane="planned"),
    ]
    assert client.post(f"/assistant/runs/{answer}/undo").raise_for_status().json()["status"] == "undone"
    assert snapshot(engine) == before


def test_completed_internal_handoff_consumes_the_ambient_day_question(options_day):
    client, engine, send, reply = options_day
    suite.setup_fixture("today_conflict", client, engine)
    run = ask_about_block(send, "planned", "Remove Reading", dict(action="delete_planned_block", block_id=1))
    before = client.get(f"/days/{TODAY}").raise_for_status().json()["planned_blocks"]
    answer, events = reply(run, "Compare Reading with my goals instead. Keep everything.", steps=[
        dict(tool="handoff_to_internal", args={}),
        dict(answer="Your plan is unchanged."),
    ])
    assert events[-1][0] == "completed" and "tracking_result" not in dict(events), events
    internal = dict(events)["handoff"]["conversation_id"]
    client.post(f"/assistant/conversations/{internal}/runs/{answer}/ack").raise_for_status()
    path, saved = reload_ambient(client, suite.DAY_CAPS)
    assert saved["attempts"][-1]["run_id"] == run
    assert saved["handoffs"][-1]["run_id"] == answer and saved["handoffs"][-1]["status"] == "completed"
    assert client.get(f"/days/{TODAY}").raise_for_status().json()["planned_blocks"] == before

    stale = client.post(path + "/messages", json=dict(
        run_id=str(uuid4()), reply_to=run, message="Remove Reading", capabilities=suite.DAY_CAPS,
        screen=dict(page="day", date=TODAY.isoformat()), tracking_mode="confirm", continue_day_scheduling=True,
    ))
    assert stale.status_code == 409
    assert "question is no longer current" in stale.json()["detail"]
    assert client.get(path).raise_for_status().json()["attempts"] == saved["attempts"]
    assert client.get(f"/days/{TODAY}").raise_for_status().json()["planned_blocks"] == before

    fresh = ask_about_block(send, "planned", "Remove Reading", dict(action="delete_planned_block", block_id=1))
    _, events = reply(fresh, "Remove Reading")
    assert dict(events)["tracking_result"]["undo_available"]
    assert not client.get(f"/days/{TODAY}").raise_for_status().json()["planned_blocks"]


def test_older_handoff_finishing_late_keeps_a_newer_day_question_answerable(options_day):
    client, engine, send, reply = options_day
    suite.setup_fixture("today_conflict", client, engine)
    path, _ = reload_ambient(client, suite.DAY_CAPS)
    key, handoff = path.rsplit("/", 1)[-1], str(uuid4())
    screen = dict(page="day", date=TODAY.isoformat())
    # Another worker is still writing this Internal answer when Day asks its question.
    assistant_storage.begin(key, handoff, "Compare my goals", "test", owner="other", screen=screen)
    internal = assistant_storage.select_owner(key, handoff, "other", "internal", {})
    run = ask_about_block(send, "planned", "Remove Reading", dict(action="delete_planned_block", block_id=1))
    assert assistant_storage.capture(handoff, "Compared.", {}, None, "completed") == "completed"
    assistant_storage.acknowledge(internal, handoff)

    answer, events = reply(run, "Remove Reading")
    assert dict(events)["tracking_result"]["undo_available"], events
    assert client.get(f"/days/{TODAY}").raise_for_status().json()["planned_blocks"] == []
    _, saved = reload_ambient(client, suite.DAY_CAPS)
    assert saved["attempts"][-1]["run_id"] == answer
    assert client.post(f"/assistant/runs/{answer}/undo").raise_for_status().json()["status"] == "undone"
    assert [b["id"] for b in client.get(f"/days/{TODAY}").json()["planned_blocks"]] == [1]


@pytest.mark.parametrize("capabilities", [suite.DAY_CAPS, LEGACY_DAY_CAPS], ids=["current", "legacy"])
def test_closing_the_internal_chat_does_not_reopen_its_day_question(options_day, capabilities):
    client, engine, send, reply = options_day
    suite.setup_fixture("today_conflict", client, engine)
    run = ask_about_block(send, "planned", "Remove Reading", dict(action="delete_planned_block", block_id=1))
    _, events = reply(run, "Compare Reading with my goals instead. Keep everything.", steps=[
        dict(tool="handoff_to_internal", args={}), dict(answer="Your plan is unchanged."),
    ])
    # The Internal response is neither acknowledged nor kept open.
    internal = dict(events)["handoff"]["conversation_id"]
    client.delete(f"/assistant/conversations/{internal}").raise_for_status()
    before = snapshot(engine)
    path, saved = reload_ambient(client, capabilities)

    stale = client.post(path + "/messages", json=dict(
        run_id=str(uuid4()), reply_to=run, message="Remove Reading", capabilities=capabilities,
        screen=dict(page="day", date=TODAY.isoformat()), tracking_mode="confirm", continue_day_scheduling=True,
    ))
    assert stale.status_code == 409
    assert snapshot(engine) == before
    assert reload_ambient(client, capabilities)[1]["attempts"] == saved["attempts"]


def restore_legacy_options(engine, run):
    """Reopen a persisted question with the private binding shape from before block guards."""
    with Session(engine) as db:
        attempt = db.scalar(select(AssistantAttempt).where(AssistantAttempt.run_id == run))
        inputs = attempt.context_inputs
        bindings = inputs["day_option_bindings"]
        choices = {
            label: {key: value for key, value in entry.items() if key != "block_guard"}
            for label, entry in bindings["choices"].items()
        }
        assert choices != bindings["choices"]
        attempt.context_inputs = {**inputs, "day_option_bindings": {**bindings, "choices": choices}}
        db.commit()
    conversations.items.clear()


def correct_recording(client, block_id, end, **fields):
    current = client.get("/activity").raise_for_status().json()
    target = next(row for row in current["records"] if row["id"] == block_id)
    # Sync an edit from another device before the reply, keeping journal order unambiguous on the frozen clock.
    body = command(current, "edit", device="other-client", sequence=current["cursor"] + 1,
                   action_at=(NOW - timedelta(seconds=1)).isoformat(), target_id=block_id,
                   effective=dict(mode="range", at=target["start_at"], end=instant(TODAY, end).isoformat()), **fields)
    result = client.post("/activity/commands", json=body).raise_for_status().json()
    assert result["acknowledgement"]["outcome"] == "applied"


def ask_about_recordings(send):
    return ask_about_block(
        send, "actual", "Morning (09:00–09:30)", dict(action="edit_actual", actual_block_id=1, end_minute=560),
        dict(label="Afternoon (13:00–13:30)", command=dict(action="edit_actual", actual_block_id=2, end_minute=800)),
    )


@pytest.mark.parametrize(("end", "fields"), [
    (600, dict(task_type_id=TYPES["Writing"], name="Invoice checks")),
    (615, {}),
    (570, dict(task_type_id=TYPES["Writing"])),
    (570, dict(name="Invoice checks")),
])
def test_recording_choice_reviews_the_corrected_activity(options_day, end, fields):
    client, engine, send, reply = options_day
    suite.setup_fixture("AT14", client, engine)
    run = ask_about_recordings(send)
    correct_recording(client, 1, end, **fields)
    before = client.get("/activity").raise_for_status().json()
    morning = next(row for row in before["records"] if row["id"] == 1)
    conversations.items.clear()
    answer, events = reply(run, "Morning (09:00–09:30)")
    assert [kind for kind, _ in events] == [
        "started", "confirmation_required", "tracking_proposal", "text_delta", "completed",
    ], events
    target = dict(events)["tracking_proposal"]["target"]
    assert target["id"] == morning["id"] and target["name"] == morning["name"]
    assert target["task_type"]["id"] == morning["task_type_id"]
    assert target["end_at"] == morning["end_at"]
    after = client.get("/activity").raise_for_status().json()
    assert (after["records"], after["cursor"]) == (before["records"], before["cursor"])
    assert client.post(f"/assistant/runs/{answer}/undo").status_code == 409


def test_recording_choice_and_undo_preserve_unrelated_corrections(options_day):
    client, engine, send, reply = options_day
    suite.setup_fixture("AT14", client, engine)
    run = ask_about_recordings(send)
    correct_recording(client, 2, 825, name="Revised afternoon")
    correct_recording(client, 1, 570, note="Keep my note")
    before = snapshot(engine)
    answer, events = reply(run, "Morning (09:00–09:30)")
    assert dict(events)["tracking_result"]["undo_available"]
    saved = snapshot(engine)
    assert saved["blocks"][1] == ("actual", "Reading", 540, 560, "Keep my note", None)
    assert saved["blocks"][2] == before["blocks"][2]
    assert saved["names"] == before["names"]
    assert client.post(f"/assistant/runs/{answer}/undo").raise_for_status().json()["status"] == "undone"
    assert snapshot(engine)["blocks"] == before["blocks"]


def test_recording_choice_does_not_reinterpret_clock_times_in_a_new_zone(options_day):
    client, engine, send, reply = options_day
    suite.setup_fixture("AT14", client, engine)
    run = ask_about_recordings(send)
    client.put("/activity/reporting-timezone", json={"timezone": "Asia/Bangkok"}).raise_for_status()
    before = snapshot(engine)
    _, events = reply(run, "Morning (09:00–09:30)")
    assert "tracking_proposal" in dict(events) and "tracking_result" not in dict(events)
    assert snapshot(engine) == before


def test_recording_choice_rechecks_the_type_id_when_a_path_is_reused(options_day):
    client, engine, send, reply = options_day
    suite.setup_fixture("AT14", client, engine)
    client.patch(f"/task-types/{TYPES['Reading']}", json={"name": "reading"}).raise_for_status()
    run = ask_about_recordings(send)
    client.patch(f"/task-types/{TYPES['Reading']}", json={"name": "Books"}).raise_for_status()
    client.patch(f"/task-types/{TYPES['Writing']}", json={"name": "Reading"}).raise_for_status()
    correct_recording(client, 1, 570, task_type_id=TYPES["Writing"])
    before = snapshot(engine)
    assert before["blocks"][1][1] == "reading"
    _, events = reply(run, "Morning (09:00–09:30)")
    assert "tracking_proposal" in dict(events) and "tracking_result" not in dict(events)
    assert snapshot(engine) == before


def test_older_recording_choice_without_original_type_id_requires_review(options_day):
    client, engine, send, reply = options_day
    suite.setup_fixture("AT14", client, engine)
    run = ask_about_recordings(send)
    restore_legacy_options(engine, run)
    before = snapshot(engine)
    _, events = reply(run, "Morning (09:00–09:30)")
    assert "tracking_proposal" in dict(events) and "tracking_result" not in dict(events)
    assert snapshot(engine) == before


def test_recording_choice_cannot_edit_a_formerly_linked_actual_block(options_day):
    client, engine, send, reply = options_day
    setup("DP3", client, engine)
    run = ask_about_block(send, "actual", "Morning", dict(action="edit_actual", actual_block_id=2, end_minute=625))
    correct_recording(client, 2, 635, planned_block_id=None)
    before = snapshot(engine)
    assert before["names"][2][1] is None
    _, events = reply(run, "Morning")
    assert "tracking_proposal" in dict(events) and "tracking_result" not in dict(events)
    assert snapshot(engine) == before


@pytest.mark.parametrize(("old_note", "new_note", "include_text"), [
    (None, "Added on another device", False),
    ("Private note", "Revised note", False),
    ("x" * 2000 + " first", "x" * 2000 + " revised", True),
    ("Private note", None, False),
], ids=["added", "changed", "beyond-text-limit", "cleared"])
def test_removal_choice_requires_review_after_a_note_change(options_day, old_note, new_note, include_text):
    client, engine, send, reply = options_day
    suite.setup_fixture("today_conflict", client, engine)
    path = f"/days/{TODAY}/blocks/1"
    if old_note:
        client.patch(path, json={"note": old_note}).raise_for_status()
    run = ask_about_block(
        send, "planned", "Remove Reading", dict(action="delete_planned_block", block_id=1), include_text=include_text,
    )
    client.patch(path, json={"note": new_note}).raise_for_status()
    before = snapshot(engine)
    conversations.items.clear()
    answer, events = reply(run, "Remove Reading")
    assert [kind for kind, _ in events] == [
        "started", "confirmation_required", "planning_proposal", "text_delta", "completed",
    ], events
    assert snapshot(engine) == before
    assert client.get(f"/days/{TODAY}").json()["planned_blocks"][0]["note"] == new_note
    assert client.post(f"/assistant/runs/{answer}/undo").status_code == 409
    proposal = dict(events)["planning_proposal"]
    assert proposal["action"] == "delete_planned_block"
    client.patch(path, json={"note": "Yet another change"}).raise_for_status()
    url = f"/assistant/planning-proposals/{proposal['proposal_id']}/confirm"
    assert client.post(url).raise_for_status().json()["status"] == "stale"
    assert snapshot(engine)["blocks"][1][4] == "Yet another change"


def test_older_removal_choice_without_private_note_guard_requires_review(options_day):
    client, engine, send, reply = options_day
    suite.setup_fixture("today_conflict", client, engine)
    note = "Keep this note private"
    client.patch(f"/days/{TODAY}/blocks/1", json={"note": note}).raise_for_status()
    remove = dict(action="delete_planned_block", block_id=1)
    run = ask_about_block(send, "planned", "Remove Reading", remove)
    with Session(engine) as db:
        attempt = db.scalar(select(AssistantAttempt).where(AssistantAttempt.run_id == run))
        conversation = attempt.conversation_id
        inputs = attempt.context_inputs
        bindings = inputs["day_option_bindings"]
        guard = bindings["choices"]["Remove Reading"]["block_guard"]
        assert guard and note not in str((inputs, attempt.snapshots))
        assert guard not in str((inputs["messages"], inputs["ask_user"], attempt.snapshots))
    transcript = client.get(f"/assistant/conversations/{conversation}").raise_for_status().text
    assert note not in transcript and guard not in transcript and "day_option_bindings" not in transcript
    restore_legacy_options(engine, run)
    _, events = reply(run, "Remove Reading")
    assert "confirmation_required" in dict(events) and "tracking_result" not in dict(events)
    assert snapshot(engine)["blocks"][1][4] == note
    proposal_id = dict(events)["planning_proposal"]["proposal_id"]
    result = client.post(f"/assistant/planning-proposals/{proposal_id}/confirm").raise_for_status().json()
    assert result["status"] == "applied" and not snapshot(engine)["blocks"]


@pytest.mark.parametrize("stage", ["binding", "proposal"])
def test_removal_compares_the_note_from_the_original_read(options_day, monkeypatch, stage):
    client, engine, send, reply = options_day
    suite.setup_fixture("today_conflict", client, engine)
    module, name = ((assistant_day_options, "validate_and_bind") if stage == "binding"
                    else (assistant_changes, "propose_command"))
    original = getattr(module, name)

    def change_note_first(*args, **kwargs):
        client.patch(f"/days/{TODAY}/blocks/1", json={"note": "Just saved"}).raise_for_status()
        return original(*args, **kwargs)

    monkeypatch.setattr(module, name, change_note_first)
    run = ask_about_block(send, "planned", "Remove Reading", dict(action="delete_planned_block", block_id=1))
    _, events = reply(run, "Remove Reading")
    assert "planning_proposal" in dict(events) and "tracking_result" not in dict(events)
    assert snapshot(engine)["blocks"][1][4] == "Just saved"


def test_move_choice_and_undo_keep_a_new_supporting_note(options_day):
    client, engine, send, reply = options_day
    suite.setup_fixture("today_conflict", client, engine)
    run = ask_about_block(send, "planned", "Move Reading", dict(
        action="move_planned_block", block_id=1, start_minute=1020,
    ))
    client.patch(f"/days/{TODAY}/blocks/1", json={"note": "New note"}).raise_for_status()
    before = snapshot(engine)
    answer, events = reply(run, "Move Reading")
    assert dict(events)["tracking_result"]["undo_available"]
    assert snapshot(engine)["blocks"][1][2:5] == (1020, 1050, "New note")
    assert client.post(f"/assistant/runs/{answer}/undo").raise_for_status().json()["status"] == "undone"
    assert snapshot(engine) == before


@pytest.mark.parametrize("note", [None, "Private note"])
def test_removal_choice_still_saves_and_undo_restores_the_original_note(options_day, note):
    client, engine, send, reply = options_day
    suite.setup_fixture("today_conflict", client, engine)
    path = f"/days/{TODAY}/blocks"
    if note:
        client.patch(f"{path}/1", json={"note": note}).raise_for_status()
    run = ask_about_block(send, "planned", "Remove Reading", dict(action="delete_planned_block", block_id=1))
    client.post(path, json=dict(start_minute=1020, end_minute=1050, task_type_id=TYPES["Writing"],
                                note="Keep this too")).raise_for_status()
    before = snapshot(engine)
    conversations.items.clear()
    answer, events = reply(run, "Remove Reading")
    assert dict(events)["tracking_result"]["undo_available"]
    assert snapshot(engine)["blocks"] == {2: before["blocks"][2]}
    assert client.post(f"/assistant/runs/{answer}/undo").raise_for_status().json()["status"] == "undone"
    assert snapshot(engine) == before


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
