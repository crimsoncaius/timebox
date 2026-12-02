"""Proposal enforcement (#299), incremental streaming (#287), model fallback and concurrent reads."""
import asyncio
import json
from uuid import uuid4

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGenerationChunk

from app.api.routes import assistant
from app.core.config import get_settings
from app.services import assistant_agent, assistant_model, assistant_reads
from app.services.assistant_agent import build_agent, call_model, translate_events
from app.services.assistant_proposal_guard import TASKS, TRACKING, MissingProposalError, check
from app.services.assistant_sessions import conversations
from tests.test_assistant import decode, isolated_assistant  # noqa: F401 -- autouse fixture
from tests.test_assistant_presentation import plan
from tests.test_assistant_storage import attempts
from tests.test_assistant_tracking import CONTEXT, sgt

TRACKING_CONTEXT = {"sent_at": sgt(30, 8, 51), "context": {"reporting_timezone": "Asia/Singapore", "task_types": [
    {"id": 1, "path": "administration"}, {"id": 2, "path": "shower"}, {"id": 3, "path": "meal"},
    {"id": 4, "path": "Morning routine"}]}}


class StreamModel(BaseChatModel):
    """Streams each scripted turn as several chunks. A turn is an AIMessage, a list of
    text parts ending in an AIMessage terminal, or an exception raised before output."""
    script: list
    bound: list = []
    gate: object = None

    @property
    def _llm_type(self):
        return "stream-scripted"

    def bind_tools(self, tools, **kwargs):
        self.bound.append({"tools": [t.name for t in tools], **kwargs})
        return self

    def _generate(self, *args, **kwargs):
        raise NotImplementedError

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        turn = self.script.pop(0)
        if isinstance(turn, BaseException):
            raise turn
        parts, terminal = (turn[:-1], turn[-1]) if isinstance(turn, list) else ([], turn)
        for index, part in enumerate(parts):
            if isinstance(part, BaseException):
                raise part
            yield ChatGenerationChunk(message=AIMessageChunk(content=part))
            if index == 0 and self.gate is not None:
                await self.gate.wait()
        yield ChatGenerationChunk(message=AIMessageChunk(
            content=terminal.content, response_metadata=terminal.response_metadata,
            tool_call_chunks=[{"name": c["name"], "args": json.dumps(c["args"]), "id": c["id"], "index": i}
                              for i, c in enumerate(terminal.tool_calls)]))


def model(*turns, **kwargs):
    return StreamModel(script=list(turns), bound=[], **kwargs)


def answer(text):
    return AIMessage(content=text, response_metadata={"finish_reason": "stop"})


def tool_call(name, args, index=0, content=""):
    return AIMessage(content=content, tool_calls=[{"id": f"c{index}", "name": name, "args": args}],
                     response_metadata={"finish_reason": "tool_calls"})


async def collect(graph_model, tracking=None, *, live=False, request="x"):
    graph = build_agent(graph_model, tracking)
    return [event async for event in translate_events(
        graph.astream_events({"messages": [HumanMessage(request)]}, version="v2"), live=live)]


def visible(events):
    """The answer text a client shows after applying answer_reset."""
    text = ""
    for kind, data in events:
        if kind == "answer_reset":
            text = ""
        elif kind == "text_delta":
            text += data["text"]
    return text


# Issue #299 ----------------------------------------------------------------------------------------

ADMINISTRATION = "I'll propose tracking administration starting 15 minutes ago — you can confirm it in the app."
SHOWER = "Got it — I'll propose tracking shower starting now; you can confirm it in the app."


@pytest.mark.parametrize("claim", [ADMINISTRATION, SHOWER, "I've proposed a switch to Morning routine. Confirm it below."])
@pytest.mark.parametrize("live", [False, True])
def test_captured_claim_without_tool_is_corrected_into_a_real_proposal(claim, live):
    scripted = model(answer('{"presentation":"none"}\n' + claim),
                     tool_call(TRACKING, {"action": "track", "task_type_paths": ["shower"]}),
                     answer("Confirm below."))
    events = asyncio.run(collect(scripted, TRACKING_CONTEXT, live=live))
    kinds = [k for k, _ in events]
    assert kinds.count("tracking_proposal") == 1
    assert visible(events) == "Confirm below."
    assert kinds.index("tracking_proposal") < max(i for i, k in enumerate(kinds) if k == "text_delta")
    assert ("answer_reset" in kinds) == live
    # The corrective call offered only the proposal tools, without forcing one. (After the Tracking Proposal the
    # task change proposal stays available, so the corrective bind is not necessarily the last one.)
    assert any(sorted(bound.get("tools", [])) == sorted([TRACKING, TASKS]) and set(bound) == {"tools"}
               for bound in scripted.bound)
    assert scripted.script == []


def test_tracking_arguments_written_as_text_force_the_tool():
    raw = '{"action": "track", "task_type_paths": ["Morning routine"]}'
    scripted = model(answer(raw), tool_call(TRACKING, {"action": "track", "task_type_paths": ["Morning routine"]}),
                     answer("Confirm below."))
    events = asyncio.run(collect(scripted, TRACKING_CONTEXT))
    assert [k for k, _ in events].count("tracking_proposal") == 1
    assert {"tools": [TRACKING], "tool_choice": TRACKING} in scripted.bound
    assert raw not in visible(events)


@pytest.mark.parametrize("live", [False, True])
def test_repeated_claim_fails_honestly_without_completing(live):
    scripted = model(answer(SHOWER), answer(SHOWER))
    events = []

    async def run():
        graph = build_agent(scripted, TRACKING_CONTEXT)
        async for event in translate_events(graph.astream_events({"messages": [HumanMessage("Going to shower now")]},
                                                                 version="v2"), live=live):
            events.append(event)

    with pytest.raises(MissingProposalError):
        asyncio.run(run())
    assert "tracking_proposal" not in [k for k, _ in events]
    assert visible(events) == ""


def test_dinner_control_still_emits_exactly_one_proposal_before_text():
    scripted = model(tool_call(TRACKING, {"action": "track", "task_type_paths": ["meal"]}),
                     answer("Enjoy your dinner — confirm in the app and Meal time will be tracked from when you switch."))
    events = asyncio.run(collect(scripted, TRACKING_CONTEXT))
    kinds = [k for k, _ in events]
    assert kinds.count("tracking_proposal") == 1 and kinds.index("tracking_proposal") < kinds.index("text_delta")
    assert scripted.script == []


@pytest.mark.parametrize("text", [
    "Your afternoon is free after 3pm.",
    "None of your Task Types fits yoga. Which existing one should I use?",
    "Tracking can only start or stop now or earlier, so I can't schedule that.",
    "Which Task Type should I use? Once you confirm, I'll propose it.",
    "Could you confirm which project you mean?",
])
def test_ordinary_answers_need_no_correction(text):
    scripted = model(answer(text))
    events = asyncio.run(collect(scripted, TRACKING_CONTEXT))
    assert visible(events) == text and not any(k.endswith("proposal") for k, _ in events)


@pytest.mark.parametrize("live", [False, True])
def test_invalid_proposal_then_claim_gets_a_tool_free_correction(live):
    scripted = model(tool_call(TRACKING, {"action": "track", "task_type_paths": ["yoga"]}),
                     answer("I've proposed tracking yoga — confirm it below."),
                     answer("None of your Task Types fits yoga, so no proposal is available."))
    events = asyncio.run(collect(scripted, TRACKING_CONTEXT, live=live))
    assert "tracking_proposal" not in [k for k, _ in events]
    assert visible(events) == "None of your Task Types fits yoga, so no proposal is available."
    assert scripted.script == []


def test_task_change_claim_is_corrected_to_propose_task_changes():
    scripted = model(answer("I've prepared the changes to rename Weekly report. Confirm below."),
                     answer("I can rename Weekly report once you tell me the new title."))
    events = asyncio.run(collect(scripted))
    assert visible(events) == "I can rename Weekly report once you tell me the new title."
    assert scripted.bound[-1] == {"tools": [TASKS]}


@pytest.mark.parametrize("text,tools,tool,structured", [
    (ADMINISTRATION, {TRACKING, TASKS}, TRACKING, False),
    ('{"operations":[{"op":"create_task","title":"x"}]}', {TRACKING, TASKS}, TASKS, True),
    ("Calling propose_tracking now.", {TRACKING, TASKS}, TRACKING, True),
    ("I've proposed the changes; tap confirm.", {TASKS}, TASKS, False),
    ('{"presentation":"none"}\nHere is your plan.', {TRACKING, TASKS}, None, None),
    ("I've prepared a summary of your tasks below.", {TRACKING, TASKS}, None, None),
])
def test_guard_classification(text, tools, tool, structured):
    violation = check(text, tools)
    if structured is None:
        assert violation is None
    else:
        assert violation.tool == tool and violation.structured == structured


def test_route_fails_a_repeated_claim_and_keeps_it_out_of_context(client, monkeypatch):
    async def fake(messages, snapshots, **kwargs):
        async for event in translate_events(build_agent(model(answer(SHOWER), answer(SHOWER)), TRACKING_CONTEXT)
                                            .astream_events({"messages": messages}, version="v2"), snapshots):
            yield event

    monkeypatch.setattr(assistant, "agent_events", fake)
    key = client.post("/assistant/conversations", json={"capabilities": ["tracking_proposal_v1"]}).json()["conversation_id"]
    run = str(uuid4())
    events = decode(client.post(f"/assistant/conversations/{key}/messages", json={"message": "Going to shower now", "run_id": run}))
    assert events[-1][0] == "failed" and "did not create one" in events[-1][1]["message"]
    assert "text_delta" not in [k for k, _ in events]
    row = attempts()[0]
    assert row.status == "interrupted" and row.answer == ""
    client.post(f"/assistant/conversations/{key}/runs/{run}/ack")
    assert conversations.get(key).exchange_count == 0


# Issue #287 ----------------------------------------------------------------------------------------

def test_live_reply_streams_before_the_provider_terminal():
    async def run():
        gate = asyncio.Event()
        scripted = model(["Hello", " there", answer("")], gate=gate)
        graph = build_agent(scripted)
        received = []
        async for kind, data in translate_events(graph.astream_events({"messages": [HumanMessage("hi")]}, version="v2"),
                                                 live=True):
            if kind == "text_delta" and not gate.is_set():
                received.append(data["text"])
                gate.set()  # Release the rest of the stream only after the first chunk arrived.
            elif kind == "text_delta":
                received.append(data["text"])
        return received

    received = asyncio.run(asyncio.wait_for(run(), timeout=10))
    assert received[0] == "Hello" and "".join(received) == "Hello there"


def test_buffered_clients_keep_the_previous_behaviour():
    scripted = model(["Hello", " there", answer("")])
    events = asyncio.run(collect(scripted))
    assert events == [("text_delta", {"text": "Hello there"})]


@pytest.mark.parametrize("live", [False, True])
def test_late_tool_selection_retracts_streamed_preamble(monkeypatch, live):
    item = plan()
    monkeypatch.setattr(assistant_agent, "read_activity", lambda args: item)
    monkeypatch.setattr(assistant_agent, "snapshot", lambda value: value)
    header = json.dumps({"presentation": "snapshot", "snapshot_id": item["snapshot_id"]}) + "\n"
    scripted = model(["Let me check ", "your plan.", tool_call("read_activity", {}, content="")],
                     [header, "You have ", "nothing planned.", answer("")])
    events = asyncio.run(collect(scripted, live=live))
    kinds = [k for k, _ in events]
    assert visible(events) == "You have nothing planned."
    if live:
        assert kinds[:3] == ["text_delta", "text_delta", "answer_reset"]
    else:
        assert "answer_reset" not in kinds and "Let me check" not in str(events)
    final = kinds[max(i for i, k in enumerate(kinds) if k in ("answer_reset", "tool_completed")) + 1:]
    assert final[0] == "plan_card" and set(final[1:]) == {"text_delta"}


def test_route_applies_answer_reset_to_capture_and_proposal_order(client, monkeypatch):
    scripted = model(["I'll switch ", "you now.", tool_call(TRACKING, {"action": "track", "task_type_paths": ["Meals"]})],
                     ["Confirm ", "below.", answer("")])

    async def fake(messages, snapshots, tracking=None, live=False):
        assert live
        graph = build_agent(scripted, {"sent_at": sgt(25, 12, 50), "context": CONTEXT})
        async for event in translate_events(graph.astream_events({"messages": messages}, version="v2"), snapshots, live=live):
            yield event

    monkeypatch.setattr(assistant, "agent_events", fake)
    monkeypatch.setattr(assistant, "tracking_context", lambda: CONTEXT)
    key = client.post("/assistant/conversations", json={"capabilities": ["tracking_proposal_v1", "answer_reset_v1"]}).json()
    assert "answer_reset_v1" in key["capabilities"]
    events = decode(client.post(f"/assistant/conversations/{key['conversation_id']}/messages",
                                json={"message": "eating", "run_id": str(uuid4())}))
    kinds = [k for k, _ in events]
    assert kinds[-1] == "completed" and kinds.index("answer_reset") < kinds.index("tracking_proposal")
    assert visible(events) == "Confirm below."
    assert attempts()[0].answer == "Confirm below."


def test_failure_after_streamed_text_is_not_retried_or_duplicated(client, monkeypatch):
    class Unavailable(Exception):
        status_code = 503

    scripted = model(["Partial ", Unavailable(), answer("")], answer("Should not be used"))

    async def fake(messages, snapshots, live=False):
        graph = build_agent(scripted)
        async for event in translate_events(graph.astream_events({"messages": messages}, version="v2"), snapshots, live=live):
            yield event

    monkeypatch.setattr(assistant, "agent_events", fake)
    key = client.post("/assistant/conversations", json={"capabilities": ["answer_reset_v1"]}).json()["conversation_id"]
    run = str(uuid4())
    events = decode(client.post(f"/assistant/conversations/{key}/messages", json={"message": "hi", "run_id": run}))
    assert [k for k, _ in events][-1] == "failed"
    assert visible(events) == "Partial "
    assert attempts()[0].status == "interrupted" and attempts()[0].answer == "Partial "
    assert len(scripted.script) == 1


# Model configuration and fallback ------------------------------------------------------------------

class Status(Exception):
    def __init__(self, code):
        super().__init__(f"status {code}")
        self.status_code = code


@pytest.fixture
def no_sleep(monkeypatch):
    async def instant(seconds):
        return None
    monkeypatch.setattr(assistant_model.asyncio, "sleep", instant)


def test_model_ids_and_limits_come_from_settings(monkeypatch):
    monkeypatch.setattr(get_settings(), "assistant_chat_model", "primary/a")
    monkeypatch.setattr(get_settings(), "assistant_chat_fallback_models", " fallback/b, primary/a ,,fallback/c")
    assert assistant_model.chat_model_ids() == ["primary/a", "fallback/b", "fallback/c"]
    models = assistant_agent.create_models()
    assert [assistant_model.model_name(m) for m in models] == ["primary/a", "fallback/b", "fallback/c"]
    assert all(m.client.sdk_configuration.retry_config is None for m in models)


@pytest.mark.parametrize("failure", [Status(503), Status(429), TimeoutError(), assistant_model.EmptyModelResponse()])
def test_transient_failure_before_output_retries_then_falls_back(no_sleep, monkeypatch, failure):
    monkeypatch.setattr(get_settings(), "assistant_model_retries", 1)
    primary = model(failure, failure)
    fallback = model(answer("From fallback"))
    result = asyncio.run(call_model([primary, fallback], [HumanMessage("hi")]))
    assert result.content == "From fallback" and primary.script == []


def test_transient_failure_recovers_on_the_same_model(no_sleep):
    primary = model(Status(502), answer("Recovered"))
    assert asyncio.run(call_model([primary], [HumanMessage("hi")])).content == "Recovered"


@pytest.mark.parametrize("code", [401, 402, 400])
def test_non_transient_failures_are_not_retried(no_sleep, code):
    primary, fallback = model(Status(code), answer("unused")), model(answer("unused"))
    with pytest.raises(Status):
        asyncio.run(call_model([primary, fallback], [HumanMessage("hi")]))
    assert primary.script and fallback.script


def test_unavailable_model_falls_back_without_retrying(no_sleep):
    primary, fallback = model(Status(404), answer("unused")), model(answer("Fallback"))
    assert asyncio.run(call_model([primary, fallback], [HumanMessage("hi")])).content == "Fallback"
    assert len(primary.script) == 1


def test_fallbacks_are_used_by_the_graph(no_sleep, monkeypatch):
    monkeypatch.setattr(get_settings(), "assistant_model_retries", 0)
    primary, fallback = model(Status(503)), model(answer("Fallback answer"))

    async def run():
        graph = build_agent(primary, fallbacks=[fallback])
        return [e async for e in translate_events(graph.astream_events({"messages": [HumanMessage("hi")]}, version="v2"))]

    assert visible(asyncio.run(run())) == "Fallback answer"


# Concurrent reads ----------------------------------------------------------------------------------

def test_sqlite_reads_stay_sequential():
    assert assistant_reads.read_concurrency() == 1


def test_round_runs_reads_concurrently_in_request_order():
    async def run():
        started = []
        both = asyncio.Event()

        class Tool:
            def __init__(self, delay):
                self.delay = delay

            async def ainvoke(self, call):
                started.append(call["id"])
                if len(started) == 2:
                    both.set()
                await asyncio.wait_for(both.wait(), timeout=5)
                await asyncio.sleep(self.delay)
                return call["id"]

        async def failed(call, message):
            return message

        tools = {"slow": Tool(0.05), "fast": Tool(0)}
        calls = [{"id": "a", "name": "slow"}, {"id": "b", "name": "fast"}]
        return await run_round(calls, tools, failed, limit=2)

    from app.services.assistant_reads import run_round
    assert asyncio.run(run()) == ["a", "b"]


def test_concurrent_graph_round_keeps_model_and_event_order(monkeypatch):
    monkeypatch.setattr(assistant_reads, "read_concurrency", lambda: 4)
    first, second = plan(), plan()
    pending = {"first": first, "second": second}

    async def task_read(arguments, choices):
        # The first call finishes last.
        await asyncio.sleep(0.05 if arguments["query"] == "first" else 0)
        return pending[arguments["query"]]

    monkeypatch.setattr(assistant_agent, "task_read", task_read)
    batch = AIMessage(content="", tool_calls=[
        {"id": "r1", "name": "read_tasks", "args": {"mode": "search", "query": "first"}},
        {"id": "r2", "name": "read_tasks", "args": {"mode": "search", "query": "second"}}],
        response_metadata={"finish_reason": "tool_calls"})
    inputs = []
    original = assistant_agent.call_model

    async def record(target, messages):
        inputs.append(messages)
        return await original(target, messages)

    monkeypatch.setattr(assistant_agent, "call_model", record)
    events = asyncio.run(collect(model(batch, answer("Done."))))
    results = [m for m in inputs[1] if isinstance(m, ToolMessage)]
    assert [m.tool_call_id for m in results] == ["r1", "r2"]
    assert [v["snapshot_id"] for k, v in events if k == "snapshot_read"] == [first["snapshot_id"], second["snapshot_id"]]


# Presentation recovery through event translation --------------------------------------------

@pytest.mark.parametrize("request_text,recovered", [("Show me today's plan", True), ("Is my afternoon free?", False)])
def test_card_request_recovery_through_event_translation(request_text, recovered):
    from app.services.assistant_presentation import wants_card
    item = plan()

    async def source(text):
        yield {"event": "on_tool_end", "data": {"output": item}}
        yield {"event": "on_chat_model_stream", "data": {"chunk": AIMessageChunk(content=text)}}
        yield {"event": "on_chat_model_end", "data": {"output": AIMessage(content=text, response_metadata={"finish_reason": "stop"})}}

    async def run():
        return [event async for event in translate_events(source("Your day is open."), card_request=wants_card(request_text))]

    kinds = [k for k, _ in asyncio.run(run())]
    assert kinds == ["snapshot_read", "tool_completed"] + (["plan_card"] if recovered else []) + ["text_delta"]
