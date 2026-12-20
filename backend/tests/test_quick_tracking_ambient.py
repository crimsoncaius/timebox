import asyncio
import datetime as dt
from types import SimpleNamespace
from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import services
from app.db.session import get_engine
from app.models.activity import ActivityOperation
from app.models.assistant import AssistantAttempt, AssistantTrackingReview
from app.models.task_type import TaskType
from app.services import assistant_agent
from app.services import quick_tracking as quick
from tests.test_quick_tracking import execute


@pytest.mark.parametrize("destination", ["day", "habits", "battle_plan", "trends", "internal", "clarify"])
def test_redirect_replays_one_result_even_when_the_tracking_attempt_finishes_after_stop(client, monkeypatch, destination):
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def specialist(state, message, now):
        started.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            cancelled.set()
            return quick.language.Decision(action="stop"), {}, {"effective_at": now.isoformat()}

    async def route(message):
        await asyncio.wait_for(started.wait(), timeout=1)
        return destination

    monkeypatch.setattr(quick.language, "interpret_specialist", specialist)
    monkeypatch.setattr(services, "assistant_ambient", SimpleNamespace(decide_quick=route), raising=False)
    body = {"request_id": str(uuid4()), "message": "Stop tracking and tick Reading", "source": "tile", "ambient_v1": True}
    response = client.post("/assistant/quick-tracking", json=body)
    assert response.status_code == 200, response.text
    result = response.json()
    assert cancelled.is_set()
    assert result["action"] is None
    assert result["effective_at"] is None
    if destination == "clarify":
        assert result["clarification"] is True
        assert result["message"].count("?") == 1
    else:
        assert result["assistant"] is True
        assert result["destination"] == destination
    assert client.post("/assistant/quick-tracking", json=body).json() == result
    with Session(get_engine()) as db:
        assert db.scalar(select(func.count()).select_from(AssistantAttempt)) == 1
        assert db.scalar(select(func.count()).select_from(ActivityOperation)) == 0
        assert db.scalar(select(func.count()).select_from(AssistantTrackingReview)) == 0


@pytest.mark.parametrize("flags", [{}, {"ambient_v1": True}])
def test_full_tracking_agent_uses_the_existing_journal_and_receipt(client, monkeypatch, flags):
    model_calls = 0

    class Model:
        def bind_tools(self, tools, tool_choice):
            assert tools == [quick.language.TrackingDecision]
            assert tool_choice == "TrackingDecision"
            return self

    async def model(models, messages):
        nonlocal model_calls
        model_calls += 1
        return AIMessage(content="This private text must never be shown", tool_calls=[{
            "name": "TrackingDecision", "id": "track", "args": {
                "outcome": "track", "task_type": "Reading", "effective_time": None, "question": None,
            },
        }])

    routes = []

    async def route(message):
        routes.append(message)
        return "continue"

    monkeypatch.setattr(services, "assistant_ambient", SimpleNamespace(decide_quick=route), raising=False)
    monkeypatch.setattr(assistant_agent, "create_models", lambda: [Model()])
    monkeypatch.setattr(assistant_agent, "call_model", model)
    with Session(get_engine()) as db:
        db.add(TaskType(name="Reading"))
        db.commit()

    reference = dt.datetime.now(dt.UTC).isoformat()
    body = {"request_id": str(uuid4()), "message": "Start tracking reading", "source": "app", **flags,
            "reference_at": reference}
    response = client.post("/assistant/quick-tracking", json=body)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["timing"] == "now"
    assert result["effective_at"] == reference
    assert result["message"] == "Ready to record."
    assert client.post("/assistant/quick-tracking", json=body).json() == result
    after, _ = execute(result, "start", 1)
    assert after.current.task_type.name == "Reading"
    assert routes == [body["message"]]
    assert model_calls == 1
    with Session(get_engine()) as db:
        assert db.scalar(select(func.count()).select_from(ActivityOperation)) == 1
        assert db.scalar(select(func.count()).select_from(AssistantTrackingReview)) == 1


def test_false_opt_in_has_the_legacy_request_shape():
    body = {"request_id": str(uuid4()), "message": "Stop tracking", "source": "tile"}
    old = quick.QuickRequest.model_validate(body).model_dump(mode="json")
    assert "ambient_v1" not in old
    assert quick.QuickRequest.model_validate({**body, "ambient_v1": False}).model_dump(mode="json") == old


def test_stop_during_routing_leaves_no_interpretation_or_operation(monkeypatch):
    async def scenario():
        started = asyncio.Event()
        cancelled = asyncio.Event()

        async def specialist(*args):
            started.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

        async def route(*args):
            await asyncio.Future()

        monkeypatch.setattr(services, "assistant_ambient", SimpleNamespace(decide_quick=route), raising=False)
        monkeypatch.setattr(quick.language, "interpret_specialist", specialist)
        body = quick.QuickRequest(request_id=uuid4(), message="Stop tracking", source="tile", ambient_v1=True)
        request = asyncio.create_task(quick.interpret(body))
        await asyncio.wait_for(started.wait(), timeout=1)
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request
        await asyncio.wait_for(cancelled.wait(), timeout=1)

    asyncio.run(scenario())
    with Session(get_engine()) as db:
        assert db.scalar(select(func.count()).select_from(AssistantAttempt)) == 0
        assert db.scalar(select(func.count()).select_from(ActivityOperation)) == 0


def test_missing_explicit_task_link_requires_clarification(client, monkeypatch):
    async def route(*args):
        return "continue"

    async def specialist(state, message, now):
        return quick.language.Decision(action="track", task_type="Reading"), {}, {"effective_at": now.isoformat()}

    monkeypatch.setattr(services, "assistant_ambient", SimpleNamespace(decide_quick=route), raising=False)
    monkeypatch.setattr(quick.language, "interpret_specialist", specialist)
    with Session(get_engine()) as db:
        db.add(TaskType(name="Reading"))
        db.commit()
    response = client.post("/assistant/quick-tracking", json={
        "request_id": str(uuid4()), "message": 'Start tracking Reading for the task "Missing"',
        "source": "tile", "ambient_v1": True,
    })
    assert response.status_code == 200
    result = response.json()
    assert result["clarification"] is True
    assert result["message"] == "Which saved Task should I link to this activity?"
    assert result["action"] is None
