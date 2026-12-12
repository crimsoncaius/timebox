import asyncio
import datetime as dt
import hashlib
import logging
import secrets
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.activity_gate import guard_legacy_actual_writes
from app.api.deps import require_api_key
from app.api.routes.change_history import track_writes
from app.core.config import Settings, get_settings
from app.core.time import utc_now
from app.db.activity_admission import admission
from app.db.session import get_db, get_engine
from app.models.account import Account
from app.models.activity import ActivityState
from app.models.google_calendar import GoogleCalendarConnection
from app.models.time_block import TimeBlock
from app.services import google_calendar as calendar
from app.services import google_calendar_move as move_service
from app.services import google_calendar_source as source
from app.services.accounts import AccessDenied, planner_session

router = APIRouter()
protected = APIRouter(prefix="/google-calendar", tags=["google-calendar"],
                      dependencies=[Depends(guard_legacy_actual_writes)])
logger = logging.getLogger(__name__)


def configured(db, settings):
    if db.info.get("calendar_owner") is not None:
        return source.oauth_configured(settings)
    return source.configured(settings)


class Edit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: int
    action: Literal["move", "remove"]
    start: AwareDatetime | None = None
    end: AwareDatetime | None = None


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["select", "disconnect", "forget", "exclude", "include", "resolve", "metadata"]
    id: str | None = None
    selected: list[str] = Field(default_factory=list, max_length=100)
    edits: list[Edit] = Field(default_factory=list, max_length=100)
    exclude_ids: list[str] = Field(default_factory=list, max_length=100)
    task_type_id: int | None = None
    task_id: int | None = None
    note: str | None = Field(None, max_length=50000)


class Action(BaseModel):
    command: Command
    fingerprint: str | None = None


class Move(BaseModel):
    model_config = ConfigDict(extra="forbid")
    block_id: int
    start_at: AwareDatetime
    preview: str | None = Field(None, max_length=4096)


def check_updates(db):
    activity = db.get(ActivityState, 1)
    if activity and activity.cutover and activity.cutover.get("paused"):
        raise HTTPException(503, "Calendar updates are paused while activity recovery is in progress.")


def sync(db, settings, now, additional=()):
    check_updates(db)
    try:
        calendar.synchronize(db, settings, now, additional=additional)
        db.commit()
    except (source.GoogleUnavailable, ValueError) as exc:
        db.rollback()
        conn = calendar.connection(db)
        conn.data = {**conn.data, "error": str(exc)}
        db.commit()
        raise HTTPException(503, str(exc)) from exc


@protected.get("")
def status(date: dt.date | None = None, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    now = utc_now()
    conn = calendar.connection(db)
    last = conn.data.get("last_success")
    if conn.credentials and configured(db, settings) and (not last or now - dt.datetime.fromisoformat(last) >= dt.timedelta(minutes=5)):
        try:
            sync(db, settings, now)
        except HTTPException:
            pass  # Status must remain readable when Google is unavailable.
    calendar.freeze(db, now)
    # Expire pending notices even during an outage without changing valid plans.
    for row in calendar.occurrences(db):
        if row.data.get("status") == "pending" and dt.datetime.fromisoformat(row.data["start"]) <= now:
            row.data = {**row.data, "status": "expired"}
            calendar.log(row, "Conflict expired", now)
    result = calendar.snapshot(db, now, date)
    result["configured"] = configured(db, settings)
    db.commit()
    return result


@protected.get("/status")
def connection_status(db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    """Connection state without syncing or writing, for read-only clients such as the MCP."""
    conn = db.get(GoogleCalendarConnection, 1)
    data = conn.data if conn else {}
    return {
        "configured": configured(db, settings),
        "connected": bool(conn and conn.credentials),
        "last_success": data.get("last_success"),
        "error": data.get("error"),
    }


@protected.post("/refresh")
def refresh(db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    sync(db, settings, utc_now())
    return calendar.snapshot(db, utc_now())


@protected.post("/connect")
def connect(moves: bool | None = None, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    if not configured(db, settings):
        raise HTTPException(503, "Configure authenticated Timebox access and Google OAuth on the backend first.")
    conn = calendar.connection(db)
    moves = bool(conn.data.get("moves_enabled")) if moves is None else moves
    if moves and not conn.credentials:
        raise HTTPException(409, "Connect Google Calendar before enabling event moves.")
    url, oauth = source.authorize(settings, utc_now(), moves=moves, owner=db.info.get("calendar_owner"))
    conn.data = {**conn.data, "oauth": source.seal(settings, oauth)}
    db.commit()
    return {"url": url}


@router.get("/google-calendar/callback", response_class=HTMLResponse, tags=["google-calendar"])
def callback(state: str, code: str | None = None, error: str | None = None,
             db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    conn = db.get(GoogleCalendarConnection, 1, with_for_update=True)
    encrypted = conn and conn.data.get("oauth")
    if not encrypted or not configured(db, settings):
        raise HTTPException(400, "Connection request expired. Start again in Timebox Settings.")
    oauth = source.unseal(settings, encrypted)
    if not secrets.compare_digest(oauth["nonce"], hashlib.sha256(state.encode()).hexdigest()) or dt.datetime.fromisoformat(oauth["expires"]) <= utc_now():
        raise HTTPException(400, "Invalid or expired connection request.")
    conn.data = {**conn.data, "oauth": None}
    db.commit()  # Consume once, including failed/declined callbacks.
    if error or not code:
        return "<h1>Google connection cancelled</h1><p>Return to Timebox Settings to try again.</p>"
    try:
        return complete_connection(db, settings, conn, oauth, code)
    except source.GoogleUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc


def complete_connection(db, settings, conn, oauth, code):
    credentials = source.token(settings, grant_type="authorization_code", code=code,
                               redirect_uri=settings.google_redirect_uri, code_verifier=oauth["verifier"])
    scopes = credentials.get("scope", "").split()
    if not credentials.get("refresh_token") or not set(source.SCOPES) <= set(scopes):
        raise HTTPException(400, "Read-only calendar access was not granted. Reconnect and allow both requested permissions.")
    if oauth.get("moves") and source.MOVE_SCOPE not in scopes:
        return "<h1>Google event moves were not enabled</h1><p>Return to Timebox Settings to try again.</p>"
    google = source.GoogleReader(credentials["access_token"])
    try:
        calendars = google.calendars()
    finally:
        google.close()
    primary = next((c["id"] for c in calendars if c["primary"]), None)
    if not primary:
        raise HTTPException(400, "Google did not return a primary calendar.")
    if conn.credentials and conn.data.get("account") != primary:
        raise HTTPException(409, "Disconnect the existing Google account before switching accounts.")
    moves_enabled = bool(oauth.get("moves"))
    conn.credentials = source.seal(settings, {"refresh_token": credentials["refresh_token"], "scopes": scopes})
    conn.data = {**conn.data, "account": primary, "calendars": calendars, "error": None,
                 "moves_enabled": moves_enabled}
    db.commit()
    if moves_enabled:
        return "<h1>Google event moves enabled</h1><p>Return to Timebox to review a move.</p>"
    return "<h1>Google Calendar connected</h1><p>Return to Timebox Settings to select calendars.</p>"


@protected.post("/move")
def move(body: Move, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    if not configured(db, settings):
        raise HTTPException(503, "Google Calendar is unavailable.")
    start = calendar.plans.utc(body.start_at)
    if body.preview:
        try:
            preview = source.unseal(settings, body.preview)
            guard = preview["move"]
            expires = dt.datetime.fromisoformat(preview["expires"])
            if (preview.get("owner") != db.info.get("calendar_owner")
                    or guard["block_id"] != body.block_id or guard["start"] != start.isoformat()):
                raise ValueError
        except (KeyError, TypeError, ValueError) as exc:
            raise HTTPException(409, move_service.STALE) from exc
        status, message = move_service.confirm(db, guard, settings=settings, expires=expires)
        db.commit()
        if status != "applied":
            raise HTTPException(503 if status == "pending" else 409, message)
        return {"message": message}
    block = db.get(TimeBlock, body.block_id)
    row = calendar.linked(db, block.id) if block else None
    if not row:
        raise HTTPException(404, "Google-linked Planned Block not found.")
    now = utc_now()
    try:
        review = move_service.prepare(db, block, row, start, now)
    except (ValueError, OverflowError) as exc:
        raise HTTPException(409, str(exc)) from exc
    preview = source.seal(settings, {"move": review.guard, "owner": db.info.get("calendar_owner"),
                                     "expires": (now + dt.timedelta(minutes=5)).isoformat()})
    return {"preview": preview, "details": review.details}


@protected.post("/action")
def action(body: Action, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    command = body.command.model_dump(mode="json")
    now = utc_now()
    if command["kind"] in {"select", "resolve", "include"}:
        sync(db, settings, now, command.get("selected", []))
        now = utc_now()
    mark = calendar.fingerprint(db, command)
    if owner := db.info.get("calendar_owner"):
        mark = calendar.digest([owner, mark])
    if body.fingerprint and not secrets.compare_digest(body.fingerprint, mark):
        raise HTTPException(409, "The calendar or plan changed. Review a new preview before confirming.")
    before = calendar.activity_selection.plans(db, calendar.plans.zone_name(db))
    try:
        with db.begin_nested() as transaction:
            calendar.apply_command(db, command, now)
            after = calendar.activity_selection.plans(db, calendar.plans.zone_name(db))
            result = calendar.snapshot(db, now)
            if not body.fingerprint:
                transaction.rollback()
        if body.fingerprint:
            db.commit()
        return dict(fingerprint=mark, applied=bool(body.fingerprint), before=before, after=after, state=result)
    except (ValueError, TypeError) as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc


router.include_router(protected, dependencies=[Depends(require_api_key)])


def include_account_calendar(app, owner_dependency):
    def bind_owner(owner: UUID = Depends(owner_dependency), db: Session = Depends(get_db)):
        db.info["calendar_owner"] = str(owner)

    app.include_router(protected, dependencies=[Depends(bind_owner), Depends(track_writes)])

    @app.get("/google-calendar/callback", response_class=HTMLResponse, tags=["google-calendar"])
    def account_callback(state: str, code: str | None = None, error: str | None = None,
                         settings: Settings = Depends(get_settings)):
        if not source.oauth_configured(settings) or len(state) > 1024:
            raise HTTPException(400, "Invalid or expired connection request.")
        try:
            owner = UUID(source.unseal(settings, state)["calendar_owner"])
        except (KeyError, TypeError, AttributeError, ValueError) as exc:
            raise HTTPException(400, "Invalid or expired connection request.") from exc
        try:
            with admission(get_engine(), exclusive=True) as connection, planner_session(connection, owner) as db:
                db.info["calendar_owner"] = str(owner)
                return callback(state, code, error, db, settings)
        except (AccessDenied, source.GoogleUnavailable) as exc:
            raise HTTPException(400, "Invalid or expired connection request.") from exc


def background_refresh():
    settings = get_settings()
    if not source.configured(settings):
        return
    # ponytail: one poller under existing exclusive admission; move Google reads
    # outside admission with revision checks if request latency becomes material.
    with admission(get_engine(), exclusive=True) as connection, Session(bind=connection, autoflush=False) as db:
        try:
            sync(db, settings, utc_now())
        except HTTPException:
            pass


def refresh_account(engine, owner, settings):
    with admission(engine) as connection, planner_session(connection, owner) as db:
        check_updates(db)
        previous = db.get(GoogleCalendarConnection, 1)
        if not previous or not previous.credentials:
            return
        zone = calendar.plans.zone_name(db)
        calendar.freeze(db, utc_now())
        existing = calendar.occurrences(db)

    try:
        result = calendar.fetch_events(settings, previous, existing, zone, utc_now())
        error = None
    except source.GoogleUnavailable as exc:
        error = str(exc)

    with admission(engine, exclusive=True) as connection, planner_session(connection, owner) as db:
        check_updates(db)
        current = db.get(GoogleCalendarConnection, 1)
        if (not current or current.credentials != previous.credentials or current.data != previous.data
                or calendar.plans.zone_name(db) != zone):
            return
        now = utc_now()
        calendar.freeze(db, now)
        if [(row.id, row.data) for row in existing] != [(row.id, row.data) for row in calendar.occurrences(db)]:
            return
        if error is not None:
            current.data = {**current.data, "error": error}
        else:
            calendar.apply_events(db, current, now, *result)
        db.commit()


def background_refresh_accounts():
    settings = get_settings()
    if not source.oauth_configured(settings):
        return
    engine = get_engine()
    with engine.connect() as connection:
        owners = connection.scalars(select(Account.id).where(Account.status == "active").order_by(Account.id)).all()
    for owner in owners:
        try:
            refresh_account(engine, owner, settings)
        except (AccessDenied, HTTPException):
            continue
        except Exception:
            logger.warning("Account calendar refresh unavailable; will retry")


async def poll_accounts():
    await poll(background_refresh_accounts)


async def poll(refresh_calendars=background_refresh):
    while True:
        try:
            await asyncio.to_thread(refresh_calendars)
        except Exception:
            # A database outage must not kill subsequent polls or leak credentials.
            logger.warning("Google calendar refresh unavailable; will retry")
        await asyncio.sleep(300)
