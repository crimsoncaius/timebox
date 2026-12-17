"""Install once on a converted account database, under the migration role."""

import argparse
import os

import sqlalchemy as sa

from app.db.ownership import PLANNER_TABLES, SYNC_SOURCES, sync_installed


def install_schema(admin: sa.Engine) -> None:
    with admin.begin() as connection:
        connection.exec_driver_sql("SET LOCAL lock_timeout = '5s'")
        if not all(
            connection.scalar(
                sa.text("""
            SELECT relforcerowsecurity FROM pg_class WHERE oid = to_regclass(:name)
        """),
                {"name": "public." + table},
            )
            for table in PLANNER_TABLES
        ):
            raise ValueError("Convert the account database and verify row security first")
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

        """)
        install_projection(connection)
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
        for table in SYNC_SOURCES:
            add_trigger(connection, table)


def install_projection(connection):
    # Optional optimization. Existing account databases can continue serving
    # full manifests until the migration role installs the new trigger body.
    connection.exec_driver_sql("""
        ALTER TABLE public.battle_plan_sync_revisions
        ADD COLUMN IF NOT EXISTS recent_tasks bigint[]
    """)
    connection.exec_driver_sql("""
            CREATE OR REPLACE FUNCTION public.advance_battle_plan_revision() RETURNS trigger
            LANGUAGE plpgsql SET search_path TO pg_catalog, public AS $$
            DECLARE
                old_owner uuid := CASE WHEN TG_OP <> 'INSERT' THEN OLD.account_id END;
                new_owner uuid := CASE WHEN TG_OP <> 'DELETE' THEN NEW.account_id END;
                owner uuid;
                fields text[];
                touched bigint;
            BEGIN
                IF TG_TABLE_NAME = 'time_blocks' THEN
                    IF TG_OP <> 'INSERT' AND OLD.lane <> 'planned' THEN old_owner := NULL; END IF;
                    IF TG_OP <> 'DELETE' AND NEW.lane <> 'planned' THEN new_owner := NULL; END IF;
                END IF;
                IF TG_OP = 'UPDATE' AND old_owner IS NOT DISTINCT FROM new_owner THEN
                    fields := CASE TG_TABLE_NAME
                        WHEN 'activity_state' THEN ARRAY['reporting_timezone']
                        WHEN 'days' THEN ARRAY['id', 'date']
                        ELSE NULL
                    END;
                    IF fields IS NULL AND to_jsonb(OLD) = to_jsonb(NEW) THEN RETURN NULL; END IF;
                    IF fields IS NOT NULL AND NOT EXISTS (
                        SELECT FROM unnest(fields) AS field WHERE to_jsonb(OLD)->field
                            IS DISTINCT FROM to_jsonb(NEW)->field
                    ) THEN RETURN NULL; END IF;
                END IF;
                -- Only describe writes that preserve root membership and order.
                -- A null hint cuts the chain. Zero means no Task input changed.
                IF TG_TABLE_NAME = 'tasks' THEN
                    IF TG_OP = 'UPDATE' AND old_owner = new_owner AND OLD.id = NEW.id
                        AND OLD.parent_id IS NOT DISTINCT FROM NEW.parent_id
                        AND OLD.position = NEW.position
                        AND OLD.deleted_at IS NOT DISTINCT FROM NEW.deleted_at
                        AND OLD.archived_at IS NOT DISTINCT FROM NEW.archived_at
                    THEN
                        touched := NULLIF(COALESCE(NEW.parent_id, NEW.id), 0);
                    END IF;
                ELSIF TG_TABLE_NAME = 'time_blocks' THEN
                    IF (TG_OP = 'INSERT' OR OLD.task_id IS NULL)
                        AND (TG_OP = 'DELETE' OR NEW.task_id IS NULL)
                    THEN touched := 0;
                    END IF;
                END IF;
                FOR owner IN SELECT DISTINCT scope FROM unnest(ARRAY[old_owner, new_owner]) AS scope
                    WHERE scope IS NOT NULL ORDER BY scope
                LOOP
                    -- Deferred purge triggers run after the owner and its sync state
                    -- are gone. Maintenance has no access to planner receipts or revisions.
                    IF TG_OP = 'DELETE' AND NOT EXISTS (SELECT FROM public.accounts WHERE id = owner) THEN
                        CONTINUE;
                    END IF;
                    INSERT INTO public.battle_plan_sync_revisions AS revisions (account_id)
                    SELECT id FROM public.accounts WHERE id = owner
                    ON CONFLICT (account_id) DO UPDATE
                    SET revision = revisions.revision + (revisions.last_xid <> pg_current_xact_id())::int,
                        last_xid = pg_current_xact_id(),
                        -- [latest revision, newest root, ..., oldest root].
                        -- Stop on a gap (including clock-only revisions) or
                        -- conflicting hints from the same transaction.
                        recent_tasks = CASE
                            WHEN touched IS NULL OR revisions.last_xid = pg_current_xact_id() THEN NULL
                            WHEN revisions.recent_tasks[1] = revisions.revision
                                THEN ARRAY[revisions.revision + 1, touched] || revisions.recent_tasks[2:32]
                            ELSE ARRAY[revisions.revision + 1, touched]
                        END
                    WHERE revisions.last_xid <> pg_current_xact_id()
                        OR (revisions.recent_tasks IS NOT NULL
                            AND revisions.recent_tasks[2] IS DISTINCT FROM touched);
                    IF FOUND THEN
                        PERFORM pg_notify('timebox_battle_plan', owner::text);
                    END IF;
                END LOOP;
                RETURN NULL;
            END;
            $$;
    """)


def add_trigger(connection, table):
    connection.exec_driver_sql(f"""
        CREATE CONSTRAINT TRIGGER battle_plan_sync_projection
        AFTER INSERT OR UPDATE OR DELETE ON public.{table}
        DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
        EXECUTE FUNCTION public.advance_battle_plan_revision()
    """)


def installed_for_runtime(connection) -> bool:
    # The migration role bypasses RLS. Verify visibility using the actual application role.
    connection.exec_driver_sql("SET LOCAL ROLE planner")
    installed = sync_installed(connection)
    connection.exec_driver_sql("RESET ROLE")
    return installed


def upgrade_title_sync(admin: sa.Engine) -> None:
    """Upgrade a title-only pilot in place. Never replace the operation ledger."""
    with admin.begin() as connection:
        connection.exec_driver_sql("SET LOCAL lock_timeout = '5s'")
        if installed_for_runtime(connection):
            return
        if not connection.scalar(sa.text("SELECT to_regprocedure('public.advance_battle_plan_revision()')")):
            raise ValueError("Install the account sync schema first")
        install_projection(connection)
        add_trigger(connection, "google_calendar_occurrences")
        if not installed_for_runtime(connection):
            raise ValueError("Incomplete planner sync schema or isolation policies")
        connection.exec_driver_sql("UPDATE public.battle_plan_sync_revisions SET revision = revision + 1")


def upgrade_change_hints(admin: sa.Engine) -> None:
    """Extend an existing window pilot without replacing receipts or checkpoints."""
    with admin.begin() as connection:
        connection.exec_driver_sql("SET LOCAL lock_timeout = '5s'")
        if not installed_for_runtime(connection):
            raise ValueError("Install or upgrade the window sync schema first")
        install_projection(connection)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    upgrades = parser.add_mutually_exclusive_group()
    upgrades.add_argument("--upgrade-title-sync", dest="run", action="store_const", const=upgrade_title_sync)
    upgrades.add_argument("--upgrade-change-hints", dest="run", action="store_const", const=upgrade_change_hints)
    parser.set_defaults(run=install_schema)
    run = parser.parse_args().run
    run(sa.create_engine(os.environ["TIMEBOX_SYNC_MIGRATION_URL"]))
