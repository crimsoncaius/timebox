from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.services.task_type_recommendation import Recommendation, recommend
from app.services.task_type_service import list_task_types

router = APIRouter(prefix="/task-types", tags=["task-types"])


class RecommendationRequest(BaseModel):
    automatic: bool = False
    name: str = Field(default="", max_length=2000)
    picker_query: str = Field(default="", max_length=2000)
    linked_task_name: str = Field(default="", max_length=2000)


@router.post("/recommendation", response_model=Recommendation)
def recommend_task_type(body: RecommendationRequest, db: Session = Depends(get_db),
                        settings: Settings = Depends(get_settings)) -> Recommendation:
    if body.automatic:
        from app.models.activity import ActivityState
        from app.services.task_type_inference import catalog, preference, classify, preview_key, remember_preview
        name = body.name.strip()
        paths = catalog(db)
        identity = preview_key(db, name, paths)
        answer = preference(db.get(ActivityState, 1), name)
        db.rollback()
        if not name or answer.get("skip"):
            return Recommendation(reason="unclassified")
        try:
            if "id" in answer:
                choice, options = (answer["id"] if paths.get(answer["id"]) == answer["path"] else None), []
            else:
                choice, options = classify(name, paths)
        except Exception:
            return Recommendation(reason="unavailable")
        remember_preview(identity, choice)
        return Recommendation(reason="recommended" if choice else "unclassified",
                              task_type_id=choice if isinstance(choice, int) else None,
                              new_path=choice if isinstance(choice, str) else None,
                              alternatives=[i for i in options if isinstance(i, int)])
    candidates = [(row.id, row.name) for row in list_task_types(db)]
    db.rollback()  # Release the read transaction before waiting on the provider.
    return recommend(body.name, candidates, settings, picker_query=body.picker_query,
                     linked_task_name=body.linked_task_name)
