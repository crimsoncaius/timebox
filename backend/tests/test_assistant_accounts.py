import asyncio
from unittest.mock import Mock
from uuid import uuid4

import pytest

from app.services import assistant_db, assistant_runs, assistant_storage, quick_tracking_failures
from app.services.account_context import current_owner
from app.services.accounts import AccessDenied
from app.services.assistant_sessions import Conversations


def test_identical_conversation_and_run_ids_do_not_share_handles(monkeypatch):
    handles = Conversations()
    key, run = str(uuid4()), str(uuid4())
    owners = [uuid4(), uuid4()]
    seen = []
    monkeypatch.setattr(assistant_storage, "stop", lambda *args, **kwargs: seen.append(current_owner.get()))
    monkeypatch.setattr(assistant_storage, "close", lambda *args: seen.append(current_owner.get()))

    async def scenario():
        current_owner.set(owners[0])
        first = handles.reserve(key, run)
        first.messages.append("private")
        current_owner.set(owners[1])
        second = handles.reserve(key, run)
        assert not second.messages
        await handles.stop(key, run)
        await handles.delete(key)
        assert second.stop_requested and not first.stop_requested
        current_owner.set(owners[0])
        assert handles.get(key) is first

    asyncio.run(scenario())
    assert seen == [owners[1], owners[1]]
    assert current_owner.get() is None


def test_revoked_owner_stops_generation_on_heartbeat(monkeypatch):
    owner = uuid4()

    def denied(*args):
        assert current_owner.get() == owner
        raise AccessDenied

    async def scenario():
        current_owner.set(owner)
        task = asyncio.create_task(asyncio.Event().wait())
        Conversations().watch("chat", "run", task)
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 1)

    monkeypatch.setattr(assistant_runs, "heartbeat", denied)
    monkeypatch.setattr(assistant_runs, "HEARTBEAT_SECONDS", 0)
    asyncio.run(scenario())


def test_maintenance_requires_owner_and_cleanup_retries_independently(monkeypatch):
    recovery = Mock(side_effect=[TimeoutError, None])
    cleanup = Mock()
    monkeypatch.setattr(assistant_storage, "recover_interrupted", recovery)
    monkeypatch.setattr(quick_tracking_failures, "cleanup", cleanup)
    with pytest.raises(AccessDenied):
        assistant_db.maintain_assistants()
    token = current_owner.set(uuid4())
    try:
        with pytest.raises(TimeoutError):
            assistant_db.maintain_assistants()
        assistant_db.maintain_assistants()
    finally:
        current_owner.reset(token)
    assert recovery.call_count == cleanup.call_count == 2
