from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from app.api.deps import utc_clock_seam
from app.api.errors import domain_http_error
from app.api.routes.days import get_reporting_settings
from app.core.config import Settings
from app.core.time import now_in_tz
from app.db.session import get_db
from app.schemas.battle_plan import (
    CurrentTaskDescriptionPatch,
    ProjectCreate,
    ProjectPatch,
    ProjectRead,
    ProjectReorder,
    ReminderClaimAction,
    ReminderClaimRead,
    ReminderClaimRequest,
    ReminderRead,
    SubtaskCheck,
    SubtaskRead,
    TaskCompletionRead,
    TaskCompletionUndo,
    TaskCreate,
    TaskIds,
    TaskListRead,
    TaskPatch,
    TaskRead,
    TaskReorder,
)
from app.services import battle_plan_service as service
from app.services import task_completion_service

router = APIRouter(tags=["battle-plan"])


#: Clock seam for the single Task Completion instant.
capture_utc_now = utc_clock_seam()


@router.get("/projects", response_model=list[ProjectRead])
def list_projects(db: Session = Depends(get_db)):
    return service.list_projects(db)


@router.post("/projects", response_model=ProjectRead, status_code=201)
def create_project(body: ProjectCreate, db: Session = Depends(get_db)):
    try:
        return service.create_project(db, body)
    except ValueError as exc:
        raise domain_http_error(exc) from exc


@router.post("/projects/reorder", response_model=list[ProjectRead])
def reorder_projects(body: ProjectReorder, db: Session = Depends(get_db)):
    try:
        return service.reorder_projects(db, body.project_ids)
    except ValueError as exc:
        raise domain_http_error(exc) from exc


@router.patch("/projects/{project_id}", response_model=ProjectRead)
def patch_project(project_id: int, body: ProjectPatch, db: Session = Depends(get_db)):
    try:
        return service.patch_project(db, project_id, body)
    except ValueError as exc:
        raise domain_http_error(exc) from exc


@router.delete("/projects/{project_id}", status_code=204)
def delete_project(project_id: int, db: Session = Depends(get_db)) -> Response:
    try:
        service.delete_project(db, project_id)
    except ValueError as exc:
        raise domain_http_error(exc) from exc
    return Response(status_code=204)


@router.get("/tasks", response_model=TaskListRead)
def list_tasks(
    state: str = Query("active", pattern="^(active|archived|trash)$"),
    planning_date: dt.date | None = Query(None),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_reporting_settings),
) -> TaskListRead:
    now = now_in_tz(settings.app_timezone)
    try:
        items = service.list_tasks(db, state, settings, planning_date=planning_date)
    except ValueError as exc:
        raise domain_http_error(exc) from exc
    return TaskListRead(items=items, timezone=settings.app_timezone, server_now_iso=now.isoformat())


@router.get("/tasks/{task_id}", response_model=TaskRead)
def get_task(
    task_id: int,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_reporting_settings),
) -> TaskRead:
    try:
        return service._to_read(service.get_task(db, task_id), settings, now_in_tz(settings.app_timezone))
    except ValueError as exc:
        raise domain_http_error(exc) from exc


@router.post("/tasks", response_model=TaskRead, status_code=201)
def create_task(
    body: TaskCreate,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_reporting_settings),
) -> TaskRead:
    try:
        row = service.create_task(db, body, settings)
        return service._to_read(row, settings, now_in_tz(settings.app_timezone))
    except ValueError as exc:
        raise domain_http_error(exc) from exc


@router.patch("/tasks/{task_id}/current-description", response_model=TaskRead)
def patch_current_description(
    task_id: int,
    body: CurrentTaskDescriptionPatch,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_reporting_settings),
) -> TaskRead:
    try:
        row = service.patch_task(db, task_id, body, settings)
        return service._to_read(row, settings, now_in_tz(settings.app_timezone))
    except ValueError as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc


@router.patch("/tasks/{task_id}", response_model=TaskRead)
def patch_task(
    task_id: int,
    body: TaskPatch,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_reporting_settings),
) -> TaskRead:
    try:
        row = service.patch_task(db, task_id, body, settings)
        return service._to_read(row, settings, now_in_tz(settings.app_timezone))
    except ValueError as exc:
        raise domain_http_error(exc) from exc


def _set_subtask_checked(
    db: Session, subtask_id: int, body: SubtaskCheck | None, *, checked: bool
) -> SubtaskRead:
    try:
        return task_completion_service.set_subtask_checked(
            db, subtask_id, checked=checked, expected_title=body.expected_title if body else None
        )
    except task_completion_service.SubtaskChanged as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise domain_http_error(exc) from exc


@router.post("/subtasks/{subtask_id}/check", response_model=SubtaskRead)
def check_subtask(
    subtask_id: int, body: SubtaskCheck | None = None, db: Session = Depends(get_db)
) -> SubtaskRead:
    return _set_subtask_checked(db, subtask_id, body, checked=True)


@router.post("/subtasks/{subtask_id}/uncheck", response_model=SubtaskRead)
def uncheck_subtask(
    subtask_id: int, body: SubtaskCheck | None = None, db: Session = Depends(get_db)
) -> SubtaskRead:
    return _set_subtask_checked(db, subtask_id, body, checked=False)


@router.post("/tasks/{task_id}/complete", response_model=TaskCompletionRead)
def complete_task(
    task_id: int,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_reporting_settings),
    captured_at: dt.datetime = Depends(capture_utc_now),
) -> TaskCompletionRead:
    try:
        row, token, removed_ids = task_completion_service.complete_task(
            db, task_id, captured_at, settings
        )
        return TaskCompletionRead(
            task=service._to_read(row, settings, now_in_tz(settings.app_timezone)),
            undo_token=token,
            removed_planned_block_ids=removed_ids,
        )
    except ValueError as exc:
        raise domain_http_error(exc) from exc


@router.post("/tasks/{task_id}/reopen", response_model=TaskRead)
def reopen_task(
    task_id: int,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_reporting_settings),
) -> TaskRead:
    try:
        row = task_completion_service.reopen_task(db, task_id)
        return service._to_read(row, settings, now_in_tz(settings.app_timezone))
    except ValueError as exc:
        raise domain_http_error(exc) from exc


@router.post("/tasks/{task_id}/undo-completion", response_model=TaskRead)
def undo_task_completion(
    task_id: int,
    body: TaskCompletionUndo,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_reporting_settings),
) -> TaskRead:
    try:
        row = task_completion_service.undo_task_completion(db, task_id, body.undo_token)
        return service._to_read(row, settings, now_in_tz(settings.app_timezone))
    except ValueError as exc:
        raise domain_http_error(exc) from exc


@router.post("/tasks/reorder", status_code=204)
def reorder_tasks(body: TaskReorder, db: Session = Depends(get_db)) -> Response:
    try:
        service.reorder_tasks(db, body.placements)
    except ValueError as exc:
        raise domain_http_error(exc) from exc
    return Response(status_code=204)


@router.post("/tasks/archive-completed", status_code=204)
def archive_completed(body: TaskIds, db: Session = Depends(get_db)) -> Response:
    try:
        service.archive_tasks(db, body.task_ids)
    except ValueError as exc:
        raise domain_http_error(exc) from exc
    return Response(status_code=204)


@router.post("/tasks/{task_id}/unarchive", status_code=204)
def unarchive_task(task_id: int, db: Session = Depends(get_db)) -> Response:
    try:
        service.unarchive_task(db, task_id)
    except ValueError as exc:
        raise domain_http_error(exc) from exc
    return Response(status_code=204)


@router.delete("/tasks/{task_id}", response_model=TaskRead)
def trash_task(
    task_id: int,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_reporting_settings),
) -> TaskRead:
    try:
        row = service.trash_task(db, task_id)
        return service._to_read(row, settings, now_in_tz(settings.app_timezone))
    except ValueError as exc:
        raise domain_http_error(exc) from exc


@router.post("/tasks/{task_id}/restore", status_code=204)
def restore_task(task_id: int, db: Session = Depends(get_db)) -> Response:
    try:
        service.restore_task(db, task_id)
    except ValueError as exc:
        raise domain_http_error(exc) from exc
    return Response(status_code=204)


@router.delete("/tasks/{task_id}/permanent", status_code=204)
def permanently_delete_task(task_id: int, db: Session = Depends(get_db)) -> Response:
    try:
        service.permanently_delete_task(db, task_id)
    except ValueError as exc:
        raise domain_http_error(exc) from exc
    return Response(status_code=204)


@router.get("/reminders/due", response_model=list[ReminderRead])
def due_reminders(
    db: Session = Depends(get_db), settings: Settings = Depends(get_reporting_settings)
) -> list[ReminderRead]:
    return service.due_reminders(db, settings)


@router.post("/reminders/{task_id}/claim", response_model=ReminderClaimRead)
def claim_reminder(task_id: int, body: ReminderClaimRequest, db: Session = Depends(get_db)) -> ReminderClaimRead:
    try:
        return ReminderClaimRead(token=service.claim_reminder(db, task_id, body.reminder_at))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/reminders/{task_id}/delivered", status_code=204)
def delivered_reminder(task_id: int, body: ReminderClaimAction, db: Session = Depends(get_db)) -> Response:
    try:
        service.acknowledge_reminder(db, task_id, body.reminder_at, body.token)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return Response(status_code=204)


@router.post("/reminders/{task_id}/release", status_code=204)
def release_reminder(task_id: int, body: ReminderClaimAction, db: Session = Depends(get_db)) -> Response:
    service.release_reminder(db, task_id, body.reminder_at, body.token)
    return Response(status_code=204)
