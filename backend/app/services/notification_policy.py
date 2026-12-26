"""Account defaults, installation overrides and wall-clock quiet periods."""

from __future__ import annotations

import datetime as dt
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import BaseModel, Field

from app.core.config import get_settings
from app.core.time import as_utc
from app.models.assistant import AssistantPreferences
from app.services.reporting import reporting_settings

CATEGORIES = {
    "saved": "Saved changes",
    "question": "Questions",
    "review": "Confirmations",
    "failed": "Failures",
    "answer": "Answers",
    "task": "Task reminders",
    "planning": "Day planning",
    "daily_review": "Day review",
    "block": "Planned Blocks",
    "habit": "Habits",
}
DEFAULT = {
    "duration": 5,
    "channels": {},
    "quiet": False,
    "start": "22:00",
    "end": "07:00",
    "days": list(range(7)),
    "exceptions": [],
    "planning": False,
    "planning_time": "09:00",
    "daily_review": False,
    "daily_review_time": "18:00",
    "block": False,
    "lead": 5,
    "habits": {},
}


class ImportedSchedule(BaseModel, extra="forbid"):
    planning: bool
    planning_time: str
    daily_review: bool
    daily_review_time: str
    block: bool
    lead: int


class Option(BaseModel, extra="forbid"):
    name: Literal[
        "channel",
        "duration",
        "quiet",
        "start",
        "end",
        "day",
        "exception",
        "planning",
        "planning_time",
        "daily_review",
        "daily_review_time",
        "block",
        "lead",
        "habit",
    ]
    category: str = Field(default="", max_length=45)
    channel: Literal["centre", "banner", "system"] | None = None
    device: bool = False
    value: bool | int | str | None = None


def zone(db):
    return ZoneInfo(reporting_settings(db, get_settings()).app_timezone)


def preferences(db):
    policy = db.get(AssistantPreferences, 1)
    return {**DEFAULT, **(policy.notifications or {})} if policy else DEFAULT


def category(item):
    key = item.get("category") or item["status"]
    return {"partial": "review", "expired": "failed", "proposal": "review"}.get(
        key, key if key in CATEGORIES else "answer"
    )


def channels(settings, device, kind):
    key = kind if kind != "digest" else "answer"
    base = settings["channels"].get(key, {})
    overrides = (device.overrides or {}).get(key, {}) if device else {}
    return {**dict.fromkeys(("centre", "banner", "system"), True), **base, **overrides}


def allowed(settings, device, item, channel):
    if channel == "centre" and item.get("section") in ("running", "attention"):
        return True
    kinds = item.get("categories") or [category(item)]
    return any(channels(settings, device, k)[channel] for k in kinds)


def period(settings, instant, tz):
    """Weekday belongs to the start. Resolve ambiguous ends to the later instant."""
    if not settings["quiet"] or instant.timestamp() < settings.get("since", 0):
        return None
    start, end = (dt.time.fromisoformat(settings[k]) for k in ("start", "end"))
    day = instant.astimezone(tz).date()
    for date in (day, day - dt.timedelta(days=1)):
        if date.weekday() not in settings["days"]:
            continue
        first = dt.datetime.combine(date, start, tz)
        while first.astimezone(dt.UTC).astimezone(tz).replace(tzinfo=None) != first.replace(tzinfo=None):
            first += dt.timedelta(minutes=1)
        first = first.astimezone(dt.UTC)
        last = dt.datetime.combine(date + dt.timedelta(days=int(end <= start)), end, tz).replace(fold=1)
        # Spring-forward gaps map to the first valid local minute, not a second delay.
        while last.astimezone(dt.UTC).astimezone(tz).replace(tzinfo=None) < last.replace(tzinfo=None):
            last = (last + dt.timedelta(minutes=1)).replace(fold=1)
        last = last.astimezone(dt.UTC)
        if first <= as_utc(instant) < last:
            return last
    return None


def silenced(settings, item, now, tz):
    if not settings["quiet"] or category(item) in settings["exceptions"]:
        return False
    return bool(period(settings, item["updated_at"], tz) or period(settings, now, tz))


def change(db, policy, device, option, now):
    bad = HTTPException(422, "Check the notification setting and try again.")
    if not option:
        raise bad
    name, value, key = option.name, option.value, option.category
    settings = {**DEFAULT, **(policy.notifications or {})}
    if name == "channel":
        if (
            key not in CATEGORIES
            or not option.channel
            or (type(value) is not bool and not (option.device and value is None))
        ):
            raise bad
        target = (device.overrides or {}) if option.device else settings["channels"]
        values = dict(target.get(key, {}))
        if value is None:
            values.pop(option.channel, None)
        else:
            values[option.channel] = value
        if option.device:
            device.overrides = {**target, key: values}
            return
        settings["channels"] = {**target, key: values}
    elif name == "day" or name == "exception":
        if (
            name == "day"
            and key not in [str(i) for i in range(7)]
            or name == "exception"
            and key not in CATEGORIES
            or type(value) is not bool
        ):
            raise bad
        field = "days" if name == "day" else "exceptions"
        member = int(key) if name == "day" else key
        settings[field] = sorted((set(settings[field]) - {member}) | ({member} if value else set()))
    elif name in ("quiet", "planning", "daily_review", "block"):
        if type(value) is not bool:
            raise bad
        settings[name] = value
    elif name in ("duration", "lead"):
        if type(value) is not int or value not in (
            (0, 3, 5, 10) if name == "duration" else (0, 1, 5, 10, 15, 30)
        ):
            raise bad
        settings[name] = value
    else:
        if value is not None or name != "habit":
            try:
                if len(value) != 5 or dt.time.fromisoformat(value).strftime("%H:%M") != value:
                    raise bad
            except (TypeError, ValueError):
                raise bad from None
        if name == "habit":
            from app.services.notification_occurrences import habit_rows

            habits = dict(settings["habits"])
            if value is None:
                habits.pop(key, None)
            elif key in habit_rows(db, now.astimezone(zone(db)).date()):
                habits[key] = value
            else:
                raise bad
            settings["habits"] = habits
        else:
            settings[name] = value
    if name in ("planning", "planning_time", "daily_review", "daily_review_time", "block", "lead"):
        settings["schedule_configured"] = True
    if name in ("start", "end", "day", "quiet"):
        if settings["start"] == settings["end"]:
            raise HTTPException(422, "Choose different start and end times.")
        settings["since"] = now.timestamp()
    policy.notifications = settings
    db.add(policy)


def public(db, policy, device, now):
    from app.services.notification_occurrences import habit_rows

    tz = zone(db)
    return {
        **DEFAULT,
        **(policy.notifications or {}),
        "overrides": device.overrides or {},
        "labels": CATEGORIES,
        "timezone": tz.key,
        "habit_names": {k: v[0] for k, v in habit_rows(db, now.astimezone(tz).date()).items()},
    }
