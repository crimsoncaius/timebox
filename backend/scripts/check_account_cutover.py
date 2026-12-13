"""Run from backend with python -m scripts.check_account_cutover. Requires Docker."""

import os
import secrets
import subprocess
import time
from contextlib import contextmanager
from unittest.mock import patch
from uuid import uuid4

import pytest
import sqlalchemy as sa
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from alembic import command
from app.core.config import get_settings
from app.core.time import utc_now
from app.models.account import Account, Invitation
from app.multi_user import create_app, google_identity
from app.services.accounts import AccessDenied, GoogleIdentity, bind_planner, planner_session, sign_in
from scripts.account_cutover import PLANNER_TABLES, grant_runtime, rehearse
from scripts.check_assistant_accounts import exercise_assistants


def exercise_api(admin, runtime, first, second, owner, other):
    settings = get_settings()
    with (
        patch.object(settings, "supabase_url", "https://example.invalid"),
        patch.object(settings, "supabase_publishable_key", "test"),
        patch("app.multi_user.get_engine", return_value=runtime) as engine,
        patch("app.api.routes.account_controls.get_engine", return_value=runtime),
        patch("app.api.routes.mcp_auth.get_engine", return_value=runtime),
    ):
        engine.return_value = admin
        with pytest.raises(RuntimeError, match="row security"):
            create_app()
        engine.return_value = runtime
        app = create_app(review=True)
        with TestClient(app) as client:
            for path in ["/health", "/ready"]:
                assert client.get(path).json() == {"status": "ok"}
            for headers in [{}, {"X-API-Key": "legacy"}, {"Authorization": "Bearer invalid"}]:
                assert client.get("/projects", headers=headers).status_code == 401
            app.dependency_overrides[google_identity] = lambda: GoogleIdentity(
                uuid4(), "third", "third@example.org"
            )
            assert client.post("/auth/session", json={"timezone": "UTC"}).status_code == 403
            assert client.get("/projects").status_code == 403
            app.dependency_overrides[google_identity] = lambda: first
            assert client.post("/auth/session", json={"timezone": "Invalid"}).status_code == 422
            assert client.post("/auth/session", json={"timezone": "Asia/Singapore"}).json() == {
                "account_id": str(owner),
                "timezone": "UTC",
            }
            project = client.post("/projects", json={"name": "Shared spelling"}).json()["id"]
            task = client.post("/tasks", json={"title": "Owner only", "project_id": project}).json()["id"]
            assert "Owner only" in client.get(f"/change-history?task_id={task}").text
            app.dependency_overrides[google_identity] = lambda: second
            with admin.begin() as connection:
                connection.exec_driver_sql("ALTER TABLE projects DISABLE ROW LEVEL SECURITY")
            assert client.get("/ready").status_code == 503
            assert client.get("/projects").status_code == 403
            with admin.begin() as connection:
                connection.exec_driver_sql("ALTER TABLE projects ENABLE ROW LEVEL SECURITY")
            assert client.post("/auth/session", json={"timezone": "UTC"}).json() == {
                "account_id": str(other),
                "timezone": "Asia/Singapore",
            }
            assert client.post("/projects", json={"name": "Shared spelling"}).status_code == 201
            assert "Owner only" not in client.get("/change-history").text
            assert not client.get(f"/change-history?task_id={task}").json()["items"]
            assert project not in [item["id"] for item in client.get("/projects").json()]
            assert client.get("/planner/health").json()["timezone"] == "Asia/Singapore"
            foreign_order = client.post("/projects/reorder", json={"project_ids": [project]})
            missing_order = client.post("/projects/reorder", json={"project_ids": [2147483647]})
            assert foreign_order.status_code == missing_order.status_code >= 400
            assert foreign_order.json() == missing_order.json()
            for path in [
                "/tasks",
                "/trends?period=day&anchor=2026-12-12",
                "/days/2026-12-12/summary",
                "/days/2026-12-12",
                "/days/chronicle?month=2026-12",
                "/task-types",
                "/recurring-templates",
            ]:
                response = client.get(path)
                assert response.status_code == 200 and "Owner only" not in response.text, path
            for path, body in [
                (f"/projects/{project}", {"name": "Changed"}),
                (f"/tasks/{task}", {"title": "Changed"}),
            ]:
                response = client.patch(path, json=body)
                missing = client.patch(path.rsplit("/", 1)[0] + "/2147483647", json=body)
                assert response.status_code == missing.status_code == 404
                assert response.json() == missing.json()
            for field, foreign in [("project_id", project), ("parent_id", task)]:
                response = client.post("/tasks", json={"title": "Invalid", field: foreign})
                assert response.status_code in (400, 404, 422), response.text
            app.dependency_overrides[google_identity] = lambda: first
            assert "Owner only" in client.get("/tasks").text
            for status in ["pending_deletion", "suspended"]:
                with admin.begin() as connection:
                    connection.execute(sa.update(Account).where(Account.id == owner).values(status=status))
                assert client.get("/projects").status_code == 403
                assert client.post("/auth/session", json={"timezone": "UTC"}).status_code == 403
            app.dependency_overrides[google_identity] = lambda: second
            assert client.get("/projects").status_code == 200


def exercise(admin, runtime):
    owner, provider = uuid4(), uuid4()
    with admin.begin() as connection:
        connection.execute(
            sa.insert(Account).values(
                id=owner,
                supabase_id=provider,
                google_subject="first",
                email="first@example.org",
                created_at=utc_now(),
            )
        )
        connection.exec_driver_sql("INSERT INTO projects(name) VALUES ('Private')")
        connection.exec_driver_sql(
            "INSERT INTO activity_state(id,enabled,cursor,reporting_timezone) VALUES (1,true,0,'UTC')"
        )
        connection.execute(sa.insert(Invitation).values(email="second@example.org", issued_at=utc_now()))
        grant_runtime(connection)
    second = GoogleIdentity(uuid4(), "second", "second@example.org", utc_now())
    with Session(runtime) as db, pytest.raises(AccessDenied):
        sign_in(db, second, "Asia/Singapore")
    with pytest.raises(ValueError, match="verified active owner"):
        rehearse(admin, owner, provider, "wrong")
    rehearse(admin, owner, provider, "first")
    with Session(runtime) as db:
        other = sign_in(db, second, "Asia/Singapore")
        assert sign_in(db, second, "UTC") == other
    with Session(runtime) as db, db.begin():
        for table in PLANNER_TABLES:
            assert db.scalar(sa.text(f"SELECT row_security_active('{table}')")), table
            assert db.scalar(sa.text(f"SELECT count(*) FROM {table}")) == 0, table
    with (
        Session(runtime) as db,
        db.begin(),
        pytest.raises(sa.exc.ProgrammingError, match="row-level security"),
        db.begin_nested(),
    ):
        db.execute(sa.text("INSERT INTO projects(name) VALUES ('Missing context')"))
    for account, zone in [(owner, "UTC"), (other, "Asia/Singapore")]:
        with planner_session(runtime, account) as db, db.begin():
            assert db.execute(sa.text("SELECT reporting_timezone FROM activity_state")).scalar_one() == zone
            category, name = db.execute(sa.text("SELECT id, name FROM task_types")).one()
            assert name == "unspecified"
            if account == owner:
                first_category = category
                first_project = db.execute(sa.text("SELECT id FROM projects")).scalar_one()
            else:
                assert not db.execute(sa.text("SELECT * FROM projects")).all()
                assert (
                    db.execute(
                        sa.text("DELETE FROM projects WHERE id=:project"), {"project": first_project}
                    ).rowcount
                    == 0
                )
                db.execute(sa.text("INSERT INTO projects(name) VALUES ('Private')"))
                with pytest.raises(AccessDenied):
                    bind_planner(db.connection(), owner)
                with pytest.raises(sa.exc.IntegrityError, match="foreign key constraint"), db.begin_nested():
                    db.execute(
                        sa.text("UPDATE task_types SET merged_into_id=:foreign"), {"foreign": first_category}
                    )
                with pytest.raises(sa.exc.ProgrammingError, match="row-level security"), db.begin_nested():
                    db.execute(sa.text("UPDATE projects SET account_id=:foreign"), {"foreign": owner})
            db.execute(sa.text("INSERT INTO days(date) VALUES ('2026-12-12')"))
            db.execute(
                sa.text(
                    "INSERT INTO time_blocks(lane,task_type_id,start_at) VALUES ('actual',:type,'2026-12-12 12:00Z')"
                ),
                {"type": category},
            )
            with (
                pytest.raises(sa.exc.IntegrityError, match="ex_time_blocks_actual_no_overlap"),
                db.begin_nested(),
            ):
                db.execute(
                    sa.text(
                        "INSERT INTO time_blocks(lane,task_type_id,start_at,end_at) VALUES ('actual',:type,'2026-12-12 13:00Z','2026-12-12 14:00Z')"
                    ),
                    {"type": category},
                )
    exercise_assistants(admin, runtime, owner, other)
    exercise_api(admin, runtime, GoogleIdentity(provider, "first", "first@example.org"), second, owner, other)
    with planner_session(runtime, other) as db:
        assert db.scalar(sa.text("SELECT id FROM projects")) != first_project
        db.commit()
        assert db.scalar(sa.text("SELECT reporting_timezone FROM activity_state")) == "Asia/Singapore"
        db.rollback()
        with admin.begin() as connection:
            connection.execute(sa.update(Account).where(Account.id == other).values(status="suspended"))
        with pytest.raises(AccessDenied):
            db.execute(sa.text("SELECT * FROM projects"))
    with runtime.connect() as connection:
        assert connection.scalar(sa.text("SELECT count(*) FROM projects")) == 0
    print(
        f"Verified explicit owner, atomic provisioning, {len(PLANNER_TABLES)} scoped tables, pooled reuse, foreign keys, unique names, dates and overlapping timers."
    )


@contextmanager
def disposable_database(*, revision="head", include_container=False, postgres_major=17):
    password = secrets.token_hex(24)
    container = subprocess.check_output(
        [
            "docker",
            "run",
            "--rm",
            "-d",
            "-e",
            "POSTGRES_PASSWORD",
            "-p",
            "127.0.0.1::5432",
            f"postgres:{postgres_major}-alpine",
        ],
        env={**os.environ, "POSTGRES_PASSWORD": password},
        text=True,
    ).strip()
    try:
        port = (
            subprocess.check_output(["docker", "port", container, "5432"], text=True).strip().split(":")[-1]
        )
        url = f"postgresql://postgres:{password}@127.0.0.1:{port}/postgres"
        admin = sa.create_engine(url)
        for attempt in range(60):
            try:
                with admin.connect():
                    break
            except sa.exc.OperationalError:
                if attempt == 59:
                    raise
                time.sleep(0.25)
        with patch.object(get_settings(), "database_url", url):
            command.upgrade(Config("alembic.ini"), revision)
        with admin.begin() as connection:
            connection.exec_driver_sql(f"CREATE ROLE planner LOGIN NOBYPASSRLS PASSWORD '{password}'")
        runtime = sa.create_engine(admin.url.set(username="planner"), pool_size=1, max_overflow=0)
        try:
            yield (admin, runtime, container) if include_container else (admin, runtime)
        finally:
            admin.dispose()
            runtime.dispose()
    finally:
        subprocess.run(["docker", "stop", container], check=True, stdout=subprocess.DEVNULL)


if __name__ == "__main__":
    with disposable_database(postgres_major=18) as (admin, runtime):
        exercise(admin, runtime)
