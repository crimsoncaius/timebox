"""Production Q1 policy, separate from benchmark selection and the tracking interpreter."""

import asyncio
import json
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.ai import decisions
from app.services.quick_tracking import QuickOwnerHint
from app.services import assistant_ambient as router
from app.services import product_analytics as analytics
from app.services.account_context import current_owner


@pytest.fixture
def models(monkeypatch):
    send = AsyncMock(
        return_value={"answers": {"owner": {"type": "choice", "choice": "day", "confidence": 0.4}}}
    )
    events = []
    monkeypatch.setattr(decisions, "send", send)
    monkeypatch.setattr(router.providers, "decisions_ready", lambda: True)
    monkeypatch.setattr(analytics, "publish", lambda owner, batch: events.extend(batch))
    return send, events


def test_navigation_skips_both_models(models):
    send, events = models
    assert asyncio.run(router.decide_quick("Open Habits")) == "habits"
    send.assert_not_awaited()
    assert events == []


@pytest.mark.parametrize("choice", ["habits", "continue", "clarify", "battle_plan"])
def test_local_threshold_is_inclusive_and_never_calls_snap(models, choice):
    send, events = models
    phone = QuickOwnerHint(choice=choice, confidence=0.99, elapsed_ms=42)
    assert asyncio.run(router.decide_quick("private words", phone=phone)) == choice
    send.assert_not_awaited()
    name, fields = events[0]
    assert name == "quick_owner_decided"
    assert fields["source"] == "phone" and fields["local_ms"] == 42 and not fields["cloud_called"]
    assert "disagreed" not in fields and "private words" not in json.dumps(fields)


@pytest.mark.parametrize(
    "reason", ["uncertain", "unsupported", "unavailable", "invalid", "error", "timeout", "busy"]
)
def test_fallback_calls_snap_once_and_keeps_uncertain_nontracking_choice(models, reason):
    send, events = models
    phone = (
        QuickOwnerHint(choice="habits", confidence=0.9899, elapsed_ms=30)
        if reason == "uncertain"
        else QuickOwnerHint(reason=reason, elapsed_ms=1)
    )
    request_id = uuid4()
    assert asyncio.run(router.decide_quick("private words", request_id=request_id, phone=phone)) == "day"
    send.assert_awaited_once()
    body = send.await_args.args[0]
    assert body["state"] == {"message": "private words", "origin": {"page": "quick"}, "references": {}}
    assert set(body["questions"]["owner"]["criteria"]) == set(router.QUICK_OWNER_CHOICES)
    _, fields = events[0]
    assert fields["run_id"] == str(request_id)
    assert fields["source"] == "subq" and fields["fallback_reason"] == reason
    assert fields["cloud_called"] and fields["cloud_ms"] >= 0 and fields["local_ms"] >= 0
    assert fields.get("disagreed") is (True if reason == "uncertain" else None)
    assert "private words" not in json.dumps(fields)


@pytest.mark.parametrize("confidence,expected", [(0.79, "clarify"), (0.8, "continue")])
def test_running_timer_bypasses_local_and_only_sends_label(models, confidence, expected):
    send, events = models
    send.return_value["answers"]["owner"].update(choice="continue", confidence=confidence)
    current = {"task_type": "Exercise", "block_name": "private label", "end": None}
    phone = QuickOwnerHint(choice="internal", confidence=1.0, elapsed_ms=5)
    assert asyncio.run(router.decide_quick("Finished", current, phone=phone)) == expected
    assert send.await_args.args[0]["state"]["current_activity"] == {"label": "private label"}
    assert events[0][1]["fallback_reason"] == "active_timer"
    assert "private label" not in json.dumps(events)


def test_provider_failure_retains_specialist_recovery(models):
    send, events = models
    send.side_effect = TimeoutError
    assert asyncio.run(router.decide_quick("Track a lesson")) == "continue"
    assert events[0][1]["source"] == "specialist_recovery"


@pytest.mark.parametrize("hint", [None, {"choice": "save", "confidence": 1}, {"choice": "habits"}])
def test_absent_or_invalid_phone_result_uses_snap(hint, models):
    send, events = models
    phone = QuickOwnerHint(**hint, elapsed_ms=1) if hint else None
    assert asyncio.run(router.decide_quick("test", phone=phone)) == "day"
    send.assert_awaited_once()
    assert events[0][1]["fallback_reason"] == ("invalid" if hint else "no_phone_prediction")


def test_legacy_phone_request_keeps_original_shape_for_replay():
    phone = QuickOwnerHint(reason="unsupported", elapsed_ms=1)
    assert phone.model_dump(mode="json") == {
        "reason": "unsupported", "elapsed_ms": 1, "confidence": None, "choice": None,
    }


@pytest.mark.parametrize("timing", [
    {"model_was_warm": False},
    {"model_was_warm": False, "model_init_ms": 325, "inference_ms": 0},
    {"model_was_warm": True, "model_init_ms": 280, "inference_ms": 149},
])
def test_timeout_preserves_only_observed_timings(models, timing):
    send, events = models
    phone = QuickOwnerHint(reason="timeout", elapsed_ms=150, **timing)
    assert asyncio.run(router.decide_quick("private words", phone=phone)) == "day"
    assert set(send.await_args.args[0]["state"]) == {"message", "origin", "references"}
    _, fields = events[0]
    assert fields["fallback_reason"] == "timeout" and fields["source"] == "subq"
    keys = {"model_was_warm", "model_init_ms", "inference_ms"}
    assert {k: fields[k] for k in keys if k in fields} == timing


def test_phone_cannot_supply_action_arguments_or_out_of_range_scores(client):
    for fields in [
        {"confidence": 1.2}, {"confidence": True}, {"action": "track"}, {"habit_id": 1},
        {"model_was_warm": 1}, {"inference_ms": -1}, {"model_init_ms": 60001}, {"inference_ms": True},
    ]:
        body = dict(
            request_id=str(uuid4()),
            message="test",
            source="app",
            quick_owner_v1=dict(choice="continue", elapsed_ms=12, **fields),
        )
        assert client.post("/assistant/quick-tracking", json=body).status_code == 422


def test_posthog_context_and_account_isolation(monkeypatch):
    sent = []
    timing = dict(model_was_warm=False, model_init_ms=155, inference_ms=14)
    phone = QuickOwnerHint(choice="clarify", confidence=1.0, elapsed_ms=22, **timing)

    def intercept(destination, batch):
        sent.extend(batch)
        analytics._capacity.release()

    monkeypatch.setattr(analytics._pool, "submit", lambda func, *args: intercept(*args))
    owner = uuid4()
    with analytics.calendar_sync(analytics.Destination("test", "eu")):
        asyncio.run(router.decide_quick("secret", phone=phone))
        assert not sent
        token = current_owner.set(owner)
        try:
            asyncio.run(router.decide_quick("secret", phone=phone))
        finally:
            current_owner.reset(token)
    assert len(sent) == 1 and sent[0]["distinct_id"] == str(owner)
    assert timing.items() <= sent[0]["properties"].items()
    assert "secret" not in json.dumps(sent)


def test_quick_request_uses_local_before_starting_tracking_and_replays_once(client, models, monkeypatch):
    from app.services import quick_tracking

    send, events = models
    specialist = AsyncMock()
    monkeypatch.setattr(quick_tracking.language, "interpret_specialist", specialist)
    body = dict(request_id=str(uuid4()), message="Another five please", source="app", ambient_v1=True)
    timing = dict(model_was_warm=True, model_init_ms=390, inference_ms=18)
    body["quick_owner_v1"] = dict(choice="clarify", confidence=0.999, elapsed_ms=21, **timing)
    response = client.post("/assistant/quick-tracking", json=body).raise_for_status().json()
    assert response["clarification"] and response["action"] is None
    assert client.post("/assistant/quick-tracking", json=body).json() == response
    send.assert_not_awaited()
    specialist.assert_not_called()
    assert len(events) == 1
    assert timing.items() <= events[0][1].items()


def test_quick_cloud_still_overlaps_the_tracking_interpreter(client, models, monkeypatch):
    from app.services import quick_tracking

    send, events = models
    started = asyncio.Event()

    async def interpret(*args):
        started.set()
        return quick_tracking.language.Decision(action=None), {}, {"choice": "no_change"}

    async def wait_for_interpreter(*args, **kwargs):
        await asyncio.wait_for(started.wait(), 1)
        return {"answers": {"owner": {"type": "choice", "choice": "continue", "confidence": 1}}}

    send.side_effect = wait_for_interpreter
    monkeypatch.setattr(quick_tracking.language, "interpret_specialist", interpret)
    body = dict(request_id=str(uuid4()), message="Nothing to do", source="app", ambient_v1=True)
    response = client.post("/assistant/quick-tracking", json=body).raise_for_status().json()
    assert response["message"] == "No tracking change requested."
    assert events[0][1]["source"] == "subq"
