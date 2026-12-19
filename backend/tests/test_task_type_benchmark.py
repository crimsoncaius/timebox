import json

import httpx
import pytest

from scripts.task_type_benchmark import DATA, predict, run, summarize, validate

DATASET = json.loads(DATA.read_text(encoding="utf-8"))


def test_reference_histories_and_isolation():
    ids = set()
    runs = []
    for history in DATASET["histories"]:
        targets = iter(s["target"] for s in history["steps"] if "override" not in s)
        for step in history["steps"]:
            assert step["id"] not in ids
            ids.add(step["id"])

        def reference(state, targets=targets):
            assert set(state) == {"task", "paths", "corrections"}
            target = next(targets)
            if state["task"] in state["corrections"]:
                assert state["corrections"][state["task"]] == (None if target == "?" else target)
            if target == "?":
                return dict(action="abstain", path="")
            return dict(action="reuse" if target in state["paths"] else "create", path=target)

        runs.append(run(history, DATASET["aliases"], reference))
    scores = summarize(runs)
    assert scores["total"] == scores["correct"] == 89
    assert scores["pairs"] == {"together": 290}
    assert scores["unnecessary_creates"] == 0
    assert len(runs[-1]["paths"]) == 4


def test_actual_history_drives_expected_actions_and_pair_errors():
    steps = [
        dict(id=str(i), task=str(i), target=t)
        for i, t in enumerate(["exercise", "exercise", "reading", "exercise"])
    ]
    answers = iter(
        [("create", " Fitness "), ("create", "Exercise"), ("reuse", "exercise"), ("reuse", "fitness")]
    )

    def decide(state):
        action, path = next(answers)
        return dict(action=action, path=path)

    result = run(dict(id="test", initial=[], steps=steps), DATASET["aliases"], decide)
    scores = summarize([result])
    assert scores["failed"] == ["1", "2"]
    assert scores["unnecessary_creates"] == 1
    assert result["pairs"] == {"together": 1, "merged": 1, "separated_or_missing": 2}


@pytest.mark.parametrize(
    "answer",
    [
        {},
        None,
        dict(action="create", path=" EXERCISE "),
        dict(action="create", path="missing/child"),
        dict(action="create", path="unspecified"),
        dict(action="reuse", path="missing"),
        dict(action="abstain", path="exercise"),
        dict(action="create", path="x//y"),
    ],
)
def test_invalid_outputs_do_not_mutate_state(answer):
    assert validate(answer, ["exercise"]) == ("invalid", None)


@pytest.mark.parametrize(
    "action,namer,models",
    [
        ("create", "writer", ["judge", "writer"]),
        ("reuse", "writer", ["judge"]),
        ("abstain", "writer", ["judge"]),
        ("create", None, ["judge"]),
    ],
)
def test_live_protocol_without_network(action, namer, models):
    calls = []

    def respond(request):
        body = json.loads(request.content)
        calls.append(body["model"])
        if body["model"] == "writer":
            answer = dict(path="reading")
        else:
            answer = dict(
                action=action,
                path="exercise"
                if action == "reuse"
                else "reading"
                if action == "create" and not namer
                else "",
            )
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(answer)}}]})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        result = predict(client, "judge", namer, dict(task="test", paths=["exercise"], corrections={}))
    assert calls == models
    assert validate(result, ["exercise"])[0] == action


def test_blind_grading_replays_expected_actions_without_changing_predictions():
    from scripts.task_type_grade import replay, semantic_aliases

    history = dict(
        id="home",
        initial=[],
        steps=[dict(id="1", task="Laundry", target="chores"), dict(id="2", task="Vacuum", target="chores")],
    )
    aliases = {"chores": ["housework"]}
    answers = iter([dict(action="create", path="Household"), dict(action="reuse", path="Household")])
    original = run(history, aliases, lambda state: next(answers))
    report = dict(histories=[original], summary=summarize([original]))

    def respond(request):
        prompt = json.loads(request.content)["messages"][1]["content"]
        assert json.loads(prompt) == dict(reference=aliases, candidates={"label_0": "household"})
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"label_0":"chores"}'}}]})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        expanded = semantic_aliases(client, "judge", [report, report], aliases)
    result = replay(dict(histories=[history]), report, expanded)
    assert result["strict"]["correct"] == 0
    assert result["semantic"]["correct"] == 2
    assert result["histories"][0]["rows"][1]["expected"] == "reuse"
    assert aliases == {"chores": ["housework"]}


def test_offline_repetitions_reset_histories(tmp_path, monkeypatch):
    from scripts import task_type_benchmark as benchmark

    monkeypatch.setattr(benchmark, "ROOT", tmp_path)
    monkeypatch.setattr("sys.argv", ["benchmark", "--repeat", "2", "--history", "cold"])
    benchmark.main()
    results = [json.loads(path.read_text()) for path in tmp_path.rglob("*.json")]
    assert sorted(r["repetition"] for r in results) == [1, 2]
    assert results[0]["histories"] == results[1]["histories"]


def test_capture_reuses_children_but_only_creates_roots():
    paths = ["exercise", "exercise/running"]
    create = dict(action="create", path="Exercise/Swimming")
    assert validate(create, paths) == ("invalid", None)
    assert validate(create, paths, allow_children=True) == ("create", "exercise/swimming")
    assert validate(dict(action="reuse", path="Exercise/Running"), paths) == ("reuse", "exercise/running")
    history = dict(id="sport", initial=paths, steps=[dict(id="swim", task="Swim laps", target="exercise")])
    result = run(history, {}, lambda state: create)
    assert result["paths"] == paths
    assert summarize([result])["attempted_children"] == 1


def test_review_reference_partitions_and_no_split_baseline():
    from scripts.task_type_refinement import FIXTURES, score

    data = json.loads(FIXTURES.read_text())
    assert len({case["id"] for case in data["cases"]}) == 12
    for case in data["cases"]:
        names = [data["labels"][target][0] if target else "" for target in case["expected"]]
        result = score(case, names, data["labels"])
        assert result["correct"] and result["locked_moves"] == 0
        assert result["correct_minutes"] == result["total_minutes"]
        assert score(case, [""] * len(names), data["labels"])["correct"] == (not any(names))


def test_review_rejects_locked_moves_and_incomplete_or_fragmented_splits():
    from scripts.task_type_refinement import FIXTURES, score

    data = json.loads(FIXTURES.read_text())
    case = next(c for c in data["cases"] if c["id"] == "locked")

    def grade(names):
        return score(case, names, data["labels"])

    assert not grade(None)["correct"]
    assert not grade(["running"])["valid"]
    assert not grade(["running", "", "", ""])["valid"]
    assert not grade(["exercise/running", "strength", "", ""])["valid"]
    result = grade(["running", "strength", "swimming", ""])
    assert result["locked_moves"] == 1 and not result["correct"]
    assert result["correct_minutes"] < result["total_minutes"]
    swapped = grade(["strength", "running", "", ""])
    assert swapped["partition_correct"] and not swapped["correct"]


def test_review_model_sees_only_group_evidence():
    from scripts.task_type_refinement import FIXTURES, eligible_groups, propose

    case = next(c for c in json.loads(FIXTURES.read_text())["cases"] if c["id"] == "locked")
    groups = eligible_groups(case)

    def respond(request):
        state = json.loads(json.loads(request.content)["messages"][1]["content"])
        assert set(state) == {"parent", "groups"}
        assert list(state["groups"]) == ["group_0", "group_1", "group_3"]
        assert state["groups"] == groups
        message = json.dumps({"group_0": "running", "group_1": "strength", "group_3": ""})
        return httpx.Response(200, json={"choices": [{"message": {"content": message}}]})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        assert propose(client, "review", case, groups) == ["running", "strength", "", ""]


@pytest.mark.parametrize(
    "weeks,per_week,minutes,locked,eligible",
    [
        (4, 1, 30, False, True),
        (3, 2, 20, False, True),
        (2, 8, 60, False, False),
        (3, 1, 90, False, False),
        (4, 1, 29, False, False),
        (8, 3, 90, True, False),
    ],
)
def test_review_thresholds(weeks, per_week, minutes, locked, eligible):
    from scripts.task_type_refinement import eligible_groups

    group = dict(weeks=weeks, per_week=per_week, minutes=minutes, locked=locked)
    assert bool(eligible_groups(dict(groups=[group]))) is eligible


def test_review_skips_ineligible_snapshots_without_calling_provider():
    from scripts.task_type_refinement import FIXTURES, eligible_groups, propose

    skipped = set()
    for case in json.loads(FIXTURES.read_text())["cases"]:
        groups = eligible_groups(case)
        if len(groups) < 2:
            skipped.add(case["id"])
            assert propose(None, "model", case, groups) == [""] * len(case["groups"])
            assert not any(case["expected"])
    assert skipped == {"early", "uniform", "outlier", "burst", "tiny"}
