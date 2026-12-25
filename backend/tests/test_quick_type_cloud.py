import asyncio
import json

import pytest

from scripts import quick_type_cloud as bench


def test_grade_preserves_ambiguity_and_explicit_no_match():
    assert bench.grade(dict(index=0, outcome="track"), [0, 1]) == "correct"
    assert bench.grade(dict(index=0, outcome="track"), []) == "wrong"
    for outcome in ("none", "track"):
        assert bench.grade(dict(index=None, outcome=outcome), []) == "correct"
        assert bench.grade(dict(index=None, outcome=outcome), [0]) == "miss"
    for outcome in ("clarify", "internal", "no_change", "rejected", "stop"):
        assert bench.grade(dict(index=None, outcome=outcome), []) == "unresolved"


def test_replay_pairs_by_case_and_only_accepts_confident_categories(tmp_path):
    rows = [("first", [0], "single"), ("second", [], "none"), ("third", [1], "single")]

    def result(i, index, confidence):
        return dict(
            case=i,
            index=index,
            outcome="track" if index is not None else "none",
            confidence=confidence,
            model="test",
            ms=10 + i,
        )

    def write(name, records):
        (tmp_path / f"{name}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records))

    write("subq", [result(2, 0, 0.82), result(0, 0, 0.83), result(1, None, 0.99)])
    write("assistant", [result(0, 1, 0), result(1, 0, 0)])
    with pytest.raises(ValueError, match="2/3"):
        bench.report(rows, tmp_path)
    write("assistant", [dict(case=2, error="timeout"), result(0, 1, 0), result(2, 1, 0), result(1, 0, 0)])
    report = bench.report(rows, tmp_path)
    assert report["paired"] == {"subq_only": 2, "assistant_only": 1}
    assert report["selected"] == {"subq_only": 1}
    assert report["fallback"]["counts"] == {"correct": 2, "wrong": 1}
    assert report["assistant"]["errors"] == 1
    assert report["subq"]["p95_ms"] == 12


def test_subq_sends_all_paths_even_for_exact_name(monkeypatch):
    async def fake_send(body, timeout):
        assert body["state"] == {"name": "Walking"}
        assert body["questions"]["task_type"]["criteria"] == {
            "type_0": "Walking",
            "type_1": "Study",
            "none": bench.NONE,
        }
        return {"answers": {"task_type": {"type": "choice", "choice": "type_1", "confidence": 0.65}}}

    monkeypatch.setattr(bench.decisions, "send", fake_send)
    result = asyncio.run(bench.predict("subq", ["Walking", "Study"], "Walking"))
    assert result["index"] == 1
    assert not bench.accepted(result)
