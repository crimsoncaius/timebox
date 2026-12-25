import asyncio
import json

import pytest

from scripts import quick_fast_path as bench

GYM = bench.Case("phrases", "Gym", ["Exercise", "Work"], None, "track", [0])
STOP = bench.Case("stop", "Stop", ["Exercise", "Work"], "Work", "stop", [])
DEFER = bench.Case("guard", "Track gym yesterday", ["Exercise", "Work"], None, "review", [])
FAST = dict(action=["track", 0.8], handling=["simple", 0.8], task_type=["type_0", 0.34], ms=400)


@pytest.mark.parametrize(
    "changes",
    [
        {"handling": ["review", 1]},
        {"handling": ["simple", 0.79]},
        {"action": ["track", 0.79]},
        {"action": ["other", 1]},
        {"action": ["stop", 1]},
        {"task_type": ["none", 1]},
        {"error": "timeout"},
    ],
)
def test_ineligible_falls_back(changes):
    assert bench.accept(GYM, {**FAST, **changes}, 0.8) is None


def test_stop_requires_timer_but_no_type():
    result = {**FAST, "action": ["stop", 1], "task_type": ["none", 1]}
    assert bench.correct(STOP, bench.accept(STOP, result, 0.8, 0.83))
    assert not bench.accept(GYM, result, 0.8)


def test_one_call_excludes_label(monkeypatch):
    async def send(body, timeout):
        assert body["state"] == {"name": "Gym", "running_timer": None}
        assert set(body["questions"]) == {"action", "handling", "task_type"}
        return {
            "answers": {
                q: dict(type="choice", choice=FAST[q][0], confidence=FAST[q][1]) for q in body["questions"]
            }
        }

    monkeypatch.setattr(bench.decisions, "send", send)
    result = asyncio.run(bench.fast(GYM))
    assert bench.correct(GYM, bench.accept(GYM, result, 0.8))
    assert bench.accept(GYM, result, 0.8, 0.7) is None


def test_latency_counts_fallback_and_policy_violations():
    current = dict(action="track", live=True, index=1, ms=1200)
    result = bench.score(
        [(0, GYM), (1, GYM), (2, DEFER)],
        {0: FAST, 1: {"error": "timeout", "ms": 1500}, 2: FAST},
        {0: current, 1: current},
        0.8,
    )
    assert result["violations"] == [2]
    assert result["counts"]["baseline_correct"] == 0
    assert result["counts"]["policy_correct"] == 1
    assert result["counts"]["policy_wrong_type"] == 1
    assert result["projected_ms"]["median"] == (400 + 2700) / 2


def test_parallel_replay_uses_slower_time_and_dedicated_category(tmp_path):
    (tmp_path / "run.json").write_text(
        json.dumps(dict(snapshot=bench.SNAPSHOT, models={"subq": bench.decisions.MODEL}))
    )
    (tmp_path / "subq.jsonl").write_text(json.dumps(dict(case=0, index=1, confidence=0.6, ms=510)))
    combined = bench.parallel_types(tmp_path, {0: FAST}, [(0, GYM)])
    assert combined[0]["ms"] == 510
    assert combined[0]["task_type"] == ["type_1", 0.6]
    assert FAST["task_type"][0] == "type_0"


def test_parallel_overlaps_without_leaking_catalog_to_action_call(monkeypatch):
    async def run():
        both_started = asyncio.Event()
        seen = []

        async def send(body, timeout):
            seen.append(body)
            if len(seen) == 2:
                both_started.set()
            await asyncio.wait_for(both_started.wait(), 1)
            if "task_type" in body["questions"]:
                assert body["state"] == {"name": "Gym"}
                assert set(body["questions"]) == {"task_type"}
                assert body["questions"]["task_type"]["criteria"]["type_1"] == "Work"
            else:
                assert body["state"] == {"name": "Gym", "running_timer": None}
                assert set(body["questions"]) == {"action", "handling"}
            return {
                "answers": {
                    key: dict(type="choice", choice=FAST[key][0], confidence=FAST[key][1])
                    for key in body["questions"]
                }
            }

        monkeypatch.setattr(bench.decisions, "send", send)
        result = await bench.parallel(GYM)
        assert len(seen) == 2
        assert bench.correct(GYM, bench.accept(GYM, result, 0.8))
        assert min(result["gate_ms"], result["type_ms"]) >= 0

    asyncio.run(run())


def test_invalid_parallel_leg_defers_and_finishes_both(monkeypatch):
    finished = []

    async def send(body, timeout):
        if "task_type" in body["questions"]:
            assert body["state"]["current_task_type"] == "Work"
            raise TimeoutError
        await asyncio.sleep(0)
        finished.append("gate")
        return {
            "answers": {
                k: dict(type="choice", choice=FAST[k][0], confidence=FAST[k][1]) for k in body["questions"]
            }
        }

    monkeypatch.setattr(bench.decisions, "send", send)
    with pytest.raises(bench.providers.ProviderUnavailable):
        asyncio.run(bench.parallel(STOP))
    assert finished == ["gate"]


def test_standalone_parallel_report_keeps_pair_time(tmp_path):
    ds = [GYM]
    (tmp_path / "parallel.json").write_text(
        json.dumps({"digest": bench.digest(ds), "inputs": bench.parallel_digest(ds)})
    )
    (tmp_path / "parallel.jsonl").write_text(json.dumps(dict(FAST, i=0, gate_ms=370, type_ms=390)))
    report = bench.report(ds, tmp_path, use_parallel=True)
    assert report["timing"]["ms"]["median"] == 400
    assert report["0.8"]["phrases"]["current_ms"] is None
    assert report["0.8"]["phrases"]["counts"]["direct_correct"] == 1
    with pytest.raises(ValueError, match="changed"):
        bench.report([STOP], tmp_path, use_parallel=True)
