import datetime as dt
import os
from contextlib import contextmanager
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import Engine, delete, exists, func, select, text, update
from sqlalchemy.orm import Session

from app.core.time import as_utc, utc_now
from app.db.base import Base
from app.db.ownership import PLANNER_TABLES
from app.models.account import Account, Invitation, SecurityEvent
from app.models.assistant import AssistantAttempt, QuickTrackingDiagnostic
from app.models.google_calendar import GoogleCalendarConnection
from app.models.mcp import MCPGrant, MCPRequest
from app.readiness import expected_alembic_head
from app.services.accounts import AccessDenied, GoogleIdentity, bind_planner, check_session
from app.services.assistant_runs import reap

RECOVERY_WINDOW = dt.timedelta(days=30)
INVITATION_WINDOW = dt.timedelta(days=30)
EVENT_RETENTION = dt.timedelta(days=90)
MAINTENANCE_GRACE = dt.timedelta(minutes=90)
EXPIRING_RECORDS = (QuickTrackingDiagnostic, MCPRequest, MCPGrant)


def is_admin(owner: UUID) -> bool:
    configured = os.getenv("TIMEBOX_ADMIN_ACCOUNT_ID")
    return bool(configured) and UUID(configured) == owner


def require_recent(identity: GoogleIdentity) -> None:
    if not isinstance(identity, GoogleIdentity):
        raise AccessDenied
    when = identity.authenticated_at
    if (
        when is None
        or when.tzinfo is None
        or not dt.timedelta() <= utc_now() - when < dt.timedelta(minutes=15)
    ):
        raise HTTPException(428, "Sign in again with Google to continue")


def audit(db: Session, action: str, actor: UUID | None, target: UUID | None = None) -> None:
    db.add(SecurityEvent(action=action, actor_id=actor, account_id=target, occurred_at=utc_now()))


def deactivate(db: Session, account: Account, status: str) -> None:
    if is_admin(account.id) or account.status != "active":
        raise AccessDenied
    bind_planner(db.connection(), account.id)
    from app.services.assistant_delivery import revoke_all
    revoke_all(db, account.id)
    db.execute(delete(GoogleCalendarConnection))
    account.revoked_at = utc_now()
    db.execute(
        update(AssistantAttempt)
        .where(AssistantAttempt.status == "running")
        .values(stop_requested_at=account.revoked_at, lease_expires_at=account.revoked_at)
    )
    reap(db, now=account.revoked_at)
    account.status = status
    if status == "pending_deletion":
        account.deletion_requested_at = account.revoked_at


def recover(db: Session, identity: GoogleIdentity) -> None:
    account = db.scalar(
        select(Account)
        .where(
            Account.supabase_id == identity.supabase_id,
            Account.google_subject == identity.subject,
        )
        .with_for_update()
    )
    if not account:
        raise AccessDenied
    check_session(account, identity)
    if account.status == "active":
        # Another client already recovered it. This prompt was stale.
        return
    if account.status != "pending_deletion" or not account.deletion_requested_at:
        raise AccessDenied
    if not dt.timedelta() <= utc_now() - as_utc(account.deletion_requested_at) < RECOVERY_WINDOW:
        raise AccessDenied
    account.status = "active"
    account.deletion_requested_at = None
    audit(db, "recovered", account.id, account.id)


@contextmanager
def maintenance_session(engine: Engine, *, read_only: bool):
    """Offline only: ownership cutover adds account_id outside the legacy ORM mappings."""
    if engine.dialect.name != "postgresql":
        raise AccessDenied
    with Session(engine) as db, db.begin():
        if read_only:
            db.execute(text("SET TRANSACTION READ ONLY"))
        db.execute(text("SET LOCAL search_path = pg_catalog, public"))
        db.execute(text("SET LOCAL row_security = off"))
        if not db.scalar(text("SELECT rolbypassrls FROM pg_roles WHERE rolname = current_user")):
            raise AccessDenied
        if db.scalars(text("SELECT version_num FROM alembic_version")).all() != [expected_alembic_head()]:
            raise AccessDenied
        if db.scalar(
            text("""
            SELECT count(*) FROM pg_class WHERE relnamespace = 'public'::regnamespace
              AND relname = ANY(:tables) AND relrowsecurity AND relforcerowsecurity
        """),
            {"tables": list(PLANNER_TABLES)},
        ) != len(PLANNER_TABLES):
            raise AccessDenied
        administrator = UUID(os.environ["TIMEBOX_ADMIN_ACCOUNT_ID"])
        if db.scalar(select(Account.status).where(Account.id == administrator)) != "active":
            raise AccessDenied
        yield db


def maintenance_healthy(engine: Engine) -> bool:
    with maintenance_session(engine, read_only=True) as db:
        now = utc_now()
        cutoff = now - MAINTENANCE_GRACE
        last = db.scalar(
            select(func.max(SecurityEvent.occurred_at)).where(SecurityEvent.action == "maintenance_complete")
        )
        if last is None or not cutoff < last <= now:
            return False
        overdue = (
            (Account.status == "pending_deletion")
            & (
                Account.deletion_requested_at.is_(None)
                | (Account.deletion_requested_at <= cutoff - RECOVERY_WINDOW)
            ),
            Invitation.issued_at <= cutoff - INVITATION_WINDOW,
            SecurityEvent.occurred_at <= cutoff - EVENT_RETENTION,
            *(model.expires_at <= cutoff for model in EXPIRING_RECORDS),
        )
        return not any(db.scalar(select(exists(1).where(condition))) for condition in overdue)


def run_maintenance(engine: Engine) -> int:
    with maintenance_session(engine, read_only=False) as db:
        now = utc_now()
        for model in EXPIRING_RECORDS:
            db.execute(delete(model).where(model.expires_at <= now))
        db.execute(delete(Invitation).where(Invitation.issued_at <= now - INVITATION_WINDOW))
        expired = db.execute(
            select(Account.id, Account.email)
            .where(
                Account.status == "pending_deletion",
                Account.deletion_requested_at <= now - RECOVERY_WINDOW,
            )
            .with_for_update()
        ).all()
        for account in expired:
            if is_admin(account.id):
                raise AccessDenied
            for table in reversed(Base.metadata.sorted_tables):
                if table.name in PLANNER_TABLES:
                    db.execute(
                        text(f'DELETE FROM "{table.name}" WHERE account_id = :owner'), {"owner": account.id}
                    )
            db.execute(delete(Invitation).where(Invitation.email == account.email))
            audit(db, "purged", None, account.id)
            db.execute(delete(Account).where(Account.id == account.id))
        db.execute(delete(SecurityEvent).where(SecurityEvent.occurred_at <= now - EVENT_RETENTION))
        audit(db, "maintenance_complete", None)
        return len(expired)
