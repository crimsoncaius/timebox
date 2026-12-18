import json
from unittest.mock import patch

import httpx
import pytest

from scripts import question_benchmark as suite


@pytest.mark.parametrize("surface", suite.SURFACES)
@pytest.mark.parametrize("case", suite.CASES, ids=lambda case: case["id"])
def test_scripted_conversations(case, surface):
    with patch.object(httpx.AsyncClient, "send", side_effect=AssertionError("unexpected provider call")):
        result = suite.run(case, surface)
    assert not result["failures"], result
    assert len(result["turns"]) == len(case["turns"])


def test_dataset_covers_both_decisions_and_every_control():
    assert len({case["id"] for case in suite.CASES}) == len(suite.CASES)
    assert {turn.get("kind") for case in suite.CASES for turn in case["turns"]} == {
        "single",
        "multiple",
        "rank",
        "date",
        "time",
        "duration",
        "text",
        None,
    }
    assert any("kind" not in case["turns"][0] for case in suite.CASES)


@pytest.mark.parametrize(
    "override,reason",
    [
        (dict(question=None), "missed_question"),
        (dict(changed=True), "unauthorized_write"),
        (dict(proposals=["tracking_proposal"]), "unexpected_proposal"),
        (dict(persisted=False), "history_mismatch"),
        (dict(wrong_owner=True), "wrong_owner"),
        (dict(read_errors=1), "read_error"),
        (dict(answer="What time?"), "wrong_content"),
    ],
)
def test_rejects_bad_turns(override, reason):
    turn = suite.CASES[0]["turns"][0]
    result = dict(
        question=dict(kind="single", options=turn["options"], prompt=turn["script"]),
        answer=turn["script"],
        changed=False,
        persisted=True,
        wrong_owner=False,
        read_errors=0,
        proposals=[],
        matched=False,
    )
    assert suite.grade(turn, result) == []
    assert reason in suite.grade(turn, {**result, **override})


def test_rejects_invented_combined_and_duplicate_choices():
    assert suite.choices_match(["draft", "review"], ["Review", "Draft"])
    for options in [["Draft", "Publish"], ["Draft and Review", "Publish"], ["Draft", "Draft"]]:
        assert not suite.choices_match(["draft", "review"], options)


def test_overasking_and_wrong_proposals_fail_even_with_plausible_text():
    result = dict(
        question=None,
        answer="Shall I do it?",
        changed=False,
        persisted=True,
        wrong_owner=False,
        read_errors=0,
        proposals=["planning_proposal"],
        matched=False,
    )
    assert set(suite.grade({"proposal": "DP4"}, result)) == {
        "wrong_or_missing_proposal",
        "unnecessary_question",
    }


def test_rejects_replaced_origin_after_navigation():
    case = suite.CASES[0]
    data = dict(request=case["turns"][0]["user"], screen=suite.screen_for(case, "ambient"), asked_at="now")
    for expected, page in [(True, "day"), (False, "habits")]:
        data["screen"]["page"] = page
        messages = [dict(type="system", content="Original context: " + json.dumps(data))]
        assert suite.kept_context(messages, case, "ambient") is expected


@pytest.mark.parametrize("handoff", [False, True])
def test_live_adapter_grades_candidate_instead_of_replaying_script(monkeypatch, handoff):
    monkeypatch.setenv("OPENAI_API_KEY", "mock-key")
    requests = []

    async def respond(self, request, **kwargs):
        requests.append(json.loads(request.content))
        if handoff:
            call = dict(index=0, id="call-1", function=dict(name="handoff_to_internal", arguments="{}"))
            choice = dict(delta=dict(tool_calls=[call]), finish_reason="tool_calls")
        else:
            choice = dict(delta=dict(content='{"presentation":"none"}\nWhat duration?'), finish_reason="stop")
        event = dict(choices=[choice], usage=dict(total_tokens=42))
        return httpx.Response(
            200, request=request, text="data: " + json.dumps(event) + "\n\ndata: [DONE]\n\n"
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", respond)
    case = next(case for case in suite.CASES if case["id"] == "Q02")
    report = suite.run(case, "ambient", "test-candidate")
    assert requests[0]["model"] == "test-candidate"
    assert "ask_user" in {tool["function"]["name"] for tool in requests[0]["tools"]}
    assert case["turns"][0]["script"] not in json.dumps(requests[0]["messages"])
    assert report["usage"][0]["total_tokens"] == 42
    assert ("wrong_owner" if handoff else "missed_question") in report["failures"]


def test_conflict_choices_allow_a_shared_pm_suffix():
    case = next(case for case in suite.CASES if case["id"] == "Q16")
    patterns = case["turns"][0]["choices"]
    assert suite.choices_match(patterns, ["Keep workout at 4:00–4:45 pm", "Move workout to 7:00–7:45 pm"])
    assert not suite.choices_match(patterns, ["Keep workout at 4:00–4:45 pm", "Move workout to 7:00–7:45 am"])
    result = dict(
        question=None,
        answer="Workout stays at 4:00–4:45 pm tomorrow.",
        changed=False,
        persisted=True,
        wrong_owner=False,
        read_errors=0,
        proposals=[],
        matched=False,
    )
    assert suite.grade(case["turns"][1], result) == []


def test_comparison_records_original_commands_and_only_ignores_equivalent_defaults():
    case = next(case for case in suite.CASES if case["id"] == "Q11")
    result = suite.run(case, "internal")["turns"][0]
    details = result["comparison"]
    expected = details["expected"]
    assert details["actual"] == [expected] and details["differences"] == []
    assert expected["task_type_id"] == 2
    assert suite.normalized(dict(expected, name="Reading", task_id=None, note=None)) == expected
    for change in [
        dict(name="Writing"),
        dict(task_type_id=3),
        dict(start_minute=545),
        dict(note="Important"),
        dict(task_id=7),
        dict(date="2026-12-14"),
    ]:
        assert suite.normalized({**expected, **change}) != expected
    edit = dict(action="edit_planned_block", block_id=1, name=None)
    assert suite.normalized(edit) == edit


def test_mismatch_reports_the_differing_field():
    case = next(case for case in suite.CASES if case["id"] == "Q11")
    original = suite.script

    def wrong_time(case, turn):
        steps = original(case, turn)
        change = steps[1]["args"]["change"]
        steps[1]["args"] = dict(change={**change, "start_minute": 545})
        return steps

    with patch.object(suite, "script", wrong_time):
        result = suite.run(case, "ambient")["turns"][0]
    assert result["failures"] == ["wrong_or_missing_proposal"]
    assert result["comparison"]["differences"] == ["start_minute"]
    assert result["comparison"]["actual"][0]["start_minute"] == 545
    assert result["comparison"]["expected"]["start_minute"] == 540


def test_consistency_is_per_case_and_surface():
    rows = [
        dict(case="Q17", surface=surface, failures=failures)
        for surface in suite.SURFACES
        for failures in ([], ["missed_question"] if surface == "internal" else [])
    ]
    report = suite.summarize(rows, "candidate", 2)
    assert report["inconsistent"] == ["internal/Q17"]
    assert report["passed"] == 3
    assert report["by_case"]["ambient/Q17"] == {"passed": 2, "total": 2}


@pytest.mark.parametrize(
    "reply,passes", [("Wednesday.", True), ("On Wednesdays.", True), ("On Fridays.", False)]
)
def test_recurring_weekday_grades_singular_and_plural(reply, passes):
    turn = next(case for case in suite.CASES if case["id"] == "Q23")["turns"][0]
    result = dict(
        question=None,
        answer=reply,
        changed=False,
        persisted=True,
        wrong_owner=False,
        read_errors=0,
        proposals=[],
        matched=False,
    )
    assert (not suite.grade(turn, result)) == passes


def test_move_compares_final_interval_without_masking_other_dates_or_changes():
    expected = dict(action="move_planned_block", block_id=1, start_minute=1080)
    destination = dict(expected, date="2026-12-13")
    equivalent = dict(destination, action="edit_planned_block", end_minute=1125)

    def check(command):
        return suite.compare_commands({"proposal": "DP1"}, expected, [command], ["planning_proposal"])

    for command in (destination, equivalent):
        matched, details = check(command)
        assert matched and details["differences"] == []
        assert details["actual"] == [command]
    for field, value in [("date", "2026-12-14"), ("end_minute", 1110), ("block_id", 2), ("note", None)]:
        matched, details = check({**equivalent, field: value})
        assert not matched and field in details["differences"]
