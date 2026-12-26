from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest

from app.db.session import get_engine


def draft(client):
    return {"creation_id": str(uuid4()), "title": "Evening review", "mode": "scheduled",
            "frequency": "daily", "start_date": client.get("/health").json()["today"],
            "cycle_limit": 1, "confirm_backfill": True}


def test_replay_after_lost_reply_reuses_series_and_task_but_distinct_drafts_can_match(client):
    body = draft(client)
    path = "/recurring-templates"
    first = client.post(path, json=body)
    assert first.status_code == 201, first.text
    saved = first.json()
    assert len(saved["current_tasks"]) == 1
    replay = client.post(path, json=body)
    assert replay.status_code == 201, replay.text
    assert replay.json()["id"] == saved["id"]
    assert replay.json()["current_tasks"] == saved["current_tasks"]
    assert client.post(path, json={**body, "title": "New title"}).status_code == 409
    assert [row["id"] for row in client.get(path).json()] == [saved["id"]]
    assert len(client.get("/tasks").json()["items"]) == 1
    second = client.post(path, json={**body, "creation_id": str(uuid4())})
    assert second.status_code == 201 and second.json()["id"] != saved["id"]


def test_simultaneous_retries_commit_once(client):
    if get_engine().dialect.name != "postgresql":
        pytest.skip("Needs two database connections")
    body = draft(client)
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: client.post("/recurring-templates", json=body), range(2)))
    assert [r.status_code for r in results] == [201, 201]
    assert results[0].json()["id"] == results[1].json()["id"]
    assert len(client.get("/tasks").json()["items"]) == 1
