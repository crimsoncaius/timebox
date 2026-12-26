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
from app.models.assistant import AssistantAttempt, AssistantNotification
from app.services import assistant_notifications as inbox
from app.services import assistant_storage, command_receipts, command_worker
from tests.test_assistant import isolated_assistant  # noqa: F401

URL = "/assistant/notifications"


def create(chat, text, *, ask=None, legacy=False, status="completed", result=None):
    key = str(uuid4())
    if not legacy:
        command_receipts.accept(
            key,
            chat,
            assistant.MessageRequest(
                run_id=key,
                message=text,
                background_v1=True,
                capabilities=["questions_v1"],
                screen={"page": "assistant"},
            ).model_dump(mode="json"),
            None,
        )
        if status == "queued":
            return key
        job = command_receipts.claim()
    with Session(get_engine()) as db:
        db.add(
            AssistantAttempt(
                run_id=key,
                conversation_id=chat,
                question=text,
                answer="Saved reply",
                status=status,
                model="fixture",
                tracking_result=result,
                context_inputs={
                    "ask_user": ask,
                    "question_origin": {
                        "request": text,
                        "screen": {"page": "assistant"},
                        "asked_at": utc_now().isoformat(),
                    },
                },
            )
        )
        db.commit()
    if not legacy:
        command_receipts.finish(job, [])
    return key


@pytest.fixture
def chat():
    key = str(uuid4())
    assistant_storage.create(key, ["questions_v1"])
    return key


def ref(row):
    return assistant.NotificationReference(id=row["id"], version=row["version"])


def test_delivery_and_read_are_distinct_and_clear_preserves_pending_and_planner(client, chat):
    result = create(chat, "Don't notify me")
    ask = create(chat, "Plan lunch", ask={"prompt": "When?", "kind": "time"})
    job = create(chat, "Queued", status="queued")
    command_receipts.delivered(result)
    snap = client.get(URL).raise_for_status().json()
    assert [n["id"] for n in snap["items"]] == [job, ask, result]
    assert [n["unread"] for n in snap["items"]] == [False, True, True]
    refs = [ref(n).model_dump(mode="json") for n in snap["items"]]
    read = client.post(URL, json={"action": "read", "items": refs}).raise_for_status().json()
    assert all(not n["unread"] for n in read["items"])
    assert read["items"][1]["section"] == "attention"
    assert read["revision"] > snap["revision"]
    assert client.post(URL, json={"action": "dismiss", "items": [refs[1]]}).status_code == 409
    assert client.post(URL, json={"action": "clear", "items": refs}).is_success
    assert [n["id"] for n in inbox.snapshot()["items"]] == [job, ask]
    assert command_receipts.receipts(result)["answer"] == "Saved reply"
    command_receipts.request_stop(job)
    assert inbox.snapshot()["items"][0]["id"] == ask


def test_upgrade_only_imports_current_questions_and_expiry_does_not_lose_untimed_prompts(chat, monkeypatch):
    create(chat, "Answered", legacy=True, ask={"prompt": "Which?", "kind": "text"})
    create(chat, "Old result", legacy=True)
    pending = create(chat, "Choose", legacy=True, ask={"prompt": "Which book?", "kind": "text"})
    recent = create(str_new_chat(), "Recent")
    assert {item["id"] for item in inbox.snapshot()["items"]} == {pending, recent}
    then = utc_now() + dt.timedelta(days=31)
    monkeypatch.setattr(inbox, "utc_now", lambda: then)
    items = inbox.snapshot()["items"]
    assert [item["id"] for item in items] == [pending]
    assert command_receipts.receipts(recent)["answer"] == "Saved reply"
    monkeypatch.setenv("TIMEBOX_NOTIFICATION_CENTRE", "0")
    assert not inbox.snapshot()["enabled"]
    assert command_receipts.enabled()


def str_new_chat():
    key = str(uuid4())
    assistant_storage.create(key, [])
    return key


def test_two_questions_answered_in_reverse_stay_on_their_original_entries(chat, monkeypatch):
    async def answer(*args, **kwargs):
        yield "text_delta", {"text": "Answered"}

    monkeypatch.setattr(assistant, "agent_events", answer)
    first = create(chat, "Gym", ask={"prompt": "When?", "kind": "text"})
    second = create(chat, "Read", ask={"prompt": "What?", "kind": "text"})
    items = inbox.snapshot()["items"]
    for key in [second, first]:
        original = next(item for item in items if item["id"] == key)
        new = uuid4()
        inbox.act("reply", [ref(original)], "Tomorrow", new, None)
        with pytest.raises(HTTPException, match="changed"):
            inbox.act("reply", [ref(original)], "Tomorrow", uuid4(), None)
        asyncio.run(command_worker.drain())
        assert command_receipts.get(str(new)).request["body"]["reply_to"] == key
        updated = inbox.snapshot()["items"]
        assert len(updated) == 2
        item = next(i for i in updated if i["id"] == key)
        assert item["run_id"] == str(new) and item["section"] == "recent", item
        assert item["unread"] and item["version"] > original["version"]
        assert item["title"] == original["title"]
        inbox.act("clear", [ref(original)], None, None, None)
        assert len(inbox.snapshot()["items"]) == 2


def test_reversal_from_another_client_replaces_actions_and_rejects_stale_undo(chat):
    key = create(chat, "Gym", result={"status": "recorded", "undo_available": True})
    original = inbox.snapshot()["items"][0]
    assert "undo" in original["actions"]
    with Session(get_engine()) as db:
        db.scalar(select(AssistantAttempt).where(AssistantAttempt.run_id == key)).tracking_result = {
            "status": "undone"
        }
        db.commit()
    with pytest.raises(HTTPException, match="changed"):
        inbox.act("undo", [ref(original)], None, None, None)
    (item,) = inbox.snapshot()["items"]
    assert item["status"] == "undone" and item["id"] == original["id"]
    assert "undo" not in item["actions"]
    with Session(get_engine()) as db:
        assert db.get(AssistantNotification, key).resolved_at


def test_question_expiry_and_age_are_based_on_the_action_not_the_poll(chat, monkeypatch):
    today = utc_now().date()
    ask = create(
        chat,
        "Lunch",
        ask={
            "kind": "time_range",
            "prompt": "Lunch time?",
            "draft": {
                "name": "Lunch",
                "date": str(today + dt.timedelta(days=2)),
                "start_minute": 720,
                "end_minute": 780,
            },
        },
    )
    (old,) = inbox.snapshot()["items"]
    assert old["id"] == ask and old["status"] == "question"
    later = utc_now() + dt.timedelta(days=4)
    monkeypatch.setattr(inbox, "utc_now", lambda: later)
    (expired,) = inbox.snapshot()["items"]
    assert expired["status"] == "expired" and "time has passed" in expired["detail"]
    assert "reply" not in expired["actions"] and "dismiss" in expired["actions"]
    with pytest.raises(HTTPException, match="changed"):
        inbox.act("reply", [ref(old)], "Noon", uuid4(), None)


def test_legacy_review_is_removed_from_attention_on_decision(chat):
    from app.models.assistant_domain import AssistantDomainProposal

    run = create(chat, "Habit review", legacy=True)
    proposal = str(uuid4())
    with Session(get_engine()) as db:
        db.add(
            AssistantDomainProposal(
                id=proposal,
                conversation_id=chat,
                run_id=run,
                kind="habit_ticks",
                applier="server",
                status="pending",
                review={"title": "Add one tick"},
                guards={},
                created_at=utc_now(),
                expires_at=utc_now() + dt.timedelta(days=1),
            )
        )
        db.commit()
    (row,) = inbox.snapshot()["items"]
    assert row["actions"] == ["review"]
    inbox.act("read", [ref(row)], None, None, None)
    with Session(get_engine()) as db:
        db.get(AssistantDomainProposal, proposal).status = "dismissed"
        db.commit()
    (updated,) = inbox.snapshot()["items"]
    assert updated["id"] == row["id"] and updated["status"] == "dismissed"
    assert updated["section"] == "recent" and updated["actions"] == ["dismiss"]


def test_upgrade_ignores_completed_phase_one_work(chat):
    from sqlalchemy import delete

    create(chat, "Earlier answer")
    key = create(chat, "Pending", ask={"kind": "text", "prompt": "When?"})
    with Session(get_engine()) as db:
        db.execute(delete(AssistantNotification))
        db.commit()
    assert [row["id"] for row in inbox.snapshot()["items"]] == [key]


def test_cancel_does_not_require_a_model_or_resurrect_the_question(chat, monkeypatch):
    key = create(chat, "Lunch", ask={"kind": "text", "prompt": "When?"})
    (row,) = inbox.snapshot()["items"]
    monkeypatch.setattr(
        assistant, "agent_events", lambda *args, **kwargs: pytest.fail("Model call for Cancel")
    )
    inbox.act("cancel", [ref(row)], None, uuid4(), None)
    asyncio.run(command_worker.drain())
    (cancelled,) = inbox.snapshot()["items"]
    assert cancelled["id"] == key and cancelled["title"] == "Lunch"
    assert cancelled["status"] == "cancelled" and not cancelled["unread"] and not cancelled["question"]


def test_late_first_poll_keeps_the_finish_time(chat, monkeypatch):
    create(chat, "Slow")
    finished = utc_now()
    monkeypatch.setattr(inbox, "utc_now", lambda: finished + dt.timedelta(days=31))
    assert not inbox.snapshot()["items"]
