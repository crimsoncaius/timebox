from __future__ import annotations

import datetime as dt
import hashlib
import json

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.api.routes.days import get_reporting_settings
from app.core.config import Settings
from app.core.time import today_in_tz
from app.db.scoped_admission import scope_key
from app.db.session import get_db
from app.models.battle_plan import RecurrenceStatus, RecurringTemplate
from app.schemas.battle_plan import (
    RecurrencePreviewRead,
    RecurrencePreviewRequest,
    RecurringTemplateCreate,
    RecurringTemplatePatch,
    RecurringTemplateRead,
    RoutineCalendarRead,
)
from app.services import recurrence_service as service
from app.services.recurrence.calendar import read_calendar

router = APIRouter(prefix="/recurring-templates", tags=["recurring-templates"])


def _error(exc: ValueError) -> HTTPException:
    message = str(exc)
    if message == "Recurring template not found":
        return HTTPException(status_code=404, detail=message)
    if message.startswith("BACKFILL_CONFIRMATION_REQUIRED:"):
        _, cycles, tasks = message.split(":")
        return HTTPException(
            status_code=409,
            detail={"code": "backfill_confirmation_required", "past_cycles": int(cycles), "past_tasks": int(tasks)},
        )
    return HTTPException(status_code=422, detail=message)


@router.post("/preview", response_model=RecurrencePreviewRead)
def preview_rule(
    body: RecurrencePreviewRequest,
    settings: Settings = Depends(get_reporting_settings),
) -> RecurrencePreviewRead:
    return service.preview(body, today_in_tz(settings.app_timezone))


@router.get("", response_model=list[RecurringTemplateRead])
def list_templates(
    status: RecurrenceStatus = Query(RecurrenceStatus.active),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_reporting_settings),
) -> list[RecurringTemplateRead]:
    return service.list_templates(db, status, settings)


@router.post("", response_model=RecurringTemplateRead, status_code=201)
def create_template(
    body: RecurringTemplateCreate,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_reporting_settings),
) -> RecurringTemplateRead:
    try:
        if body.creation_id is None:
            row = service.create_template(db, body, settings)
            return service.to_read(db, row, settings)

        # Lock before the lookup so simultaneous retries cannot both generate
        # occurrences. The planner scope also applies to the unique index.
        key = str(body.creation_id)
        if db.get_bind().dialect.name == "postgresql":
            db.execute(text("SELECT pg_advisory_xact_lock(157148, :key)"), {"key": scope_key(key)})
        payload = json.dumps(body.model_dump(mode="json", exclude_unset=True), sort_keys=True)
        digest = hashlib.sha256(payload.encode()).hexdigest()
        saved = db.scalar(select(RecurringTemplate).where(RecurringTemplate.creation_id == key))
        if saved is not None:
            if saved.creation_digest != digest:
                raise HTTPException(409, "This series was already saved. Reopen it in Recurring Tasks to make changes.")
            return service.to_read(db, saved, settings)
        row = service.create_template(db, body, settings, commit=False)
        row.creation_id = key
        row.creation_digest = digest
        db.commit()
        return service.to_read(db, row, settings)
    except ValueError as exc:
        raise _error(exc) from exc


@router.get("/{template_id}", response_model=RecurringTemplateRead)
def get_template(
    template_id: int,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_reporting_settings),
) -> RecurringTemplateRead:
    try:
        return service.get_template(db, template_id, settings)
    except ValueError as exc:
        raise _error(exc) from exc


@router.patch("/{template_id}", response_model=RecurringTemplateRead)
def patch_template(
    template_id: int,
    body: RecurringTemplatePatch,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_reporting_settings),
) -> RecurringTemplateRead:
    try:
        row = service.patch_template(db, template_id, body, settings)
        return service.to_read(db, row, settings)
    except (ValueError, TypeError) as exc:
        raise _error(ValueError(str(exc))) from exc


def _lifecycle(action, template_id: int, db: Session, settings: Settings) -> RecurringTemplateRead:
    try:
        row = action(db, template_id, settings)
        return service.to_read(db, row, settings)
    except ValueError as exc:
        raise _error(exc) from exc


@router.post("/{template_id}/pause", response_model=RecurringTemplateRead)
def pause_template(template_id: int, db: Session = Depends(get_db), settings: Settings = Depends(get_reporting_settings)):
    return _lifecycle(service.pause_template, template_id, db, settings)


@router.post("/{template_id}/resume", response_model=RecurringTemplateRead)
def resume_template(template_id: int, db: Session = Depends(get_db), settings: Settings = Depends(get_reporting_settings)):
    return _lifecycle(service.resume_template, template_id, db, settings)


@router.post("/{template_id}/end", response_model=RecurringTemplateRead)
def end_template(template_id: int, db: Session = Depends(get_db), settings: Settings = Depends(get_reporting_settings)):
    return _lifecycle(service.end_template, template_id, db, settings)


@router.delete("/{template_id}", status_code=204)
def delete_template(template_id: int, db: Session = Depends(get_db)) -> Response:
    try:
        service.delete_template(db, template_id)
    except ValueError as exc:
        raise _error(exc) from exc
    return Response(status_code=204)

@router.get("/{template_id}/calendar", response_model=RoutineCalendarRead)
def get_calendar(
    template_id: int,
    month: str | None = Query(None, pattern=r"^\d{4}-\d{2}-01$"),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_reporting_settings),
) -> RoutineCalendarRead:
    try:
        return read_calendar(db, template_id, dt.date.fromisoformat(month) if month else None, settings)
    except ValueError as exc:
        raise _error(exc) from exc
