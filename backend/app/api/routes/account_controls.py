from contextlib import contextmanager
from typing import Literal
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.time import utc_now
from app.db.session import get_db, get_engine
from app.models.account import Account, Invitation
from app.services.account_controls import audit, deactivate, is_admin, recover, require_recent
from app.services.account_export import export_planner
from app.services.accounts import AccessDenied, GoogleIdentity, active_owner, normalize_email
from app.services.reporting import reporting_settings


class Invite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(max_length=254, pattern=r"^[^@\s/\p{Cc}]+@[^@\s/\p{Cc}]+\.[^@\s/\p{Cc}]+$")


class ChangeStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["active", "suspended"]


@contextmanager
def controls(owner: UUID, identity: GoogleIdentity):
    with Session(get_engine()) as db, db.begin():
        account = db.get(Account, owner, with_for_update=True)
        if not account or active_owner(db, identity) != owner:
            raise AccessDenied
        require_recent(identity)
        yield db, account


def include_account_controls(app: FastAPI, owner_dependency, identity_dependency) -> None:
    def administrator(owner: UUID = Depends(owner_dependency)) -> UUID:
        if not is_admin(owner):
            raise AccessDenied
        return owner

    @app.get("/account")
    def account_info(
        response: Response,
        owner: UUID = Depends(owner_dependency),
        db: Session = Depends(get_db),
    ):
        response.headers["Cache-Control"] = "no-store"
        account = db.get(Account, owner)
        return {
            "email": account.email,
            "admin": is_admin(owner),
            "status": account.status,
            "timezone": reporting_settings(db, get_settings()).app_timezone,
        }

    @app.post("/account/sign-out-all")
    def sign_out_all(
        owner: UUID = Depends(owner_dependency), identity: GoogleIdentity = Depends(identity_dependency)
    ):
        with controls(owner, identity) as (db, account):
            from app.services.accounts import bind_planner
            from app.services.assistant_delivery import revoke_all
            bind_planner(db.connection(), owner)
            revoke_all(db, owner)
            account.interactive_revoked_at = utc_now()
            audit(db, "signed_out_all", owner, owner)
        return {"status": "signed_out"}

    @app.get("/account/export")
    def export(
        response: Response,
        owner: UUID = Depends(owner_dependency),
        identity: GoogleIdentity = Depends(identity_dependency),
        db: Session = Depends(get_db),
    ):
        require_recent(identity)
        # Start the snapshot before planner_session binds the owner. Every
        # exported collection must see the same committed planner state.
        db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        bound = db.scalar(text("SELECT nullif(current_setting('timebox.account_id', true), '')::uuid"))
        if bound != owner or active_owner(db, identity) != owner:
            raise AccessDenied
        data = export_planner(db)
        audit(db, "exported", owner, owner)
        db.commit()
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Disposition"] = 'attachment; filename="timebox.json"'
        return data

    @app.post("/account/delete")
    def request_deletion(
        owner: UUID = Depends(owner_dependency), identity: GoogleIdentity = Depends(identity_dependency)
    ):
        with controls(owner, identity) as (db, account):
            deactivate(db, account, "pending_deletion")
            audit(db, "deletion_requested", owner, owner)
        return {"status": "pending_deletion"}

    @app.post("/account/recover")
    def cancel_deletion(identity: GoogleIdentity = Depends(identity_dependency)):
        require_recent(identity)
        with Session(get_engine()) as db, db.begin():
            recover(db, identity)
        return {"status": "active"}

    @app.get("/admin/accounts")
    def accounts(
        response: Response,
        owner: UUID = Depends(administrator),
        identity: GoogleIdentity = Depends(identity_dependency),
    ):
        response.headers["Cache-Control"] = "no-store"
        with controls(owner, identity) as (db, _):
            rows = db.execute(
                select(
                    Account.id, Account.email, Account.status, Account.created_at, Account.last_sign_in_at
                ).order_by(Account.email)
            ).mappings()
            audit(db, "accounts_listed", owner)
            return {
                "accounts": [dict(row, provider="google") for row in rows],
                "invitations": [
                    dict(row)
                    for row in db.execute(
                        select(Invitation.email, Invitation.issued_at).order_by(Invitation.email)
                    ).mappings()
                ],
            }

    @app.post("/admin/invitations")
    def invite(
        body: Invite,
        owner: UUID = Depends(administrator),
        identity: GoogleIdentity = Depends(identity_dependency),
    ):
        with controls(owner, identity) as (db, _):
            if getattr(app.state, "trial_owner", None) is not None:
                raise HTTPException(403, "Invitations disabled")
            email = normalize_email(body.email)
            invitation = db.get(Invitation, email, with_for_update=True)
            if db.scalar(select(Account.id).where(Account.email == email)):
                raise HTTPException(409, "Account already registered")
            if invitation:
                invitation.issued_at = utc_now()
                audit(db, "invitation_renewed", owner)
            else:
                db.add(Invitation(email=email, issued_at=utc_now()))
                audit(db, "invitation_created", owner)
        return {"status": "invited"}

    @app.post("/admin/invitations/withdraw")
    def withdraw(
        body: Invite,
        owner: UUID = Depends(administrator),
        identity: GoogleIdentity = Depends(identity_dependency),
    ):
        with controls(owner, identity) as (db, _):
            db.execute(delete(Invitation).where(Invitation.email == normalize_email(body.email)))
            audit(db, "invitation_withdrawn", owner)
        return {"status": "withdrawn"}

    @app.post("/admin/accounts/{account_id}/status")
    def change_status(
        account_id: UUID,
        body: ChangeStatus,
        owner: UUID = Depends(administrator),
        identity: GoogleIdentity = Depends(identity_dependency),
    ):
        with controls(owner, identity) as (db, _):
            target = db.get(Account, account_id, with_for_update=True)
            if not target or target.id == owner or target.status == "pending_deletion":
                raise AccessDenied
            if target.status != body.status:
                if body.status == "suspended":
                    deactivate(db, target, "suspended")
                else:
                    target.status = "active"
                    target.revoked_at = utc_now()
                audit(db, body.status, owner, target.id)
        return {"status": body.status}
