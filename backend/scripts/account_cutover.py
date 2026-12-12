"""Rehearse ownership conversion on an isolated PostgreSQL copy at revision 049."""

from uuid import UUID

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app.db.ownership import PLANNER_TABLES
from app.models.account import Account

CONTEXT = "nullif(current_setting('timebox.account_id', true), '')::uuid"


def rehearse(engine: sa.Engine, owner: UUID, supabase_id: UUID, google_subject: str) -> None:
    with engine.begin() as connection:
        if connection.dialect.name != "postgresql" or connection.dialect.server_version_info < (15,):
            raise ValueError("PostgreSQL 15 or later required")
        connection.exec_driver_sql("SET LOCAL search_path = public, pg_catalog")
        connection.exec_driver_sql("SET LOCAL lock_timeout = '5s'")
        if connection.scalar(sa.text("SELECT version_num FROM alembic_version")) != "049_change_history":
            raise ValueError("Unexpected migration revision")
        inspector = sa.inspect(connection)
        if set(inspector.get_table_names()) != {
            *PLANNER_TABLES,
            "accounts",
            "account_invitations",
            "alembic_version",
        }:
            raise ValueError("Unexpected planner inventory")
        connection.exec_driver_sql(
            "LOCK TABLE accounts, " + ", ".join(PLANNER_TABLES) + " IN ACCESS EXCLUSIVE MODE"
        )
        identities = connection.execute(
            sa.select(Account.id, Account.supabase_id, Account.google_subject, Account.status)
        ).all()
        if not google_subject or identities != [(owner, supabase_id, google_subject, "active")]:
            raise ValueError("Expected only the explicitly verified active owner")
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
            connection.exec_driver_sql(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
            connection.exec_driver_sql(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
            connection.exec_driver_sql(
                f"CREATE POLICY planner_owner ON {table} USING (account_id = {CONTEXT}) WITH CHECK (account_id = {CONTEXT})"
            )
