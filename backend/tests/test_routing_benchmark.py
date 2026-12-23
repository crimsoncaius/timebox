import asyncio
import json

import pytest

from app.ai import decisions
from scripts import routing_benchmark as bench

REDIRECT = {"stay": "route", "destination": "habits", "action": "navigate", "day": "none"}


def answers(payload, values, confidence=1):
    return {"answers": {q: {"type": "choice", "confidence": confidence, "choice": values[q]}
                        for q in payload["questions"]}}


@pytest.mark.parametrize("dataset", bench.DATASETS)
def test_scripted_routes_cover_all_pages_and_never_call_a_provider(monkeypatch, dataset):
    async def offline(*args):
        pytest.fail("Unexpected provider request")

    cases = json.loads(bench.DATASETS[dataset].read_text())
    monkeypatch.setattr(decisions, "send", offline)
    monkeypatch.setattr(bench.router.get_settings(), "subq_api_key", "scripted")
    rows = [asyncio.run(bench.evaluate(case, live=False)) for case in cases]
    assert len({r["case"] for r in rows}) == len(rows)
    assert not bench.summarize(rows)["failures"]
    if dataset != "cases":
        return
    for page in bench.router.SPECIALISTS:
        assert any(r["origin"] == page and r["actual"] == [page, "act"] for r in rows)
        for action in ("navigate", "act"):
            assert any(r["origin"] not in ("quick", page) and r["actual"] == [page, action] for r in rows)


def test_holdout_does_not_repeat_development_requests():
    holdout = json.loads(bench.DATASETS["holdout"].read_text())
    assert not {c[2].lower() for c in holdout} & {c[2].lower() for c in bench.CASES}


@pytest.mark.parametrize("failure", ["no_key", "timeout", "invalid", "low", "stay", "destination", "action", "day"])
def test_recognizable_navigation_never_overrides_model_or_rejection(monkeypatch, failure):
    async def request(payload, timeout):
        assert failure != "no_key"
        if failure == "timeout":
            raise TimeoutError
        values = dict(REDIRECT, stay="stay" if failure == "stay" else "route")
        if failure == "invalid":
            values = dict.fromkeys(values, "bogus")
        result = answers(payload, values)
        for q, answer in result["answers"].items():
            if failure in ("low", q) and failure != "stay":
                answer["confidence"] = 0.79
        return result

    monkeypatch.setattr(bench.router.get_settings(), "subq_api_key", None if failure == "no_key" else "fake")
    monkeypatch.setattr(decisions, "send", request)
    result = asyncio.run(bench.router.decide("Open Habits", {"page": "day"}, {}))
    assert result == bench.router.Route("habits" if failure in ("action", "day") else "day")


def test_benchmark_distinguishes_correct_outcome_from_rejected_decision(monkeypatch):
    async def request(payload, timeout):
        return answers(payload, {"stay": "stay", **REDIRECT}, 0.1)

    monkeypatch.setattr(bench.router.get_settings(), "subq_api_key", "fake")
    monkeypatch.setattr(decisions, "send", request)
    row = asyncio.run(bench.evaluate(["low", "day", "Track lunch", "day", "act"], live=True))
    summary = bench.summarize([row])
    assert summary["correct"] == 1 and summary["exact_paths"] == 0
    assert summary["questions"]["stay"]["rejected"] == 1
    assert summary["failures"] == ["low"]


def test_other_named_date_satisfies_an_expected_act_path(monkeypatch):
    async def request(payload, timeout):
        return answers(payload, {"stay": "route", "destination": "chronicle", "action": "navigate", "day": "other"})

    monkeypatch.setattr(bench.router.get_settings(), "subq_api_key", "fake")
    monkeypatch.setattr(decisions, "send", request)
    row = asyncio.run(bench.evaluate(["dated", "day", "Open Chronicle for May 8", "chronicle", "act"], live=True))
    assert row["correct"] and row["path_correct"]


def test_benchmark_records_batched_redirect_questions_and_cancellation(monkeypatch):
    async def scenario():
        redirect_started = asyncio.Event()

        async def request(payload, timeout):
            if "destination" in payload["questions"]:
                redirect_started.set()
                await asyncio.Future()
            await redirect_started.wait()
            return {**answers(payload, {"stay": "stay"}, 0.9), "usage": {"input_tokens": 7}}

        monkeypatch.setattr(decisions, "send", request)
        row = await asyncio.wait_for(bench.evaluate(["stay", "day", "Track lunch", "day", "act"], live=True), 2)
        calls = {step["call"]: step for step in row["steps"]}
        assert row["correct"] and row["path_correct"]
        assert calls["stay"]["questions"]["stay"]["raw"] == "stay"
        assert calls["redirect"]["cancelled"]
        assert set(calls["redirect"]["questions"]) == {"destination", "action", "day"}
        summary = bench.summarize([row])
        assert summary["calls"] == 2 and summary["by_call"]["redirect"]["cancelled"] == 1
        assert summary["questions"]["destination"]["rejected"] == 0
        assert summary["reported_input_tokens"] == 7

    monkeypatch.setattr(bench.router.get_settings(), "subq_api_key", "fake")
    asyncio.run(scenario())


def test_local_owner_is_scored_without_counting_a_cloud_request(monkeypatch):
    async def local(message):
        return bench.router.quick_owner.Prediction(decisions.Answer("habits", 0.999))

    monkeypatch.setattr(bench.router.quick_owner, "predict", local)
    row = asyncio.run(bench.evaluate(["habit", "quick", "Tick reading", "habits", "handoff"], live=True))
    summary = bench.summarize([row])
    assert summary["questions"]["owner"]["correct"] == 1
    assert summary["calls"] == 0 and not summary["by_call"]
