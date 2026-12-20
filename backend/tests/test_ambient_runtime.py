import asyncio
import json
from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.routes import assistant
from app.core.config import get_settings
from app.db.session import get_engine
from app.models.assistant import AssistantAttempt
from app.models.assistant_domain import AssistantDomainProposal
from app.models.battle_plan import Task
from app.services import assistant_agent, assistant_ambient, assistant_commands
from tests.test_ambient_conversations import DAY, PATH, ambient, submit
from tests.test_ambient_undo import snapshot
from tests.test_ambient_undo import task_type_id as task_type_id
from tests.test_assistant import decode
from tests.test_assistant import isolated_assistant as isolated_assistant
from tests.test_assistant_domain import completions, tool_call
from tests.test_assistant_tracking import proposal_turn, scripted
from tests.test_habits import create


def reply(text):
    return AIMessage(content=text, response_metadata={"finish_reason": "stop"})


def test_ambient_habit_correction_replaces_review_and_cancel_dismisses_it(client, monkeypatch):
    habit = create(client, title="Reading", mode="quota", weekdays=[], quota_count=2)
    models = iter(scripted(tool_call("propose_habit_ticks", {"changes": [
        {"template_id": habit, "date": {"kind": "day_offset", "days": offset}, "action": "tick"}
    ]}), reply("Confirm below.")) for offset in (0, -1))
    monkeypatch.setattr(get_settings(), "subq_api_key", None)
    monkeypatch.setattr(assistant_agent, "create_models", lambda: [next(models)])
    key = ambient(client)

    def send(message):
        events = decode(submit(client, key, message, screen={"page": "habits"},
                               capabilities=["ambient_v1", "domain_proposals_v1"]))
        assert events[-1][0] == "completed", events
        return [data for kind, data in events if kind == "domain_proposal" or "dismissed_proposal_id" in data]

    original, = send("Tick Reading")
    replacement, dismissed = send("Actually, yesterday")
    assert dismissed["dismissed_proposal_id"] == original["proposal_id"]
    assert replacement["changes"][0]["date"] != original["changes"][0]["date"]
    cancelled, = send("cancel")
    assert cancelled["dismissed_proposal_id"] == replacement["proposal_id"]
    with Session(get_engine()) as db:
        assert db.scalars(select(AssistantDomainProposal.status)).all() == ["dismissed", "dismissed"]
    assert completions() == 0


@pytest.mark.parametrize("surface", ["ambient", "internal"])
@pytest.mark.parametrize("historical", [False, True])
def test_tracking_authority_and_retryable_undo(client, monkeypatch, task_type_id, surface, historical):
    key = ambient(client) if surface == "ambient" else client.post(PATH).json()["conversation_id"]
    run = str(uuid4())
    args = {"action": "track", "task_type_paths": ["Reading"]}
    if historical:
        args["minutes_ago"] = 15
    monkeypatch.setattr(get_settings(), "subq_api_key", None)
    monkeypatch.setattr(assistant_agent, "create_models", lambda: [proposal_turn(args, "Reading.")])
    events = decode(submit(client, key, "Track Reading", run_id=run, tracking_mode="review_later",
                           screen=DAY if surface == "ambient" else {"page": "assistant"},
                           capabilities=[surface + "_v1", "tracking_proposal_v1"]))
    kinds = [kind for kind, data in events]
    assert kinds[-1] == "completed" and kinds.count("tracking_proposal") == 1, events
    if historical:
        assert "confirmation_required" in kinds and "tracking_result" not in kinds
        assert snapshot().current is None
        return
    receipt, = [data for kind, data in events if kind == "tracking_result"]
    assert receipt["status"] == "recorded" and receipt["undo_available"]
    assert snapshot().current.task_type_id == task_type_id
    for _ in range(2):
        assert client.post(f"/assistant/runs/{run}/undo").json() == {"status": "undone"}
        assert snapshot().current is None


def test_day_to_habits_routes_before_starting_one_specialist(client, monkeypatch):
    habit = create(client, title="Reading", mode="quota", weekdays=[], quota_count=2)
    calls = []
    routing_started = asyncio.Event()

    async def route(url, key, payload, timeout):
        stage, = payload["questions"]
        calls.append(stage)
        if stage == "destination":
            assert "day" not in payload["questions"][stage]["criteria"]
        if stage == "action":
            assert "destination" not in payload["state"]
        if len(calls) == 3:
            routing_started.set()
        await asyncio.wait_for(routing_started.wait(), 2)
        choice = {"stay": "route", "destination": "habits", "action": "act"}[stage]
        return {"answers": {stage: {"type": "choice", "confidence": 1, "choice": choice}}}

    def models():
        calls.append("model")
        return [scripted(tool_call("read_habits", {}), tool_call("propose_habit_ticks", {"changes": [
            {"template_id": habit, "date": {"kind": "day_offset", "days": -1}, "action": "tick"}
        ]}), reply("Confirm below."))]

    monkeypatch.setattr(get_settings(), "subq_api_key", "fake")
    monkeypatch.setattr(assistant_commands, "_request", route)
    monkeypatch.setattr(assistant_agent, "create_models", models)
    events = decode(submit(client, ambient(client), "Tick Reading yesterday",
                           capabilities=["ambient_v1", "answer_reset_v1", "domain_proposals_v1"]))
    assert events[1][0] == "navigation" and events[1][1]["page"] == "habits", events
    assert events[-1][0] == "completed"
    proposal, = [data for kind, data in events if kind == "domain_proposal"]
    assert proposal["changes"][0]["template_id"] == habit
    assert sorted(calls[:-1]) == ["action", "destination", "stay"] and calls[-1] == "model"
    assert completions() == 0


@pytest.mark.parametrize("choice,confidence", [("route", 0.79), ("bogus", 1), ("route", True), ("timeout", 1)])
def test_invalid_route_falls_back_to_full_specialist_with_original_order(client, monkeypatch, choice, confidence):
    with Session(get_engine()) as db:
        first = Task(title="A", ready_to_plan=True)
        second = Task(title="B", ready_to_plan=True)
        db.add_all([first, second])
        db.commit()
        rows = [{"id": str(task.id), "label": task.title} for task in (second, first)]

    async def route(url, key, payload, timeout):
        assert payload["state"]["origin"] == {"page": "day", "date": DAY["date"]}
        stage, = payload["questions"]
        if stage != "stay":
            value = {"destination": "habits", "action": "navigate"}[stage]
            return {"answers": {stage: {"type": "choice", "confidence": 1, "choice": value}}}
        assert set(payload["questions"]["stay"]["criteria"]) == {"stay", "route", "today", "yesterday", "tomorrow"}
        if choice == "timeout":
            raise TimeoutError
        return {"answers": {"stay": {"type": "choice", "confidence": confidence, "choice": choice}}}

    original = assistant_agent.call_model

    async def model(target, messages):
        if messages[-1].type == "tool":
            return await original(target, messages)
        screen = next(item.content for item in messages if item.content.startswith("Screen when"))
        selected = json.loads(screen[screen.index("{"):])["tasks"][1]
        return tool_call("propose_planning_change", {"change": {"action": "commit_plan", "placements": [{
            "task_id": int(selected["id"]), "date": {"kind": "day_offset", "days": 1},
            "start_minute": 900, "end_minute": 960,
        }]}})

    monkeypatch.setattr(get_settings(), "subq_api_key", "fake")
    monkeypatch.setattr(assistant_commands, "_request", route)
    monkeypatch.setattr(assistant_agent, "create_models", lambda: [scripted(reply("Confirm below."))])
    monkeypatch.setattr(assistant_agent, "call_model", model)
    events = decode(submit(client, ambient(client), "Schedule the second task tomorrow at three",
                           screen={**DAY, "tasks": rows}, capabilities=["ambient_v1", "planning_proposal_v1"]))
    assert not any(kind in ("handoff", "navigation") for kind, _ in events)
    assert events[-1][0] == "completed", events
    proposal, = [data for kind, data in events if kind == "planning_proposal"]
    assert client.post(f"/assistant/planning-proposals/{proposal['proposal_id']}/confirm").status_code == 200
    with Session(get_engine()) as db:
        assert [task.title for task in db.scalars(select(Task).where(Task.ready_to_plan))] == ["B"]


def test_escalation_without_router_never_publishes_the_page_answer(client, monkeypatch):
    models = iter([scripted(tool_call("handoff_to_internal", {})), scripted(reply("Combined result"))])
    monkeypatch.setattr(assistant_agent, "create_models", lambda: [next(models)])
    monkeypatch.setattr(get_settings(), "subq_api_key", None)
    events = decode(submit(client, ambient(client), "Compare my plan to trends and goals"))
    assert [kind for kind, data in events] == ["started", "handoff", "text_delta", "completed"], events
    assert events[2][1]["text"] == "Combined result"


@pytest.mark.parametrize("destination", ["internal", "battle_plan", "trends"])
def test_quick_redirect_is_verified_consumed_once_and_not_routed_twice(client, monkeypatch, destination):
    requests = []

    async def route(message):
        requests.append(message)
        return destination

    monkeypatch.setattr(assistant_ambient, "decide_quick", route)
    monkeypatch.setattr(assistant_agent, "create_models", lambda: [scripted(reply("Combined result"))])
    key = ambient(client)
    message = "Compare everything"
    request = str(uuid4())
    result = client.post("/assistant/quick-tracking", json={"request_id": request, "message": message,
                                                         "source": "tile", "ambient_v1": True})
    assert result.json()["destination"] == destination
    assert not client.get(PATH).json()["items"]
    fields = {"screen": {"page": "quick"}, "quick_request_id": request}
    assert submit(client, key, "different request", **fields).status_code == 409
    events = decode(submit(client, key, message, **fields))
    assert events[-1][0] == "completed", events
    if destination == "internal":
        assert events[1][0] == "handoff"
    else:
        assert events[1][0] == "navigation" and events[1][1]["page"] == destination
    assert submit(client, key, message, **fields).status_code == 409
    assert requests == [message]
    assert len(client.get(PATH).json()["items"]) == int(destination == "internal")


@pytest.mark.parametrize("after_selection", [False, True])
def test_stop_while_routing_or_after_selection(monkeypatch, after_selection):
    key = assistant.assistant_storage.ensure_current([], surface="ambient")
    run = str(uuid4())
    started = asyncio.Event()
    routing_calls = set()
    cancelled = set()

    async def route(*args):
        return assistant_ambient.Route("day")

    async def request(url, key, payload, timeout):
        stage, = payload["questions"]
        routing_calls.add(stage)
        if len(routing_calls) == 3:
            started.set()
        try:
            await asyncio.Future()
        finally:
            cancelled.add(stage)

    async def agent(*args, specialist, **kwargs):
        await specialist.authorize([])
        started.set()
        await asyncio.Future()
        yield "text_delta", {"text": "Private guess"}

    async def scenario():
        response = await assistant.send(key, assistant.MessageRequest(message="Start reading", screen=DAY,
            run_id=run, capabilities=["ambient_v1"], tracking_mode="review_later"))
        await asyncio.wait_for(started.wait(), 3)
        await assistant.stop(key, run)
        frames = [frame async for frame in response.body_iterator]
        assert cancelled == (set() if after_selection else {"stay", "destination", "action"})
        return frames

    if after_selection:
        monkeypatch.setattr(assistant_ambient, "decide", route)
    else:
        monkeypatch.setattr(get_settings(), "subq_api_key", "fake")
        monkeypatch.setattr(assistant_commands, "_request", request)
    monkeypatch.setattr(assistant_agent, "agent_events", agent)
    frames = asyncio.run(scenario())
    assert len(frames) == 2 and "event: stopped" in frames[-1]
    with Session(get_engine()) as db:
        attempt = db.scalars(select(AssistantAttempt)).one()
        assert attempt.status == "stopped" and not attempt.answer and not attempt.tracking_result


@pytest.mark.parametrize("destination,action,confidence,expected", [
    ("day", "navigate", 1, assistant_ambient.Route("day")),
    ("habits", "navigate", 0.4, assistant_ambient.Route("habits")),
    ("habits", "yesterday", 1, assistant_ambient.Route("habits", True, "yesterday")),
    ("settings", "yesterday", 1, assistant_ambient.Route("settings")),
    ("internal", "navigate", 1, assistant_ambient.Route("assistant", True)),
])
def test_downstream_decisions_require_a_valid_destination_and_action(monkeypatch, destination, action, confidence, expected):
    async def request(url, key, payload, timeout):
        stage, = payload["questions"]
        choice = {"stay": "route", "destination": destination, "action": action}[stage]
        return {"answers": {stage: {"type": "choice", "choice": choice,
                                    "confidence": confidence if stage == "action" else 1}}}

    monkeypatch.setattr(get_settings(), "subq_api_key", "fake")
    monkeypatch.setattr(assistant_commands, "_request", request)
    assert asyncio.run(assistant_ambient.decide("Tick Reading", DAY, {})) == expected


@pytest.mark.parametrize("stay,destination,expected,cancelled", [
    ("stay", None, assistant_ambient.Route("day"), {"destination", "action"}),
    ("tomorrow", None, assistant_ambient.Route("day", True, "tomorrow"), {"destination", "action"}),
    ("route", "day", assistant_ambient.Route("day"), {"action"}),
])
def test_early_result_cancels_and_drains_unused_decisions(monkeypatch, stay, destination, expected, cancelled):
    async def scenario():
        started = set()
        stopped = set()
        all_started = asyncio.Event()

        async def request(url, key, payload, timeout):
            stage, = payload["questions"]
            started.add(stage)
            if len(started) == 3:
                all_started.set()
            choice = {"stay": stay, "destination": destination, "action": None}[stage]
            try:
                await all_started.wait()
                if choice is None:
                    await asyncio.Future()
            except asyncio.CancelledError:
                stopped.add(stage)
                raise
            return {"answers": {stage: {"type": "choice", "confidence": 1, "choice": choice}}}

        monkeypatch.setattr(assistant_commands, "_request", request)
        assert await asyncio.wait_for(assistant_ambient.decide("Show Day", DAY, {}), 2) == expected
        assert stopped == cancelled

    monkeypatch.setattr(get_settings(), "subq_api_key", "fake")
    asyncio.run(scenario())


@pytest.mark.parametrize("enabled, logit, expected", [
    (True, 4.0, ["destination", "action"]),
    (True, 3.3, ["stay", "destination", "action"]),
    (False, 4.0, ["stay", "destination", "action"]),
    (True, None, ["stay", "destination", "action"]),
])
def test_device_score_only_skips_first_ambient_decision(client, monkeypatch, enabled, logit, expected):
    calls = []

    async def decide(stage, state, instructions, choices):
        calls.append(stage)
        return {"stay": "route", "destination": "goals", "action": "navigate"}[stage]

    monkeypatch.setattr(get_settings(), "subq_api_key", "fake")
    monkeypatch.setattr(get_settings(), "ambient_local_router", enabled)
    monkeypatch.setattr(assistant_ambient, "decision", decide)
    events = decode(submit(client, ambient(client), "Show me Time Goals",
                           screen={"page": "day"}, ts150_dense_v1=logit))
    assert events[1][0] == "navigation" and events[1][1]["page"] == "goals"
    assert calls == expected


def test_device_stay_and_abstention(monkeypatch):
    async def unexpected(*args):
        pytest.fail("A confident local stay must not start SubQ calls")

    monkeypatch.setattr(assistant_commands, "_request", unexpected)
    monkeypatch.setattr(get_settings(), "ambient_local_router", True)
    monkeypatch.setattr(get_settings(), "subq_api_key", "fake")
    screen = {"page": "habits"}
    decide = assistant_ambient.local_decision
    assert decide(-3.4, screen, {}) == "stay"
    assert decide(-3.3, screen, {}) is None
    assert decide(-10, {"page": "day"}, {}) is None
    assert decide(10, screen, DAY) is None
    assert decide(10, dict(screen, selected_ids=["1"]), {}) is None
    assert decide(10, dict(screen, end_date="2026-12-15"), {}) is None
    assert decide(10, {"page": "quick"}, {}) is None
    assert decide(float("nan"), screen, {}) is None
    assert asyncio.run(assistant_ambient.decide("Tick Reading", screen, {}, -6)) == assistant_ambient.Route("habits")
