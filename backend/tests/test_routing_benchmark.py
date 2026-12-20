import asyncio

import pytest

from scripts import routing_benchmark as bench


def test_scripted_routes_cover_all_pages_and_never_call_a_provider(monkeypatch):
    async def offline(*args):
        pytest.fail("Unexpected provider request")

    monkeypatch.setattr(bench.router.assistant_commands, "_request", offline)
    monkeypatch.setattr(bench.router.get_settings(), "subq_api_key", "scripted")
    rows = [asyncio.run(bench.evaluate(case, live=False)) for case in bench.CASES]
    assert len({r["case"] for r in rows}) == len(rows)
    assert not bench.summarize(rows)["failures"]
    for page in bench.router.SPECIALISTS:
        assert any(r["origin"] == page and r["actual"] == [page, "act"] for r in rows)
        for action in ("navigate", "act"):
            assert any(r["origin"] not in ("quick", page) and r["actual"] == [page, action] for r in rows)


@pytest.mark.parametrize("failure", ["no_key", "timeout", "invalid", "low", "stay", "destination", "action"])
def test_recognizable_navigation_never_overrides_model_or_rejection(monkeypatch, failure):
    async def request(url, key, payload, timeout):
        (stage,) = payload["questions"]
        assert failure != "no_key"
        if failure == "timeout":
            raise TimeoutError
        choice = {"stay": "route", "destination": "habits", "action": "navigate"}[stage]
        if failure == "stay":
            choice = "stay"
        if failure == "invalid":
            choice = "bogus"
        confidence = 0.79 if failure in ("low", stage) and failure != "stay" else 1
        return {"answers": {stage: {"type": "choice", "confidence": confidence, "choice": choice}}}

    monkeypatch.setattr(bench.router.get_settings(), "subq_api_key", None if failure == "no_key" else "fake")
    monkeypatch.setattr(bench.router.assistant_commands, "_request", request)
    result = asyncio.run(bench.router.decide("Open Habits", {"page": "day"}, {}))
    assert result == bench.router.Route("habits" if failure == "action" else "day")


def test_benchmark_distinguishes_correct_outcome_from_rejected_decision(monkeypatch):
    async def request(*args):
        return {"answers": {"stay": {"choice": "stay", "type": "choice", "confidence": 0.1}}}

    monkeypatch.setattr(bench.router.get_settings(), "subq_api_key", "fake")
    monkeypatch.setattr(bench.router.assistant_commands, "_request", request)
    row = asyncio.run(bench.evaluate(["low", "day", "Track lunch", "day", "act"], live=True))
    summary = bench.summarize([row])
    assert summary["correct"] == 1 and summary["exact_paths"] == 0
    assert summary["stages"]["stay"]["rejected"] == 1
    assert summary["failures"] == ["low"]


def test_benchmark_records_concurrent_results_by_stage_and_ignores_unused_choices(monkeypatch):
    async def scenario():
        action_started = asyncio.Event()

        async def request(url, key, payload, timeout):
            stage, = payload["questions"]
            if stage == "stay":
                await action_started.wait()
            elif stage == "destination":
                await asyncio.Future()
            else:
                action_started.set()
            choice = {"stay": "stay", "action": "navigate"}[stage]
            return {"answers": {stage: {"type": "choice", "confidence": 0.9, "choice": choice}}}

        monkeypatch.setattr(bench.router.assistant_commands, "_request", request)
        case = ["stay", "day", "Track lunch", "day", "act"]
        row = await asyncio.wait_for(bench.evaluate(case, live=True), 2)
        steps = {step["stage"]: step for step in row["steps"]}
        assert row["correct"] and row["path_correct"]
        assert steps["stay"]["raw"] == "stay" and steps["action"]["raw"] == "navigate"
        assert steps["destination"]["cancelled"]
        summary = bench.summarize([row])
        assert summary["calls"] == 3 and summary["stages"]["destination"]["cancelled"] == 1
        assert summary["stages"]["destination"]["rejected"] == 0

    monkeypatch.setattr(bench.router.get_settings(), "subq_api_key", "fake")
    asyncio.run(scenario())
