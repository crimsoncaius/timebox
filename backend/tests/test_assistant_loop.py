import asyncio
import json

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from app.api.routes import assistant
from app.services import assistant_agent
from app.services.assistant_agent import build_agent, translate_events
from app.services.assistant_limits import MAX_CARDS, MAX_READ_ROUNDS
from app.services.assistant_presentation import PresentationParser
from app.services.assistant_sessions import conversations
from tests.test_assistant import decode, isolated_assistant, send  # noqa: F401
from tests.test_assistant_presentation import plan
from tests.test_assistant_storage import attempts
from tests.test_assistant_tracking import CONTEXT, scripted, sgt


def call(name="read_activity", args=None, index=0):
    return AIMessage(content="Discard this preamble", tool_calls=[
        {"id": f"call-{index}", "name": name, "args": args or {}}],
        response_metadata={"finish_reason": "tool_calls"})


def answer(keys=()):
    header = {"presentation": "snapshots", "snapshot_ids": list(keys)} if keys else {"presentation": "none"}
    return AIMessage(content=json.dumps(header) + "\nCompare these reads.", response_metadata={"finish_reason": "stop"})


def run(model, tracking=None):
    async def collect():
        return [item async for item in translate_events(build_agent(model, tracking).astream_events(
            {"messages": [HumanMessage("Compare, then track what I planned since 2")]}, version="v2"))]
    return asyncio.run(collect())


def test_five_read_rounds_then_proposal_and_ordered_cards(monkeypatch):
    plans = [plan() for _ in range(MAX_READ_ROUNDS)]
    pending = iter(plans)
    monkeypatch.setattr(assistant_agent, "read_activity", lambda args: next(pending))
    # The tool assigns fresh snapshot IDs; retain deterministic IDs for the selector.
    monkeypatch.setattr(assistant_agent, "snapshot", lambda value: value)
    model = scripted(*(call(index=i) for i in range(MAX_READ_ROUNDS)),
                     call("propose_tracking", {"action": "track", "task_type_paths": ["Meals"], "hour": 2}, 5),
                     answer([plans[2]["snapshot_id"], plans[0]["snapshot_id"]]))
    events = run(model, {"sent_at": sgt(25, 16), "context": CONTEXT})
    assert [v for k, v in events if k == "snapshot_read"] == plans
    assert [v for k, v in events if k == "plan_card"] == [plans[2], plans[0]]
    assert len([k for k, _ in events if k == "tracking_proposal"]) == 1
    assert ''.join(v["text"] for k, v in events if k == "text_delta") == "Compare these reads."
    assert model.script == []


@pytest.mark.parametrize("tracking_enabled", [False, True])
def test_sixth_read_round_is_rejected_then_final_answer(monkeypatch, tracking_enabled):
    executed = []
    monkeypatch.setattr(assistant_agent, "read_activity", lambda args: executed.append(args) or plan())
    tracking = {"sent_at": sgt(25, 16), "context": CONTEXT} if tracking_enabled else None
    model = scripted(*(call(index=i) for i in range(MAX_READ_ROUNDS + 1)), answer())
    events = run(model, tracking)
    assert len(executed) == MAX_READ_ROUNDS
    assert len([v for k, v in events if k == "read_error"]) == 1
    assert model.script == []


@pytest.mark.parametrize("next_call", [call(index=1), call("propose_tracking", {"action": "stop"}, 1)])
def test_no_reads_or_same_kind_proposal_after_a_proposal(monkeypatch, next_call):
    executed = []
    monkeypatch.setattr(assistant_agent, "read_activity", lambda args: executed.append(args) or plan())
    events = run(scripted(call("propose_tracking", {"action": "stop"}), next_call, answer()),
                 {"sent_at": sgt(25, 16), "context": CONTEXT})
    assert executed == []
    assert len([k for k, _ in events if k == "tracking_proposal"]) == 1
    assert [v["tool_call_id"] for k, v in events if k == "read_error"] == ["call-1"]


def test_one_proposal_of_each_kind_then_tool_free_finish():
    with pytest.raises(RuntimeError, match="did not finish"):
        run(scripted(call("propose_tracking", {"action": "stop"}), call("propose_task_changes", {"operations": []}, 1),
                     call(index=2)), {"sent_at": sgt(25, 16), "context": CONTEXT})


def test_multiple_cards_all_chunk_boundaries_and_duplicate_limit():
    plans = [plan() for _ in range(MAX_CARDS)]
    snapshots = {p["snapshot_id"]: p for p in plans}
    wire = json.dumps({"presentation": "snapshots", "snapshot_ids": list(reversed(snapshots))})
    for split in range(len(wire) + 1):
        parser = PresentationParser(snapshots)
        assert parser.feed(wire[:split]) + parser.feed(wire[split:]) == []
        assert parser.finish(successful_terminal=True) == [("plan_card", p) for p in reversed(plans)]
    first = next(iter(snapshots))
    for keys, shown in [([], []), (list(snapshots) * 2, list(snapshots)), ([first] * 2, [first]), (["unknown"], [])]:
        parser = PresentationParser(snapshots)
        events = parser.feed(json.dumps({"presentation": "snapshots", "snapshot_ids": keys}) + "\n")
        assert [v["snapshot_id"] for _, v in events] == shown
        assert parser.issues


@pytest.mark.parametrize("interrupted", [False, True])
@pytest.mark.parametrize("capabilities", [[], ["plan_card_v1"]])
def test_multiple_cards_capture_ack_and_retained_reads(client, monkeypatch, interrupted, capabilities):
    plans = [plan() for _ in range(MAX_CARDS)]
    async def fake(messages, snapshots):
        for value in plans:
            yield "snapshot_read", value
        for value in reversed(plans):
            yield "plan_card", value
        if interrupted:
            raise asyncio.CancelledError()
        yield "text_delta", {"text": "Comparison"}
    monkeypatch.setattr(assistant, "agent_events", fake)
    retained = {p["snapshot_id"]: p for p in plans}
    key = client.post("/assistant/conversations", json={"capabilities": capabilities}).json()["conversation_id"]
    events = decode(send(client, key))
    assert events[-1][0] == ("stopped" if interrupted else "completed")
    assert attempts()[0].displayed_plan == list(reversed(plans))

    assert len(attempts()[0].snapshots) == MAX_CARDS
    assert conversations.get(key).snapshots == {}
    client.post(f"/assistant/conversations/{key}/runs/{events[0][1]['run_id']}/ack")
    conversations.items.clear()
    item = conversations.get(key)
    assert item.snapshots == ({} if interrupted else retained)
    if not interrupted:
        assert plans[0]["snapshot_id"] in str(item.messages)
        assert "No Planned Blocks" not in str(item.messages)
        assert len({c["id"] for m in item.messages for c in getattr(m, "tool_calls", [])}) == MAX_CARDS
    # Acknowledgement never edits the retained cards or data.
    assert attempts()[0].displayed_plan == list(reversed(plans))


@pytest.mark.parametrize("stopped", [False, True])
def test_later_model_call_still_obeys_stop_and_response_deadline(client, monkeypatch, stopped):
    original = assistant_agent.call_model
    calls = 0
    async def delayed(model, messages):
        nonlocal calls
        calls += 1
        if calls == 3:
            if stopped:
                conversations.get(key).task.cancel()
            await asyncio.sleep(5)
        return await original(model, messages)
    monkeypatch.setattr(assistant_agent, "call_model", delayed)
    monkeypatch.setattr(assistant_agent, "read_activity", lambda args: plan())
    monkeypatch.setattr(assistant, "RESPONSE_TIMEOUT", 2)
    async def fake(messages, snapshots):
        graph = build_agent(scripted(call(index=0), call(index=1), answer()))
        async for event in translate_events(graph.astream_events({"messages": messages}, version="v2"), snapshots):
            yield event
    monkeypatch.setattr(assistant, "agent_events", fake)
    key = client.post("/assistant/conversations").json()["conversation_id"]
    events = decode(send(client, key))
    assert calls == 3
    assert events[-1][0] == ("stopped" if stopped else "failed")
    row = attempts()[0]
    assert len(row.snapshots) == 2 and row.status == ("stopped" if stopped else "interrupted")
    client.post(f"/assistant/conversations/{key}/runs/{row.run_id}/ack")
    assert conversations.get(key).snapshots == {}



@pytest.mark.parametrize("capabilities", [[], ["activity_cards_v1"]])
def test_activity_cards_negotiate_versions_and_multiple_snapshots(client, monkeypatch, capabilities):
    blocks = {"schema_version": 2, "snapshot_id": "blocks", "date": "2026-09-21",
              "reporting_timezone": "UTC", "read_at": "2026-09-21T10:00:00Z",
              "group_by": "blocks", "lane": "actual", "task_type": None,
              "blocks": [], "recurring_not_materialized": False, "actual_unavailable_reason": None}
    types = {**blocks, "schema_version": 3, "snapshot_id": "types", "group_by": "task_type",
             "start": "2026-09-20", "end": "2026-09-21", "detail": "total", "weekdays": None, "types": []}
    del types["blocks"], types["actual_unavailable_reason"]
    from app.services.assistant_presentation import validate_snapshot
    cards = [validate_snapshot(value) for value in (blocks, types)]
    async def fake(messages, snapshots):
        for card in cards:
            yield "snapshot_read", card
            yield "plan_card", card
        yield "text_delta", {"text": "Empty reads"}
    monkeypatch.setattr(assistant, "agent_events", fake)
    key = client.post("/assistant/conversations", json={"capabilities": capabilities}).json()["conversation_id"]
    events = decode(send(client, key))
    assert events[-1][0] == "completed"
    assert [v["snapshot_id"] for k, v in events if k == "plan_card"] == (["blocks", "types"] if capabilities else [])
    assert attempts()[0].displayed_plan == cards
