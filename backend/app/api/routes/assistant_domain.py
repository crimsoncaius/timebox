"""Review, confirm and dismiss Habit, Time Goal and settings proposals (ADR 0028)."""
from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from app.db.session import get_engine
from app.services import assistant_domain_proposals as proposals
from app.services import assistant_task_operations
from app.services.assistant_db import assistant_session

router = APIRouter(prefix="/assistant/domain-proposals", tags=["assistant"])


def call(function, *args, **kwargs):
    try:
        return function(*args, **kwargs)
    except proposals.Refused as error:
        return JSONResponse({"status": error.status, "message": str(error)}, status_code=error.code)
    except (TimeoutError, SQLAlchemyError):
        # The outcome is unknown until a later read; confirmation is safe to repeat.
        return JSONResponse({"status": "checking", "conclusive": False}, status_code=202)


@router.get("/{proposal_id}")
def review(proposal_id: UUID):
    return call(proposals.get, str(proposal_id))


@router.post("/{proposal_id}/confirm")
def confirm(proposal_id: UUID, request: Request):
    def gated():
        # Activity cutover recovery pauses writes for these exactly as for Task proposals.
        with assistant_session(get_engine()) as db:
            assistant_task_operations.gate(db, request.headers.get("X-Timebox-Protocol"), write=True)
        return proposals.confirm(str(proposal_id))
    return call(gated)


@router.post("/{proposal_id}/dismiss")
def dismiss(proposal_id: UUID):
    return call(proposals.dismiss, str(proposal_id))
