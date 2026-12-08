"""Prepare and confirm a move of the preferred Google event copy."""

import datetime as dt
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from app.core.config import get_settings
from app.core.time import utc_now
from app.models.activity import ActivityState
from app.models.google_calendar import GoogleCalendarConnection
from app.models.time_block import TimeBlock
from app.services import google_calendar as calendar
from app.services import google_calendar_source as source
from app.services import planned_intervals as plans
from app.services.assistant_change_review import ChangeReview

STALE = "Google Calendar or the plan changed. Review the current event before moving it."
UNKNOWN = "Couldn’t verify the move in Google Calendar. Refresh before trying again."
ENABLE = "Enable Google event moves in Timebox Settings, then review the move again."


def preferred_source(conn, row):
    if not conn or not conn.credentials or conn.data.get("account") != row.account:
        return None
    return calendar.preferred_copy(row, conn.data.get("selected", []))


def movable_source(conn, copy):
    return bool(copy and copy.get("eligible") and copy.get("organizer_copy") and copy.get("etag")
                and any(c["id"] == copy["calendar_id"] and c.get("access_role") == "owner"
                        for c in conn.data.get("calendars", [])))


def capability(db, row, frozen):
    conn = db.get(GoogleCalendarConnection, 1)
    if frozen or not movable_source(conn, preferred_source(conn, row)):
        return "unavailable"
    return "ready" if conn.data.get("moves_enabled") else "needs_consent"


def check_slot(db, block, start, end, zone):
    from app.services.day_service import _validate_recurrence_schedule

    try:
        plans.assert_no_overlap(db, start, end, zone, {block.id})
    except ValueError as exc:
        raise ValueError("That time overlaps another Planned Block. Choose another time or make room first.") from exc
    _validate_recurrence_schedule(block.task, SimpleNamespace(date=start.astimezone(ZoneInfo(zone)).date()))


def span(start, end, zone):
    zone = ZoneInfo(zone)
    start, end = start.astimezone(zone), end.astimezone(zone)

    def clock(value):
        label = value.strftime("%H:%M:%S" if value.second or value.microsecond else "%H:%M")
        if value.microsecond:
            label = f"{label}.{value.microsecond:06d}".rstrip("0")
        if value.replace(fold=0).utcoffset() != value.replace(fold=1).utcoffset():
            label = f"{label} {value:%z}"
        return label

    def date(value):
        return f"{value.day} {value:%b %Y}"

    if start.date() == end.date():
        return f"{date(start)}, {clock(start)}–{clock(end)}"
    return f"{date(start)}, {clock(start)} to {date(end)}, {clock(end)}"


def prepare(db, block, row, start, now):
    zone = plans.zone_name(db)
    old_start, old_end = plans.interval(block, zone)
    if row.data.get("frozen") or old_start <= now:
        raise ValueError("This event has started. Open the source event to view it in Google Calendar.")
    conn = db.get(GoogleCalendarConnection, 1)
    copy = preferred_source(conn, row)
    if not movable_source(conn, copy):
        raise ValueError("This event can only be moved in Google Calendar. Open the source event.")
    if not conn.data.get("moves_enabled"):
        raise ValueError(ENABLE)
    start = plans.utc(start)
    if start <= now or start == old_start:
        raise ValueError("Choose a different future start time.")
    end = start + (old_end - old_start)
    check_slot(db, block, start, end, zone)

    details = [f"Current · {span(old_start, old_end, zone)}", f"New · {span(start, end, zone)} ({zone})"]
    if copy.get("recurring"):
        details.append("This moves only this occurrence.")
    details.append("Google Calendar will notify any guests.")
    guard = dict(block_id=block.id, occurrence_id=row.id, account=row.account, zone=zone,
                 calendar_id=copy["calendar_id"], event_id=copy["event_id"], etag=copy["etag"],
                 old_start=old_start.isoformat(), old_end=old_end.isoformat(),
                 start=start.isoformat(), end=end.isoformat())
    return ChangeReview(f"Move {block.name or 'Google event'} in Google Calendar", details,
                        "Move in Google Calendar", guard)


def confirm(db, guard, *, settings=None, expires=None):
    """Return a receipt status and message, including when a fresh read was ingested."""
    now = utc_now()
    block = db.get(TimeBlock, guard["block_id"])
    row = calendar.linked(db, block.id) if block else None
    if not row or (expires and now >= expires):
        return "stale", STALE
    start = dt.datetime.fromisoformat(guard["start"])
    end = dt.datetime.fromisoformat(guard["end"])
    try:
        reviewed = prepare(db, block, row, start, now)
    except ValueError as exc:
        return "stale", str(exc)
    if reviewed.guard != guard:
        return "stale", STALE
    activity = db.get(ActivityState, 1)
    if activity and activity.cutover and activity.cutover.get("paused"):
        return "pending", "Calendar updates are paused while activity recovery is in progress."
    settings = settings or get_settings()
    conn = db.get(GoogleCalendarConnection, 1)
    calendar_id, event_id = guard["calendar_id"], guard["event_id"]
    etag = guard["etag"]
    google = None

    def ingest(event, at):
        calendar.ingest(db, {calendar_id: [event]}, at)
        calendar.reconcile(db, at)

    def changed(event, at):
        ingest(event, at)
        copy = source.normalize(event, calendar_id)
        latest = (
            f"The current time is {span(dt.datetime.fromisoformat(copy['start']), dt.datetime.fromisoformat(copy['end']), guard['zone'])}."
            if copy["eligible"] else "It is no longer available as a Google-linked Planned Block."
        )
        return "stale", f"This event changed in Google Calendar. {latest} Review the event before moving it."

    try:
        google = calendar.reader(settings, conn, moves=True)
        live = google.event(calendar_id, event_id)
        fresh = source.normalize(live, calendar_id)
        now = utc_now()
        if (fresh["etag"], fresh["start"], fresh["end"]) != (etag, guard["old_start"], guard["old_end"]) or not fresh["eligible"]:
            return changed(live, now)
        if not movable_source(conn, fresh):
            return "stale", "This event can only be moved in Google Calendar. Open the source event."
        if min(dt.datetime.fromisoformat(guard["old_start"]), start) <= now or (expires and now >= expires):
            return "stale", STALE
        body = {}
        for field, value in (("start", start), ("end", end)):
            body[field] = {"dateTime": value.isoformat()}
            if timezone := live[field].get("timeZone"):
                body[field]["timeZone"] = timezone
        try:
            moved = google.move(calendar_id, event_id, etag, body)
            if moved is None:
                try:
                    return changed(google.event(calendar_id, event_id), utc_now())
                except source.GoogleUnavailable:
                    return "stale", "This event changed in Google Calendar. Refresh to see the latest time."
        except source.GoogleMoveUnverified:
            try:
                moved = google.event(calendar_id, event_id)
            except source.GoogleUnavailable:
                return "pending", UNKNOWN
            if moved.get("etag") == etag:
                return "pending", UNKNOWN
        ingest(moved, now)
        copy = source.normalize(moved, calendar_id)
        if not copy["eligible"] or (copy["start"], copy["end"]) != (guard["start"], guard["end"]):
            return "stale", "Google Calendar shows a different time. Review the latest event before moving it."
        return "applied", "Event moved in Google Calendar."
    except source.GoogleMoveRejected as exc:
        return "rejected", str(exc)
    except source.GoogleUnavailable as exc:
        return "pending", str(exc)
    finally:
        if google:
            google.close()
