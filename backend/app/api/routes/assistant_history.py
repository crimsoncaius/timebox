from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel

from app.services import assistant_history

router = APIRouter(prefix="/conversations")


@router.get("")
def list_conversations(limit: int = Query(default=20, ge=1, le=50), before: UUID | None = None,
                       include_ambient: bool = False, archived: bool = False):
    return assistant_history.list_conversations(limit, str(before) if before else None, include_ambient, archived)


@router.get("/{conversation_id}")
def read_conversation(conversation_id: UUID):
    return assistant_history.read_conversation(str(conversation_id))


@router.post("/{conversation_id}/resume")
def resume_conversation(conversation_id: UUID):
    return assistant_history.resume_conversation(str(conversation_id))


class Control(BaseModel, extra="forbid"):
    action: Literal["archive", "restore", "ask", "inherit", "delete", "continue"]
    confirmed: bool = False
    run_id: UUID | None = None


@router.post("/{conversation_id}/control")
def control(conversation_id: UUID, body: Control):
    return assistant_history.control(str(conversation_id), body.action, body.confirmed,
                                     str(body.run_id) if body.run_id else None)
