"""Bind a follow-up once at acceptance. A worker must never guess from completion order."""

import re

from sqlalchemy import select

from app.models.assistant import AssistantAttempt, AssistantCommand, AssistantTaskProposal
from app.models.assistant_change import AssistantChange
from app.models.assistant_domain import AssistantDomainProposal
from app.services.assistant_limits import MAX_CONTEXT_EXCHANGES

REFERENCE = re.compile(
    r"\b(?:it|them|that one|those|that task|this project|to that|instead|actually|make that|change that)\b",
    re.I,
)
EDIT = re.compile(
    r"^\s*(?:(?:can|could|would) you |please )*(?:create|add|plan|schedule|move|make|change|set|update|reschedule|edit|complete|start|stop|tick|track|record|remind|trash|rename|actually)\b",
    re.I,
)
AMBIGUOUS = "Which earlier request do you mean? Please name the item and the change."


def capture(db, thread, payload, *, before=None):
    if not thread:
        return {}
    prior = (
        select(AssistantAttempt.run_id, AssistantAttempt.acknowledged, AssistantAttempt.tracking_result)
        .where(
            AssistantAttempt.conversation_id == thread.id,
            AssistantAttempt.status == "completed",
        )
        .order_by(AssistantAttempt.id.desc())
        .limit(MAX_CONTEXT_EXCHANGES)
    )
    history = [
        key for key, read, saved in db.execute(prior) if read or (saved or {}).get("status") == "recorded"
    ]
    if payload.get("reply_to"):
        return {"context": [payload["reply_to"]]}
    result = {"context": history}
    if not REFERENCE.search(payload["message"]):
        return result
    query = select(AssistantCommand).where(
        AssistantCommand.conversation_id == thread.id,
        AssistantCommand.status.in_(("running", "queued", "completed")),
    )
    if before:
        query = query.where(AssistantCommand.accepted_at < before)
    candidates = [
        job
        for job in db.scalars(query.order_by(AssistantCommand.accepted_at.desc()).limit(20))
        if EDIT.search(job.request["body"]["message"])
    ]
    pending = [job for job in candidates if not job.finished_at]
    if len(pending) > 1:
        roots = {job.request.get("parent") for job in pending}
        if len([job for job in pending if job.run_id not in roots]) > 1:
            return {"context": [], "clarify": True}
    if candidates:
        parent = (pending or candidates)[0]
        result.update(parent=parent.run_id, context=[parent.run_id])
    return result


def prerequisite(db, key):
    """A completed response which is still a proposal is not a committed result."""
    parent = db.get(AssistantCommand, key)
    if not parent or parent.status in ("stopped", "interrupted"):
        return "failed"
    if parent.status != "completed":
        return "waiting"
    attempt = db.scalar(select(AssistantAttempt).where(AssistantAttempt.run_id == key))
    if not attempt or attempt.status != "completed":
        return "failed"
    if parent.request.get("remaining"):
        return "failed"
    if attempt.tracking_result:
        return "ready" if attempt.tracking_result.get("status") == "recorded" else "failed"
    if (attempt.context_inputs or {}).get("ask_user") or attempt.tracking_proposal:
        return "waiting"
    for model in (AssistantTaskProposal, AssistantChange, AssistantDomainProposal):
        for proposal in db.scalars(select(model).where(model.run_id == key)):
            if model == AssistantChange:
                if not proposal.receipt:
                    return "waiting"
                if proposal.receipt.get("status") != "applied" or proposal.receipt.get("undone"):
                    return "failed"
            elif proposal.status != "applied":
                return "waiting" if proposal.status in ("draft", "pending", "suspended") else "failed"
    return "failed" if parent.request.get("clarify") else "ready"


def visible(column):
    from app.services.command_receipts import active_command

    job = active_command.get()
    return column.in_(job.request["context"]) if job and "context" in job.request else True
