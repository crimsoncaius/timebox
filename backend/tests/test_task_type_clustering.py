import json

import pytest

from scripts import task_type_clustering as clustering
from scripts.task_type_evolution import DATA, simulate


def test_paraphrases_trigger_review_and_change_later_capture():
    data = json.loads(DATA.with_name("expanded.json").read_text(encoding="utf-8"))
    history = next(h for h in data["histories"] if h["id"] == "paraphrases")
    original = simulate(history, data["reviews"], lambda state: dict(action="reuse", path="exercise"), None)
    assert not original["snapshots"][-1]["split"]

    def cluster(parent, titles):
        assert parent == "exercise" and len(titles) == 8
        return [0, 1] * 4

    def review(case):
        assert [
            (g["sessions"], g["minutes"] if "minutes" in g else g["total_minutes"], g["weeks"])
            for g in case["groups"]
        ] == [(4, 180, 4)] * 2
        return ["Running", "Swimming"]

    def capture(state):
        assert len(state["paths"]) == 3
        return dict(
            action="reuse",
            path="exercise/running" if state["task"].startswith("Run") else "exercise/swimming",
        )

    result = clustering.paired(history, data["reviews"], original, capture, review, cluster)
    assert result["reused"]["captures"] == 8
    assert [s["split"] for s in result["snapshots"]] == [False, True, True]
    assert result["snapshots"][-1]["correct_minutes"] == 540


@pytest.mark.parametrize(
    "response",
    [{}, None, {"item_0": "item_1", "item_1": "item_0"}, {"item_0": "item_0", "item_1": "invented"}],
)
def test_malformed_partition_keeps_original_groups(response, monkeypatch):
    monkeypatch.setattr(clustering, "ask", lambda *args: response)
    rows = {name: [dict(task=name, week=i, minutes=60) for i in range(4)] for name in ["A", "B"]}
    trace = []
    result = clustering.combine("test", rows, lambda p, t: clustering.classify(None, "mock", p, t), trace)
    assert result is rows and trace[0]["representatives"] is None


def test_same_week_records_do_not_inflate_persistence():
    rows = {
        str(i): [dict(task=str(i), week=w, minutes=60) for w in weeks]
        for i, weeks in enumerate([[1, 2], [1, 2], [3, 4], [5, 6]])
    }
    merged = clustering.combine("test", rows, lambda *_: [0, 0, 2, 2], [])
    from scripts.task_type_refinement import qualifies

    assert not qualifies(len({r["week"] for r in merged[0]}), len(merged[0]), 240)
    assert sum(map(len, merged.values())) == 8


def test_clustering_excludes_locked_and_other_parents():
    history = dict(
        id="locks",
        initial=["exercise", "work"],
        split_week=None,
        series=[
            dict(first=1, last=4, task="Morning run", root="exercise", minutes=30),
            dict(first=1, last=4, task="Evening jog", root="exercise", minutes=30),
            dict(first=1, last=4, task="Private", root="exercise", minutes=30, lock="exercise"),
            dict(first=1, last=4, task="Review code", root="work", minutes=60),
        ],
    )

    def capture(state):
        return dict(action="reuse", path="work" if state["task"] == "Review code" else "exercise")

    def assign(parent, titles):
        assert titles == ["Morning run", "Evening jog"]
        return [0, 0]

    trace = []
    result = simulate(history, [4], capture, None, lambda p, a: clustering.combine(p, a, assign, trace))
    assert len(trace) == 1 and not result["snapshots"][0]["split"]


def test_probe_distinguishes_missed_pairs_from_false_merges():
    case = dict(id="probe", parent="exercise", labels=["Run", "Jog", "Swim"], expected=[0, 0, 2])
    result = clustering.probe(case, lambda *_: [0, 1, 1])
    assert (result["missed"], result["merged"]) == (1, 1)
    assert not result["correct"]


def test_cluster_response_maps_each_title_to_first_member(monkeypatch):
    def ask(client, model, state, prompt, fields):
        assert list(state["items"].values()) == ["Run", "Swim", "Jog"]
        return dict(item_0="item_0", item_1="item_1", item_2="item_0")

    monkeypatch.setattr(clustering, "ask", ask)
    assert clustering.classify(None, "model", "exercise", ["Run", "Swim", "Jog"]) == [0, 1, 0]


def test_family_groups_distinct_actions_without_using_target_labels(monkeypatch):
    def ask(client, model, state, prompt, fields):
        assert set(state) == {"parent", "items"}
        assert fields["item_0"]["properties"]["family"] == dict(type="string", minLength=1)
        return dict(
            item_0=dict(action="Sweep", family="Cleaning"),
            item_1=dict(action="Vacuum", family=" cleaning "),
            item_2=dict(action="Repair", family="Repairs"),
        )

    monkeypatch.setattr(clustering, "ask", ask)
    assert clustering.classify(None, "mock", "Home", ["Sweep", "Vacuum", "Fix tap"], families=True) == [
        0,
        0,
        2,
    ]


@pytest.mark.parametrize(
    "second",
    [
        dict(action=" jog ", family="Swimming"),
        dict(action="walk", family=" "),
        dict(action="walk"),
        dict(action=2, family="Walking"),
    ],
)
def test_invalid_family_mapping_falls_back(monkeypatch, second):
    monkeypatch.setattr(
        clustering, "ask", lambda *args: dict(item_0=dict(action="Jog", family="Running"), item_1=second)
    )
    assert clustering.classify(None, "mock", "Exercise", ["Jog", "Walk"], families=True) is None


def test_transfer_cases_use_first_representative_and_unique_ids():
    cases = json.loads(DATA.with_name("clustering-transfer.json").read_text(encoding="utf-8-sig"))
    assert len({c["id"] for c in cases}) == len(cases) == 8
    for case in cases:
        expected = case["expected"]
        assert len(expected) == len(case["labels"])
        assert [expected.index(i) for i in expected] == expected


def test_family_mode_preserves_independently_eligible_siblings():
    rows = {name: [dict(task=name, week=i, minutes=30) for i in range(4)] for name in ["Run", "Swim"]}
    assert clustering.combine("Exercise", rows, None, [], preserve_eligible=True) is rows


def test_family_mode_still_pools_low_volume_variants():
    rows = {
        name: [dict(task=name, week=i, minutes=45) for i in weeks]
        for name, weeks in [("Run", range(4)), ("Swim", range(2)), ("Swim laps", range(2, 4))]
    }
    result = clustering.combine("Exercise", rows, lambda *_: [0, 1, 1], [], preserve_eligible=True)
    assert [len(group) for group in result.values()] == [4, 4]
