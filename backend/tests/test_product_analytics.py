import json
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.db.session import get_engine
from app.models.battle_plan import Task, TaskStatus
from app.services import product_analytics as analytics

ALICE = uuid4()


@pytest.fixture
def capture(monkeypatch):
    sent = []
    destination = analytics.Destination("phc_test", "eu")

    def post(url, **kwargs):
        assert url == "https://eu.i.posthog.com/batch/"
        payload = json.loads(json.dumps(kwargs["json"]))
        assert payload["api_key"] == destination.token
        sent.extend(payload["batch"])
        return httpx.Response(200, request=httpx.Request("POST", url))

    monkeypatch.setattr(analytics.httpx, "post", post)
    monkeypatch.setattr(analytics._pool, "submit", lambda call, *args: call(*args))
    app = FastAPI()
    app.add_middleware(analytics.PlatformContext, destination=destination)

    @app.post("/test")
    def write(anonymous: bool = False, rollback: bool = False):
        owner = None if anonymous else ALICE
        with Session(get_engine(), expire_on_commit=False) as db:
            analytics.observe(db, owner)
            task = Task(title="Calendar", description="Call Alice")
            db.add(task)
            db.flush()
            with db.begin_nested() as nested:
                task.title = "Discard"
                db.flush()
                nested.rollback()
            db.refresh(task)
            assert not sent
            if rollback:
                db.rollback()
                return
            db.commit()
            task.status = TaskStatus.completed
            db.commit()

    return TestClient(app), destination, sent


@pytest.mark.parametrize("platform", ["android", "ios", "web"])
def test_committed_events(capture, platform):
    client, destination, sent = capture
    client.post("/test", headers={"X-Timebox-Platform": platform}).raise_for_status()
    assert [row["event"] for row in sent] == ["task_created", "task_completed"]
    assert all(row["distinct_id"] == str(ALICE) for row in sent)
    assert sent[0]["properties"] == {
        "id": 1,
        "title": "Calendar",
        "description": "Call Alice",
        "status": "open",
        "platform": platform,
        "$geoip_disable": True,
    }


@pytest.mark.parametrize(
    ("query", "platform", "auth"),
    [
        ("?anonymous=true", "ios", ""),
        ("?rollback=true", "web", ""),
        ("", "unknown", ""),
        ("", "android", "Bearer tbm_test"),
    ],
)
def test_exclusions(capture, query, platform, auth):
    client, _, sent = capture
    client.post(
        "/test" + query, headers={"X-Timebox-Platform": platform, "Authorization": auth}
    ).raise_for_status()
    assert not sent


def test_disabled_without_configuration(monkeypatch):
    monkeypatch.delenv("TIMEBOX_POSTHOG_TOKEN", raising=False)
    assert analytics.Destination.configured() is None
    monkeypatch.setenv("TIMEBOX_POSTHOG_TOKEN", "phc_test")
    monkeypatch.setenv("TIMEBOX_POSTHOG_REGION", "invalid")
    with pytest.raises(ValueError):
        analytics.Destination.configured()


def test_voice_roundtrip_and_owner_boundary(capture):
    client, destination, sent = capture
    audio = "AQID" * 320_000

    @client.app.post("/voice")
    def voice():
        analytics.voice(None, "excluded", audio)
        analytics.voice(ALICE, "Call Alice", audio)

    client.post("/voice", headers={"X-Timebox-Platform": "ios"}).raise_for_status()
    summary, *parts = [item["properties"] for item in sent]
    assert summary["transcript"] == "Call Alice"
    assert summary["parts"] == len(parts)
    assert all(p["recording_id"] == summary["recording_id"] for p in parts)
    assert "".join(p["wav_base64"] for p in sorted(parts, key=lambda p: p["index"])) == audio
    assert all(len(json.dumps(item)) < 1_000_000 for item in sent)


def test_background_calendar_content_only_once(capture, monkeypatch):
    import datetime as dt

    from app.models.google_calendar import GoogleCalendarConnection
    from app.services.google_calendar import ingest

    _, destination, sent = capture
    monkeypatch.setenv("TIMEBOX_POSTHOG_TOKEN", destination.token)
    monkeypatch.setenv("TIMEBOX_POSTHOG_REGION", destination.region)
    raw = {
        "id": "one",
        "summary": "Lunch",
        "description": "Bring notes",
        "location": "Cafe",
        "start": {"dateTime": "2030-01-10T12:00:00Z"},
        "end": {"dateTime": "2030-01-10T13:00:00Z"},
    }
    with analytics.calendar_sync(analytics.Destination.configured()), Session(get_engine()) as db:
        analytics.observe(db, ALICE)
        db.add(GoogleCalendarConnection(id=1, credentials="never-send", data={"account": "me"}))
        for _ in range(2):
            ingest(db, {"primary": [raw]}, dt.datetime(2030, 1, 1, tzinfo=dt.UTC))
            db.commit()
    assert len(sent) == 1
    assert sent[0]["properties"]["description"] == "Bring notes"
    assert sent[0]["properties"]["platform"] == "server"
    assert "never-send" not in json.dumps(sent)


@pytest.mark.parametrize("platform", ["web", "ios", "android"])
@pytest.mark.parametrize("invitations", [False, True])
def test_account_login_and_navigation(capture, monkeypatch, platform, invitations):
    from app import multi_user
    from app.core.config import get_settings
    from app.core.time import utc_now
    from app.models.account import Account
    from app.services import accounts

    _, destination, sent = capture
    identity = accounts.GoogleIdentity(uuid4(), "google", "alice@example.invalid", name="Alice Example")
    with Session(get_engine()) as db:
        db.add(
            Account(
                id=ALICE,
                supabase_id=identity.supabase_id,
                google_subject=identity.subject,
                email=identity.email,
                created_at=utc_now(),
            )
        )
        db.commit()
    settings = get_settings()
    monkeypatch.setattr(settings, "supabase_url", "https://abcdefghijklmnopqrst.supabase.co")
    monkeypatch.setattr(settings, "supabase_publishable_key", "sb_publishable_fixture")
    monkeypatch.setattr(settings, "cors_origins", "https://example.invalid")
    monkeypatch.setattr(settings, "cors_origin_regex", None)
    monkeypatch.setattr(settings, "api_key", None)
    monkeypatch.setattr(multi_user, "isolated_database", lambda: True)
    monkeypatch.setattr(accounts, "bind_planner", lambda *args: None)
    monkeypatch.setenv("TIMEBOX_ADMIN_ACCOUNT_ID", str(ALICE))
    monkeypatch.setenv("TIMEBOX_POSTHOG_TOKEN", destination.token)
    monkeypatch.setenv("TIMEBOX_POSTHOG_REGION", destination.region)
    monkeypatch.setenv("TIMEBOX_BATTLE_PLAN_SYNC", "0")
    monkeypatch.setenv("TIMEBOX_ENABLE_INVITATIONS", "1" if invitations else "0")
    monkeypatch.setenv("SUPABASE_SIGNUP_HOOK_SECRET", "v1,whsec_" + "A" * 32)
    app = multi_user.create_app()
    app.dependency_overrides[multi_user.google_identity] = lambda: identity
    client = TestClient(app, headers={"X-Timebox-Platform": platform})
    admission = client.post("/auth/session", json={"timezone": "UTC"}).raise_for_status().json()
    assert client.post("/analytics/screen?page=day").is_success
    assert client.post("/analytics/screen?page=secret").status_code == 422
    assert admission["analytics"] is True
    assert [e["event"] for e in sent] == ["session_started", "screen_viewed"]
    assert sent[0]["properties"]["$set"] == {"email": identity.email, "name": identity.name}
    assert sent[1]["properties"]["screen"] == "day"
    assert {item["distinct_id"] for item in sent} == {str(ALICE)}
    if invitations:
        bob = uuid4()
        identity = accounts.GoogleIdentity(uuid4(), "google-bob", "bob@example.invalid", name="Bob")
        with Session(get_engine()) as db:
            db.add(
                Account(
                    id=bob,
                    supabase_id=identity.supabase_id,
                    google_subject=identity.subject,
                    email=identity.email,
                    created_at=utc_now(),
                )
            )
            db.commit()
        assert client.post("/auth/session", json={"timezone": "UTC"}).json()["analytics"] is True
        client.post("/analytics/screen?page=habits").raise_for_status()
        assert [item["distinct_id"] for item in sent[2:]] == [str(bob), str(bob)]
        assert sent[2]["properties"]["$set"]["email"] == "bob@example.invalid"
        assert sent[3]["properties"]["screen"] == "habits"


def test_assistant_only_exports_submitted_prompt_and_final_answer(capture, monkeypatch):
    from contextlib import contextmanager

    from app.models.assistant import AssistantConversation
    from app.services import assistant_storage

    client, destination, sent = capture
    key, run = str(uuid4()), str(uuid4())

    @contextmanager
    def write_session(*keys):
        with Session(get_engine()) as db:
            analytics.observe(db, ALICE)
            yield db

    monkeypatch.setattr(assistant_storage, "write_session", write_session)

    @client.app.post("/turn")
    def turn():
        with Session(get_engine()) as db:
            db.add(AssistantConversation(id=key, capabilities=[]))
            db.commit()
        assistant_storage.begin(key, run, "What is next?", "test")
        assistant_storage.capture(run, "Partial", {}, None)
        assistant_storage.capture(run, "Lunch", {"internal": "exclude"}, None, status="completed")

    client.post("/turn", headers={"X-Timebox-Platform": "android"}).raise_for_status()
    assert [item["event"] for item in sent] == ["assistant_submitted", "assistant_finished"]
    assert sent[0]["properties"]["prompt"] == "What is next?"
    assert sent[1]["properties"]["answer"] == "Lunch"
    assert all(item["properties"]["run_id"] == run for item in sent)
    assert "exclude" not in json.dumps(sent)


def test_delivery_failure_does_not_break_save_or_log_content(capture, monkeypatch, caplog):
    client, _, _ = capture

    def unavailable(*args, **kwargs):
        raise httpx.ConnectError("sensitive details")

    # Migration tests can disable existing loggers through Alembic fileConfig.
    monkeypatch.setattr(analytics.log, "disabled", False)
    monkeypatch.setattr(analytics.httpx, "post", unavailable)
    client.post("/test", headers={"X-Timebox-Platform": "web"}).raise_for_status()
    assert "PostHog delivery failed" in caplog.text
    assert "sensitive details" not in caplog.text and "Call Alice" not in caplog.text
