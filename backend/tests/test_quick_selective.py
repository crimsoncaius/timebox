import asyncio
import json

import pytest

from scripts import quick_calibration
from scripts import quick_selective as study


def test_signals_and_inclusive_threshold():
    tied = study.signals([0.5, 0.5])
    assert tied["margin"] == 0
    assert tied["certainty"] == pytest.approx(0)
    assert study.signals([1, 0])["certainty"] == 1
    assert not study.use_cloud({"margin": 0.95}, "margin", 0.95)
    assert study.use_cloud({"margin": 0.949}, "margin", 0.95)


def test_fallback_preserves_cloud_gate_and_local_clarifications():
    rows = [{"visible": "a", "owner": "clarify"}, {"visible": "b", "owner": "clarify"}]
    local = {"a": dict(choice="clarify", margin=0.96), "b": dict(choice="day", margin=0.47)}
    snap = {"a": dict(choice="day", confidence=0.99), "b": dict(choice="continue", confidence=0.79)}
    result = study.score(rows, local, snap, "margin", 0.95)
    assert result["correct"] == 2
    assert result["calls"] == result["gained"] == 1
    assert result["wrong_route"] == result["new_wrong"] == 0


def test_selection_rejects_new_wrong_route_even_when_net_accuracy_improves():
    rows = [dict(visible=str(i), owner="habits") for i in range(3)]
    local = {
        str(i): dict(choice="continue" if i == 0 else "habits", confidence=1, margin=1, certainty=1)
        for i in range(3)
    }
    snap = {str(i): dict(choice="habits" if i == 0 else "clarify", confidence=1) for i in range(3)}
    assert study.select(rows, local, snap)["metric"] == "cloud"


def test_challenge_collection_is_serial_and_label_free(tmp_path, monkeypatch):
    inputs = study.challenge_inputs(quick_calibration.datasets()["challenge"][:2])
    active = 0

    async def send(body, timeout):
        nonlocal active
        assert body["store"] is False
        assert set(body["state"]) == {"message", "origin", "references"}
        active += 1
        await asyncio.sleep(0)
        assert active == 1
        active -= 1
        probabilities = dict.fromkeys(study.bench.CHOICES, 0.0)
        probabilities["day"] = 1
        return {
            "answers": {"owner": dict(type="choice", choice="day", confidence=1, probabilities=probabilities)}
        }

    monkeypatch.setattr(study.bench.providers, "decisions_ready", lambda: True)
    monkeypatch.setattr(study.bench.decisions, "send", send)
    path = tmp_path / "responses"
    asyncio.run(study.bench.collect(inputs, path, timed_serial=True))
    assert all(p["ms"] > 0 for p in study.bench.read_rows(path))
    with path.open("a") as output:
        print(json.dumps(study.bench.read_rows(path)[0]), file=output)
    with pytest.raises(ValueError):
        study.cloud_answers(path, [{"visible": k} for k in inputs], exact=True)


def test_frozen_selection_and_offline_replay():
    sets = quick_calibration.datasets()
    local = study.local_predictions(sets)
    choice = study.development({"development": sets["development"]}, local)
    assert (choice["metric"], choice["cutoff"], choice["calls"]) == ("margin", 0.95, 106)
    results = study.report(sets, local, choice, study.HERE / "snap.jsonl")
    hybrid = results["combined"]["selected"]
    assert (hybrid["count"], hybrid["correct"], hybrid["calls"]) == (420, 406, 175)
    assert (hybrid["gained"], hybrid["lost"], hybrid["new_wrong"]) == (11, 1, 1)
    assert results["challenge"]["selected"]["new_wrong"] == 1
    assert results["combined"]["confidence_0.99"]["new_wrong"] == 0
    assert results["combined"]["snap"]["correct"] == 396
    assert sum(s["calls"] for s in results["by_owner"].values()) == hybrid["calls"]
    assert results["challenge_ms"]["estimated_hybrid"]["median"] == results["challenge_ms"]["warm_local"]
