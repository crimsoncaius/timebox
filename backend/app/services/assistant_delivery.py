"""One claim per outcome, independent of read state, generation and domain writes."""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import logging
import os
from typing import Literal
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from app.core.time import as_utc, utc_now
from app.models.assistant import (
    AssistantCommand,
    AssistantDevice,
    AssistantNotification,
    AssistantPreferences,
    PushBinding,
)
from app.services import assistant_notifications as inbox
from app.services import assistant_permissions, assistant_push, assistant_storage, command_receipts
from app.services import notification_occurrences as occurrences
from app.services import notification_policy as options
from app.services.account_context import current_owner

ACTIVE = dt.timedelta(seconds=8)
EXPIRE = dt.timedelta(days=30)
MAX_AGE = dt.timedelta(minutes=5)
APP = "Timebox"
log = logging.getLogger(__name__)


class DeviceChange(BaseModel, extra="forbid"):
    installation: UUID
    binding: UUID
    platform: Literal["web", "ios", "android"]
    action: Literal["join", "away", "enable", "disable", "preview", "revoke", "display", "option", "settings"]
    legacy: options.ImportedSchedule | None = None
    option: options.Option | None = None
    preview: Literal["full", "summary", "hidden"] | None = None
    address: dict | None = None
    id: UUID | None = None
    version: int | None = Field(default=None, gt=0)


def enabled():
    return current_owner.get() is not None and os.getenv("TIMEBOX_ASSISTANT_PUSH") == "1" and inbox.enabled()


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def keys(device):
    yield digest("installation:" + device.id)
    if device.address:
        yield digest(device.platform + ":" + (device.address.get("endpoint") or device.address["token"]))


def stamp(device):
    return digest(f"{current_owner.get()}:{device.id}:{device.binding}")


def owns(db, device):
    return all((record := db.get(PushBinding, key)) and record.stamp == stamp(device) for key in keys(device))


def release(db, device):
    db.execute(
        delete(PushBinding).where(
            PushBinding.digest.in_(list(keys(device))), PushBinding.stamp == stamp(device)
        )
    )
    device.address = None
    device.copies = {}


def bind(db, device):
    from sqlalchemy.dialects.postgresql import insert
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert

    for key in sorted(keys(device)):
        stmt = (sqlite_insert if db.get_bind().dialect.name == "sqlite" else insert)(PushBinding)
        db.execute(
            stmt.values(digest=key, stamp=stamp(device)).on_conflict_do_update(
                index_elements=["digest"], set_={"stamp": stamp(device)}
            )
        )


def revoke_all(db, owner):
    token = current_owner.set(owner)
    try:
        for device in db.scalars(select(AssistantDevice).with_for_update()):
            release(db, device)
            db.delete(device)
    finally:
        current_owner.reset(token)


def change(body):
    now = utc_now()
    key, binding = str(body.installation), str(body.binding)
    available = enabled() and assistant_push.configured(body.platform)
    with assistant_storage.write_session("notifications", "assistant-policy") as db:
        policy = db.get(AssistantPreferences, 1, with_for_update=True) or assistant_permissions.defaults()
        device = db.get(AssistantDevice, key, with_for_update=True)
        if body.action == "join":
            if not device:
                device = AssistantDevice(id=key, binding=binding, platform=body.platform, registered_at=now)
                db.add(device)
            elif device.binding != binding or device.platform != body.platform or not owns(db, device):
                release(db, device)
                device.binding, device.platform, device.registered_at = binding, body.platform, now
            device.seen_at = device.active_at = now
            bind(db, device)
            if (
                body.legacy
                and current_owner.get()
                and body.platform == "web"
                and not (policy.notifications or {}).get("schedule_configured")
            ):
                for name, value in body.legacy.model_dump().items():
                    options.change(db, policy, device, options.Option(name=name, value=value), now)
        elif (
            not device
            or device.binding != binding
            or device.platform != body.platform
            or not owns(db, device)
        ):
            raise HTTPException(409, "This installation is no longer registered.")
        elif body.action == "option":
            options.change(db, policy, device, body.option, now)
        elif body.action == "settings":
            pass
        elif body.action == "away":
            device.active_at = None
        elif body.action == "preview":
            if not body.preview:
                raise HTTPException(422, "Choose a preview level.")
            policy.preview = body.preview
            db.add(policy)
        elif body.action == "enable":
            if not available:
                raise HTTPException(
                    503, "System notifications are unavailable. Notifications stay in Timebox."
                )
            if not body.address or not assistant_push.validate(body.platform, body.address):
                raise HTTPException(422, "Invalid notification subscription.")
            address = (
                {
                    "endpoint": body.address["endpoint"],
                    "keys": {k: body.address["keys"][k] for k in ("auth", "p256dh")},
                }
                if body.platform == "web"
                else {"token": body.address["token"]}
            )
            if device.address != address:
                release(db, device)
                device.address = address
                device.registered_at = now
                bind(db, device)
        elif body.action == "display":
            copy = (device.copies or {}).get(str(body.id))
            event = db.get(AssistantNotification, str(body.id))
            if (
                event
                and event.event
                and not event.dismissed_at
                and event.version == body.version
                and (event.delivery or {}).get("binding") == binding
            ):
                if event.id in inbox._items(db, now=now)[1] and occurrences.eligible(db, event, now):
                    occurrences.displayed(db, event, now)
            if copy and copy["version"] == body.version and not copy.get("withdraw"):
                device.copies = {**device.copies, str(body.id): {**copy, "displayed": True}}
        else:
            release(db, device)
            if body.action == "revoke":
                db.delete(device)
            else:
                bind(db, device)
        extra = options.public(db, policy, device, now) if body.action in ("settings", "option") else None
        db.commit()
        return {
            "options": extra,
            "available": available,
            "subscribed": available and bool(device.address),
            "preview": policy.preview or "summary",
            "public_key": os.getenv("TIMEBOX_VAPID_PUBLIC_KEY")
            if available and body.platform == "web"
            else None,
        }


def active(db, now, settings=None, item=None):
    return next(
        (
            d
            for d in db.scalars(
                select(AssistantDevice)
                .where(AssistantDevice.active_at.is_not(None), AssistantDevice.seen_at > now - ACTIVE)
                .order_by(AssistantDevice.active_at.desc(), AssistantDevice.id)
            )
            if owns(db, d) and (not item or options.allowed(settings, d, item, "banner"))
        ),
        None,
    )


def present(db, installation, rows):
    """Choose a single foreground consumer even when two devices poll together."""
    now = utc_now()
    device = db.get(AssistantDevice, str(installation))
    if not device or not owns(db, device):
        return rows
    # A poll which was already in flight when the app went away is not a resume.
    if device.active_at:
        device.seen_at = now
    db.flush()
    settings = options.preferences(db)
    tz = options.zone(db)
    live = {}
    if any(v["finished_at"] and not v["private"] for v in rows):
        live = {v["run_id"]: v for _, v in inbox._items(db, now=now)[1].values()}
    result = []
    for item in rows:
        if not item["finished_at"] or item["private"]:
            result.append(item)
            continue
        job = db.get(AssistantCommand, item["run_id"], with_for_update=True)
        if not job or job.delivered_at:
            continue
        notice = live.get(job.run_id)
        if not notice or options.silenced(settings, notice, now, tz):
            job.delivered_at = now
            result.append({**item, "suppress_banner": True})
            continue
        winner = active(db, now, settings, notice)
        item = {**item, "duration": settings["duration"]}
        if not winner and not any(
            options.allowed(settings, d, notice, "banner") for d in db.scalars(select(AssistantDevice))
        ):
            result.append({**item, "suppress_banner": True})
            continue
        # A losing poll must not claim delivery for an idle or disconnected client.
        if (not job.delivery or job.delivery["state"] == "failed") and winner == device:
            job.delivery = {"state": "foreground", "binding": device.binding}
        if (
            job.delivery
            and job.delivery["state"] == "foreground"
            and job.delivery["binding"] == device.binding
            and options.allowed(settings, device, notice, "banner")
        ):
            result.append(item)
        else:
            result.append({**item, "suppress_banner": True})
    db.commit()
    return result


def preview(item, mode):
    if mode == "hidden":
        return APP, "Open Timebox to see the update.", []
    if item.get("source") in ("reminder", "digest"):
        return (
            (item["title"][:80], item["detail"][:240], [])
            if mode == "full"
            else (
                APP,
                {
                    "digest": "You have updates to review.",
                    "task": "Task reminder.",
                    "habit": "Habit reminder.",
                    "planning": "Plan your day.",
                    "daily_review": "Review your day.",
                    "block": "Planned Block reminder.",
                }[item["category"]],
                [],
            )
        )
    action = next((a for a in ("undo", "retry", "reply") if a in item["actions"]), None)
    if action == "reply" and (item.get("question") or {}).get("kind") not in ("single", "text"):
        action = None
    actions = [action] if action else []
    if mode == "full":
        return item["title"][:80], item["detail"][:240] or "Open Timebox for details.", actions
    return (
        APP,
        {
            "question": "Assistant has a question.",
            "review": "A change is ready for review.",
            "failed": "Assistant needs your attention.",
            "saved": "Assistant saved a change.",
            "partial": "Some changes still need attention.",
        }.get(item["status"], "Your Assistant result is ready."),
        actions,
    )


def plan(db, now, configured):
    devices = []
    for device in db.scalars(
        select(AssistantDevice).order_by(AssistantDevice.seen_at.desc()).with_for_update()
    ):
        if as_utc(device.seen_at) < now - EXPIRE or not owns(db, device):
            release(db, device)
            db.delete(device)
        elif device.address and configured(device.platform):
            devices.append(device)
    if not devices:
        return
    policy = db.get(AssistantPreferences, 1)
    mode = policy.preview if policy else "summary"
    settings = options.preferences(db)
    tz = options.zone(db)
    cursor, rows = inbox._items(db, now=now)
    items = {k: v for k, (_, v) in rows.items()}
    count = sum(v["section"] == "attention" for v in items.values())
    for device in devices:
        for key, copy in list(device.copies.items()):
            item = items.get(key)
            if not copy.get("withdraw") and (
                not item
                or not item["unread"]
                or item["version"] != copy["version"]
                or copy["preview"] != mode
                or not options.allowed(settings, device, item, "system")
            ):
                device.copies = {**device.copies, key: {**copy, "withdraw": True, "attempt": 0, "due": 0}}
    for key, item in items.items():
        if not item["unread"] or item["status"] in ("stopped", "cancelled", "undone", "dismissed", "expired"):
            continue
        if item.get("private") or options.silenced(settings, item, now, tz):
            continue
        event = rows[key][0]
        if event.event:
            job = event
            if job.delivery and job.delivery.get("until", float("inf")) <= now.timestamp():
                job.delivery = None
            if job.delivery or not occurrences.eligible(db, job, now):
                continue
            at, origin = job.created_at, None
        else:
            job = db.get(AssistantCommand, item["run_id"])
            if (
                not job
                or job.delivery
                or job.delivered_at
                or not job.finished_at
                or now - as_utc(job.finished_at) > MAX_AGE
            ):
                continue
            at, origin = job.finished_at, job.request.get("installation")
        if active(db, now, settings, item):
            # Allow a recent foreground heartbeat to expire after an abrupt close.
            # The commands poll itself claims the in-app banner.
            continue
        candidates = [
            d
            for d in devices
            if as_utc(d.registered_at) <= as_utc(at) and options.allowed(settings, d, item, "system")
        ]
        if not candidates:
            continue
        target = next((d for d in candidates if d.id == origin), candidates[0])
        if event.event:
            occurrences.reserve(db, event, now)
        job.delivery = {"state": "sending", "binding": target.binding}
        target.copies = {
            **target.copies,
            key: {
                "version": item["version"],
                "run": item["run_id"],
                "event": bool(event.event),
                "attempt": 0,
                "preview": mode,
                "due": 0,
            },
        }
    for device in devices:
        for key, copy in list(device.copies.items()):
            if copy.get("due") is None or copy["due"] > now.timestamp():
                continue
            item = items.get(key)
            withdraw = bool(copy.get("withdraw"))
            if not withdraw and (not item or not item["unread"] or item["version"] != copy["version"]):
                continue
            title, text, actions = ("", "", []) if withdraw else preview(item, mode)
            ticket = str(uuid4())
            device.copies = {
                **device.copies,
                key: {**copy, "ticket": ticket, "attempt": copy["attempt"] + 1, "due": None},
            }
            data = dict(
                id=key,
                version=copy["version"],
                binding=device.binding,
                title=title,
                text=text,
                actions=actions,
                withdraw=withdraw,
                badge=count,
                revision=cursor.version,
            )
            yield device.id, ticket, assistant_push.Packet(device.platform, device.address, data)


def claim(configured=assistant_push.configured):
    with assistant_storage.write_session("notifications", "assistant-policy") as db:
        packets = list(plan(db, utc_now(), configured))
        db.commit()
        return packets


def current(lease):
    """Recheck the claimed destination and preview immediately before provider I/O."""
    key, ticket, packet = lease
    now = utc_now()
    with assistant_storage.write_session("notifications", "assistant-policy") as db:
        device = db.get(AssistantDevice, key)
        if (
            not device
            or not owns(db, device)
            or device.binding != packet.data["binding"]
            or device.address != packet.address
        ):
            return False
        copy = device.copies.get(packet.data["id"])
        if not copy or copy.get("ticket") != ticket:
            return False
        if packet.data["withdraw"]:
            return True
        policy = db.get(AssistantPreferences, 1)
        if copy["preview"] != (policy.preview if policy else "summary"):
            return False
        settings = options.preferences(db)
        _, rows = inbox._items(db, now=now)
        row = rows.get(packet.data["id"])
        if not row or not row[1]["unread"] or row[1]["version"] != copy["version"]:
            return False
        if (
            active(db, now, settings, row[1])
            or not options.allowed(settings, device, row[1], "system")
            or options.silenced(settings, row[1], now, options.zone(db))
        ):
            return False
        if copy.get("event"):
            return occurrences.eligible(db, row[0], now)
        job = db.get(AssistantCommand, copy["run"])
        if (
            not job
            or not job.finished_at
            or job.delivered_at
            or command_receipts.is_private(job)
            or now - as_utc(job.finished_at) > MAX_AGE
        ):
            return False
        return row[1]["run_id"] == job.run_id


def complete(lease, result):
    key, ticket, packet = lease
    notice = packet.data["id"]
    with assistant_storage.write_session("notifications") as db:
        device = db.get(AssistantDevice, key, with_for_update=True)
        if not device or device.binding != packet.data["binding"] or not owns(db, device):
            return
        copies = dict(device.copies)
        copy = copies.get(notice)
        if not copy or copy.get("ticket") != ticket:
            return
        if result == "retry" and copy["attempt"] < 3:
            copies[notice] = {**copy, "due": utc_now().timestamp() + 5 * copy["attempt"], "ticket": None}
        else:
            if not copy.get("withdraw"):
                job = db.get(
                    AssistantNotification if copy.get("event") else AssistantCommand,
                    copy["run"],
                    with_for_update=True,
                )
                if job and job.delivery == {"state": "sending", "binding": device.binding}:
                    job.delivery = {**job.delivery, "state": result}
                    if result in ("accepted", "unknown"):
                        if not copy.get("event"):
                            job.delivered_at = utc_now()
                        elif copy.get("displayed") and not job.delivered_at:
                            occurrences.displayed(db, job, utc_now())
                    else:
                        job.delivery = None
                        # A permanently invalid destination can fall back to another installation.
                        if result != "expired" and not copy.get("event"):
                            job.delivery = {"state": "failed"}
            if copy.get("withdraw") or result not in ("accepted", "unknown"):
                copies.pop(notice)
            else:
                copies[notice] = {**copy, "ticket": None, "handoff": result}
        device.copies = copies
        if result == "expired":
            release(db, device)
            bind(db, device)
        db.commit()


async def dispatch():
    from app.services.command_worker import active_accounts

    while True:
        if os.getenv("TIMEBOX_ASSISTANT_PUSH") == "1" and inbox.enabled():
            try:
                for owner in await asyncio.to_thread(active_accounts):
                    token = current_owner.set(owner)
                    try:
                        for lease in await asyncio.to_thread(claim):
                            outcome = "failed"
                            if enabled() and await asyncio.to_thread(current, lease):
                                outcome = await asyncio.to_thread(assistant_push.send, lease[2])
                            await asyncio.to_thread(complete, lease, outcome)
                    except Exception:
                        log.warning("Assistant delivery unavailable for a planner")
                    finally:
                        current_owner.reset(token)
            except Exception:
                log.warning("Assistant delivery inventory unavailable")
        await asyncio.sleep(3)
