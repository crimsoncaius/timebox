from uuid import uuid4

import pytest
from sqlalchemy import inspect
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.base import Base
from app.db.session import get_engine
from app.models.battle_plan import Task
from tests.test_assistant_history_reads import invoke
from tests.test_assistant_task_operations import confirm, draft, patch
from tests.test_change_history import history
from tests.test_completion_api import _planned_block, _task, _task_type


def delete_permanently(client, task_id):
    assert client.delete(f"/tasks/{task_id}").is_success
    assert client.delete(f"/tasks/{task_id}/permanent").status_code == 204


@pytest.mark.parametrize("source", ["manual", "assistant"])
def test_replacement_task_has_only_its_own_history(client, source):
    original = _task(client, "Deck design")
    assert confirm(draft([patch(original["id"], title="Final slides")]))[0] == 200
    delete_permanently(client, original["id"])
    previous = history(client)
    assert len(previous) == 4 and "Final slides" in previous[2]["summary"]

    if source == "manual":
        task_id = _task(client, "Count bins")["id"]
    else:
        proposal = draft([{"op": "create_task", "ref": "new", "title": "Count bins"}])
        code, result = confirm(proposal)
        assert code == 200
        task_id = result["receipt"]["created"]["new"]

    created, *older = history(client)
    assert older == previous
    assert created["source"] == source and "Count bins" in created["summary"]
    assert task_id != original["id"]
    assert history(client, task_id=original["id"]) == previous
    assistant_entries = [created] if source == "assistant" else []
    for filters, expected in [({}, [created]), ({"source": "assistant"}, assistant_entries)]:
        assert history(client, task_id=task_id, **filters) == expected
        items = invoke(task_id=task_id, **filters)["items"]
        assert [item["summary"] for item in items] == [entry["summary"] for entry in expected]


@pytest.mark.parametrize("action", ["complete_now", "trash_task", "patch_task"])
def test_pending_confirmation_cannot_change_a_same_title_replacement(client, action):
    def propose(task_id):
        if action == "patch_task":
            return draft([patch(task_id, title="Buy paper")])
        return draft([{"op": action, "target": {"id": task_id}}])

    office, camp = [client.post("/projects", json={"name": name}).json()["id"] for name in ("Office", "Camp")]
    original = _task(client, "Buy supplies", project_id=office, description="Paper")
    pending = propose(original["id"])
    path = f"/assistant/task-proposals/{pending['proposal_id']}"
    assert client.get(path).json()["status"] == "pending"
    delete_permanently(client, original["id"])
    replacement = _task(client, "Buy supplies", project_id=camp, description="Tents")

    response = client.post(
        f"{path}/confirm",
        json={
            "operation_id": pending["operation_id"],
            "revision": 1,
            "submission_id": str(uuid4()),
        },
    )
    assert response.status_code == 409 and response.json()["status"] == "stale"
    assert response.json()["receipt"] is None
    assert client.get(path).json()["status"] == "stale"
    assert client.get(f"/tasks/{replacement['id']}").json() == replacement
    assert not history(client, task_id=replacement["id"], source="assistant")

    assert confirm(propose(replacement["id"]))[0] == 200
    saved = client.get(f"/tasks/{replacement['id']}").json()
    if action == "patch_task":
        assert saved["title"] == "Buy paper"
    elif action == "trash_task":
        assert saved["deleted_at"] is not None
    else:
        assert saved["status"] == "completed"
    assert len(history(client, task_id=replacement["id"], source="assistant")) == 1


@pytest.fixture
def sqlite_file(tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "database_url", f"sqlite:///{tmp_path / 'planner.db'}")
    get_engine.cache_clear()
    engine = get_engine()
    try:
        yield engine
    finally:
        engine.dispose()
        get_engine.cache_clear()


def test_startup_preserves_linked_rows_and_reserves_deleted_history_ids(
    client,
    sqlite_file,
    prepare_legacy_schema,
    monkeypatch,
):
    monkeypatch.setenv("AUTO_CREATE_TABLES", "0")
    prepare_legacy_schema(sqlite_file, "057_completion_generation")
    parent = _task(client, "Keep")
    child = _task(client, "Child", parent_id=parent["id"])
    block = _planned_block(client, "2099-05-01", parent, _task_type(client))
    deleted = _task(client, "Discard")
    delete_permanently(client, deleted["id"])
    previous = history(client)
    indexes = inspect(sqlite_file).get_indexes("tasks")
    sqlite_file.dispose()

    with client:
        assert history(client) == previous
        assert inspect(sqlite_file).get_indexes("tasks") == indexes
        with sqlite_file.connect() as db:
            assert db.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
            assert db.exec_driver_sql("PRAGMA foreign_key_check").all() == []
            assert (
                db.exec_driver_sql("SELECT parent_id FROM tasks WHERE id = ?", (child["id"],)).scalar()
                == parent["id"]
            )
            assert (
                db.exec_driver_sql("SELECT task_id FROM time_blocks WHERE id = ?", (block["id"],)).scalar()
                == parent["id"]
            )
        replacement = _task(client, "New")
        assert replacement["id"] > deleted["id"]
        assert len(history(client, task_id=replacement["id"])) == 1


@pytest.fixture
def legacy_auto_create(sqlite_file, monkeypatch):
    monkeypatch.setenv("AUTO_CREATE_TABLES", "1")
    with monkeypatch.context() as legacy:
        legacy.setitem(Task.__table__.dialect_options["sqlite"], "autoincrement", False)
        Base.metadata.create_all(sqlite_file)
    return sqlite_file


def test_legacy_auto_create_reserves_deleted_task_across_two_startups(client, legacy_auto_create):
    keep = _task(client, "Keep")
    retired = _task(client, "Buy supplies")
    assert (keep["id"], retired["id"]) == (1, 2)
    pending = draft([{"op": "complete_now", "target": {"id": retired["id"]}}])
    delete_permanently(client, retired["id"])
    before = history(client)

    legacy_auto_create.dispose()
    with client, legacy_auto_create.connect() as db:
        version = db.exec_driver_sql("PRAGMA schema_version").scalar_one()
    legacy_auto_create.dispose()
    with client:
        with legacy_auto_create.connect() as db:
            assert db.exec_driver_sql("PRAGMA schema_version").scalar_one() == version
        assert history(client) == before
        assert client.get("/tasks/1").json() == keep
        replacement = _task(client, "Buy supplies")
        assert replacement["id"] > retired["id"]
        assert confirm(pending)[1]["status"] == "stale"
        assert client.get(f"/tasks/{replacement['id']}").json() == replacement
        assert len(history(client, task_id=replacement["id"])) == 1


def test_startup_reserves_proposal_ids_even_without_history(client, legacy_auto_create):
    with Session(legacy_auto_create) as db:
        db.add(Task(id=7, title="Buy supplies"))
        db.commit()
    proposal = draft([patch(7, title="Buy paper")])
    with legacy_auto_create.begin() as db:
        db.exec_driver_sql("DELETE FROM tasks")
    assert history(client) == []

    with client:
        replacement = _task(client, "Buy supplies")
        assert replacement["id"] > 7
        assert confirm(proposal)[1]["status"] == "stale"
