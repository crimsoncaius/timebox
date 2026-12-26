import asyncio
import datetime as dt
import hashlib
import json
from collections import OrderedDict
from contextlib import asynccontextmanager, suppress
from threading import Lock
from typing import NamedTuple
from uuid import UUID, uuid4

import psycopg2
import sqlalchemy as sa
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.api.deps import utc_clock_seam
from app.core.config import Settings, get_settings
from app.core.time import get_zone
from app.db.scoped_admission import scope_key
from app.db.session import get_db, get_engine
from app.models.battle_plan import TaskStatus
from app.multi_user import interactive_identity, interactive_owner
from app.schemas.battle_plan import ProjectRead, TaskCreate, TaskListRead, TaskPatch, TaskRead
from app.schemas.day import DayRead
from app.schemas.task_type import TaskTypeRead
from app.services import day_service, planner_sync
from app.services.accounts import AccessDenied, GoogleIdentity, active_owner, planner_session
from app.services.battle_plan._shared import _clean_title
from app.services.battle_plan.projects import list_projects
from app.services.battle_plan.tasks import create_task, maintain_task_list, patch_task, read_task_list
from app.services.change_history import capture
from app.services.reporting import reporting_settings
from app.services.task_queries import task_select
from app.services.task_type_service import block_counts_by_task_type, list_task_types


# One LISTEN connection per worker. No transaction or pool slot per waiting client.
async def listen(app: FastAPI):
    while True:
        try:
            url = get_engine().url.set(drivername="postgresql").render_as_string(hide_password=False)
            connection = await run_in_threadpool(psycopg2.connect, url, connect_timeout=5)
            try:
                connection.autocommit = True
                with connection.cursor() as cursor:
                    await run_in_threadpool(cursor.execute, "LISTEN timebox_battle_plan")
                ready = asyncio.Event()
                loop = asyncio.get_running_loop()
                fd = connection.fileno()
                loop.add_reader(fd, ready.set)
                try:
                    while True:
                        await ready.wait()
                        ready.clear()
                        connection.poll()
                        while connection.notifies:
                            owner = connection.notifies.pop().payload
                            for event in app.state.battle_waiters.get(owner, ()):
                                event.set()
                finally:
                    loop.remove_reader(fd)
            finally:
                connection.close()
        except (psycopg2.Error, OSError):
            await asyncio.sleep(2)


@asynccontextmanager
async def notifications(app: FastAPI):
    app.state.battle_waiters = {}
    app.state.planner_bases = PlannerBases()
    worker = asyncio.create_task(listen(app))
    try:
        yield
    finally:
        worker.cancel()
        with suppress(asyncio.CancelledError):
            await worker


router = APIRouter(prefix="/battle-plan", lifespan=notifications)


def current_revision(owner: UUID):
    with planner_session(get_engine(), owner) as db:
        return db.scalar(
            sa.text("SELECT revision FROM battle_plan_sync_revisions WHERE account_id=:owner"),
            {"owner": owner},
        )


@router.get("/changes")
async def changes(request: Request, revision: int, owner: UUID = Depends(interactive_owner)) -> bool:
    waiters = request.app.state.battle_waiters
    event = asyncio.Event()
    group = waiters.setdefault(str(owner), set())
    group.add(event)
    try:
        # Register before probing so a commit between the probe and wait wakes us.
        if await run_in_threadpool(current_revision, owner) != revision:
            return True
        with suppress(asyncio.TimeoutError):
            await asyncio.wait_for(event.wait(), 12)
        return event.is_set()
    finally:
        group.remove(event)
        if not group:
            del waiters[str(owner)]


capture_utc_now = utc_clock_seam()
flush_revision = sa.text("SET CONSTRAINTS public.battle_plan_sync_projection IMMEDIATE")


class SnapshotRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revision: int | None = Field(strict=True, ge=0, le=2**63 - 1)
    window: bool = False
    operations: list[UUID] = Field(max_length=4096)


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
    result: dict | None = None
    operation_id: UUID
    task_id: int
    revision: int


class PlannerTaskType(TaskTypeRead):
    usage_count: int


class Snapshot(BaseModel):
    days: list[DayRead] = []
    recurring: dict[str, list[TaskRead]] = {}
    online_blocks: list[int] = []
    revision: int
    writes_enabled: bool
    tasks: TaskListRead | None
    projects: list[ProjectRead]
    task_types: list[PlannerTaskType]
    receipts: list[Receipt]


class Delta(BaseModel):
    base: str
    revision: int
    task_ids: list[int]
    day_clocks: dict[str, str]


class WindowSnapshot(Snapshot):
    token: str
    delta: Delta | None = None


def task_manifest(db: Session, ids: list[int] | None = None) -> dict[int, bytes | None] | None:
    """Ordered inputs to _to_read for ordinary Tasks, within the snapshot's RLS scope.

    Version and updated_at alone miss bulk SQL and related writes. Hash the stored
    parent, its ordered children, Project, Task Type and planned dates. Always load
    clock-sensitive and recurring groups together for the domain visibility rules.
    """
    statement = sa.text("""
        WITH children AS MATERIALIZED (
            SELECT parent_id, string_agg(sha256(record_send(c)), ''::bytea ORDER BY c.id) AS digest
            FROM tasks c WHERE parent_id IS NOT NULL AND deleted_at IS NULL
                AND (:all_rows OR parent_id = ANY(CAST(:ids AS int[]))) GROUP BY parent_id
        ), planned AS MATERIALIZED (
            SELECT b.task_id, array_agg(DISTINCT d.date ORDER BY d.date) AS dates
            FROM time_blocks b JOIN days d ON d.id = b.day_id
            WHERE b.lane = 'planned' AND b.task_id IS NOT NULL
                AND (:all_rows OR b.task_id = ANY(CAST(:ids AS int[]))) GROUP BY b.task_id
        )
        SELECT t.id, CASE WHEN t.recurring_template_id IS NULL AND t.recurrence_kind IS NULL
            AND t.deadline_at IS NULL AND t.deadline_date IS NULL AND o.id IS NULL
            THEN sha256(record_send(ROW(t, children.digest, p, ty, planned.dates))) END
        FROM tasks t
        LEFT JOIN children ON children.parent_id = t.id
        LEFT JOIN planned ON planned.task_id = t.id
        LEFT JOIN projects p ON p.id = t.project_id
        LEFT JOIN task_types ty ON ty.id = t.task_type_id
        LEFT JOIN recurrence_occurrences o ON o.task_id = t.id
        WHERE t.parent_id IS NULL AND t.archived_at IS NULL AND t.deleted_at IS NULL
        AND (:all_rows OR t.id = ANY(CAST(:ids AS int[])))
        ORDER BY t.position, t.id LIMIT 20001
    """)
    rows = db.execute(statement, {"all_rows": ids is None, "ids": ids or []}).all()
    if len(rows) > 20_000:
        return None
    return {key: bytes(digest) if digest is not None else None for key, digest in rows}


class PlannerBase(NamedTuple):
    tasks: dict[int, bytes]
    days: dict[str, bytes]
    manifest: dict[int, bytes | None]


def changed_manifest(db: Session, owner: UUID, previous: PlannerBase, revision: int, gap: int):
    # Reading the optional column through the row's JSON representation also
    # works against a pre-upgrade schema. Gaps never imply unchanged data.
    if gap <= 32:
        hints = db.scalar(sa.text("""
            SELECT to_jsonb(r)->'recent_tasks' FROM battle_plan_sync_revisions r
            WHERE account_id = :owner
        """), {"owner": owner})
        if hints and hints[0] == revision and len(hints) > gap:
            ids = set(hints[1:gap + 1]) - {0}
            if not ids:
                return previous.manifest
            if ids <= previous.manifest.keys():
                changed = task_manifest(db, sorted(ids))
                if changed is not None and changed.keys() == ids:
                    # Updates preserve ordinal position. Dynamic rows (None)
                    # still use the normal recurrence and deadline projection.
                    return previous.manifest | changed
    return task_manifest(db)


class PlannerBases:
    """Optional per-worker transfer optimization. Never cache planner content."""

    def __init__(self):
        self.lock = Lock()
        self.bases = OrderedDict()
        self.rows = 0

    def lookup(self, owner: UUID, revision: int, base: str) -> PlannerBase | None:
        with self.lock:
            return self.bases.get((owner, revision, base))

    def encode(
        self, owner: UUID, revision: int | None, base: str | None, view: Snapshot,
        manifest: dict[int, bytes | None] | None, prior: PlannerBase | None,
    ) -> Snapshot:
        tasks = view.tasks
        if tasks is None or manifest is None:
            return view
        # Recurring visibility can hide rows. Keep only visible representatives.
        dynamic = {row.id: hashlib.sha256(row.model_dump_json().encode()).digest()
                   for row in tasks.items if manifest[row.id] is None}
        rows = {key: digest or dynamic[key] for key, digest in manifest.items()
                if digest is not None or key in dynamic}
        dates = {}
        for day in view.days:
            key = str(day.date)
            digest = hashlib.sha256(day.model_dump_json(exclude={"meta": {"server_now_iso"}}).encode())
            for occurrence in view.recurring[key]:
                digest.update(occurrence.model_dump_json().encode())
            dates[key] = digest.digest()

        token = uuid4().hex
        with self.lock:
            self.bases[owner, view.revision, token] = PlannerBase(rows, dates, manifest)
            self.rows += len(manifest)
            while self.rows > 100_000 or len(self.bases) > 256:
                _, evicted = self.bases.popitem(last=False)
                self.rows -= len(evicted.manifest)

        result = WindowSnapshot(**vars(view), token=token)
        if not prior or not base or revision is None or revision >= view.revision:
            return result
        old_rows, old_dates = prior.tasks, prior.days
        changed = [row for row in tasks.items if rows[row.id] != old_rows.get(row.id)]
        if len(changed) == len(rows) and changed:
            return result
        result.delta = Delta(
            base=base, revision=revision, task_ids=list(rows),
            day_clocks={str(day.date): day.meta.server_now_iso for day in view.days},
        )
        result.tasks = tasks.model_copy(update={"items": changed})
        result.days = [day for day in view.days if dates[str(day.date)] != old_dates.get(str(day.date))]
        result.recurring = {str(day.date): view.recurring[str(day.date)] for day in result.days}
        return result


def advance_clock(db: Session, owner: UUID, now: dt.datetime) -> int:
    params = {"owner": owner, "now": now, "today": now.date()}
    current = db.execute(
        sa.text("""
        SELECT revision,
            projected_day IS DISTINCT FROM :today OR EXISTS (
                SELECT 1 FROM tasks
                WHERE account_id = :owner AND deleted_at IS NULL AND archived_at IS NULL
                    AND status <> 'completed'
                    AND deadline_at > least(projected_at, :now)
                    AND deadline_at <= greatest(projected_at, :now)
            ) AS clock_changed
        FROM battle_plan_sync_revisions WHERE account_id = :owner
    """),
        params,
    ).one_or_none()
    if current is not None and not current.clock_changed:
        return current.revision
    return db.execute(
        sa.text("""
        INSERT INTO battle_plan_sync_revisions (account_id, projected_at, projected_day)
        VALUES (:owner, :now, :today)
        ON CONFLICT (account_id) DO UPDATE
        SET revision = battle_plan_sync_revisions.revision
                + (battle_plan_sync_revisions.last_xid <> pg_current_xact_id())::int,
            last_xid = pg_current_xact_id(),
            projected_at = EXCLUDED.projected_at,
            projected_day = EXCLUDED.projected_day
        RETURNING revision
    """),
        params,
    ).scalar_one()


@router.post("/snapshot")
def snapshot(
    body: SnapshotRequest,
    request: Request,
    incremental: bool = False,
    base: str | None = None,
    identity: GoogleIdentity = Depends(interactive_identity),
    owner: UUID = Depends(interactive_owner),
    db: Session = Depends(get_db),
    defaults: Settings = Depends(get_settings),
) -> WindowSnapshot | Snapshot:
    for attempt in range(3):
        try:
            with db.begin():
                db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
                if active_owner(db, identity) != owner:
                    raise AccessDenied
                settings = reporting_settings(db, defaults)
                now = capture_utc_now().astimezone(get_zone(settings.app_timezone))
                maintain_task_list(db, "active", settings, now, commit=False)
                db.execute(flush_revision)
                revision = advance_clock(db, owner, now)
                tasks = None
                manifest = prior = active_ids = None
                recurring = {}
                if body.revision != revision:
                    if body.window:
                        recurring = {str(now.date() + dt.timedelta(days=i)): [] for i in range(-1, 7)}
                    if incremental and body.window:
                        if base and body.revision is not None and body.revision < revision:
                            prior = request.app.state.planner_bases.lookup(owner, body.revision, base)
                        if prior is None:
                            manifest = task_manifest(db)
                        else:
                            manifest = changed_manifest(db, owner, prior, revision, revision - body.revision)
                            if manifest is not None:
                                active_ids = [key for key, digest in manifest.items()
                                              if digest is None or digest != prior.tasks.get(key)]
                    tasks = TaskListRead(
                        items=read_task_list(
                            db, "active", settings, now, planning_window=recurring, active_ids=active_ids,
                        ),
                        timezone=settings.app_timezone,
                        server_now_iso=now.isoformat(),
                    )
                projects = [ProjectRead.model_validate(row) for row in list_projects(db)]
                counts = block_counts_by_task_type(db)
                task_types = [
                    PlannerTaskType(
                        id=row.id, name=row.name, created_at=row.created_at, updated_at=row.updated_at,
                        usage_count=counts.get(row.id, 0),
                    )
                    for row in list_task_types(db)
                ]
                receipts = []
                if body.operations:
                    rows = db.execute(
                        sa.text("""
                        SELECT operation_id, task_id, revision, intent->'result' AS result
                        FROM battle_plan_sync_receipts
                        WHERE account_id = :owner AND operation_id = ANY(CAST(:operations AS uuid[]))
                        ORDER BY revision, operation_id
                    """),
                        {"owner": owner, "operations": [str(operation) for operation in body.operations]},
                    )
                    receipts = [Receipt.model_validate(row._mapping) for row in rows]
                days, online = day_service.planner_window(
                    db, [dt.date.fromisoformat(key) for key in recurring], settings
                )
                view = Snapshot(
                    days=days,
                    recurring=recurring,
                    online_blocks=online,
                    revision=revision,
                    tasks=tasks,
                    projects=projects,
                    task_types=task_types,
                    receipts=receipts,
                    writes_enabled=request.app.state.battle_plan_writes,
                )
            # Keep the exact basis used to select rows even if the cache evicts it mid-read.
            if incremental and body.window:
                return request.app.state.planner_bases.encode(owner, body.revision, base, view, manifest, prior)
            return view
        except DBAPIError as exc:
            if getattr(exc.orig, "pgcode", None) not in {"40001", "40P01"}:
                raise
            if attempt == 2:
                raise HTTPException(503, "Retry the task snapshot") from exc


@router.post("/commands")
def command(
    body: CommandRequest | planner_sync.Action,
    identity: GoogleIdentity = Depends(interactive_identity),
    owner: UUID = Depends(interactive_owner),
    db: Session = Depends(get_db),
    defaults: Settings = Depends(get_settings),
) -> Receipt:
    # Keep replay protection for the account lifetime without retaining old titles.
    payload = body.model_dump_json(exclude={"operation_id"})
    if isinstance(body, planner_sync.Action):
        payload = json.dumps(json.loads(payload), sort_keys=True)
        if "\\u0000" in payload:
            raise HTTPException(422, "Invalid planner text")
    intent = {"sha256": hashlib.sha256(payload.encode()).hexdigest()}
    params = {"owner": owner, "operation": body.operation_id}
    with db.begin():
        # Check revocation under the planner transaction's account share lock.
        if active_owner(db, identity) != owner:
            raise AccessDenied
        db.execute(
            sa.text("SELECT pg_advisory_xact_lock(157146, :key)"),
            {
                "key": scope_key(f"{owner}:{body.operation_id}"),
            },
        )
        saved = db.execute(
            sa.text("""
            SELECT operation_id, task_id, revision, intent FROM battle_plan_sync_receipts
            WHERE account_id = :owner AND operation_id = :operation
        """),
            params,
        ).one_or_none()
        if saved is not None:
            if saved.intent.get("sha256") != intent["sha256"]:
                raise HTTPException(409, "Operation ID has a different intent")
            return Receipt.model_validate(dict(saved._mapping, result=saved.intent.get("result")))

        settings = reporting_settings(db, defaults)
        capture(db, "manual")
        try:
            if isinstance(body, planner_sync.Action):
                entity_id, result = planner_sync.apply(db, body, settings, capture_utc_now(), owner)
                intent["result"] = result
            else:
                title = _clean_title(body.title)
                if body.task_id is None:
                    task = create_task(db, TaskCreate(title=body.title), settings, commit=False)
                    intent["result"] = planner_sync.assigned([task], "position", "task_type_id")
                else:
                    task = db.scalar(task_select(body.task_id, for_update=True))
                    if (
                        task is None
                        or task.deleted_at is not None
                        or task.archived_at is not None
                        or task.parent_id is not None
                        or task.recurring_template_id is not None
                        or task.recurrence_kind is not None
                        or task.status == TaskStatus.completed
                        or task.title != body.expected_title
                    ):
                        raise HTTPException(409, "Task is unavailable or its title changed")
                    if title != task.title:
                        task = patch_task(db, task.id, TaskPatch(title=body.title), settings, commit=False)
                entity_id = task.id
        except sa.exc.IntegrityError as exc:
            if (getattr(exc.orig, "sqlstate", None) or getattr(exc.orig, "pgcode", None)) == "23505":
                raise HTTPException(409, "A conflicting record already exists.") from exc
            raise
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

        db.execute(flush_revision)
        revision = db.execute(
            sa.text("""
            SELECT revision FROM battle_plan_sync_revisions WHERE account_id = :owner FOR UPDATE
        """),
            params,
        ).scalar_one()
        db.execute(
            sa.text("""
            INSERT INTO battle_plan_sync_receipts (account_id, operation_id, task_id, revision, intent)
            VALUES (:owner, :operation, :task, :revision, :intent)
        """).bindparams(sa.bindparam("intent", type_=JSONB)),
            {
                **params,
                "task": entity_id,
                "revision": revision,
                "intent": intent,
            },
        )
        return Receipt(
            operation_id=body.operation_id, task_id=entity_id, revision=revision, result=intent.get("result")
        )
