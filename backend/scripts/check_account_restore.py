"""Rehearse conversion and rollback from an actual custom-format PostgreSQL dump."""

import base64
import datetime as dt
import os
import secrets
import subprocess
import sys
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa
from alembic.config import Config
from fastapi.testclient import TestClient

from alembic import command
from app.core.config import get_settings
from app.core.time import utc_now
from app.db.ownership import PLANNER_TABLES, SYNC_TABLES
from app.main import app as legacy_app
from app.models.account import Account, Invitation
from app.models.mcp import MCPClient, MCPGrant, MCPRequest
from app.multi_user import create_app, google_identity
from app.services.account_controls import RECOVERY_WINDOW, maintenance_healthy, run_maintenance
from app.services.accounts import AccessDenied, GoogleIdentity, active_owner, planner_session
from scripts.account_cutover import rehearse, snapshot
from scripts.account_maintenance import maintenance_grants
from scripts.check_account_cutover import disposable_database
from scripts.install_battle_plan_sync import install_schema


def check_lifecycle_restore(source, docker, owner, identity):
    now = utc_now()
    suspended, pending, purged = uuid4(), uuid4(), uuid4()
    with source.begin() as connection:
        for account in (suspended, pending, purged):
            connection.execute(
                sa.insert(Account).values(
                    id=account,
                    supabase_id=uuid4(),
                    google_subject=str(account),
                    email=f"{account}@example.invalid",
                    created_at=now - dt.timedelta(days=60),
                )
            )
            connection.execute(
                sa.text("INSERT INTO projects(account_id, name) VALUES(:owner, 'Restore test')"),
                {"owner": account},
            )
        connection.execute(sa.text("""
            INSERT INTO battle_plan_sync_receipts(account_id, operation_id, task_id, revision, intent)
            VALUES (:owner, :operation, 1, 1, '{}')
        """), {"owner": purged, "operation": uuid4()})
        connection.execute(sa.insert(Invitation).values(email="test@example.invalid", issued_at=now))
        connection.exec_driver_sql("UPDATE google_calendar_connection SET credentials='obsolete'")
        client = uuid4()
        connection.execute(sa.insert(MCPClient).values(id=client, name="Old", redirects=[]))
        grant = dict(
            account_id=owner,
            client_id=client,
            redirect_uri="https://example.invalid/return",
            challenge="obsolete",
            resource="https://example.invalid/mcp",
            expires_at=now + dt.timedelta(days=1),
        )
        connection.execute(sa.insert(MCPRequest).values(**grant, write_requested=False))
        connection.execute(sa.insert(MCPGrant).values(**grant, created_at=now, can_write=False))
    backup = "/tmp/accounts.dump"
    subprocess.run(
        [*docker, "pg_dump", "-U", "postgres", "-Fc", "-f", backup, source.url.database], check=True
    )
    name = "timebox_clone_recovery"
    subprocess.run([*docker, "createdb", "-U", "postgres", name], check=True)
    subprocess.run(
        [*docker, "pg_restore", "-U", "postgres", "--single-transaction", "-d", name, backup], check=True
    )
    restored = sa.create_engine(source.url.set(database=name))
    password = secrets.token_hex(24)
    maintenance = sa.create_engine(restored.url.set(username="timebox_maintenance", password=password))
    requested = now - dt.timedelta(days=4)
    current = {
        owner: ("active", None),
        suspended: ("suspended", None),
        pending: ("pending_deletion", requested),
        purged: ("purged", now - RECOVERY_WINDOW),
    }

    def reconcile(records: dict[UUID, tuple[str, dt.datetime | None]]):
        with restored.begin() as connection:
            if set(connection.scalars(sa.select(Account.id))) != set(records):
                raise ValueError("Incomplete lifecycle history")
            cutoff = utc_now()
            for table in (Invitation, MCPRequest, MCPGrant, MCPClient):
                connection.execute(sa.delete(table))
            connection.exec_driver_sql("DELETE FROM google_calendar_connection")
            for account, (status, deletion) in records.items():
                connection.execute(
                    sa.update(Account)
                    .where(Account.id == account)
                    .values(
                        status="pending_deletion" if status == "purged" else status,
                        deletion_requested_at=deletion,
                        interactive_revoked_at=cutoff,
                        revoked_at=cutoff,
                    )
                )

    try:
        with pytest.raises(ValueError, match="Incomplete lifecycle history"):
            reconcile({owner: current[owner]})
        reconcile(current)
        with restored.begin() as connection:
            connection.exec_driver_sql(
                f"CREATE ROLE timebox_maintenance LOGIN NOSUPERUSER BYPASSRLS PASSWORD '{password}'"
            )
            for statement in maintenance_grants():
                connection.exec_driver_sql(statement)
        with maintenance.connect() as connection:
            assert connection.exec_driver_sql("""
                SELECT NOT has_column_privilege('projects','name','SELECT')
                    AND NOT has_column_privilege('google_calendar_connection','credentials','SELECT')
                    AND NOT has_column_privilege('accounts','google_subject','SELECT')
                    AND NOT has_column_privilege('accounts','status','UPDATE')
                    AND NOT has_table_privilege('tasks','TRUNCATE')
            """).scalar_one()
        with patch.dict(os.environ, {"TIMEBOX_ADMIN_ACCOUNT_ID": str(owner)}):

            def check_command():
                return subprocess.run(
                    [sys.executable, "-m", "scripts.account_maintenance", "--check"],
                    env={
                        **os.environ,
                        "TIMEBOX_MAINTENANCE_URL": maintenance.url.render_as_string(hide_password=False),
                    },
                    capture_output=True,
                    timeout=15,
                )

            assert not maintenance_healthy(maintenance)
            missing = check_command()
            assert missing.returncode == 1 and b"missing, stale or overdue" in missing.stderr
            assert run_maintenance(maintenance) == 1
            assert maintenance_healthy(maintenance)
            assert check_command().returncode == 0
            with patch("app.services.account_controls.utc_now", return_value=now + dt.timedelta(hours=2)):
                assert not maintenance_healthy(maintenance)
            with restored.begin() as connection:
                connection.execute(
                    sa.update(Account)
                    .where(Account.id == pending)
                    .values(deletion_requested_at=now - RECOVERY_WINDOW - dt.timedelta(hours=2))
                )
            assert not maintenance_healthy(maintenance)
            with restored.begin() as connection:
                connection.execute(
                    sa.update(Account).where(Account.id == pending).values(deletion_requested_at=requested)
                )
                connection.execute(
                    sa.insert(Invitation).values(
                        email="expired@example.invalid", issued_at=now - dt.timedelta(days=31)
                    )
                )
            assert not maintenance_healthy(maintenance)
            with restored.connect() as connection:
                assert connection.scalar(sa.select(Invitation.email)) == "expired@example.invalid"
            assert run_maintenance(maintenance) == 0
            assert maintenance_healthy(maintenance)
        with restored.connect() as connection:
            with pytest.raises(AccessDenied):
                active_owner(connection, identity)
            assert {
                row.id: (row.status, row.deletion_requested_at)
                for row in connection.execute(
                    sa.select(Account.id, Account.status, Account.deletion_requested_at)
                )
            } == {key: value for key, value in current.items() if key != purged}
            for table in (*PLANNER_TABLES, *SYNC_TABLES):
                assert not connection.scalar(
                    sa.text(f"SELECT EXISTS(SELECT FROM {table} WHERE account_id=:id)"), {"id": purged}
                ), table
            for table in (
                "account_invitations",
                "mcp_requests",
                "mcp_grants",
                "mcp_clients",
                "google_calendar_connection",
            ):
                assert not connection.exec_driver_sql(f"SELECT EXISTS(SELECT FROM {table})").scalar_one(), (
                    table
                )
            assert connection.exec_driver_sql("SELECT count(*) FROM projects").scalar_one() == 3
    finally:
        maintenance.dispose()
        restored.dispose()
    print(
        "Verified isolated 052 recovery with sync, incomplete-history refusal, lifecycle reconciliation and repeat maintenance."
    )


def check_restore(source, runtime, container):
    now = utc_now()
    with source.begin() as connection:
        connection.exec_driver_sql(
            "INSERT INTO activity_state(id,enabled,cursor,reporting_timezone) VALUES(1,true,0,'Asia/Singapore')"
        )
        connection.exec_driver_sql("INSERT INTO projects(name) VALUES('Original')")
        connection.exec_driver_sql(
            'INSERT INTO google_calendar_connection(id,credentials,data) VALUES (1,\'old\', \'{"oauth":"pending","moves_enabled":true,"selected":["fixture"]}\')'
        )
        connection.execute(
            sa.text(
                "INSERT INTO time_blocks(lane,task_type_id,start_at,end_at) SELECT 'actual',id,:start,:end FROM task_types WHERE name='unspecified'"
            ),
            {"start": now - dt.timedelta(hours=2), "end": now - dt.timedelta(hours=1)},
        )
        original = snapshot(connection, now, legacy_049=True)
        assert original[1].duration_seconds == 3600
    docker = ["docker", "exec", container]
    subprocess.run(
        [*docker, "pg_dump", "-U", "postgres", "-Fc", "-f", "/tmp/legacy.dump", "postgres"], check=True
    )

    def restore(name):
        subprocess.run([*docker, "createdb", "-U", "postgres", name], check=True)
        subprocess.run(
            [*docker, "pg_restore", "-U", "postgres", "--single-transaction", "-d", name, "/tmp/legacy.dump"],
            check=True,
        )
        database = sa.create_engine(source.url.set(database=name))
        with database.begin() as connection:
            assert (
                connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one()
                == "049_change_history"
            )
            assert snapshot(connection, now, legacy_049=True) == original
        return database

    clone = restore("timebox_clone_trial")
    settings = get_settings()
    with patch.object(settings, "database_url", clone.url.render_as_string(hide_password=False)):
        command.upgrade(Config("alembic.ini"), "head")
    owner = uuid4()
    identity = GoogleIdentity(uuid4(), "verified-subject", "owner@example.invalid", now)
    with (
        patch("scripts.account_cutover.snapshot", side_effect=[original, None]),
        pytest.raises(ValueError, match="discrepancy"),
    ):
        rehearse(clone, owner, identity.supabase_id, identity.subject, verified_email=identity.email)
    with clone.begin() as connection:
        assert snapshot(connection, now) == original
        assert connection.exec_driver_sql("SELECT count(*) FROM accounts").scalar_one() == 0
    rehearse(clone, owner, identity.supabase_id, identity.subject, verified_email=identity.email)
    install_schema(clone)
    scoped = sa.create_engine(runtime.url.set(database=clone.url.database))
    with (
        patch("app.main.get_engine", return_value=scoped),
        pytest.raises(RuntimeError, match="legacy server"),
        TestClient(legacy_app),
    ):
        raise AssertionError("Legacy app started on the converted schema")
    with planner_session(scoped, owner) as db:
        assert db.execute(sa.text("SELECT credentials, data FROM google_calendar_connection")).one() == (
            None,
            {"selected": ["fixture"]},
        )
        converted = snapshot(db.connection(), now)
        assert converted[1] == original[1]
        for table, rows in original[0].items():
            if table != "google_calendar_connection":
                assert converted[0][table] == rows, table
    with (
        patch.dict(os.environ, {"TIMEBOX_ADMIN_ACCOUNT_ID": str(owner), "TIMEBOX_ENABLE_INVITATIONS": "0"}),
        patch.object(settings, "supabase_url", "https://abcdefghijklmnopqrst.supabase.co"),
        patch.object(settings, "supabase_publishable_key", "sb_publishable_synthetic"),
        patch.object(settings, "cors_origins", "https://app.example.invalid"),
        patch.object(settings, "cors_origin_regex", None),
        patch.object(settings, "api_key", None),
        patch("app.multi_user.get_engine", return_value=scoped),
        patch("app.api.routes.account_controls.get_engine", return_value=scoped),
        patch("app.multi_user.maintain_accounts"),
        patch("app.api.routes.google_calendar.background_refresh_accounts"),
    ):
        with patch.object(settings, "api_key", "legacy"), pytest.raises(RuntimeError, match="API_KEY"):
            create_app()
        with patch.dict(os.environ, {"TIMEBOX_ENABLE_INVITATIONS": "1", "SUPABASE_SIGNUP_HOOK_SECRET": ""}):
            with pytest.raises(RuntimeError, match="SUPABASE_SIGNUP_HOOK_SECRET"):
                create_app()
            os.environ["SUPABASE_SIGNUP_HOOK_SECRET"] = (
                "v1,whsec_" + base64.b64encode(secrets.token_bytes(32)).decode()
            )
            with TestClient(create_app()) as invited:
                assert invited.post("/auth/before-user-created", json={}).status_code == 401
        app = create_app()
        with TestClient(app) as client:
            assert client.post("/auth/before-user-created", json={}).status_code == 404
            assert client.get("/projects", headers={"X-API-Key": "legacy"}).status_code == 401
            app.dependency_overrides[google_identity] = lambda: GoogleIdentity(
                uuid4(), "other", identity.email, now
            )
            assert client.post("/auth/session", json={"timezone": "UTC"}).status_code == 403
            app.dependency_overrides[google_identity] = lambda: identity
            assert client.post("/auth/session", json={"timezone": "UTC"}).json() == {
                "account_id": str(owner),
                "timezone": "Asia/Singapore",
            }
            assert client.get("/projects").json()[0]["name"] == "Original"
            assert (
                client.post("/admin/invitations", json={"email": "other@example.invalid"}).status_code == 403
            )
            with clone.begin() as connection:
                connection.exec_driver_sql("CREATE POLICY unexpected ON projects USING (true)")
            assert client.get("/ready").status_code == 503
            assert client.get("/projects").status_code == 403
    with clone.begin() as connection:
        connection.exec_driver_sql("DROP POLICY unexpected ON projects")
    check_lifecycle_restore(clone, docker, owner, identity)
    rollback = restore("timebox_clone_rollback")
    for engine in scoped, clone, rollback:
        engine.dispose()
    print(
        "Verified 049 dump, conversion, discrepancy abort, owner-only startup, consent reset, policy drift rejection and clean 049 restore."
    )


if __name__ == "__main__":
    with disposable_database(
        revision="049_change_history", include_container=True, postgres_major=18
    ) as databases:
        check_restore(*databases)
