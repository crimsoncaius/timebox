"""Production Q1 policy, separate from benchmark selection and the tracking interpreter."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import numpy as np
import pytest

from app.ai import decisions, quick_owner
from app.services import assistant_ambient as router
from app.services import product_analytics as analytics
from app.services.account_context import current_owner


@pytest.fixture
def models(monkeypatch):
    local = AsyncMock(return_value=quick_owner.Prediction(decisions.Answer("habits", 0.99)))
    send = AsyncMock(
        return_value={"answers": {"owner": {"type": "choice", "choice": "day", "confidence": 0.4}}}
    )
    events = []
    monkeypatch.setattr(quick_owner, "predict", local)
    monkeypatch.setattr(decisions, "send", send)
    monkeypatch.setattr(router.providers, "decisions_ready", lambda: True)
    monkeypatch.setattr(analytics, "publish", lambda owner, batch: events.extend(batch))
    return local, send, events


def test_navigation_skips_both_models(models):
    local, send, events = models
    assert asyncio.run(router.decide_quick("Open Habits")) == "habits"
    local.assert_not_awaited()
    send.assert_not_awaited()
    assert events == []


@pytest.mark.parametrize("choice", ["habits", "continue", "clarify", "battle_plan"])
def test_local_threshold_is_inclusive_and_never_calls_snap(models, choice):
    local, send, events = models
    local.return_value = quick_owner.Prediction(decisions.Answer(choice, 0.99))
    assert asyncio.run(router.decide_quick("private words")) == choice
    send.assert_not_awaited()
    name, fields = events[0]
    assert name == "quick_owner_decided"
    assert fields["source"] == "local" and not fields["cloud_called"]
    assert "disagreed" not in fields and "private words" not in json.dumps(fields)


@pytest.mark.parametrize(
    "reason", ["uncertain", "unsupported", "unavailable", "invalid", "error", "timeout", "busy"]
)
def test_fallback_calls_snap_once_and_keeps_uncertain_nontracking_choice(models, reason):
    local, send, events = models
    local.return_value = (
        quick_owner.Prediction(decisions.Answer("habits", 0.9899))
        if reason == "uncertain"
        else quick_owner.Prediction(reason=reason)
    )
    request_id = uuid4()
    assert asyncio.run(router.decide_quick("private words", request_id=request_id)) == "day"
    send.assert_awaited_once()
    body = send.await_args.args[0]
    assert body["state"] == {"message": "private words", "origin": {"page": "quick"}, "references": {}}
    assert set(body["questions"]["owner"]["criteria"]) == set(quick_owner.LABELS)
    _, fields = events[0]
    assert fields["run_id"] == str(request_id)
    assert fields["source"] == "subq" and fields["fallback_reason"] == reason
    assert fields["cloud_called"] and fields["cloud_ms"] >= 0 and fields["local_ms"] >= 0
    assert fields.get("disagreed") is (True if reason == "uncertain" else None)
    assert "private words" not in json.dumps(fields)


@pytest.mark.parametrize("confidence,expected", [(0.79, "clarify"), (0.8, "continue")])
def test_running_timer_bypasses_local_and_only_sends_label(models, confidence, expected):
    local, send, events = models
    send.return_value["answers"]["owner"].update(choice="continue", confidence=confidence)
    current = {"task_type": "Exercise", "block_name": "private label", "end": None}
    assert asyncio.run(router.decide_quick("Finished", current)) == expected
    local.assert_not_awaited()
    assert send.await_args.args[0]["state"]["current_activity"] == {"label": "private label"}
    assert events[0][1]["fallback_reason"] == "active_timer"
    assert "private label" not in json.dumps(events)


def test_provider_failure_retains_specialist_recovery(models):
    local, send, events = models
    local.return_value = quick_owner.Prediction(reason="unavailable")
    send.side_effect = TimeoutError
    assert asyncio.run(router.decide_quick("Track a lesson")) == "continue"
    assert events[0][1]["source"] == "specialist_recovery"


def test_token_limit_padding_and_invalid_output(monkeypatch):
    tokenizer = SimpleNamespace(encode=lambda text, add_special_tokens: SimpleNamespace(ids=[12] * int(text)))

    def run(outputs, feed):
        assert feed["ids"].shape == (1, 64)
        assert feed["ids"][0, :24].tolist() == [50281] + [12] * 22 + [50282]
        assert feed["pad_mask"].sum() == 24
        return [np.full((1, 13), np.nan)]

    monkeypatch.setattr(quick_owner, "load", lambda: (tokenizer, SimpleNamespace(run=run)))
    assert quick_owner._predict("22").reason == "invalid"
    assert quick_owner._predict("23").reason == "unsupported"
    with quick_owner._slot:
        assert quick_owner._predict("22").reason == "busy"


def test_timeout_and_runtime_errors_defer_but_cancellation_propagates(monkeypatch):
    def fail(message):
        raise RuntimeError("private")

    monkeypatch.setattr(quick_owner, "_predict", fail)
    assert asyncio.run(quick_owner.predict("text")).reason == "error"
    monkeypatch.setattr(asyncio, "to_thread", AsyncMock(side_effect=TimeoutError))
    assert asyncio.run(quick_owner.predict("text")).reason == "timeout"
    monkeypatch.setattr(asyncio, "to_thread", AsyncMock(side_effect=asyncio.CancelledError))
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(quick_owner.predict("text"))


def test_posthog_context_and_account_isolation(monkeypatch):
    sent = []
    monkeypatch.setattr(
        quick_owner,
        "predict",
        AsyncMock(return_value=quick_owner.Prediction(decisions.Answer("clarify", 1.0))),
    )

    def intercept(destination, batch):
        sent.extend(batch)
        analytics._capacity.release()

    monkeypatch.setattr(analytics._pool, "submit", lambda func, *args: intercept(*args))
    owner = uuid4()
    with analytics.calendar_sync(analytics.Destination("test", "eu")):
        asyncio.run(router.decide_quick("secret"))
        assert not sent
        token = current_owner.set(owner)
        try:
            asyncio.run(router.decide_quick("secret"))
        finally:
            current_owner.reset(token)
    assert len(sent) == 1 and sent[0]["distinct_id"] == str(owner)
    assert "secret" not in json.dumps(sent)


@pytest.mark.skipif(
    not (quick_owner.ROOT / "owner.onnx").exists(), reason="Run scripts/build_quick_owner.py first"
)
def test_installed_model_matches_benchmark_policy():
    from scripts import quick_selective as replay

    assert quick_owner.load() is not None
    assert list(quick_owner.LABELS) == replay.study.LABELS
    sets = replay.study.datasets()
    rows = sets["challenge"]
    expected = replay.local_predictions(sets)
    cloud = replay.cloud_answers(replay.HERE / "snap.jsonl", rows, exact=True)
    # Quantized CPU kernels can move a borderline score across 0.99.
    # Replay the same fallback answers and check the final owner.
    for row in rows:
        uid = row["visible"]
        answer = quick_owner._predict(row["message"]).answer
        ref = expected[uid]
        fallback = replay.CLOUD(cloud[uid])
        actual = answer.choice if answer.confidence >= 0.99 else fallback
        assert actual == (ref["choice"] if ref["confidence"] >= 0.99 else fallback)


def test_review_api_warms_up_before_serving(monkeypatch):
    from fastapi.testclient import TestClient

    from app import multi_user
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "supabase_url", "https://example.invalid")
    monkeypatch.setattr(get_settings(), "supabase_publishable_key", "test")
    monkeypatch.setattr(multi_user, "isolated_database", lambda: True)
    warmed = []
    monkeypatch.setattr(quick_owner, "load", lambda: warmed.append(True))
    with TestClient(multi_user.create_app(review=True)):
        assert warmed == [True]


def test_quick_request_uses_local_before_starting_tracking_and_replays_once(client, models, monkeypatch):
    from app.services import quick_tracking

    local, send, events = models
    local.return_value = quick_owner.Prediction(decisions.Answer("clarify", 0.999))
    specialist = AsyncMock()
    monkeypatch.setattr(quick_tracking.language, "interpret_specialist", specialist)
    body = dict(request_id=str(uuid4()), message="Another five please", source="app", ambient_v1=True)
    response = client.post("/assistant/quick-tracking", json=body).raise_for_status().json()
    assert response["clarification"] and response["action"] is None
    assert client.post("/assistant/quick-tracking", json=body).json() == response
    local.assert_awaited_once()
    send.assert_not_awaited()
    specialist.assert_not_called()
    assert len(events) == 1


def test_quick_cloud_still_overlaps_the_tracking_interpreter(client, models, monkeypatch):
    from app.services import quick_tracking

    local, send, events = models
    local.return_value = quick_owner.Prediction(reason="unsupported")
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
