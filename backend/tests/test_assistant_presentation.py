import asyncio
import json
from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage, AIMessageChunk, ToolMessage

from app.api.routes import assistant
from app.core.config import get_settings
from app.services.assistant_agent import translate_events
from app.services.assistant_presentation import PresentationParser, snapshot
from app.services.assistant_sessions import conversations
from tests.test_assistant import decode


def plan():
    return snapshot({"date": "2026-09-21", "reporting_timezone": "Asia/Singapore", "planned_blocks": []})


def test_prefix_all_chunk_boundaries():
    item = plan()
    wire = json.dumps({"presentation": "snapshot", "snapshot_id": item["snapshot_id"]}) + '\r\nHello 世界'
    for i in range(len(wire) + 1):
        parser = PresentationParser({item["snapshot_id"]: item})
        events = parser.feed(wire[:i]) + parser.feed(wire[i:])
        parser.finish()
        assert [k for k, _ in events].count("plan_card") == 1
        assert ''.join(d["text"] for k, d in events if k == "text_delta") == 'Hello 世界'


@pytest.mark.parametrize("wire", [
    '{"presentation":"none","presentation":"none"}\n',
    '{"presentation":"none","extra":1}\n', '{"presentation":"snapshot","snapshot_id":"other"}\n',
    '{"presentation":"snapshot","snapshot_id":[]}\n',
    '{"presentation":"' + 'x' * 600 + '\n', '{"presentation":"none"}\n',
])
def test_bad_prefix_degrades_without_visible_control_syntax(wire):
    for split in range(0, len(wire) + 1, 7):
        parser = PresentationParser({})
        events = parser.feed(wire[:split]) + parser.feed(wire[split:] + "Answer") + parser.finish(successful_terminal=True)
        assert events == [("text_delta", {"text": "Answer"})]
        assert parser.issues or wire == '{"presentation":"none"}\n'


def test_unterminated_header_without_text_shows_nothing():
    parser = PresentationParser({})
    assert parser.feed('{"presentation":"snapshot","snapshot_id":') == []
    with pytest.raises(ValueError):
        parser.finish()
    assert parser.finish(successful_terminal=True) == []
    assert parser.issues


def test_answer_beginning_with_a_brace_is_plain_text():
    wire = '{' + 'x' * 513 + ' and {"action": "data"}'
    for split in range(len(wire) + 1):
        parser = PresentationParser({})
        events = parser.feed(wire[:split]) + parser.feed(wire[split:]) + parser.finish(successful_terminal=True)
        assert "".join(d["text"] for _, d in events) == wire and not parser.issues


@pytest.mark.parametrize("wire", ["15", "Hello 世界\nMore text.", "\n  Plain text", "x" * 1024, "A set {one, two} and a brace {"])
def test_plain_text_at_every_chunk_boundary(wire):
    for split in range(len(wire) + 1):
        parser = PresentationParser({})
        events = parser.feed(wire[:split]) + parser.feed(wire[split:]) + parser.finish(successful_terminal=True)
        assert all(kind == "text_delta" for kind, _ in events)
        assert "".join(data["text"] for _, data in events) == wire


@pytest.mark.parametrize("prefix", ["", '{"presentation":"none"}\n'])
@pytest.mark.parametrize("selector,tail", [('{ "presentation" : "none"}', " tail"), ('{"presentation"}', " tail"),
                                           ('{"snapshot_id":"unknown"}', " tail"), ('{"presentation":"snap', "")])
def test_late_selector_is_withheld_at_every_chunk_boundary(prefix, selector, tail):
    wire = prefix + 'Answer\n' + selector + tail
    for split in range(len(wire) + 1):
        parser = PresentationParser({})
        events = parser.feed(wire[:split]) + parser.feed(wire[split:]) + parser.finish(successful_terminal=True)
        text = "".join(d["text"] for k, d in events if k == "text_delta")
        assert all(k == "text_delta" for k, _ in events) and parser.issues
        assert text == "Answer\n" + tail


@pytest.mark.parametrize("live", [False, True])
def test_late_valid_selector_moves_cards_ahead_of_text(live):
    item = plan()
    lead = "Here is the plan.\n"
    wire = lead + json.dumps({"presentation": "snapshot", "snapshot_id": item["snapshot_id"]}) + "\nDone."
    # Delivered at once (a held tool-capable call): cards can still lead.
    parser = PresentationParser({item["snapshot_id"]: item}, can_reset=live)
    events = parser.feed(wire) + parser.finish(successful_terminal=True)
    assert events[0] == ("plan_card", item)
    assert "".join(d["text"] for k, d in events if k == "text_delta") == lead + "\nDone."
    # Streamed: text already went out, so only a resettable client gets the card.
    parser = PresentationParser({item["snapshot_id"]: item}, can_reset=live)
    events = parser.feed(lead) + parser.feed(wire[len(lead):]) + parser.finish(successful_terminal=True)
    kinds = [k for k, _ in events]
    if live:
        assert kinds[:3] == ["text_delta", "answer_reset", "plan_card"]
        after = events[kinds.index("answer_reset") + 1:]
        assert "".join(d["text"] for k, d in after if k == "text_delta") == lead + "\nDone."
    else:
        assert "plan_card" not in kinds and "late presentation selector ignored" in parser.issues


def test_terminal_only_card_waits_for_confirmed_success():
    item = plan()
    wire = json.dumps({"presentation": "snapshot", "snapshot_id": item["snapshot_id"]})
    for split in range(len(wire) + 1):
        parser = PresentationParser({item["snapshot_id"]: item})
        assert parser.feed(wire[:split]) + parser.feed(wire[split:]) == []
        with pytest.raises(ValueError):
            parser.finish()
        assert parser.finish(successful_terminal=True) == [("plan_card", item)]
        assert parser.finish(successful_terminal=True) == []


@pytest.mark.parametrize('wire,cards,text', [
    ('{"presentation":"none"}', 0, ""),
    ('{"presentation":"snapshot","snapshot_id":"unknown"}', 0, ""),
    ('{"presentation":"snapshot","snapshot_id":"known"}Answer without newline', 1, "Answer without newline"),
    ('{"presentation":"snapshot","snapshot_id":"known"}\\nLiteral escape', 1, "Literal escape"),
    ('{"presentation":"snapshot","snapshot_id":"known","extra":true}', 1, ""),
    ('{"presentation":"snapshots","snapshot_ids":["known","known","unknown"]}', 1, ""),
    ('{"presentation":"snapshot","snapshot_id":"known","snapshot_id":"known"}', 0, ""),
    ('{"presentation":"snapshot","snapshot_id":', 0, ""),
])
def test_terminal_selector_failures_degrade_and_keep_valid_references(wire, cards, text):
    item = plan()
    parser = PresentationParser({'known': item})
    events = parser.feed(wire) + parser.finish(successful_terminal=True)
    assert [k for k, _ in events].count("plan_card") == cards
    assert "".join(d["text"] for k, d in events if k == "text_delta") == text


@pytest.mark.parametrize("wire", ["Here is your day.", '{"presentation":"snapshot","snapshot_id":"unknown"}\nHere is your day.'])
def test_omitted_selector_recovers_single_requested_card(wire):
    item = plan()
    parser = PresentationParser({item["snapshot_id"]: item})
    parser.fallback_cards = lambda: [item["snapshot_id"]]
    events = parser.feed(wire) + parser.finish(successful_terminal=True)
    assert events == [("plan_card", item), ("text_delta", {"text": "Here is your day."})]
    assert "omitted selector recovered" in parser.issues
    # An explicit none-selector is respected.
    parser = PresentationParser({item["snapshot_id"]: item})
    parser.fallback_cards = lambda: [item["snapshot_id"]]
    assert parser.feed('{"presentation":"none"}\nNo card.') == [("text_delta", {"text": "No card."})]


@pytest.mark.parametrize('reason', ['stop', 'length', None])
def test_actual_provider_card_only_pattern_through_event_translation(reason):
    item = plan()
    wire = json.dumps({'presentation': 'snapshot', 'snapshot_id': item['snapshot_id']})
    async def source():
        for text in [wire[:20], wire[20:]]:
            yield {'event':'on_chat_model_stream', 'data':{'chunk':AIMessageChunk(content=text)}}
        yield {'event':'on_chat_model_end', 'data':{'output':AIMessage(content=wire, response_metadata={'finish_reason':reason})}}
    async def run():
        return [event async for event in translate_events(source(), {item['snapshot_id']:item})]
    if reason == 'stop':
        assert asyncio.run(run()) == [('plan_card', item)]
    else:
        with pytest.raises(RuntimeError, match='incomplete'):
            asyncio.run(run())


def test_terminal_only_card_completes_and_commits_through_route(client, monkeypatch):
    conversations.items.clear()
    monkeypatch.setattr(get_settings(), 'openrouter_api_key', 'fake')
    item = plan()
    wire = json.dumps({'presentation':'snapshot', 'snapshot_id':item['snapshot_id']})
    async def source():
        yield {'event':'on_tool_end', 'data':{'output':item}}
        yield {'event':'on_chat_model_stream', 'data':{'chunk':AIMessageChunk(content=wire)}}
        yield {'event':'on_chat_model_end', 'data':{'output':AIMessage(content=wire, response_metadata={'finish_reason':'stop'})}}
    async def fake(messages, snapshots):
        async for event in translate_events(source(), snapshots):
            yield event
    monkeypatch.setattr(assistant, 'agent_events', fake)
    key = client.post('/assistant/conversations', json={'capabilities':['plan_card_v1']}).json()['conversation_id']
    run = str(uuid4())
    events = decode(client.post(f'/assistant/conversations/{key}/messages', json={'message':'Show plan', 'run_id':run}))
    assert [k for k,d in events] == ['started','tool_completed','plan_card','completed']
    assert conversations.get(key).snapshots == {}
    client.post(f'/assistant/conversations/{key}/runs/{run}/ack')
    assert conversations.get(key).snapshots == {item['snapshot_id']:item}
    assert conversations.get(key).exchange_count == 1


def test_stream_without_terminal_cannot_complete_even_after_valid_card():
    item = plan()
    async def source():
        yield {"event": "on_tool_end", "data": {"output": item}}
        yield {"event":"on_chat_model_stream", "data":{"chunk":AIMessageChunk(content=json.dumps({"presentation":"snapshot","snapshot_id":item['snapshot_id']})+'\n')}}
    async def run():
        return [event async for event in translate_events(source())]
    with pytest.raises(RuntimeError, match='incomplete'):
        asyncio.run(run())


def test_tool_preamble_discarded_card_precedes_text():
    item = plan()
    async def source():
        yield {"event": "on_chat_model_stream", "data": {"chunk": AIMessageChunk(content="Do not leak")}}
        yield {"event": "on_chat_model_end", "data": {"output": AIMessage(content="Do not leak", tool_calls=[{"id":"1","name":"read_today_plan","args":{}}], response_metadata={"finish_reason":"tool_calls"})}}
        yield {"event": "on_tool_start", "data": {}}
        yield {"event": "on_tool_end", "data": {"output": ToolMessage(content=json.dumps(item), tool_call_id="1")}}
        header = json.dumps({"presentation":"snapshot", "snapshot_id":item["snapshot_id"]})+'\nAnswer'
        for c in header:
            yield {"event":"on_chat_model_stream", "data":{"chunk":AIMessageChunk(content=c)}}
        yield {"event":"on_chat_model_end", "data":{"output":AIMessage(content=header, response_metadata={"finish_reason":"stop"})}}
    async def run(): return [event async for event in translate_events(source())]
    events = asyncio.run(run())
    assert [k for k,d in events][:4] == ['tool_started','snapshot_read','tool_completed','plan_card']
    assert ''.join(d['text'] for k,d in events if k=='text_delta') == 'Answer'


@pytest.mark.parametrize("cards", [True, False])
def test_snapshot_ack_and_legacy_card_only(client, monkeypatch, cards):
    conversations.items.clear()
    monkeypatch.setattr(get_settings(), "openrouter_api_key", "fake")
    item = plan()
    async def fake(messages, snapshots):
        yield "snapshot_read", item
        yield "plan_card", item
    monkeypatch.setattr(assistant, "agent_events", fake)
    response = client.post('/assistant/conversations', json={"capabilities":["plan_card_v1"]} if cards else {})
    key = response.json()['conversation_id']
    run = str(uuid4())
    events = decode(client.post(f'/assistant/conversations/{key}/messages', json={"message":"Show plan", "run_id":run}))
    assert events[-1][0] == 'completed'
    assert ('plan_card' in [k for k,d in events]) == cards
    if not cards:
        assert 'No Planned Blocks' in ''.join(d['text'] for k,d in events if k=='text_delta')
    assert conversations.get(key).snapshots == {}
    for _ in range(2): client.post(f'/assistant/conversations/{key}/runs/{run}/ack')
    assert conversations.get(key).snapshots == {item['snapshot_id']:item}
    assert conversations.get(key).exchange_count == 1
    client.delete(f'/assistant/conversations/{key}')
    assert key not in conversations.items


def test_interrupted_card_never_commits_snapshot(client, monkeypatch):
    conversations.items.clear()
    monkeypatch.setattr(get_settings(), "openrouter_api_key", "fake")
    item = plan()
    async def fake(messages, snapshots):
        yield 'snapshot_read', item
        yield 'plan_card', item
        raise RuntimeError('unfinished')
    monkeypatch.setattr(assistant, 'agent_events', fake)
    key = client.post('/assistant/conversations', json={"capabilities":["plan_card_v1"]}).json()['conversation_id']
    run = str(uuid4())
    events = decode(client.post(f'/assistant/conversations/{key}/messages', json={"message":"Show plan", "run_id":run}))
    assert events[-1][0] == 'failed'
    client.post(f'/assistant/conversations/{key}/runs/{run}/ack')
    assert conversations.get(key).snapshots == {}
    assert conversations.get(key).exchange_count == 0


def test_none_selector_glued_to_text_is_plain_text():
    parser = PresentationParser({})
    events = parser.feed('{"presentation":"none"}Tracking can only start now.')
    assert events == [("text_delta", {"text": "Tracking can only start now."})]
