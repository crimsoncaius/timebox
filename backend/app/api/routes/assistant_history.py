from uuid import UUID

from fastapi import APIRouter, Query

from app.services import assistant_history

router = APIRouter(prefix="/conversations")


@router.get("")
def list_conversations(limit: int = Query(default=20, ge=1, le=50), before: UUID | None = None):
    return assistant_history.list_conversations(limit, str(before) if before else None)


@router.get("/{conversation_id}")
def read_conversation(conversation_id: UUID):
    return assistant_history.read_conversation(str(conversation_id))


@router.post("/{conversation_id}/resume")
def resume_conversation(conversation_id: UUID):
    return assistant_history.resume_conversation(str(conversation_id))
