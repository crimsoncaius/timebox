"""Offline evolution checks with scripted capture and review decisions."""

import json

import pytest

from scripts.task_type_evolution import EVOLUTION, simulate, summarize

DATA = json.loads(EVOLUTION.read_text())


def history(name):
    return next(h for h in DATA["histories"] if h["id"] == name)


def test_reference_sport_evolution():
    def capture(state):
        assert set(state) == {"task", "paths", "corrections"}
        root = "exercise"
        child = "running" if state["task"] == "Morning run" else "swimming"
        path = f"{root}/{child}"
        return dict(action="reuse", path=path if path in state["paths"] else root)

    def refine(case):
        assert set(case) == {"parent", "groups"}
        assert [(g["activity"], g["weeks"], g["sessions"], g["total_minutes"]) for g in case["groups"]] == [
            ("Morning run", 8, 8, 360),
            ("Swim laps", 4, 4, 240),
        ]
        return ["Running", "Swimming"]

    result = simulate(history("seeded-sport"), DATA["reviews"], capture, refine)
    first, second, last = result["snapshots"]
    assert first["paths"] == ["exercise"]
    assert len(second["proposals"][0]["moves"]) == 12
    assert last["paths"] == ["exercise", "exercise/running", "exercise/swimming"]
    assert last["total_minutes"] == last["correct_minutes"] == 1090
    assert last["total"] == last["correct"] == 22
    assert len({r["id"] for r in result["records"]}) == 22
    stats = summarize([dict(result, architecture="joint", repetition=1)])["totals"]["joint"]
    assert stats["lock_errors"] == 0 and stats["locked"] == 2
    assert stats["future_correct"] == stats["future"] == 8
    assert stats["historical_correct"] == stats["historical"] == 12


def test_fragmentation_prevents_review_and_does_not_leak_between_users():
    def capture(state):
        path = "running" if state["task"] == "Morning run" else "swimming"
        return dict(action="reuse" if path in state["paths"] else "create", path=path)

    def unexpected(case):
        pytest.fail("Different roots should never be reviewed as one parent")

    h = history("cold-sport")
    result = simulate(h, DATA["reviews"], capture, unexpected)
    assert result["snapshots"][-1]["correct"] == 0
    assert result["snapshots"][-1]["paths"] == ["running", "swimming"]
    assert h["initial"] == []


@pytest.mark.parametrize(
    "invalid", [None, ["running"], ["running", ""], ["running", "running"], ["running", "a/b"]]
)
def test_late_repairs_do_not_inflate_capture_or_timing(invalid):
    answers = iter([invalid, ["running", "swimming"]])
    result = simulate(
        history("seeded-sport"),
        DATA["reviews"],
        lambda state: dict(action="reuse", path="exercise"),
        lambda case: next(answers),
    )
    stats = summarize([dict(result, architecture="joint", repetition=1)])["histories"][0]
    assert stats["actual_week"] == 12 and not stats["timing_ok"]
    assert stats["historical_correct"] == stats["future_correct"] == 0
    assert stats["final_correct"] == 22


def test_no_split_when_semantics_are_the_same():
    result = simulate(
        history("single-sport"),
        DATA["reviews"],
        lambda state: dict(action="reuse", path="exercise"),
        lambda case: ["", ""],
    )
    assert not any(s["split"] for s in result["snapshots"])
    assert result["snapshots"][-1]["correct"] == 17


def test_grouping_ignores_wording_but_rejects_merged_or_fragmented_children():
    from scripts.task_type_evolution import grouped_correctly

    a = dict(root="reading", child="fiction", path="reading/novels")
    b = dict(root="reading", child="academic", path="reading/study")
    assert grouped_correctly([a, a, b])
    assert not grouped_correctly([a, dict(a, path="reading/stories"), b])
    assert not grouped_correctly([a, dict(b, path=a["path"])])
    assert not grouped_correctly([a, dict(b, path="study/textbooks")])
    assert not grouped_correctly([a, dict(b, path="reading")])


@pytest.mark.parametrize("catalog", ["empty", "names", "defined"])
def test_catalog_materializes_only_selected_seed(catalog):
    from scripts.task_type_evolution import SEEDS, with_catalog

    assert len({s["name"] for s in SEEDS}) == 18
    state = dict(task="Morning run", paths=[], corrections={})

    def choose(prompt):
        if catalog == "empty":
            assert prompt == state
        elif catalog == "names":
            assert prompt["seeds"] == [s["name"] for s in SEEDS]
        else:
            assert all(s["definition"] and s["includes"] and s["excludes"] for s in prompt["seeds"])
        return dict(action="reuse", path="Exercise")

    result = with_catalog(state, catalog, choose)
    assert result["action"] == ("reuse" if catalog == "empty" else "create")
    assert state["paths"] == [] and "seeds" not in state
    state["paths"].append("exercise")

    def reuse(prompt):
        assert "Exercise" not in [s if isinstance(s, str) else s["name"] for s in prompt.get("seeds", [])]
        return dict(action="reuse", path="exercise")

    assert with_catalog(state, catalog, reuse)["action"] == "reuse"


def test_hidden_seed_and_fallback():
    from scripts.task_type_evolution import with_catalog

    state = dict(task="test", paths=[], corrections={})

    def recreate(prompt):
        assert "Exercise" not in prompt["seeds"]
        return dict(action="create", path="Exercise")

    assert with_catalog(state, "names", recreate, ["exercise"])["action"] == "abstain"
    answer = dict(action="create", path="software development")
    assert with_catalog(state, "defined", lambda _: answer) == answer


def test_first_tasks_cover_all_seeds_and_separate_catalog_metrics():
    from scripts.task_type_evolution import SEEDS, first_tasks, matches

    cases = first_tasks()["histories"]
    assert len({h["id"] for h in cases}) == 20
    for seed in SEEDS:
        assert any(matches(h["series"][0], seed["name"].lower(), False) for h in cases)
    reports = []
    for catalog in ["empty", "names", "defined"]:
        for h in cases:
            assert h["initial"] == []
            result = simulate(h, [1], lambda _: dict(action="abstain", path=""), None)
            reports.append(
                dict(
                    result,
                    architecture="joint",
                    catalog=catalog,
                    repetition=1,
                    usage=dict(tokens=10, calls=1),
                )
            )
    summary = summarize(reports)
    assert len(summary["catalogs"]) == 3
    for totals in summary["catalogs"].values():
        assert (totals["tokens"], totals["calls"], totals["capture_correct"]) == (200, 20, 1)


def test_transient_error_retries_only_one_call(monkeypatch):
    import httpx

    from scripts.task_type_evolution import EvaluationClient

    monkeypatch.setattr("scripts.task_type_evolution.time.sleep", lambda _: None)
    calls = []

    def respond(req):
        calls.append(req.url.path)
        return httpx.Response(503 if len(calls) == 2 else 200)

    with EvaluationClient(transport=httpx.MockTransport(respond)) as client:
        client.post("https://example.org/first")
        assert client.post("https://example.org/second").status_code == 200
    assert calls == ["/first", "/second", "/second"]


def test_duplicate_creation_resolves_to_existing_identity():
    def capture(state):
        assert state["paths"] == ["exercise"]
        return {"action": "create", "path": " Exercise "}

    result = simulate(history("single-sport"), [4, 8, 12], capture, lambda case: ["", ""])
    assert all(r["capture_ok"] for r in result["records"])
    assert result["snapshots"][-1]["paths"] == ["exercise"]
    assert result["records"][0]["answer"]["action"] == "create"


@pytest.mark.parametrize("catalog", ["unused", "masked", "defined"])
def test_active_definitions_are_controlled(catalog):
    from scripts.task_type_evolution import with_catalog

    def choose(state):
        assert not any(s["name"] == "Exercise" for s in state["seeds"])
        if catalog == "unused":
            assert "active_definitions" not in state
        else:
            (active,) = state["active_definitions"]
            assert active["name"] == "Exercise"
            assert ("running" in active["includes"]) == (catalog == "defined")
        return {"action": "reuse", "path": "exercise"}

    with_catalog(dict(paths=["exercise"]), catalog, choose)


def test_expanded_scenarios():
    expanded = json.loads(EVOLUTION.with_name("expanded.json").read_text(encoding="utf-8"))
    assert len({h["id"] for h in expanded["histories"]}) == 6
    assert len({s["task"] for h in expanded["histories"] for s in h["series"]}) > 50
    for h in expanded["histories"]:
        result = simulate(h, expanded["reviews"], lambda state: {"action": "abstain", "path": ""}, None)
        assert len(result["snapshots"]) == 3
        assert all(r["path"] == r["lock"] for r in result["records"] if "lock" in r)


def test_semantic_grade_is_blind_to_catalog_and_distinguishes_depth(monkeypatch):
    from scripts import task_type_evolution_grade as grader

    def ask(client, model, state, prompt, fields):
        assert len(state) == 1
        assert state["item_0"] == dict(task="Morning run", reference="exercise", proposed="running")
        return {"item_0": "narrower"}

    monkeypatch.setattr(grader, "ask", ask)
    h = dict(
        id="test",
        initial=[],
        split_week=None,
        series=[dict(task="Morning run", root="exercise", first=1, last=1, minutes=30)],
    )
    result = simulate(h, [1], lambda state: dict(action="create", path="running"), None)
    reports = [
        dict(result, catalog=c, architecture="joint", suite="expanded", usage=dict(tokens=10))
        for c in ["names", "defined"]
    ]
    grades = grader.grade_keys({grader.key(r["records"][0], False) for r in reports}, None, "judge")
    counts = grader.compare(reports, grades)
    for c in ["names", "defined"]:
        assert counts[c]["capture_semantic"] == counts[c]["capture_narrower"] == 1
        assert counts[c]["strict_capture"] == counts[c]["capture_equivalent"] == 0


def test_unrelated_split_does_not_satisfy_expected_week():
    h = dict(
        id="mixed-review",
        initial=["reading", "exercise"],
        split_week=4,
        series=[
            dict(task="Run", root="exercise", child="running", first=1, last=4, minutes=30),
            dict(task="Novel", root="reading", first=1, last=4, minutes=30),
            dict(task="Textbook", root="reading", first=1, last=4, minutes=30),
        ],
    )
    result = simulate(
        h,
        [4],
        lambda state: dict(action="reuse", path="exercise" if state["task"] == "Run" else "reading"),
        lambda case: ["novels", "textbooks"],
    )
    stats = summarize([dict(result, architecture="joint", repetition=1)])["histories"][0]
    assert not stats["timing_ok"] and stats["actual_week"] is None


def test_semantic_grade_separates_wrong_child_from_shared_parent(monkeypatch):
    from scripts import task_type_evolution_grade as grader

    row = dict(
        task="Swim laps",
        root="exercise",
        child="swimming",
        post_split=False,
        captured="exercise",
        path="exercise/running",
    )

    def judge(client, model, state, prompt, fields):
        assert state["item_0"]["reference"] == "exercise/swimming"
        return {"item_0": "wrong"}

    monkeypatch.setattr(grader, "ask", judge)
    capture, final = grader.key(row, False), grader.key(row, True)
    assert grader.grade_keys({capture, final}, None, "judge") == {capture: "equivalent", final: "wrong"}
