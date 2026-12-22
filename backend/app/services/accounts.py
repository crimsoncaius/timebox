from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import Connection, Engine, Row, event, or_, select, text
from sqlalchemy.orm import Session

from app.core.time import as_utc, get_zone, utc_now
from app.db.ownership import PLANNER_ISOLATED
from app.models.account import Account, Invitation, SecurityEvent
from app.models.activity import ActivityState
from app.services.product_analytics import observe
from app.services.task_type_service import get_or_create_unspecified


class AccessDenied(Exception):
    pass


def normalize_email(email: str) -> str:
    if not isinstance(email, str):
        raise AccessDenied
    email = email.strip().lower()
    if email.count("@") != 1 or not all(email.split("@")) or any(char.isspace() for char in email):
        raise AccessDenied
    return email


@dataclass(frozen=True)
class GoogleIdentity:
    supabase_id: UUID
    subject: str
    email: str
    authenticated_at: dt.datetime | None = None
    name: str | None = None

    @classmethod
    def from_authenticated_user(cls, user: dict, token_subject: UUID) -> GoogleIdentity:
        """Parse the configured provider's authenticated /user result, never a client payload."""
        if not isinstance(user, dict) or user.get("id") != str(token_subject):
            raise AccessDenied
        identities = user.get("identities")
        if not isinstance(identities, list) or len(identities) != 1:
            raise AccessDenied
        identity = identities[0]
        if (
            not isinstance(identity, dict)
            or identity.get("provider") != "google"
            or identity.get("user_id") != user["id"]
        ):
            raise AccessDenied
        claims = identity.get("identity_data")
        subject = identity.get("id")
        if not isinstance(subject, str) or not subject.strip() or not isinstance(claims, dict):
            raise AccessDenied
        if claims.get("sub") != subject or claims.get("email_verified") is not True:
            raise AccessDenied
        email = normalize_email(claims.get("email"))
        if email != normalize_email(user.get("email")) or not user.get("email_confirmed_at"):
            raise AccessDenied
        name = claims.get("full_name") or claims.get("name")
        return cls(token_subject, subject, email, name=name if isinstance(name, str) else None)


def check_session(account: Account | Row, identity: GoogleIdentity) -> None:
    for cutoff in (account.revoked_at, account.interactive_revoked_at):
        if cutoff and (identity.authenticated_at is None or identity.authenticated_at <= as_utc(cutoff)):
            raise AccessDenied


def active_owner(db: Connection | Session, identity: GoogleIdentity) -> UUID:
    account = db.execute(
        select(Account.id, Account.revoked_at, Account.interactive_revoked_at).where(
            Account.supabase_id == identity.supabase_id,
            Account.google_subject == identity.subject,
            Account.status == "active",
        )
    ).one_or_none()
    if not account:
        raise AccessDenied
    check_session(account, identity)
    return account.id


def record_sign_in(db: Session, account: Account, identity: GoogleIdentity) -> None:
    when = identity.authenticated_at
    if when and (not account.last_sign_in_at or when > as_utc(account.last_sign_in_at)):
        account.last_sign_in_at = when
        db.add(
            SecurityEvent(action="sign_in", actor_id=account.id, account_id=account.id, occurred_at=utc_now())
        )


def bind_planner(connection: Connection, account_id: UUID) -> None:
    if connection.dialect.name != "postgresql":
        raise AccessDenied
    active = connection.scalar(
        select(Account.id)
        .where(Account.id == account_id, Account.status == "active")
        .where(PLANNER_ISOLATED)
        .where(text("nullif(current_setting('timebox.account_id', true), '') IS NULL"))
        .with_for_update(read=True)
    )
    if active is None:
        raise AccessDenied
    connection.execute(
        text("SELECT set_config('timebox.account_id', :owner, true)"), {"owner": str(account_id)}
    )


def planner_session(bind: Engine | Connection, account_id: UUID) -> Session:
    db = Session(bind, autoflush=False, info={"planner_owner": account_id})

    observe(db, account_id)

    @event.listens_for(db, "after_begin")
    def scope_transaction(session, transaction, connection):
        if not transaction.nested:
            bind_planner(connection, account_id)

    return db


def initialize_planner(db: Session, account_id: UUID, detected_zone: str) -> None:
    bind_planner(db.connection(), account_id)
    db.add(ActivityState(id=1, enabled=True, cursor=0, reporting_timezone=detected_zone))
    get_or_create_unspecified(db)


def current_invitation(invitation: Invitation | None, now: dt.datetime) -> bool:
    return invitation is not None and dt.timedelta() <= now - as_utc(invitation.issued_at) < dt.timedelta(
        days=30
    )


def sign_in(
    db: Session,
    identity: GoogleIdentity,
    detected_zone: str,
    initialize: Callable[[Session, UUID, str], None] = initialize_planner,
) -> UUID:
    with db.begin():
        invitation = db.get(Invitation, identity.email, with_for_update=True, populate_existing=True)
        accounts = db.scalars(
            select(Account)
            .where(
                or_(
                    Account.supabase_id == identity.supabase_id,
                    Account.google_subject == identity.subject,
                    Account.email == identity.email,
                )
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        ).all()
        if accounts:
            account = accounts[0]
            if (
                len(accounts) != 1
                or account.status != "active"
                or account.supabase_id != identity.supabase_id
                or account.google_subject != identity.subject
            ):
                raise AccessDenied
            check_session(account, identity)
            record_sign_in(db, account, identity)
            account.email = identity.email
            if invitation is not None:
                db.delete(invitation)
            return account.id

        now = utc_now()
        if not current_invitation(invitation, now):
            raise AccessDenied
        get_zone(detected_zone)
        cutoff = as_utc(invitation.issued_at) - dt.timedelta(microseconds=1)
        if identity.authenticated_at is None or identity.authenticated_at <= cutoff:
            raise AccessDenied
        account = Account(
            supabase_id=identity.supabase_id,
            google_subject=identity.subject,
            email=identity.email,
            created_at=now,
            interactive_revoked_at=cutoff,
        )
        db.add(account)
        db.delete(invitation)
        db.flush()
        record_sign_in(db, account, identity)
        db.add(
            SecurityEvent(action="registered", actor_id=account.id, account_id=account.id, occurred_at=now)
        )
        initialize(db, account.id, detected_zone)
        return account.id
