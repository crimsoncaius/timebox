from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.core.config import get_settings
from app.services import chatgpt_plan as plan

router = APIRouter(prefix="/settings/chatgpt")


@router.get("")
def status():
    if not get_settings().local_chatgpt:
        return {"enabled": False}
    with plan.LOCK:
        data = plan.load()
        return dict(enabled=True, pending=plan.pending is not None, error=plan.error,
                    email=data.get("email"), model=data.get("model"), models=data.get("models", []))


class Selection(BaseModel):
    model: str


@router.put("")
def select(body: Selection):
    with plan.LOCK:
        data = plan.load()
        if body.model not in {m["slug"] for m in data.get("models", [])}:
            raise HTTPException(400, "Choose an available ChatGPT model.")
        plan.save(dict(data, model=body.model))
        return status()


@router.post("/connect")
def connect():
    try:
        return {"url": plan.start()}
    except plan.PlanError as exc:
        raise HTTPException(409, str(exc)) from None


@router.delete("")
def disconnect():
    try:
        plan.disconnect()
    except plan.PlanError as exc:
        raise HTTPException(502, str(exc)) from None
    return status()
