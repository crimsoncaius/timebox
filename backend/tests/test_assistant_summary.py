from uuid import uuid4

from langchain_core.messages import HumanMessage
from sqlalchemy.orm import Session

from app.api.routes import assistant
from app.db.session import get_engine
from app.models.assistant import AssistantConversation
from app.services import assistant_storage, assistant_summary
from app.services.assistant_limits import MAX_CONTEXT_EXCHANGES
from app.services.assistant_sessions import conversations
from tests.test_assistant import decode, isolated_assistant, send  # noqa: F401


def record(key, question, *, status="completed", ack=True):
    run = str(uuid4())
    assistant_storage.begin(key, run, question, "fake")
    assistant_storage.capture(run, "Saved answer", {}, None, status)
    if ack:
        assistant_storage.acknowledge(key, run)
    return run


def test_summary_incrementally_adds_overflow_before_verbatim_context(client, monkeypatch):
    calls, seen = [], []

    async def summarize(previous, exchanges):
        calls.append((previous, exchanges))
        return f"{previous} {exchanges[-1]['question']}".strip()

    async def fake(messages, snapshots=None):
        seen.append(messages)
        yield "text_delta", {"text": "Follow-up"}

    monkeypatch.setattr(assistant_summary, "summarize", summarize)
    monkeypatch.setattr(assistant, "agent_events", fake)
    key = client.post("/assistant/conversations").json()["conversation_id"]
    for i in range(MAX_CONTEXT_EXCHANGES):
        record(key, f"Q{i}")
    record(key, "Stopped", status="stopped")
    record(key, "Unacknowledged", ack=False)
    conversations.items.clear()
    assert decode(send(client, key))[-1][0] == "completed"
    assert not calls

    record(key, "Next")
    conversations.items.clear()
    assert decode(send(client, key))[-1][0] == "completed"
    assert calls == [("", [{"question": "Q0", "answer": "Saved answer"}])]
    assert "summary" in seen[-1][1].content
    assert '"Q0"' in seen[-1][1].content
    assert [m.content for m in seen[-1] if isinstance(m, HumanMessage)] == [
        *(f"Q{i}" for i in range(1, MAX_CONTEXT_EXCHANGES)), "Next", "Today's plan?",
    ]
    with Session(get_engine()) as db:
        row = db.get(AssistantConversation, key)
        assert row.context_summary == "Q0"
        assert row.summarized_through is not None

    record(key, "Another")
    conversations.items.clear()
    assert decode(send(client, key))[-1][0] == "completed"
    assert calls[-1] == ("Q0", [{"question": "Q1", "answer": "Saved answer"}])
    assert '"Q0 Q1"' in seen[-1][1].content
    assert isinstance(seen[-1][2], HumanMessage)
    assert seen[-1][2].content == "Q2"


def test_failed_summary_retries_and_late_acknowledgement_rebuilds_prefix(client, monkeypatch):
    calls = []

    async def summarize(previous, exchanges):
        calls.append((previous, [exchange["question"] for exchange in exchanges]))
        if len(calls) == 1:
            raise TimeoutError
        return "x" * (assistant_summary.MAX_SUMMARY_CHARACTERS + 10)

    async def fake(messages, snapshots=None):
        yield "text_delta", {"text": "Still answered"}

    monkeypatch.setattr(assistant_summary, "summarize", summarize)
    monkeypatch.setattr(assistant, "agent_events", fake)
    key = client.post("/assistant/conversations").json()["conversation_id"]
    late = record(key, "Late receipt", ack=False)
    for i in range(MAX_CONTEXT_EXCHANGES + 1):
        record(key, f"Q{i}")
    conversations.items.clear()
    assert decode(send(client, key))[-1][0] == "completed"
    with Session(get_engine()) as db:
        assert db.get(AssistantConversation, key).summarized_through is None
    assert decode(send(client, key))[-1][0] == "completed"
    with Session(get_engine()) as db:
        assert len(db.get(AssistantConversation, key).context_summary) == assistant_summary.MAX_SUMMARY_CHARACTERS
    assert calls == [("", ["Q0"]), ("", ["Q0"])]
    assert client.post(f"/assistant/conversations/{key}/runs/{late}/ack").status_code == 204
    assert decode(send(client, key))[-1][0] == "completed"
    assert calls[-1] == ("", ["Late receipt", "Q0"])
