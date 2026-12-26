"""Quota edits and Task operations must preserve independent Session Task changes."""

import datetime as dt

import pytest


def quota(client, count=2, **changes):
    today = client.get("/health").json()["today"]
    body = dict(title="Practice", mode="quota", frequency="daily", interval=1,
                quota_count=count, start_date=today, track_as_habit=True)
    created = client.post("/recurring-templates", json={**body, **changes})
    created.raise_for_status()
    series = created.json()
    tasks = client.get("/tasks", params={"planning_date": series["start_date"]})
    tracker = next(t for t in tasks.json()["items"] if t["recurring_template_id"] == series["id"])
    return series, tracker


def test_restoring_parent_leaves_independent_subtask_in_trash(client):
    parent = client.post("/tasks", json={"title": "Trip"}).json()["id"]
    first, second = [client.post("/tasks", json={"parent_id": parent, "title": title}).json()["id"]
                     for title in ("Pass", "Bag")]
    client.post(f"/subtasks/{second}/check").raise_for_status()
    client.delete(f"/tasks/{first}").raise_for_status()
    client.delete(f"/tasks/{parent}").raise_for_status()
    client.post(f"/tasks/{parent}/restore").raise_for_status()
    saved = client.get(f"/tasks/{parent}").json()
    assert [(t["id"], t["checked"]) for t in saved["subtasks"]] == [(second, True)]
    client.post(f"/tasks/{first}/restore").raise_for_status()
    assert len(client.get(f"/tasks/{parent}").json()["subtasks"]) == 2


def test_tracker_rejects_ordinary_subtasks(client):
    _, tracker = quota(client)
    response = client.post("/tasks", json={"parent_id": tracker["id"], "title": "Pack bag"})
    assert response.status_code == 422
    assert client.get(f"/tasks/{tracker['id']}").json()["session_tasks"] == tracker["session_tasks"]


def test_completed_session_trash_and_restore_derive_status_before_list_refresh(client):
    _, tracker = quota(client)
    a, b = tracker["session_tasks"]
    parent = f"/tasks/{tracker['id']}"
    client.post(f"/tasks/{a['id']}/complete").raise_for_status()
    client.delete(f"/tasks/{a['id']}").raise_for_status()
    assert client.get(parent).json()["status"] == "open"
    client.post(f"/tasks/{b['id']}/complete").raise_for_status()
    client.post(f"/tasks/{a['id']}/restore").raise_for_status()
    assert client.get(parent).json()["status"] == "completed"


def test_retrying_restore_cannot_revive_removed_surplus(client):
    series, tracker = quota(client, 1)
    path = f"/habits/{series['id']}/days/{series['start_date']}"
    parent = f"/tasks/{tracker['id']}"
    client.delete(parent).raise_for_status()
    client.post(parent + "/restore").raise_for_status()
    for _ in range(2):
        client.post(path).raise_for_status()
    client.delete(path).raise_for_status()
    client.post(parent + "/restore").raise_for_status()
    assert len(client.get(parent).json()["session_tasks"]) == 1


def test_reopen_cannot_turn_surplus_into_unplanned_work(client):
    series, tracker = quota(client, 1)
    path = f"/habits/{series['id']}/days/{series['start_date']}"
    for _ in range(2):
        client.post(path).raise_for_status()
    parent = f"/tasks/{tracker['id']}"
    extra = client.get(parent).json()["session_tasks"][1]
    assert client.post(f"/tasks/{extra['id']}/reopen").status_code == 422
    assert client.get(f"/tasks/{extra['id']}").json()["status"] == "completed"
    client.delete(path).raise_for_status()
    assert len(client.get(parent).json()["session_tasks"]) == 1


@pytest.mark.parametrize("change", ["block", "trash"])
@pytest.mark.parametrize("edit", ["extend", "pause"])
def test_quota_edits_preserve_session_identity(client, change, edit):
    series, tracker = quota(client)
    path = f"/recurring-templates/{series['id']}"
    session = f"/tasks/{tracker['session_tasks'][0]['id']}"
    if change == "block":
        client.patch(session, json={"is_blocked": True, "blocking_reason": "Pool closed"}).raise_for_status()
    else:
        client.delete(session).raise_for_status()
    if edit == "extend":
        end = dt.date.fromisoformat(series["start_date"]) + dt.timedelta(weeks=6)
        client.patch(path, json={"end_date": str(end)}).raise_for_status()
    else:
        client.post(path + "/pause").raise_for_status()
        client.post(path + "/resume").raise_for_status()
    if change == "block":
        assert client.get(session).json().get("blocking_reason") == "Pool closed"
    else:
        assert client.get(session).json().get("deleted_at")
        client.post(session + "/restore").raise_for_status()
        assert client.get(session).json()["deleted_at"] is None
