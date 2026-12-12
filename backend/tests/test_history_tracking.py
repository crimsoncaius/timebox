from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.db.session import get_engine
from app.schemas.activity import ActivityCommand
from app.services import assistant_reviews, assistant_storage, history_tracking
from app.services.assistant_tracking_v2 import validate_proposal
from tests.test_activity_api import command

START = "2026-10-23T10:00:00Z"
END = "2026-10-23T11:00:00Z"
TYPE = {"id": 1, "path": "Reading"}
BLOCK = {"id": 5, "start_at": START, "end_at": END, "name": None, "task_type": TYPE, "task": None}


def saved_proposal(action, *, status="completed", tracking_mode="confirm", **fields):
    proposal = validate_proposal({
        "schema_version": 2,
        "proposal_id": str(uuid4()),
        "action": action,
        "task_types": [TYPE] if action in ("track", "backfill") else [],
        "proposed_at": END,
        "expires_at": "2026-10-23T11:15:00Z",
        "reporting_timezone": "UTC",
        **fields,
    })
    conversation, run = str(uuid4()), str(uuid4())
    assistant_storage.create(conversation, ["tracking_proposal_v1", "tracking_proposal_v2"])
    assistant_storage.begin(conversation, run, "Read", "test")
    if tracking_mode != "confirm":
        assistant_reviews.configure(run, tracking_mode)
    assistant_storage.capture(run, "", {}, None, status, proposal=proposal)
    return proposal["proposal_id"]


def activity_command(kind, **fields):
    return ActivityCommand.model_validate(command({
        "server_at": "2026-10-23T11:30:00Z", "current": None, "cursor": 0,
    }, kind, **fields))


@pytest.mark.parametrize(("action", "proposal_fields", "kind", "command_fields"), [
    ("track", {"schema_version": 1, "at": None, "block_name": None}, "start", {}),
    ("track", {}, "switch", {}),
    ("track", {"planned_block": BLOCK}, "edit", {"planned_block_id": 5}),
    ("stop", {}, "stop", {}),
    ("backfill", {"start": START, "end": END}, "add", {}),
    ("edit", {"target": BLOCK}, "edit", {"target_id": 5}),
    ("delete", {"target": BLOCK}, "delete", {"target_id": 5}),
    ("split", {"target": BLOCK, "at": "2026-10-23T10:30:00Z"}, "edit", {"target_id": 5}),
    ("split", {"target": BLOCK, "at": "2026-10-23T10:30:00Z"}, "add", {}),
])
def test_completed_proposal_matches_its_activity_command_after_expiry(action, proposal_fields, kind, command_fields):
    proposal_id = saved_proposal(action, **proposal_fields)
    body = activity_command(kind, assistant_proposal_id=proposal_id, **command_fields)
    with Session(get_engine()) as db:
        assert history_tracking.is_assistant(db, body)


def test_manual_unknown_incomplete_or_unrelated_commands_are_unattributed():
    completed = saved_proposal("edit", target=BLOCK)
    running = saved_proposal("stop", status="running")
    review_later = saved_proposal("stop", tracking_mode="review_later")
    with Session(get_engine()) as db:
        for body in (
            activity_command("stop"),
            activity_command("stop", assistant_proposal_id="unknown"),
            activity_command("stop", assistant_proposal_id=running),
            activity_command("stop", assistant_proposal_id=review_later),
            activity_command("stop", assistant_proposal_id=completed),
            activity_command("edit", assistant_proposal_id=completed, target_id=7),
        ):
            assert not history_tracking.is_assistant(db, body)
