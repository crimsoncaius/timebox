"""Run hourly in a separate job with its own PostgreSQL credentials."""

import os
import sys

from sqlalchemy import create_engine

from app.db.ownership import PLANNER_TABLES
from app.services.account_controls import maintenance_healthy, run_maintenance


def maintenance_grants():
    yield "GRANT USAGE ON SCHEMA public TO timebox_maintenance"
    yield "GRANT SELECT ON alembic_version TO timebox_maintenance"
    yield "GRANT SELECT (id, email, status, deletion_requested_at), UPDATE (last_sign_in_at), DELETE ON accounts TO timebox_maintenance"
    yield "GRANT SELECT (issued_at, email), DELETE ON account_invitations TO timebox_maintenance"
    yield "GRANT SELECT (occurred_at, action), INSERT, DELETE ON account_security_events TO timebox_maintenance"
    yield "GRANT SELECT (expires_at), DELETE ON mcp_requests, mcp_grants, quick_tracking_diagnostics TO timebox_maintenance"
    for table in PLANNER_TABLES:
        yield f'GRANT SELECT (account_id), DELETE ON "{table}" TO timebox_maintenance'


def main():
    if sys.argv[1:] == ["--print-grants"]:
        print("SET search_path = pg_catalog, public;")
        for statement in maintenance_grants():
            print(statement + ";")
        return
    if sys.argv[1:] not in ([], ["--check"]):
        raise SystemExit("Usage: python -m scripts.account_maintenance [--print-grants | --check]")
    engine = create_engine(os.environ["TIMEBOX_MAINTENANCE_URL"], hide_parameters=True)
    try:
        if sys.argv[1:] == ["--check"]:
            if not maintenance_healthy(engine):
                raise SystemExit("Account maintenance missing, stale or overdue")
            print("Account maintenance is current")
            return
        print(f"Account maintenance complete: {run_maintenance(engine)} accounts purged")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
