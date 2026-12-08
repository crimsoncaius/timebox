import datetime as dt
import json
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy.orm import Session

from app.api.routes import google_calendar as calendar_routes
from app.core.config import Settings, get_settings
from app.db.session import get_engine
from app.main import app
from app.models.google_calendar import GoogleCalendarConnection
from app.models.time_block import TimeBlock
from app.services import google_calendar as calendar
from app.services import assistant_changes
from app.services import google_calendar_move as moves
from app.services import google_calendar_source as source
from app.services import planned_intervals as plans
from tests.test_assistant_planning import stage
from tests.test_google_calendar import NOW, event, ordinary

AUTH = {"X-API-Key": "test-key"}
CALENDAR = "primary@example.test"
SOURCE = "design/review"
TARGET = "2030-01-03T17:00:00+00:00"
SOURCE_PATH = f"/calendar/v3/calendars/{CALENDAR}/events/{SOURCE}"


@pytest.fixture
def move_fixture(monkeypatch):
    monkeypatch.setattr(moves, "utc_now", lambda: NOW)
    monkeypatch.setattr(calendar_routes, "utc_now", lambda: NOW)
    monkeypatch.setattr(assistant_changes, "utc_now", lambda: NOW)
    settings = Settings(api_key=AUTH["X-API-Key"], google_client_id="test-client",
                        google_client_secret="test-secret", google_redirect_uri="http://localhost/callback",
                        google_token_key=Fernet.generate_key().decode())
    app.dependency_overrides[get_settings] = lambda: settings
    original = event(SOURCE, uid="series",
                     organizer={"self": True}, originalStartTime={"dateTime": "2030-01-02T10:00:00Z"})
    original["summary"] = "Design review"
    original["htmlLink"] = "https://calendar.google.com/calendar/event?eid=example"
    duplicate = {**original, "id": "duplicate", "organizer": {"self": False}}
    patches = []
    remote = {"event": original.copy(), "failure": None}
    with Session(get_engine()) as db:
        db.add(GoogleCalendarConnection(id=1, credentials="test-token", data=dict(
            account=CALENDAR, moves_enabled=True, selected=[CALENDAR, "shared"],
            calendars=[{"id": CALENDAR, "name": "Primary", "access_role": "owner"},
                       {"id": "shared", "name": "Shared", "access_role": "writer"}])))
        db.flush()
        calendar.ingest(db, {CALENDAR: [original], "shared": [duplicate]}, NOW)
        calendar.reconcile(db, NOW)
        row = calendar.occurrences(db)[0]
        block = db.get(TimeBlock, row.block_id)
        block.note = "Timebox-only context"
        db.commit()
        block_id = block.id

    def handle(request):
        assert request.url.path == SOURCE_PATH
        if request.method == "GET":
            return httpx.Response(200, json=remote["event"])
        assert request.method == "PATCH"
        assert dict(request.url.params) == {"sendUpdates": "all"}
        assert b"/design%2Freview?" in request.url.raw_path
        patches.append(json.loads(request.content))
        assert set(patches[-1]) == {"start", "end"}
        assert request.headers["If-Match"] == remote["event"]["etag"]
        if remote["failure"] == 403:
            return httpx.Response(403)
        if remote["failure"] == 412:
            remote["event"] = {**remote["event"], "etag": "changed-during-confirm",
                               "start": {"dateTime": "2030-01-02T15:00:00Z"},
                               "end": {"dateTime": "2030-01-02T16:00:00Z"}}
            return httpx.Response(412)
        remote["event"] = {**remote["event"], **patches[-1], "etag": "moved"}
        if remote["failure"] == "timeout":
            raise httpx.ReadTimeout("Google accepted the change before the response arrived")
        return httpx.Response(200, json=remote["event"])

    def reader(*args, moves=False):
        assert moves
        google = source.GoogleReader("test-access")
        google.client.close()
        google.client = httpx.Client(transport=httpx.MockTransport(handle))
        return google

    monkeypatch.setattr(calendar, "reader", reader)
    try:
        yield block_id, patches, remote, duplicate
    finally:
        app.dependency_overrides.pop(get_settings, None)


def preview(client, block_id):
    payload = {"block_id": block_id, "start_at": TARGET}
    result = client.post("/google-calendar/move", headers=AUTH, json=payload)
    assert result.status_code == 200, result.text
    assert "This moves only this occurrence." in result.json()["details"]
    assert "Google Calendar will notify any guests." in result.json()["details"]
    return {**payload, "preview": result.json()["preview"]}


@pytest.mark.parametrize("timeout", [False, True])
def test_day_confirm_moves_same_occurrence_and_preserves_plan(client, move_fixture, timeout):
    block_id, patches, remote, duplicate = move_fixture
    payload = preview(client, block_id)
    assert not patches
    tampered = client.post("/google-calendar/move", headers=AUTH,
                           json={**payload, "start_at": "2030-01-03T18:00:00Z"})
    assert tampered.status_code == 409
    if timeout:
        remote["failure"] = "timeout"
    result = client.post("/google-calendar/move", headers=AUTH, json=payload)
    assert result.status_code == 200, result.text
    assert len(patches) == 1
    assert remote["event"]["htmlLink"].endswith("eid=example")
    assert remote["event"]["start"]["dateTime"] == TARGET
    assert remote["event"]["end"]["dateTime"] == "2030-01-03T18:00:00+00:00"
    assert client.post("/google-calendar/move", headers=AUTH, json=payload).status_code == 409
    with Session(get_engine(), autoflush=False) as db:
        calendar.ingest(db, {CALENDAR: [remote["event"]], "shared": [duplicate]}, NOW)
        calendar.reconcile(db, NOW)
        assert len(calendar.occurrences(db)) == 1
        block, = plans.rows(db)
        assert block.id == block_id and block.note == "Timebox-only context"
        assert block.day.date.isoformat() == "2030-01-03"
        assert plans.interval(block, "UTC")[0].isoformat() == TARGET


@pytest.mark.parametrize("failure", ["changed", 412, 403, "overlap"])
def test_confirmation_rejects_changed_or_unavailable_move(client, move_fixture, failure):
    block_id, patches, remote, _ = move_fixture
    payload = preview(client, block_id)
    if failure == "changed":
        remote["event"] = {**remote["event"], "etag": "changed-before-confirm",
                           "start": {"dateTime": "2030-01-02T15:00:00Z"}, "end": {"dateTime": "2030-01-02T16:00:00Z"}}
    elif failure == "overlap":
        with Session(get_engine()) as db:
            block = ordinary(db)
            start = dt.datetime.fromisoformat(TARGET)
            plans.set_interval(db, block, start, start + dt.timedelta(hours=1), "UTC")
            db.commit()
    else:
        remote["failure"] = failure
    result = client.post("/google-calendar/move", headers=AUTH, json=payload)
    assert result.status_code == 409
    assert len(patches) == int(failure in {412, 403})
    with Session(get_engine()) as db:
        assert plans.interval(db.get(TimeBlock, block_id), "UTC")[0].hour == (15 if failure in {"changed", 412} else 10)
    assert ("15:00" if failure in {"changed", 412} else
            "rejected" if failure == 403 else "overlaps") in result.json()["detail"]


def test_assistant_uses_online_confirmation_and_same_google_event(client, move_fixture):
    block_id, patches, remote, _ = move_fixture
    proposal = stage({"action": "move_planned_block", "block_id": block_id, "start_minute": 17 * 60})
    assert not patches
    assert proposal["confirm_label"] == "Move in Google Calendar"
    url = f"/assistant/planning-proposals/{proposal['proposal_id']}/confirm"
    receipt = client.post(url, headers=AUTH).json()
    assert receipt["status"] == "applied", receipt
    assert client.post(url, headers=AUTH).json() == receipt
    assert len(patches) == 1
    assert remote["event"]["start"]["dateTime"] == "2030-01-02T17:00:00+00:00"


@pytest.mark.parametrize("granted", [False, True])
def test_upgrade_requires_explicit_scope_and_keeps_import_on_denial(client, move_fixture, monkeypatch, granted):
    settings = app.dependency_overrides[get_settings]()
    with Session(get_engine()) as db:
        conn = db.get(GoogleCalendarConnection, 1)
        conn.data = {**conn.data, "moves_enabled": False}
        db.commit()

    def tokens(settings, **fields):
        scopes = [*source.SCOPES, source.MOVE_SCOPE] if granted else source.SCOPES
        return dict(access_token="access", refresh_token="upgraded", scope=" ".join(scopes))

    monkeypatch.setattr(source, "token", tokens)
    monkeypatch.setattr(source.GoogleReader, "calendars",
                        lambda self: [{"id": CALENDAR, "primary": True, "access_role": "owner"}])
    reply = client.post("/google-calendar/connect?moves=true", headers=AUTH).json()
    query = parse_qs(urlparse(reply["url"]).query)
    assert source.MOVE_SCOPE in query["scope"][0].split()
    callback = client.get("/google-calendar/callback", params={"state": query["state"][0], "code": "code"})
    assert callback.status_code == 200
    with Session(get_engine()) as db:
        conn = db.get(GoogleCalendarConnection, 1)
        assert conn.data["moves_enabled"] is granted
        assert conn.data["selected"] == [CALENDAR, "shared"]
        if granted:
            assert source.unseal(settings, conn.credentials)["refresh_token"] == "upgraded"
        else:
            assert conn.credentials == "test-token"
