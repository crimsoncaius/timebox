import asyncio
import datetime as dt
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.routes import assistant
from app.core.time import utc_now
from app.db.session import get_engine
from app.models.assistant import AssistantAttempt, AssistantCommand
from app.services import assistant_storage, command_worker, quick_tracking
from app.services import command_receipts as store
from app.services.assistant_sessions import conversations
from tests.test_assistant import decode, isolated_assistant  # noqa: F401


def command():
    chat = str(uuid4())
    assistant_storage.create(chat, [])
    return chat, assistant.MessageRequest(
        message="Plan my day", run_id=uuid4(), background_v1=True,
        screen={"page": "day", "selected_ids": ["5"], "date": "2026-12-25"},
    )


def enqueue(chat, body):
    return store.accept(str(body.run_id), chat, body.model_dump(mode="json"), None)


def test_duplicate_submission_replays_once_and_conflicting_reuse_is_rejected(client, monkeypatch):
    calls = []

    async def respond(*args, **kwargs):
        calls.append(True)
        yield "text_delta", {"text": "Done"}

    monkeypatch.setattr(assistant, "agent_events", respond)
    chat, body = command()
    url = f"/assistant/conversations/{chat}/messages"
    data = body.model_dump(mode="json")
    first = decode(client.post(url, json=data))
    assert first[-1][0] == "completed", first
    monkeypatch.setenv("TIMEBOX_BACKGROUND_ASSISTANT", "0")
    assert decode(client.post(url, json=data)) == first
    assert len(calls) == 1
    for changes in ({"message": "Other"}, {"tracking_mode": "review_later"}, {"screen": None}):
        assert client.post(url, json=data | changes).status_code == 409
    assert client.post(url, json=data | {"run_id": str(uuid4())}).status_code == 503
    path = f"/assistant/commands/{body.run_id}"
    result = client.get(path).json()
    assert result["answer"] == "Done" and not result["delivered"]
    assert "context_inputs" not in result and "request" not in result
    assert client.post(path + "/delivered").status_code == 204
    assert client.get("/assistant/commands").json() == []
    assert client.get(path).json()["delivered"]
    with Session(get_engine()) as db:
        assert not db.scalar(select(AssistantAttempt)).acknowledged


def test_drop_stream_and_replace_conversation_while_worker_continues(monkeypatch):
    async def scenario():
        unblock = asyncio.Event()
        async def respond(*args, **kwargs):
            yield "text_delta", {"text": "First"}
            await unblock.wait()
            yield "text_delta", {"text": " second"}

        monkeypatch.setattr(assistant, "agent_events", respond)
        chat, body = command()
        stream = (await assistant.send(chat, body)).body_iterator
        assert (await anext(stream)).startswith("event: started")
        assert "First" in await anext(stream)
        await stream.aclose()
        await conversations.create([], chat)
        await conversations.delete(chat)
        assert store.receipts(str(body.run_id))["status"] == "running"
        unblock.set()
        await asyncio.wait_for(asyncio.gather(*command_worker._workers.values()), 3)
        assert store.receipts(str(body.run_id))["answer"] == "First second"
    asyncio.run(scenario())


def test_explicit_stop_and_queue(monkeypatch):
    async def scenario():
        entered = asyncio.Event()
        async def respond(*args, **kwargs):
            entered.set()
            await asyncio.sleep(20)
            yield "text_delta", {"text": "Must not save"}
        monkeypatch.setattr(assistant, "agent_events", respond)
        chat, body = command()
        await assistant.send(chat, body)
        await asyncio.wait_for(entered.wait(), 4)
        queued = enqueue(chat, body.model_copy(update={"run_id": uuid4()}))
        assert store.request_stop(queued.run_id)
        assert store.request_stop(str(body.run_id))
        await asyncio.wait_for(asyncio.gather(*command_worker._workers.values()), 5)
        assert sorted(r["status"] for r in store.receipts()) == ["stopped", "stopped"]
    asyncio.run(scenario())


def test_reclaim_before_begin_fences_old_owner_and_recovers_lost_save():
    chat, body = command()
    job = enqueue(chat, body)
    assert job.request["body"]["screen"]["selected_ids"] == ["5"]
    first = store.claim()
    assert store.claim() is None
    with Session(get_engine()) as db:
        db.get(AssistantCommand, job.run_id).lease_expires_at = utc_now() - dt.timedelta(seconds=1)
        db.commit()
    next_job = store.claim()
    assert first.owner != next_job.owner and next_job.attempts == 2
    token = store.claim_token.set(first.owner)
    try:
        with pytest.raises(HTTPException, match="no longer available"):
            assistant_storage.begin(chat, first.run_id, "old", "test")
        store.claim_token.set(next_job.owner)
        assistant_storage.begin(chat, job.run_id, body.message, "test")
    finally:
        store.claim_token.reset(token)
    with Session(get_engine()) as db:
        attempt = db.scalar(select(AssistantAttempt))
        attempt.status = "completed"
        attempt.tracking_result = {"status": "recorded", "action": "day", "undo_available": True}
        db.get(AssistantCommand, job.run_id).lease_expires_at = utc_now() - dt.timedelta(seconds=1)
        db.commit()
    store.claim()
    assert store.claim() is None
    assert store.receipts(job.run_id)["tracking_result"]["undo_available"]
    assert store.receipts(job.run_id)["status"] == "completed"


def test_quick_command_reconnects_to_original_interpretation(client, monkeypatch):
    calls = []
    async def interpret(body):
        calls.append(body.reference_at)
        chat = str(uuid4())
        with assistant_storage.write_session("command:" + str(body.request_id)) as db:
            from app.models.assistant import AssistantConversation
            db.add(AssistantConversation(id=chat, capabilities=["quick_tracking_v1"]))
            db.flush()
            db.add(AssistantAttempt(run_id=str(body.request_id), conversation_id=chat,
                                    tracking_mode="quick", model="fixture", question=body.message,
                                    status="completed", context_inputs={"result": {"message": "Recorded"}}))
            db.commit()
    monkeypatch.setattr(quick_tracking, "interpret", interpret)
    body = {"request_id": str(uuid4()), "message": "Start reading", "source": "app", "background_v1": True}
    for _ in range(2):
        assert client.post("/assistant/quick-tracking", json=body).json() == {"message": "Recorded"}
    assert len(calls) == 1 and calls[0] is not None


def test_quick_lost_connection_does_not_repeat_the_interpretation(client, monkeypatch):
    calls = []

    async def disconnected(body):
        calls.append(body.request_id)
        raise ConnectionError

    monkeypatch.setattr(quick_tracking, "interpret", disconnected)
    key = uuid4()
    body = {"request_id": str(key), "message": "Start reading", "source": "app", "background_v1": True}
    for _ in range(2):
        assert client.post("/assistant/quick-tracking", json=body).status_code == 409
    assert calls == [key]


def test_quick_interpretation_requires_explicit_retry_once_per_failure(client, monkeypatch):
    calls = []

    async def reject(body):
        calls.append(body.reference_at)
        raise HTTPException(502, "Invalid interpretation")

    monkeypatch.setattr(quick_tracking, "interpret", reject)
    body = {"request_id": str(uuid4()), "attempt_id": str(uuid4()), "device_id": str(uuid4()),
            "message": "Start reading", "source": "app", "background_v1": True}
    path = "/assistant/quick-tracking"
    for _ in range(2):
        assert client.post(path, json=body).status_code == 409
    assert len(calls) == 1
    for _ in range(2):
        assert client.post(path, json=body | {"retry_revision": 1}).status_code == 409
    assert len(calls) == 2 and calls[0] == calls[1]
    assert "habits" not in store.get(body["request_id"]).request["allowed"]
    assert client.post(path, json=body | {"retry_revision": 2}).status_code == 409
    assert len(calls) == 2


def test_submit_without_stream_reconnects_after_the_active_conversation_changes(client, monkeypatch):
    async def respond(*args, **kwargs):
        yield "text_delta", {"text": "Private answer"}

    monkeypatch.setattr(assistant, "agent_events", respond)
    path = "/assistant/commands"
    body = {"run_id": str(uuid4()), "message": "Read today and don't notify me", "screen": {"page": "day"}}
    response = client.post(path, json=body)
    assert response.status_code == 202
    first = response.json()
    assert first["run_id"] == body["run_id"]
    client.post("/assistant/conversations", json={}).raise_for_status()
    assert client.post(path, json=body).json()["conversation_id"] == first["conversation_id"]
    assert client.post(path, json=body | {"message": "Changed"}).status_code == 409
    receipt = client.get(f"{path}/{body['run_id']}").json()
    assert receipt["private"] and receipt["page"] == "day"
    assert client.post(path, json=body | {"run_id": str(uuid4()), "direct_internal": True}).status_code == 422


def test_abandoned_turn_does_not_change_provider_or_enable_automatic_retries(client, monkeypatch):
    chat, body = command()
    job = enqueue(chat, body)
    monkeypatch.setattr(store.providers, "chat_provider", lambda: "phone")
    assert store.claim().status == "interrupted"
    assert "connection changed" in store.receipts(job.run_id)["error"]
    assert client.post("/assistant/commands", json=body.model_dump(mode="json")).status_code == 409
    assert not store.claim()
