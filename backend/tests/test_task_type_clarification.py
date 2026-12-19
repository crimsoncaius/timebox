import pytest

from scripts.task_type_clarification import Clarifier
from scripts.task_type_compare import compare


def state(task="Basketball"):
    return dict(task=task, paths=["exercise", "entertainment"], corrections={})


def ambiguous(info, count):
    info.update(
        confidence="low", question="Playing or watching?", option_a="Exercise", option_b="Entertainment"
    )
    return dict(action="abstain", path="")


def test_choice_is_private_and_remembered_until_corrected():
    player = Clarifier("planner-0")
    viewer = Clarifier("planner-1")
    assert player.decide(state(), ambiguous)["path"] == "exercise"
    assert viewer.decide(state(), ambiguous)["path"] == "entertainment"
    assert player.decide(state(), None)["path"] == "exercise"
    assert player.events[-1]["remembered"]
    corrected = dict(state(), corrections={"Basketball": None})
    assert player.decide(corrected, None)["action"] == "abstain"
    assert not player.preferences


def test_unavailable_option_does_not_reveal_hidden_answer():
    def wrong(info, count):
        result = ambiguous(info, count)
        info["option_a"] = "Reading"
        return result

    user = Clarifier("planner-0")
    assert user.decide(state(), wrong)["action"] == "abstain"
    assert user.events[0]["asked"] and not user.events[0]["answered"]


def test_no_repeat_after_skip_or_unnecessary_question():
    agent = Clarifier("planner-0")
    for task in ["Tennis", "Go for a jog"]:
        assert agent.decide(state(task), ambiguous)["action"] == "abstain"
        assert agent.decide(state(task), ambiguous)["action"] == "abstain"
    assert [e["asked"] for e in agent.events] == [True, False, True, False]
    assert not agent.events[-1]["eligible"]


def test_provisional_then_ask_and_no_permanent_preference_for_one_time_answer():
    def tentative(info, count):
        ambiguous(info, count)
        return dict(action="reuse", path="entertainment")

    agent = Clarifier("planner-0")
    assert agent.decide(state(), tentative)["path"] == "entertainment"
    assert agent.events[-1]["provisional"]
    assert agent.decide(state(), tentative)["path"] == "exercise"
    assert agent.decide(state("Football"), ambiguous)["path"] == "exercise"
    assert "Football" not in agent.preferences


def test_comparison_requires_three_matched_histories_and_counts_unanswered_questions():
    row = dict(task="Tennis", root=None, path=None, captured=None, post_split=False, capture_ok=True)
    h = dict(
        id="x",
        suite="clarification",
        catalog="empty",
        repetition=1,
        model="test",
        protocol=10,
        usage={},
        records=[row],
    )
    reports = [dict(h, architecture=m) for m in ["joint", "split"]]
    with pytest.raises(ValueError):
        compare(reports)
    event = dict(asked=True, eligible=True, answered=False)
    reports.append(dict(h, architecture="selective", records=[dict(row, clarification=event)]))
    result = compare(reports)["preferences"]["selective"]
    assert result["questions_per_100"] == 100 and result["answers_per_100"] == 0
    assert result["automatic_accuracy"] is None
    full = reports + [dict(h, architecture="hybrid")]
    assert len(compare(full)["preferences"]) == 4
    with pytest.raises(ValueError):
        compare(full + [dict(r, id="second") for r in reports])


def test_independent_detector_only_sees_title_and_paths(monkeypatch):
    from scripts import task_type_clarification as module

    def ask(client, model, inputs, prompt, fields):
        assert inputs == dict(task="Basketball", paths=["exercise", "entertainment"])
        for k in ["option_a", "option_b"]:
            assert fields[k]["enum"] == ["", "exercise", "entertainment"]
        return dict(
            activity="competing",
            reporting="personal",
            question="Playing or watching?",
            option_a="exercise",
            option_b="entertainment",
        )

    monkeypatch.setattr(module, "ask", ask)
    agent = Clarifier("planner-1")

    def predict(info, count):
        info.update(module.detect(None, "test", dict(state(), automatic="exercise", root="entertainment")))
        return dict(action="reuse", path="exercise")

    assert agent.decide(state(), predict)["path"] == "entertainment"
    assert agent.events[0]["asked"]
    assert agent.decide(state(), None)["path"] == "entertainment"


@pytest.mark.parametrize("kind", ["clear", "unknown", "preference"])
def test_hybrid_first_capture_policy(kind, monkeypatch):
    from scripts import task_type_clarification as module

    monkeypatch.setattr(
        module,
        "ask",
        lambda *args: dict(
            activity="unknown" if kind == "unknown" else "known",
            reporting="personal" if kind == "preference" else "standard",
            question="Which?",
            option_a="exercise",
            option_b="entertainment",
        ),
    )
    agent = Clarifier("planner-1")

    def predict(info, count):
        info.update(module.detect(None, "test", state()))
        return dict(action="reuse", path="exercise")

    assert agent.decide(state(), predict)["path"] == ("" if kind == "unknown" else "exercise")
    assert not agent.events[-1]["asked"]
    if kind == "preference":
        assert agent.decide(state(), predict)["path"] == "entertainment"
        assert agent.events[-1]["asked"]


def test_unanswered_reporting_question_keeps_known_activity():
    agent = Clarifier("planner-0")

    def predict(info, count):
        ambiguous(info, count)
        info.update(kind="preference")
        return dict(action="reuse", path="exercise")

    for _ in range(3):
        assert agent.decide(state("Tennis"), predict)["path"] == "exercise"
    assert [e["asked"] for e in agent.events] == [False, True, False]
    assert not agent.preferences


def test_no_matching_pair_does_not_force_an_unrelated_path(monkeypatch):
    from scripts import task_type_clarification as module

    def ask(client, model, inputs, prompt, fields):
        assert "" in fields["option_a"]["enum"]
        return dict(
            activity="competing",
            reporting="standard",
            question="Doing or watching?",
            option_a="",
            option_b="",
        )

    monkeypatch.setattr(module, "ask", ask)
    agent = Clarifier("planner-0")

    def predict(info, count):
        info.update(module.detect(None, "test", state()))
        return dict(action="reuse", path="exercise")

    assert agent.decide(state(), predict)["action"] == "abstain"
    assert not agent.events[0]["asked"]
