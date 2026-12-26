import datetime as dt
import os
from dataclasses import replace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, insert, select, text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.time import utc_now
from app.db.ownership import PLANNER_TABLES
from app.db.session import get_engine
from app.models.account import Account, Invitation, SecurityEvent
from app.models.activity import ActivityState
from app.models.assistant import AssistantAttempt, AssistantConversation, QuickTrackingDiagnostic
from app.models.battle_plan import Project
from app.models.day import Day
from app.models.google_calendar import GoogleCalendarConnection
from app.models.task_type import TaskType
from app.models.time_block import BlockLane, TimeBlock
from app.services import account_controls
from app.services.account_controls import recover, require_recent, run_maintenance
from app.services.account_export import export_planner
from app.services.accounts import AccessDenied, GoogleIdentity, active_owner, planner_session, sign_in


@pytest.mark.parametrize("seconds", [None, -1, 900, 901])
def test_recent_requires_original_oauth_within_window(monkeypatch, seconds):
    now = utc_now()
    monkeypatch.setattr(account_controls, "utc_now", lambda: now)
    identity = GoogleIdentity(uuid4(), "one", "test@example.invalid")
    when = now - dt.timedelta(seconds=seconds) if seconds is not None else None
    with pytest.raises(HTTPException) as error:
        require_recent(replace(identity, authenticated_at=when))
    assert error.value.status_code == 428
    require_recent(replace(identity, authenticated_at=now - dt.timedelta(seconds=899)))
    with pytest.raises(AccessDenied):
        require_recent(uuid4())


def test_revoked_session_cannot_reopen_or_claim_an_invitation():
    now = utc_now()
    identity = GoogleIdentity(uuid4(), "one", "test@example.invalid", now)
    with Session(get_engine()) as db:
        with db.begin():
            db.add(
                Account(
                    supabase_id=identity.supabase_id,
                    email=identity.email,
                    google_subject="one",
                    created_at=now,
                    interactive_revoked_at=now,
                )
            )
            db.add(Invitation(email=identity.email, issued_at=now))
        for when in [None, now, now - dt.timedelta(days=1)]:
            stale = replace(identity, authenticated_at=when)
            with pytest.raises(AccessDenied):
                sign_in(db, stale, "UTC")
            with pytest.raises(AccessDenied), db.begin():
                active_owner(db, stale)
        assert db.get(Invitation, identity.email)


def test_stale_recovery_accepts_an_account_already_restored_elsewhere():
    now = utc_now()
    identity = GoogleIdentity(uuid4(), "one", "test@example.invalid", now)
    with Session(get_engine()) as db:
        with db.begin():
            account = Account(
                supabase_id=identity.supabase_id,
                email=identity.email,
                google_subject=identity.subject,
                created_at=now - dt.timedelta(days=60),
                status="pending_deletion",
                revoked_at=now - dt.timedelta(days=1),
                deletion_requested_at=now - dt.timedelta(days=1),
            )
            db.add(account)
        # The second client can still be showing Recover account.
        for _ in range(2):
            with db.begin():
                recover(db, identity)
        assert account.status == "active" and account.deletion_requested_at is None
        assert db.scalars(select(SecurityEvent.action)).all() == ["recovered"]
        db.rollback()
        for denied in [
            replace(identity, subject="impostor"),
            replace(identity, supabase_id=uuid4()),
            replace(identity, authenticated_at=now - dt.timedelta(days=1)),
        ]:
            with pytest.raises(AccessDenied), db.begin():
                recover(db, denied)
        with db.begin():
            account.status = "suspended"
        with pytest.raises(AccessDenied), db.begin():
            recover(db, identity)
        with db.begin():
            account.status = "pending_deletion"
            account.deletion_requested_at = now - dt.timedelta(days=30)
        with pytest.raises(AccessDenied), db.begin():
            recover(db, identity)


def test_export_uses_allowlisted_columns_and_settings():
    with Session(get_engine()) as db:
        kind = TaskType(name="social")
        db.add(kind)
        db.flush()
        type_id = kind.id
        db.add(ActivityState(id=1, reporting_timezone="Asia/Singapore", check_in={"question": "private"},
                             type_preferences={
                                 "tennis": {"id": type_id, "path": "social", "token": "private"},
                                 "commute": {"skip": True},
                                 "pending": {"ask": True, "options": [[type_id, "social"], [None, "private"]]},
                             }))
        db.add(GoogleCalendarConnection(id=1, credentials="private", data={"oauth": "private"}))
        db.add(SecurityEvent(action="private", occurred_at=utc_now()))
        db.add(Project(name="example"))
        db.commit()
        result = export_planner(db)
        assert result["version"] == 1 and result["created_at"].tzinfo
        assert result["settings"]["timezone"] == "Asia/Singapore"
        assert result["settings"]["type_preferences"] == {
            "tennis": {"id": type_id, "path": "social"}, "commute": {"skip": True},
        }
        assert result["records"]["projects"][0]["name"] == "example"
        assert not any(word in str(result) for word in ("private", "token", "credentials", "security_events"))


@pytest.mark.skipif(
    os.getenv("TIMEBOX_TEST_ACCOUNT_POSTGRES") != "1", reason="Opt-in disposable Docker database"
)
def test_account_lifecycle_with_rls(monkeypatch):
    from app import multi_user
    from app.api.routes import account_controls as routes
    from scripts.account_cutover import rehearse
    from scripts.check_account_cutover import disposable_database, grant_runtime

    settings = get_settings()
    monkeypatch.setattr(settings, "database_url", settings.database_url)
    monkeypatch.setattr(settings, "supabase_url", "https://example.invalid")
    monkeypatch.setattr(settings, "supabase_publishable_key", "synthetic")
    now = utc_now()
    monkeypatch.setattr(account_controls, "utc_now", lambda: now)
    monkeypatch.setattr(routes, "utc_now", lambda: now)
    monkeypatch.setattr("app.services.accounts.utc_now", lambda: now)
    admin_id = uuid4()
    monkeypatch.setenv("TIMEBOX_ADMIN_ACCOUNT_ID", str(admin_id))
    alice = GoogleIdentity(uuid4(), "one", "alice@example.invalid", now)
    bob = GoogleIdentity(uuid4(), "two", "bob@example.invalid", now)
    current = alice
    with disposable_database() as (admin, runtime):
        with admin.begin() as connection:
            connection.execute(
                insert(Account).values(
                    id=admin_id,
                    supabase_id=alice.supabase_id,
                    google_subject=alice.subject,
                    email=alice.email,
                    created_at=now,
                )
            )
            grant_runtime(connection)
        rehearse(admin, admin_id, alice.supabase_id, alice.subject)
        monkeypatch.setattr(multi_user, "get_engine", lambda: runtime)
        monkeypatch.setattr(routes, "get_engine", lambda: runtime)
        app = multi_user.create_app(review=True)
        app.dependency_overrides[multi_user.google_identity] = lambda: current
        with TestClient(app) as client:
            invitation = "/admin/invitations"
            login = {"timezone": "Asia/Singapore"}
            assert client.post("/account/delete").status_code == 403
            app.state.trial_owner = admin_id
            assert client.post(invitation, json={"email": bob.email}).status_code == 403
            app.state.trial_owner = None
            assert (
                client.post(invitation, json={"email": "invalid/address@example.invalid"}).status_code == 422
            )
            assert (
                client.post(f"/admin/accounts/{admin_id}/status", json={"status": "suspended"}).status_code
                == 403
            )
            for _ in range(2):
                assert client.post(invitation, json={"email": bob.email.upper()}).is_success
            assert len(client.get("/admin/accounts").json()["invitations"]) == 1
            assert client.delete(f"{invitation}/{bob.email}").status_code == 404
            assert client.post(f"{invitation}/withdraw", json={"email": bob.email.upper()}).is_success
            assert not client.get("/admin/accounts").json()["invitations"]
            assert client.post(invitation, json={"email": bob.email}).is_success
            current = bob
            assert client.get("/admin/accounts").status_code == 403
            with Session(runtime) as db:
                owner = sign_in(db, bob, login["timezone"])
            assert client.get("/account").json() == {
                "admin": False,
                "email": bob.email,
                "timezone": login["timezone"],
                "status": "active",
            }
            for account, name in ((admin_id, "Only Alice"), (owner, "Only Bob")):
                with planner_session(runtime, account) as db, db.begin():
                    db.add(Project(name=name))
                    db.add(GoogleCalendarConnection(id=1, credentials="private", data={"oauth": "private"}))
                    db.add(AssistantConversation(id="conversation", capabilities=[]))
                    db.flush()
                    db.add(
                        AssistantAttempt(
                            run_id="run", conversation_id="conversation", question=name, model="test"
                        )
                    )
            current = owner
            assert client.get("/account/export").status_code == 403
            now += dt.timedelta(minutes=15)
            current = bob
            assert client.get("/account/export").status_code == 428
            current = replace(bob, authenticated_at=now)
            # Commit a new Day and its block between two export queries. The
            # restricted runtime pool has one connection, so use a second pool.
            writer = create_engine(runtime.url)
            inserted = []

            def after_days(conn, cursor, statement, parameters, context, many):
                if inserted or "FROM days " not in statement:
                    return
                with planner_session(writer, owner) as db, db.begin():
                    date = Day(date=dt.date(2030, 5, 2))
                    db.add(date)
                    db.flush()
                    db.add(TimeBlock(day_id=date.id, lane=BlockLane.planned, name="Concurrent plan",
                                     start_minute=600, end_minute=665,
                                     task_type_id=db.scalar(select(TaskType.id).limit(1))))
                    inserted.append(date.id)

            event.listen(runtime, "after_cursor_execute", after_days)
            try:
                export = client.get("/account/export")
            finally:
                event.remove(runtime, "after_cursor_execute", after_days)
                writer.dispose()
            assert len(inserted) == 1
            records = export.json()["records"]
            assert all(row["id"] != inserted[0] for row in records["days"])
            assert all(row["day_id"] != inserted[0] for row in records["time_blocks"])
            fresh = client.get("/account/export").json()["records"]
            assert any(row["id"] == inserted[0] for row in fresh["days"])
            assert any(row["day_id"] == inserted[0] for row in fresh["time_blocks"])
            assert export.headers["cache-control"] == "no-store"
            assert (
                "Only Bob" in export.text and "Only Alice" not in export.text and "private" not in export.text
            )
            assert client.post("/account/sign-out-all").is_success
            assert client.get("/account").status_code == 403
            assert client.post("/auth/session", json=login).status_code == 403
            with planner_session(runtime, owner) as db:
                assert db.get(GoogleCalendarConnection, 1).credentials == "private"
            now += dt.timedelta(seconds=1)
            current = replace(alice, authenticated_at=now - dt.timedelta(minutes=15))
            assert client.get("/admin/accounts").status_code == 428
            current = alice = replace(alice, authenticated_at=now)
            assert "Only Bob" not in client.get("/admin/accounts").text
            status = f"/admin/accounts/{owner}/status"
            with planner_session(runtime, owner) as db, db.begin():
                for label, expiry in [("old", now), ("recent", now + dt.timedelta(days=1))]:
                    db.add(
                        QuickTrackingDiagnostic(id=label, attempt_id="attempt", data={}, expires_at=expiry)
                    )
            assert client.post(status, json={"status": "suspended"}).is_success
            with pytest.raises(AccessDenied):
                run_maintenance(runtime)
            assert run_maintenance(admin) == 0
            with Session(admin) as db:
                assert db.scalars(select(QuickTrackingDiagnostic.id)).all() == ["recent"]
                assert db.scalar(select(Project.name).where(Project.name == "Only Bob")) == "Only Bob"
            current = replace(bob, authenticated_at=now)
            assert client.get("/planner/health").status_code == 403
            assert client.post("/account/recover").status_code == 403
            current = alice
            assert client.post(status, json={"status": "active"}).is_success
            current = replace(bob, authenticated_at=now)
            assert client.get("/account").status_code == 403
            now += dt.timedelta(seconds=1)
            current = replace(bob, authenticated_at=now)
            with planner_session(runtime, owner) as db:
                assert db.get(GoogleCalendarConnection, 1) is None
                assert db.scalar(select(AssistantAttempt.status)) == "stopped"
            assert client.post("/account/delete").is_success
            assert client.post("/account/recover").status_code == 403
            now += dt.timedelta(days=30, seconds=-1)
            assert run_maintenance(admin) == 0
            current = replace(bob, subject="impostor", authenticated_at=now)
            assert client.post("/account/recover").status_code == 403
            current = replace(bob, authenticated_at=now)
            assert client.post("/account/recover").is_success
            assert client.post("/account/recover").is_success
            assert client.post("/auth/session", json=login).json()["account_id"] == str(owner)
            assert "Only Bob" in client.get("/account/export").text
            assert client.post("/account/delete").is_success
            now += dt.timedelta(days=30)
            current = replace(bob, authenticated_at=now)
            assert client.post("/account/recover").status_code == 403
            with Session(admin) as db, db.begin():
                db.add(SecurityEvent(action="expired", occurred_at=now - dt.timedelta(days=90)))
            assert run_maintenance(admin) == 1
            assert client.post("/auth/session", json=login).status_code == 403
            with Session(admin) as db:
                for table in PLANNER_TABLES:
                    assert (
                        db.scalar(
                            text(f"SELECT count(*) FROM {table} WHERE account_id=:owner"), {"owner": owner}
                        )
                        == 0
                    )
                assert db.scalar(select(Project.name)) == "Only Alice"
                assert db.scalar(select(GoogleCalendarConnection.credentials)) == "private"
                assert db.scalar(select(AssistantAttempt.status)) == "running"
                actions = db.scalars(select(SecurityEvent.action)).all()
                assert "purged" in actions and "expired" not in actions
            with Session(runtime) as db, pytest.raises(ProgrammingError):
                db.scalar(select(SecurityEvent.action))
            current = replace(alice, authenticated_at=now)
            assert client.post(invitation, json={"email": bob.email}).is_success
            current = replace(bob, authenticated_at=None)
            assert client.post("/auth/session", json=login).status_code == 403
            current = bob
            assert client.post("/auth/session", json=login).status_code == 403
            current = replace(bob, authenticated_at=now)
            registration = client.post("/auth/session", json=login).json()
            assert registration["account_id"] != str(owner)
            assert client.get("/account/export").json()["records"]["projects"] == []
            current = bob
            assert client.get("/account").status_code == 403
