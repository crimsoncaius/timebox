"""Cross-worker Assistant runs (ADR 0023): two session managers share one database."""

import asyncio
import datetime as dt
from threading import Event
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.api.routes import assistant
from app.core.time import as_utc, utc_now
from app.db.session import get_engine
from app.models.assistant import AssistantAttempt, AssistantTaskProposal
from app.services import assistant_runs, assistant_storage
from app.services import assistant_task_operations as ops
from app.services.assistant_sessions import Conversations, conversations
from app.services.assistant_task_intents import ProposeTaskChangesArgs
from tests.test_assistant import decode, isolated_assistant, send  # noqa: F401 -- autouse fixture


@pytest.fixture(autouse=True)
def fast_heartbeat(monkeypatch):
    monkeypatch.setattr(assistant_runs, "HEARTBEAT_SECONDS", 0.05)


def attempt(run_id):
    with Session(get_engine()) as db:
        return db.scalar(select(AssistantAttempt).where(AssistantAttempt.run_id == run_id))


def running_run():
    with Session(get_engine()) as db:
        return db.scalar(select(AssistantAttempt.run_id).where(AssistantAttempt.status == "running"))


def age(run_id, **fields):
    """Move lease timestamps into the past, as if time passed without heartbeats."""
    with Session(get_engine()) as db:
        db.execute(update(AssistantAttempt).where(AssistantAttempt.run_id == run_id).values(**fields))
        db.commit()


@pytest.mark.parametrize("phase", ["begin", "checkpoint"])
def test_cancellation_during_write_keeps_attempt_stopped(monkeypatch, phase):
    run = str(uuid4())

    async def reply(*args, **kwargs):
        yield "text_delta", {"text": "Partial"}
        yield "text_delta", {"text": "never"}

    async def scenario():
        key = await conversations.create()
        loop = asyncio.get_running_loop()
        entered = asyncio.Event()
        release = Event()
        name = "begin" if phase == "begin" else "capture"
        original = getattr(assistant_storage, name)

        def paused(*args, **kwargs):
            if not entered.is_set():
                loop.call_soon_threadsafe(entered.set)
                assert release.wait(5)
            return original(*args, **kwargs)

        monkeypatch.setattr(assistant_storage, name, paused)
        monkeypatch.setattr(assistant, "agent_events", reply)
        request = asyncio.create_task(assistant.send(key, assistant.MessageRequest(run_id=run, message="Hi")))
        try:
            await asyncio.wait_for(entered.wait(), 5)
            if phase == "begin":
                request.cancel()
            else:
                await assistant.stop(key, run)
        finally:
            release.set()
        if phase == "begin":
            with pytest.raises(asyncio.CancelledError):
                await request
        else:
            response = await request
            frames = [event async for event in response.body_iterator]
            assert frames[-1].startswith("event: stopped")
        assert conversations.get(key).run_id is None

    asyncio.run(scenario())
    saved = attempt(run)
    assert saved.status == "stopped"
    assert saved.answer == ("" if phase == "begin" else "Partial")


def test_stop_received_by_another_worker_stops_the_stream(client, monkeypatch):
    other = Conversations(worker_id="worker-b")
    stopped_remotely = []

    async def slow(messages, snapshots=None):
        yield "text_delta", {"text": "Partial"}
        run = running_run()
        # The stop lands on worker B; the stream lives on this worker.
        await other.stop(key, run)
        row = attempt(run)
        stopped_remotely.append((row.status, row.stop_requested_at is not None))
        await asyncio.sleep(30)
        yield "text_delta", {"text": "never"}

    monkeypatch.setattr(assistant, "agent_events", slow)
    key = client.post("/assistant/conversations").json()["conversation_id"]
    frames = decode(send(client, key))
    assert [kind for kind, _ in frames] == ["started", "text_delta", "stopped"]
    # B only recorded the request; the owning worker finalized the attempt.
    assert stopped_remotely == [("running", True)]
    row = attempt(frames[0][1]["run_id"])
    assert (row.status, row.answer, row.owner) == ("stopped", "Partial", conversations.worker_id)
    assert conversations.get(key).run_id is None


def test_conversation_closed_on_another_worker_stops_the_stream(client, monkeypatch):
    other = Conversations(worker_id="worker-b")

    async def slow(messages, snapshots=None):
        yield "text_delta", {"text": "Partial"}
        await other.delete(key)
        await asyncio.sleep(30)

    monkeypatch.setattr(assistant, "agent_events", slow)
    key = client.post("/assistant/conversations").json()["conversation_id"]
    frames = decode(send(client, key))
    assert frames[-1][0] == "stopped"
    assert attempt(frames[0][1]["run_id"]).status == "stopped"


def test_one_live_run_per_conversation_across_workers_and_lease_expiry():
    a, b = Conversations(worker_id="worker-a"), Conversations(worker_id="worker-b")
    key = asyncio.run(a.create())
    first = str(uuid4())
    a.reserve(key, first)
    assistant_storage.begin(key, first, "First", "test-model", owner=a.worker_id)
    assistant_storage.capture(first, "Partial answer", {}, None)
    # Worker A dies here: no heartbeat, no final capture.
    b.reserve(key, "second")
    with pytest.raises(HTTPException) as error:
        assistant_storage.begin(key, "second", "Second", "test-model", owner=b.worker_id)
    assert error.value.status_code == 409
    b.items[key].run_id = None  # The route releases its local reservation on failure.
    age(first, lease_expires_at=utc_now() - dt.timedelta(seconds=1))
    retry = str(uuid4())
    b.reserve(key, retry)
    assistant_storage.begin(key, retry, "Retry", "test-model", owner=b.worker_id)
    lapsed = attempt(first)
    assert (lapsed.status, lapsed.answer, lapsed.error) == ("interrupted", "Partial answer", assistant_runs.LAPSED)
    assert attempt(retry).status == "running"
    # A worker that lost its lease stops generating at its next heartbeat.
    assert assistant_runs.heartbeat(first, a.worker_id) is False
    assert assistant_runs.heartbeat(retry, b.worker_id) is True


def test_stop_of_a_dead_workers_run_takes_effect_after_the_grace_period():
    a, b = Conversations(worker_id="worker-a"), Conversations(worker_id="worker-b")
    key = asyncio.run(a.create())
    run = str(uuid4())
    assistant_storage.begin(key, run, "Question", "test-model", owner=a.worker_id)
    asyncio.run(b.stop(key, run))
    assert attempt(run).status == "running"  # A might still be alive to honour it.
    with pytest.raises(HTTPException):
        assistant_storage.begin(key, str(uuid4()), "Next", "test-model", owner=b.worker_id)
    age(run, stop_requested_at=utc_now() - dt.timedelta(seconds=assistant_runs.STOP_GRACE_SECONDS + 1))
    assistant_storage.begin(key, str(uuid4()), "Next", "test-model", owner=b.worker_id)
    assert (attempt(run).status, attempt(run).error) == ("stopped", None)


def test_heartbeat_renews_the_lease_and_reports_stop_requests():
    a, b = Conversations(worker_id="worker-a"), Conversations(worker_id="worker-b")
    key = asyncio.run(a.create())
    run = str(uuid4())
    assistant_storage.begin(key, run, "Question", "test-model", owner=a.worker_id)
    age(run, lease_expires_at=utc_now() + dt.timedelta(seconds=1))
    assert assistant_runs.heartbeat(run, a.worker_id) is True
    assert as_utc(attempt(run).lease_expires_at) > utc_now() + dt.timedelta(seconds=30)
    assert assistant_runs.heartbeat(run, b.worker_id) is False  # Not B's run.
    asyncio.run(b.stop(key, run))
    assert assistant_runs.heartbeat(run, a.worker_id) is False


def test_watcher_cancels_its_task_when_another_worker_stops_the_run():
    async def scenario():
        a, b = Conversations(worker_id="worker-a"), Conversations(worker_id="worker-b")
        key = await a.create()
        run = str(uuid4())
        item = a.reserve(key, run)
        assistant_storage.begin(key, run, "Question", "test-model", owner=a.worker_id)
        item.task = asyncio.create_task(asyncio.sleep(30))
        a.watch(key, run, item.task)
        await asyncio.sleep(0.15)
        assert not item.task.done()  # Heartbeats alone never stop a run.
        await b.stop(key, run)
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(item.task, 5)
    asyncio.run(scenario())


def test_startup_recovery_leaves_other_workers_live_runs_alone():
    a = Conversations(worker_id="worker-a")
    key = asyncio.run(a.create())
    live = str(uuid4())
    assistant_storage.begin(key, live, "Explicit change", "test-model", owner=a.worker_id)
    proposal = ops.propose(ProposeTaskChangesArgs.model_validate({"operations": [
        {"op": "create_task", "ref": "p", "title": "Draft"}]}), key, live, utc_now(), "UTC")
    legacy_key = asyncio.run(a.create())
    legacy = str(uuid4())
    assistant_storage.begin(legacy_key, legacy, "Old worker", "test-model")  # No lease.
    assistant_storage.recover_interrupted()  # Worker B starting up.
    assert attempt(live).status == "running"
    with Session(get_engine()) as db:
        assert db.get(AssistantTaskProposal, proposal["proposal_id"]).status == "draft"
    assert (attempt(legacy).status, attempt(legacy).error) == ("interrupted", assistant_runs.RESTARTED)
    age(live, lease_expires_at=utc_now() - dt.timedelta(seconds=1))
    assistant_storage.recover_interrupted()
    assert attempt(live).status == "interrupted"
    with Session(get_engine()) as db:
        assert db.get(AssistantTaskProposal, proposal["proposal_id"]).status == "invalid"


def test_each_run_reloads_context_written_by_another_worker(client, monkeypatch):
    seen = []

    async def fake(messages, snapshots=None):
        seen.append(messages)
        yield "text_delta", {"text": "Answer"}

    monkeypatch.setattr(assistant, "agent_events", fake)
    b = Conversations(worker_id="worker-b")
    key = client.post("/assistant/conversations").json()["conversation_id"]
    frames = decode(send(client, key))
    assert conversations.get(key).messages == []  # Cached on this worker before the ack.
    asyncio.run(b.acknowledge(key, frames[0][1]["run_id"]))   # The ack lands on worker B.
    send(client, key)
    assert [m.content for m in seen[1] if m.type == "human"] == ["Today's plan?", "Today's plan?"]
    asyncio.run(b.delete(key))                                 # So does New conversation.
    assert send(client, key).status_code == 410
