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

    async def route(message, current, request_id, on_cloud, phone):
        on_cloud()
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

    async def route(message, current, request_id, on_cloud, phone):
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

        async def route(message, current, request_id, on_cloud, phone):
            on_cloud()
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


def test_quick_habit_tick_saves_immediately_replays_idempotently_and_undoes(client, monkeypatch):
    from app.ai import decisions
    from app.core.config import get_settings
    from tests.test_assistant_domain import completions
    from tests.test_checklist_item_habits import create_routine, items
    from tests.test_habits import create, row, states, week

    today_iso = dt.date.today().isoformat()
    this_week = dt.date.today() - dt.timedelta(days=dt.date.today().weekday())
    scheduled = create(client, title="Meditation", mode="scheduled", frequency="daily", weekdays=[])
    quota = create(client, title="Gym", mode="quota", frequency="weekly", weekdays=[], quota_count=3)
    routine = create_routine(client, title="Morning routine")
    water = items(client, routine)["Stretch"]["id"]

    target_choice = {"habit": f"h_{scheduled}"}

    async def route(message, current, request_id, on_cloud, phone):
        return "habits"

    async def snap(payload, timeout):
        choices = {"intent": "tick", "habit": target_choice["habit"], "day": today_iso, "count": "one"}
        return {"answers": {q: {"type": "choice", "confidence": 0.96, "choice": choices[q]} for q in payload["questions"]}}

    monkeypatch.setattr(get_settings(), "subq_api_key", "fake")
    monkeypatch.setattr(services, "assistant_ambient", SimpleNamespace(decide_quick=route), raising=False)
    monkeypatch.setattr(decisions, "send", snap)

    # 1. Scheduled habit tick + idempotent replay + idempotent undo.
    req_id = str(uuid4())
    body = {"request_id": req_id, "message": "I meditated", "source": "tile", "ambient_v1": True, "quick_habits_v1": True}
    first = client.post("/assistant/quick-tracking", json=body)
    assert first.status_code == 200, first.text
    result = first.json()
    assert result["action"] == "habit_tick"
    assert result["message"] == "Ticked Meditation for today."
    assert result["habit_result"]["status"] == "recorded" and result["habit_result"]["undo_available"] is True
    assert completions() == 1
    assert client.post("/assistant/quick-tracking", json=body).json() == result
    assert completions() == 1

    # Re-sending the same habit when already met returns noop without handoff or mutation.
    noop = client.post("/assistant/quick-tracking", json={
        "request_id": str(uuid4()), "message": "I meditated", "source": "tile", "ambient_v1": True, "quick_habits_v1": True,
    }).json()
    assert noop["action"] is None and not noop.get("assistant")
    assert noop["habit_result"]["status"] == "noop" and noop["habit_result"]["undo_available"] is False
    assert "Meditation is already Met on " in noop["message"]

    # Undo reverses today's tick and is idempotent on retry.
    undone = client.post(f"/assistant/quick-tracking/{req_id}/undo")
    assert undone.status_code == 200 and undone.json()["status"] == "undone"
    assert completions() == 0
    assert client.post(f"/assistant/quick-tracking/{req_id}/undo").status_code == 200

    # 2. Quota habit tick + undo.
    target_choice["habit"] = f"h_{quota}"
    quota_id = str(uuid4())
    quota_res = client.post("/assistant/quick-tracking", json={
        "request_id": quota_id, "message": "Did a gym session", "source": "tile", "ambient_v1": True, "quick_habits_v1": True,
    }).json()
    assert quota_res["action"] == "habit_tick"
    assert quota_res["message"] == "Added 1 Gym session for today."
    assert row(week(client, this_week), quota)["total"]["done"] == 1
    assert client.post(f"/assistant/quick-tracking/{quota_id}/undo").status_code == 200
    assert row(week(client, this_week), quota)["total"]["done"] == 0

    # 3. Checklist Item Habit (subhabit) tick leaves parent open, and undo unchecks it.
    target_choice["habit"] = f"h_{routine}:{water}"
    item_id = str(uuid4())
    item_res = client.post("/assistant/quick-tracking", json={
        "request_id": item_id, "message": "Check off stretch", "source": "tile", "ambient_v1": True, "quick_habits_v1": True,
    }).json()
    assert item_res["action"] == "habit_tick"
    assert item_res["message"] == "Ticked Morning routine · Stretch for today."
    today_index = dt.date.today().weekday()
    routine_row = row(week(client, this_week), routine)
    assert states(routine_row)[today_index] == "open"
    assert next(i for i in routine_row["items"] if i["item_id"] == water)["days"][today_index]["state"] == "met"
    assert client.post(f"/assistant/quick-tracking/{item_id}/undo").status_code == 200
    routine_row = row(week(client, this_week), routine)
    assert next(i for i in routine_row["items"] if i["item_id"] == water)["days"][today_index]["state"] == "open"


def test_quick_habit_undo_rejects_stale_habit_and_respects_opt_in_and_scope(client, monkeypatch):
    from app.ai import decisions
    from app.core.config import get_settings
    from tests.test_assistant_domain import completions
    from tests.test_habits import create

    today_iso = dt.date.today().isoformat()
    yesterday_iso = (dt.date.today() - dt.timedelta(days=1)).isoformat()
    habit = create(client, title="Meditation", mode="scheduled", frequency="daily", weekdays=[])

    async def route(message, current, request_id, on_cloud, phone):
        return "habits"

    day_choice = {"day": today_iso, "intent": "tick"}

    async def snap(payload, timeout):
        choices = {"intent": day_choice["intent"], "habit": f"h_{habit}", "day": day_choice["day"], "count": "one"}
        return {"answers": {q: {"type": "choice", "confidence": 0.96, "choice": choices[q]} for q in payload["questions"]}}

    monkeypatch.setattr(get_settings(), "subq_api_key", "fake")
    monkeypatch.setattr(services, "assistant_ambient", SimpleNamespace(decide_quick=route), raising=False)
    monkeypatch.setattr(decisions, "send", snap)

    # Without quick_habits_v1 (e.g. Always confirm changes or legacy client), hands off without mutating.
    handoff = client.post("/assistant/quick-tracking", json={
        "request_id": str(uuid4()), "message": "I meditated", "source": "tile", "ambient_v1": True,
    }).json()
    assert handoff["action"] is None and handoff["assistant"] is True and handoff["destination"] == "habits"
    assert completions() == 0

    # Backdated quick tick hands off to Habits specialist instead of saving with Undo.
    day_choice["day"] = yesterday_iso
    backdated = client.post("/assistant/quick-tracking", json={
        "request_id": str(uuid4()), "message": "I meditated yesterday", "source": "tile",
        "ambient_v1": True, "quick_habits_v1": True,
    }).json()
    assert backdated["action"] is None and backdated["assistant"] is True and backdated["destination"] == "habits"
    assert completions() == 0

    # Save today, then manually untick in Habits -> Undo must return 409 rather than clobbering.
    day_choice["day"] = today_iso
    req_id = str(uuid4())
    saved = client.post("/assistant/quick-tracking", json={
        "request_id": req_id, "message": "I meditated", "source": "tile", "ambient_v1": True, "quick_habits_v1": True,
    }).json()
    assert saved["action"] == "habit_tick" and completions() == 1
    assert client.delete(f"/habits/{habit}/days/{today_iso}").status_code == 200
    assert completions() == 0
    stale = client.post(f"/assistant/quick-tracking/{req_id}/undo")
    assert stale.status_code == 409


def test_quick_habit_track_decision_falls_through_to_parallel_tracking_specialist(client, monkeypatch):
    from app.ai import decisions
    from app.core.config import get_settings
    from tests.test_habits import create

    create(client, title="Reading", mode="scheduled", frequency="daily", weekdays=[])
    with Session(get_engine()) as db:
        db.add(TaskType(name="Reading"))
        db.commit()

    async def route(message, current, request_id, on_cloud, phone):
        return "habits"

    async def snap(payload, timeout):
        choices = {"intent": "track", "habit": "none", "day": "other", "count": "other"}
        return {"answers": {q: {"type": "choice", "confidence": 0.95, "choice": choices[q]} for q in payload["questions"]}}

    async def specialist(state, message, now):
        return quick.language.Decision(action="track", task_type="Reading"), {}, {
            "effective_at": now.isoformat(), "timing": "now",
        }

    monkeypatch.setattr(get_settings(), "subq_api_key", "fake")
    monkeypatch.setattr(services, "assistant_ambient", SimpleNamespace(decide_quick=route), raising=False)
    monkeypatch.setattr(decisions, "send", snap)
    monkeypatch.setattr(quick.language, "interpret_specialist", specialist)

    res = client.post("/assistant/quick-tracking", json={
        "request_id": str(uuid4()), "message": "I read for 30 minutes", "source": "tile",
        "ambient_v1": True, "quick_habits_v1": True,
    })
    assert res.status_code == 200, res.text
    assert res.json()["action"] == "track"

