"""Install once on a converted account database, under the migration role."""

import os

import sqlalchemy as sa

from app.db.ownership import PLANNER_TABLES, SYNC_SOURCES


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
                    IF FOUND THEN
                        PERFORM pg_notify('timebox_battle_plan', owner::text);
                    END IF;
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
        for table in SYNC_SOURCES:
            connection.exec_driver_sql(f"""
                CREATE CONSTRAINT TRIGGER battle_plan_sync_projection
                AFTER INSERT OR UPDATE OR DELETE ON public.{table}
                DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
                EXECUTE FUNCTION public.advance_battle_plan_revision()
            """)


if __name__ == "__main__":
    install_schema(sa.create_engine(os.environ["TIMEBOX_SYNC_MIGRATION_URL"]))
