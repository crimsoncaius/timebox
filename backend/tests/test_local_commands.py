import datetime as dt
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.db.session import get_engine
from app.models.assistant import AssistantCommand
from app.services import assistant_notifications as inbox
from app.services import command_receipts, command_worker, local_commands
from tests.test_assistant import isolated_assistant  # noqa: F401
from tests.test_assistant_notifications import chat, create, ref  # noqa: F401


def submission(client, chat, monkeypatch, text="Add Task buy milk"):
    monkeypatch.setattr(command_worker, "wake", lambda: None)
    anchor = client.get("/assistant/notifications").json()["anchor"]
    return dict(
        body=dict(
            run_id=str(uuid4()),
            conversation_id=chat,
            message=text,
            capabilities=["account_policy_v1"],
            tracking_mode="account",
        ),
        capture=dict(
            version=1, anchor=anchor, captured_at=anchor["server_time"], checked_at=anchor["server_time"]
        ),
    )


URL = "/assistant/commands/reconcile"


def test_lost_acceptance_original_wins(client, chat, monkeypatch):
    body = submission(client, chat, monkeypatch)
    response = client.post(URL, json=body).raise_for_status().json()
    assert response["state"] == "accepted"
    body["body"]["message"] = "Offline edit after acknowledgement lost"
    body["capture"]["anchor"]["timezone"] = "Pacific/Honolulu"
    assert client.post(URL, json=body).json()["state"] == "accepted"
    job = command_receipts.claim()
    assert job.run_id == body["body"]["run_id"]
    assert job.request["body"]["message"] == "Add Task buy milk"
    assert job.request["allowed"] == []
    assert command_receipts.claim() is None
    body["capture"]["anchor"]["owner"] = "other"
    assert client.post(URL, json=body).status_code == 403


@pytest.mark.parametrize(
    "text,state",
    [
        ("What is next today?", "expired"),
        ("Move lunch to tomorrow", "review"),
        ("Add Task buy milk", "accepted"),
        ("Start tracking", "review"),
        ("Delete my first task", "review"),
    ],
)
def test_reconnect_next_day(client, chat, monkeypatch, text, state):
    body = submission(client, chat, monkeypatch, text)
    later = dt.datetime.fromisoformat(body["capture"]["captured_at"]) + dt.timedelta(days=1)
    monkeypatch.setattr(local_commands, "utc_now", lambda: later)
    body["capture"]["checked_at"] = later.isoformat()
    assert client.post(URL, json=body).raise_for_status().json()["state"] == state


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Show my plan for tomorrow", "accepted"),
        ("What is on my schedule?", "accepted"),
        ("Show my plan and move lunch", "review"),
        ("Plan a meeting in 5 minutes", "review"),
    ],
)
def test_read_after_short_outage(client, chat, monkeypatch, text, expected):
    body = submission(client, chat, monkeypatch, text)
    capture = body["capture"]
    now = dt.datetime.fromisoformat(capture["captured_at"]).replace(hour=12)
    capture["anchor"]["server_time"] = capture["captured_at"] = now.isoformat()
    later = now + dt.timedelta(minutes=3)
    monkeypatch.setattr(local_commands, "utc_now", lambda: later)
    capture["checked_at"] = later.isoformat()
    assert client.post(URL, json=body).raise_for_status().json()["state"] == expected


def test_changed_timer_upgrade_and_skew(client, chat, monkeypatch):
    data = submission(client, chat, monkeypatch, "Stop tracking")
    capture = data["capture"]
    capture["version"] = 2
    assert "version" in client.post(URL, json=data).json()["reason"]
    capture["version"] = 1
    capture["anchor"]["cursor"] += 1
    assert "Activity" in client.post(URL, json=data).json()["reason"]
    capture["checked_at"] = "2044-02-01T00:00:00Z"
    assert "clock" in client.post(URL, json=data).json()["reason"]
    assert command_receipts.claim() is None


def test_group_revalidates_each_member(client, chat):
    for i in range(3):
        create(chat, f"Failure {i}", status="queued")
        command_receipts.finish(command_receipts.claim(), [], "Temporary service failure")
    rows = inbox.snapshot()["items"]
    assert len(rows) == 3 and all("retry_all" in row["actions"] for row in rows)
    inbox.act("resolve", [ref(rows[0])], None, None, None)
    with pytest.raises(HTTPException):
        inbox.act("retry_all", list(map(ref, rows)), None, None, None)
    assert not command_receipts.claim()
    inbox.act("retry_all", list(map(ref, inbox.snapshot()["items"])), None, None, None)
    assert {command_receipts.claim().request["body"]["message"] for _ in range(2)} == {
        r["title"] for r in rows[1:]
    }
    assert not command_receipts.claim()


@pytest.mark.parametrize(
    "error,action",
    [
        ("unknown save", "check_status"),
        ("provider disconnected", "use_provider"),
        ("data changed", "revise"),
        ("15-minute limit reached", "revise"),
        ("unsupported", "revise"),
    ],
)
def test_only_safe_recovery_is_offered(client, chat, error, action):
    key = create(chat, "Original", status="queued")
    command_receipts.finish(command_receipts.claim(), [], error)
    (item,) = inbox.snapshot()["items"]
    assert action in item["actions"] and "retry" not in item["actions"]
    if action == "use_provider":
        with pytest.raises(HTTPException):
            inbox.act(action, [ref(item)], "another-provider", uuid4(), None)
        inbox.act(action, [ref(item)], item["recovery"]["provider"], uuid4(), None)
        assert command_receipts.claim().request["allowed"] == []
    with Session(get_engine()) as db:
        assert db.get(AssistantCommand, key).status == "interrupted"


def test_retry_spends_only_remaining_execution_budget(client, chat):
    key = create(chat, "Original", status="queued")
    command_receipts.finish(command_receipts.claim(), [], transient=True, elapsed=875)
    resumed = command_receipts.claim()
    assert resumed.request["active_seconds"] == 875
    command_receipts.finish(resumed, [], transient=True, elapsed=25)
    assert command_receipts.claim() is None
    assert command_receipts.get(key).error == command_receipts.LIMIT_MESSAGE
    assert inbox.snapshot()["items"][0]["recovery"]["label"] == "Review and retry"
