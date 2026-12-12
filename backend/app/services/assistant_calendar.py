"""Saved Google Calendar evidence and confirmed changes to the local plan."""
from __future__ import annotations

import datetime as dt
from types import SimpleNamespace
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import Field, model_validator
from sqlalchemy import select

from app.core.config import get_settings
from app.core.time import utc_now
from app.db.session import get_engine
from app.models.google_calendar import GoogleCalendarConnection, GoogleCalendarOccurrence
from app.services import day_service as day
from app.services import google_calendar as calendar
from app.services import google_calendar_source as source
from app.services import planned_intervals as plans
from app.services.account_context import current_owner
from app.services.assistant_change_review import ChangeReview
from app.services.assistant_db import assistant_session
from app.services.assistant_plan_changes import block_title, correspondence, span
from app.services.assistant_task_intents import LocalTime, resolve_time
from app.services.assistant_tasks import SavedId, Strict
from app.services.reporting import reporting_settings

OccurrenceId = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class RefreshCalendar(Strict):
    action: Literal["refresh_calendar"]


class RemoveObstruction(Strict):
    action: Literal["remove"]
    block_id: SavedId


class MoveObstruction(Strict):
    action: Literal["move"]
    block_id: SavedId
    start: LocalTime
    end: LocalTime


class ResolveCalendarConflict(Strict):
    action: Literal["resolve_calendar_conflict"]
    occurrence_id: OccurrenceId
    resolution: Literal["leave_out", "make_room"]
    edits: list[Annotated[RemoveObstruction | MoveObstruction, Field(discriminator="action")]] = Field(default_factory=list, max_length=20)
    exclude_occurrence_ids: list[OccurrenceId] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def check_resolution(self):
        if self.resolution == "leave_out" and (self.edits or self.exclude_occurrence_ids):
            raise ValueError("Leave out this meeting or edit the plan to make room")
        if len({e.block_id for e in self.edits}) != len(self.edits) or len(set(self.exclude_occurrence_ids)) != len(self.exclude_occurrence_ids):
            raise ValueError("Each obstruction can only be changed once")
        return self


class ReadCalendarArgs(Strict):
    date: str | None = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$",
                             description="ISO date in the Reporting Time Zone. Omit for future conflicts and exclusions.")
    offset: int = Field(0, ge=0, description="Use next_offset to read another page of notices.")


class Provenance(Strict):
    occurrence_id: str
    calendar: str | None
    frozen: bool


class CalendarObstruction(Strict):
    block_id: int
    name: str
    start: str
    end: str
    google_calendar: Provenance | None


class CalendarNotice(Strict):
    occurrence_id: str
    status: Literal["pending", "excluded", "expired"]
    name: str
    calendar: str | None
    start: str
    end: str
    previous: list[str] | None
    overlaps: list[CalendarObstruction]
    competing_occurrence_ids: list[str]


class CalendarSnapshot(Strict):
    schema_version: Literal[5] = 5
    kind: Literal["google_calendar"] = "google_calendar"
    snapshot_id: str
    read_at: str
    reporting_timezone: str
    date: str | None
    offset: int
    configured: bool
    connected: bool
    selected_calendars: list[str]
    last_success: str | None
    sync_failed: bool
    notices: list[CalendarNotice]
    next_offset: int | None


def connection_facts(db):
    result = db.execute(select(GoogleCalendarConnection.credentials.is_not(None), GoogleCalendarConnection.data)
                        .where(GoogleCalendarConnection.id == 1)).one_or_none()
    return tuple(result) if result else (False, {})


def calendar_names(data):
    return {item["id"]: item["name"] for item in data.get("calendars", [])}


def provenance(row, data, now):
    if row is None:
        return None
    start = row.data.get("start")
    return dict(occurrence_id=row.id, calendar=calendar_names(data).get(row.data.get("calendar_id")),
                frozen=bool(row.data.get("frozen") or (start and dt.datetime.fromisoformat(start) <= now)))


def event_interval(row):
    return tuple(dt.datetime.fromisoformat(row.data[field]) for field in ("start", "end"))


def intersects(first, second):
    return first[0] < second[1] and second[0] < first[1]


def pending(row, now):
    return row.data.get("status") == "pending" and event_interval(row)[0] > now


def configured(settings):
    return source.oauth_configured(settings) if current_owner.get() is not None else source.configured(settings)


def read_calendar(args):
    date = dt.date.fromisoformat(args.date) if args.date else None
    now = utc_now()
    with assistant_session(get_engine(), autoflush=False) as db:
        connected, data = connection_facts(db)
        zone = plans.zone_name(db)
        labels = calendar_names(data)
        rows = calendar.occurrences(db)
        linked = {r.block_id: r for r in rows if r.block_id}
        events = [r for r in rows if r.data.get("status") in {"pending", "excluded", "expired"} and r.data.get("start")]
        if date is not None:
            bounds = plans.bounds(date, zone)
            events = [r for r in events if intersects(event_interval(r), bounds) or (
                r.data.get("previous") and intersects(tuple(map(dt.datetime.fromisoformat, r.data["previous"])), bounds))]
        else:
            events = [r for r in events if r.data["status"] != "expired" and event_interval(r)[0] > now]
        events.sort(key=lambda r: (event_interval(r)[0], r.id))
        page = events[args.offset:args.offset + 50]
        blocks = [(p, plans.interval(p, zone)) for p in plans.rows(db)] if page else []
        notices = []
        for row in page:
            interval = event_interval(row)
            status = row.data["status"]
            notices.append(dict(
                occurrence_id=row.id, status="expired" if status == "pending" and interval[0] <= now else status,
                name=row.data.get("name", "Busy"), calendar=labels.get(row.data.get("calendar_id")),
                start=row.data["start"], end=row.data["end"], previous=row.data.get("previous"),
                overlaps=[dict(block_id=p.id, name=block_title(p), start=p_span[0].isoformat(), end=p_span[1].isoformat(),
                               google_calendar=provenance(linked.get(p.id), data, now))
                          for p, p_span in blocks if p.id != row.block_id and intersects(p_span, interval)],
                competing_occurrence_ids=[r.id for r in rows if r.id != row.id and r.account == row.account and pending(r, now)
                                          and intersects(event_interval(r), interval)],
            ))
        return dict(
            schema_version=5, kind="google_calendar", read_at=now.isoformat(), reporting_timezone=zone,
            date=args.date, offset=args.offset, configured=configured(get_settings()), connected=connected,
            selected_calendars=[labels.get(key, "Selected calendar") for key in data.get("selected", [])],
            last_success=data.get("last_success"), sync_failed=bool(data.get("error")), notices=notices,
            next_offset=args.offset + len(page) if args.offset + len(page) < len(events) else None,
        )


def canonical(intent, anchor, zone):
    command = intent.model_dump()
    for edit in command.get("edits", []):
        if edit["action"] == "move":
            for field in ("start", "end"):
                edit[field] = resolve_time(edit[field], anchor, zone).isoformat()
    return command


def require_connection(db):
    settings = reporting_settings(db, get_settings())
    connected, data = connection_facts(db)
    if not connected or not configured(settings):
        raise ValueError("Connect Google Calendar in Timebox Settings first")
    return settings, data


def prepare(db, command, now, *, apply=False):
    _, data = require_connection(db)
    zone = plans.zone_name(db)
    connection = [data.get("account"), data.get("selected"), zone]
    if command["action"] == "refresh_calendar":
        return ChangeReview("Refresh Google Calendar", ["Check the selected calendars and reconcile future Planned Blocks."],
                            "Refresh Google Calendar", connection)

    row = db.get(GoogleCalendarOccurrence, command["occurrence_id"])
    if row is None or row.account != data.get("account") or not pending(row, now):
        raise ValueError("Calendar Import Conflict is no longer pending")
    interval = event_interval(row)
    name = row.data.get("name", "Busy")
    details = [span(*interval, zone)]
    guard = [connection, row.id, row.data, row.task_id, row.task_type_id, row.note]
    base = {"id": row.id}
    if command["resolution"] == "leave_out":
        if apply:
            calendar.apply_command(db, {**base, "kind": "exclude"}, now)
        details.append("Exclude this occurrence at its current scheduled times. A change to its times in Google makes it eligible again.")
        return ChangeReview(f"Leave out {name}", details, "Leave out meeting", guard)

    blocks = {p.id: (p, plans.interval(p, zone)) for p in plans.rows(db)}
    blocking = {id_ for id_, (_, p_span) in blocks.items() if intersects(p_span, interval)}
    peers = {r.id: r for r in calendar.occurrences(db) if r.id != row.id and r.account == row.account and pending(r, now)
             and intersects(event_interval(r), interval)}
    edits = command["edits"]
    if {e["block_id"] for e in edits} != blocking or set(command["exclude_occurrence_ids"]) != peers.keys():
        raise ValueError("Review each current obstruction before making room, including any competing Google occurrences")
    remaining = {id_: p_span for id_, (_, p_span) in blocks.items() if id_ not in blocking}
    reviewed_edits = []
    for edit in edits:
        block, existing = blocks[edit["block_id"]]
        title = block_title(block)
        linked = calendar.linked(db, block.id)
        actuals = correspondence(db, block.id) if edit["action"] == "remove" else []
        guard.append([block.id, existing, title, block.task_type_id, block.task_id, block.note, linked.data if linked else None, actuals])
        if edit["action"] == "move":
            if linked:
                raise ValueError("Change Google meeting times in Google Calendar, or leave the blocking meeting out")
            new = tuple(dt.datetime.fromisoformat(edit[field]) for field in ("start", "end"))
            if new[1] - new[0] < dt.timedelta(minutes=1):
                raise ValueError("Planned Blocks must be at least 1 minute")
            if intersects(new, interval) or any(intersects(new, p_span) for p_span in remaining.values()):
                raise ValueError("The proposed times overlap another Planned Block or the Google meeting")
            day._validate_recurrence_schedule(block.task, SimpleNamespace(date=new[0].astimezone(ZoneInfo(zone)).date()))
            remaining[block.id] = new
            details.append(f"Move {title} · {span(*existing, zone)} → {span(*new, zone)}")
        else:
            if linked and (linked.data.get("frozen") or existing[0] <= now):
                raise ValueError("A started Google meeting cannot be left out to resolve a conflict")
            details.append(f"{'Leave out' if linked else 'Remove'} {title} · {span(*existing, zone)}")
            if actuals:
                details.append(f"This detaches {len(actuals)} linked Actual Blocks and keeps their recorded time.")
        reviewed_edits.append({"id": block.id, **{k: v for k, v in edit.items() if k != "block_id"}})
    for id_ in command["exclude_occurrence_ids"]:
        peer = peers[id_]
        guard.append([peer.id, peer.data])
        details.append(f"Leave out {peer.data.get('name', 'Busy')} · {span(*event_interval(peer), zone)}")
    if apply:
        calendar.apply_command(db, {**base, "kind": "resolve", "edits": reviewed_edits,
                                    "exclude_ids": command["exclude_occurrence_ids"]}, now)
    details.append("Import the meeting as a Planned Block after making room.")
    return ChangeReview(f"Make room for {name}", details, "Make room and import", guard)
