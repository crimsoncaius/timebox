import asyncio

import pytest

from scripts import quick_fresh as fresh

GYM = fresh.bench.Case("short", "Gym", ["Exercise", "Work"], None, "track", [0])
HOLD = fresh.bench.Case("negative", "Don't start", GYM.paths, None, "review", [])
NO_MATCH = fresh.bench.Case("unmatched", "Dusting", GYM.paths, None, "review", [])
BASE = dict(i=0, ms=415, action=["track", 0.80], handling=["simple", 0.80], task_type=["type_0", 0.5])


def test_policies_are_locked():
    assert fresh.outcome(GYM, BASE, fresh.POLICIES["fast"]) == "correct"
    low_type = dict(BASE, task_type=["type_0", 0.499])
    assert fresh.outcome(GYM, low_type, fresh.POLICIES["fast"]) == "defer"
    assert fresh.outcome(GYM, low_type, fresh.POLICIES["parallel"]) == "correct"
    lower = dict(BASE, action=["track", 0.70], handling=["simple", 0.70])
    assert fresh.outcome(GYM, lower, fresh.POLICIES["fast"]) == "defer"
    assert fresh.outcome(GYM, lower, fresh.POLICIES["parallel"]) == "correct"
    assert fresh.outcome(GYM, dict(lower, handling=["simple", 0.699]), fresh.POLICIES["parallel"]) == "defer"


def test_report_distinguishes_errors_and_pairs_by_input():
    logs = {
        "fast": [dict(BASE, i=2), BASE, dict(BASE, i=1)],
        "parallel": [
            dict(BASE, task_type=["type_1", 1]),
            dict(i=1, ms=1500, error="timeout"),
            dict(BASE, i=2, task_type=["none", 0.9]),
        ],
    }
    result = fresh.summarize([GYM, HOLD, NO_MATCH], logs)
    assert result["totals"]["fast"]["counts"] == dict(correct=1, unsafe=1, unmatched=1)
    assert result["totals"]["parallel"]["counts"] == dict(wrong_type=1, defer=2)
    assert result["totals"]["parallel"]["errors"] == 1
    assert result["paired_live"] == {"correct/wrong_type": 1}
    assert result["errors_by_index"] == {"fast": [1, 2], "parallel": [0]}
    with pytest.raises(ValueError):
        fresh.summarize([GYM, HOLD], logs)


def test_only_calls_subq_and_resumes(tmp_path, monkeypatch):
    calls = []

    async def send(payload, timeout):
        calls.append(payload)
        return {
            "answers": {
                q: dict(type="choice", choice=BASE[q][0], confidence=BASE[q][1]) for q in payload["questions"]
            }
        }

    monkeypatch.setattr(fresh.bench.decisions, "send", send)
    monkeypatch.setattr(fresh.bench.providers, "decisions_ready", lambda: True)
    asyncio.run(fresh.run([GYM], tmp_path, None))
    asyncio.run(fresh.run([GYM], tmp_path, None))
    assert len(calls) == 3
    assert sorted(len(p["questions"]) for p in calls) == [1, 2, 3]
    assert fresh.report([GYM], tmp_path)["paired_live"] == {"correct/correct": 1}
    with pytest.raises(ValueError):
        fresh.report([HOLD], tmp_path)


def test_retry_preserves_failed_attempt_and_only_replaces_failure(tmp_path, monkeypatch):
    async def send(payload, timeout):
        return {
            "answers": {
                q: dict(type="choice", choice=BASE[q][0], confidence=BASE[q][1]) for q in payload["questions"]
            }
        }

    monkeypatch.setattr(fresh.bench.decisions, "send", send)
    monkeypatch.setattr(fresh.bench.providers, "decisions_ready", lambda: True)
    asyncio.run(fresh.run([GYM], tmp_path, None))
    (tmp_path / "fast.jsonl").write_text('{"i":0,"ms":1501,"error":"timeout"}\n')
    asyncio.run(fresh.run([GYM], tmp_path, None, retry=True))
    assert fresh.report([GYM], tmp_path)["totals"]["fast"]["errors"] == 1
    assert fresh.report([GYM], tmp_path / "retry")["totals"]["fast"]["errors"] == 0
    assert (tmp_path / "parallel.jsonl").read_bytes() == (tmp_path / "retry/parallel.jsonl").read_bytes()
