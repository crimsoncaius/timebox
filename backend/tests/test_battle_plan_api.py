from __future__ import annotations

import datetime as dt

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import get_engine
from app.models.battle_plan import Task
from tests.test_task_types_api import delete_type


def create_task(client, title="Task", **extra):
    response = client.post("/tasks", json={"title": title, **extra})
    assert response.status_code == 201, response.text
    return response.json()


def create_block(client, date, task_id, task_type_id, lane="planned", start_minute=540):
    if lane == "actual":
        start = dt.datetime.combine(
            dt.date.fromisoformat(date), dt.time.min, tzinfo=dt.UTC
        ) + dt.timedelta(minutes=start_minute)
        response = client.post(
            "/actual-blocks",
            json={
                "task_id": task_id,
                "task_type_id": task_type_id,
                "start_at": start.isoformat(),
                "end_at": (start + dt.timedelta(minutes=30)).isoformat(),
            },
        )
        assert response.status_code == 201, response.text
        return
    response = client.post(
        f"/days/{date}/blocks",
        json={
            "lane": lane,
            "task_id": task_id,
            "task_type_id": task_type_id,
            "start_minute": start_minute,
            "end_minute": start_minute + 30,
        },
    )
    assert response.status_code == 200, response.text


def test_task_responses_include_planned_dates_for_tasks_but_not_subtask_lifecycle(client):
    task_type = client.post("/task-types", json={"name": "Focus"}).json()
    parent = create_task(client, "Parent", task_type_id=task_type["id"])
    child = create_task(
        client,
        "Child",
        parent_id=parent["id"],
    )

    create_block(client, "2026-08-24", parent["id"], task_type["id"])
    create_block(client, "2026-08-22", parent["id"], task_type["id"])
    create_block(client, "2026-08-22", parent["id"], task_type["id"], start_minute=600)
    create_block(client, "2026-08-21", parent["id"], task_type["id"], lane="actual")
    rejected_subtask_plan = client.post(
        "/days/2026-08-23/blocks",
        json={
            "lane": "planned",
            "task_id": child["id"],
            "task_type_id": task_type["id"],
            "start_minute": 540,
            "end_minute": 570,
        },
    )
    assert rejected_subtask_plan.status_code == 422

    rows = client.get("/tasks").json()["items"]
    assert rows[0]["planned_dates"] == ["2026-08-22", "2026-08-24"]
    assert "planned_dates" not in rows[0]["subtasks"][0]

    patched = client.patch(f"/tasks/{parent['id']}", json={"description": "Updated"})
    assert patched.json()["planned_dates"] == ["2026-08-22", "2026-08-24"]
    assert "planned_dates" not in patched.json()["subtasks"][0]

    trashed = client.delete(f"/tasks/{parent['id']}")
    assert trashed.json()["planned_dates"] == ["2026-08-22", "2026-08-24"]
    assert trashed.json()["subtasks"] == []

    created_without_blocks = create_task(client, "Empty")
    assert created_without_blocks["planned_dates"] == []


def test_project_crud_and_permanent_cascade(client):
    created = client.post(
        "/projects",
        json={"name": "Launch"},
    )
    assert created.status_code == 201
    project = created.json()
    task = create_task(client, project_id=project["id"])

    patched = client.patch(
        f"/projects/{project['id']}",
        json={"name": "Launch v2"},
    )
    assert patched.status_code == 200
    assert patched.json()["name"] == "Launch v2"

    assert client.delete(f"/projects/{project['id']}").status_code == 204
    assert client.get("/projects").json() == []
    assert client.get("/tasks").json()["items"] == []
    assert client.patch(f"/tasks/{task['id']}", json={"title": "Gone"}).status_code == 404


def test_project_names_are_trimmed_and_case_insensitively_unique(client):
    assert client.post("/projects", json={"name": "  Atlas  "}).json()["name"] == "Atlas"
    duplicate = client.post("/projects", json={"name": "atlas"})
    assert duplicate.status_code == 422


def test_subtasks_inherit_project_and_cannot_nest(client):
    project = client.post("/projects", json={"name": "Atlas"}).json()
    parent = create_task(client, "Parent", project_id=project["id"])
    child = create_task(client, "Child", parent_id=parent["id"], project_id=None)
    assert child["project_id"] == project["id"]

    nested = client.post("/tasks", json={"title": "Nested", "parent_id": child["id"]})
    assert nested.status_code == 422
    assert nested.json()["detail"] == "Subtasks cannot contain subtasks"

    moved = client.patch(f"/tasks/{parent['id']}", json={"project_id": None})
    assert moved.status_code == 200
    rows = client.get("/tasks").json()["items"]
    assert rows[0]["project_id"] is None
    assert "project_id" not in rows[0]["subtasks"][0]


def test_subtask_check_does_not_complete_parent(client):
    parent = create_task(client, "Parent")
    child = create_task(client, "Child", parent_id=parent["id"])
    assert client.post(f"/subtasks/{child['id']}/check").status_code == 200
    refreshed = client.get("/tasks").json()["items"][0]
    assert refreshed["status"] == "open"
    assert "status" not in refreshed["subtasks"][0]
    assert refreshed["subtasks"][0]["checked"] is True


def test_planning_readiness_is_persistent_and_separate_from_work_status(client):
    task = create_task(client, "Plan me", status="in_progress", ready_to_plan=True)
    assert task["ready_to_plan"] is True
    assert task["status"] == "in_progress"

    patched = client.patch(
        f"/tasks/{task['id']}",
        json={"ready_to_plan": False},
    )
    assert patched.status_code == 200
    assert patched.json()["ready_to_plan"] is False
    assert patched.json()["status"] == "in_progress"


def test_reorder_changes_status_and_position(client):
    first = create_task(client, "First")
    second = create_task(client, "Second")
    response = client.post(
        "/tasks/reorder",
        json={
            "placements": [
                {"task_id": second["id"], "status": "blocked", "position": 0},
                {"task_id": first["id"], "status": "open", "position": 4},
            ]
        },
    )
    assert response.status_code == 204
    by_id = {row["id"]: row for row in client.get("/tasks").json()["items"]}
    assert by_id[second["id"]]["status"] == "open"
    assert by_id[second["id"]]["is_blocked"] is True
    assert by_id[first["id"]]["position"] == 4


def test_blocked_is_an_open_task_condition_and_completed_clears_it(client):
    task = create_task(client, "Waiting on approval")

    blocked = client.patch(
        f"/tasks/{task['id']}",
        json={"is_blocked": True, "blocking_reason": "Legal review"},
    )
    assert blocked.status_code == 200
    assert blocked.json()["status"] == "open"
    assert blocked.json()["is_blocked"] is True
    assert blocked.json()["blocking_reason"] == "Legal review"

    completed = client.post(f"/tasks/{task['id']}/complete")
    assert completed.status_code == 200
    assert completed.json()["task"]["is_blocked"] is False
    assert completed.json()["task"]["blocking_reason"] is None


def test_archive_restore_trash_and_permanent_delete(client):
    task = create_task(client)
    assert client.post(f"/tasks/{task['id']}/complete").status_code == 200
    assert client.post("/tasks/archive-completed", json={"task_ids": [task["id"]]}).status_code == 204
    assert client.get("/tasks").json()["items"] == []
    assert len(client.get("/tasks?state=archived").json()["items"]) == 1
    assert client.post(f"/tasks/{task['id']}/unarchive").status_code == 204

    assert client.delete(f"/tasks/{task['id']}").status_code == 200
    assert len(client.get("/tasks?state=trash").json()["items"]) == 1
    assert client.post(f"/tasks/{task['id']}/restore").status_code == 204
    assert len(client.get("/tasks").json()["items"]) == 1

    client.delete(f"/tasks/{task['id']}")
    assert client.delete(f"/tasks/{task['id']}/permanent").status_code == 204
    assert client.get("/tasks?state=trash").json()["items"] == []


def test_expired_trash_is_purged(client):
    task = create_task(client)
    client.delete(f"/tasks/{task['id']}")
    with Session(get_engine()) as db:
        row = db.execute(select(Task).where(Task.id == task["id"])).scalar_one()
        row.deleted_at = dt.datetime.now(dt.UTC) - dt.timedelta(days=31)
        db.commit()
    assert client.get("/tasks?state=trash").json()["items"] == []
    assert client.patch(f"/tasks/{task['id']}", json={"title": "Gone"}).status_code == 404


def test_task_type_removal_warns_then_clears_task_reference(client):
    task_type = client.post("/task-types", json={"name": "battle/work"}).json()
    task = create_task(client, task_type_id=task_type["id"])
    rows = client.get("/task-types").json()
    selected = next(row for row in rows if row["id"] == task_type["id"])
    assert selected["usage_count"] == 0
    assert selected["task_usage_count"] == 1

    warned = delete_type(client, task_type["id"])
    assert warned.status_code == 409
    assert "tasks or recurring templates" in warned.json()["detail"]
    assert delete_type(client, task_type["id"], clear_task_references=True).status_code == 204
    refreshed = client.get("/tasks").json()["items"]
    assert refreshed[0]["id"] == task["id"]
    assert refreshed[0]["task_type_id"] is None


@pytest.mark.parametrize(
    ("original", "new_date"),
    [
        ({"deadline_date": "2099-01-13"}, "2099-02-13"),
        ({"deadline_at": "2099-01-13T10:00:00Z"}, "2099-02-14"),
    ],
)
def test_conflicting_deadlines_reject_creation_and_the_entire_edit(client, original, new_date):
    task = create_task(client, reminder_at="2099-01-12T12:00:00Z", **original)
    url = f"/tasks/{task['id']}"
    changes = {"title": "Changed", "deadline_date": new_date, "deadline_at": "2099-02-13T11:00:00+08:00"}

    for response in (client.post("/tasks", json=changes), client.patch(url, json=changes)):
        assert response.status_code == 422, response.text
        assert "Use either deadline_date or deadline_at, not both" in response.text
    assert client.get(url).json() == task


def test_deadline_edits_switch_kinds_and_honor_explicit_nulls(client):
    date = "2099-02-13"
    instant = "2099-02-13T03:00:00Z"
    task = create_task(client, deadline_at=instant, reminder_at="2099-02-12T12:00:00Z")
    url = f"/tasks/{task['id']}"
    saved_instant = task["deadline_at"]
    assert saved_instant is not None

    for changes, expected_date, expected_at in [
        ({"deadline_date": date}, date, None),
        ({"deadline_at": None}, date, None),
        ({"deadline_at": instant}, None, saved_instant),
        ({"deadline_date": None}, None, saved_instant),
        ({"deadline_at": None}, None, None),
        ({"deadline_date": date, "deadline_at": None}, date, None),
        ({"deadline_date": None, "deadline_at": instant}, None, saved_instant),
        ({"deadline_date": None, "deadline_at": None}, None, None),
    ]:
        response = client.patch(url, json=changes)
        assert response.status_code == 200, response.text
        saved = client.get(url).json()
        assert (saved["deadline_date"], saved["deadline_at"]) == (expected_date, expected_at)
        assert saved["reminder_at"] == task["reminder_at"]


def test_deadlines_overdue_and_reminders_deliver_once(client, monkeypatch):
    monkeypatch.setattr("app.services.battle_plan._shared.utc_now", lambda: dt.datetime(2019, 1, 1, tzinfo=dt.UTC))
    today = client.get("/health").json()["today"]
    due_today = create_task(client, "Due today", deadline_date=today)
    assert due_today["overdue"] is False

    overdue = create_task(client, "Overdue", deadline_date="2000-01-01")
    assert overdue["overdue"] is True
    future = create_task(
        client,
        "Reminder",
        deadline_at="2020-01-01T01:00:00Z",
        reminder_at="2020-01-01T12:00:00Z",
    )
    monkeypatch.setattr("app.services.battle_plan.reminders.utc_now", lambda: dt.datetime(2020, 1, 1, 12, 5, tzinfo=dt.UTC))
    due = client.get("/reminders/due").json()
    assert [row["id"] for row in due] == [future["id"]]
    claim = client.post(f"/reminders/{future['id']}/claim", json={"reminder_at": future["reminder_at"]})
    assert claim.status_code == 200, claim.text
    assert client.post(f"/reminders/{future['id']}/delivered", json={"reminder_at": future["reminder_at"], "token": claim.json()["token"]}).status_code == 204
    assert client.get("/reminders/due").json() == []


def test_reminder_is_independent_of_deadline(client):
    no_deadline = client.post(
        "/tasks", json={"title": "No due", "reminder_at": "2099-01-01T12:00:00Z"}
    )
    assert no_deadline.status_code == 201
    too_late = client.post(
        "/tasks",
        json={
            "title": "Late reminder",
            "deadline_at": "2099-01-01T12:00:00Z",
            "reminder_at": "2099-01-01T12:00:00Z",
        },
    )
    assert too_late.status_code == 201


def test_move_project_preserves_task_subtasks_and_blocks(client):
    from app.models.time_block import BlockLane, TimeBlock

    first = client.post("/projects", json={"name": "First"}).json()["id"]
    second = client.post("/projects", json={"name": "Second"}).json()["id"]
    task_type = client.post("/task-types", json={"name": "focus"}).json()["id"]
    parent = create_task(client, "Move me", description="Keep content", ready_to_plan=True, task_type_id=task_type)
    child = create_task(client, "Checkpoint", parent_id=parent["id"])
    client.post(f"/subtasks/{child['id']}/check")
    create_block(client, "2026-08-24", parent["id"], task_type)
    create_block(client, "2026-08-24", parent["id"], task_type, lane="actual")

    def block_ids():
        with Session(get_engine()) as db:
            return (list(db.scalars(select(TimeBlock.id).where(TimeBlock.task_id == parent["id"], TimeBlock.lane == BlockLane.planned))),
                    list(db.scalars(select(TimeBlock.id).where(TimeBlock.task_id == parent["id"], TimeBlock.lane == BlockLane.actual))))

    original_blocks = block_ids()
    assert all(original_blocks)
    baseline = next(row for row in client.get("/tasks").json()["items"] if row["id"] == parent["id"])
    for destination in (first, second, None):
        moved = client.patch(f"/tasks/{parent['id']}", json={"project_id": destination})
        assert moved.status_code == 200, moved.text
        saved = next(row for row in client.get("/tasks").json()["items"] if row["id"] == parent["id"])
        assert saved["project_id"] == destination
        for field in ("title", "description", "status", "ready_to_plan", "planned_dates"):
            assert saved[field] == baseline[field]
        assert [{k: v for k, v in child.items() if k != "updated_at"} for child in saved["subtasks"]] == [{k: v for k, v in child.items() if k != "updated_at"} for child in baseline["subtasks"]]
        assert block_ids() == original_blocks
        with Session(get_engine()) as db:
            assert db.get(Task, child["id"]).project_id == destination
    failed = client.patch(f"/tasks/{parent['id']}", json={"project_id": 999999})
    assert failed.status_code == 404
    assert next(row for row in client.get("/tasks").json()["items"] if row["id"] == parent["id"])["project_id"] is None
    assert block_ids() == original_blocks


def test_reminder_changes_and_unchanged_past_values(client, monkeypatch):
    clock = dt.datetime(2098, 1, 1, tzinfo=dt.UTC)
    monkeypatch.setattr("app.services.battle_plan._shared.utc_now", lambda: clock)
    task = create_task(client, reminder_at="2099-01-01T12:00:00Z")
    url = f"/tasks/{task['id']}"
    monkeypatch.setattr("app.services.battle_plan.reminders.utc_now", lambda: dt.datetime(2099, 1, 1, 12, 5, tzinfo=dt.UTC))
    claim = client.post(f"/reminders/{task['id']}/claim", json={"reminder_at": task["reminder_at"]})
    assert claim.status_code == 200, claim.text
    assert client.post(f"/reminders/{task['id']}/delivered", json={"reminder_at": task["reminder_at"], "token": claim.json()["token"]}).status_code == 204
    clock = dt.datetime(2100, 1, 1, tzinfo=dt.UTC)
    for patch in [
        {"deadline_at": "2000-01-01T00:00:00Z"},
        {"deadline_at": None, "deadline_date": None},
        {"reminder_at": "2099-01-01T20:00:00+08:00"},
        {"title": "Changed title"},
    ]:
        response = client.patch(url, json=patch)
        assert response.status_code == 200, response.text
        assert response.json()["reminder_at"] is not None
        assert response.json()["reminder_delivered_at"] is not None
    for value in ["2099-01-02T12:00:00Z", "2100-01-01T00:00:00Z"]:
        response = client.patch(url, json={"reminder_at": value})
        assert response.status_code == 422
        assert "Reminder must be in the future" in response.text
        response = client.post("/tasks", json={"title": "Past", "reminder_at": value})
        assert response.status_code == 422
    response = client.patch(url, json={"reminder_at": "2101-01-01T00:00:00Z"})
    assert response.status_code == 200
    assert response.json()["reminder_delivered_at"] is None
    assert client.patch(url, json={"reminder_at": None}).json()["reminder_at"] is None


def test_task_reminder_expires_after_thirty_minutes_and_rearming_clears_missed_outcome(client, monkeypatch):
    monkeypatch.setattr("app.services.battle_plan._shared.utc_now", lambda: dt.datetime(2098, 1, 1, tzinfo=dt.UTC))
    task = create_task(client, reminder_at="2099-01-01T12:00:00Z")
    monkeypatch.setattr("app.services.battle_plan.reminders.utc_now", lambda: dt.datetime(2099, 1, 1, 12, 31, tzinfo=dt.UTC))

    assert client.get("/reminders/due").json() == []
    saved = next(row for row in client.get("/tasks").json()["items"] if row["id"] == task["id"])
    assert saved["reminder_delivered_at"] is None
    assert saved["reminder_skipped_at"] is not None
    assert client.post(f"/reminders/{task['id']}/claim", json={"reminder_at": task["reminder_at"]}).status_code == 409

    rearmed = client.patch(f"/tasks/{task['id']}", json={"reminder_at": "2100-01-01T12:00:00Z"})
    assert rearmed.status_code == 200, rearmed.text
    assert rearmed.json()["reminder_skipped_at"] is None


def test_task_reminder_claim_serializes_delivery_and_rejects_stale_occurrence(client, monkeypatch):
    monkeypatch.setattr("app.services.battle_plan._shared.utc_now", lambda: dt.datetime(2098, 1, 1, tzinfo=dt.UTC))
    task = create_task(client, reminder_at="2099-01-01T12:00:00Z")
    monkeypatch.setattr("app.services.battle_plan.reminders.utc_now", lambda: dt.datetime(2099, 1, 1, 12, 5, tzinfo=dt.UTC))
    url = f"/reminders/{task['id']}"
    body = {"reminder_at": task["reminder_at"]}

    first = client.post(f"{url}/claim", json=body)
    assert first.status_code == 200, first.text
    assert client.get("/reminders/due").json() == []
    assert client.post(f"{url}/claim", json=body).status_code == 409
    assert client.post(f"{url}/release", json={**body, "token": first.json()["token"]}).status_code == 204
    assert [row["id"] for row in client.get("/reminders/due").json()] == [task["id"]]

    second = client.post(f"{url}/claim", json=body)
    assert second.status_code == 200, second.text
    changed = client.patch(f"/tasks/{task['id']}", json={"reminder_at": "2100-01-01T12:00:00Z"})
    assert changed.status_code == 200, changed.text
    assert client.post(f"{url}/delivered", json={**body, "token": second.json()["token"]}).status_code == 409
    assert changed.json()["reminder_delivered_at"] is None


def test_restoring_trashed_task_does_not_replay_delivered_reminder(client, monkeypatch):
    monkeypatch.setattr("app.services.battle_plan._shared.utc_now", lambda: dt.datetime(2098, 1, 1, tzinfo=dt.UTC))
    task = create_task(client, reminder_at="2099-01-01T12:00:00Z")
    monkeypatch.setattr("app.services.battle_plan.reminders.utc_now", lambda: dt.datetime(2099, 1, 1, 12, 5, tzinfo=dt.UTC))
    body = {"reminder_at": task["reminder_at"]}
    claim = client.post(f"/reminders/{task['id']}/claim", json=body).json()
    assert client.post(f"/reminders/{task['id']}/delivered", json={**body, "token": claim["token"]}).status_code == 204

    assert client.delete(f"/tasks/{task['id']}").status_code == 200
    assert client.post(f"/tasks/{task['id']}/restore").status_code == 204
    assert client.get("/reminders/due").json() == []


def test_completion_undo_restores_past_reminder_and_delivery_verbatim(client, monkeypatch):
    monkeypatch.setattr("app.services.battle_plan._shared.utc_now", lambda: dt.datetime(2019, 1, 1, tzinfo=dt.UTC))
    task = create_task(client, reminder_at="2020-01-01T12:00:00Z")
    monkeypatch.setattr("app.services.battle_plan.reminders.utc_now", lambda: dt.datetime(2020, 1, 1, 12, 5, tzinfo=dt.UTC))
    claim = client.post(f"/reminders/{task['id']}/claim", json={"reminder_at": task["reminder_at"]}).json()
    client.post(f"/reminders/{task['id']}/delivered", json={"reminder_at": task["reminder_at"], "token": claim["token"]})
    saved_response = client.patch(f"/tasks/{task['id']}", json={})
    assert saved_response.status_code == 200
    saved = saved_response.json()
    completed = client.post(f"/tasks/{task['id']}/complete", json={}).json()
    assert completed["task"]["reminder_at"] is None
    assert completed["task"]["reminder_delivered_at"] is None
    monkeypatch.setattr("app.services.battle_plan._shared.utc_now", lambda: dt.datetime(2100, 1, 1, tzinfo=dt.UTC))
    restored = client.post(f"/tasks/{task['id']}/undo-completion", json={"undo_token": completed["undo_token"]})
    assert restored.status_code == 200, restored.text
    assert restored.json()["reminder_at"] == saved["reminder_at"]
    assert restored.json()["reminder_delivered_at"] == saved["reminder_delivered_at"]


def test_occurrence_and_session_reminders_without_deadlines(client):
    today = client.get("/health").json()["today"]
    for mode in ["scheduled", "quota"]:
        response = client.post("/recurring-templates", json={
            "title": mode, "mode": mode, "frequency": "daily", "interval": 1,
            "start_date": today, **({"quota_count": 1} if mode == "quota" else {}),
        })
        assert response.status_code == 201, response.text
    tasks = client.get("/tasks").json()["items"]
    for task in tasks:
        target = task["session_tasks"][0] if task["recurrence_kind"] == "quota_parent" else task
        assert target["reminder_at"] is None
        response = client.patch(f"/tasks/{target['id']}", json={
            "deadline_date": None, "deadline_at": None, "reminder_at": "2099-01-01T12:00:00Z",
        })
        assert response.status_code == 200, response.text
        assert response.json()["reminder_at"] is not None
