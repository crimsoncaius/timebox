import asyncio
import datetime as dt
import json

import pytest
from fastapi import HTTPException

from app.services import assistant_agent
from app.services import quick_tracking_interpretation as lab
from tests.test_assistant_domain import tool_call

NOW = dt.datetime(2026, 10, 24, 8, 0, tzinfo=dt.UTC)


def interpret(monkeypatch, message, task_type="Personal / Reading", types=None, timing=None):
    state = {"timezone": "Asia/Singapore", "task_types": types or ["Personal / Reading"], "blocks": []}

    async def respond(models, messages):
        assert task_type in json.loads(messages[-1].content)["task_types"]
        return tool_call("TrackingDecision", {
            "outcome": "track", "task_type": task_type, "effective_time": timing, "question": None,
        })

    monkeypatch.setattr(assistant_agent, "create_models", lambda: [])
    monkeypatch.setattr(assistant_agent, "call_model", respond)
    return asyncio.run(lab.interpret_specialist(state, message, NOW))


@pytest.mark.parametrize("clock", ["11:40 PM.", "11:40 p.m.", "4:01 P-M", "5 PM"])
def test_future_since_clock_cannot_roll_back_to_yesterday(monkeypatch, clock):
    decision, _, validation = interpret(monkeypatch, f"I've been coding since {clock}")
    assert decision.action is None and "effective_at" not in validation
    assert "Future times" in validation["rejection"]


def test_invalid_timing_never_defaults_to_now(monkeypatch):
    with pytest.raises(HTTPException) as error:
        interpret(monkeypatch, "Track reading yesterday", timing={"kind": "local"})
    assert error.value.status_code == 502


def test_ambiguous_model_time_cannot_become_a_live_or_backdated_start(monkeypatch):
    decision, _, validation = interpret(monkeypatch, "Track reading at 2 PM", timing={
        "kind": "ambiguous", "local_datetime": None, "seconds_ago": None,
    })
    assert decision.action is None and "effective_at" not in validation


def test_large_catalog_keeps_exact_task_type(monkeypatch):
    types = ["unspecified", *[f"topic/{i}" for i in range(300)], "Cycling"]
    decision, _, _ = interpret(monkeypatch, "Track cycling", "Cycling", types)
    assert decision.task_type == "Cycling"


@pytest.mark.parametrize("message,expected", [
    ("I've been reading since 3:30 PM.", "2026-10-24T07:30:00+00:00"),
    ("Start tracking reading at 2:05 P-M.", "2026-10-24T06:05:00+00:00"),
    ("Track reading at 12 p.m.", "2026-10-24T04:00:00+00:00"),
    ("I started reading at 12 AM.", "2026-10-23T16:00:00+00:00"),
    ("Start tracking reading at 6 PM.", None),
])
def test_simple_selected_activity_clock_uses_one_call(monkeypatch, message, expected):
    decision, usage, validation = interpret(monkeypatch, message)
    assert usage["model_calls"] == 1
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



def test_explicit_yesterday_range_uses_reporting_time_zone():
    value = lab.ExtractedTime(kind="local", seconds_ago=None, local_datetime="2026-10-23T15:00:00",
                              local_end_datetime="2026-10-23T16:00:00")
    assert lab.resolve_time(value, NOW, "Asia/Singapore") == (
        dt.datetime(2026, 10, 23, 7, tzinfo=dt.UTC), dt.datetime(2026, 10, 23, 8, tzinfo=dt.UTC))
    with pytest.raises(ValueError, match="after the start"):
        lab.resolve_time(value.model_copy(update={"local_end_datetime": "2026-10-23T14:00:00"}), NOW, "Asia/Singapore")
    with pytest.raises(ValueError, match="Future times"):
        lab.resolve_time(value.model_copy(update={"local_end_datetime": "2026-10-25T15:00:00"}), NOW, "Asia/Singapore")
