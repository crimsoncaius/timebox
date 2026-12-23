from collections import Counter

import pytest

from scripts import quick_holdout as holdout


def test_frozen_matrix_and_rules(monkeypatch):
    states, rows = holdout.frozen_inputs()
    assert Counter(row["scenario"] for row in rows) == {
        "holdout": 200,
        "idle": 12,
        "related": 12,
        "unrelated": 12,
    }
    for r in rows:
        s = states[r["visible"]]
        assert ("current_activity" in s) == (r["scenario"] in ("related", "unrelated"))
        assert set(s) <= {"message", "references", "origin", "current_activity"}
    monkeypatch.setattr(holdout.study, "SIGNATURE", "changed")
    with pytest.raises(ValueError, match="prompt changed"):
        holdout.frozen_inputs()


def test_boundary_and_nontracking():
    rules = holdout.study.policies(True)
    winner, confidence, gap = (rules[name] for name in holdout.CANDIDATES)
    p = {"choice": "continue", "confidence": 0.8, "probabilities": {"continue": 0.85, "clarify": 0.15}}
    assert winner(p) == confidence(p) == gap(p) == "continue"
    p.update(confidence=0.79)
    assert confidence(p) == "clarify" and gap(p) == "continue"
    p.update(choice="day", confidence=0.1, probabilities={"day": 0.51, "clarify": 0.49})
    assert winner(p) == confidence(p) == gap(p) == "day"


def test_archive_is_complete_and_scoring_is_paired():
    inputs, rows = holdout.frozen_inputs()
    data = holdout.study.read_rows(holdout.study.DIRECTORY / "holdout.jsonl")
    report = holdout.summarize(inputs, rows, data)
    main = report["holdout"]
    for stats in main.values():
        assert stats["correct"] + stats["wrong_route"] + stats["extra_question"] == 200
    for pair, stats in report["paired"].items():
        a, b = pair.split(" -> ")
        assert main[b]["correct"] - main[a]["correct"] == stats["corrected"] - stats["lost"]
    with pytest.raises(ValueError):
        holdout.summarize(inputs, rows, data[:-1] + data[:1])
