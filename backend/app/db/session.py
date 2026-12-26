from __future__ import annotations

from collections.abc import Generator
from functools import lru_cache

from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi import Request
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings


def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record) -> None:
    """Make SQLite enforce the same declared FK actions as PostgreSQL."""

    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
    finally:
        cursor.close()


def ensure_sqlite_task_completion_generation(engine: Engine) -> None:
    """Add the column missed by create_all. Versioned stores use migration 057."""
    if engine.dialect.name != "sqlite":
        return
    with engine.begin() as connection:
        schema = inspect(connection)
        if schema.has_table("alembic_version") or any(
            column["name"] == "completion_generation" for column in schema.get_columns("tasks")
        ):
            return

        from app.models.battle_plan import Task

        # ADD COLUMN preserves existing Task IDs and the deleted-ID high-water mark.
        operations = Operations(MigrationContext.configure(connection))
        operations.add_column("tasks", Task.__table__.c.completion_generation)


def ensure_sqlite_task_autoincrement(engine: Engine) -> None:
    """Upgrade both create_all and Alembic SQLite stores before accepting writes."""
    if engine.dialect.name != "sqlite":
        return
    with engine.connect() as connection:
        sql = connection.exec_driver_sql
        ddl = sql("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'tasks'").scalar()
        if not ddl or "AUTOINCREMENT" in ddl.upper():
            return

        def task_foreign_keys():
            # SQLite can renumber constraints when the table is recreated.
            return {row[1:] for row in sql("PRAGMA foreign_key_list(tasks)")}

        # SQLite needs a table rebuild. DROP TABLE must not cascade to linked
        # records, and sqlite3 needs an explicit transaction for atomic DDL.
        sql("PRAGMA foreign_keys = OFF")
        try:
            sql("BEGIN IMMEDIATE")
            if sql("PRAGMA foreign_keys").scalar_one():
                raise RuntimeError("Cannot safely rebuild the SQLite tasks table")
            keys = task_foreign_keys()
            triggers = list(
                sql("SELECT sql FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'tasks'").scalars()
            )
            operations = Operations(MigrationContext.configure(connection))
            with operations.batch_alter_table(
                "tasks", recreate="always", table_kwargs={"sqlite_autoincrement": True}
            ):
                pass
            for trigger in triggers:
                sql(trigger)

            # Copying rows advances the sequence only through the last live ID.
            # A permanently deleted Task can still have history or a proposal.
            tables = set(inspect(connection).get_table_names())
            last_id = 0
            if "change_history_tasks" in tables:
                last_id = sql("SELECT max(task_id) FROM change_history_tasks").scalar() or 0
            if "assistant_task_proposals" in tables:
                reviewed = sql(
                    "SELECT max(CAST(task.key AS INTEGER)) FROM assistant_task_proposals AS p, "
                    "json_each(p.guards, '$.tasks') AS task"
                ).scalar()
                last_id = max(last_id, reviewed or 0)
            sql("UPDATE sqlite_sequence SET seq = max(seq, ?) WHERE name = 'tasks'", (last_id,))
            broken_link = sql(
                """SELECT 1 FROM pragma_foreign_key_check WHERE "table" = 'tasks' OR parent = 'tasks'"""
            ).first()
            if task_foreign_keys() != keys or broken_link:
                raise RuntimeError("Foreign key violation during SQLite tasks upgrade")
            connection.commit()
        finally:
            connection.rollback()
            sql("PRAGMA foreign_keys = ON")


def repair_sqlite_actual_record_operation_references(engine: Engine) -> None:
    """Repair operation references created before SQLite FK enforcement was enabled."""

    if engine.dialect.name != "sqlite":
        return
    with engine.begin() as connection:
        tables = set(inspect(connection).get_table_names())
        if not {"actual_block_record_operations", "time_blocks"}.issubset(tables):
            return
        connection.execute(
            text(
                """
                UPDATE actual_block_record_operations
                SET actual_block_id = NULL
                WHERE actual_block_id IS NOT NULL
                  AND (
                    invalidated_at IS NOT NULL
                    OR undone_at IS NOT NULL
                    OR NOT EXISTS (
                      SELECT 1 FROM time_blocks
                      WHERE time_blocks.id = actual_block_record_operations.actual_block_id
                        AND time_blocks.lane = 'actual'
                    )
                  )
                """
            )
        )
        connection.execute(
            text(
                """
                UPDATE actual_block_record_operations
                SET planned_block_id = NULL
                WHERE planned_block_id IS NOT NULL
                  AND NOT EXISTS (
                    SELECT 1 FROM time_blocks
                    WHERE time_blocks.id = actual_block_record_operations.planned_block_id
                      AND time_blocks.lane = 'planned'
                  )
                """
            )
        )


@lru_cache
def get_engine():
    settings = get_settings()
    return _create_engine(settings.database_url)


def _create_engine(url: str) -> Engine:
    if url.startswith("sqlite"):
        engine_options = {"connect_args": {"check_same_thread": False}}
        # In-memory SQLite databases need one shared connection so every test
        # session sees the same schema. File-backed databases must instead use
        # SQLite's regular pool: sharing one connection across FastAPI worker
        # threads can corrupt concurrent reminder and page-load requests.
        if ":memory:" in url or url.rstrip("/") == "sqlite:":
            engine_options["poolclass"] = StaticPool
        engine = create_engine(url, **engine_options)
        event.listen(engine, "connect", _enable_sqlite_foreign_keys)
        return engine
    return create_engine(url, pool_pre_ping=True, hide_parameters=True)


@lru_cache
def _session_factory():
    return sessionmaker(autocommit=False, autoflush=False, bind=get_engine())


def request_admission(request: Request, engine: Engine):
    from app.db.activity_admission import admission

    path = request.url.path
    # Keep the review recheck and commit together, including new references
    # that a row lock on the existing Time Goals alone could not protect.
    reviewed_type_write = path.startswith("/task-types/") and (
        request.method == "DELETE" or (request.method == "POST" and path.endswith("/merge"))
    )
    return admission(engine, exclusive=path.startswith("/google-calendar") or reviewed_type_write)


def get_db(request: Request) -> Generator[Session, None, None]:
    with request_admission(request, get_engine()) as connection, Session(bind=connection, autoflush=False) as db:
        yield db


@event.listens_for(Session, "before_flush")
def _resolve_merged_task_type_references(db, _flush_context, _instances):
    from app.models.battle_plan import RecurringTemplate, Task
    from app.models.time_block import TimeBlock
    from app.models.time_goal import TimeGoal
    from app.services.task_type_service import get_task_type
    for row in db.new | db.dirty:
        if isinstance(row, (Task, RecurringTemplate, TimeBlock, TimeGoal)) and row.task_type_id is not None:
            target = get_task_type(db, row.task_type_id)
            if target is None:
                raise ValueError("Task type not found")
            if target.id != row.task_type_id:
                row.task_type_id = target.id
                row.task_type = target
