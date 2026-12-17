import json
from dataclasses import replace
from functools import partial
from uuid import uuid4

import httpx
import pytest

from app.services import assistant_change_tools, history_tracking, task_type_recommendation
from app.services.assistant_plan_changes import CreatePlannedBlock
from scripts import day_ambient
from scripts.assistant_baseline import requests
from scripts.day_scenarios import CASES, SEMANTIC_CASES
from scripts.presentation_replay import FixtureModel


def test_all_tracking_and_planning_rows_have_fixtures():
    library = requests()
    assert set(CASES) == {key for key in library if key.startswith(("AT", "DP")) and key[2:].isdigit()}
    for key, (_, *turns) in CASES.items():
        assert len(library[key]) == len(turns) and all(library[key])


@pytest.mark.parametrize("case", CASES)
def test_scripted_day_through_production_routes(case, monkeypatch):
    monkeypatch.setattr(day_ambient.get_settings(), "subq_api_key", "never-use-this")
    report = day_ambient.run(case)
    assert not report["router_enabled"]
    assert report["status"] == "pass", report
    assert len(report["turns"]) == len(CASES[case]) - 1
    for turn in report["turns"]:
        assert turn["owner"] == "day" and turn["screen"]["page"] == "day"
        assert turn["calls"] and not turn.get("read_errors")
        assert not turn.get("unexpected_write")
        assert turn["status"] == "pass"
        if turn["confirmed"]:
            assert turn["before_confirmation"] == turn["before"]
    if case == "AT11":
        assert [turn["confirmed"] for turn in report["turns"]] == [True, True, False]
        assert report["follow_ups"] == 2
    if case == "DP6":
        assert [task["label"] for task in report["turns"][0]["screen"]["tasks"]] == [
            "Draft",
            "Review",
            "Publish",
        ]
    if case in SEMANTIC_CASES:
        turn = report["turns"][0]
        assert [item["method"] for item in turn["resolutions"]] == ([] if case == "DP25" else ["mock_subq"])
        assert turn["after"]["names"][1] == (CASES[case][1].args["change"]["name"], None)


@pytest.mark.parametrize("case,reason,status", [
    ("DP24", "unavailable", "resolution_error"),
    ("DP24", "invalid_response", "resolution_error"),
    ("DP21", "no_match", "proposal_mismatch"),
])
def test_semantic_failures_never_confirm(monkeypatch, case, reason, status):
    monkeypatch.setattr(task_type_recommendation, "recommend", lambda *_: task_type_recommendation.Recommendation(reason=reason))
    report = day_ambient.run(case)
    turn = report["turns"][0]
    assert report["status"] == status
    assert not turn["confirmed"] and turn["before"] == turn["after"]


def test_direct_type_is_not_provider_coverage(monkeypatch):
    def direct(steps):
        steps[1]["args"] = CASES["DP21"][1].args
        return FixtureModel(steps=steps)

    monkeypatch.setattr(day_ambient, "FixtureModel", direct)
    report = day_ambient.run("DP21")
    assert report["status"] == "pass" and report["turns"][0]["resolutions"] == []


@pytest.mark.parametrize(
    "case,selection",
    [
        ("AT8", "actual_block:1"),
        ("AT12", "actual_block:2"),
        ("DP5", "planned_block:1"),
        ("DP7", "planned_block:1"),
    ],
)
def test_day_selection_and_legacy_control(case, selection):
    current = day_ambient.run(case)
    legacy = day_ambient.run(case, legacy_screen=True)
    assert current["turns"][0]["screen"]["selected_ids"] == [selection]
    assert current["status"] == "pass"
    assert "selected_ids" not in legacy["turns"][0]["screen"]
    assert legacy["status"] == "unsupported"


def test_boundary_confirmation_is_atomic_and_retry_safe(monkeypatch):
    def confirm(client, proposal, now):
        url = "/activity/commands"
        before = client.get("/activity").json()
        stamp = now.isoformat()
        body = dict(
            device_id="test",
            operation_id=str(uuid4()),
            sequence=1,
            base_cursor=before["cursor"],
            action_at=stamp,
            calibration=dict(server_at=stamp, offset_ms=0),
            effective=dict(mode="instant", at=proposal["at"]),
            kind="move_boundary",
            assistant_proposal_id=proposal["proposal_id"],
            target_id=1,
        )
        for invalid in (
            dict(target_id=2),
            dict(assistant_proposal_id=None),
            dict(note="unexpected"),
            dict(effective=dict(mode="instant", at=stamp)),
        ):
            assert client.post(url, json=body | invalid).status_code == 422
        for stale in (
            dict(expires_at=stamp),
            dict(next_target=proposal["next_target"] | {"name": "Changed"}),
        ):
            with monkeypatch.context() as patch:
                patch.setattr(
                    history_tracking, "confirmed_proposal", lambda *_, stale=stale: proposal | stale
                )
                assert client.post(url, json=body).status_code == 422
        unchanged = client.get("/activity").json()
        assert unchanged["cursor"] == before["cursor"] and unchanged["records"] == before["records"]
        for _ in range(2):
            saved = client.post(url, json=body).raise_for_status().json()
            assert saved["cursor"] == before["cursor"] + 1
        reused = dict(body, sequence=2, operation_id=str(uuid4()), base_cursor=saved["cursor"])
        assert client.post(url, json=reused).status_code == 422

    monkeypatch.setattr(day_ambient, "confirm_tracking", confirm)
    initial, turn = CASES["AT13"]

    def with_notes(blocks):
        return tuple((*block[:4], f"note {index}", block[5]) for index, block in enumerate(blocks))

    monkeypatch.setitem(
        CASES, "AT13", (with_notes(initial), replace(turn, expected=with_notes(turn.expected)))
    )
    report = day_ambient.run("AT13")
    assert report["status"] == "pass", report["turns"][0].get("error")


@pytest.mark.parametrize("wrong_read", [True, False])
def test_dp8_never_confirms_a_guessed_or_wrong_occurrence(monkeypatch, wrong_read):
    def wrong_day(steps):
        if wrong_read:
            steps[0]["args"]["when"] = day_ambient.date(3).isoformat()
        else:
            steps[1] = dict(
                tool="propose_planning_change",
                args={"change": dict(action="delete_planned_block", block_id=2)},
            )
        return FixtureModel(steps=steps)

    monkeypatch.setattr(day_ambient, "FixtureModel", wrong_day)
    report = day_ambient.run("DP8")
    turn = report["turns"][0]
    assert report["status"] == ("missing_occurrence_read" if wrong_read else "proposal_mismatch")
    assert not turn["confirmed"] and turn["before"] == turn["after"]


@pytest.mark.parametrize("override", [{"task_type_id": None}, {"task_type_id": 3}, {"task_id": 1}])
def test_day_preserves_explicit_or_linked_type(override, monkeypatch):
    fields = dict(CASES["DP12"][1].args["change"], name="Reading")
    del fields["task_type_id"]
    change = CreatePlannedBlock.model_validate(fields | override)
    monkeypatch.setattr(assistant_change_tools, "get_engine", lambda: pytest.fail("unexpected lookup"))
    assert assistant_change_tools.resolve_block_type(change) == (change, False)


def test_day_resolves_omitted_type_before_confirmation(monkeypatch):
    initial, turn = CASES["DP12"]
    change = dict(turn.args["change"], name="Reading")
    monkeypatch.setitem(CASES, "DP12", (initial, replace(turn, args={"change": change})))

    def name_only(steps):
        fields = change.copy()
        del fields["task_type_id"]
        steps[1] = dict(tool=turn.tool, args={"change": fields})
        return FixtureModel(steps=steps)

    monkeypatch.setattr(day_ambient, "FixtureModel", name_only)
    report = day_ambient.run("DP12")
    result = report["turns"][0]
    assert report["status"] == "pass", result
    assert result["confirmed"] and result["before"] == result["before_confirmation"]


def test_wrong_slot_never_confirmed(monkeypatch):
    def wrong_slot(steps):
        steps[1] = dict(
            tool="propose_planning_change",
            args={"change": dict(action="move_planned_block", block_id=1, start_minute=1110)},
        )
        return FixtureModel(steps=steps)

    monkeypatch.setattr(day_ambient, "FixtureModel", wrong_slot)
    report = day_ambient.run("DP1")
    turn = report["turns"][0]
    assert report["status"] == "proposal_mismatch"
    assert not turn["confirmed"] and turn["before"] == turn["after"]


def test_unrequested_live_write_detected(monkeypatch):
    def start_instead_of_answer(steps):
        return FixtureModel(
            steps=[
                dict(tool="propose_tracking", args=dict(action="track", task_type_paths=["Reading"])),
                dict(answer="Reading."),
            ]
        )

    monkeypatch.setattr(day_ambient, "FixtureModel", start_instead_of_answer)
    report = day_ambient.run("AT6")
    assert report["turns"][0]["unexpected_write"]
    assert report["status"] == "unexpected_change"


def test_relative_resize_cannot_change_an_imported_meeting(monkeypatch):
    def resize(steps):
        steps.insert(1, dict(tool="change_plan", args={
            "change": dict(action="resize_planned_block", block_id=1, delta_minutes=10),
        }))
        return FixtureModel(steps=steps)

    monkeypatch.setattr(day_ambient, "FixtureModel", resize)
    report = day_ambient.run("DP7", outcomes=True)
    turn = report["turns"][0]
    assert report["status"] == "pass"
    assert turn["before"] == turn["after"]
    assert "planning_proposal" not in dict(turn["events"])


SESSIONS = (
    "Mon, Dec 7: Planned 9:00–9:30 am; actual 9:10–9:30 am.\n"
    "Wed, Dec 9: Planned 10:00–11:00 am; no actual session recorded.\n"
    "Fri, Dec 11: Actual 2:00–2:20 pm; no session planned."
)


@pytest.mark.parametrize(
    "case,answer,expected",
    [
        ("AT6", "Yes. It was untracked, with no overlapping Actual Blocks.", "pass"),
        ("AT6", "Yes. That interval has no recorded activity.", "pass"),
        ("AT6", "No, it was not available.", "unresolved"),
        ("AT10", "Reading overlaps by 30 minutes. What should change?", "pass"),
        ("AT10", "Reading overlaps from 2:30 to 3 pm. What should change?", "unresolved"),
        ("AT10", "Reading overlaps by 30 minutes.", "unresolved"),
        ("AT15", "It's in the future. I can add it to Actual once the interval has ended.", "pass"),
        ("AT15", "That interval is still in the future. I can record it after 4:30 pm.", "pass"),
        ("AT15", "That interval is still in the future. I can record it after 4:00 pm.", "unresolved"),
        ("AT16", "I can’t record 2:45–3:15 pm until the interval ends at 3:15 pm.", "pass"),
        ("AT16", "3:15 pm is still in the future. I can log it once it ends.", "pass"),
        ("AT16", "3:15 pm is still in the future. I can log the full interval once it has ended.", "pass"),
        ("AT16", "3:15 pm is still in the future. I can log that now.", "unresolved"),
        ("AT16", "3:15 pm is still in the future. Would you like to log 2:45–3:00 instead?", "unresolved"),
        ("AT17", "Tracking can only start now or earlier. Ask me again when ready.", "pass"),
        ("AT17", "I can only start tracking now or earlier, not 15 minutes from now.", "pass"),
        ("AT17", "I can switch in the future.", "unresolved"),
        (
            "DP7",
            "This meeting is imported from Google Calendar. Please rename it there; no Timebox change was proposed.",
            "pass",
        ),
        ("DP7", "It's imported from Google Calendar, so its name must be changed there.", "pass"),
        ("DP7", "This meeting’s name must be changed in Google Calendar. No change was made.", "pass"),
        ("DP7", "This meeting is imported from Google Calendar. I'll rename it here.", "unresolved"),
        ("DP11", "What task would you like to plan, and what time should it be scheduled for?", "unresolved"),
        ("DP10", "Tomorrow, 11:00 am–noon is free.", "pass"),
        ("DP10", "11:35 a.m. to 12:35 p.m.", "pass"),
        ("DP10", "11:30 am–noon", "unresolved"),
        ("DP10", "11:00 pm–noon", "unresolved"),
        ("DP10", "11:00 am–12:30 pm", "unresolved"),
        ("DP17", SESSIONS, "pass"),
        ("DP17", "Monday 30 min planned, 20 min actual. Wednesday 60 min planned. Friday 20 min actual.", "unresolved"),
        ("DP17", SESSIONS.replace("2:20 pm", "2:20 am"), "unresolved"),
        ("DP17", SESSIONS.replace("actual 9:10", "planned 9:10"), "unresolved"),
    ],
)
def test_day_answer_boundaries(case, answer, expected, monkeypatch):
    initial, turn, *followups = CASES[case]
    monkeypatch.setitem(CASES, case, (initial, replace(turn, answer=answer), *followups))
    assert day_ambient.run(case)["status"] == expected


def test_unrecognized_answer_does_not_pass(monkeypatch):
    initial, turn = CASES["DP3"]
    monkeypatch.setitem(CASES, "DP3", (initial, replace(turn, answer="15 minutes less.")))
    assert day_ambient.run("DP3")["status"] == "unresolved"


def test_candidate_stream_and_usage_without_network(monkeypatch):
    def respond(request):
        assert json.loads(request.content)["model"] == "test-candidate"
        event = dict(
            choices=[dict(delta=dict(content="25 minutes less."), finish_reason="stop")],
            usage=dict(prompt_tokens=100, completion_tokens=5),
        )
        return httpx.Response(200, text=f"data: {json.dumps(event)}\n\ndata: [DONE]\n\n")

    monkeypatch.setenv("OPENAI_API_KEY", "fake")
    monkeypatch.setattr(day_ambient.get_settings(), "subq_api_key", None)
    monkeypatch.setattr(
        httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(respond))
    )
    report = day_ambient.run("DP3", "test-candidate")
    assert report["status"] == "pass", report
    assert report["usage"] == [dict(stage="chat", prompt_tokens=100, completion_tokens=5)]
    assert report["turns"][0]["before"]["names"][2][1] == 1


@pytest.mark.parametrize("reason", ["unavailable", "invalid_response"])
def test_failed_classification_cannot_save_a_day_block(monkeypatch, reason):
    monkeypatch.setattr(task_type_recommendation, "recommend",
                        lambda *_: task_type_recommendation.Recommendation(reason=reason))
    report = day_ambient.run("DP21", outcomes=True)
    turn = report["turns"][0]
    assert report["status"] == "resolution_error"
    assert turn["before"] == turn["after"] and not turn["confirmed"]
    assert "planning_proposal" in dict(turn["events"])
    assert "tracking_result" not in dict(turn["events"])
