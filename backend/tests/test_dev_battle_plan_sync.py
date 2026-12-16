import datetime as dt
import os
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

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
            monkeypatch.setenv("TIMEBOX_BATTLE_PLAN_SYNC", "1")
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


def test_dev_gate_installs_neither_routes_nor_schema_when_disabled(sync_app, monkeypatch):
    app, admin, _ = sync_app
    monkeypatch.setenv("TIMEBOX_BATTLE_PLAN_SYNC", "true")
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
    now += dt.timedelta(days=1)
    second = snapshot(api, alice, first["revision"]).json()
    second_task = next(item for item in second["tasks"]["items"] if item["title"] == "Daily review")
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
    assert kind in baseline["task_types"]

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
    assert renamed_kind in retyped["task_types"]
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
