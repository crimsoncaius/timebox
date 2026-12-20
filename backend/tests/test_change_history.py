import datetime as dt

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.db.session import get_engine
from app.models.battle_plan import Task
from app.services import assistant_reviews
from app.services.change_history import capture
from tests.test_activity_api import command
from tests.test_activity_api import tracking as tracking
from tests.test_assistant_reviews import request
from tests.test_assistant_task_operations import confirm, draft
from tests.test_completion_api import _planned_block, _task, _task_type
from tests.test_history_tracking import saved_proposal
from tests.test_quick_failures import report
from tests.test_quick_tracking import execute, interpreted


def history(client, **params):
    response = client.get("/change-history", params=params)
    assert response.status_code == 200, response.text
    return response.json()["items"]


def test_first_external_block_on_an_empty_date_requires_review(client):
    path = "/days/2099-05-01/blocks"
    data = {"name": "Review notes", "start_minute": 540, "end_minute": 570, "task_type_id": None}
    result = client.post(path, headers={"X-Timebox-Source": "mcp"}, json=data)
    assert result.is_success, result.text
    [entry] = history(client, needs_review=True)
    assert entry["source"] == "mcp" and "Review notes" in entry["summary"]
    assert client.post(f"/change-history/{entry['id']}/acknowledge").is_success
    assert not history(client, needs_review=True)
    assert history(client, source="mcp")[0]["id"] == entry["id"]


def test_rolled_back_nested_writes_do_not_hide_committed_changes(client):
    with Session(get_engine()) as db:
        capture(db, "mcp")
        task = Task(title="Original")
        db.add(task)
        db.flush()
        nested = db.begin_nested()
        task.title = "Discarded"
        db.flush()
        nested.rollback()
        db.commit()
        db.execute(update(Task).where(Task.id == task.id).values(title="Revised"))
        db.commit()
    edited, created = history(client)
    assert created["source"] == "mcp" and "Original" in created["summary"]
    assert edited["source"] == "manual" and "Revised" in edited["summary"]
    assert "Discarded" not in str([edited, created])


def test_manual_changes_are_stable_private_and_page_by_task(client):
    task = _task(client, "First draft", description="Private description")
    path = f"/tasks/{task['id']}"
    assert client.patch(path, json={"title": "Final draft"}).is_success
    assert client.patch(path, json={"title": "Final draft"}).is_success
    assert client.patch(path, json={"title": ""}).is_error
    client.get("/tasks")
    client.get("/days/2030-01-01")
    rows = history(client)
    assert len(rows) == 2
    assert "First draft" in str(rows[0]) and "Final draft" in str(rows[0])
    assert "Final draft" not in str(rows[1]) and "Private description" not in str(rows)
    assert all(row["source"] == "manual" and not row["needs_review"] for row in rows)
    assert dt.datetime.fromisoformat(rows[0]["occurred_at"]).tzinfo
    page = client.get("/change-history?limit=1").json()
    assert page["items"] == rows[:1]
    _task(client, "Other task")
    assert history(client, before=page["next_before"]) == rows[1:]
    assert history(client, task_id=task["id"]) == rows
    assert rows[1]["details"] == []
    assert client.patch(
        path, json={"description": "Private revision"}, headers={"X-Timebox-Source": "mcp"}
    ).is_success
    (change,) = history(client, needs_review=True)
    assert change["details"] == ["Description changed."]
    assert "Private" not in str(change)
    assert client.post(f"/change-history/{rows[0]['id']}/acknowledge").status_code == 404


def test_source_and_order_apply_before_paging_within_task(client):
    task = _task(client, "First draft")
    for title in ["Second draft", "Final draft"]:
        _task(client, "Unrelated")
        assert client.patch(
            f"/tasks/{task['id']}", json={"title": title}, headers={"X-Timebox-Source": "mcp"}
        ).is_success
    latest, earlier, original = history(client, task_id=task["id"])
    assert history(client, task_id=task["id"], source="manual") == [original]
    for order, expected in [("newest", [latest, earlier]), ("oldest", [earlier, latest])]:
        params = dict(task_id=task["id"], source="mcp", order=order, limit=1)
        first = client.get("/change-history", params=params).json()
        second = client.get("/change-history", params={**params, "before": first["next_before"]}).json()
        assert first["items"] + second["items"] == expected
        assert second["next_before"] is None
    assert history(client, source="mcp", order="oldest") == [earlier, latest]
    assert client.get("/change-history?order=invalid").status_code == 422
    assert client.get("/change-history?source=invalid").status_code == 422


def test_agent_completion_groups_its_effects_and_acknowledges_once(client):
    task = _task(client, "Draft")
    _planned_block(client, "2099-05-01", task, _task_type(client), name="Writing time")
    prior = history(client)
    response = client.post(f"/tasks/{task['id']}/complete", headers={"X-Timebox-Source": "mcp"})
    assert response.is_success, response.text
    entry, *others = history(client)
    assert others == prior
    assert "Draft" in str(entry) and "Writing time" in str(entry)
    assert entry["source"] == "mcp" and entry["needs_review"]
    assert history(client, needs_review=True) == [entry]
    for _ in range(2):
        assert client.post(f"/change-history/{entry['id']}/acknowledge").status_code == 204
    assert history(client, needs_review=True) == []
    assert history(client, status="reviewed") == [dict(entry, needs_review=False)]
    assert history(client, status="needs_review") == []
    assert history(client) == [dict(entry, needs_review=False), *prior]


def test_confirmed_batch_is_one_entry_even_after_retry(client):
    proposal = draft(
        [
            {"op": "create_task", "ref": "parent", "title": "Presentation"},
            {"op": "add_subtask", "ref": "child", "parent": {"ref": "parent"}, "title": "Slides"},
        ]
    )
    assert history(client) == []
    assert confirm(proposal)[0] == confirm(proposal)[0] == 200
    (entry,) = history(client)
    assert entry["source"] == "assistant" and not entry["needs_review"]
    assert "Presentation" in str(entry) and "Slides" in str(entry)


def test_tracking_receipts_keep_their_own_review_state(client, monkeypatch):
    run = request()
    result = assistant_reviews.execute_run(run)
    assert assistant_reviews.execute_run(run) == result
    (entry,) = history(client)
    assert entry["source"] == "assistant" and entry["needs_review"]
    assert entry["review_id"] == result["review_id"]
    assert "Workout" in str(entry["details"])
    assert "Going to the gym" not in str(entry)
    row = assistant_reviews.listing()["items"][0]
    assistant_reviews.acknowledge([{"id": row["id"], "revision": row["revision"]}])
    assert history(client) == [dict(entry, needs_review=False)]
    execute(interpreted(monkeypatch, action="stop", minutes=0), "stop", 1)
    quick, previous = history(client)
    assert quick["source"] == "quick_tracking" and quick["needs_review"]
    assert quick["review_id"] != previous["review_id"]
    assert history(client, status="reviewed", limit=1) == [previous]
    assert history(client, status="needs_review") == [quick]
    assert history(client, status="reviewed", source="quick_tracking") == []
    assert "Workout" in str(quick["details"])


def test_journal_change_survives_retry_without_conflicts_or_notes(tracking):
    initial = tracking.get("/activity").json()
    body = command(initial, "start", name="Writing", assistant_proposal_id=saved_proposal("track"))
    for _ in range(2):
        saved = tracking.post("/activity/commands", json=body)
        assert saved.is_success, saved.text
    # A named Assistant start enables reconciliation. At equal action times
    # "web" sorts after "other" and retains the entire interval.
    older = tracking.post("/activity/commands", json=command(initial, "start", device="other")).json()
    assert older["acknowledgement"]["outcome"] == "superseded"
    assert older["current"] == saved.json()["current"]
    assert len(history(tracking)) == 1
    stop = tracking.post("/activity/commands", json=command(older, "stop", sequence=2))
    assert stop.json()["acknowledgement"]["outcome"] == "applied"
    stopped, started = history(tracking)
    assert started["source"] == "assistant" and not started["needs_review"]
    assert stopped["source"] == "manual" and "Writing" in str(stopped)
    assert "Writing" in str(started) and "still running" in str(started)


def test_receipt_supersedes_uncertain_attempt_in_feed(client, monkeypatch):
    result = interpreted(monkeypatch)
    body = report(status="uncertain", request_ids=[result["request_id"]])
    assert client.post("/assistant/quick-failures", json=body).is_success
    execute(result, "start", 1)
    (entry,) = history(client)
    assert entry["review_id"] and entry["needs_review"] and entry["source"] == "quick_tracking"


def test_uncertain_attempt_does_not_claim_a_recording_or_copy_speech(client):
    body = report(status="uncertain", command="Sensitive phrase", reason="Sensitive failure")
    for _ in range(2):
        assert client.post("/assistant/quick-failures", json=body).is_success
    (entry,) = history(client)
    assert entry["source"] == "quick_tracking" and entry["needs_review"]
    assert "uncertain" in entry["summary"].lower() and "Sensitive" not in str(entry)
    assert entry["attempt_status"] == "uncertain"
    assert client.post(f"/assistant/quick-failures/{body['id']}/dismiss").is_success
    assert not history(client)[0]["needs_review"]


def test_failed_status_includes_dismissed_failures_but_not_uncertain_attempts(client):
    failed = report()
    for body in [failed, report(status="uncertain")]:
        assert client.post("/assistant/quick-failures", json=body).is_success
    uncertain, failure = history(client)
    assert history(client, status="failed", limit=1) == [failure]
    assert history(client, status="needs_review", order="oldest") == [failure, uncertain]
    assert client.post(f"/assistant/quick-failures/{failed['id']}/dismiss").is_success
    assert history(client, status="needs_review") == [uncertain]
    assert history(client, status="failed") == [dict(failure, needs_review=False)]
    assert history(client, status="reviewed") == []
    assert client.get("/change-history?status=invalid").status_code == 422
