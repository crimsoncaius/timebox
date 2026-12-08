from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy.exc import SQLAlchemyError

from app.services import assistant_changes
from app.services.google_calendar_source import GoogleUnavailable

router = APIRouter(prefix="/planning-proposals")


def call(operation, proposal_id, request, **kwargs):
    try:
        return operation(str(proposal_id), request.headers.get("X-Timebox-Protocol"), **kwargs)
    except GoogleUnavailable as error:
        raise HTTPException(503, "Google Calendar could not be checked. Retry when it is available.") from error
    except ValueError as error:
        raise HTTPException(409, "This change could not be applied. Ask again to review the current plan.") from error
    except (SQLAlchemyError, TimeoutError) as error:
        raise HTTPException(503, "The result could not be checked. Retry with the same proposal.") from error


@router.get("/{proposal_id}")
def status(proposal_id: UUID, request: Request):
    return call(assistant_changes.inspect, proposal_id, request)


@router.post("/{proposal_id}/confirm")
def confirm(proposal_id: UUID, request: Request):
    return call(assistant_changes.confirm, proposal_id, request)


@router.post("/{proposal_id}/dismiss")
def dismiss(proposal_id: UUID, request: Request):
    return call(assistant_changes.confirm, proposal_id, request, dismiss=True)
