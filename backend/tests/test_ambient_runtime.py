import asyncio
import datetime as dt
import json
from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage, SystemMessage
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai import decisions
from app.api.routes import assistant
from app.core.config import get_settings
from app.db.session import get_engine
from app.models.assistant import AssistantAttempt
from app.models.assistant_domain import AssistantDomainProposal
from app.models.battle_plan import Task
from app.services import assistant_agent, assistant_ambient, assistant_domain_reads
from app.services.assistant_domain_reads import habit_weeks
from app.services.assistant_specialists import HABITS_PREREAD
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


def record_prompts(monkeypatch):
    prompts = []
    original = assistant_agent.call_model

    async def recording(model, messages):
        prompts.append(messages)
        return await original(model, messages)

    monkeypatch.setattr(assistant_agent, "call_model", recording)
    return prompts


def preread(messages):
    found = [m for m in messages if isinstance(m, SystemMessage) and m.content.startswith(HABITS_PREREAD)]
    return [json.loads(m.content.split(": ", 1)[1]) for m in found]


def tick_today(habit):
    return tool_call("propose_habit_ticks", {"changes": [
        {"template_id": habit, "date": {"kind": "day_offset", "days": 0}, "action": "tick"}]})


@pytest.mark.parametrize("displayed_days_ago", [None, 14])
def test_habits_specialist_proposes_from_preread_without_reading(client, monkeypatch, displayed_days_ago):
    habit = create(client, title="Reading", mode="quota", weekdays=[], quota_count=2)
    prompts = record_prompts(monkeypatch)
    monkeypatch.setattr(get_settings(), "subq_api_key", None)
    monkeypatch.setattr(assistant_agent, "create_models", lambda: [scripted(tick_today(habit), reply("Confirm below."))])
    screen = {"page": "habits"}
    if displayed_days_ago:
        screen["date"] = (dt.date.today() - dt.timedelta(days=displayed_days_ago)).isoformat()
    events = decode(submit(client, ambient(client), "Tick Reading", screen=screen,
                           capabilities=["ambient_v1", "domain_proposals_v1"]))
    assert events[-1][0] == "completed", events
    proposal, = [data for kind, data in events if kind == "domain_proposal"]
    assert proposal["changes"][0]["template_id"] == habit
    # Two model calls: the proposal, then the answer. No read round.
    assert len(prompts) == 2 and all(len(preread(messages)) == 1 for messages in prompts)
    weeks, = preread(prompts[0])
    today = dt.date.fromisoformat(weeks[0]["today"])
    displayed = dt.date.fromisoformat(screen["date"]) if "date" in screen else None
    assert [week["week_start"] for week in weeks] == [w.isoformat() for w in habit_weeks(today, displayed)]
    assert all(week["kind"] == "habits" for week in weeks)
    assert any(h["template_id"] == habit and h["title"] == "Reading" for h in weeks[-1]["habits"])
    assert completions() == 0


def test_failed_habits_preread_leaves_the_specialist_to_read(client, monkeypatch):
    habit = create(client, title="Reading", mode="quota", weekdays=[], quota_count=2)
    prompts = record_prompts(monkeypatch)

    def unavailable(*args, **kwargs):
        raise TimeoutError("Writer admission timed out")

    monkeypatch.setattr(assistant_domain_reads, "preread_habits", unavailable)
    monkeypatch.setattr(get_settings(), "subq_api_key", None)
    monkeypatch.setattr(assistant_agent, "create_models", lambda: [
        scripted(tool_call("read_habits", {}), tick_today(habit), reply("Confirm below."))])
    events = decode(submit(client, ambient(client), "Tick Reading", screen={"page": "habits"},
                           capabilities=["ambient_v1", "domain_proposals_v1"]))
    assert events[-1][0] == "completed", events
    assert [data for kind, data in events if kind == "domain_proposal"]
    assert len(prompts) == 3 and not any(preread(messages) for messages in prompts)


def test_other_specialists_get_no_habits_preread(client, monkeypatch):
    calls = []
    monkeypatch.setattr(assistant_domain_reads, "preread_habits", lambda *args, **kwargs: calls.append(args) or [])
    monkeypatch.setattr(get_settings(), "subq_api_key", None)
    monkeypatch.setattr(assistant_agent, "create_models", lambda: [scripted(reply("Nothing is planned."))])
    events = decode(submit(client, ambient(client), "What's planned?"))
    assert events[-1][0] == "completed", events
    assert calls == []


@pytest.mark.parametrize("origin", ["habits", "day"])
def test_habits_fast_path_proposes_and_confirms_without_chat_model(client, monkeypatch, origin):
    habit = create(client, title="Reading", mode="quota", weekdays=[], quota_count=2)
    today_iso = dt.date.today().isoformat()

    async def route(payload, timeout):
        questions = payload["questions"]
        if "intent" in questions:
            choices = {"intent": "tick", "habit": f"h_{habit}", "day": today_iso, "count": "one"}
        elif "destination" in questions:
            choices = {"destination": "habits", "action": "act", "day": "today"}
        else:
            choices = {"stay": "stay" if origin == "habits" else "route"}
        return {"answers": {q: {"type": "choice", "confidence": 0.95, "choice": choices[q]} for q in questions}}

    def no_chat_model():
        pytest.fail("Fast path must not invoke a chat model")

    monkeypatch.setattr(get_settings(), "subq_api_key", "fake")
    monkeypatch.setattr(decisions, "send", route)
    monkeypatch.setattr(assistant_agent, "create_models", no_chat_model)
    screen = {"page": origin, "date": today_iso}
    events = decode(submit(client, ambient(client), "Tick Reading today", screen=screen,
                           capabilities=["ambient_v1", "domain_proposals_v1"]))
    assert events[-1][0] == "completed", events
    if origin == "day":
        assert any(kind == "navigation" and data["page"] == "habits" for kind, data in events)
    proposal, = [data for kind, data in events if kind == "domain_proposal"]
    assert proposal["changes"][0]["template_id"] == habit
    assert proposal["changes"][0]["date"] == today_iso
    assert proposal["changes"][0]["action"] == "tick"
    assert completions() == 0
    assert client.post(f"/assistant/domain-proposals/{proposal['proposal_id']}/confirm").status_code == 200
    assert completions() == 1


def test_habits_fast_path_noop_reports_already_met_without_chat_model(client, monkeypatch):
    habit = create(client, title="Reading", mode="scheduled", frequency="daily", weekdays=[])
    today_iso = dt.date.today().isoformat()
    assert client.post(f"/habits/{habit}/days/{today_iso}").status_code == 200
    assert completions() == 1

    async def route(payload, timeout):
        questions = payload["questions"]
        if "intent" in questions:
            choices = {"intent": "tick", "habit": f"h_{habit}", "day": today_iso, "count": "one"}
        else:
            choices = {"stay": "stay", "destination": "day", "action": "act", "day": "today"}
        return {"answers": {q: {"type": "choice", "confidence": 0.96, "choice": choices[q]} for q in questions}}

    monkeypatch.setattr(get_settings(), "subq_api_key", "fake")
    monkeypatch.setattr(decisions, "send", route)
    monkeypatch.setattr(assistant_agent, "create_models", lambda: pytest.fail("Noop fast path must not invoke chat"))
    events = decode(submit(client, ambient(client), "Tick Reading for today",
                           screen={"page": "habits", "date": today_iso},
                           capabilities=["ambient_v1", "domain_proposals_v1"]))
    assert events[-1][0] == "completed", events
    assert not [data for kind, data in events if kind == "domain_proposal"]
    text = "".join(data["text"] for kind, data in events if kind == "text_delta")
    assert "Reading is already Met on " in text
    assert completions() == 1


def test_habits_fast_path_speculates_with_stay_and_cancels_on_route_away(client, monkeypatch):
    create(client, title="Reading", mode="quota", weekdays=[], quota_count=2)
    started = set()
    cancelled = set()
    both_started = asyncio.Event()

    async def route(payload, timeout):
        questions = payload["questions"]
        stage = "habit_tick" if "intent" in questions else "redirect" if "destination" in questions else "stay"
        started.add(stage)
        if {"stay", "habit_tick"} <= started:
            both_started.set()
        try:
            await asyncio.wait_for(both_started.wait(), 2)
            if stage == "habit_tick":
                await asyncio.Future()
        except asyncio.CancelledError:
            cancelled.add(stage)
            raise
        choices = {"stay": "route", "destination": "goals", "action": "navigate", "day": "none"}
        return {"answers": {q: {"type": "choice", "confidence": 0.95, "choice": choices[q]} for q in questions}}

    monkeypatch.setattr(get_settings(), "subq_api_key", "fake")
    monkeypatch.setattr(decisions, "send", route)
    monkeypatch.setattr(assistant_agent, "create_models", lambda: pytest.fail("Navigation must not invoke chat"))
    events = decode(submit(client, ambient(client), "Open Time Goals",
                           screen={"page": "habits", "date": dt.date.today().isoformat()},
                           capabilities=["ambient_v1", "domain_proposals_v1"]))
    assert any(kind == "navigation" and data["page"] == "goals" for kind, data in events), events
    assert "habit_tick" in started and "habit_tick" in cancelled


def test_habits_fast_path_fallback_reuses_preread_without_rereading(client, monkeypatch):
    habit = create(client, title="Reading", mode="quota", weekdays=[], quota_count=2)
    prompts = record_prompts(monkeypatch)
    preread_calls = 0
    original_preread = assistant_domain_reads.preread_habits

    def counting_preread(*args, **kwargs):
        nonlocal preread_calls
        preread_calls += 1
        return original_preread(*args, **kwargs)

    async def route(payload, timeout):
        questions = payload["questions"]
        if "intent" in questions:
            choices = {"intent": "other", "habit": "multiple", "day": "other", "count": "other"}
        else:
            choices = {"stay": "stay", "destination": "day", "action": "act", "day": "none"}
        return {"answers": {q: {"type": "choice", "confidence": 0.95, "choice": choices[q]} for q in questions}}

    monkeypatch.setattr(assistant_domain_reads, "preread_habits", counting_preread)
    monkeypatch.setattr(get_settings(), "subq_api_key", "fake")
    monkeypatch.setattr(decisions, "send", route)
    monkeypatch.setattr(assistant_agent, "create_models", lambda: [scripted(tick_today(habit), reply("Confirm below."))])
    events = decode(submit(client, ambient(client), "I did all of these except meditation",
                           screen={"page": "habits", "date": dt.date.today().isoformat()},
                           capabilities=["ambient_v1", "domain_proposals_v1"]))
    assert events[-1][0] == "completed", events
    assert preread_calls == 1
    assert len(prompts) == 2 and all(len(preread(messages)) == 1 for messages in prompts)


def test_habits_fast_path_multi_habit_exclusion_proposes_and_confirms_without_chat_model(client, monkeypatch):
    today_iso = dt.date.today().isoformat()
    reading = create(client, title="Reading", mode="scheduled", frequency="daily", weekdays=[])
    meditation = create(client, title="Meditation", mode="scheduled", frequency="daily", weekdays=[])
    exercise = create(client, title="Exercise", mode="scheduled", frequency="daily", weekdays=[])
    journaling = create(client, title="Journaling", mode="scheduled", frequency="daily", weekdays=[])
    gym = create(client, title="Gym", mode="quota", frequency="weekly", weekdays=[], quota_count=3)
    assert client.post(f"/habits/{reading}/days/{today_iso}").status_code == 200
    assert completions() == 1

    async def route(payload, timeout):
        questions = payload["questions"]
        if all(q.startswith("inc_") for q in questions):
            assert f"inc_{reading}" not in questions  # Already met today -> filtered before Call 2.
            include = {f"inc_{exercise}", f"inc_{journaling}"}
            choices = {q: "include" if q in include else "exclude" for q in questions}
        elif "intent" in questions:
            choices = {"intent": "tick", "habit": "multiple", "day": today_iso, "count": "one"}
        else:
            choices = {"stay": "stay", "destination": "day", "action": "act", "day": "none"}
        return {"answers": {q: {"type": "choice", "confidence": 0.95, "choice": choices[q]} for q in questions}}

    monkeypatch.setattr(get_settings(), "subq_api_key", "fake")
    monkeypatch.setattr(decisions, "send", route)
    monkeypatch.setattr(assistant_agent, "create_models", lambda: pytest.fail("Multi-habit fast path must not invoke chat"))
    visible = [
        {"id": str(reading), "label": "Reading"},
        {"id": str(meditation), "label": "Meditation"},
        {"id": str(exercise), "label": "Exercise"},
        {"id": str(journaling), "label": "Journaling"},
    ]
    events = decode(submit(
        client, ambient(client), "I did all of these today except meditation.",
        screen={"page": "habits", "date": today_iso, "habits": visible},
        capabilities=["ambient_v1", "domain_proposals_v1"],
    ))
    assert events[-1][0] == "completed", events
    proposal, = [data for kind, data in events if kind == "domain_proposal"]
    proposed_ids = {c["template_id"] for c in proposal["changes"]}
    assert proposed_ids == {exercise, journaling}
    assert gym not in proposed_ids and meditation not in proposed_ids and reading not in proposed_ids
    assert completions() == 1
    assert client.post(f"/assistant/domain-proposals/{proposal['proposal_id']}/confirm").status_code == 200
    assert completions() == 3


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

    async def route(payload, timeout):
        questions = payload["questions"]
        if "intent" in questions:
            # Fast path abstains here so this test verifies specialist startup after routing.
            choices = {"intent": "other", "habit": "none", "day": "other", "count": "other"}
            return {"answers": {q: {"type": "choice", "confidence": 1, "choice": choices[q]} for q in questions}}
        calls.append("redirect" if "destination" in questions else "stay")
        if "destination" in questions:
            assert set(questions) == {"destination", "action", "day"}
            assert "day" not in questions["destination"]["criteria"]
            assert set(questions["action"]["criteria"]) == {"navigate", "act"}
            assert "destination" not in payload["state"]
        if len(calls) == 2:
            routing_started.set()
        await asyncio.wait_for(routing_started.wait(), 2)
        choices = {"stay": "route", "destination": "habits", "action": "act", "day": "yesterday"}
        return {"answers": {q: {"type": "choice", "confidence": 1, "choice": choices[q]} for q in questions}}

    def models():
        calls.append("model")
        return [scripted(tool_call("read_habits", {}), tool_call("propose_habit_ticks", {"changes": [
            {"template_id": habit, "date": {"kind": "day_offset", "days": -1}, "action": "tick"}
        ]}), reply("Confirm below."))]

    monkeypatch.setattr(get_settings(), "subq_api_key", "fake")
    monkeypatch.setattr(decisions, "send", route)
    monkeypatch.setattr(assistant_agent, "create_models", models)
    events = decode(submit(client, ambient(client), "Tick Reading yesterday",
                           capabilities=["ambient_v1", "answer_reset_v1", "domain_proposals_v1"]))
    assert events[1][0] == "navigation" and events[1][1]["page"] == "habits", events
    assert events[-1][0] == "completed"
    proposal, = [data for kind, data in events if kind == "domain_proposal"]
    assert proposal["changes"][0]["template_id"] == habit
    assert sorted(calls[:-1]) == ["redirect", "stay"] and calls[-1] == "model"
    assert completions() == 0


@pytest.mark.parametrize("choice,confidence", [("route", 0.79), ("bogus", 1), ("route", True), ("timeout", 1)])
def test_invalid_route_falls_back_to_full_specialist_with_original_order(client, monkeypatch, choice, confidence):
    with Session(get_engine()) as db:
        first = Task(title="A", ready_to_plan=True)
        second = Task(title="B", ready_to_plan=True)
        db.add_all([first, second])
        db.commit()
        rows = [{"id": str(task.id), "label": task.title} for task in (second, first)]

    async def route(payload, timeout):
        assert payload["state"]["origin"] == {"page": "day", "date": DAY["date"]}
        if "stay" not in payload["questions"]:
            values = {"destination": "habits", "action": "navigate", "day": "none"}
            return {"answers": {q: {"type": "choice", "confidence": 1, "choice": values[q]}
                                for q in payload["questions"]}}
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
    monkeypatch.setattr(decisions, "send", route)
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

    async def route(message, current, request_id, on_cloud, phone):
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

    async def request(payload, timeout):
        stage = "redirect" if "destination" in payload["questions"] else "stay"
        routing_calls.add(stage)
        if len(routing_calls) == 2:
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
        assert cancelled == (set() if after_selection else {"stay", "redirect"})
        return frames

    if after_selection:
        monkeypatch.setattr(assistant_ambient, "decide", route)
    else:
        monkeypatch.setattr(get_settings(), "subq_api_key", "fake")
        monkeypatch.setattr(decisions, "send", request)
    monkeypatch.setattr(assistant_agent, "agent_events", agent)
    frames = asyncio.run(scenario())
    assert len(frames) == 2 and "event: stopped" in frames[-1]
    with Session(get_engine()) as db:
        attempt = db.scalars(select(AssistantAttempt)).one()
        assert attempt.status == "stopped" and not attempt.answer and not attempt.tracking_result


@pytest.mark.parametrize("destination,action,day,low,expected", [
    ("day", "navigate", "none", None, assistant_ambient.Route("day")),
    ("habits", "navigate", "none", None, assistant_ambient.Route("habits", True)),
    ("habits", "navigate", "none", "action", assistant_ambient.Route("habits")),
    ("habits", "navigate", "none", "day", assistant_ambient.Route("habits")),
    ("habits", "navigate", "yesterday", None, assistant_ambient.Route("habits", True, "yesterday")),
    ("habits", "act", "yesterday", None, assistant_ambient.Route("habits")),
    ("goals", "navigate", "other", None, assistant_ambient.Route("goals")),
    ("settings", "navigate", "yesterday", None, assistant_ambient.Route("settings")),
    ("internal", "navigate", "none", None, assistant_ambient.Route("assistant", True)),
])
def test_downstream_decisions_require_a_valid_destination_action_and_day(monkeypatch, destination, action, day, low, expected):
    async def request(payload, timeout):
        choices = {"stay": "route", "destination": destination, "action": action, "day": day}
        return {"answers": {q: {"type": "choice", "choice": choices[q], "confidence": 0.4 if q == low else 1}
                            for q in payload["questions"]}}

    monkeypatch.setattr(get_settings(), "subq_api_key", "fake")
    monkeypatch.setattr(decisions, "send", request)
    assert asyncio.run(assistant_ambient.decide("Tick Reading", DAY, {})) == expected


@pytest.mark.parametrize("stay,destination,expected,cancelled", [
    ("stay", None, assistant_ambient.Route("day"), {"redirect"}),
    ("tomorrow", None, assistant_ambient.Route("day", True, "tomorrow"), {"redirect"}),
    ("route", "day", assistant_ambient.Route("day"), set()),
])
def test_early_result_cancels_and_drains_unused_decisions(monkeypatch, stay, destination, expected, cancelled):
    async def scenario():
        started = set()
        stopped = set()
        all_started = asyncio.Event()

        async def request(payload, timeout):
            stage = "redirect" if "destination" in payload["questions"] else "stay"
            started.add(stage)
            if len(started) == 2:
                all_started.set()
            choices = {"stay": stay, "destination": destination, "action": "navigate", "day": "none"}
            try:
                await all_started.wait()
                if stage == "redirect" and destination is None:
                    await asyncio.Future()
            except asyncio.CancelledError:
                stopped.add(stage)
                raise
            return {"answers": {q: {"type": "choice", "confidence": 1, "choice": choices[q]}
                                for q in payload["questions"]}}

        monkeypatch.setattr(decisions, "send", request)
        assert await asyncio.wait_for(assistant_ambient.decide("Show Day", DAY, {}), 2) == expected
        assert stopped == cancelled

    monkeypatch.setattr(get_settings(), "subq_api_key", "fake")
    asyncio.run(scenario())


@pytest.mark.parametrize("enabled, logit, expected", [
    (True, 4.0, ["redirect"]),
    (True, 3.3, ["stay", "redirect"]),
    (False, 4.0, ["stay", "redirect"]),
    (True, None, ["stay", "redirect"]),
])
def test_device_score_only_skips_first_ambient_decision(client, monkeypatch, enabled, logit, expected):
    calls = []

    async def decide(stage, state, questions):
        calls.append(stage)
        choices = {"stay": "route", "destination": "goals", "action": "navigate", "day": "none"}
        return {q: choices[q] for q in questions}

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

    monkeypatch.setattr(decisions, "send", unexpected)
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
