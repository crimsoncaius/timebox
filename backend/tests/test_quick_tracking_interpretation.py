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


@pytest.mark.parametrize("message,enabled", [
    ("Open Tasks.", False), ("Open Battle Plan.", False), ("Don't open Chronicle.", True),
    ("Open Battle Plan and stop tracking.", True), ("Track work block called Open Chronicle.", True),
])
def test_navigation_shortcut_requires_whole_request_and_capability(monkeypatch, message, enabled):
    async def choose(payload, name):
        return ("no_change" if name == "outcome" else "now"), {"model_calls": 1}, {}

    monkeypatch.setattr(lab, "choose", choose)
    decision, usage, validation = asyncio.run(lab.interpret_workflow(state() | {"allow_assistant": enabled}, message, NOW))
    assert usage["model_calls"] == 2 and decision.action is None and validation["choice"] == "no_change"


@pytest.mark.parametrize("clock", ["11:40 PM.", "11:40 p.m.", "4:01 P-M", "5 PM"])
def test_future_since_clock_cannot_roll_back_to_yesterday(monkeypatch, clock):
    async def choose(payload, name):
        return ("track_0" if name == "outcome" else "extract"), {"model_calls": 1}, {}

    monkeypatch.setattr(lab, "choose", choose)
    monkeypatch.setattr(lab, "extract_time", lambda *_: pytest.fail("Must not infer a date for a future clock"))
    decision, _, validation = asyncio.run(lab.interpret_workflow(state(), f"I've been coding since {clock}", NOW))
    assert decision.action is None and "effective_at" not in validation
    assert validation["timing"] == "future" and "Future times" in validation["rejection"]


@pytest.mark.parametrize("phrase", [
    "since 3:30 PM", "since 4:00 PM", "since 12:30 PM", "since 12 AM", "since 11:40 AM", "since 11:40",
    "since 11:40 PM yesterday", "since yesterday at 11:40 PM", "since 11:40 PM, actually 2 PM",
    "yesterday since 11:40 PM", "Monday since 5 PM", "a block called Since 5 PM",
    "from 11:40 PM to midnight yesterday", "since 13:20 PM",
])
def test_other_timing_still_uses_interpreter(monkeypatch, phrase):
    async def choose(payload, name):
        return "extract", {"model_calls": 1}, {}

    monkeypatch.setattr(lab, "choose", choose)
    route, _, _ = asyncio.run(lab.interpret_timing(state(), f"I've been coding {phrase}", NOW))
    assert route == "extract"


@pytest.mark.parametrize("message,expected", [
    ("I've been reading since 3:30 PM.", "2026-10-24T07:30:00+00:00"),
    ("Start tracking reading at 2:05 P-M.", "2026-10-24T06:05:00+00:00"),
    ("Track reading at 12 p.m.", "2026-10-24T04:00:00+00:00"),
    ("I started reading at 12 AM.", "2026-10-23T16:00:00+00:00"),
    ("Start tracking reading at 6 PM.", None),
])
def test_simple_selected_activity_clock_skips_extraction(monkeypatch, message, expected):
    async def choose(payload, name):
        return ("track_0" if name == "outcome" else "extract"), {"model_calls": 1}, {}

    monkeypatch.setattr(lab, "choose", choose)
    monkeypatch.setattr(lab, "extract_time", lambda *_: pytest.fail("Unnecessary time extraction"))
    decision, usage, validation = asyncio.run(lab.interpret_workflow(
        state() | {"task_types": ["Personal / Reading"]}, message, NOW,
    ))
    assert usage["model_calls"] == 2
    assert validation.get("effective_at") == expected
    if expected is None:
        assert decision.action is None and "Future times" in validation["rejection"]
    else:
        assert decision.task_type == "Personal / Reading"


@pytest.mark.parametrize("message", [
    "Track reading at 2:05", "Track reading at 13 PM", "Track writing at 2 PM",
    "Track reading yesterday at 2 PM", "Track reading block named At 2 PM",
    "Track reading from noon to 2 PM", "Track reading at 3 PM, sorry, at 2 PM",
    "Don't track reading at 2 PM", "Start tracking at start tracking reading at 2 PM",
])
def test_no_local_shortcut_for_unclear_or_mismatched_clock(message):
    assert lab.activity_clock(message, "Reading", NOW, "Asia/Singapore") is None


@pytest.mark.parametrize("month,day,clock", [(3, 8, "2:30 AM"), (11, 1, "1:30 AM")])
def test_activity_clock_preserves_dst_checks(month, day, clock):
    received = dt.datetime(2026, month, day, 18, tzinfo=dt.UTC)
    timezone = "America/New_York"
    value = lab.activity_clock(f"Track reading at {clock}", "Reading", received, timezone)
    with pytest.raises(ValueError, match="ambiguous or does not exist"):
        lab.resolve_time(value, received, timezone)


@pytest.mark.parametrize("message,expected_seconds", [
    ("Start tracking reading, actually writing, 10 minutes ago.", 600),
    ("I finished 10 minutes ago. Stop tracking.", 600),
    ("Started work 50 minutes ago.", 3000),
    ("I started work 1 hour ago.", 3600),
    ("Track work 45 seconds ago.", 45),
    ("Stop tracking 5, sorry, 15 minutes ago.", 300),
    ("I started an hour and 10 minutes ago.", 300),
    ("I started 1.5 hours ago.", 300),
    ("Track a block named 10 minutes ago.", 300),
])
def test_only_single_explicit_elapsed_quantity_overrides_model_arithmetic(message, expected_seconds):
    value = lab.ExtractedTime(kind="relative", seconds_ago=300, local_datetime=None)
    assert lab.resolve_time(value, NOW, "Asia/Singapore", message) == (NOW - dt.timedelta(seconds=expected_seconds), None)


def test_elapsed_text_cannot_turn_ambiguous_or_future_into_an_action():
    for kind, seconds in [("ambiguous", None), ("relative", -300), ("relative", None)]:
        value = lab.ExtractedTime(kind=kind, seconds_ago=seconds, local_datetime=None)
        with pytest.raises(ValueError):
            lab.resolve_time(value, NOW, "Asia/Singapore", "Stop tracking 10 minutes ago.")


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


