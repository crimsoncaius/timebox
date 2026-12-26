"""Convert an isolated PostgreSQL copy after verifying the existing owner."""

import datetime as dt
import hashlib
import os
from getpass import getpass
from uuid import UUID
from zoneinfo import ZoneInfo

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.time import utc_now
from app.db.ownership import PLANNER_TABLES
from app.models.account import Account
from app.services.account_controls import require_recent
from app.services.reporting import reporting_settings
from app.services.supabase_auth import authenticate_google
from app.services.trends import report

CONTEXT = "nullif(current_setting('timebox.account_id', true), '')::uuid"
CONTROL_TABLES = (
    "accounts",
    "push_bindings",
    "account_invitations",
    "account_security_events",
    "mcp_clients",
    "mcp_requests",
    "mcp_grants",
)


def grant_runtime(connection: sa.Connection) -> None:
    connection.exec_driver_sql("GRANT SELECT ON alembic_version TO planner")
    connection.exec_driver_sql(
        "GRANT SELECT, INSERT, UPDATE(email, status, last_sign_in_at, interactive_revoked_at, revoked_at, deletion_requested_at) ON accounts TO planner"
    )
    connection.exec_driver_sql("GRANT INSERT ON account_security_events TO planner")
    connection.exec_driver_sql("GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO planner")
    connection.exec_driver_sql(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON push_bindings, account_invitations, mcp_clients, mcp_requests, mcp_grants, "
        + ", ".join(PLANNER_TABLES)
        + " TO planner"
    )


def snapshot(connection: sa.Connection, now: dt.datetime, *, legacy_049: bool = False):
    if not legacy_049:
        return _snapshot(connection, now, legacy_049=False)

    # Only the restore rehearsal reads a 049 dump. Present the defaults added
    # since then to both the row digests and the current Trends ORM.
    # Roll back the temporary views before the connection is reused.
    savepoint = connection.begin_nested()
    try:
        connection.exec_driver_sql(
            "CREATE TEMP VIEW activity_state AS SELECT *, NULL::json AS type_preferences, "
            "NULL::json AS workouts FROM public.activity_state"
        )
        for table in ("tasks", "recurring_templates", "time_blocks"):
            generation = ", 0 AS completion_generation" if table == "tasks" else ""
            connection.exec_driver_sql(
                f"CREATE TEMP VIEW {table} AS SELECT *, NULL::text AS inference_token{generation} FROM public.{table}"
            )
        return _snapshot(connection, now, legacy_049=True)
    finally:
        savepoint.rollback()


def _snapshot(connection: sa.Connection, now: dt.datetime, *, legacy_049: bool):
    inventory = {}
    for table in PLANNER_TABLES:
        digest = hashlib.sha256()
        if legacy_049 and table in {"assistant_ambient_turns", "assistant_commands", "assistant_notifications", "assistant_preferences", "assistant_devices"}:
            # New Assistant tables must be empty immediately after migration.
            assert not sa.inspect(connection).has_table(table)
            inventory[table] = 0, digest.digest()
            continue
        rows = connection.exec_driver_sql(
            f"SELECT sha256(convert_to((to_jsonb(record) - 'account_id')::text, 'UTF8')) "
            f"FROM {table} AS record ORDER BY 1"
        )
        count = 0
        for row in rows:
            digest.update(row[0])
            count += 1
        inventory[table] = count, digest.digest()
    with Session(connection) as db:
        zone = reporting_settings(db, get_settings()).app_timezone
        today = now.astimezone(ZoneInfo(zone)).date()
        trends = report(db, today - dt.timedelta(days=30), today, zone, now)
    return inventory, trends


def rehearse(
    engine: sa.Engine,
    owner: UUID,
    supabase_id: UUID,
    google_subject: str,
    *,
    verified_email: str | None = None,
) -> None:
    with engine.begin() as connection:
        if connection.dialect.name != "postgresql" or connection.dialect.server_version_info < (15,):
            raise ValueError("PostgreSQL 15 or later required")
        connection.exec_driver_sql("SET LOCAL search_path = public, pg_catalog")
        connection.exec_driver_sql("SET LOCAL lock_timeout = '5s'")
        connection.exec_driver_sql("SET LOCAL TIME ZONE 'UTC'")
        if connection.scalars(sa.text("SELECT version_num FROM alembic_version")).all() != ["061_assistant_series"]:
            raise ValueError("Unexpected migration revision")
        inspector = sa.inspect(connection)
        if set(inspector.get_table_names()) != {
            *PLANNER_TABLES,
            *CONTROL_TABLES,
            "alembic_version",
        }:
            raise ValueError("Unexpected planner inventory")
        connection.exec_driver_sql(
            "LOCK TABLE " + ", ".join((*CONTROL_TABLES, *PLANNER_TABLES)) + " IN ACCESS EXCLUSIVE MODE"
        )
        if verified_email is not None:
            for table in CONTROL_TABLES:
                if connection.exec_driver_sql(f"SELECT EXISTS(SELECT FROM {table})").scalar_one():
                    raise ValueError("Expected a pristine account store")
            if not connection.exec_driver_sql(
                "SELECT enabled AND reporting_timezone IS NOT NULL FROM activity_state WHERE id=1"
            ).scalar_one_or_none():
                raise ValueError("Verify the legacy Activity cutover and reporting zone first")
            connection.execute(
                sa.insert(Account).values(
                    id=owner,
                    supabase_id=supabase_id,
                    google_subject=google_subject,
                    email=verified_email,
                    created_at=utc_now(),
                )
            )
            grant_runtime(connection)
        identities = connection.execute(
            sa.select(Account.id, Account.supabase_id, Account.google_subject, Account.status)
        ).all()
        if not google_subject or identities != [(owner, supabase_id, google_subject, "active")]:
            raise ValueError("Expected only the explicitly verified active owner")
        connection.exec_driver_sql("""
            UPDATE google_calendar_connection SET credentials = NULL,
                data = (data::jsonb - 'oauth' - 'moves_enabled')::json
        """)
        now = utc_now()
        before = snapshot(connection, now)
        connection.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS btree_gist")
        operations = Operations(MigrationContext.configure(connection))
        references = inspector.get_multi_foreign_keys(filter_names=PLANNER_TABLES)
        for (_, table), keys in references.items():
            for key in keys:
                operations.drop_constraint(key["name"], table, type_="foreignkey")

        operations.drop_constraint("ex_time_blocks_actual_no_overlap", "time_blocks")
        for table in PLANNER_TABLES:
            operations.add_column(
                table,
                sa.Column(
                    "account_id",
                    sa.Uuid(),
                    nullable=False,
                    server_default=sa.text(f"'{UUID(str(owner))}'::uuid"),
                ),
            )
            operations.alter_column(table, "account_id", server_default=sa.text(CONTEXT))
            operations.create_foreign_key(f"fk_{table}_account", table, "accounts", ["account_id"], ["id"])
            primary = inspector.get_pk_constraint(table)
            operations.drop_constraint(primary["name"], table, type_="primary")
            operations.create_primary_key(
                primary["name"], table, ["account_id", *primary["constrained_columns"]]
            )
            for unique in inspector.get_unique_constraints(table):
                operations.drop_constraint(unique["name"], table, type_="unique")
                operations.create_unique_constraint(
                    unique["name"], table, ["account_id", *unique["column_names"]]
                )
            for index in inspector.get_indexes(table):
                if index["unique"] and not index.get("duplicates_constraint"):
                    operations.drop_index(index["name"], table_name=table)
                    operations.create_index(
                        index["name"],
                        table,
                        ["account_id", *index["column_names"]],
                        unique=True,
                        **index["dialect_options"],
                    )

        connection.exec_driver_sql("""
            ALTER TABLE time_blocks ADD CONSTRAINT ex_time_blocks_actual_no_overlap
            EXCLUDE USING gist (account_id WITH =, tstzrange(start_at, coalesce(end_at, 'infinity'), '[)') WITH &&)
            WHERE (lane = 'actual' AND start_at IS NOT NULL)
        """)
        quote = connection.dialect.identifier_preparer.quote
        for (_, table), keys in references.items():
            for key in keys:
                (column,) = key["constrained_columns"]
                (target,) = key["referred_columns"]
                action = key["options"].get("ondelete", "NO ACTION")
                if action == "SET NULL":
                    action += f" ({quote(column)})"
                connection.exec_driver_sql(
                    f"ALTER TABLE {quote(table)} ADD CONSTRAINT {quote(key['name'])} "
                    f"FOREIGN KEY (account_id, {quote(column)}) REFERENCES {quote(key['referred_table'])} "
                    f"(account_id, {quote(target)}) ON DELETE {action}"
                )
        for table in PLANNER_TABLES:
            if connection.scalar(
                sa.text(f"SELECT EXISTS(SELECT FROM {table} WHERE account_id IS DISTINCT FROM :owner)"),
                {"owner": owner},
            ):
                raise ValueError("Incorrect ownership assignment")
        if snapshot(connection, now) != before:
            raise ValueError("Planner content or reporting discrepancy")
        for table in PLANNER_TABLES:
            connection.exec_driver_sql(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
            connection.exec_driver_sql(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
            connection.exec_driver_sql(
                f"CREATE POLICY planner_owner ON {table} USING (account_id = {CONTEXT}) WITH CHECK (account_id = {CONTEXT})"
            )


def main():
    settings = get_settings()
    engine = sa.create_engine(os.environ["TIMEBOX_CLONE_URL"], hide_parameters=True)
    if not engine.url.database or not engine.url.database.startswith("timebox_clone_"):
        raise ValueError("Only a restored timebox_clone_* database may be converted")
    owner = UUID(os.environ["TIMEBOX_ADMIN_ACCOUNT_ID"])
    provider = UUID(os.environ["TIMEBOX_OWNER_SUPABASE_ID"])
    subject = os.environ["TIMEBOX_OWNER_GOOGLE_SUBJECT"]
    identity = authenticate_google(
        getpass("Fresh Google session access token: "),
        url=settings.supabase_url,
        publishable_key=settings.supabase_publishable_key,
    )
    require_recent(identity)
    if (identity.supabase_id, identity.subject) != (provider, subject) or not owner.int:
        raise ValueError("Owner identity mismatch")
    rehearse(engine, owner, provider, subject, verified_email=identity.email)
    print(
        "Verified owner, planner rows, relationships, reporting zone and 31-day trends. Reconnect integrations."
    )


if __name__ == "__main__":
    main()
