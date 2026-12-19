import pytest

from scripts import task_type_benchmark as benchmark
from scripts import task_type_clustering as clustering
from scripts.task_type_audit import assess, audit_probes, cause
from scripts.task_type_evolution import reviewed_child, simulate, with_catalog


@pytest.mark.parametrize(
    "path,expected",
    [
        ("reading/reading fiction", True),
        ("reading/read novels", True),
        ("reading/read nonfiction", False),
        ("read novels", False),
        ("writing/reading fiction", False),
        ("reading", False),
    ],
)
def test_aliases_preserve_root_scope_and_depth(path, expected):
    row = dict(
        root="reading", child="fiction", post_split=False, captured="reading", path=path, capture_ok=True
    )
    assert assess(row, False) == (True, True)
    assert assess(row, True) == (False, expected)


def test_invalid_abstention_does_not_receive_credit():
    row = dict(root=None, post_split=False, captured=None, path=None, capture_ok=False)
    assert assess(row, True) == assess(row, False) == (False, False)


def test_reused_review_name_has_review_provenance():
    row = dict(root="exercise", task="Swim", captured="exercise/lap swimming")
    assert cause(row, False, False, {row["captured"]: {"Swim"}})[0] == "review"
    assert cause(row, False, False, {row["captured"]: {"Run"}})[0] == "capture"


def test_catalog_prefers_unique_personal_vocabulary():
    def decide(state):
        assert "Exercise" not in state["seeds"]
        return dict(action="create", path="exercise")

    assert with_catalog(dict(paths=["fitness"]), "names", decide, revised=True) == dict(
        action="reuse", path="fitness"
    )
    assert (
        with_catalog(dict(paths=["fitness", "workout"]), "names", decide, revised=True)["action"] == "create"
    )


def test_split_namer_receives_activity(monkeypatch):
    def ask(client, model, state, prompt, fields):
        if model == "decide":
            return dict(activity="writing", action="create", path="")
        assert state["activity"] == "writing"
        return dict(path="Writing")

    monkeypatch.setattr(benchmark, "ask", ask)
    answer = benchmark.predict(
        None, "decide", "name", dict(paths=[], task="Write about hiking"), revised=True
    )
    assert answer == dict(action="create", path="Writing")


def test_audit_lists_each_false_merge_and_missed_link():
    row = dict(id="case", expected=[0, 0, 2], answer=[0, 1, 1], labels=["a", "b", "c"], correct=False)
    assert [r["reason"] for r in audit_probes(dict(rows=[row]))["issues"]] == ["Missed link", "False merge"]


def test_check_resolves_collapsed_partition(monkeypatch):
    answers = iter(
        [
            dict.fromkeys(["item_0", "item_1"], dict(action="a", family="f")),
            dict(item_0="item_0", item_1="item_1"),
        ]
    )
    monkeypatch.setattr(clustering, "ask", lambda *args: next(answers))
    assert clustering.classify(None, "model", "root", ["a", "b"], families=True, check=True) == [0, 1]


def test_review_memory_is_scoped_and_respects_corrections():
    moves = {("read", "leisure"): {"leisure/books"}}
    assert reviewed_child("read", "leisure", moves, {}) == "leisure/books"
    assert reviewed_child("read", "leisure", moves, {"read": None}) == "leisure"
    assert reviewed_child("read", "work", moves, {}) == "work"
    moves["read", "leisure"].add("leisure/comics")
    assert reviewed_child("read", "leisure", moves, {}) == "leisure"


def test_memory_uses_only_completed_reviews():
    h = dict(
        id="x",
        initial=["exercise"],
        split_week=4,
        series=[
            dict(task=task, first=1, last=5, minutes=45, root="exercise", child=task)
            for task in ["running", "swimming"]
        ],
    )
    result = simulate(
        h,
        [4, 5],
        lambda _: dict(action="reuse", path="exercise"),
        lambda _: ["running", "swimming"],
        remember=True,
    )
    assert [r["captured"] for r in result["records"]] == ["exercise"] * 8 + [
        "exercise/running",
        "exercise/swimming",
    ]
