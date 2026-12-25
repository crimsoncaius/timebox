import asyncio
import datetime as dt
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai import decisions, providers
from app.db.session import get_engine
from app.models.assistant import AssistantAttempt
from app.models.task_type import TaskType
from app.services import assistant_ambient, product_analytics
from app.services import quick_tracking as quick
from app.services import quick_tracking_fast as fast
from tests.test_quick_tracking import execute


@pytest.fixture
def cloud(monkeypatch):
    monkeypatch.setattr(providers, "decisions_ready", lambda: True)
    send = AsyncMock()
    monkeypatch.setattr(decisions, "send", send)
    return send


def answers(action=("track", 0.8), handling=("simple", 0.8), task_type=("type_0", 0.5)):
    return {"answers": {
        key: {"type": "choice", "choice": choice, "confidence": score}
        for key, (choice, score) in dict(action=action, handling=handling, task_type=task_type).items()
    }}


def test_live_commands_use_one_call_each_and_replay_through_the_journal(client, cloud, monkeypatch):
    with Session(get_engine()) as db:
        db.add_all(TaskType(name=n) for n in ("Gym", "Meals", "unspecified"))
        db.commit()

    events = Mock()
    monkeypatch.setattr(product_analytics, "publish", events)
    monkeypatch.setattr(quick, "_interpret_ambient", AsyncMock(side_effect=AssertionError))
    monkeypatch.setattr(quick, "chat_model_ids", Mock(side_effect=AssertionError))
    async def classify(payload, timeout):
        assert timeout == 1.5
        assert set(payload["questions"]) == {"action", "handling", "task_type"}
        types = payload["questions"]["task_type"]["criteria"]
        assert {v for k, v in types.items() if k != "none"} == {"Gym", "Meals"}
        message = payload["state"]["name"]
        if message == "Stop tracking":
            return answers(action=("stop", 0.8), task_type=("none", 0.01))
        target = {"Gym now": "Gym", "Switch to lunch": "Meals"}[message]
        return answers(task_type=(next(k for k, v in types.items() if v == target), 0.5))

    cloud.side_effect = classify
    current = None
    for seq, (message, kind, expected) in enumerate([
        ("Gym now", "start", "Gym"),
        ("Switch to lunch", "switch", "Meals"),
        ("Stop tracking", "stop", None),
    ], 1):
        body = dict(request_id=str(uuid4()), source="app", message=message, ambient_v1=True)
        if current:
            body["current"] = dict(task_type_id=current.task_type.id, name="Private block name")
        else:
            body["quick_owner_v1"] = dict(
                reason="timeout", elapsed_ms=150, model_was_warm=False, model_init_ms=220, inference_ms=0,
            )

        result = client.post("/assistant/quick-tracking", json=body).raise_for_status().json()
        assert client.post("/assistant/quick-tracking", json=body).json() == result
        assert cloud.await_count == seq
        assert cloud.await_args.args[0]["state"] == {
            "name": message, "running_timer": current.task_type.name if current else None,
        }
        assert result["usage"]["model_calls"] == 1
        assert result["effective_at"] == result["received_at"]
        assert result["timing"] == "now" and result["effective_end"] is None
        assert result["action"] == ("stop" if kind == "stop" else "track")
        with Session(get_engine()) as db:
            receipt = db.scalar(select(AssistantAttempt).where(AssistantAttempt.run_id == body["request_id"]))
            assert receipt.model == decisions.MODEL
            assert receipt.context_inputs["validation"].get("task_type_source") == ("subq" if expected else None)
        snapshot, _ = execute(result, kind, seq)
        current = snapshot.current
        assert (current.task_type.name if current else None) == expected
    routes = [fields for call in events.call_args_list for name, fields in call.args[1] if name == "quick_owner_decided"]
    assert len(routes) == 3 and all(r["policy"] == "quick_fast_v1" for r in routes)
    assert routes[0]["fallback_reason"] == "timeout" and routes[0]["local_ms"] == 150
    assert routes[0]["model_was_warm"] is False
    assert routes[0]["model_init_ms"] == 220 and routes[0]["inference_ms"] == 0
    assert all("local_ms" not in route for route in routes[1:])


@pytest.mark.parametrize("reply", [
    answers(action=("track", 0.799)),
    answers(handling=("simple", 0.799)),
    answers(task_type=("type_0", 0.499)),
    answers(task_type=("none", 1)),
    answers(action=("stop", 1)),  # No timer
    answers(handling=("review", 1)),
    answers(action=("other", 1)),
    answers(task_type=("type_99", 1)),
    {"answers": {}},
    TimeoutError(),
])
def test_abstention_runs_the_existing_interpreter(client, cloud, monkeypatch, reply):
    with Session(get_engine()) as db:
        db.add(TaskType(name="Gym"))
        db.commit()
    cloud.side_effect = [reply]
    owner = AsyncMock(return_value="continue")
    specialist = AsyncMock(return_value=(quick.language.Decision(action=None), {}, {"choice": "clarify"}))
    monkeypatch.setattr(assistant_ambient, "decide_quick", owner)
    monkeypatch.setattr(quick.language, "interpret_specialist", specialist)
    monkeypatch.setattr(quick.language, "classify_task_type", AsyncMock(return_value=None))
    body = dict(request_id=str(uuid4()), source="tile", message="Gym")
    result = client.post("/assistant/quick-tracking", json=body).raise_for_status().json()
    assert result["action"] is None and result["clarification"]
    cloud.assert_awaited_once()
    owner.assert_awaited_once()
    specialist.assert_awaited_once()


@pytest.mark.parametrize("message", [
    "Open Day", "Name this timer Stretching", "Call this block Intervals", "Track for the task Run",
    "Change the last block to exercise", "Track gym since 3pm", "Gym at 5:45", "Gym for twenty minutes",
    "Don't start a timer",
])
def test_navigation_and_explicit_details_skip_shortcut(cloud, message):
    state = {"blocks": [{"task_type": "Gym"}], "task_types": ["Gym"]}
    assert asyncio.run(fast.interpret(state, message, dt.datetime.now(dt.UTC), None, uuid4())) is None
    cloud.assert_not_called()


@pytest.mark.parametrize("hint", ["habits", "clarify", "internal"])
def test_phone_handoffs_and_clarifications_take_priority(cloud, hint):
    phone = quick.QuickOwnerHint(choice=hint, confidence=0.99, elapsed_ms=10)
    state = {"blocks": [], "task_types": ["Gym"]}
    assert asyncio.run(fast.interpret(state, "Gym", dt.datetime.now(dt.UTC), phone, uuid4())) is None
    cloud.assert_not_called()


@pytest.mark.parametrize("types", [[], ["unspecified"], [str(i) for i in range(255)]])
def test_no_usable_catalog_skips_shortcut(cloud, types):
    state = {"blocks": [], "task_types": types}
    assert asyncio.run(fast.interpret(state, "Gym", dt.datetime.now(dt.UTC), None, uuid4())) is None
    cloud.assert_not_called()
