import datetime as dt
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.routes import assistant
from app.core.config import get_settings
from app.db.session import get_engine
from app.models.assistant import AssistantAttempt
from app.services import assistant_storage
from app.services.assistant_presentation import text_schedule, validate_snapshot
from tests.test_assistant import decode, isolated_assistant, send  # noqa: F401
from tests.test_assistant_task_operations import confirm, draft


def test_history_list_is_paginated_in_stable_order_and_uses_preview(client):
    path = "/assistant/conversations"
    keys = [client.post(path).json()["conversation_id"] for _ in range(3)]
    # Older records defaulted to seconds on SQLite. A page cursor must still
    # exclude itself and use the ID as a stable tie-breaker for those records.
    with Session(get_engine()) as db:
        db.execute(text("UPDATE assistant_conversations SET created_at = '2026-09-25 12:00:00'"))
        db.commit()
    for question in ["  First   question ", "More details"]:
        assistant_storage.begin(keys[0], str(uuid4()), question, "fake")

    expected = sorted(keys, reverse=True)
    first = client.get(path, params={"limit": 2}).json()
    second = client.get(path, params={"limit": 2, "before": first["next_before"]}).json()
    rows = first["items"] + second["items"]
    assert [item["conversation_id"] for item in rows] == expected
    assert second["next_before"] is None
    item = next(item for item in rows if item["conversation_id"] == keys[0])
    assert (item["title"], item["preview"]) == ("First question", "More details")
    assert dt.datetime.fromisoformat(item["updated_at"]).tzinfo == dt.UTC
    assert client.get(path, params={"limit": 0}).status_code == 422


def test_restore_closed_transcript_and_resume_with_acknowledged_context(client, monkeypatch):
    seen = []

    async def fake(messages, snapshots=None):
        seen.extend(message.content for message in messages)
        yield "text_delta", {"text": "Follow-up answer"}

    monkeypatch.setattr(assistant, "agent_events", fake)
    path = "/assistant/conversations"
    key = client.post(path).json()["conversation_id"]
    completed, incomplete = str(uuid4()), str(uuid4())
    for run, question, answer, status in [
        (completed, "Saved starting question", "Saved answer", "completed"),
        (incomplete, "Unfinished question", "Partial answer", "interrupted"),
    ]:
        assistant_storage.begin(key, run, question, "fake")
        assistant_storage.capture(run, answer, {}, None, status)
    uri = f"{path}/{key}"
    assert client.delete(uri).status_code == 204
    assert send(client, key).status_code == 410
    saved = client.get(uri).json()
    assert saved["closed_at"]
    assert [(a["run_id"], a["status"], a["answer"]) for a in saved["attempts"]] == [
        (completed, "completed", "Saved answer"), (incomplete, "interrupted", "Partial answer"),
    ]
    assert not saved["attempts"][0]["acknowledged"]
    reopened = client.post(f"{uri}/resume").json()
    assert reopened["closed_at"] is None
    assert reopened["attempts"] == saved["attempts"]
    assert client.post(f"{uri}/runs/{completed}/ack").status_code == 204
    assert decode(send(client, key))[-1][0] == "completed"
    assert "Saved starting question" in seen
    assert "Unfinished question" not in seen
    assert client.get(f"{path}/{uuid4()}").status_code == 404


def test_history_card_and_proposal_state_are_public_and_remain_after_close(client):
    path = "/assistant/conversations"
    key = client.post(path).json()["conversation_id"]
    applied = draft([{"op": "create_task", "ref": "task", "title": "Saved task", "description": "PRIVATE DESCRIPTION"}], conversation=key)
    assert confirm(applied)[0] == 200
    pending = draft([{"op": "create_task", "ref": "task", "title": "Unsaved task"}], conversation=key)
    card = validate_snapshot({
        "schema_version": 2, "snapshot_id": str(uuid4()), "date": "2026-09-25",
        "reporting_timezone": "UTC", "read_at": "2026-09-25T12:00:00+00:00",
        "lane": "planned", "group_by": "blocks", "task_type": None,
        "recurring_not_materialized": False, "actual_unavailable_reason": None,
        "blocks": [{
            "id": 1, "lane": "planned", "start_at": "2026-09-25T12:00:00+00:00",
            "end_at": "2026-09-25T13:00:00+00:00", "running": False,
            "duration_minutes": 60, "minutes_in_date": 60, "name": "Public Block",
            "task_type": "Work", "task_id": None, "task_title": None, "planned_block_id": None,
            "supporting_note": "PRIVATE NOTE",
        }],
    })
    run = str(uuid4())
    assistant_storage.begin(key, run, "Show the schedule", "fake")
    assistant_storage.capture(run, text_schedule(card) + "One block.", {card["snapshot_id"]: card}, card, "completed")
    uri = f"{path}/{key}"
    response = client.get(uri)
    assert "PRIVATE" not in response.text
    first, second, last = response.json()["attempts"]
    assert first["task_proposals"][0]["result"]["status"] == "applied"
    assert second["task_proposals"][0]["review"]["status"] == "suspended"
    assert second["task_proposals"][0]["review"]["proposal_id"] == pending["proposal_id"]
    assert last["answer"] == "One block."
    assert last["cards"][0]["blocks"][0]["name"] == "Public Block"
    assert "supporting_note" not in last["cards"][0]["blocks"][0]
    client.delete(uri)
    restored = client.post(f"{uri}/resume").json()["attempts"]
    assert restored[0]["task_proposals"][0]["result"] == first["task_proposals"][0]["result"]
    assert restored[1]["task_proposals"][0]["review"]["status"] == "cancelled"


def test_tracking_history_only_reports_the_state_the_server_knows(client):
    key = client.post("/assistant/conversations").json()["conversation_id"]
    run = str(uuid4())
    assistant_storage.begin(key, run, "Stop tracking", "fake")
    now = dt.datetime.now(dt.UTC)
    assistant_storage.capture(run, "", {}, None, "completed", proposal={
        "schema_version": 1, "proposal_id": str(uuid4()), "action": "stop", "task_types": [],
        "block_name": None, "at": None, "proposed_at": now.isoformat(),
        "expires_at": (now + dt.timedelta(minutes=15)).isoformat(), "reporting_timezone": "UTC",
    })
    uri = f"/assistant/conversations/{key}"
    assert client.get(uri).json()["attempts"][0]["tracking_proposal_status"] == "confirmation_unknown"
    with Session(get_engine()) as db:
        row = db.query(AssistantAttempt).filter_by(run_id=run).one()
        row.tracking_result = {"status": "recorded", "name": "Workout"}
        db.commit()
    assert client.get(uri).json()["attempts"][0]["tracking_proposal_status"] == "recorded"


def test_history_uses_the_existing_api_key_boundary(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "api_key", "test-history-key")
    path = "/assistant/conversations"
    auth = {"X-API-Key": "test-history-key"}
    key = client.post(path, headers=auth).json()["conversation_id"]
    assert client.get(path).status_code == 401
    assert client.get(f"{path}/{key}").status_code == 401
    assert client.post(f"{path}/{key}/resume").status_code == 401
    assert client.get(f"{path}/{key}", headers=auth).status_code == 200
