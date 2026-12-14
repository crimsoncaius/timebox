from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.assistant import AssistantAttempt
from app.schemas.activity import ActivityCommand

_COMMAND_KINDS = {
    "track": ("start", "switch", "edit"),
    "stop": ("stop",),
    "backfill": ("add",),
    "edit": ("edit",),
    "split": ("edit", "add"),
    "move_boundary": ("move_boundary",),
    "delete": ("delete",),
}


def confirmed_proposal(db: Session, body: ActivityCommand) -> dict | None:
    if not body.assistant_proposal_id:
        return None
    return db.scalar(select(AssistantAttempt.tracking_proposal).where(
        AssistantAttempt.status == "completed",
        AssistantAttempt.tracking_mode == "confirm",
        AssistantAttempt.tracking_proposal["proposal_id"].as_string() == body.assistant_proposal_id,
    ).limit(1))


def is_assistant(db: Session, body: ActivityCommand) -> bool:
    proposal = confirmed_proposal(db, body)
    if not proposal or body.kind not in _COMMAND_KINDS.get(proposal.get("action"), ()):
        return False
    if body.kind == "edit" and proposal["action"] == "track":
        plan = proposal.get("planned_block")
        return plan is not None and body.planned_block_id is not None and body.planned_block_id == plan.get("id")
    if body.kind in ("edit", "delete"):
        target = proposal.get("target")
        return target is not None and body.target_id is not None and body.target_id == target.get("id")
    return True
