import datetime as dt
import os
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
import sqlalchemy as sa
from alembic.config import Config
from fastapi.testclient import TestClient

from alembic import command
from app import multi_user
from app.api.routes import battle_plan_sync as dev_battle_plan_sync
from app.core.config import get_settings
from app.core.time import today_in_tz
from app.db.ownership import sync_installed
from app.services.accounts import planner_session
from scripts import dev_accounts
from tests.test_dev_accounts import bearer, issue

pytestmark = pytest.mark.skipif(
    os.getenv("TIMEBOX_BATTLE_PLAN_POSTGRES") != "1", reason="requires disposable Docker Postgres"
)

SNAPSHOT = "/dev/battle-plan/snapshot"
COMMANDS = "/dev/battle-plan/commands"


@pytest.fixture
def sync_app(monkeypatch):
    profiles = dev_accounts.fixture_profiles()
    with dev_accounts.disposable_database() as (admin, seed_runtime):
        dev_accounts.prepare_database(admin, seed_runtime, profiles)
        runtime = sa.create_engine(seed_runtime.url)
        try:
            monkeypatch.setattr(multi_user, "get_engine", lambda: runtime)
            monkeypatch.setattr(dev_battle_plan_sync, "get_engine", lambda: runtime)
            monkeypatch.setattr(get_settings(), "supabase_url", "https://example.invalid")
            monkeypatch.setattr(get_settings(), "supabase_publishable_key", "test")
            monkeypatch.delenv("TIMEBOX_BATTLE_PLAN_SYNC", raising=False)
            monkeypatch.delenv("TIMEBOX_BATTLE_PLAN_WRITES", raising=False)
            app = multi_user.create_app(review=True)
            dev_accounts.install_dev_auth(app, profiles)
            yield app, admin, runtime
        finally:
            runtime.dispose()


@pytest.fixture
def api(sync_app):
    app, admin, _ = sync_app
    dev_accounts.configure_battle_plan_sync(app, admin)
    with TestClient(app) as client:
        yield client


def account(client, profile):
    headers = bearer(issue(client, profile)["access_token"])
    session = client.post("/auth/session", json={"timezone": "Asia/Singapore"}, headers=headers)
    return headers, UUID(session.raise_for_status().json()["account_id"])


def snapshot(client, headers, revision=None, operations=()):
    return client.post(SNAPSHOT, headers=headers, json={
        "revision": revision, "operations": [str(operation) for operation in operations],
    }).raise_for_status()


def intent(title, task_id=None, expected_title=None):
    return dict(operation_id=str(uuid4()), title=title, task_id=task_id, expected_title=expected_title)


def read_task(result, task_id):
    return next(task for task in result["tasks"]["items"] if task["id"] == task_id)


@pytest.mark.parametrize("flag", ["0", "true"])
def test_dev_gate_installs_neither_routes_nor_schema_when_disabled(sync_app, monkeypatch, flag):
    app, admin, _ = sync_app
    monkeypatch.setenv("TIMEBOX_BATTLE_PLAN_SYNC", flag)
    dev_accounts.configure_battle_plan_sync(app, admin)
    with TestClient(app) as client:
        for path in (SNAPSHOT, COMMANDS):
            assert client.post(path, json={}).status_code == 404
    with admin.connect() as connection:
        assert connection.scalar(sa.text("SELECT to_regclass('battle_plan_sync_revisions')")) is None
        assert connection.scalar(sa.text("SELECT to_regclass('battle_plan_sync_receipts')")) is None
        assert connection.scalar(sa.text("""
            SELECT count(*) FROM pg_trigger WHERE tgname = 'battle_plan_sync_projection'
        """)) == 0


def test_create_rename_replay_and_isolation(api, sync_app):
    _, _, runtime = sync_app
    alice, alice_id = account(api, "alice")
    bob, bob_id = account(api, "bob")
    first = snapshot(api, alice).json()
    bob_first = snapshot(api, bob).json()
    create = intent("  New idea  ")
    assert api.post(COMMANDS, json=create).status_code == 401
    assert api.post(SNAPSHOT, json={"revision": None, "operations": []}).status_code == 401
    with ThreadPoolExecutor(max_workers=2) as parallel:
        replies = [
            parallel.submit(api.post, COMMANDS, headers=alice, json=create)
            for _ in range(2)
        ]
        receipt, duplicate = [response.result(timeout=10).raise_for_status().json() for response in replies]
    assert receipt == duplicate
    assert receipt["revision"] > first["revision"]
    task_id = receipt["task_id"]
    echoed = snapshot(api, alice, first["revision"], [create["operation_id"], uuid4()]).json()
    assert echoed["receipts"] == [receipt]
    assert [task["title"] for task in echoed["tasks"]["items"]].count("New idea") == 1
    assert read_task(echoed, task_id)["title"] == "New idea"
    assert api.post(COMMANDS, headers=alice, json=create | {"title": "New idea"}).status_code == 409

    stale = intent("Stale title", task_id, "Unknown old title")
    assert api.post(COMMANDS, headers=alice, json=stale).status_code == 409
    assert api.post(COMMANDS, headers=bob, json=intent("Cross-account", task_id, "New idea")).status_code == 409
    assert api.post(COMMANDS, headers=alice, json=intent("Invalid pair", task_id)).status_code == 422
    assert api.post(COMMANDS, headers=alice, json=intent("    ")).status_code == 422
    for old, new in [("New idea", "Edit one"), ("Edit one", "Edit two")]:
        edit = intent(new, task_id, old)
        result = api.post(COMMANDS, headers=alice, json=edit).raise_for_status().json()
        assert result["task_id"] == task_id
        assert api.post(COMMANDS, headers=alice, json=edit).raise_for_status().json() == result
    final = snapshot(api, alice, echoed["revision"], [edit["operation_id"]]).json()
    assert read_task(final, task_id)["title"] == "Edit two"
    assert final["receipts"] == [result]
    noop = intent(" Edit two ", task_id, "Edit two")
    noop_receipt = api.post(COMMANDS, headers=alice, json=noop).raise_for_status().json()
    assert noop_receipt["revision"] == final["revision"]
    unchanged = snapshot(api, alice, final["revision"], [noop["operation_id"]]).json()
    assert unchanged == final | {"tasks": None, "receipts": [noop_receipt]}
    history = api.get(f"/change-history?task_id={task_id}", headers=alice).raise_for_status().json()["items"]
    assert len(history) == 3
    assert all(entry["source"] == "manual" for entry in history)

    assert snapshot(api, bob, bob_first["revision"], [create["operation_id"]]).json() == (
        bob_first | {"tasks": None, "receipts": []}
    )
    with planner_session(runtime, bob_id) as db:
        assert db.execute(sa.text("SELECT * FROM battle_plan_sync_receipts")).all() == []
        assert db.scalar(sa.text("SELECT account_id FROM battle_plan_sync_revisions")) == bob_id
        with pytest.raises(sa.exc.ProgrammingError, match="row-level security"):
            db.execute(sa.text("""
                INSERT INTO battle_plan_sync_receipts (account_id, operation_id, task_id, revision, intent)
                VALUES (:owner, :operation, :task, 1, '{}')
            """), {"owner": alice_id, "operation": uuid4(), "task": task_id})

    bob_receipt = api.post(COMMANDS, headers=bob, json=create).raise_for_status().json()
    assert bob_receipt["task_id"] != task_id
    api.delete(f"/tasks/{task_id}", headers=alice).raise_for_status()
    assert api.post(COMMANDS, headers=alice, json=intent("Cannot revive", task_id, "Edit two")).status_code == 409
    after_trash = snapshot(api, alice, final["revision"], [create["operation_id"]]).json()
    assert task_id not in {task["id"] for task in after_trash["tasks"]["items"]}
    assert after_trash["receipts"] == [receipt]


def test_snapshot_stays_consistent_across_existing_route_commit(api, sync_app):
    _, _, runtime = sync_app
    alice, owner = account(api, "alice")
    baseline = snapshot(api, alice).json()
    task = baseline["tasks"]["items"][0]
    reading_projects = Event()
    writer_committed = Event()

    def pause_reader(_conn, _cursor, statement, _params, _context, _executemany):
        if "ORDER BY projects.position" in statement:
            reading_projects.set()
            assert writer_committed.wait(timeout=10)

    sa.event.listen(runtime, "before_cursor_execute", pause_reader)
    try:
        with ThreadPoolExecutor(max_workers=1) as parallel:
            try:
                bootstrapping = parallel.submit(snapshot, api, alice)
                assert reading_projects.wait(timeout=10)
                project = api.post("/projects", headers=alice, json={
                    "name": "Created while reading",
                }).raise_for_status().json()
                api.patch(f'/tasks/{task["id"]}', headers=alice, json={
                    "title": "Renamed elsewhere", "project_id": project["id"],
                }).raise_for_status()
            finally:
                writer_committed.set()
            raced = bootstrapping.result(timeout=10).json()
    finally:
        sa.event.remove(runtime, "before_cursor_execute", pause_reader)

    assert raced["revision"] == baseline["revision"]
    assert raced["tasks"]["items"] == baseline["tasks"]["items"]
    assert raced["projects"] == baseline["projects"]
    caught_up = snapshot(api, alice, raced["revision"]).json()
    assert caught_up["revision"] > raced["revision"]
    assert caught_up["projects"] == [project]
    assert read_task(caught_up, task["id"])["title"] == "Renamed elsewhere"
    assert read_task(caught_up, task["id"])["project_id"] == project["id"]

    other = next(item for item in baseline["tasks"]["items"] if item["id"] != task["id"])
    with planner_session(runtime, owner) as waiting:
        waiting.execute(sa.text("UPDATE tasks SET title = 'Commits second' WHERE id = :id"), {"id": task["id"]})
        with planner_session(runtime, owner) as ready, ready.begin():
            ready.execute(sa.text("SET LOCAL lock_timeout = '2s'"))
            ready.execute(sa.text("UPDATE tasks SET title = 'Commits first' WHERE id = :id"), {"id": other["id"]})
        middle = snapshot(api, alice, caught_up["revision"]).json()
        assert middle["revision"] == caught_up["revision"] + 1
        assert read_task(middle, task["id"])["title"] == "Renamed elsewhere"
        assert read_task(middle, other["id"])["title"] == "Commits first"
        waiting.commit()
    last = snapshot(api, alice, middle["revision"]).json()
    assert last["revision"] == middle["revision"] + 1
    assert read_task(last, task["id"])["title"] == "Commits second"


def test_rollback_discards_domain_effects_receipt_and_revision(api, sync_app):
    app, admin, runtime = sync_app
    alice, owner = account(api, "alice")
    before = snapshot(api, alice).json()
    with planner_session(runtime, owner) as db:
        db.execute(sa.text("UPDATE tasks SET title = 'Rolled back'"))
        db.rollback()
    assert snapshot(api, alice, before["revision"]).json()["tasks"] is None

    task = before["tasks"]["items"][0]
    command = intent("Atomic rename", task["id"], task["title"])
    history_path = f'/change-history?task_id={task["id"]}'
    history = api.get(history_path, headers=alice).raise_for_status().json()
    with admin.begin() as connection:
        connection.exec_driver_sql("""
            ALTER TABLE change_history ADD CONSTRAINT test_reject_history CHECK (false) NOT VALID
        """)
    with TestClient(app, raise_server_exceptions=False) as failing:
        assert failing.post(COMMANDS, headers=alice, json=command).status_code == 500
    current = snapshot(api, alice, before["revision"], [command["operation_id"]]).json()
    assert current == before | {"tasks": None, "receipts": []}
    assert api.get(history_path, headers=alice).raise_for_status().json() == history
    with admin.begin() as connection:
        connection.exec_driver_sql("ALTER TABLE change_history DROP CONSTRAINT test_reject_history")
    result = api.post(COMMANDS, headers=alice, json=command).raise_for_status().json()
    current = snapshot(api, alice, before["revision"], [command["operation_id"]]).json()
    assert current["receipts"] == [result]
    assert read_task(current, task["id"])["title"] == command["title"]
    assert len(api.get(history_path, headers=alice).raise_for_status().json()["items"]) == len(history["items"]) + 1


def test_time_boundaries_and_expired_trash(api, sync_app, monkeypatch):
    _, _, runtime = sync_app
    alice, owner = account(api, "alice")
    now = dt.datetime(2026, 12, 13, 15, 58, tzinfo=dt.UTC)
    monkeypatch.setattr(dev_battle_plan_sync, "capture_utc_now", lambda: now)
    instant = api.post("/tasks", headers=alice, json={
        "title": "Instant deadline", "deadline_at": (now + dt.timedelta(minutes=1)).isoformat(),
    }).raise_for_status().json()
    end_of_day = api.post("/tasks", headers=alice, json={
        "title": "End of day", "deadline_date": "2026-12-13",
    }).raise_for_status().json()
    trashed = api.post("/tasks", headers=alice, json={"title": "Expired Trash"}).raise_for_status().json()
    with planner_session(runtime, owner) as db, db.begin():
        db.execute(sa.text("UPDATE tasks SET deleted_at = :at WHERE id = :id"), {
            "at": now - dt.timedelta(days=30), "id": trashed["id"],
        })
    first = snapshot(api, alice).json()
    assert first["tasks"]["timezone"] == "Asia/Singapore"
    assert first["tasks"]["server_now_iso"] == "2026-12-13T23:58:00+08:00"
    assert not read_task(first, instant["id"])["overdue"]
    assert not read_task(first, end_of_day["id"])["overdue"]
    now += dt.timedelta(minutes=1)
    second = snapshot(api, alice, first["revision"]).json()
    assert second["revision"] > first["revision"]
    assert read_task(second, instant["id"])["overdue"]
    assert not read_task(second, end_of_day["id"])["overdue"]
    with planner_session(runtime, owner) as db:
        assert db.scalar(sa.text("SELECT count(*) FROM tasks WHERE id = :id"), {"id": trashed["id"]}) == 0
    assert snapshot(api, alice, second["revision"]).json()["tasks"] is None
    now += dt.timedelta(minutes=1)
    third = snapshot(api, alice, second["revision"]).json()
    assert third["revision"] > second["revision"]
    assert read_task(third, end_of_day["id"])["overdue"]
    assert third["tasks"]["server_now_iso"] == "2026-12-14T00:00:00+08:00"
    assert snapshot(api, alice, third["revision"]).json()["tasks"] is None


def test_recurrence_rolls_forward_without_refresh_loop(api, monkeypatch):
    alice, _ = account(api, "alice")
    today = today_in_tz("Asia/Singapore")
    now = dt.datetime.combine(today, dt.time(8), tzinfo=dt.UTC)
    monkeypatch.setattr(dev_battle_plan_sync, "capture_utc_now", lambda: now)
    api.post("/recurring-templates", headers=alice, json={
        "title": "Daily review", "mode": "scheduled", "frequency": "daily", "start_date": today.isoformat(),
        "checklist_titles": ["Review notes"],
        "preplanning_schedule": {"slots": [{"start_minute": 600, "end_minute": 660}]},
    }).raise_for_status()
    first = snapshot(api, alice).json()
    first_task = next(item for item in first["tasks"]["items"] if item["title"] == "Daily review")
    assert first_task["subtasks"][0]["title"] == "Review notes"
    assert first_task["planned_dates"] == [today.isoformat()]
    assert snapshot(api, alice, first["revision"]).json()["tasks"] is None
    window = api.post(SNAPSHOT, headers=alice, params={"incremental": True}, json={
        "revision": None, "window": True, "operations": [],
    }).raise_for_status().json()
    now += dt.timedelta(days=1)
    second = snapshot(api, alice, first["revision"]).json()
    delta = api.post(SNAPSHOT, headers=alice, params={"incremental": True, "base": window["token"]}, json={
        "revision": window["revision"], "window": True, "operations": [],
    }).raise_for_status().json()
    assert delta["delta"]["task_ids"] == [row["id"] for row in second["tasks"]["items"]]
    assert first_task["id"] not in delta["delta"]["task_ids"]
    second_task = next(item for item in second["tasks"]["items"] if item["title"] == "Daily review")
    assert read_task(delta, second_task["id"]) == second_task
    assert second_task["id"] != first_task["id"]
    assert second_task["planned_dates"] == [(today + dt.timedelta(days=1)).isoformat()]
    assert snapshot(api, alice, second["revision"]).json()["tasks"] is None


def test_snapshot_projection_and_query_cost(api, sync_app):
    _, _, runtime = sync_app
    alice, owner = account(api, "alice")
    project = api.post("/projects", headers=alice, json={"name": "Launch"}).raise_for_status().json()
    kind = api.post("/task-types", headers=alice, json={"name": "Work"}).raise_for_status().json()
    task_id = None
    for index in range(40):
        task = api.post("/tasks", headers=alice, json={
            "title": f"Draft {index}", "description": "Write the first draft.", "project_id": project["id"],
            "task_type_id": kind["id"],
        }).raise_for_status().json()
        task_id = task["id"]
        api.post("/tasks", headers=alice, json={"title": "Read notes", "parent_id": task_id}).raise_for_status()
    day = today_in_tz("Asia/Singapore").isoformat()
    api.post(f"/days/{day}/blocks", headers=alice, json={
        "task_id": task_id, "start_minute": 660, "end_minute": 720,
    }).raise_for_status()
    snapshot(api, alice)

    counts = []

    def count_sql(_conn, _cursor, _statement, _params, _context, _executemany):
        counts.append(1)

    sa.event.listen(runtime, "before_cursor_execute", count_sql)
    try:
        full = snapshot(api, alice, operations=[uuid4()])
        full_queries = len(counts)
        counts.clear()
        saved_revision = full.json()["revision"]
        unchanged = snapshot(api, alice, saved_revision, operations=[uuid4()])
        unchanged_queries = len(counts)
        counts.clear()
        window = api.post(SNAPSHOT, headers=alice, json={"revision":None, "operations":[], "window":True}).raise_for_status()
        print(f"Window {len(counts)} SQL statements, {len(window.content)} bytes")
        assert len(counts) < 80
        assert len(window.json()["days"]) == 8
    finally:
        sa.event.remove(runtime, "before_cursor_execute", count_sql)
    print(f"43 active tasks, 40 Subtasks. Full {full_queries} SQL statements and {len(full.content)} bytes. "
          f"Unchanged {unchanged_queries} SQL statements and {len(unchanged.content)} bytes.")
    assert unchanged_queries < full_queries <= 30
    assert len(unchanged.content) < len(full.content)
    baseline = full.json()
    assert unchanged.json() == baseline | {"tasks": None}
    task = read_task(baseline, task_id)
    assert task["description"] == "Write the first draft."
    assert task["subtasks"][0]["title"] == "Read notes"
    assert task["project"] == project
    assert task["task_type"] == kind
    assert day in task["planned_dates"]
    assert baseline["projects"] == [project]
    assert (kind | {"usage_count": 1}) in baseline["task_types"]

    with planner_session(runtime, owner) as db, db.begin():
        db.execute(sa.text("UPDATE tasks SET title = title WHERE id = :id"), {"id": task_id})
        db.execute(sa.text("UPDATE days SET updated_at = now()"))
        db.execute(sa.text("UPDATE activity_state SET cursor = cursor + 1"))
    assert snapshot(api, alice, saved_revision).json()["tasks"] is None
    with planner_session(runtime, owner) as db, db.begin():
        db.execute(sa.text("UPDATE time_blocks SET task_id = NULL WHERE task_id = :id"), {"id": task_id})
    moved = snapshot(api, alice, saved_revision).json()
    assert moved["revision"] > saved_revision
    assert read_task(moved, task_id)["planned_dates"] == []
    renamed_kind = api.patch(f'/task-types/{kind["id"]}', headers=alice, json={
        "name": "Updated Work",
    }).raise_for_status().json()
    retyped = snapshot(api, alice, moved["revision"]).json()
    assert retyped["revision"] > moved["revision"]
    assert (renamed_kind | {"usage_count": 1}) in retyped["task_types"]
    assert read_task(retyped, task_id)["task_type"] == renamed_kind
    api.delete(f'/projects/{project["id"]}', headers=alice).raise_for_status()
    ungrouped = snapshot(api, alice, retyped["revision"]).json()
    assert ungrouped["revision"] == retyped["revision"] + 1
    assert ungrouped["projects"] == []
    assert task_id not in {task["id"] for task in ungrouped["tasks"]["items"]}


def test_foreground_wakeup_and_missed_notification(api):
    alice, _ = account(api, "alice")
    before = snapshot(api, alice).json()
    path = f"/sync/battle-plan/changes?revision={before['revision']}"
    assert api.get(path).status_code == 401
    with ThreadPoolExecutor(max_workers=1) as pool:
        response = pool.submit(api.get, path, headers=alice)
        time.sleep(0.3)
        task = before["tasks"]["items"][0]
        api.patch(f"/tasks/{task['id']}", headers=alice, json={"title": "Legacy edit"}).raise_for_status()
        assert response.result(timeout=3).json() is True
    assert api.get(path, headers=alice).json() is True

def test_drain_does_not_strand_accepted_work_and_revocation_blocks_sync(api, sync_app):
    app, admin, runtime = sync_app
    with runtime.connect() as connection:
        assert sync_installed(connection)
    headers, owner = account(api, "alice")
    first = snapshot(api, headers).json()
    assert first["writes_enabled"]
    app.state.battle_plan_writes = False
    assert snapshot(api, headers, first["revision"]).json()["writes_enabled"] is False
    command = intent("Accepted before drain")
    path = "/sync/battle-plan"
    receipt = api.post(path + "/commands", headers=headers, json=command).raise_for_status().json()
    assert api.post(path + "/commands", headers=headers, json=command).json() == receipt
    with planner_session(runtime, owner) as db:
        assert "Accepted before drain" not in str(db.scalar(sa.text("SELECT intent FROM battle_plan_sync_receipts")))
    with admin.begin() as connection:
        connection.execute(sa.text("UPDATE accounts SET interactive_revoked_at = now() WHERE id=:id"), {"id": owner})
    assert api.get(path + "/changes?revision=0", headers=headers).status_code == 403
    assert api.post(path + "/snapshot", headers=headers, json={"revision": None, "operations": []}).status_code == 403
    assert api.post(path + "/commands", headers=headers, json=command).status_code == 403
    with admin.begin() as connection:
        connection.exec_driver_sql("ALTER TABLE tasks DISABLE TRIGGER battle_plan_sync_projection")
    with runtime.connect() as connection:
        assert not sync_installed(connection)


def test_planner_window_dependencies_conflict_and_undo(api):
    headers, _ = account(api, "alice")

    def view():
        return api.post(SNAPSHOT, headers=headers, json=dict(revision=None, operations=[], window=True)).raise_for_status().json()

    initial = view()
    assert len(initial["days"]) == 8
    date = initial["days"][3]["date"]
    zone = initial["tasks"]["timezone"]

    def send(kind, target=None, values=None, expected=None, status=200, **extra):
        body = dict(operation_id=str(uuid4()), kind=kind, target=target, values=values or {},
                    expected=expected or {}, timezone=zone, **extra)
        response = api.post(COMMANDS, headers=headers, json=body)
        assert response.status_code == status, response.text
        if status == 200:
            assert api.post(COMMANDS, headers=headers, json=body).json() == response.json()
            return response.json()

    project = send("project_create", values={"name":"Travel"})["task_id"]
    task = send("create", values={"title":"Pack", "ready_to_plan":True})["task_id"]
    child = send("create", values={"title":"Passport", "parent_id":task})["task_id"]
    send("check", child, {"checked":True}, {"checked":False})
    send("edit", child, {"title":"ID"}, {"title":"Passport"})
    send("edit", task, {"project_id":project, "description":"Trip"}, {"project_id":None,"description":""})
    send("edit", task, {"description":"stale"}, {"description":""}, 409)
    saved = read_task(view(), task)
    assert saved["project"]["name"] == "Travel" and saved["subtasks"][0]["checked"]
    assert saved["subtasks"][0]["title"] == "ID" and saved["description"] == "Trip"
    block = send("block_create", values=dict(task_id=task, start_minute=390, end_minute=420),
                 expected={"ready_to_plan":True}, date=date)["task_id"]
    def read_block():
        return next(b for b in view()["days"][3]["time_blocks"] if b["id"] == block)
    fields = ("start_minute","end_minute","name","note","task_type_id","task_id")
    old = read_block()
    base = {k:old[k] for k in fields}
    send("block_edit", block, {"end_minute":445}, base, date=date)
    send("block_delete", block, {}, base, 409, date=date)
    assert read_block()["end_minute"] == 445
    receipt = send("complete", task, {"captured_at":dt.datetime.now(dt.UTC).isoformat()},
                   {"status":"open","completed_at":None})
    assert receipt["result"]["removed"] == [block]
    send("undo", task, {"operation":receipt["operation_id"]})
    assert read_block()["end_minute"] == 445
    send("block_delete", block, {}, base | {"end_minute":445}, date=date)
    send("edit", task, {"ready_to_plan":True}, {"ready_to_plan":False})
    other = send("create", values={"title":"Ride", "ready_to_plan":True})["task_id"]
    a = dict(task_id=task, date=date, start_minute=390, end_minute=420)
    b = a | dict(task_id=other)
    send("plan", values={"placements":[a,b]}, status=422)
    assert read_task(view(), task)["ready_to_plan"]
    result = send("plan", values={"placements":[a,b | {"date":initial["days"][4]["date"]}]})
    assert len(result["result"]["ids"]) == 2
    assert not read_task(view(), task)["ready_to_plan"]
    before = view()
    first = read_task(before,task)
    position = first["position"]
    prior = dict(task_id=task,status=first["status"],position=position,is_blocked=False)
    move = {"placements":[dict(task_id=task,status="in_progress",position=position+1)]}
    send("order",values=move,expected={"placements":[prior]})
    send("order",values=move,expected={"placements":[prior]},status=409)
    assert read_task(view(),task)["status"] == "in_progress"
    send("block_edit",result["result"]["ids"][0],{"name":"Trip"},base | {"end_minute":445},status=409,date=date)
    send("edit",task,{"description":"New text"},{"description":"Trip"})
    send("edit",task,{"title":"Backpack"},{"title":"Pack"})
    assert read_task(view(),task)["description"] == "New text"
    wrong_zone = dict(operation_id=str(uuid4()),kind="block_create",date=date,timezone="UTC",
                      values={"start_minute":310,"end_minute":340})
    assert api.post(COMMANDS,headers=headers,json=wrong_zone).status_code == 409
    other_headers, _ = account(api,"bob")
    attempt = dict(operation_id=str(uuid4()),kind="edit",target=task,
                   values={"description":"foreign"},expected={"description":"New text"})
    assert api.post(COMMANDS,headers=other_headers,json=attempt).status_code == 409


@pytest.mark.parametrize("synced", [False, True], ids=["ordinary", "sync"])
@pytest.mark.parametrize("undo", [False, True], ids=["reopen", "undo"])
def test_queued_completion_cannot_erase_reopened_work(api, synced, undo):
    headers, _ = account(api, "new")
    target = api.post("/tasks", headers=headers, json={"title": "Check draft"}).raise_for_status().json()["id"]
    path = f"/tasks/{target}"
    route = "/sync/battle-plan/commands"
    original = read_task(snapshot(api, headers).json(), target)
    observed = {key: original[key] for key in ("status", "completed_at", "completion_generation")}
    assert observed == {"status": "open", "completed_at": None, "completion_generation": 0}
    now = dt.datetime.now(dt.UTC)

    def action(kind, values, expected=None):
        return dict(operation_id=str(uuid4()), kind=kind, target=target, values=values, expected=expected or {})

    def send(command):
        return api.post(route, headers=headers, json=command)

    # Both old and new queues can be ahead of server time, within the allowed skew.
    captured = {"captured_at": (now + dt.timedelta(seconds=50)).isoformat()}
    queued = action("complete", captured, observed)
    legacy = action("complete", captured, {"status": "open", "completed_at": None})
    if synced:
        completed = action("complete", {"captured_at": now.isoformat()}, observed)
        receipt = send(completed).raise_for_status().json()
        if undo:
            send(action("undo", {"operation": completed["operation_id"]})).raise_for_status()
        else:
            done = observed | {"status": "completed", "completed_at": now.isoformat()}
            send(action("reopen", {}, done)).raise_for_status()
    else:
        done = api.post(path + "/complete", headers=headers).raise_for_status().json()
        if undo:
            api.post(path + "/undo-completion", headers=headers, json={"undo_token": done["undo_token"]}).raise_for_status()
        else:
            api.post(path + "/reopen", headers=headers).raise_for_status()

    tomorrow = today_in_tz("Asia/Singapore") + dt.timedelta(days=1)
    day = f"/days/{tomorrow}"
    block = dict(task_id=target, start_minute=540, end_minute=585, note="Keep the revisions")
    planned = api.post(day + "/blocks", headers=headers, json=block).raise_for_status().json()["time_blocks"]
    reminder = (now + dt.timedelta(hours=3)).isoformat()
    api.patch(path, headers=headers, json={"reminder_at": reminder, "description": "Needs more work"}).raise_for_status()
    saved = api.get(path, headers=headers).raise_for_status().json()
    assert saved["status"] == "open" and saved["completed_at"] is None and saved["completion_generation"] == 1
    assert dt.datetime.fromisoformat(saved["reminder_at"]) == dt.datetime.fromisoformat(reminder)
    assert len(planned) == 1 and planned[0].items() >= block.items()
    revision = snapshot(api, headers).json()["revision"]
    if synced:
        # An acknowledgement lost before the reopen must remain replayable.
        assert send(completed).raise_for_status().json() == receipt
    for stale in (queued, legacy):
        refused = send(stale)
        assert refused.status_code == 409 and "Review" in refused.json()["detail"]
    result = snapshot(api, headers, revision, [queued["operation_id"], legacy["operation_id"]]).json()
    assert result["revision"] == revision and not result["receipts"]
    assert api.get(path, headers=headers).raise_for_status().json() == saved
    assert api.get(day, headers=headers).raise_for_status().json()["time_blocks"] == planned


def test_completion_cycles_allow_disjoint_edits_and_distinguish_identical_instants(api):
    headers, _ = account(api, "new")
    task = api.post("/tasks", headers=headers, json={"title": "Draft"}).raise_for_status().json()
    target = task["id"]
    captured = dt.datetime.now(dt.UTC).isoformat()

    def transition(row):
        done = row["status"] == "completed"
        return dict(operation_id=str(uuid4()), target=target, kind="reopen" if done else "complete",
                    values={} if done else {"captured_at": captured},
                    expected={key: row[key] for key in ("status", "completed_at", "completion_generation")})

    def send(command, status=200):
        response = api.post(COMMANDS, headers=headers, json=command)
        assert response.status_code == status, response.text
        return response.json()

    first = transition(task)
    # An old client can still complete a Task with no prior completion cycle.
    del first["expected"]["completion_generation"]
    receipt = send(first)
    reopen = transition(read_task(snapshot(api, headers).json(), target))
    send(reopen)
    reopened = read_task(snapshot(api, headers).json(), target)
    assert reopened["completion_generation"] == 1
    assert send(first) == receipt
    fresh = transition(reopened)
    api.patch(f"/tasks/{target}", headers=headers, json={"title": "Final", "description": "Keep"}).raise_for_status()
    send(fresh | {"expected": fresh["expected"] | {"completion_generation": True}}, 409)
    second = send(fresh)
    send(reopen | {"operation_id": str(uuid4())}, 409)
    assert send(fresh) == second
    done = read_task(snapshot(api, headers).json(), target)
    assert done["title"] == "Final" and done["description"] == "Keep"
    assert done["status"] == "completed" and done["completed_at"] == reopen["expected"]["completed_at"]
    send(transition(done))
    send(fresh | {"operation_id": str(uuid4())}, 409)
    assert read_task(snapshot(api, headers).json(), target)["completion_generation"] == 2


def test_upgrade_preserves_old_queues_without_rebasing_them_over_reopen_or_undo(api, sync_app, monkeypatch):
    from app.services import assistant_storage, assistant_task_operations
    from scripts.check_assistant_accounts import scoped
    from tests.test_assistant_task_operations import confirm, draft

    headers, owner = account(api, "new")
    _, admin, runtime = sync_app
    captured = dt.datetime.now(dt.UTC).isoformat()
    expected = {"status": "open", "completed_at": None}

    def pending(title):
        task = api.post("/tasks", headers=headers, json={"title": title}).raise_for_status().json()
        return dict(operation_id=str(uuid4()), kind="complete", target=task["id"],
                    values={"captured_at": captured}, expected=expected)

    reopened = pending("Reopened")
    undone = pending("Undone")
    dated = pending("Dated Undo")
    edited = pending("Edited")
    for queued in (reopened, undone):
        path = f"/tasks/{queued['target']}"
        token = api.post(path + "/complete", headers=headers).raise_for_status().json()["undo_token"]
        if queued is reopened:
            api.post(path + "/reopen", headers=headers).raise_for_status()
        else:
            api.post(path + "/undo-completion", headers=headers, json={"undo_token": token}).raise_for_status()

    # Dated completions have an Assistant inverse instead of a Task Completion token.
    monkeypatch.setattr(assistant_storage, "get_engine", lambda: runtime)
    monkeypatch.setattr(assistant_task_operations, "get_engine", lambda: runtime)
    with scoped(owner):
        proposal = draft([{"op": "complete_at", "target": {"id": dated["target"]},
                           "when": {"kind": "day_offset", "days": -1}}], zone="Asia/Singapore")
        code, result = confirm(proposal, protocol="activity-online-v1")
        assert code == 200, result
        undo = result["receipt"]["undo"]["undo_operation_id"]
        assert assistant_task_operations.undo(
            proposal["operation_id"], undo, str(uuid4()), protocol="activity-online-v1"
        )[0] == 200

    for patch in ({"title": "Renamed"}, {"description": "Keep"}):
        api.patch(f"/tasks/{edited['target']}", headers=headers, json=patch).raise_for_status()

    # Exercise the actual migration with the original Task and Undo history,
    # without the generation that newer writers would have stored.
    with admin.begin() as connection:
        config = Config("alembic.ini")
        config.attributes["connection"] = connection
        command.downgrade(config, "056_workouts")
        command.upgrade(config, "head")
    for stale in (reopened, undone, dated):
        assert api.post(COMMANDS, headers=headers, json=stale).status_code == 409
        task = read_task(snapshot(api, headers).json(), stale["target"])
        assert task["status"] == "open" and task["completion_generation"] == 0
        fresh = stale | {"operation_id": str(uuid4()), "expected": expected | {"completion_generation": 0}}
        api.post(COMMANDS, headers=headers, json=fresh).raise_for_status()
    api.post(COMMANDS, headers=headers, json=edited).raise_for_status()
    saved = read_task(snapshot(api, headers).json(), edited["target"])
    assert saved["title"] == "Renamed" and saved["description"] == "Keep" and saved["status"] == "completed"


def test_block_edit_saves_a_grid_plan_across_midnight_as_one_exact_plan(api):
    headers, _ = account(api, "alice")

    def view():
        return api.post(SNAPSHOT, headers=headers, json=dict(revision=None, operations=[], window=True)).raise_for_status().json()

    initial = view()
    zone = initial["tasks"]["timezone"]
    date, next_date = (dt.date.fromisoformat(initial["days"][i]["date"]) for i in (3, 4))

    def send(kind, target=None, values=None, expected=None, status=200):
        body = dict(operation_id=str(uuid4()), kind=kind, target=target, values=values or {},
                    expected=expected or {}, timezone=zone, date=str(date))
        response = api.post(COMMANDS, headers=headers, json=body)
        assert response.status_code == status, response.text
        return response.json()

    block = send("block_create", values=dict(start_minute=1350, end_minute=1410))["task_id"]
    old = next(b for b in view()["days"][3]["time_blocks"] if b["id"] == block)
    base = {k: old[k] for k in ("start_minute", "end_minute", "name", "note", "task_type_id", "task_id")}
    start = dt.datetime.combine(date, dt.time(22, 30), ZoneInfo(zone))
    end = dt.datetime.combine(next_date, dt.time(0, 45), ZoneInfo(zone))
    assert "Send start_at and end_at together" in send("block_edit", block, {"start_at": start.isoformat()}, base, 422)["detail"]
    send("block_edit", block, {"start_at": start.isoformat(), "end_at": end.isoformat()}, base)

    saved = view()
    shown = [next(b for b in saved["days"][i]["time_blocks"] if b["id"] == block) for i in (3, 4)]
    assert all((dt.datetime.fromisoformat(b["start_at"]), dt.datetime.fromisoformat(b["end_at"])) == (start, end) for b in shown)
    assert [(b["start_minute"], b["end_minute"], b["minutes_in_day"]) for b in shown] == [(1350, 1440, 90), (0, 45, 45)]
    assert [saved["days"][i]["planned_minutes"] for i in (3, 4)] == [90, 45]
    # Exact plans are edited online, so the grid-based queue now refuses this block.
    assert block in saved["online_blocks"]
    send("block_edit", block, {"name": "Late"}, base | {"end_minute": 1440}, 409)


def test_window_upgrade_keeps_prior_receipts_and_invalidates_checkpoints(api, sync_app):
    from scripts.install_battle_plan_sync import upgrade_title_sync

    _, admin, runtime = sync_app
    headers, _ = account(api, "alice")
    command = intent("Before upgrade")
    receipt = api.post(COMMANDS, headers=headers, json=command).raise_for_status().json()
    previous = snapshot(api, headers).json()
    with admin.begin() as connection:
        connection.exec_driver_sql("DROP TRIGGER battle_plan_sync_projection ON google_calendar_occurrences")
    with runtime.connect() as connection:
        assert not sync_installed(connection)
    upgrade_title_sync(admin)
    upgrade_title_sync(admin)
    with runtime.connect() as connection:
        assert sync_installed(connection)
    assert api.post(COMMANDS, headers=headers, json=command).json() == receipt
    after = snapshot(api, headers, previous["revision"]).json()
    assert after["revision"] == previous["revision"] + 1
    assert [t["id"] for t in after["tasks"]["items"] if t["title"] == command["title"]] == [receipt["task_id"]]


def test_concurrent_planner_writers(api):
    """Race HTTP transactions through separate connections, including legacy writes."""
    from functools import partial
    from threading import Barrier

    headers, _ = account(api, "alice")
    first = snapshot(api, headers).json()
    task = first["tasks"]["items"][0]
    target = task["id"]

    def action(kind, values, **kwargs):
        return dict(operation_id=str(uuid4()), kind=kind, values=values, **kwargs)

    def send(body):
        return api.post(COMMANDS, headers=headers, json=body)

    def race(*writers):
        start = Barrier(len(writers))

        def run(writer):
            start.wait(timeout=5)
            return writer()

        with ThreadPoolExecutor(max_workers=len(writers)) as pool:
            replies = [pool.submit(run, writer) for writer in writers]
            return [f.result(timeout=15) for f in replies]

    def edit(field, value):
        return action("edit", {field: value}, expected={field: task[field]}, target=target)

    replies = race(
        lambda: send(edit("description", "parallel")),
        lambda: send(edit("title", "A")),
        lambda: send(edit("title", "B")),
    )
    assert replies[0].status_code == 200
    assert sorted(r.status_code for r in replies[1:]) == [200, 409]
    saved = read_task(snapshot(api, headers).json(), target)
    assert saved["description"] == "parallel" and saved["title"] in {"A", "B"}

    zone = first["tasks"]["timezone"]
    day = today_in_tz(zone) + dt.timedelta(days=4)

    def create(date, start):
        return action(
            "block_create", dict(start_minute=start, end_minute=start + 30), date=str(date), timezone=zone
        )

    same = create(day, 300)
    duplicates = race(*[lambda: send(same) for _ in range(4)])
    assert all(r.status_code == 200 and r.json() == duplicates[0].json() for r in duplicates)
    block_id = duplicates[0].json()["task_id"]

    def blocks(date):
        return api.get(f"/days/{date}", headers=headers).raise_for_status().json()["time_blocks"]

    assert [b["id"] for b in blocks(day)] == [block_id]
    old = blocks(day)[0]
    base = {k: old[k] for k in ("task_type_id", "task_id", "name", "note", "start_minute", "end_minute")}

    def resize(end):
        return send(
            action(
                "block_edit",
                {"end_minute": end},
                target=block_id,
                date=str(day),
                timezone=zone,
                expected=base,
            )
        )

    replies = race(lambda: resize(360), lambda: resize(370))
    assert sorted(r.status_code for r in replies) == [200, 409]
    assert blocks(day)[0]["end_minute"] in {360, 370}

    for i in range(3):
        fresh = day + dt.timedelta(days=i + 1)
        replies = race(
            partial(send, create(fresh, 300)),
            partial(send, create(fresh, 310)),
            partial(send, create(fresh, 480)),
        )
        assert sorted(r.status_code for r in replies) == [200, 200, 422]
        assert [b["start_minute"] for b in blocks(fresh)] in ([300, 480], [310, 480])

    ready = send(action("create", dict(title="Shared", ready_to_plan=True))).json()["task_id"]

    def plan(minute):
        return send(
            action(
                "plan",
                dict(
                    placements=[
                        dict(date=str(day), task_id=ready, start_minute=minute, end_minute=minute + 20)
                    ]
                ),
                timezone=zone,
            )
        )

    # Separate sessions may schedule the same ordinary Task at distinct times.
    # This also covers a second phone scheduling from a stale suggestion.
    replies = race(lambda: plan(540), lambda: plan(600))
    assert [r.status_code for r in replies] == [200, 200]
    assert [(b["start_minute"], b["end_minute"]) for b in blocks(day) if b["task_id"] == ready] == [
        (540, 560), (600, 620)
    ]

    # Overlapping placements still have a single winner.
    replies = race(lambda: plan(640), lambda: plan(650))
    assert sorted(r.status_code for r in replies) == [200, 422]
    assert len([b for b in blocks(day) if b["task_id"] == ready and b["start_minute"] in (640, 650)]) == 1

    # A legacy writer and a local client compete for the same interval.
    replies = race(
        lambda: send(create(day, 760)),
        lambda: api.post(
            f"/days/{day}/blocks", headers=headers, json={"start_minute": 750, "end_minute": 785}
        ),
    )
    assert sorted(r.status_code for r in replies) == [200, 422]
    assert len([b for b in blocks(day) if b["start_minute"] in (750, 760)]) == 1

    # Different block ids must still serialize overlap checks on the Day.
    for i in range(3):
        date = day + dt.timedelta(days=i + 1)
        left, right = blocks(date)

        def move(date, block, start):
            return api.patch(
                f"/days/{date}/blocks/{block['id']}",
                headers=headers,
                json=dict(start_minute=start, end_minute=start + 30),
            )

        replies = race(partial(move, date, left, 600), partial(move, date, right, 605))
        assert sorted(r.status_code for r in replies) == [200, 422]
        one, two = blocks(date)
        assert one["end_minute"] <= two["start_minute"]

    # Sessions visiting the same two dates in opposite order must serialize.
    # A retry of the winning session gets its original pair of block ids.
    def session(dates):
        placements = []
        for date in dates:
            task_id = (
                send(action("create", dict(title="Session", ready_to_plan=True)))
                .raise_for_status()
                .json()["task_id"]
            )
            placements.append(dict(date=str(date), task_id=task_id, start_minute=900, end_minute=930))
        return action("plan", dict(placements=placements), timezone=zone)

    dates = [day, day + dt.timedelta(days=1)]
    requests = [session(dates), session(reversed(dates))]
    replies = race(lambda: send(requests[0]), lambda: send(requests[1]))
    assert sorted(r.status_code for r in replies) == [200, 422]
    winner = next(i for i, r in enumerate(replies) if r.status_code == 200)
    assert send(requests[winner]).json() == replies[winner].json()
    for placement in requests[winner]["values"]["placements"]:
        assert [b["task_id"] for b in blocks(placement["date"]) if b["start_minute"] == 900] == [
            placement["task_id"]
        ]
    state = snapshot(api, headers).json()
    for placement in requests[1 - winner]["values"]["placements"]:
        assert read_task(state, placement["task_id"])["ready_to_plan"]

    # A stale delete must never erase a successful resize, even when the
    # competing editor is an ordinary REST client.
    for i in range(3):
        created = send(create(day, 1000 + i * 60)).raise_for_status().json()["task_id"]
        original = next(b for b in blocks(day) if b["id"] == created)
        delete = action(
            "block_delete",
            {},
            target=created,
            date=str(day),
            timezone=zone,
            expected={field: original[field] for field in base},
        )
        end = original["end_minute"] + 5
        removed, changed = race(
            partial(send, delete),
            partial(api.patch, f"/days/{day}/blocks/{created}", headers=headers, json={"end_minute": end}),
        )
        remaining = [b["end_minute"] for b in blocks(day) if b["id"] == created]
        if changed.status_code == 200:
            assert removed.status_code == 409 and remaining == [end]
        else:
            assert changed.status_code in (404, 422)
            assert removed.status_code == 200 and not remaining


def test_worker_listener_recovery_and_receipt_failover(api, sync_app):
    """Two ASGI lifespans and separate LISTEN connections in disposable Postgres."""
    app, admin, _ = sync_app
    headers, owner = account(api, "alice")
    peer = multi_user.create_app(review=True)
    # Share only synthetic authentication, as both workers serve the same account.
    peer.dependency_overrides.update(app.dependency_overrides)
    peer.state.battle_plan_writes = True
    peer.include_router(dev_battle_plan_sync.router, prefix="/sync")
    base = "/sync/battle-plan"

    def eventually(read):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            value = read()
            if value:
                return value
            time.sleep(0.03)
        pytest.fail("Listener did not become ready")

    def listeners():
        with admin.connect() as db:
            return set(
                db.scalars(
                    sa.text(
                        "SELECT pid FROM pg_stat_activity WHERE datname=current_database() "
                        "AND state='idle' AND query='LISTEN timebox_battle_plan'"
                    )
                )
            )

    before = eventually(listeners)
    with TestClient(peer) as other, ThreadPoolExecutor(2) as pool:
        (peer_pid,) = eventually(lambda: listeners() - before)
        revision = snapshot(api, headers).json()["revision"]
        url = f"{base}/changes?revision={revision}"
        wait = pool.submit(other.get, url, headers=headers)
        eventually(lambda: peer.state.battle_waiters.get(str(owner)))
        command = intent("Two workers")
        receipt = api.post(COMMANDS, headers=headers, json=command).raise_for_status().json()
        assert wait.result(timeout=3).raise_for_status().json() is True
        assert other.post(base + "/commands", headers=headers, json=command).json() == receipt

        # Kill only this test's second listener, leaving the primary intact.
        with admin.begin() as db:
            assert db.scalar(sa.text("SELECT pg_terminate_backend(:pid)"), {"pid": peer_pid})
        next_command = intent("Missed while reconnecting")
        saved = api.post(COMMANDS, headers=headers, json=next_command).raise_for_status().json()
        checkpoint = f"{base}/changes?revision={receipt['revision']}"
        assert other.get(checkpoint, headers=headers).json() is True
        eventually(lambda: listeners() - before - {peer_pid})
        wait = pool.submit(other.get, f"{base}/changes?revision={saved['revision']}", headers=headers)
        eventually(lambda: peer.state.battle_waiters.get(str(owner)))
        api.patch(
            f"/tasks/{saved['task_id']}", headers=headers, json={"title": "After reconnect"}
        ).raise_for_status()
        assert wait.result(timeout=3).raise_for_status().json() is True
        assert not peer.state.battle_waiters
        titles = [t["title"] for t in snapshot(api, headers).json()["tasks"]["items"]]
        assert titles.count("Two workers") == titles.count("After reconnect") == 1


@pytest.mark.skipif(os.getenv("TIMEBOX_PLANNER_PERF") != "1", reason="opt-in local performance run")
def test_large_window_cost(api, sync_app):
    """Warm and cold checkpoints for a larger synthetic account, without paid services."""
    from app.models.battle_plan import Task

    headers, owner = account(api, "new")
    _, _, runtime = sync_app
    with planner_session(runtime, owner) as db, db.begin():
        parents = [Task(title=f"Plan {i}", position=i, description="Detail " * 40) for i in range(500)]
        db.add_all(parents)
        db.flush()
        db.add_all(
            Task(title=f"Step {i}", parent_id=task.id, position=i) for task in parents for i in range(2)
        )

    def read(revision, params=None):
        return api.post(
            SNAPSHOT,
            headers=headers,
            params=params,
            json={
                "window": True,
                "revision": revision,
                "operations": [],
            },
        ).raise_for_status()

    initial = read(None).json()
    assert len(initial["tasks"]["items"]) == 500
    assert len(initial["days"]) == 8
    assert sum(len(t["subtasks"]) for t in initial["tasks"]["items"]) == 1000
    for checkpoint, incremental in [(None, False), (initial["revision"], True), (None, True)]:
        elapsed = []
        for _ in range(50):
            start = time.perf_counter()
            response = read(checkpoint, {"incremental": incremental})
            elapsed.append(1000 * (time.perf_counter() - start))
            data = response.json()
            assert data["revision"] == initial["revision"]
            assert (data["tasks"] is None) == (checkpoint is not None)
        elapsed.sort()
        print(
            f"window checkpoint={checkpoint} incremental={incremental} bytes={len(response.content)} n=50 p50={elapsed[24]:.1f} p95={elapsed[47]:.1f}"
        )


    # Compare a missed change with the same single edit and the same base.
    # The incremental path must hydrate only the changed ordinary Task.
    previous = read(None, {"incremental": True}).json()
    task = previous["tasks"]["items"][0]
    api.patch(f"/tasks/{task['id']}", headers=headers, json={"title": "Updated"}).raise_for_status()
    for hints in (True, False):
        if not hints:
            # Same account, edit and checkpoint. Simulate a missing hint chain.
            with planner_session(runtime, owner) as db, db.begin():
                db.execute(sa.text("UPDATE battle_plan_sync_revisions SET recent_tasks=NULL"))
        elapsed = []
        for _ in range(50):
            start = time.perf_counter()
            response = read(previous["revision"], {"incremental": True, "base": previous["token"]})
            elapsed.append(1000 * (time.perf_counter() - start))
            delta = response.json()
            assert delta["delta"]["task_ids"] == [row["id"] for row in previous["tasks"]["items"]]
            assert [row["title"] for row in delta["tasks"]["items"]] == ["Updated"]
            assert not delta["days"] and len(response.content) < 16_384
        elapsed.sort()
        print(f"window delta hints={hints} bytes={len(response.content)} n=50 p50={elapsed[24]:.1f} p95={elapsed[47]:.1f}")


@pytest.mark.parametrize("already_admitted", [False, True])
def test_revocation_during_command(api, sync_app, monkeypatch, already_admitted):
    """Revocation and command acceptance have one ordering, including in-flight requests."""
    _, admin, runtime = sync_app
    headers, owner = account(api, "alice")
    command = intent("In flight")
    reached, release = Event(), Event()
    original = dev_battle_plan_sync.active_owner

    def pause(db, identity):
        if already_admitted:
            current = original(db, identity)
        reached.set()
        assert release.wait(8)
        return current if already_admitted else original(db, identity)

    def revoke():
        with admin.begin() as db:
            db.execute(
                sa.text("UPDATE accounts SET interactive_revoked_at=now() WHERE id=:id"), {"id": owner}
            )

    monkeypatch.setattr(dev_battle_plan_sync, "active_owner", pause)
    with ThreadPoolExecutor(2) as pool:
        write = pool.submit(api.post, COMMANDS, headers=headers, json=command)
        try:
            assert reached.wait(5)
            revoked = pool.submit(revoke)
            if already_admitted:
                # Verify a database lock wait, independent of thread scheduling.
                deadline = time.monotonic() + 4
                while time.monotonic() < deadline:
                    with admin.connect() as db:
                        if db.scalar(
                            sa.text("""
                            SELECT EXISTS(SELECT 1 FROM pg_stat_activity
                            WHERE datname=current_database() AND wait_event_type='Lock'
                            AND query LIKE 'UPDATE accounts SET interactive_revoked_at%')
                        """)
                        ):
                            break
                    time.sleep(0.02)
                else:
                    pytest.fail("Revocation did not wait for the admitted transaction")
            else:
                revoked.result(timeout=4)
        finally:
            release.set()
        assert write.result(timeout=5).status_code == (200 if already_admitted else 403)
        revoked.result(timeout=5)
    assert api.post(COMMANDS, headers=headers, json=command).status_code == 403
    with planner_session(runtime, owner) as db:
        assert db.scalar(sa.text("SELECT count(*) FROM tasks WHERE title='In flight'")) == int(
            already_admitted
        )
        assert db.scalar(
            sa.text("SELECT count(*) FROM battle_plan_sync_receipts WHERE operation_id=:op"),
            {"op": command["operation_id"]},
        ) == int(already_admitted)


def test_incremental_window_membership_receipts_isolation_and_cache_loss(api):
    alice, _ = account(api, "alice")
    bob, _ = account(api, "bob")

    def pull(previous=None, headers=alice, operations=(), token=None):
        params = {"incremental": True}
        if previous:
            params["base"] = token or previous["token"]
        return api.post("/sync/battle-plan/snapshot", headers=headers, params=params, json={
            "revision": previous["revision"] if previous else None, "window": True, "operations": operations,
        }).raise_for_status().json()

    first = pull()
    assert first["delta"] is None and len(first["days"]) == 8
    assert "token" not in snapshot(api, alice).json()
    assert pull(first)["tasks"] is None
    task = first["tasks"]["items"][0]
    command = intent("Edited", task["id"], task["title"])
    receipt = api.post(COMMANDS, json=command, headers=alice).raise_for_status().json()
    changed = pull(first, operations=[command["operation_id"]])
    assert changed["receipts"] == [receipt]
    assert changed["delta"]["base"] == first["token"]
    assert changed["delta"]["revision"] == first["revision"]
    assert changed["delta"]["task_ids"] == [t["id"] for t in first["tasks"]["items"]]
    assert [t["title"] for t in changed["tasks"]["items"]] == ["Edited"]
    assert len(changed["delta"]["day_clocks"]) == 8
    assert len(changed["days"]) < 8
    # A token from another account or an evicted basis can never suppress rows.
    for token in (pull(headers=bob)["token"], uuid4().hex):
        full = pull(first, token=token)
        assert full["delta"] is None and len(full["tasks"]["items"]) == 3
    child = api.post("/tasks", headers=alice, json={"title": "Nested", "parent_id": task["id"]})
    child.raise_for_status()
    nested = pull(changed)
    assert nested["tasks"]["items"][0]["subtasks"][0]["title"] == "Nested"
    assert len(nested["tasks"]["items"]) == 1
    api.delete(f"/tasks/{task['id']}", headers=alice).raise_for_status()
    removed = pull(nested)
    assert task["id"] not in removed["delta"]["task_ids"]
    assert removed["delta"]["task_ids"] == [t["id"] for t in pull()["tasks"]["items"]]
    date = first["days"][4]["date"]
    api.post(COMMANDS, headers=alice, json={
        "operation_id": str(uuid4()), "kind": "block_create", "date": date,
        "timezone": first["tasks"]["timezone"], "expected": {},
        "values": {"start_minute": 500, "end_minute": 530, "name": "Delta"},
    }).raise_for_status()
    day = pull(removed)
    assert day["tasks"]["items"] == []
    assert [row["date"] for row in day["days"]] == [date]
    assert list(day["recurring"]) == [date]
    api.app.state.planner_bases = dev_battle_plan_sync.PlannerBases()
    assert pull(removed)["delta"] is None


def test_incremental_related_inputs_and_bulk_writes(api, sync_app, monkeypatch):
    from app.services.battle_plan import tasks

    headers, owner = account(api, "alice")
    _, _, runtime = sync_app
    project = api.post("/projects", headers=headers, json={"name": "Launch"}).raise_for_status().json()
    kind = api.post("/task-types", headers=headers, json={"name": "Work"}).raise_for_status().json()
    task = api.post("/tasks", headers=headers, json={
        "title": "Write", "project_id": project["id"], "task_type_id": kind["id"],
    }).raise_for_status().json()
    child = api.post("/tasks", headers=headers, json={
        "title": "Draft", "parent_id": task["id"],
    }).raise_for_status().json()
    hydrated = []
    original = tasks._to_read

    def record(row, *args, **kwargs):
        hydrated.append(row.id)
        return original(row, *args, **kwargs)

    monkeypatch.setattr(tasks, "_to_read", record)

    def read(last=None):
        params = {"incremental": True}
        if last:
            params["base"] = last["token"]
        return api.post(SNAPSHOT, headers=headers, params=params, json={
            "revision": last["revision"] if last else None, "operations": [], "window": True,
        }).raise_for_status().json()

    previous = read()
    for statement, key in [
        ("UPDATE projects SET name='Release' WHERE id=:id", project["id"]),
        ("UPDATE task_types SET name='Writing' WHERE id=:id", kind["id"]),
        ("UPDATE tasks SET title='Step' WHERE id=:id", child["id"]),
        ("UPDATE tasks SET position=-1 WHERE id=:id", task["id"]),
        ("DELETE FROM tasks WHERE id=:id", child["id"]),
    ]:
        with planner_session(runtime, owner) as db, db.begin():
            db.execute(sa.text(statement), {"id": key})
        hydrated.clear()
        delta = read(previous)
        assert hydrated == [task["id"]]
        full = read()
        assert delta["tasks"]["items"] == [read_task(full, task["id"])]
        assert delta["delta"]["task_ids"] == [row["id"] for row in full["tasks"]["items"]]
        previous = delta

    day = previous["delta"]["day_clocks"]
    date = sorted(day)[4]
    api.post(f"/days/{date}/blocks", headers=headers, json={
        "task_id": task["id"], "start_minute": 660, "end_minute": 720,
    }).raise_for_status()
    assert read(previous)["tasks"]["items"][0]["planned_dates"] == [date]


def test_bounded_revision_hints_and_fallbacks(api, sync_app, monkeypatch):
    from scripts.install_battle_plan_sync import upgrade_change_hints

    _, admin, runtime = sync_app
    headers, owner = account(api, "alice")
    calls = []
    original = dev_battle_plan_sync.task_manifest

    def record(db, ids=None):
        calls.append(ids)
        return original(db, ids)

    monkeypatch.setattr(dev_battle_plan_sync, "task_manifest", record)

    def pull(previous=None):
        calls.clear()
        return api.post(SNAPSHOT, headers=headers, params={
            "incremental": True, "base": previous["token"] if previous else "",
        }, json={
            "window": True, "operations": [], "revision": previous["revision"] if previous else None,
        }).raise_for_status().json()

    first = pull()
    a, b = [row["id"] for row in first["tasks"]["items"][:2]]

    def update(*targets):
        with planner_session(runtime, owner) as db, db.begin():
            for key in targets:
                db.execute(sa.text("UPDATE tasks SET title=title || '!' WHERE id=:id"), {"id": key})

    update(a)
    update(b)
    second = pull(first)
    assert calls == [sorted([a, b])]
    assert {row["id"] for row in second["tasks"]["items"]} == {a, b}
    update(a, a)
    third = pull(second)
    assert calls == [[a]]
    update(a, b)
    fourth = pull(third)
    assert calls == [None]
    assert {row["id"] for row in fourth["tasks"]["items"]} == {a, b}
    for _ in range(33):
        update(a)
    fifth = pull(fourth)
    assert calls == [None]
    with planner_session(runtime, owner) as db:
        assert db.scalar(sa.text("SELECT cardinality(recent_tasks) FROM battle_plan_sync_revisions")) == 33
    with admin.begin() as connection:
        connection.exec_driver_sql("ALTER TABLE battle_plan_sync_revisions DROP COLUMN recent_tasks")
    # A changed window against a pre-upgrade database uses the original manifest.
    assert pull(fourth)["tasks"]["items"] == fifth["tasks"]["items"]
    assert calls == [None]
    upgrade_change_hints(admin)
    upgrade_change_hints(admin)
    update(b)
    after = pull(fifth)
    assert calls == [[b]]
    assert read_task(after, b) == read_task(pull(), b)

    date = sorted(after["delta"]["day_clocks"])[3]
    block = api.post(COMMANDS, headers=headers, json={
        "operation_id": str(uuid4()), "kind": "block_create", "date": date,
        "timezone": after["tasks"]["timezone"], "expected": {},
        "values": {"start_minute": 600, "end_minute": 630, "name": "Read"},
    }).raise_for_status().json()["task_id"]
    before_resize = pull()
    api.patch(f"/days/{date}/blocks/{block}", headers=headers, json={"end_minute": 645}).raise_for_status()
    resized = pull(before_resize)
    assert calls == []
    assert not resized["tasks"]["items"]
    assert [row["date"] for row in resized["days"]] == [date]
    assert any(row["id"] == block and row["end_minute"] == 645 for row in resized["days"][0]["time_blocks"])


def test_default_type_paths_replay_dependencies_and_stale_branch(api):
    headers, _ = account(api, "alice")
    bob, _ = account(api, "bob")
    route = "/sync/battle-plan/commands"

    def send(body, status=200):
        response = api.post(route, headers=headers, json=body)
        assert response.status_code == status, response.text
        return response.json()

    def paths(auth):
        return {item["name"]: item["id"] for item in snapshot(api, auth).json()["task_types"]}

    assert snapshot(api, headers).json()["writes_enabled"]
    create = dict(operation_id=str(uuid4()), kind="type_create",
                  values={"name": "desk/write", "paths": ["desk", "desk/write"]})
    receipt = send(create)
    assert send(create) == receipt
    root, leaf = receipt["result"]["ids"]
    assert receipt["task_id"] == leaf
    assert paths(headers)["desk"] == root and "desk" not in paths(bob)
    task = send(dict(operation_id=str(uuid4()), kind="create", values={"title": "Draft", "task_type_id": leaf}))
    change = dict(operation_id=str(uuid4()), kind="type_edit", target=root,
                  expected={"name": "desk", "children": [{"name": "desk/write", "task_type_id": leaf}]},
                  values={"name": "office/work", "paths": ["office"]})
    send(change | {"expected": {"name": "desk", "children": []}}, 409)
    updated = send(change)
    assert send(change) == updated
    assert paths(headers)["office"] == updated["result"]["ids"][0]
    assert paths(headers)["office/work/write"] == leaf
    assert read_task(snapshot(api, headers).json(), task["task_id"])["task_type"]["name"] == "office/work/write"
    send(change | {"operation_id": str(uuid4())}, 409)
    assert api.post(route, headers=bob, json=change).status_code == 409


def test_archive_is_atomic_replayable_and_checks_selected_tasks(api):
    headers, _ = account(api, "alice")

    def send(kind, values, code=200, **options):
        body = {"operation_id": str(uuid4()), "kind": kind, "values": values, **options}
        response = api.post("/sync/battle-plan/commands", headers=headers, json=body)
        assert response.status_code == code, response.text
        return response.json()

    selected = []
    for title in ["One", "Two"]:
        task_id = send("create", {"title": title})["task_id"]
        selected.append({"title": title, "task_id": task_id})
        send("complete", {"captured_at": dt.datetime.now(dt.UTC).isoformat()},
             target=task_id, expected={"status": "open", "completed_at": None})
    send("archive", {"placements": [selected[0], selected[1] | {"title": "Old"}]}, 409)
    assert read_task(snapshot(api, headers).json(), selected[0]["task_id"])["title"] == "One"
    operation = str(uuid4())
    result = send("archive", {"placements": selected}, operation_id=operation)
    assert send("archive", {"placements": selected}, operation_id=operation) == result
    send("archive", {"placements": selected}, 409)
    remaining = {t["id"] for t in snapshot(api, headers).json()["tasks"]["items"]}
    assert remaining.isdisjoint(p["task_id"] for p in selected)


def test_trash_undo_requires_the_same_deletion(api):
    headers, _ = account(api, "alice")

    def send(kind, target=None, values=None, expected=None, code=200, **options):
        body = dict(operation_id=str(uuid4()), kind=kind, target=target, values=values or {}, expected=expected or {})
        response = api.post("/sync/battle-plan/commands", headers=headers, json=body | options)
        assert response.status_code == code, response.text
        return response.json()

    task = send("create", values={"title": "Parent"})["task_id"]
    child = send("create", values={"title": "Child", "parent_id": task})["task_id"]
    for target, observed in [(child, {"title": "Child", "checked": False}),
                             (task, {"title": "Parent", "status": "open"})]:
        send("trash", target, expected=observed | {"title": "Stale"}, code=409)
        first = send("trash", target, expected=observed)
        assert send("trash", target, expected=observed, operation_id=first["operation_id"]) == first
        undo = {"operation": first["operation_id"]}
        send("undo_trash", target, undo)
        second = send("trash", target, expected=observed)
        send("undo_trash", target, undo, code=409)
        send("undo_trash", target, {"operation": second["operation_id"]})
        assert read_task(snapshot(api, headers).json(), task)["subtasks"][0]["id"] == child


def test_check_with_the_title_seen_requires_review_after_a_rename(api):
    headers, _ = account(api, "alice")

    def send(kind, target=None, values=None, expected=None, code=200, **options):
        body = dict(operation_id=str(uuid4()), kind=kind, target=target, values=values or {}, expected=expected or {})
        response = api.post("/sync/battle-plan/commands", headers=headers, json=body | options)
        assert response.status_code == code, response.text
        return response.json()

    task = send("create", values={"title": "Draft quote"})["task_id"]
    child = send("create", values={"title": "Check brief", "parent_id": task})["task_id"]

    def saved():
        row = read_task(snapshot(api, headers).json(), task)["subtasks"][0]
        return row["title"], row["checked"]

    seen = {"checked": False, "title": " Check brief "}
    first = send("check", child, {"checked": True}, seen)
    assert send("check", child, {"checked": True}, seen, operation_id=first["operation_id"]) == first
    send("check", child, {"checked": False}, {"checked": True, "title": "Check brief"})
    send("edit", child, {"title": "Send signed quote"}, {"title": "Check brief"})
    send("check", child, {"checked": True}, {"checked": False, "title": "Check brief"}, code=409)
    send("check", child, {"checked": True}, {"checked": False, "title": None}, code=409)
    send("check", child, {"checked": True}, {"checked": False, "position": 0}, code=409)
    assert saved() == ("Send signed quote", False)
    # A check queued by an older client keeps its original contract.
    send("check", child, {"checked": True}, {"checked": False})
    assert saved() == ("Send signed quote", True)


def test_created_identities_report_the_values_a_queued_edit_must_match(api):
    """An offline follow-up can only guess the position or inherited Task Type
    of a record it just created. Trash and new paths make those guesses wrong."""
    headers, _ = account(api, "alice")
    window = api.post(SNAPSHOT, headers=headers, json=dict(revision=None, operations=[], window=True)).json()
    date, zone = window["days"][3]["date"], window["tasks"]["timezone"]

    def send(kind, target=None, values=None, expected=None, code=200, **options):
        body = dict(operation_id=str(uuid4()), kind=kind, target=target, values=values or {},
                    expected=expected or {}, timezone=zone, **options)
        response = api.post(COMMANDS, headers=headers, json=body)
        assert response.status_code == code, response.text
        if code == 200:
            assert api.post(COMMANDS, headers=headers, json=body).json() == response.json()
        return response.json()

    first = send("create", values={"title": "First"})
    last = send("create", values={"title": "Last"})
    send("trash", last["task_id"], expected={"title": "Last", "status": "open"})
    guess = first["result"]["created"][0]["position"] + 1
    supplier = send("create", values={"title": "Call supplier"})
    saved = supplier["result"]["created"][0]
    assert saved["position"] == guess + 1
    row = read_task(snapshot(api, headers).json(), supplier["task_id"])
    assert saved == {"position": row["position"], "task_type_id": row["task_type_id"]}

    def move(position, code=200):
        return send("order", code=code, values={"placements": [
            dict(task_id=supplier["task_id"], status="in_progress", position=0)]}, expected={"placements": [
                dict(task_id=supplier["task_id"], status="open", position=position, is_blocked=False)]})
    move(guess, 409)
    move(saved["position"])
    assert read_task(snapshot(api, headers).json(), supplier["task_id"])["status"] == "in_progress"

    # The title-only command creates the same kind of row.
    legacy = api.post(COMMANDS, headers=headers, json=intent("Legacy")).raise_for_status().json()
    row = read_task(snapshot(api, headers).json(), legacy["task_id"])
    assert legacy["result"]["created"] == [{"position": row["position"], "task_type_id": None}]

    fields = dict(name="Review footage", note=None, task_id=None, start_minute=60, end_minute=90)
    block = send("block_create", values=fields | {"task_type_path": "studio prep"}, date=date)
    type_id = block["result"]["created"][0]["task_type_id"]
    types = {t["name"]: t["id"] for t in snapshot(api, headers).json()["task_types"]}
    assert type_id == types["studio prep"]
    send("block_edit", block["task_id"], {"note": "Bring cards"}, fields | {"task_type_id": None}, 409, date=date)
    send("block_edit", block["task_id"], {"note": "Bring cards"}, fields | {"task_type_id": type_id}, date=date)
    send("block_delete", block["task_id"], {}, fields | {"note": "Bring cards", "task_type_id": type_id}, date=date)

    typed = send("create", values={"title": "Mix", "task_type_path": "sound check"})
    typed_id = typed["result"]["created"][0]["task_type_id"]
    plan = send("plan", values={"placements": [
        dict(task_id=typed["task_id"], date=date, start_minute=120, end_minute=150)]})
    assert plan["result"]["created"] == [{"task_type_id": typed_id}]


def test_a_first_deadline_that_changed_elsewhere_is_a_reviewable_conflict(api):
    headers, _ = account(api, "alice")

    def send(kind, target=None, values=None, expected=None, code=200):
        body = dict(operation_id=str(uuid4()), kind=kind, target=target, values=values or {}, expected=expected or {})
        response = api.post("/sync/battle-plan/commands", headers=headers, json=body)
        assert response.status_code == code, response.text
        return response.json()

    empty = {"deadline_at": None, "deadline_date": None}
    for remote in [{"deadline_at": "2027-01-06T06:00:00Z"}, {"deadline_date": "2027-01-06"}]:
        task = send("create", values={"title": "Book venue"})["task_id"]
        send("edit", task, remote, empty)
        saved = read_task(snapshot(api, headers).json(), task)
        conflict = send("edit", task, {"deadline_date": "2027-01-08"}, empty, 409)
        assert conflict["detail"] == "The planner changed. Review the saved change."
        assert read_task(snapshot(api, headers).json(), task) == saved
        # The same edit applies once it expects the saved deadline.
        send("edit", task, {"deadline_at": None, "deadline_date": "2027-01-08"}, {key: saved[key] for key in empty})
        # A deadline removed elsewhere conflicts too, instead of matching empty.
        send("edit", task, {"deadline_date": None}, empty | {"deadline_date": "2027-01-08"})
        send("edit", task, {"deadline_date": "2027-01-09"}, empty | {"deadline_date": "2027-01-08"}, 409)


def test_two_devices_completing_one_task_is_a_reviewable_conflict(api):
    headers, _ = account(api, "alice")

    def send(kind, target=None, values=None, expected=None, code=200):
        body = dict(operation_id=str(uuid4()), kind=kind, target=target, values=values or {}, expected=expected or {})
        response = api.post("/sync/battle-plan/commands", headers=headers, json=body)
        assert response.status_code == code, response.text
        return response.json()

    task = send("create", values={"title": "Write report"})["task_id"]
    row = read_task(snapshot(api, headers).json(), task)
    expected = {key: row[key] for key in ("status", "completed_at", "completion_generation")}
    values = {"captured_at": dt.datetime.now(dt.UTC).isoformat(), "running_id": None, "keep_id": None}
    send("complete", task, values, expected)
    assert send("complete", task, values, expected, 409)["detail"] == "The planner changed. Review the saved change."


def test_undo_accepts_the_state_a_client_shows_while_waiting(api):
    headers, _ = account(api, "alice")

    def send(kind, target=None, values=None, expected=None, code=200):
        body = dict(operation_id=str(uuid4()), kind=kind, target=target, values=values or {}, expected=expected or {})
        response = api.post("/sync/battle-plan/commands", headers=headers, json=body)
        assert response.status_code == code, response.text
        return response.json()

    task = send("create", values={"title": "Review invoice"})["task_id"]
    send("edit", task, {"is_blocked": True, "blocking_reason": "Need receipt"},
         {"is_blocked": False, "blocking_reason": None})
    row = read_task(snapshot(api, headers).json(), task)
    done = send("complete", task, {"captured_at": dt.datetime.now(dt.UTC).isoformat(), "running_id": None},
                {key: row[key] for key in ("status", "completed_at", "completion_generation")})
    # The server restores its own record, never the client's copy of it.
    send("undo", task, {"operation": done["operation_id"], "previous": "open",
                        "restored": {"is_blocked": True, "blocking_reason": "Client copy"}})
    restored = {"is_blocked": True, "blocking_reason": "Need receipt"}
    assert read_task(snapshot(api, headers).json(), task).items() >= restored.items()
    send("edit", task, {"title": "Review final invoice", "blocking_reason": "Receipt missing"},
         {"title": "Review invoice"} | restored)
    assert read_task(snapshot(api, headers).json(), task)["blocking_reason"] == "Receipt missing"


def test_series_creation_retry_is_scoped_to_its_planner(api):
    alice, _ = account(api, "alice")
    bob, _ = account(api, "bob")
    body = {"creation_id": str(uuid4()), "mode": "scheduled", "frequency": "daily",
            "start_date": today_in_tz("Asia/Singapore").isoformat(), "cycle_limit": 1}

    def submit(headers, title):
        return api.post("/recurring-templates", headers=headers, json={**body, "title": title}).raise_for_status().json()

    first = submit(alice, "Alice reading")
    second = submit(bob, "Bob reading")
    assert first["title"] == "Alice reading"
    assert second["title"] == "Bob reading"
    assert submit(alice, "Alice reading")["current_tasks"] == first["current_tasks"]
    assert submit(bob, "Bob reading")["current_tasks"] == second["current_tasks"]


def test_an_explicit_type_choice_beats_classification_it_never_saw(sync_app, api):
    _, admin, _ = sync_app
    headers, _ = account(api, "alice")

    def send(kind, target=None, values=None, expected=None, code=200):
        body = dict(operation_id=str(uuid4()), kind=kind, target=target, values=values or {}, expected=expected or {})
        response = api.post(COMMANDS, headers=headers, json=body)
        assert response.status_code == code, response.text
        return response.json()

    def new_type(name):
        return send("type_create", values={"name": name, "paths": [name]})["result"]["ids"][0]

    writing, research = new_type("draft writing"), new_type("draft research")
    empty = {"task_type_id": None, "description": ""}
    for choice in (None, research):
        for automatic in (True, False):
            task = send("create", values={"title": "Prepare outline", "task_type_id": None})["task_id"]
            with admin.begin() as db:
                db.execute(sa.text("UPDATE tasks SET task_type_id=:type, inference_token=:token WHERE id=:id"),
                           {"type": writing, "token": "applied:x" if automatic else None, "id": task})
            # Only a type no person chose may be replaced without review.
            send("edit", task, {"task_type_id": choice, "description": "Add captions"}, empty,
                 200 if automatic else 409)
            row = read_task(snapshot(api, headers).json(), task)
            assert (row["task_type_id"], row["description"]) == (
                (choice, "Add captions") if automatic else (writing, ""))


def test_planner_types_include_lifetime_block_usage_even_without_task_changes(api):
    alice, _ = account(api, "alice")
    bob, _ = account(api, "bob")
    def add_type(headers, name):
        return api.post("/task-types", headers=headers, json={"name": name}).raise_for_status().json()["id"]

    research, storage, writing = [add_type(alice, name) for name in ("research", "storage", "writing")]
    other = add_type(bob, "research")
    for day, kind in enumerate((research, storage, research), start=1):
        api.post(f"/days/2025-01-0{day}/blocks", headers=alice, json={
            "task_type_id": kind, "start_minute": 810, "end_minute": 830,
        }).raise_for_status()
    first = snapshot(api, alice).json()
    again = snapshot(api, alice, first["revision"]).json()
    assert again["tasks"] is None
    window = api.post(SNAPSHOT, headers=alice, json={"window": True, "operations": [], "revision": None}).raise_for_status().json()
    for response in (first, again, window):
        counts = {row["id"]: row["usage_count"] for row in response["task_types"]}
        assert [counts[kind] for kind in (research, storage, writing)] == [2, 1, 0]
        assert other not in counts
    assert next(row for row in snapshot(api, bob).json()["task_types"] if row["id"] == other)["usage_count"] == 0
