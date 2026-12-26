"""Database-leased Assistant runs (ADR 0023).

The worker generating a response owns its running attempt through a lease it
renews every heartbeat. Any worker can record a stop request; the owner sees it
at its next heartbeat and stops. A run whose lease lapses, or whose owner
ignores a stop request past a grace period, is presumed dead: it is marked
interrupted (keeping its captured output) and no longer blocks the conversation.
"""

from __future__ import annotations

import datetime as dt
import os
import socket
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import and_, or_, select, update

from app.core.time import as_utc, utc_now
from app.models.assistant import AssistantAttempt, AssistantConversation

HEARTBEAT_SECONDS = 2.0
# Longer than the worst event-loop stall: a synchronous checkpoint can wait out
# the admission and transaction budgets (5 + 10 seconds) before it returns.
LEASE_SECONDS = 45
# A live owner honours a stop request within a heartbeat or two.
STOP_GRACE_SECONDS = 15
LAPSED = "The backend stopped before this response finished."
RESTARTED = "The backend restarted before this response finished."
NOT_RECORDED = "No activity was recorded by this request."


def worker_identity() -> str:
    return f"{socket.gethostname()[:48]}:{os.getpid()}:{uuid4().hex[:12]}"


def live(now):
    """A running attempt whose owner is presumed alive and not ignoring a stop."""
    return and_(AssistantAttempt.status == "running",
                AssistantAttempt.lease_expires_at.is_not(None),
                AssistantAttempt.lease_expires_at > now,
                or_(AssistantAttempt.stop_requested_at.is_(None),
                    AssistantAttempt.stop_requested_at > now - dt.timedelta(seconds=STOP_GRACE_SECONDS)))


def is_live(row, now) -> bool:
    return (row.status == "running" and row.lease_expires_at is not None and as_utc(row.lease_expires_at) > now
            and (row.stop_requested_at is None
                 or as_utc(row.stop_requested_at) > now - dt.timedelta(seconds=STOP_GRACE_SECONDS)))


def accepting_output(now):
    """A stopping owner still excludes new runs, but cannot renew or publish.

    Check the conversation too for closes made before they recorded a Stop.
    Direct storage users have no worker lease.
    """
    return and_(
        AssistantAttempt.status == "running",
        AssistantAttempt.stop_requested_at.is_(None),
        or_(AssistantAttempt.owner.is_(None), AssistantAttempt.lease_expires_at > now),
        select(AssistantConversation.id).where(
            AssistantConversation.id == AssistantAttempt.conversation_id,
            AssistantConversation.closed_at.is_(None),
        ).exists(),
    )


def reap(db, conversation_id=None, *, legacy=False, now=None):
    """End presumed-dead runs; ``legacy`` also takes lease-less running rows.

    Lease-less rows come from before leases existed or from direct storage use
    without an owner; only startup recovery treats those as abandoned.
    """
    from app.services.assistant_task_operations import finish_source
    now = now or utc_now()
    running = AssistantAttempt.status == "running"
    lapsed = and_(running, AssistantAttempt.lease_expires_at.is_not(None), or_(
        AssistantAttempt.lease_expires_at <= now,
        and_(AssistantAttempt.stop_requested_at.is_not(None),
             AssistantAttempt.stop_requested_at <= now - dt.timedelta(seconds=STOP_GRACE_SECONDS))))
    condition = or_(lapsed, and_(running, AssistantAttempt.lease_expires_at.is_(None))) if legacy else lapsed
    if conversation_id is not None:
        condition = and_(condition, AssistantAttempt.conversation_id == conversation_id)
    rows = list(db.scalars(select(AssistantAttempt).where(condition).order_by(AssistantAttempt.id).with_for_update()))
    for row in rows:
        # A dead owner never honoured the stop request; the user's stop stands.
        row.status = "stopped" if row.stop_requested_at is not None else "interrupted"
        reason = RESTARTED if row.lease_expires_at is None else LAPSED
        if row.status == "interrupted":
            row.error = reason
        if row.tracking_mode == "review_later" and row.tracking_result is None:
            row.tracking_result = {"status": "not_recorded", "message": f"{reason} {NOT_RECORDED}"}
        finish_source(db, row.run_id, row.status)
    db.flush()
    return [row.run_id for row in rows]


def admit(db, conversation_id, owner, now):
    """Detached commands share a chat under account admission. Legacy streams remain exclusive."""
    db.get(AssistantConversation, conversation_id, with_for_update=True)
    reap(db, conversation_id, now=now)
    from app.models.assistant import AssistantCommand
    from app.services.command_receipts import claim_token
    others = select(AssistantAttempt.id).where(AssistantAttempt.conversation_id == conversation_id, live(now))
    if claim_token.get():
        others = others.where(~AssistantAttempt.run_id.in_(select(AssistantCommand.run_id)))
    if db.scalar(others.limit(1)):
        raise HTTPException(409, "A response is already running. Stop it or wait.")
    return {"owner": owner, "lease_expires_at": now + dt.timedelta(seconds=LEASE_SECONDS)}


def request_stop(db, conversation_id, run_id, owner, now):
    """Record a stop request. Returns True when another live worker must honour it."""
    row = db.scalar(select(AssistantAttempt).where(
        AssistantAttempt.conversation_id == conversation_id, AssistantAttempt.run_id == run_id).with_for_update())
    if row is None or (row.tracking_result or {}).get("status") in {"recorded", "undone"}:
        return False
    remote = row.owner not in (None, owner) and is_live(row, now)
    if row.status == "running" and row.stop_requested_at is None:
        row.stop_requested_at = now
    if not remote and not row.acknowledged:
        row.status = "stopped"
    db.flush()
    return remote


def heartbeat(run_id, owner) -> bool:
    """Renew the lease; False when generation must stop (stop request, closed
    conversation, or the lease was lost to recovery)."""
    from app.services.assistant_task_operations import transaction
    with transaction(scope=[]) as db:
        now = utc_now()
        owned = and_(AssistantAttempt.run_id == run_id, AssistantAttempt.owner == owner)
        renewed = db.execute(update(AssistantAttempt).where(owned, accepting_output(now))
                             .values(lease_expires_at=now + dt.timedelta(seconds=LEASE_SECONDS)))
        # A completed response may still be delivering its Review later receipt.
        keep = bool(renewed.rowcount) or db.scalar(select(AssistantAttempt.id).join(
            AssistantConversation, AssistantConversation.id == AssistantAttempt.conversation_id,
        ).where(owned, AssistantAttempt.status == "completed", AssistantAttempt.stop_requested_at.is_(None),
                AssistantConversation.closed_at.is_(None))) is not None
        db.commit()
    return keep
