import datetime as dt
import os
from urllib.parse import parse_qs, urlparse
from uuid import UUID

import pytest
from cryptography.fernet import Fernet
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.routes import google_calendar as routes
from app.core.config import Settings, get_settings
from app.db.base import Base
from app.db.session import _create_engine, get_db, get_engine
from app.models.account import Account
from app.models.activity import ActivityState
from app.services import google_calendar as calendar
from app.services import google_calendar_source as source
from app.services.accounts import AccessDenied, GoogleIdentity, planner_session
from tests.test_agent_inference import pending_jobs  # noqa: F401
from tests.test_google_calendar import NOW, event

ALICE, BOB = UUID(int=1), UUID(int=2)
ROOT = "/google-calendar"


def set_status(owner, status):
    with Session(get_engine()) as db, db.begin():
        db.get(Account, owner).status = status


@pytest.fixture
def accounts(monkeypatch, provider):
    planners = {}
    for owner, zone in [(ALICE, "UTC"), (BOB, "Asia/Singapore")]:
        with Session(get_engine()) as db, db.begin():
            db.add(Account(id=owner, supabase_id=owner, google_subject=str(owner),
                           email=f"{owner}@example.invalid", created_at=NOW))
        engine = planners[owner] = _create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        with Session(engine) as db, db.begin():
            db.add(ActivityState(id=1, enabled=True, cursor=0, reporting_timezone=zone))

    def owner_dependency(authorization: str | None = Header(None)):
        if authorization not in {"Bearer alice", "Bearer bob"}:
            raise HTTPException(401)
        return ALICE if authorization == "Bearer alice" else BOB

    def scoped_session(connection, owner):
        with Session(get_engine()) as db:
            if db.get(Account, owner).status != "active":
                raise AccessDenied
        return Session(planners[owner], autoflush=False)

    def account_db(owner=Depends(owner_dependency)):
        with scoped_session(None, owner) as db:
            yield db

    app = FastAPI()
    app.dependency_overrides[get_settings] = lambda: provider
    app.dependency_overrides[get_db] = account_db
    routes.include_account_calendar(app, owner_dependency)
    monkeypatch.setattr(routes, "planner_session", scoped_session)
    with (TestClient(app, headers={"Authorization": "Bearer alice"}) as alice,
          TestClient(app, headers={"Authorization": "Bearer bob"}) as bob):
        yield alice, bob, planners
    for engine in planners.values():
        engine.dispose()


@pytest.fixture
def provider(monkeypatch):
    settings = Settings(_env_file=None, api_key=None, google_client_id="client", google_client_secret="secret",
                        google_redirect_uri="http://localhost/callback", google_token_key=Fernet.generate_key().decode())

    def token(settings, **fields):
        if fields.get("code") == "failed":
            raise source.GoogleUnavailable("Unavailable")
        name = fields.get("code") or fields["refresh_token"]
        return dict(scope=" ".join(source.SCOPES), refresh_token=name, access_token=name)

    class Reader:
        def __init__(self, name):
            self.name = name

        def calendars(self):
            return [{"id": self.name, "name": self.name, "primary": True},
                    {"id": "shared", "name": "Shared", "primary": False}]

        def events(self, calendar_id, now, horizon, known):
            return [event(calendar_id, uid="same-meeting")]

        def close(self):
            pass

    monkeypatch.setattr(routes, "get_settings", lambda: settings)
    monkeypatch.setattr(routes, "utc_now", lambda: NOW)
    monkeypatch.setattr(source, "token", token)
    monkeypatch.setattr(source, "GoogleReader", Reader)
    return settings


def start(client):
    response = client.post(ROOT + "/connect")
    assert response.status_code == 200, response.text
    return parse_qs(urlparse(response.json()["url"]).query)["state"][0]


def finish(client, state, code):
    return client.get(ROOT + "/callback", params={"state": state, "code": code}).status_code


def apply(client, kind, **fields):
    command = dict(kind=kind, **fields)
    preview = client.post(ROOT + "/action", json={"command": command})
    assert preview.status_code == 200, preview.text
    response = client.post(ROOT + "/action", json={"command": command, "fingerprint": preview.json()["fingerprint"]})
    assert response.status_code == 200, response.text
    return response.json()["state"]


def test_owner_bound_callback_and_independent_connections(accounts):
    alice, bob, _ = accounts
    with TestClient(alice.app, headers={"X-API-Key": "legacy"}) as browser:
        assert browser.get(ROOT + "/status").status_code == 401
        assert browser.post(ROOT + "/connect").status_code == 401
        first, second = start(alice), start(bob)
        assert str(ALICE) not in first
        assert finish(browser, first + "x", "alice") == 400
        assert finish(browser, second, "bob") == 200
        assert finish(bob, first, "alice") == 200
        assert finish(browser, first, "alice") == 400
        assert finish(browser, start(alice), "other") == 409
    assert alice.get(ROOT).json()["account"] == "alice"
    assert bob.get(ROOT).json()["account"] == "bob"


def test_declined_failed_expired_and_inactive_callbacks(accounts, monkeypatch):
    alice, _, _ = accounts
    first, second = start(alice), start(alice)
    assert finish(alice, first, "alice") == 400
    assert alice.get(ROOT + "/callback", params={"state": second, "error": "access_denied"}).status_code == 200
    assert finish(alice, second, "alice") == 400
    state = start(alice)
    assert finish(alice, state, "failed") == 503
    assert finish(alice, state, "alice") == 400
    state = start(alice)
    monkeypatch.setattr(routes, "utc_now", lambda: NOW + dt.timedelta(minutes=10))
    assert finish(alice, state, "alice") == 400
    state = start(alice)
    set_status(ALICE, "suspended")
    assert finish(alice, state, "alice") == 400


def test_multiple_calendars_reconnect_and_forget_are_owner_local(accounts):
    alice, bob, planners = accounts
    for client in [alice, bob]:
        assert finish(client, start(client), "primary") == 200
        apply(client, "select", selected=["primary", "shared"])
    command = {"kind": "disconnect"}
    mark = alice.post(ROOT + "/action", json={"command": command}).json()["fingerprint"]
    assert bob.post(ROOT + "/action", json={"command": command, "fingerprint": mark}).status_code == 409
    with Session(planners[ALICE]) as db:
        row, = calendar.occurrences(db)
        occurrence = row.id
        assert set(row.data["copies"]) == {"primary", "shared"}
    apply(alice, "metadata", id=occurrence, note="Local edit")
    assert not apply(alice, "disconnect")["connected"]
    assert finish(alice, start(alice), "primary") == 200
    apply(alice, "select", selected=["shared", "primary"])
    with Session(planners[ALICE]) as db:
        block, = calendar.plans.rows(db)
        assert block.note == "Local edit" and block.name == "shared"
        assert calendar.linked(db, block.id).id == occurrence
    apply(alice, "forget")
    with Session(planners[ALICE]) as db:
        assert not calendar.occurrences(db) and not calendar.plans.rows(db)
    with Session(planners[BOB]) as db:
        block, = calendar.plans.rows(db)
        assert block.note is None and block.name == "primary"
        assert calendar.connection(db).credentials


def test_poll_discards_results_after_disconnect(accounts, monkeypatch):
    alice, _, planners = accounts
    assert finish(alice, start(alice), "alice") == 200
    apply(alice, "select", selected=["alice"])

    def disconnect(*args):
        apply(alice, "disconnect")
        return [event("stale")]

    monkeypatch.setattr(source.GoogleReader, "events", disconnect)
    routes.background_refresh_accounts()
    with Session(planners[ALICE]) as db:
        assert not calendar.connection(db).credentials
        assert not calendar.plans.rows(db)
        row, = calendar.occurrences(db)
        assert row.data["name"] == "alice"


def test_poll_retries_isolates_failures_and_rechecks_active_owner(accounts, monkeypatch):
    alice, bob, planners = accounts
    for client, name in [(alice, "alice"), (bob, "bob")]:
        assert finish(client, start(client), name) == 200
        apply(client, "select", selected=[name])
    calls = []

    def events(reader, calendar_id, now, horizon, known):
        calls.append((reader.name, horizon.hour))
        if len(calls) == 1:
            raise source.GoogleUnavailable("Unavailable")
        if len(calls) == 4:
            set_status(BOB, "suspended")
        return [event(calendar_id, uid="same-meeting", hour=10 + len(calls))]

    monkeypatch.setattr(source.GoogleReader, "events", events)
    routes.background_refresh_accounts()
    assert alice.get(ROOT + "/status").json()["error"] == "Unavailable"
    assert bob.get(ROOT + "/status").json()["error"] is None
    routes.background_refresh_accounts()
    assert alice.get(ROOT + "/status").json()["error"] is None
    set_status(ALICE, "pending_deletion")
    routes.background_refresh_accounts()
    assert calls == [("alice", 0), ("bob", 16)] * 2
    for owner, hour in [(ALICE, 13), (BOB, 12)]:
        with Session(planners[owner]) as db:
            block, = calendar.plans.rows(db)
            assert block.start_at.hour == hour


@pytest.mark.skipif(os.getenv("TIMEBOX_CALENDAR_POSTGRES") != "1", reason="Requires disposable Docker PostgreSQL")
def test_postgres_owner_isolation_and_suspension_during_exchange(monkeypatch, provider, pending_jobs):
    from app import multi_user
    from app.services import task_type_recommendation as recommendations
    from scripts.account_cutover import grant_runtime, rehearse
    from scripts.check_account_cutover import disposable_database

    def identity(authorization: str = Header()):
        owner = {"Bearer alice": ALICE, "Bearer bob": BOB}[authorization]
        return GoogleIdentity(owner, str(owner), f"{owner}@example.invalid")

    monkeypatch.setattr(get_settings(), "database_url", "sqlite:///:memory:")
    with disposable_database() as (admin, runtime):
        for owner in (ALICE, BOB):
            with Session(admin) as db, db.begin():
                db.add(Account(id=owner, supabase_id=owner, google_subject=str(owner),
                               email=f"{owner}@example.invalid", created_at=NOW))
            if owner == ALICE:
                with admin.begin() as connection:
                    grant_runtime(connection)
                rehearse(admin, owner, owner, str(owner))
            with planner_session(runtime, owner) as db, db.begin():
                db.add(ActivityState(id=1, enabled=True, cursor=0, reporting_timezone="UTC"))

        provider.supabase_url = "https://example.invalid"
        provider.supabase_publishable_key = "test"
        monkeypatch.setattr(multi_user, "get_settings", lambda: provider)
        monkeypatch.setattr(multi_user, "get_engine", lambda: runtime)
        monkeypatch.setattr(routes, "get_engine", lambda: runtime)
        app = multi_user.create_app(review=True)
        app.dependency_overrides[get_settings] = lambda: provider
        with (TestClient(app, headers={"Authorization": "Bearer alice"}) as alice,
              TestClient(app, headers={"Authorization": "Bearer bob"}) as bob,
              TestClient(app) as browser):
            assert browser.get(ROOT + "/status", headers={"X-API-Key": "legacy"}).status_code == 401
            app.dependency_overrides[multi_user.google_identity] = identity
            first, second = start(alice), start(bob)
            assert finish(browser, first, "primary") == 200
            assert finish(browser, first, "primary") == 400
            assert not bob.get(ROOT + "/status").json()["connected"]
            assert finish(browser, second, "primary") == 200
            # Both accounts import the same title. Each job must use its own planner's catalog.
            seen = []
            def recommend(name, candidates, settings, **kwargs):
                seen.append((name, candidates))
                return recommendations.Recommendation(reason="recommended", task_type_id=candidates[0][0])

            monkeypatch.setattr(get_settings(), "subq_api_key", "synthetic")
            monkeypatch.setattr(recommendations, "recommend", recommend)
            for client, name in [(alice, "social"), (bob, "work")]:
                client.post("/task-types", json={"name": name}).raise_for_status()
                apply(client, "select", selected=["primary"])
            for job in pending_jobs:
                job()
            assert [(title, [path for _, path in paths]) for title, paths in seen] == [
                ("primary", ["social"]), ("primary", ["work"]),
            ]
            routes.background_refresh_accounts()
            for owner, name in [(ALICE, "social"), (BOB, "work")]:
                with planner_session(runtime, owner) as db:
                    block, = calendar.plans.rows(db)
                    assert block.task_type.name == name
            apply(alice, "forget")
            for owner, count in [(ALICE, 0), (BOB, 1)]:
                with planner_session(runtime, owner) as db:
                    assert len(calendar.plans.rows(db)) == count

            exchange = source.token

            def suspend(*args, **kwargs):
                with Session(admin) as db, db.begin():
                    db.get(Account, ALICE).status = "suspended"
                return exchange(*args, **kwargs)

            monkeypatch.setattr(source, "token", suspend)
            assert finish(browser, start(alice), "primary") == 400
            with Session(admin) as db, db.begin():
                db.get(Account, ALICE).status = "active"
            assert not alice.get(ROOT + "/status").json()["connected"]
