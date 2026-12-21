"""Assistant reads for Habits, Time Goals and app settings (ADR 0028).

Nothing here changes a Habit outcome, a Time Goal or a setting. Reading Habits uses
the Habits view's read, which synchronizes recurring occurrences exactly as opening
that view does. Device-local settings are only known from the client's report.
"""
from __future__ import annotations

import datetime as dt
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import joinedload

from app.core.config import get_settings
from app.core.time import today_in_tz, utc_now
from app.db.activity_admission import admission
from app.db.session import get_engine
from app.models.time_goal import TimeGoal
from app.services import time_goals
from app.services.assistant_db import assistant_session
from app.services.recurrence import habits
from app.services.reporting import reporting_settings

PLANNED_BLOCK_LEADS = (0, 1, 5, 10, 15, 30)
OUTCOMES = {"met": "Met", "missed": "Missed", "open": "Open", "excused": "Excused", "upcoming": "Upcoming",
            "partial": "Missed (partly done)", "not_due": "Not due", "count": "Sessions recorded", "empty": "No sessions"}


class WeekArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    week: str = Field(default="this_week", description="this_week, last_week, or any YYYY-MM-DD inside the Calendar Week.")

    @field_validator("week")
    @classmethod
    def known(cls, value):
        if value not in {"this_week", "last_week"}:
            dt.date.fromisoformat(value)
        return value


class ReadHabitsArgs(WeekArgs):
    pass


class ReadTimeGoalsArgs(WeekArgs):
    pass


class ReadSettingsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Reminder(BaseModel):
    model_config = ConfigDict(extra="ignore")
    enabled: bool
    time: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d(:[0-5]\d)?$")


class DailyReminders(BaseModel):
    model_config = ConfigDict(extra="ignore")
    planning: Reminder | None = None
    review: Reminder | None = None


class InactivityPrompts(BaseModel):
    model_config = ConfigDict(extra="ignore")
    enabled: bool
    threshold_minutes: int = Field(ge=15, le=480)


class PlannedBlockReminders(BaseModel):
    model_config = ConfigDict(extra="ignore")
    enabled: bool
    lead_minutes: int

    @field_validator("lead_minutes")
    @classmethod
    def lead(cls, value):
        if value not in PLANNED_BLOCK_LEADS:
            raise ValueError("Unsupported lead time")
        return value


class DeviceSettings(BaseModel):
    """What the sending device reports about its own device-local settings."""

    model_config = ConfigDict(extra="ignore")
    focus_keep_awake: bool | None = None
    inactivity_prompts: InactivityPrompts | None = None
    daily_reminders: DailyReminders | None = None
    planned_block_reminders: PlannedBlockReminders | None = None
    notifications_allowed: bool | None = None


def resolve_week(value: str, today: dt.date) -> dt.date:
    if value == "this_week":
        return today
    if value == "last_week":
        return today - dt.timedelta(days=7)
    return dt.date.fromisoformat(value)


def _cells(days):
    # Not-due days carry no Habit Period; omit them to keep the read compact.
    return [{"date": cell.date.isoformat(), "state": cell.state, "outcome": OUTCOMES.get(cell.state, cell.state),
             **({"count": cell.count} if cell.state in {"count", "partial", "met", "open", "missed"} and cell.count else {}),
             **({"target": cell.target} if cell.target is not None else {}),
             "tickable": cell.tickable}
            for cell in days if cell.state != "not_due"]


def _total(total):
    return {"done": total.done, "target": total.target, "unit": total.unit, "tone": total.tone,
            **({"month": total.month.isoformat()} if total.month else {})}


def read_habits(args: ReadHabitsArgs) -> dict:
    settings = reporting_settings_now()
    today = today_in_tz(settings.app_timezone)
    week = resolve_week(args.week, today)
    if week > today + dt.timedelta(days=6 - today.weekday()):
        return {"error": "Choose this week or an earlier week."}
    return _read_weeks(settings, today, [week])[0]


def habit_weeks(today: dt.date, displayed: dt.date | None = None) -> list[dt.date]:
    """Mondays of the weeks a Habits request names most often: today's, yesterday's and the displayed week."""
    days = [today, today - dt.timedelta(days=1), *([displayed] if displayed and displayed <= today else [])]
    return sorted({day - dt.timedelta(days=day.weekday()) for day in days})


def preread_habits(now: dt.datetime, displayed: dt.date | None, *, timeout: float) -> list[dict]:
    """read_habits results for habit_weeks, anchored at the request's send time, in one admission."""
    settings = reporting_settings_now()
    today = now.astimezone(ZoneInfo(settings.app_timezone)).date()
    return _read_weeks(settings, today, habit_weeks(today, displayed), timeout=timeout)


def _read_weeks(settings, today: dt.date, weeks: list[dt.date], *, timeout: float | None = None) -> list[dict]:
    with admission(get_engine(), timeout=timeout) as connection, assistant_session(connection, autoflush=False) as db:
        results = {}
        earliest = None
        for week in reversed(weeks):
            target = max(week, earliest) if earliest is not None else week
            if target in results:
                continue
            result = habits.read_week(db, target, settings, today=today)
            earliest = result.earliest_week_start
            results[result.week_start] = result
        db.commit()
    read_at = utc_now().isoformat()
    return [_habits_view(settings, results[start], read_at) for start in sorted(results)]


def _habits_view(settings, result, read_at: str) -> dict:
    return {
        "kind": "habits", "read_at": read_at, "reporting_timezone": settings.app_timezone,
        "today": result.today.isoformat(), "week_start": result.week_start.isoformat(),
        "earliest_week_start": result.earliest_week_start.isoformat(),
        "habits": [{
            "template_id": habit.template_id, "title": habit.title, "mode": habit.mode.value,
            "status": habit.status.value, "frequency": habit.frequency.value, "interval": habit.interval,
            "weekdays": habit.weekdays, "quota_count": habit.quota_count,
            # A series heading tracked Checklist Items without being a Habit has no verdict.
            "tracked": habit.tracked,
            **({"total": _total(habit.total), "periods": _cells(habit.days)} if habit.tracked else {}),
            "items": [{"item_id": item.item_id, "title": item.title, "total": _total(item.total),
                       "periods": _cells(item.days)} for item in habit.items],
        } for habit in result.habits],
    }


def reporting_settings_now():
    with assistant_session(get_engine(), autoflush=False) as db:
        return reporting_settings(db, get_settings())


def goal_lifecycle(goal: TimeGoal, today: dt.date) -> str:
    if goal.end_date is not None:
        return "ended"
    return "upcoming" if goal.start_date > today else "active"


def goal_summary(goal_read, today: dt.date) -> dict:
    period = goal_read.period
    return {
        "goal_id": goal_read.id, "task_type": goal_read.task_type, "task_type_id": goal_read.task_type_id,
        "unit": goal_read.unit, "interval": goal_read.interval, "start_date": goal_read.start_date.isoformat(),
        "end_date": goal_read.end_date.isoformat() if goal_read.end_date else None,
        "lifecycle": "ended" if goal_read.end_date else "upcoming" if goal_read.start_date > today else "active",
        "current_target_minutes": goal_read.target_minutes,
        "next_target_minutes": goal_read.next_target_minutes,
        "next_target_date": goal_read.next_target_date.isoformat() if goal_read.next_target_minutes else None,
        "period": {"start": period.start.isoformat(), "end": period.end.isoformat(),
                   "target_minutes": period.target_minutes, "actual_minutes": round(period.duration_seconds / 60, 1),
                   "outcome": period.outcome, "contributing_blocks": len(period.blocks)},
        "week_minutes_by_day": {day.isoformat(): round(seconds / 60, 1) for day, seconds in sorted(goal_read.days.items())},
    }


def read_time_goals(args: ReadTimeGoalsArgs) -> dict:
    settings, now = reporting_settings_now(), utc_now()
    today = now.astimezone(ZoneInfo(settings.app_timezone)).date()
    week = resolve_week(args.week, today)
    with assistant_session(get_engine(), autoflush=False) as db:
        try:
            result = time_goals.read_week(db, week, settings.app_timezone, now)
        except ValueError as error:
            return {"error": str(error)}
        every = db.scalars(select(TimeGoal).options(joinedload(TimeGoal.task_type)).order_by(TimeGoal.id)).all()
        lifecycle = [{"goal_id": g.id, "task_type": g.task_type.name, "unit": g.unit, "interval": g.interval,
                      "start_date": g.start_date.isoformat(), "end_date": g.end_date.isoformat() if g.end_date else None,
                      "lifecycle": goal_lifecycle(g, today),
                      "targets": [{"effective_date": t.effective_date.isoformat(), "minutes": t.minutes} for t in g.targets]}
                     for g in every]
    return {
        "kind": "time_goals", "read_at": now.isoformat(), "reporting_timezone": settings.app_timezone,
        "today": today.isoformat(), "week_start": result.week_start.isoformat(),
        "goals_in_week": [goal_summary(goal, today) for goal in result.goals],
        "all_goals": lifecycle,
    }


def read_settings(device: dict | None) -> dict:
    settings = reporting_settings_now()
    report = DeviceSettings.model_validate(device).model_dump(exclude_none=True) if device else None
    return {
        "kind": "settings", "read_at": utc_now().isoformat(),
        "reporting_timezone": {"value": settings.app_timezone, "scope": "all devices"},
        "device": ({"status": "reported", "scope": "the device that sent this message", **report} if report
                   else {"status": "not_reported", "scope": "the device that sent this message",
                         "explanation": "This client does not report its device-local settings."}),
    }


SettingName = Literal["reporting_timezone", "focus_keep_awake", "inactivity_prompts",
                      "day_planning_reminder", "day_review_reminder", "planned_block_reminders"]
