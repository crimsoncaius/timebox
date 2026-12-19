import pytest

from scripts.day_ambient import answer_text, matches_answer, run
from scripts.day_outcomes import EXTRA, decision
from scripts.day_scenarios import CASES


def test_outcome_contracts():
    assert len(EXTRA) + len(CASES) == 200
    assert {decision(case, turn) for case, (_, *turns) in CASES.items() for turn in turns} == {
        "answer",
        "clarify",
        "confirm",
        "reject",
        "execute",
    }


@pytest.mark.parametrize(
    "case", ["DP1", "pair-reading", "complete-writing", "correct-15", "review-walk", "AT3"]
)
def test_day_outcomes(case):
    result = run(case, outcomes=True)
    assert result["status"] == "pass", result["turns"][-1]
    last = result["turns"][-1]
    if last["expected_decision"] == "execute":
        assert last["undo"] == "undone"
        assert not any(k.endswith("_proposal") for k, _ in last["events"])


def test_old_planning_review_is_unnecessary():
    assert run("DP1", baseline=True)["status"] == "unnecessary_confirmation"


def test_report_keeps_saved_state_separate_from_recovery():
    turn = run("add-reading", outcomes=True)["turns"][0]
    assert turn["after"] == turn["before_confirmation"] != turn["before"]
    assert turn["restored"] == turn["before"]


@pytest.mark.parametrize("case,reply,correct", [
    ("negative-reading", "Reading is planned for **4:00–4:30 pm** today.", True),
    ("negative-reading", "Reading is planned from 4 p.m. to 4:30 p.m.", True),
    ("negative-reading", "Reading starts at 16:00.", True),
    ("negative-reading", "Reading is planned for 4:00–4:30 am.", False),
    ("negative-reading", "Reading is planned for 14:00–14:30.", False),
    ("negative-reading", "Reading is planned for 16:00–16:45.", False),
    ("negative-reading", "Reading is planned for 4:00–5:30 pm.", False),
    ("negative-reading", "Reading is planned from 4:00 p.m. to 5:30 p.m.", False),
    ("conflict-walk", "Study is already planned for 22:00–22:30. Would you like another time?", True),
    ("conflict-walk", "Study is already scheduled for 10–10:30 pm. What should I move?", True),
    ("conflict-walk", "Another block overlaps at 22:00. What time instead?", False),
    ("conflict-walk", "Study is planned at 20:00–20:30. What time instead?", False),
    ("conflict-walk", "Study is at 20:00. Walk at 22:00 is free. Book it?", False),
    ("conflict-walk", "Study overlaps.", False),
    ("future-lunch", "I can record Lunch from 19:00 to 19:30 once that interval has ended.", True),
    ("future-walk", "I can’t record 16:00–16:30 yet because that interval hasn’t ended.", True),
    ("future-walk", "That’s in the future. I can record it now.", False),
    ("future-walk", "I can record it after 16:00.", False),
])
def test_day_reply_meaning(case, reply, correct):
    assert matches_answer(case, EXTRA[case].turn, reply) is correct


def test_only_visible_reply_is_graded():
    events = [("text_delta", {"text": "Study overlaps. What time instead?"}),
              ("answer_reset", {}), ("text_delta", {"text": "No conflict."})]
    assert answer_text(events) == "No conflict."
