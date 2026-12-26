from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.models.activity import ActivityState
from app.models.time_goal import TimeGoal
from app.schemas.task_type import (
    TaskTypeCreate,
    TaskTypeDeletePreview,
    TaskTypeListItem,
    TaskTypeMergePreview,
    TaskTypeMergeRequest,
    TaskTypePatch,
    TaskTypeRead,
)
from app.services import battle_plan_service, task_type_inference, task_type_merge, task_type_service

router = APIRouter(prefix="/task-types", tags=["task-types"])


@router.get("/clarifications")
def clarifications(db: Session = Depends(get_db)):
    return {"questions": task_type_inference.questions(db)}


@router.put("/clarifications")
def answer_clarification(body: task_type_inference.Answer, db: Session = Depends(get_db)):
    try:
        title, _ = task_type_inference.answer_question(db, body, apply=True)
        db.commit()
        return {"saved": title}
    except ValueError as error:
        raise HTTPException(409, str(error)) from error


@router.get("", response_model=list[TaskTypeListItem])
def list_task_types(db: Session = Depends(get_db)) -> list[TaskTypeListItem]:
    rows = task_type_service.list_task_types(db)
    counts = task_type_service.block_counts_by_task_type(db)
    task_counts = battle_plan_service.task_type_counts_by_state(db)
    from app.services import recurrence_service
    template_counts = recurrence_service.template_type_counts(db)
    goal_counts = dict(db.execute(select(TimeGoal.task_type_id, func.count()).group_by(TimeGoal.task_type_id)).all())
    return [
        TaskTypeListItem(
            **TaskTypeRead.model_validate(r).model_dump(),
            usage_count=counts.get(r.id, 0),
            task_usage_count=sum(task_counts.get(r.id, {}).values()),
            active_task_usage_count=task_counts.get(r.id, {}).get("active", 0),
            archived_task_usage_count=task_counts.get(r.id, {}).get("archived", 0),
            trashed_task_usage_count=task_counts.get(r.id, {}).get("trash", 0),
            recurring_template_usage_count=template_counts.get(r.id, 0),
            time_goal_usage_count=goal_counts.get(r.id, 0),
        )
        for r in rows
    ]


@router.post("", response_model=TaskTypeRead)
def create_task_type(
    body: TaskTypeCreate,
    db: Session = Depends(get_db),
) -> TaskTypeRead:
    try:
        row = task_type_service.create_task_type(db, body)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    return TaskTypeRead.model_validate(row)


@router.patch("/{task_type_id}", response_model=TaskTypeRead)
def patch_task_type(
    task_type_id: int,
    body: TaskTypePatch,
    db: Session = Depends(get_db),
) -> TaskTypeRead:
    try:
        row = task_type_service.patch_task_type(db, task_type_id, body)
    except ValueError as e:
        msg = str(e)
        if msg == "Task type not found":
            raise HTTPException(status_code=404, detail=msg) from e
        raise HTTPException(status_code=422, detail=msg) from e
    return TaskTypeRead.model_validate(row)


@router.get("/{task_type_id}/delete-preview", response_model=TaskTypeDeletePreview)
def preview_deletion(task_type_id: int, response: Response, db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    try:
        return task_type_service.review_deletion(db, task_type_id).preview
    except ValueError as e:
        raise HTTPException(404 if str(e) == "Task type not found" else 422, str(e)) from e


@router.delete("/{task_type_id}", status_code=204)
def delete_task_type(
    task_type_id: int,
    preview_token: str | None = Query(None),
    cascade_blocks: bool = Query(False),
    migrate_blocks_to: int | None = Query(None),
    clear_task_references: bool = Query(False),
    migrate_goals_to: int | None = Query(None),
    delete_goals: bool = Query(False),
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> None:
    if cascade_blocks and migrate_blocks_to is not None:
        raise HTTPException(
            status_code=422,
            detail="Cannot use cascade_blocks and migrate_blocks_to together",
        )
    # DELETE holds exclusive writer admission through the preview recheck
    # and commit, so a new recording cannot race this decision.
    if cascade_blocks or migrate_blocks_to is not None:
        activity = db.get(ActivityState, 1)
        if (settings.activity_tracking_dev or (activity is not None and activity.enabled)) and (
            task_type_service.cleanup_affects_actuals(db, task_type_id)
        ):
            raise HTTPException(409, "This change would affect recorded time. Review the Actual Blocks in Day first.")
    try:
        task_type_service.delete_with_reference_resolution(
            db,
            task_type_id,
            preview_token=preview_token,
            clear_task_references=clear_task_references,
            cascade_blocks=cascade_blocks,
            migrate_blocks_to=migrate_blocks_to,
            migrate_goals_to=migrate_goals_to,
            delete_goals=delete_goals,
        )
        db.commit()
    except task_type_service.StaleDeletionPreview as e:
        db.rollback()
        raise HTTPException(status_code=412, detail=str(e)) from e
    except ValueError as e:
        db.rollback()
        msg = str(e)
        if msg == "TASK_TYPE_IN_USE":
            raise HTTPException(
                status_code=409,
                detail="Task type is still used by existing blocks",
            ) from e
        if msg == "TASK_TYPE_USED_BY_TASKS":
            raise HTTPException(
                status_code=409,
                detail="Task type is still used by tasks or recurring templates",
            ) from e
        if msg == "TASK_TYPE_HAS_DESCENDANTS":
            raise HTTPException(
                status_code=409,
                detail="Task type still has saved subpaths",
            ) from e
        if msg == "Task type not found":
            raise HTTPException(status_code=404, detail=msg) from e
        raise HTTPException(status_code=422, detail=msg) from e
    except Exception:
        db.rollback()
        raise


@router.post("/{task_type_id}/merge-preview", response_model=TaskTypeMergePreview)
def preview_merge(task_type_id: int, body: TaskTypeMergeRequest, db: Session = Depends(get_db)):
    try:
        return task_type_merge.preview(db, task_type_id, body.target_id)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e


@router.post("/{task_type_id}/merge", response_model=TaskTypeMergePreview)
def merge_types(task_type_id: int, body: TaskTypeMergeRequest, db: Session = Depends(get_db)):
    try:
        result = task_type_merge.merge(db, task_type_id, body.target_id, body.preview_token)
        db.commit()
        return result
    except task_type_merge.StaleMergePreview as e:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(e)) from e
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(e)) from e
