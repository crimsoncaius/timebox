from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import Connection, Engine, event, or_, select, text
from sqlalchemy.orm import Session

from app.core.time import as_utc, get_zone, utc_now
from app.db.ownership import PLANNER_ISOLATED
from app.models.account import Account, Invitation
from app.models.activity import ActivityState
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
        return cls(token_subject, subject, email)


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
    db = Session(bind, autoflush=False)

    @event.listens_for(db, "after_begin")
    def scope_transaction(session, transaction, connection):
        if not transaction.nested:
            bind_planner(connection, account_id)

    return db


def initialize_planner(db: Session, account_id: UUID, detected_zone: str) -> None:
    bind_planner(db.connection(), account_id)
    db.add(ActivityState(id=1, enabled=True, cursor=0, reporting_timezone=detected_zone))
    get_or_create_unspecified(db)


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
            account.email = identity.email
            if invitation is not None:
                db.delete(invitation)
            return account.id

        now = utc_now()
        if invitation is None or not dt.timedelta() <= now - as_utc(invitation.issued_at) < dt.timedelta(
            days=30
        ):
            raise AccessDenied
        get_zone(detected_zone)
        account = Account(
            supabase_id=identity.supabase_id,
            google_subject=identity.subject,
            email=identity.email,
            created_at=now,
        )
        db.add(account)
        db.delete(invitation)
        db.flush()
        initialize(db, account.id, detected_zone)
        return account.id
