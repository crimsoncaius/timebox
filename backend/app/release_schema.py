"""Coordinate the private Railway migration job and the account API."""

import argparse
import time
from pathlib import Path

from alembic.config import Config
from sqlalchemy import Engine, create_engine, text

from alembic import command
from app.core.config import get_settings
from app.readiness import expected_alembic_head, readiness_details


def wait_for_schema(engine: Engine, timeout: float = 240) -> None:
    """The API has read access to the version table. Never run DDL here."""
    deadline = time.monotonic() + timeout
    while True:
        details, status = readiness_details(engine)
        if status == 200:
            return
        if time.monotonic() >= deadline:
            raise RuntimeError(f"Database not ready for this release: {details['alembic']}")
        time.sleep(3)


def migrate(engine: Engine) -> None:
    """Run one forward-only upgrade on the converted account database."""
    if engine.dialect.name != "postgresql":
        raise RuntimeError("Production migrations require PostgreSQL")
    head = expected_alembic_head()
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    with engine.begin() as connection:
        connection.exec_driver_sql("SET LOCAL lock_timeout = '5s'")
        connection.exec_driver_sql("SET LOCAL statement_timeout = '120s'")
        # A backfill requiring access to other accounts must fail instead of silently
        # operating on an empty result under forced row security.
        connection.exec_driver_sql("SET LOCAL row_security = off")
        if not connection.scalar(
            text("""
            SELECT session_user = current_user AND current_user = 'timebox_migrator'
               AND NOT (rolsuper OR rolbypassrls OR rolcreatedb OR rolcreaterole)
               AND to_regclass('public.accounts') IS NOT NULL
               AND (SELECT relowner = pg_roles.oid FROM pg_class
                    WHERE oid = 'public.alembic_version'::regclass)
               AND NOT EXISTS (SELECT 1 FROM pg_auth_members WHERE member = pg_roles.oid)
               AND NOT pg_has_role('planner', current_user, 'MEMBER')
            FROM pg_roles WHERE rolname = current_user
        """)
        ):
            raise RuntimeError("Expected the dedicated account migration role")
        connection.exec_driver_sql("SELECT pg_advisory_xact_lock(hashtext('timebox.alembic'))")
        version = text("SELECT version_num FROM public.alembic_version")
        current = connection.execute(version).scalar_one()
        if current != head:
            config.attributes["connection"] = connection
            command.upgrade(config, head)
        if connection.execute(version).scalar_one() != head:
            raise RuntimeError("Migration did not reach the expected revision")
    print(f"Account schema verified at {head} (previously {current})", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("wait", "upgrade"))
    action = parser.parse_args().action
    engine = create_engine(get_settings().database_url, connect_args={"connect_timeout": 5})
    if action == "upgrade":
        migrate(engine)
    else:
        wait_for_schema(engine)
