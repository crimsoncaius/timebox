"""Project live reminder targets and one catch-up per quiet interval under the inbox lock."""

from __future__ import annotations

import datetime as dt
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import select

from app.core.config import get_settings
from app.core.time import as_utc
from app.models.assistant import AssistantNotification as Notice
from app.models.battle_plan import Task, TaskStatus
from app.models.day import Day
from app.models.time_block import BlockLane, TimeBlock
from app.services import notification_policy as policy
from app.services.account_context import current_owner
from app.services.battle_plan.reminders import DELIVERY_WINDOW
from app.services.reporting import reporting_settings


def habit_rows(db, day):
    from app.services.recurrence.habits import read_week

    rows = {}
    for h in read_week(db, day, reporting_settings(db, get_settings()), today=day, refresh=False).habits:
        if h.status.value != "active":
            continue
        for row in ([h] if h.tracked else []) + list(h.items):
            part = getattr(row, "item_id", None)
            key = str(h.template_id) + (f":{part}" if part else "")
            cell = next(c for c in row.days if c.date == day)
            due = (
                cell.tickable
                and cell.state in ("open", "partial", "empty", "count")
                and not (row.total.unit != "days" and row.total.done >= row.total.target)
            )
            rows[key] = (
                row.title,
                due,
                dict(lane="habit", date=day.isoformat(), id=h.template_id, item_id=part),
            )
    return rows


def _scheduled(db, settings, now, tz):
    local = now.astimezone(tz)
    day = local.date()
    minute = local.strftime("%H:%M")

    def instant(time):
        return dt.datetime.combine(day, dt.time.fromisoformat(time), tz).astimezone(dt.UTC)

    tasks = db.scalars(
        select(Task).where(
            Task.reminder_at <= now,
            Task.status != TaskStatus.completed,
            Task.archived_at.is_(None),
            Task.deleted_at.is_(None),
            Task.reminder_skipped_at.is_(None),
        )
    )
    for task in tasks:
        at = as_utc(task.reminder_at)
        if task.reminder_delivered_at and now - at > dt.timedelta(days=1):
            continue
        if not task.reminder_delivered_at and now > at + DELIVERY_WINDOW:
            if not task.reminder_claim_until or as_utc(task.reminder_claim_until) <= now:
                task.reminder_skipped_at = now
                task.reminder_claim_token = task.reminder_claim_until = None
            continue
        yield "task", str(task.id), at, task.title, "Task reminder", dict(lane="task", id=task.id), task
    for name, title in (("planning", "Plan your day"), ("daily_review", "Review your day")):
        if settings[name] and minute >= settings[name + "_time"]:
            yield (
                name,
                str(day),
                instant(settings[name + "_time"]),
                title,
                day.strftime("%a %d %b"),
                dict(lane="day", date=str(day)),
                None,
            )
    if settings["block"]:
        active = db.scalar(
            select(TimeBlock).where(
                TimeBlock.lane == BlockLane.actual,
                TimeBlock.end_at.is_(None),
                TimeBlock.start_at.is_not(None),
            )
        )
        linked = set(
            db.scalars(select(TimeBlock.planned_block_id).where(TimeBlock.planned_block_id.is_not(None)))
        )
        for block, date in db.execute(
            select(TimeBlock, Day.date)
            .join(Day, Day.id == TimeBlock.day_id)
            .where(
                TimeBlock.lane == BlockLane.planned,
                Day.date.between(day - dt.timedelta(days=1), day + dt.timedelta(days=1)),
            )
        ):
            if (
                block.id in linked
                or active
                and (active.task_id, active.task_type_id) == (block.task_id, block.task_type_id)
            ):
                continue
            zero = dt.datetime.combine(date, dt.time(), tz)

            def point(stamp, minutes, zero=zero):
                return as_utc(stamp) if stamp else (zero + dt.timedelta(minutes=minutes)).astimezone(dt.UTC)

            start, end = point(block.start_at, block.start_minute), point(block.end_at, block.end_minute)
            due = start - dt.timedelta(minutes=settings["lead"])
            if due <= now < end:
                yield (
                    "block",
                    f"{block.id}:{start}",
                    due,
                    block.name or "Planned Block",
                    f"Starts at {start.astimezone(tz):%H:%M}",
                    dict(
                        lane="planned",
                        id=block.id,
                        name=block.name or "Planned Block",
                        date=str(date),
                        start_minute=block.start_minute,
                    ),
                    None,
                )
    if settings["habits"]:
        for key, (title, due, target) in habit_rows(db, day).items():
            at = settings["habits"].get(key)
            if due and at and minute >= at:
                yield "habit", key, instant(at), title, "Habit reminder", target, None


def _key(kind, identity, at):
    return str(uuid5(NAMESPACE_URL, f"timebox/{current_owner.get()}/{kind}/{identity}/{at.isoformat()}"))


def project(db, cursor, rows, now, tz, settings):
    existing = {
        row.id: row
        for row in db.scalars(select(Notice).where(Notice.event.is_not(None), Notice.dismissed_at.is_(None)))
    }

    def add(kind, identity, at, title, detail, target, task=None, *, categories=None):
        key = _key(kind, identity, at)
        entry = existing.pop(key, None) or db.get(Notice, key)
        window = (
            DELIVERY_WINDOW
            if task
            else dt.timedelta(hours=12)
            if kind == "digest"
            else dt.timedelta(minutes=1)
        )
        if (entry and entry.dismissed_at) or (
            not entry and (now - at > window or (task and task.reminder_delivered_at))
        ):
            return
        if not entry:
            entry = Notice(id=key, created_at=at, updated_at=at, resolved_at=at)
            db.add(entry)
        event = dict(category=kind, target=target, until=(at + window).timestamp(), categories=categories)
        if entry.event != event:
            cursor.version += 1
            entry.version = cursor.version
            entry.event = event
        value = dict(
            id=key,
            run_id=key,
            version=entry.version,
            source="reminder" if target else "digest",
            category=kind,
            categories=categories,
            conversation_id=None,
            surface="notification",
            status=kind,
            section="recent",
            title=title,
            detail=detail,
            actions=["dismiss"],
            targets=[target] if target else [],
            question=None,
            created_at=at,
            updated_at=at,
            read_at=entry.read_at,
            resolved_at=at,
            unread=not entry.read_at,
            group="Today"
            if at.astimezone(tz).date() == now.astimezone(tz).date()
            else at.astimezone(tz).strftime("%a %d %b"),
            time=at.astimezone(tz).strftime("%H:%M"),
        )
        rows[key] = entry, value

    if current_owner.get() is not None:
        for params in _scheduled(db, settings, now, tz):
            add(*params)
    if settings["quiet"]:
        periods = {}
        for entry, item in rows.values():
            if (
                entry.delivered_at
                or item.get("private")
                or not item["unread"]
                or item["status"]
                in ("stopped", "undone", "dismissed", "cancelled", "expired", "replaced", "digest")
            ):
                continue
            category = policy.category(item)
            if category in settings["exceptions"]:
                continue
            until = policy.period(settings, item["updated_at"], tz)
            if until and until <= now and now - until < dt.timedelta(hours=12):
                if entry.event and now.timestamp() > entry.event["until"]:
                    continue
                periods.setdefault(until, []).append(category)
        if periods:
            end = max(periods)
            categories = periods[end]
            add(
                "digest",
                "quiet",
                end,
                "Quiet hours ended",
                f"{len(categories)} unread update" + ("s" if len(categories) != 1 else "") + " to review.",
                None,
                categories=sorted(set(categories)),
            )
    for stale in existing.values():
        stale.dismissed_at = now
        cursor.version += 1


def eligible(db, entry, now):
    if not entry.event or entry.delivered_at or entry.read_at or entry.event["until"] < now.timestamp():
        return False
    if entry.event["category"] == "task":
        task = db.get(Task, entry.event["target"]["id"], with_for_update=True, populate_existing=True)
        return bool(
            task
            and task.reminder_at
            and as_utc(task.reminder_at) == as_utc(entry.created_at)
            and not task.reminder_skipped_at
            and not task.reminder_delivered_at
            and not task.archived_at
            and not task.deleted_at
            and task.status != TaskStatus.completed
            and (
                not task.reminder_claim_until
                or as_utc(task.reminder_claim_until) <= now
                or task.reminder_claim_token == entry.id
            )
        )
    return True


def reserve(db, entry, now):
    if entry.event["category"] == "task":
        task = db.get(Task, entry.event["target"]["id"], with_for_update=True)
        task.reminder_claim_token = entry.id
        task.reminder_claim_until = as_utc(entry.created_at) + DELIVERY_WINDOW


def displayed(db, entry, now):
    if entry.event["category"] == "task":
        task = db.get(Task, entry.event["target"]["id"], with_for_update=True)
        if (
            not task
            or task.reminder_claim_token != entry.id
            or not task.reminder_at
            or as_utc(task.reminder_at) != as_utc(entry.created_at)
        ):
            return
        task.reminder_delivered_at = now
        task.reminder_claim_token = task.reminder_claim_until = None
    entry.delivered_at = now


def banner(db, rows, settings, device, now, tz):
    from app.services.assistant_delivery import active

    for entry, item in sorted(rows.values(), key=lambda pair: pair[1]["created_at"]):
        if (
            not entry.event
            or not policy.allowed(settings, device, item, "banner")
            or policy.silenced(settings, item, now, tz)
        ):
            continue
        if active(db, now, settings, item) != device:
            continue
        delivery = entry.delivery or {}
        if delivery.get("state") == "foreground" and delivery["until"] <= now.timestamp():
            delivery = {}
        if delivery and (delivery.get("state") != "foreground" or delivery.get("binding") != device.binding):
            continue
        if eligible(db, entry, now):
            if not delivery:
                reserve(db, entry, now)
                entry.delivery = dict(state="foreground", binding=device.binding, until=now.timestamp() + 30)
            return item
