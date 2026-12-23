import asyncio
import json

import pytest

from scripts import quick_fallback as study


def sample():
    probs = dict.fromkeys(study.CHOICES, 0.0)
    probs.update({"continue": 0.55, "clarify": 0.4, "day": 0.05})
    return dict(contract=study.SIGNATURE, choice="continue", confidence=0.8, probabilities=probs)


def test_gap_is_independent_of_confidence_and_scoped_to_tracking():
    p = sample()
    rules = study.policies(True)
    assert rules["below_0.8_clarify"](p) == "continue"
    assert rules["tracking_gap_0.7"](p) == "clarify"
    assert study.margin(p) == pytest.approx(0.15)
    assert study.tracking_gap(p, study.margin(p)) == "continue"
    p["choice"] = "day"
    assert rules["tracking_gap_0.7"](p) == "day"


def test_distribution_checks():
    study.validate(sample())
    for bad in (
        None,
        {},
        {"continue": 1},
        dict(sample()["probabilities"], day=True),
        dict(sample()["probabilities"], day=0.9),
        dict(sample()["probabilities"], day=float("nan")),
    ):
        with pytest.raises(ValueError):
            study.validate(dict(sample(), probabilities=bad))
    with pytest.raises(ValueError):
        study.validate(dict(sample(), choice="day"))


def test_replay_and_budget():
    states, rows = study.matrix()
    data = study.read_rows(study.DIRECTORY / "probabilities.jsonl")
    dev = [row for row in rows if row["scenario"] == "development"]
    answers = {p["id"]: p for p in data}
    assert len(answers) == len(data) == len(states)
    for p in data:
        study.validate(p)
    for name, correct in [
        ("winner", 260),
        ("below_0.8_continue", 203),
        ("tracking_gap_0.7", 270),
        ("specialist_second", 276),
    ]:
        stats = study.evaluate(dev, answers, study.policies(True)[name])
        assert stats["correct"] == correct
        assert correct + stats["extra_question"] + stats["wrong_route"] == 300
    budget = study.matched_budget(dev, answers)["tracking_18"]
    assert {row["questions"] for row in budget.values()} == {54}
    assert budget["margin"]["correct"] == 270
    with pytest.raises(ValueError):
        study.summarize(states, rows, data[:-1], True)


def test_resume_does_not_rebill_and_excludes_labels(tmp_path, monkeypatch):
    path = tmp_path / "answers.jsonl"
    states = {"one": {"message": "Lunch"}, "two": {"message": "Tea"}}
    path.write_text(json.dumps(dict(sample(), id="one")) + "\n")
    calls = []

    async def send(body, timeout):
        assert body["store"] is False
        calls.append(body["state"])
        return {"answers": {"owner": dict(sample(), type="choice")}}

    monkeypatch.setattr(study.providers, "decisions_ready", lambda: True)
    monkeypatch.setattr(study.decisions, "send", send)
    asyncio.run(study.collect(states, path))
    asyncio.run(study.collect(states, path))
    assert calls == [states["two"]]
    assert len(study.read_rows(path)) == 2
