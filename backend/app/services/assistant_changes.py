"""Immutable previews with server-confirmed execution and durable receipts."""
from __future__ import annotations

import datetime as dt
import json
from contextlib import contextmanager
from typing import Annotated
from uuid import uuid4

from fastapi import HTTPException
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session, load_only

from app.core.config import get_settings
from app.core.time import utc_now
from app.db.activity_admission import admission
from app.db.session import get_engine
from app.models.assistant import AssistantAttempt, AssistantConversation
from app.models.assistant_change import AssistantChange
from app.services import (
    assistant_calendar,
    assistant_plan_changes,
    assistant_series_changes,
    assistant_taxonomy_changes,
    google_calendar,
    google_calendar_move,
)
from app.services.assistant_db import assistant_session
from app.services.assistant_limits import MAX_TASK_OPERATIONS, TASK_ADMISSION_SECONDS, TASK_PROPOSAL_SECONDS
from app.services.assistant_task_operations import gate
from app.services.assistant_tasks import Strict
from app.services.change_history import assistant_group
from app.services.google_calendar_source import GoogleUnavailable
from app.services.reporting import reporting_settings

CAPABILITY = "planning_proposal_v1"
TOOL_NAME = "propose_planning_change"
EVENT = "planning_proposal"

PlannedIntent = (
    assistant_plan_changes.CreatePlannedBlock | assistant_plan_changes.EditPlannedBlock |
    assistant_plan_changes.MovePlannedBlock | assistant_plan_changes.DeletePlannedBlock |
    assistant_plan_changes.CommitPlan
)
CalendarIntent = assistant_calendar.RefreshCalendar | assistant_calendar.ResolveCalendarConflict
TaxonomyIntent = (
    assistant_taxonomy_changes.CreateProject | assistant_taxonomy_changes.RenameProject | assistant_taxonomy_changes.DeleteProject |
    assistant_taxonomy_changes.AnswerClassification | assistant_taxonomy_changes.CreateTaskType | assistant_taxonomy_changes.RenameTaskType |
    assistant_taxonomy_changes.MergeTaskTypes | assistant_taxonomy_changes.DeleteTaskType
)


class ProposePlanningChangeArgs(Strict):
    change: Annotated[
        PlannedIntent | CalendarIntent | TaxonomyIntent | assistant_series_changes.SeriesIntent,
        Field(discriminator="action"),
    ]


def canonical(intent, anchor, zone):
    if isinstance(intent, assistant_series_changes.SeriesIntent):
        return assistant_series_changes.canonical(intent, anchor, zone)
    if intent.action == "plan_sequence":
        return {"action": intent.action, "changes": [canonical(item, anchor, zone) for item in intent.changes]}
    if intent.action == "resize_planned_block":
        return {"action": "edit_planned_block", "block_id": intent.block_id, "delta_minutes": intent.delta_minutes}
    if isinstance(intent, PlannedIntent):
        return assistant_plan_changes.canonical(intent, anchor, zone)
    if isinstance(intent, CalendarIntent):
        return assistant_calendar.canonical(intent, anchor, zone)
    return assistant_taxonomy_changes.canonical(intent)


def prepare(db, command, now, *, apply=False):
    action = command["action"]
    if action in assistant_series_changes.PLANNING_ACTIONS:
        return assistant_series_changes.prepare(db, command, now, apply=apply)
    if action == "plan_sequence":
        return prepare_sequence(db, command["changes"], now, apply=apply)
    if action == "commit_plan":
        return assistant_plan_changes.prepare_commit_plan(db, command, apply=apply)
    if action.endswith("_planned_block"):
        return assistant_plan_changes.prepare(db, command, now, apply=apply)
    if action in {"refresh_calendar", "resolve_calendar_conflict"}:
        return assistant_calendar.prepare(db, command, now, apply=apply)
    if action.endswith("_project"):
        return assistant_taxonomy_changes.prepare_project(db, command, apply=apply)
    return assistant_taxonomy_changes.prepare_task_type(db, command, apply=apply)


@contextmanager
def transaction():
    # Domain services may call Session.commit(). Joining an explicit outer
    # transaction keeps those flushes and the receipt in one commit.
    with admission(get_engine(), exclusive=True, timeout=TASK_ADMISSION_SECONDS) as connection:
        with assistant_session(connection) as outer, outer.begin():
            connection = outer.connection()
            if connection.dialect.name == "sqlite":
                # sqlite3's legacy transaction mode does not issue BEGIN for
                # SELECT or SAVEPOINT. The outer transaction must own both.
                connection.exec_driver_sql("BEGIN")
            with Session(connection, join_transaction_mode="rollback_only", autoflush=False, expire_on_commit=False) as db:
                db.info["inference_commit"] = outer
                yield db
                db.flush()


def source(db, run_id):
    return db.scalar(select(AssistantAttempt).where(AssistantAttempt.run_id == run_id))


def propose_command(command, conversation_id, run_id, *, review_type=False):
    from app.services.assistant_groups import supports_group
    if any(item.get("remaining_task_ids") for item in command.get("changes", [command])) and (
            command["action"] != "commit_plan" or not supports_group()):
        raise ValueError("Ask for the missing times before proposing this plan.")
    now = utc_now()
    with transaction() as db:
        attempt = source(db, run_id)
        conversation = db.get(AssistantConversation, conversation_id)
        if (attempt is None or attempt.conversation_id != conversation_id or attempt.status != "running"
                or conversation is None or conversation.closed_at is not None or CAPABILITY not in conversation.capabilities):
            raise ValueError("An open, compatible conversation is required")
        review = prepare(db, command, now)
        proposal_id = str(uuid4())
        payload = dict(
            schema_version=1, proposal_id=proposal_id, conversation_id=conversation_id, originating_run_id=run_id,
            action=command["action"], title=review.title, details=review.details, confirm_label=review.confirm_label,
            expires_at=(now + dt.timedelta(seconds=TASK_PROPOSAL_SECONDS)).isoformat(),
        )
        if review_type:
            payload["review_task_type"] = True
        if len(json.dumps(payload, ensure_ascii=False).encode("utf-8")) > 32 * 1024:
            raise ValueError("The review has too many changes. Review this operation on its Timebox surface.")
        db.add(AssistantChange(id=proposal_id, run_id=run_id, proposal=payload, command=command,
                               guard=google_calendar.digest(review.guard)))
        return payload


def propose(intent, conversation_id, run_id, anchor, zone, *, review_type=False):
    return propose_command(canonical(intent, anchor, zone), conversation_id, run_id, review_type=review_type)


def validate_event(value, conversation_id, run_id):
    with assistant_session(get_engine()) as db:
        row = db.get(AssistantChange, value["proposal_id"])
        if (row is None or row.run_id != run_id or row.proposal["conversation_id"] != conversation_id
                or row.proposal != value):
            raise ValueError("Unknown Assistant proposal")


def get_row(db, proposal_id):
    row = db.get(AssistantChange, proposal_id)
    if row is None:
        raise HTTPException(404, "Proposal not found")
    return row


def result(row, status, message=None, committed_at=None):
    return dict(schema_version=1, proposal_id=row.id, status=status, message=message, committed_at=committed_at)


def _cancelled(row):
    return result(row, "cancelled", "This proposal was cancelled when the conversation closed.")


def close_pending(db, conversation_id):
    # Keep the same terminal result after closed_at is cleared on resume.
    reviews = (select(AssistantChange).join(AssistantAttempt)
               .where(AssistantAttempt.conversation_id == conversation_id)
               .options(load_only(AssistantChange.id, AssistantChange.receipt)))
    for row in db.scalars(reviews):
        # A nullable JSON column can hold either SQL NULL or JSON null.
        if row.receipt is None:
            row.receipt = _cancelled(row)


def status(db, row, now):
    if row.receipt:
        return row.receipt
    attempt = source(db, row.run_id)
    conversation = db.get(AssistantConversation, attempt.conversation_id)
    if conversation.closed_at is not None:
        return _cancelled(row)
    if attempt.status == "running":
        return result(row, "draft", "Wait for the response to finish.")
    if attempt.status != "completed":
        return result(row, "invalid", "The response did not finish.")
    if dt.datetime.fromisoformat(row.proposal["expires_at"]) <= now:
        return result(row, "expired", "This proposal expired. Ask again to review current data.")
    newer = db.scalar(select(AssistantAttempt.id).join(AssistantChange, AssistantChange.run_id == AssistantAttempt.run_id)
                      .where(AssistantAttempt.conversation_id == attempt.conversation_id, AssistantAttempt.id > attempt.id,
                             AssistantAttempt.status == "completed").limit(1))
    from app.models.assistant import AssistantCommand
    if newer is not None and not db.get(AssistantCommand, attempt.run_id):
        return result(row, "replaced", "A newer proposal replaced this one.")
    return result(row, "pending")


def inspect(proposal_id, protocol):
    with transaction() as db:
        gate(db, protocol, write=False)
        return status(db, get_row(db, proposal_id), utc_now())


def confirm(proposal_id, protocol, *, dismiss=False):
    with transaction() as db, assistant_group(db):
        gate(db, protocol, write=True)
        now = utc_now()
        row = get_row(db, proposal_id)
        from app.services.assistant_groups import require_separate
        require_separate(db, row.run_id)
        current = status(db, row, now)
        if current["status"] != "pending":
            return current
        if dismiss:
            row.receipt = result(row, "dismissed", "Proposal dismissed.")
            return row.receipt

        def verify(at):
            try:
                return google_calendar.digest(prepare(db, row.command, at).guard) == row.guard
            except ValueError:
                return False

        action = row.command["action"]
        if action == "move_planned_block" and google_calendar.linked(db, row.command["block_id"]):
            try:
                review = prepare(db, row.command, now)
            except ValueError as exc:
                row.receipt = result(row, "stale", str(exc))
                return row.receipt
            if google_calendar.digest(review.guard) != row.guard:
                row.receipt = result(row, "stale", google_calendar_move.STALE)
                return row.receipt
            expires = dt.datetime.fromisoformat(row.proposal["expires_at"])
            state, message = google_calendar_move.confirm(
                db, review.guard, settings=reporting_settings(db, get_settings()), expires=expires,
            )
            receipt = result(row, state, message, utc_now().isoformat() if state == "applied" else None)
            if state != "pending":
                row.receipt = receipt
            return receipt
        unchanged = verify(now)
        if unchanged and action in {"resolve_calendar_conflict", "refresh_calendar"}:
            settings, _ = assistant_calendar.require_connection(db)
            try:
                with db.begin_nested():
                    google_calendar.synchronize(db, settings, now)
            except GoogleUnavailable as error:
                conn = google_calendar.connection(db)
                conn.data = {**conn.data, "error": str(error)}
                return result(row, "pending", "Google Calendar could not be checked. Retry when it is available.")
            if action == "refresh_calendar":
                row.receipt = result(row, "applied", "Google Calendar refreshed.", committed_at=utc_now().isoformat())
                return row.receipt
            now = utc_now()
            unchanged = verify(now)
        current = status(db, row, now)
        if current["status"] != "pending":
            return current
        if not unchanged:
            row.receipt = result(row, "stale", "The plan or saved items changed. Ask again to review current data.")
            return row.receipt
        if action == "commit_plan" and row.command.get("remaining_task_ids"):
            from app.services.assistant_groups import confirm_partial
            return confirm_partial(db, row, now)
        prepare(db, row.command, now, apply=True)
        row.receipt = result(row, "applied", "Change applied.", committed_at=utc_now().isoformat())
        return row.receipt


def recent_outcomes(conversation_id):
    from app.services import command_context
    with assistant_session(get_engine()) as db:
        rows = db.scalars(select(AssistantChange).join(AssistantAttempt, AssistantChange.run_id == AssistantAttempt.run_id)
                          .where(AssistantAttempt.conversation_id == conversation_id, command_context.visible(AssistantAttempt.run_id), AssistantAttempt.status == "completed")
                          .order_by(AssistantAttempt.id.desc()).limit(5)).all()
        now = utc_now()
        return [dict(action=row.proposal["action"], title=row.proposal["title"], **status(db, row, now)) for row in rows]


def prepare_sequence(db, changes, now, *, apply):
    """Preview in a savepoint so each step sees the actual result of the previous one."""
    from app.services.assistant_change_review import ChangeReview

    targets = {item["block_id"] for item in changes if "block_id" in item}
    for key in targets:
        assistant_plan_changes.get_block(db, key)
        if google_calendar.linked(db, key):
            raise ValueError("Review imported meetings separately before changing the plan.")
    if sum(len(item.get("placements", [item])) for item in changes) > MAX_TASK_OPERATIONS:
        raise ValueError("Too many changes for one plan.")
    if apply:
        for item in changes:
            prepare(db, item, now, apply=True)
        return
    connection = db.connection()
    preview = connection.begin_nested()
    details, guards = [], []
    try:
        with Session(connection, join_transaction_mode="rollback_only", autoflush=False, expire_on_commit=False) as trial:
            for item in changes:
                review = prepare(trial, item, now)
                prepare(trial, item, now, apply=True)
                details.extend([review.title, *review.details])
                guards.append(review.guard)
    finally:
        if preview.is_active:
            preview.rollback()
    return ChangeReview(f"Apply {len(changes)} plan changes", details, "Save plan", guards)
