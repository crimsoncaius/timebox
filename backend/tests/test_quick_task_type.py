import asyncio
import datetime as dt
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai import decisions
from app.db.session import get_engine
from app.models.assistant import AssistantAttempt
from app.models.task_type import TaskType
from app.services import assistant_ambient
from app.services import quick_tracking as quick
from tests.test_quick_tracking import execute


@pytest.fixture
def cloud(monkeypatch):
    monkeypatch.setattr(quick.providers, "decisions_ready", lambda: True)
    monkeypatch.setattr(assistant_ambient, "decide_quick", AsyncMock(return_value="continue"))
    send = AsyncMock()
    monkeypatch.setattr(decisions, "send", send)
    return send


def answer(choice, confidence=0.31):
    return {"answers": {"task_type": {"type": "choice", "choice": choice, "confidence": confidence}}}


@pytest.mark.parametrize(
    "mode,expected",
    [
        ("choice", "Exercise/Gym"),
        ("none", "unspecified"),
        ("timeout", "Work"),
        ("invalid", "Work"),
    ],
)
def test_primary_type_saved_and_replayed_once(client, monkeypatch, cloud, mode, expected):
    with Session(get_engine()) as db:
        db.add_all(TaskType(name=n) for n in ("Work", "Exercise/Gym", "unspecified"))
        db.commit()

    async def classify(body, timeout):
        assert body["state"] == {"name": 'Track a workout named "Intervals"'}
        options = body["questions"]["task_type"]["criteria"]
        assert {v for k, v in options.items() if k != "none"} == {"Work", "Exercise/Gym"}
        if mode == "timeout":
            raise TimeoutError
        if mode == "choice":
            return answer(next(k for k, v in options.items() if v == "Exercise/Gym"))
        return answer(mode)

    cloud.side_effect = classify

    async def specialist(state, message, now):
        return (
            quick.language.Decision(action="track", task_type="Work"),
            {},
            {
                "choice": "track",
                "timing": "now",
                "effective_at": now.isoformat(),
            },
        )

    monkeypatch.setattr(quick.language, "interpret_specialist", specialist)
    body = dict(request_id=str(uuid4()), source="app", message='Track a workout named "Intervals"')
    result = client.post("/assistant/quick-tracking", json=body).raise_for_status().json()
    assert result["block_name"] == "Intervals"
    assert result["effective_at"] == result["received_at"]
    assert client.post("/assistant/quick-tracking", json=body).json() == result
    cloud.assert_awaited_once()
    snapshot, _ = execute(result, "start", 1)
    assert snapshot.current.task_type.name == expected
    with Session(get_engine()) as db:
        validation = db.scalar(select(AssistantAttempt)).context_inputs["validation"]
        assert validation["task_type_source"] == ("specialist" if expected == "Work" else "subq")


@pytest.mark.parametrize("action", ["stop", None])
def test_non_tracking_outcome_cancels_pending_classification(monkeypatch, cloud, action):
    async def scenario():
        started, cancelled = asyncio.Event(), asyncio.Event()

        async def classify(*args):
            started.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

        async def specialist(*args):
            await started.wait()
            return quick.language.Decision(action=action), {}, {"choice": action or "clarify"}

        cloud.side_effect = classify
        monkeypatch.setattr(quick.language, "interpret_specialist", specialist)
        state = {"task_types": ["Gym"], "blocks": []}
        result, _, validation = await asyncio.wait_for(
            quick._interpret_ambient(state, "Gym", dt.datetime.now(dt.UTC)), 1
        )
        assert result.action == action and result.task_type is None
        assert "task_type_source" not in validation
        await asyncio.wait_for(cancelled.wait(), 1)

    asyncio.run(scenario())


def test_exact_phrase_still_uses_model_and_only_shares_current_type(cloud):
    cloud.return_value = answer("type_1")
    state = {"task_types": ["Gym", "Walking"], "blocks": [{"task_type": "Walking", "block_name": "Private"}]}
    assert asyncio.run(quick.language.classify_task_type(state, "Gym")) == "Walking"
    assert cloud.await_args.args[0]["state"] == {"name": "Gym", "current_task_type": "Walking"}


@pytest.mark.parametrize("types", [[], ["unspecified"], [str(i) for i in range(255)]])
def test_unsupported_catalog_skips_classification(cloud, types):
    assert asyncio.run(quick.language.classify_task_type({"task_types": types, "blocks": []}, "Gym")) is None
    cloud.assert_not_called()


def test_redirect_never_sends_catalog(cloud):
    assistant_ambient.decide_quick.return_value = "day"
    state = {"task_types": ["Gym"], "blocks": []}
    result, _, _ = asyncio.run(quick._interpret_ambient(state, "Plan gym", dt.datetime.now(dt.UTC)))
    assert result.action is None
    cloud.assert_not_called()


def test_disabled_cloud_keeps_agent_type(cloud, monkeypatch):
    monkeypatch.setattr(quick.providers, "decisions_ready", lambda: False)
    state = {"task_types": ["Gym"], "blocks": []}
    assert asyncio.run(quick.language.classify_task_type(state, "Gym")) is None
    cloud.assert_not_called()


def test_no_match_without_neutral_type_cannot_invent_a_path(cloud):
    cloud.return_value = answer("none")
    state = {"task_types": ["Gym"], "blocks": []}
    assert asyncio.run(quick.language.classify_task_type(state, "Reading")) is None
