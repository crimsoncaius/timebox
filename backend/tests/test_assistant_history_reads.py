import asyncio
import datetime as dt
import json

import pytest
from sqlalchemy.orm import Session

from app.db.session import get_engine
from app.models.activity import ActivityState
from app.models.change_history import ChangeHistory
from app.services import assistant_history_reads as reads
from app.services import assistant_reviews
from tests.test_assistant_reviews import request
from tests.test_change_history import history
from tests.test_completion_api import _task
from tests.test_quick_failures import report
from tests.test_quick_tracking import execute, interpreted


def invoke(**arguments):
    result = asyncio.run(reads.read_change_history_tool.ainvoke(arguments))
    return json.loads(result) if isinstance(result, str) else result


def test_history_pages_by_task_and_source_in_reporting_zone(client):
    assert reads.read_change_history_tool.name == "read_change_history"
    assert invoke()["items"] == []
    with Session(get_engine()) as db:
        assert db.get(ActivityState, 1) is None
        db.add(ActivityState(reporting_timezone="Asia/Singapore"))
        db.commit()

    task = _task(client, "Draft", description="Private context")
    for title in ("Revision", "Final"):
        _task(client, "Unrelated")
        assert client.patch(f"/tasks/{task['id']}", headers={"X-Timebox-Source": "mcp"},
                            json={"title": title, "description": f"Private {title}"}).is_success
    ledger = history(client)
    filters = dict(task_id=task["id"], source="mcp", order="oldest", limit=1)
    first = invoke(**filters)
    assert first["reporting_timezone"] == "Asia/Singapore"
    assert dt.datetime.fromisoformat(first["read_at"]).tzinfo
    assert first["items"][0]["occurred_at"].endswith("+08:00")
    assert "Revision" in first["items"][0]["summary"]
    assert first["next_before"] is not None
    second = invoke(**filters, before=first["next_before"])
    assert "Final" in second["items"][0]["summary"]
    assert second["next_before"] is None
    assert invoke(task_id=task["id"], source="mcp")["items"] == second["items"] + first["items"]
    assert "Description changed" in str(second) and "Private" not in str([first, second])
    assert history(client) == ledger


def test_needs_review_includes_all_ledger_sources_without_raw_payloads(client):
    run = request()
    assistant_reviews.execute_run(run)
    failure = report(status="uncertain", command="Sensitive speech", reason="Sensitive reason")
    assert client.post("/assistant/quick-failures", json=failure).is_success
    assert client.post("/tasks", headers={"X-Timebox-Source": "mcp"}, json={"title": "Draft"}).is_success
    _task(client, "Manual")
    ledger = history(client)

    pending = invoke(view="needs_review", limit=2)
    rest = invoke(view="needs_review", limit=2, before=pending["next_before"])
    rows = pending["items"] + rest["items"]
    assert [row["source"] for row in rows] == ["mcp", "quick_tracking", "assistant"]
    assert all(row["review_status"] == "needs_review" for row in rows)
    assert rows[1]["attempt_status"] == "uncertain"
    assert "Workout" in str(rows[2])
    for private in ("Going to the gym", "Sensitive", run, failure["id"], failure["device_id"], "review_id"):
        assert private not in str(rows)
    assert invoke(view="reviewed_receipts")["items"] == []
    assert history(client) == ledger

    receipt = assistant_reviews.listing()["items"][0]
    assistant_reviews.acknowledge([{"id": receipt["id"], "revision": receipt["revision"]}])
    assert client.post(f"/assistant/quick-failures/{failure['id']}/dismiss").is_success
    assert client.post(f"/change-history/{ledger[1]['id']}/acknowledge").is_success
    assert invoke(view="needs_review")["items"] == []
    assert invoke(view="reviewed_receipts")["items"] == [dict(rows[2], review_status="reviewed")]


def test_matching_receipt_replaces_uncertain_attempt(client, monkeypatch):
    result = interpreted(monkeypatch)
    failure = report(status="uncertain", request_ids=[result["request_id"]])
    assert client.post("/assistant/quick-failures", json=failure).is_success
    execute(result, "start", 1)
    (item,) = invoke(view="needs_review")["items"]
    assert item["source"] == "quick_tracking" and item["attempt_status"] is None
    assert result["request_id"] not in str(item)


def test_bounded_scan_preserves_cursor_on_empty_filtered_page(monkeypatch):
    monkeypatch.setattr(reads, "MAX_SCAN", 2)
    with Session(get_engine()) as db:
        for source in ("mcp", "manual", "assistant"):
            db.add(ChangeHistory(source=source, occurred_at=dt.datetime.now(dt.UTC),
                                 summary="Title" * 100, details=["Detail" * 100] * 20))
        db.commit()
    first = invoke(view="needs_review")
    assert not first["items"] and first["next_before"] is not None
    last = invoke(view="needs_review", before=first["next_before"])
    assert last["next_before"] is None
    (item,) = last["items"]
    assert item["truncated"] and item["detail_count"] == 20
    assert len(item["details"]) == reads.MAX_DETAILS
    assert all(len(text) == reads.MAX_TEXT for text in [item["summary"], *item["details"]])
    assert invoke()["items"][0]["review_status"] == "confirmed"


@pytest.mark.parametrize("arguments", [
    {"source": "unknown"}, {"view": "commands"}, {"order": "invalid"}, {"task_id": True},
    {"before": -1}, {"before": 2**63}, {"limit": 0}, {"limit": 11}, {"include_text": True},
])
def test_invalid_history_filters_are_rejected(arguments):
    assert "error" in invoke(**arguments)
