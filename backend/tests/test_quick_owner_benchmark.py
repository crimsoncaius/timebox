import asyncio
import re
from collections import Counter

import pytest

from scripts import quick_owner_benchmark as q1
from scripts import routing_benchmark as router


def test_owner_corpus_and_production_path(monkeypatch):
    messages, families, ids = set(), set(), set()
    groups = Counter()
    monkeypatch.setattr(router.router.get_settings(), "subq_api_key", "scripted")
    for split, size in (("development", 300), ("holdout", 200)):
        rows = q1.read_rows(q1.ROOT / f"{split}.jsonl")
        assert len(rows) == size
        assert {row["owner"] for row in rows} == q1.OWNERS
        current = {row["id"].rsplit("-", 1)[0] for row in rows}
        assert not current & families
        families.update(current)
        for row in rows:
            groups[row["group"]] += 1
            message, owner = row["message"], row["owner"]
            key = " ".join(re.findall(r"\w+", message.casefold()))
            assert key and key not in messages and row["id"] not in ids
            messages.add(key)
            ids.add(row["id"])
            if "acceptable" in row:
                assert row["reason"] and set(row["acceptable"]) <= q1.OWNERS - {owner}
            action = {"continue": "interpret", "clarify": "clarify"}.get(owner, "handoff")
            result = asyncio.run(router.evaluate((row["id"], "quick", message, owner, action), live=False))
            assert result["correct"] and result["path_correct"], row["id"]
    assert groups == {
        "continue": 100,
        "habits": 100,
        "day": 40,
        "battle_plan": 40,
        "internal": 50,
        "clarify": 50,
        "boundary": 50,
        **{
            owner: 10
            for owner in q1.OWNERS - {"continue", "habits", "day", "battle_plan", "internal", "clarify"}
        },
    }


def test_scoring_separates_raw_and_effective():
    cases = [
        dict(message="a", owner="battle_plan", acceptable=["day"]),
        dict(message="b", owner="clarify"),
        dict(message="c", owner="continue"),
        dict(message="d", owner="habits"),
    ]
    predictions = [
        dict(id=q1.case_id(case), choice=choice, confidence=confidence)
        for case, (choice, confidence) in zip(
            cases, [("day", 0.8), ("clarify", 0.79), ("unknown", 1), ("internal", 0.99)], strict=True
        )
    ]
    scores = q1.score(cases, predictions)
    assert scores["preferred"] == 1 and scores["raw"] == 2
    assert scores["coverage"] == scores["accepted_accuracy"] == 0.5
    assert scores["confident_errors"] == scores["fallback_matches"] == 1
    assert scores["effective"] == 2 and scores["raw_confusion"]["continue"]["invalid"] == 1
    for bad in (predictions[:-1], predictions + predictions[:1]):
        with pytest.raises(ValueError):
            q1.score(cases, bad)
