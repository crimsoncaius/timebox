import asyncio
from uuid import uuid4

from sqlalchemy.orm import Session

from app.api.routes import assistant
from app.db.session import get_engine
from app.services import assistant_permissions, command_worker
from app.services import command_receipts as store
from tests.test_assistant import isolated_assistant  # noqa: F401
from tests.test_command_receipts import command, enqueue


def submit(chat, body, message):
    return enqueue(chat, body.model_copy(update={"run_id": uuid4(), "message": message}))


def test_bounded_claims_dependency_bypass_and_rollback_switch(client, monkeypatch):
    chat, body = command()
    jobs = [
        submit(chat, body, msg)
        for msg in ["Create Japan Trip", "Add flights to it", "How long?", "Read today", "Read tomorrow"]
    ]
    assert jobs[1].request["parent"] == jobs[0].run_id
    assert [store.claim().run_id for _ in range(3)] == [jobs[i].run_id for i in (0, 2, 3)]
    assert store.claim() is None
    monkeypatch.setenv("TIMEBOX_ASSISTANT_CONCURRENCY", "1")
    assert store.claim() is None
    path = f"/assistant/conversations/{chat}"
    entries = client.get(path).raise_for_status().json()["attempts"]
    assert [item["run_id"] for item in entries] == [job.run_id for job in jobs]
    assert client.get("/assistant/conversations").json()["items"][0]["active"]
    assert client.post(path + "/control", json={"action": "archive"}).is_success
    assert client.get("/assistant/conversations").json()["items"] == []
    assert client.get("/assistant/conversations?archived=true").json()["items"][0]["active"]
    assert client.post(path + "/control", json={"action": "delete"}).status_code == 409
    assert not store.get(jobs[0].run_id).stop_requested
    assert client.post(path + "/control", json={"action": "delete", "confirmed": True}).is_success
    assert store.get(jobs[0].run_id).stop_requested
    assert store.get(jobs[1].run_id).status == "stopped"
    assert client.get(path).status_code == 404


def test_queue_edit_is_versioned_original_retry_is_idempotent_and_failed_group_cancels(client, monkeypatch):
    monkeypatch.setattr(command_worker, "wake", lambda: None)
    chat, body = command()
    a = submit(chat, body, "Create Japan Trip")
    b = submit(chat, body, "Add tickets to it")
    path = "/assistant/notifications"

    def ref(key):
        item = next(i for i in client.get(path).json()["items"] if i["run_id"] == key)
        return {"id": item["id"], "version": item["version"]}

    edit = {"action": "edit", "items": [ref(b.run_id)], "message": "Add flights to it"}
    assert client.post(path, json=edit).is_success
    assert client.post(path, json=edit).status_code == 409
    assert store.accept(b.run_id, chat, b.request["body"], None).request["body"]["message"] == edit["message"]
    claimed = store.claim()
    store.finish(claimed, [], "Could not save")
    assert store.claim() is None
    assert client.post(path, json={"action": "cancel_group", "items": [ref(a.run_id)]}).is_success
    assert store.get(b.run_id).status == "stopped"


def test_preferences_intersection_and_pause(client):
    chat, body = command()
    path = "/assistant/preferences"
    assert client.get(path).json()["mode"] == "automatic"
    change = {"mode": "custom", "categories": ["edit"], "version": 0}
    assert client.post(path, json=change).is_success
    assert client.post(path, json=change).status_code == 409
    job = enqueue(chat, body)
    assert job.request["allowed"] == ["edit"]
    assert client.post(path, json={"mode": "automatic", "version": 1}).is_success
    with Session(get_engine()) as db:
        assert not assistant_permissions.allows(db, job.run_id, "create")
        assert assistant_permissions.allows(db, job.run_id, "edit")
    assert client.post(path, json={"pause": True, "version": 2}).json()["paused_until"]
    with Session(get_engine()) as db:
        assert not assistant_permissions.allows(db, job.run_id, "edit")
    assert client.post(path, json={"pause": False, "version": 3}).is_success
    assert client.post(f"/assistant/conversations/{chat}/control", json={"action": "ask"}).is_success
    with Session(get_engine()) as db:
        assert not assistant_permissions.allows(db, job.run_id, "edit")
    assert not submit(chat, body, "Create task").request["allowed"]


def test_same_thread_late_answer_and_independent_context(monkeypatch):
    async def scenario():
        release, first, second = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def respond(messages, *args, **kwargs):
            if messages[-1].content == "First":
                first.set()
                await release.wait()
                yield "text_delta", {"text": "A"}
            else:
                assert not any(m.content == "First" for m in messages)
                second.set()
                yield "text_delta", {"text": "B"}

        monkeypatch.setattr(assistant, "agent_events", respond)
        chat, body = command()
        a = submit(chat, body, "First")
        command_worker.wake()
        await asyncio.wait_for(first.wait(), 4)
        b = submit(chat, body, "Second")
        command_worker.wake()
        await asyncio.wait_for(second.wait(), 4)
        for _ in range(60):
            if store.get(b.run_id).finished_at:
                break
            await asyncio.sleep(0.025)
        assert store.receipts(b.run_id)["answer"] == "B"
        assert store.get(a.run_id).status == "running"
        release.set()
        await asyncio.wait_for(asyncio.gather(*command_worker._workers.values()), 4)
        assert store.receipts(a.run_id)["answer"] == "A"

    asyncio.run(scenario())


def test_ambiguous_correction_is_a_question_and_never_guesses():
    chat, body = command()
    submit(chat, body, "Schedule gym")
    submit(chat, body, "Schedule dinner")
    correction = submit(chat, body, "Actually make it 7")
    assert correction.request["clarify"] and not correction.request["context"]
