"""Durable submission and delivery, independent of response acknowledgement.

The same run_id joins a command to the existing turn, review, and Undo records.
All transactions enter the active planner (including worker and polling reads).
"""

from __future__ import annotations

import datetime as dt
import os
import re
from contextvars import ContextVar
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import case, func, select
from sqlalchemy.orm import defer

from app.ai import providers
from app.core.config import get_settings
from app.core.time import as_utc, utc_now
from app.db.session import get_engine
from app.models.activity import ActivityState
from app.models.assistant import (
    AssistantAttempt,
    AssistantCommand,
    AssistantConversation,
    QuickTrackingFailure,
)
from app.services import assistant_permissions, assistant_runs, assistant_storage, command_context
from app.services.assistant_db import assistant_session
from app.services.reporting import reporting_settings

active_command = ContextVar("assistant_active_command", default=None)
claim_token = ContextVar("assistant_command_claim", default=None)
LEASE = dt.timedelta(seconds=assistant_runs.LEASE_SECONDS)
PENDING = ("queued", "running")
ACTIVE_LIMIT = 15 * 60
LIMIT_MESSAGE = "The 15-minute limit was reached. Review saved progress before retrying."
LOST = "Work was interrupted. Check the saved result before retrying."


def enabled():
    return os.getenv("TIMEBOX_BACKGROUND_ASSISTANT", "1") != "0"


def _attempt(db, key, *, lock=False):
    query = select(AssistantAttempt).where(AssistantAttempt.run_id == key)
    return db.scalar(query.with_for_update() if lock else query)


def require_claim(db, key):
    """Fence late producers and prevent legacy submissions reusing a queued ID."""
    row = db.get(AssistantCommand, key, with_for_update=True)
    if row is None and claim_token.get() is None:
        return
    if (
        not row
        or row.status != "running"
        or row.owner != claim_token.get()
        or row.stop_requested
        or as_utc(row.lease_expires_at) <= utc_now()
    ):
        raise HTTPException(409, "This command is no longer available for execution.")


def _retry_quick(db, row, revision):
    """Consume one explicit retry of a failed interpretation, never a recorded action."""
    body = row.request["body"]
    if (
        row.status != "interrupted"
        or row.stop_requested
        or not body.get("attempt_id")
        or revision <= row.request.get("retry_revision", 0)
        or _attempt(db, row.run_id, lock=True)
    ):
        return
    report = db.get(QuickTrackingFailure, body["attempt_id"], with_for_update=True)
    if (
        not report
        or report.dismissed
        or report.device_id != body.get("device_id")
        or report.revision < revision
        or report.data.get("status") not in ("failed", "uncertain")
        or not report.data.get("retryable")
        or row.run_id not in report.data.get("request_ids", [])
    ):
        raise HTTPException(409, "This request is no longer available for retry. Check Day.")
    if not enabled():
        raise HTTPException(503, "Background work is paused. Please try again later.")
    allowed = assistant_permissions.grant(db).intersection(row.request.get("allowed", ()))
    row.request = {**row.request, "retry_revision": revision, "allowed": sorted(allowed - {"habits"})}
    row.finished_at = row.delivered_at = row.delivery = row.error = None
    row.status, row.attempts = "queued", 0
    db.commit()


def accept(key, conversation_id, payload, protocol, *, retry_revision=None, installation=None, capture=None):
    with assistant_storage.write_session("notifications", "command:" + key, conversation_id) as db:
        row = db.get(AssistantCommand, key, with_for_update=retry_revision is not None)
        if row:
            if (
                row.conversation_id != conversation_id
                or row.request.get("original", row.request["body"]) != payload
                or row.request["protocol"] != protocol
            ):
                raise HTTPException(409, "Command ID already used for another request.")
            if not conversation_id and retry_revision is not None:
                _retry_quick(db, row, retry_revision)
            return row
        row = insert(db, key, conversation_id, payload, protocol, installation=installation, capture=capture)
        db.commit()
        return row


def insert(db, key, conversation_id, payload, protocol, *, expected=None, installation=None, capture=None):
    from app.services import assistant_notifications

    if expected and db.get(AssistantCommand, key):
        raise HTTPException(409, "Command ID already used.")
    if not enabled():
        raise HTTPException(503, "Background work is paused. Please try again later.")
    if _attempt(db, key):
        raise HTTPException(409, "This command ID has already been used.")
    thread = None
    if conversation_id:
        thread = db.get(AssistantConversation, conversation_id)
        if not thread or thread.closed_at:
            raise HTTPException(410, "Conversation closed. Start a new conversation.")
        ambient = "ambient_v1" in (payload.get("capabilities") or [])
        if ambient != (thread.surface == "ambient"):
            raise HTTPException(409, "This conversation belongs to another entry point.")
    state = db.get(ActivityState, 1)
    allowed = assistant_permissions.grant(db, thread)
    prior_id = expected or payload.get("reply_to")
    prior = db.get(AssistantCommand, prior_id) if prior_id else None
    if prior:
        allowed.intersection_update(prior.request.get("allowed", ()))
    # A retry cannot become dependent on its own queued descendants.
    context = command_context.capture(db, thread, payload, before=prior.accepted_at if prior else None)
    if (
        expected
        and prior
        and not payload.get("reply_to")
        and payload["message"] == prior.request["body"]["message"]
    ):
        context = {k: prior.request[k] for k in ("parent", "context", "clarify") if k in prior.request}
    if context.get("parent"):
        allowed.intersection_update(db.get(AssistantCommand, context["parent"]).request.get("allowed", ()))
    if prior and is_private(prior):
        context["private"] = True
    if capture:
        from app.services import local_commands

        local_commands.validate(db, capture, payload)
        context["capture"] = capture
        allowed.clear()
    if installation:
        context["installation"] = str(installation)
    row = AssistantCommand(
        run_id=key,
        conversation_id=conversation_id,
        accepted_at=utc_now(),
        timezone=reporting_settings(db, get_settings()).app_timezone,
        cursor=state.cursor if state else 0,
        request={
            "body": payload,
            "protocol": protocol,
            "provider": providers.chat_provider(),
            "allowed": sorted(allowed),
            "expanded": assistant_permissions.expanded()
            and (not prior or prior.request.get("expanded", False)),
            "db_time": db.scalar(select(func.now())).isoformat(),
            **context,
        },
    )
    db.add(row)
    assistant_notifications.bind(db, row, expected=expected)
    if prior_id:
        for child in db.scalars(
            select(AssistantCommand)
            .where(AssistantCommand.status == "queued", AssistantCommand.conversation_id == conversation_id)
            .with_for_update()
        ):
            if child.request.get("parent") == prior_id:
                child.request = {**child.request, "parent": key, "context": [key]}
    return row


def protected(db, key):
    return (
        db.scalar(select(AssistantCommand.run_id).where(AssistantCommand.conversation_id == key).limit(1))
        is not None
    )


def _final(row, status, error=None):
    row.status, row.error = status, error
    row.finished_at, row.owner, row.lease_expires_at = utc_now(), None, None


def _reconcile(db, row):
    # Never replay an attempt which could already have published domain changes.
    attempt = _attempt(db, row.run_id, lock=True)
    if not attempt:
        return False
    if assistant_runs.is_live(attempt, utc_now()):
        row.lease_expires_at = attempt.lease_expires_at
        return True
    if attempt.status == "running":
        assistant_runs.reap(db, attempt.conversation_id)
    if attempt.tracking_result and attempt.tracking_result.get("status") in {"recorded", "undone"}:
        _final(row, "completed")
    elif (
        attempt.status == "completed"
        and attempt.tracking_mode == "review_later"
        and attempt.tracking_proposal
        and not attempt.tracking_result
    ):
        _final(row, "interrupted", LOST)
    elif row.stop_requested and attempt.status == "interrupted":
        _final(row, "stopped")
    else:
        _final(row, attempt.status, attempt.error)
    return True


def concurrency():
    try:
        return max(1, min(3, int(os.getenv("TIMEBOX_ASSISTANT_CONCURRENCY", "3"))))
    except ValueError:
        return 1


def _stale_capture(db, row):
    from app.services import local_commands

    try:
        local_commands.validate(
            db, {**row.request["capture"], "checked_at": utc_now().isoformat()}, row.request["body"]
        )
    except HTTPException:
        return True
    return False


def claim():
    """The planner lock serializes admission across processes, never provider I/O."""
    with assistant_storage.write_session("command-queue") as db:
        now = utc_now()
        running = list(
            db.scalars(select(AssistantCommand).where(AssistantCommand.status == "running").with_for_update())
        )
        row = next((job for job in running if as_utc(job.lease_expires_at) <= now), None)
        if row is None:
            if len(running) >= concurrency() or not enabled():
                return None
            queue = db.scalars(
                select(AssistantCommand)
                .where(AssistantCommand.status == "queued")
                .order_by(AssistantCommand.accepted_at, AssistantCommand.run_id)
                .with_for_update()
            )
            row = next(
                (
                    job
                    for job in queue
                    if not job.request.get("parent")
                    or command_context.prerequisite(db, job.request["parent"]) == "ready"
                ),
                None,
            )
            if row is None:
                return None
        if _reconcile(db, row):
            db.commit()
            return row if row.finished_at else None
        elif row.stop_requested:
            _final(row, "stopped")
        elif not enabled():
            return None
        elif row.attempts >= 3:
            _final(row, "interrupted", LOST)
        elif row.request["provider"] != providers.chat_provider():
            _final(row, "interrupted", "The AI connection changed. Reconnect before trying again.")
        elif row.timezone != reporting_settings(db, get_settings()).app_timezone:
            _final(row, "interrupted", "The reporting time zone changed. Review this command.")
        elif row.request.get("capture") and _stale_capture(db, row):
            _final(row, "interrupted", "Activity or timing changed. Review the original command.")
        else:
            if parent := row.request.get("parent"):
                saved = db.get(AssistantCommand, parent).request.get("saved_target")
                if saved:
                    row.request = {**row.request, "binding": saved}
            row.status, row.owner = "running", str(uuid4())
            row.lease_expires_at = now + LEASE
            row.attempts += 1
        db.commit()
        return row


def renew(job):
    with assistant_storage.write_session("command:" + job.run_id) as db:
        row = db.get(AssistantCommand, job.run_id, with_for_update=True)
        if (
            not row
            or row.owner != job.owner
            or row.stop_requested
            or as_utc(row.lease_expires_at) <= utc_now()
        ):
            return False
        row.lease_expires_at = utc_now() + LEASE
        db.commit()
        return True


def finish(job, events, error=None, *, transient=False, elapsed=0.0):
    with assistant_storage.write_session("command:" + job.run_id) as db:
        row = db.get(AssistantCommand, job.run_id, with_for_update=True)
        if not row or row.owner != job.owner:
            return
        used = row.request.get("active_seconds", 0) + elapsed
        if elapsed:
            row.request = {**row.request, "active_seconds": used}
        if not _reconcile(db, row):
            if row.stop_requested:
                _final(row, "stopped")
            elif used >= ACTIVE_LIMIT:
                _final(row, "interrupted", LIMIT_MESSAGE)
            elif transient and len(row.request.get("steps", ())) >= 8:
                _final(row, "interrupted", "Review progress before retrying this expensive operation.")
            elif transient and row.attempts < 3:
                row.status, row.owner, row.lease_expires_at = "queued", None, None
            else:
                _final(row, "interrupted", error or LOST)
        if row.finished_at:
            row.events = events or None
            if row.status == "interrupted":
                row.error = LIMIT_MESSAGE if used >= ACTIVE_LIMIT else row.error or error or LOST
        db.commit()


def request_stop(key, conversation_id=None):
    with assistant_storage.write_session("command:" + key) as db:
        row = db.get(AssistantCommand, key, with_for_update=True)
        if not row:
            return False
        if conversation_id and row.conversation_id != conversation_id:
            # Handoffs have two valid conversation IDs. Never fall through to
            # legacy cancellation for a receipt owned by a different thread.
            attempt = _attempt(db, key)
            if not attempt or attempt.conversation_id != conversation_id:
                raise HTTPException(404, "Command not found.")
        if row.status in PENDING:
            row.stop_requested = True
            if row.status == "queued":
                _final(row, "stopped")
            else:
                attempt = _attempt(db, key, lock=True)
                if attempt and attempt.status == "running":
                    attempt.stop_requested_at = utc_now()
            db.commit()
        return True


def get(key):
    with assistant_session(get_engine(), expire_on_commit=False) as db:
        row = db.get(AssistantCommand, key)
        if not row:
            raise HTTPException(404, "Command not found.")
        return row


def delivered(key):
    with assistant_storage.write_session("command:" + key) as db:
        row = db.get(AssistantCommand, key, with_for_update=True)
        if not row:
            raise HTTPException(404, "Command not found.")
        if row.finished_at and not row.delivered_at:
            row.delivered_at = utc_now()
            db.commit()


def is_private(row):
    body = row.request["body"]
    return (
        row.request.get("private", False)
        or body.get("silent", False)
        or bool(
            re.search(
                r"\b(?:do not|don['’]t) notify me\b|\b(?:keep (?:this|it) private|no notifications?)\b",
                body["message"],
                re.I,
            )
        )
    )


def _public(row, attempt, question):
    # Keep the three clients on the same outcome and progress wording.
    body = row.request["body"]
    result = attempt.tracking_result if attempt else None
    quick = (
        (attempt.context_inputs or {}).get("result") if attempt and attempt.tracking_mode == "quick" else None
    )
    ambient = "ambient_v1" in (body.get("capabilities") or []) and (
        not attempt or attempt.conversation_id == row.conversation_id
    )
    age = (as_utc(row.finished_at or utc_now()) - as_utc(row.accepted_at)).total_seconds()
    step = (
        "Stopping…"
        if row.stop_requested
        else "Waiting for earlier request"
        if row.status == "queued" and row.request.get("parent")
        else "Queued"
        if row.status == "queued"
        else "Checking progress…"
        if age >= 300
        else "Still working…"
        if age >= 60
        else row.request.get("step", "Working…")
    )
    message = (
        row.error
        or ("Stopped" if row.status == "stopped" else None)
        or (result or {}).get("message")
        or (quick or {}).get("message")
        or ("Assistant has a question" if question else None)
        or (attempt.answer if attempt else None)
        or "Open Assistant to review the result."
    )
    return {
        "surface": "quick" if row.conversation_id is None else "ambient" if ambient else "internal",
        "page": (body.get("screen") or {}).get("page"),
        "step": step if not row.finished_at else None,
        "elapsed_seconds": int(age),
        "summary": message if row.finished_at else None,
        "run_id": row.run_id,
        "conversation_id": attempt.conversation_id if attempt else row.conversation_id,
        "origin_id": row.conversation_id,
        "question": body["message"],
        "status": row.status,
        "accepted_at": as_utc(row.accepted_at),
        "timezone": row.timezone,
        "finished_at": as_utc(row.finished_at) if row.finished_at else None,
        "delivered": row.delivered_at is not None,
        "stop_requested": row.stop_requested,
        "private": is_private(row),
        "error": row.error,
        "answer": attempt.answer if attempt and row.status == "completed" else None,
        "tracking_result": result,
        "quick_result": quick,
        "ask_user": question if row.status == "completed" else None,
    }


def receipts(key=None, installation=None):
    scope = (
        assistant_storage.write_session("notifications") if installation else assistant_session(get_engine())
    )
    with scope as db:
        query = (
            select(AssistantCommand, AssistantAttempt, AssistantAttempt.context_inputs["ask_user"])
            .options(
                defer(AssistantCommand.events),
                defer(AssistantAttempt.snapshots),
                defer(AssistantAttempt.context_inputs),
                defer(AssistantAttempt.displayed_plan),
                defer(AssistantAttempt.tracking_proposal),
            )
            .outerjoin(AssistantAttempt, AssistantCommand.run_id == AssistantAttempt.run_id)
        )
        if key:
            item = db.execute(query.where(AssistantCommand.run_id == key)).first()
            if not item:
                raise HTTPException(404, "Command not found.")
            return _public(*item)
        rows = db.execute(
            query.where(AssistantCommand.delivered_at.is_(None))
            .order_by(
                case((AssistantCommand.finished_at.is_(None), 0), else_=1),
                AssistantCommand.finished_at.desc(),
                AssistantCommand.accepted_at,
            )
            .limit(50)
        )
        values = [_public(*pair) for pair in rows]
        if installation:
            from app.services.assistant_delivery import present

            return present(db, installation, values)
        return values


def progress(key, tool):
    # Never store model thoughts, arguments or raw tool output in the activity feed.
    step = {
        "read_activity": "Checking activity",
        "read_today_plan": "Checking the plan",
        "read_tasks": "Checking tasks",
        "read_habits": "Checking habits",
        "read_settings": "Checking settings",
        "read_time_goals": "Checking time goals",
    }.get(tool)
    if step:
        with assistant_storage.write_session("command:" + key) as db:
            require_claim(db, key)
            row = db.get(AssistantCommand, key)
            steps = list(dict.fromkeys([*row.request.get("steps", []), step]))
            row.request = {**row.request, "step": step + "…", "steps": steps}
            db.commit()


def edit_queued(db, key, message):
    job = db.get(AssistantCommand, key, with_for_update=True, populate_existing=True)
    if not message or not message.strip():
        raise HTTPException(422, "Enter a message.")
    if not job or job.status != "queued" or job.stop_requested or not job.conversation_id or job.attempts:
        raise HTTPException(409, "That command already started.")
    data = job.request
    body = {**data["body"], "message": message.strip()}
    if body.get("reply_to") or body.get("quick_request_id"):
        raise HTTPException(409, "Replies cannot be edited.")
    thread = db.get(AssistantConversation, job.conversation_id)
    context = command_context.capture(db, thread, body, before=job.accepted_at)
    allowed = set(data.get("allowed", [])) & assistant_permissions.grant(db, thread)
    if context.get("parent"):
        allowed.intersection_update(db.get(AssistantCommand, context["parent"]).request.get("allowed", ()))
    job.request = {
        **{k: v for k, v in data.items() if k not in ("parent", "clarify")},
        "private": is_private(job),
        "original": data.get("original", data["body"]),
        "body": body,
        "allowed": sorted(allowed),
        **context,
        "context": [
            run
            for run in context.get("context", [])
            if run in data.get("context", []) or run == context.get("parent")
        ],
    }


def stop_jobs(db, keys):
    jobs = db.scalars(
        select(AssistantCommand)
        .where(AssistantCommand.run_id.in_(keys))
        .order_by(AssistantCommand.accepted_at, AssistantCommand.run_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    for job in jobs:
        if job.status not in PENDING:
            continue
        job.stop_requested = True
        if job.status == "queued":
            _final(job, "stopped")
        elif (attempt := _attempt(db, job.run_id, lock=True)) and attempt.status == "running":
            attempt.stop_requested_at = utc_now()
