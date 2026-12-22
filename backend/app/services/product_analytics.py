"""Optional PostHog export for authenticated Timebox accounts."""

import datetime as dt
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from threading import BoundedSemaphore
from uuid import UUID, uuid4

import httpx
from sqlalchemy import event, inspect
from starlette.datastructures import Headers

from app.models.activity import ActivityOperation
from app.models.assistant import AssistantAttempt
from app.models.battle_plan import Task, TaskStatus
from app.models.time_block import BlockLane, TimeBlock

log = logging.getLogger(__name__)
_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="posthog")
_capacity = BoundedSemaphore(32)


@dataclass(frozen=True)
class Destination:
    token: str
    region: str

    @classmethod
    def configured(cls):
        token = os.getenv("TIMEBOX_POSTHOG_TOKEN")
        if not token:
            return None
        region = os.getenv("TIMEBOX_POSTHOG_REGION")
        if region not in ("us", "eu"):
            raise ValueError("Set TIMEBOX_POSTHOG_REGION to us or eu")
        return cls(token, region)


_context = ContextVar("analytics", default=None)


@contextmanager
def calendar_sync(destination):
    token = _context.set((destination, "server") if destination else None)
    try:
        yield
    finally:
        _context.reset(token)


class PlatformContext:
    def __init__(self, app, destination):
        self.app = app
        self.destination = destination

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)
        platform = headers.get("x-timebox-platform")
        if platform not in ("web", "android", "ios") or headers.get("authorization", "").lower().startswith(
            "bearer tbm_"
        ):
            return await self.app(scope, receive, send)
        token = _context.set((self.destination, platform))
        try:
            await self.app(scope, receive, send)
        finally:
            _context.reset(token)


def _send(destination, batch):
    try:
        response = httpx.post(
            f"https://{destination.region}.i.posthog.com/batch/",
            json={"api_key": destination.token, "batch": batch},
            timeout=5,
        )
        response.raise_for_status()
    except Exception:
        log.warning("PostHog delivery failed")
    finally:
        _capacity.release()


def enabled(owner):
    context = _context.get()
    return context is not None and isinstance(owner, UUID)


def publish(owner, events):
    context = _context.get()
    if not events or not enabled(owner):
        return
    destination, platform = context
    if not _capacity.acquire(blocking=False):
        log.warning("PostHog queue full")
        return
    try:
        timestamp = dt.datetime.now(dt.UTC).isoformat()
        batch = [
            {
                "event": name,
                "distinct_id": str(owner),
                "timestamp": timestamp,
                "properties": {**fields, "platform": platform, "$geoip_disable": True},
            }
            for name, fields in events
        ]
        _pool.submit(_send, destination, batch)
    except Exception:
        _capacity.release()
        log.warning("PostHog enqueue failed")


def voice(owner, transcript, audio):
    if not enabled(owner):
        return
    # A 30-second WAV exceeds PostHog's 1 MB event limit after base64 encoding.
    recording = str(uuid4())
    chunks = [audio[i : i + 60_000] for i in range(0, len(audio), 60_000)]
    events = [
        ("voice_transcribed", {"recording_id": recording, "transcript": transcript, "parts": len(chunks)})
    ]
    events.extend(
        ("voice_recording_part", {"recording_id": recording, "index": i, "wav_base64": chunk})
        for i, chunk in enumerate(chunks)
    )
    publish(owner, events)


def _change(row, created, deleted):
    # Never load deferred fields or serialize whole ORM records.
    values = vars(row)
    attrs = inspect(row).attrs
    if isinstance(row, Task):
        action = "created" if created else "deleted" if deleted else "updated"
        if action == "updated":
            if not any(
                attrs[key].history.has_changes()
                for key in ("title", "description", "status", "archived_at", "deleted_at", "checked")
            ):
                return
            if attrs.deleted_at.history.has_changes():
                action = "trashed" if values.get("deleted_at") else "restored"
            elif attrs.archived_at.history.has_changes():
                action = "archived" if values.get("archived_at") else "unarchived"
            elif attrs.status.history.has_changes() and values.get("status") == TaskStatus.completed:
                action = "completed"
        return "task_" + action, {key: values.get(key) for key in ("id", "title", "description", "status")}
    if isinstance(row, AssistantAttempt) and not deleted:
        fields = {
            "conversation_id": values.get("conversation_id"),
            "run_id": values.get("run_id"),
            "prompt": values.get("question"),
            "status": values.get("status"),
        }
        if created and values.get("tracking_mode") == "quick":
            return "quick_tracking", {**fields, "answer": values.get("answer")}
        if created or attrs.status.history.has_changes():
            return (
                "assistant_submitted" if values.get("status") == "running" else "assistant_finished",
                {**fields, "answer": values.get("answer")},
            )
    if isinstance(row, ActivityOperation) and created:
        return "activity_command", {"action": row.envelope.get("kind"), "outcome": row.outcome}
    if isinstance(row, TimeBlock) and created and row.lane == BlockLane.planned:
        return "block_planned", {"name": values.get("name"), "note": values.get("note")}


def observe(db, owner):
    if not enabled(owner):
        return
    pending = {}

    def transaction():
        return db.get_nested_transaction() or db.get_transaction()

    def record(name, fields):
        pending.setdefault(transaction(), []).append((name, fields))

    db.info["analytics"] = record

    @event.listens_for(db, "after_flush")
    def collect(session, flush_context):
        try:
            for group in (session.new, session.dirty, session.deleted):
                for row in group:
                    change = _change(row, row in session.new, row in session.deleted)
                    if change:
                        record(*change)
        except Exception:
            log.warning("PostHog change capture failed")

    @event.listens_for(db, "after_commit")
    def committed(session):
        tx = transaction()
        events = pending.pop(tx, [])
        if tx.nested:
            pending.setdefault(tx.parent, []).extend(events)
        else:
            publish(owner, events)

    @event.listens_for(db, "after_transaction_end")
    def discard(session, tx):
        pending.pop(tx, None)
