import datetime as dt
from uuid import UUID

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.api.deps import utc_clock_seam
from app.core.config import Settings, get_settings
from app.core.time import get_zone
from app.db.scoped_admission import scope_key
from app.db.session import get_db
from app.models.battle_plan import TaskStatus
from app.multi_user import interactive_owner
from app.schemas.battle_plan import ProjectRead, TaskCreate, TaskListRead, TaskPatch
from app.schemas.task_type import TaskTypeRead
from app.services.battle_plan._shared import _clean_title
from app.services.battle_plan.projects import list_projects
from app.services.battle_plan.tasks import create_task, maintain_task_list, patch_task, read_task_list
from app.services.change_history import capture
from app.services.reporting import reporting_settings
from app.services.task_queries import task_select
from app.services.task_type_service import list_task_types

router = APIRouter(prefix="/dev/battle-plan")
capture_utc_now = utc_clock_seam()
flush_revision = sa.text("SET CONSTRAINTS public.battle_plan_sync_projection IMMEDIATE")


class SnapshotRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revision: int | None = Field(strict=True, ge=0, le=2**63 - 1)
    operations: list[UUID]


class CommandRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation_id: UUID
    title: str = Field(min_length=1, max_length=500)
    task_id: int | None = Field(strict=True, ge=1, le=2**31 - 1)
    expected_title: str | None

    @field_validator("title", "expected_title")
    @classmethod
    def validate_text(cls, value: str | None) -> str | None:
        if value is not None and "\x00" in value:
            raise ValueError("Task titles cannot contain a null character")
        return value

    @model_validator(mode="after")
    def validate_target(self):
        if (self.task_id is None) != (self.expected_title is None):
            raise ValueError("task_id and expected_title must both be null or both be present")
        return self


class Receipt(BaseModel):
    operation_id: UUID
    task_id: int
    revision: int


class Snapshot(BaseModel):
    revision: int
    tasks: TaskListRead | None
    projects: list[ProjectRead]
    task_types: list[TaskTypeRead]
    receipts: list[Receipt]


def advance_clock(db: Session, owner: UUID, now: dt.datetime) -> int:
    params = {"owner": owner, "now": now, "today": now.date()}
    current = db.execute(sa.text("""
        SELECT revision,
            projected_day IS DISTINCT FROM :today OR EXISTS (
                SELECT 1 FROM tasks
                WHERE account_id = :owner AND deleted_at IS NULL AND archived_at IS NULL
                    AND status <> 'completed'
                    AND deadline_at > least(projected_at, :now)
                    AND deadline_at <= greatest(projected_at, :now)
            ) AS clock_changed
        FROM battle_plan_sync_revisions WHERE account_id = :owner
    """), params).one_or_none()
    if current is not None and not current.clock_changed:
        return current.revision
    return db.execute(sa.text("""
        INSERT INTO battle_plan_sync_revisions (account_id, projected_at, projected_day)
        VALUES (:owner, :now, :today)
        ON CONFLICT (account_id) DO UPDATE
        SET revision = battle_plan_sync_revisions.revision
                + (battle_plan_sync_revisions.last_xid <> pg_current_xact_id())::int,
            last_xid = pg_current_xact_id(),
            projected_at = EXCLUDED.projected_at,
            projected_day = EXCLUDED.projected_day
        RETURNING revision
    """), params).scalar_one()


@router.post("/snapshot")
def snapshot(
    body: SnapshotRequest,
    owner: UUID = Depends(interactive_owner),
    db: Session = Depends(get_db),
    defaults: Settings = Depends(get_settings),
) -> Snapshot:
    for attempt in range(3):
        try:
            with db.begin():
                db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
                settings = reporting_settings(db, defaults)
                now = capture_utc_now().astimezone(get_zone(settings.app_timezone))
                maintain_task_list(db, "active", settings, now, commit=False)
                db.execute(flush_revision)
                revision = advance_clock(db, owner, now)
                tasks = None
                if body.revision != revision:
                    tasks = TaskListRead(
                        items=read_task_list(db, "active", settings, now),
                        timezone=settings.app_timezone,
                        server_now_iso=now.isoformat(),
                    )
                projects = [ProjectRead.model_validate(row) for row in list_projects(db)]
                task_types = [TaskTypeRead.model_validate(row) for row in list_task_types(db)]
                receipts = []
                if body.operations:
                    rows = db.execute(sa.text("""
                        SELECT operation_id, task_id, revision
                        FROM battle_plan_sync_receipts
                        WHERE account_id = :owner AND operation_id = ANY(CAST(:operations AS uuid[]))
                        ORDER BY revision, operation_id
                    """), {"owner": owner, "operations": [str(operation) for operation in body.operations]})
                    receipts = [Receipt.model_validate(row._mapping) for row in rows]
                return Snapshot(revision=revision, tasks=tasks, projects=projects, task_types=task_types, receipts=receipts)
        except DBAPIError as exc:
            if getattr(exc.orig, "pgcode", None) not in {"40001", "40P01"}:
                raise
            if attempt == 2:
                raise HTTPException(503, "Retry the Battle Plan snapshot") from exc


@router.post("/commands")
def command(
    body: CommandRequest,
    owner: UUID = Depends(interactive_owner),
    db: Session = Depends(get_db),
    defaults: Settings = Depends(get_settings),
) -> Receipt:
    intent = body.model_dump(mode="json", exclude={"operation_id"})
    params = {"owner": owner, "operation": body.operation_id}
    with db.begin():
        db.execute(sa.text("SELECT pg_advisory_xact_lock(157146, :key)"), {
            "key": scope_key(f"{owner}:{body.operation_id}"),
        })
        saved = db.execute(sa.text("""
            SELECT operation_id, task_id, revision, intent FROM battle_plan_sync_receipts
            WHERE account_id = :owner AND operation_id = :operation
        """), params).one_or_none()
        if saved is not None:
            if saved.intent != intent:
                raise HTTPException(409, "Operation ID has a different intent")
            return Receipt.model_validate(saved._mapping)

        settings = reporting_settings(db, defaults)
        capture(db, "manual")
        try:
            title = _clean_title(body.title)
            if body.task_id is None:
                task = create_task(db, TaskCreate(title=body.title), settings, commit=False)
            else:
                task = db.scalar(task_select(body.task_id, for_update=True))
                if (
                    task is None or task.deleted_at is not None or task.archived_at is not None
                    or task.parent_id is not None or task.recurring_template_id is not None
                    or task.recurrence_kind is not None or task.status == TaskStatus.completed
                    or task.title != body.expected_title
                ):
                    raise HTTPException(409, "Task is unavailable or its title changed")
                if title != task.title:
                    task = patch_task(db, task.id, TaskPatch(title=body.title), settings, commit=False)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

        db.execute(flush_revision)
        revision = db.execute(sa.text("""
            SELECT revision FROM battle_plan_sync_revisions WHERE account_id = :owner FOR UPDATE
        """), params).scalar_one()
        db.execute(sa.text("""
            INSERT INTO battle_plan_sync_receipts (account_id, operation_id, task_id, revision, intent)
            VALUES (:owner, :operation, :task, :revision, :intent)
        """).bindparams(sa.bindparam("intent", type_=JSONB)), {
            **params, "task": task.id, "revision": revision, "intent": intent,
        })
        return Receipt(operation_id=body.operation_id, task_id=task.id, revision=revision)


def install_schema(admin: sa.Engine) -> None:
    with admin.begin() as connection:
        connection.exec_driver_sql("""
            CREATE TABLE public.battle_plan_sync_revisions (
                account_id uuid PRIMARY KEY REFERENCES public.accounts(id) ON DELETE CASCADE,
                revision bigint NOT NULL DEFAULT 1,
                last_xid xid8 NOT NULL DEFAULT pg_current_xact_id(),
                projected_at timestamptz,
                projected_day date
            );
            CREATE TABLE public.battle_plan_sync_receipts (
                account_id uuid NOT NULL REFERENCES public.accounts(id) ON DELETE CASCADE,
                operation_id uuid NOT NULL,
                task_id integer NOT NULL,
                revision bigint NOT NULL,
                intent jsonb NOT NULL,
                PRIMARY KEY (account_id, operation_id)
            );
            INSERT INTO public.battle_plan_sync_revisions (account_id) SELECT id FROM public.accounts;

            CREATE FUNCTION public.advance_battle_plan_revision() RETURNS trigger
            LANGUAGE plpgsql SET search_path TO pg_catalog, public AS $$
            DECLARE
                old_owner uuid := CASE WHEN TG_OP <> 'INSERT' THEN OLD.account_id END;
                new_owner uuid := CASE WHEN TG_OP <> 'DELETE' THEN NEW.account_id END;
                owner uuid;
                fields text[];
            BEGIN
                IF TG_TABLE_NAME = 'time_blocks' THEN
                    IF TG_OP <> 'INSERT' AND OLD.lane <> 'planned' THEN old_owner := NULL; END IF;
                    IF TG_OP <> 'DELETE' AND NEW.lane <> 'planned' THEN new_owner := NULL; END IF;
                END IF;
                IF TG_OP = 'UPDATE' AND old_owner IS NOT DISTINCT FROM new_owner THEN
                    fields := CASE TG_TABLE_NAME
                        WHEN 'activity_state' THEN ARRAY['reporting_timezone']
                        WHEN 'days' THEN ARRAY['id', 'date']
                        WHEN 'time_blocks' THEN ARRAY['day_id', 'task_id', 'lane', 'start_minute', 'end_minute']
                        ELSE NULL
                    END;
                    IF fields IS NULL AND to_jsonb(OLD) = to_jsonb(NEW) THEN RETURN NULL; END IF;
                    IF fields IS NOT NULL AND NOT EXISTS (
                        SELECT FROM unnest(fields) AS field WHERE to_jsonb(OLD)->field
                            IS DISTINCT FROM to_jsonb(NEW)->field
                    ) THEN RETURN NULL; END IF;
                END IF;
                FOR owner IN SELECT DISTINCT scope FROM unnest(ARRAY[old_owner, new_owner]) AS scope
                    WHERE scope IS NOT NULL ORDER BY scope
                LOOP
                    INSERT INTO public.battle_plan_sync_revisions AS revisions (account_id)
                    SELECT id FROM public.accounts WHERE id = owner
                    ON CONFLICT (account_id) DO UPDATE
                    SET revision = revisions.revision + 1, last_xid = pg_current_xact_id()
                    WHERE revisions.last_xid <> pg_current_xact_id();
                END LOOP;
                RETURN NULL;
            END;
            $$;
        """)
        for table in ("battle_plan_sync_revisions", "battle_plan_sync_receipts"):
            connection.exec_driver_sql(f"""
                ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY;
                ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY;
                CREATE POLICY planner_owner ON public.{table}
                USING (account_id = nullif(current_setting('timebox.account_id', true), '')::uuid)
                WITH CHECK (account_id = nullif(current_setting('timebox.account_id', true), '')::uuid);
                GRANT SELECT, INSERT ON public.{table} TO planner;
            """)
        connection.exec_driver_sql("GRANT UPDATE ON public.battle_plan_sync_revisions TO planner")
        for table in (
            "tasks", "projects", "task_types", "activity_state", "days", "time_blocks",
            "recurrence_occurrences", "recurring_templates", "recurring_checklist_items",
            "recurring_preplanning_slots", "recurring_planned_block_realizations",
        ):
            connection.exec_driver_sql(f"""
                CREATE CONSTRAINT TRIGGER battle_plan_sync_projection
                AFTER INSERT OR UPDATE OR DELETE ON public.{table}
                DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
                EXECUTE FUNCTION public.advance_battle_plan_revision()
            """)
