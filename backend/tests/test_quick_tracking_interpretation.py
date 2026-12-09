import asyncio
import datetime as dt
import json

import httpx
import pytest

from app.services import quick_tracking_interpretation as lab
from app.services import quick_tracking_provider as provider

NOW = dt.datetime(2026, 10, 24, 8, 0, tzinfo=dt.UTC)
def state():
    return {"timezone": "Asia/Singapore", "task_types": ["Work", "Meals"], "blocks": []}


@pytest.mark.parametrize("action", [None, "stop"])
def test_extraction_requires_action_and_failed_model_never_defaults_to_now(monkeypatch, action):
    calls = []
    async def choice(*args):
        return lab.Decision(action=action), {"model_calls": 1}, {"choice": "stop" if action else "no_change"}
    async def timing(*args):
        return "extract", {"model_calls": 1}, {}
    async def extraction(*args):
        calls.append("extract")
        raise TimeoutError()
    monkeypatch.setattr(lab, "interpret_choice", choice)
    monkeypatch.setattr(lab, "interpret_timing", timing)
    monkeypatch.setattr(lab, "extract_time", extraction)
    if action:
        from fastapi import HTTPException
        with pytest.raises(HTTPException):
            asyncio.run(lab.interpret_workflow(state(), "request", NOW))
        assert calls == ["extract"]
    else:
        decision, _, validation = asyncio.run(lab.interpret_workflow(state(), "request", NOW))
        assert decision.action is None and "effective_at" not in validation and not calls

@pytest.mark.parametrize(
    "seconds,accepted", [(0, True), (300, True), (8 * 3600, True), (-1, False), (86400, False)]
)
def test_today_limits_use_reporting_zone(seconds, accepted):
    received = dt.datetime(2026, 10, 24, 0, 5, tzinfo=dt.UTC)  # 08:05 Singapore
    value = lab.ExtractedTime(kind="relative", seconds_ago=float(seconds), local_datetime=None)
    if accepted:
        assert lab.resolve_time(value, received, "Asia/Singapore") == (received - dt.timedelta(seconds=seconds), None)
    else:
        with pytest.raises(ValueError):
            lab.resolve_time(value, received, "Asia/Singapore")


def test_midnight_future_clock_and_dst_are_rejected():
    received = dt.datetime(2026, 10, 23, 16, 5, tzinfo=dt.UTC)  # local 00:05
    with pytest.raises(ValueError, match="both a start and an end"):
        lab.resolve_time(
            lab.ExtractedTime(kind="relative", seconds_ago=600.0, local_datetime=None),
            received,
            "Asia/Singapore",
        )
    for clock in ["2026-10-24T00:06:00", "2026-10-23T23:59:00"]:
        with pytest.raises(ValueError):
            lab.resolve_time(
                lab.ExtractedTime(kind="local", seconds_ago=None, local_datetime=clock),
                received,
                "Asia/Singapore",
            )
    for clock, instant in [
        ("2026-11-01T01:30:00", dt.datetime(2026, 11, 1, 12, tzinfo=dt.UTC)),
        ("2026-03-08T02:30:00", dt.datetime(2026, 3, 8, 12, tzinfo=dt.UTC)),
    ]:
        with pytest.raises(ValueError, match="ambiguous or does not exist"):
            lab.resolve_time(
                lab.ExtractedTime(kind="local", seconds_ago=None, local_datetime=clock),
                instant,
                "America/New_York",
            )



@pytest.mark.parametrize(
    "route,expected_calls", [("now", 2), ("extract", 3), ("future", 2)]
)
def test_parallel_workflow_routes_and_costs(route, expected_calls, monkeypatch):
    async def scenario():
        entered = set()
        both = asyncio.Event()

        async def activity(s, message, now):
            entered.add("activity")
            if len(entered) == 2:
                both.set()
            await asyncio.wait_for(both.wait(), 0.5)
            return (
                lab.Decision(action="track", task_type="Meals"),
                {"model_calls": 1, "cost_usd": 0.01},
                {"choice": "track_1", "attempts": []},
            )

        async def timing(s, message, now):
            entered.add("timing")
            if len(entered) == 2:
                both.set()
            await asyncio.wait_for(both.wait(), 0.5)
            return route, {"model_calls": 1, "cost_usd": 0.02}, {"attempts": []}

        async def extract(s, message, now):
            assert entered == {"activity", "timing"}
            return (
                lab.ExtractedTime(kind="relative", seconds_ago=300.0, local_datetime=None),
                {"model_calls": 1, "cost_usd": 0.03},
                {"attempts": []},
            )

        monkeypatch.setattr(lab, "interpret_choice", activity)
        monkeypatch.setattr(lab, "interpret_timing", timing)
        monkeypatch.setattr(lab, "extract_time", extract)
        decision, usage, validation = await lab.interpret_workflow(state(), "request", NOW)
        assert usage["model_calls"] == expected_calls
        assert usage["cost_usd"] == pytest.approx(0.06 if expected_calls == 3 else 0.03)
        if route == "future":
            assert decision.action is None and "effective_at" not in validation
        else:
            assert validation["effective_at"] == lab.stamp(
                NOW - dt.timedelta(seconds=300 if route == "extract" else 0)
            )

    asyncio.run(scenario())


def test_explicit_yesterday_range_uses_reporting_time_zone():
    value = lab.ExtractedTime(kind="local", seconds_ago=None, local_datetime="2026-10-23T15:00:00",
                              local_end_datetime="2026-10-23T16:00:00")
    assert lab.resolve_time(value, NOW, "Asia/Singapore") == (
        dt.datetime(2026, 10, 23, 7, tzinfo=dt.UTC), dt.datetime(2026, 10, 23, 8, tzinfo=dt.UTC))
    with pytest.raises(ValueError, match="after the start"):
        lab.resolve_time(value.model_copy(update={"local_end_datetime": "2026-10-23T14:00:00"}), NOW, "Asia/Singapore")
    with pytest.raises(ValueError, match="Future times"):
        lab.resolve_time(value.model_copy(update={"local_end_datetime": "2026-10-25T15:00:00"}), NOW, "Asia/Singapore")


def test_assistant_route_ignores_tracking_timing_and_emits_no_activity(monkeypatch):
    async def choose(payload, name):
        assert "assistant" in payload["questions"][name]["criteria"]
        return "assistant", {"model_calls": 1}, {"confidence": 1}

    async def unavailable_timing(*args):
        raise TimeoutError()

    monkeypatch.setattr(lab, "choose", choose)
    monkeypatch.setattr(lab, "interpret_timing", unavailable_timing)
    ordinary = state()
    assert "assistant" not in lab.choice_payload(ordinary, "plan tomorrow", NOW)["questions"]["outcome"]["criteria"]
    decision, _, validation = asyncio.run(lab.interpret_workflow(
        ordinary | {"allow_assistant": True}, "Stop tracking and plan tomorrow", NOW,
    ))
    assert decision.action is None
    assert validation["choice"] == "assistant"
    assert "effective_at" not in validation


def test_large_task_catalog_admits_exact_match_and_keeps_neutral_fallback(monkeypatch):
    paths = [f"Other {n}" for n in range(300)] + ["Exercise / Cycling", "unspecified", "Reading"]
    settings = {**state(), "task_types": paths, "recent_types": ["Reading"]}
    async def request(payload):
        criteria = payload["questions"]["outcome"]["criteria"]
        assert len(criteria) == 255
        assert {"Track: Reading", "Track: unspecified"} <= set(criteria.values())
        match = next(k for k, v in criteria.items() if v == "Track: Exercise / Cycling")
        return {"answers": {"outcome": {"type": "choice", "choice": match, "confidence": 1.0}}}, {}, {}

    monkeypatch.setattr(lab, "provider_request", request)
    decision, _, _ = asyncio.run(lab.interpret_choice(settings, "I was cycling", NOW))
    assert decision.task_type == "Exercise / Cycling"


@pytest.mark.parametrize("fail_status,retry_count,use_fallback", [(503, 2, True), (404, 1, True), (401, 1, False)])
def test_openrouter_bounded_retry_and_choice_fallback(monkeypatch, fail_status, retry_count, use_fallback):
    settings = provider.get_settings()
    monkeypatch.setattr(settings, "openrouter_api_key", "test-key")
    monkeypatch.setattr(settings, "quick_tracking_decision_model", "example/decision")
    monkeypatch.setattr(settings, "quick_tracking_fallback_model", "example/fallback")
    calls = []

    def handle(request):
        calls.append(str(request.url))
        payload = json.loads(request.content)
        if str(request.url) == provider.DECISIONS:
            assert payload["model"] == "example/decision"
            return httpx.Response(fail_status)
        assert payload["model"] == "example/fallback"
        schema = payload["response_format"]["json_schema"]["schema"]
        assert "track_1" in schema["properties"]["choice"]["enum"]
        return httpx.Response(200, json={
            "choices": [{"message": {"content": '{"choice":"track_1"}'}}], "usage": {"cost": 0.001}})

    client = httpx.AsyncClient
    monkeypatch.setattr(provider.httpx, "AsyncClient", lambda **kwargs: client(transport=httpx.MockTransport(handle), **kwargs))
    if use_fallback:
        decision, usage, evidence = asyncio.run(lab.interpret_choice(state(), "lunch", NOW))
        assert decision.task_type == "Meals"
        assert usage["model_calls"] == retry_count + 1 and usage["cost_usd"] is None
        assert usage["known_cost_usd"] == 0.001
        assert "confidence" not in evidence
    else:
        with pytest.raises(provider.ProviderFailure):
            asyncio.run(lab.interpret_choice(state(), "lunch", NOW))
    assert calls == [provider.DECISIONS] * retry_count + ([provider.CHAT] if use_fallback else [])


