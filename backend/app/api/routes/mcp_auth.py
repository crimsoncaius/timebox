"""Separate OAuth issuer for the Timebox MCP resource, never for interactive sessions."""

import base64
import hashlib
import json
import os
import re
import secrets
from datetime import timedelta
from urllib.parse import parse_qsl, urlencode, urlsplit
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.api.activity_gate import guard_legacy_actual_writes
from app.api.routes import activity, change_history
from app.api.routes.account_controls import controls
from app.core.config import Settings, get_settings
from app.core.time import as_utc, utc_now
from app.db.session import get_db, get_engine
from app.models.account import Account
from app.models.activity import ActivityState
from app.models.mcp import MCPClient, MCPGrant, MCPRequest
from app.schemas.activity import ActivityCommand, ActivitySnapshot
from app.services.account_controls import audit
from app.services.accounts import GoogleIdentity

READ = {
    "GET /planner/health",
    "GET /projects",
    "GET /task-types",
    "GET /task-types/clarifications",
    "GET /tasks",
    "GET /tasks/{task_id}",
    "GET /days/{date}",
    "GET /days/{date}/summary",
    "GET /days/chronicle",
    "GET /trends",
    "GET /habits",
    "GET /recurring-templates",
    "GET /recurring-templates/{template_id}",
    "GET /recurring-templates/{template_id}/calendar",
    "GET /time-goals",
    "GET /time-goals/{goal_id}/period",
    "GET /activity",
    "GET /activity/workouts",
    "GET /google-calendar/status",
    "POST /recurring-templates/preview",
    "POST /task-types/{task_type_id}/merge-preview",
}
WRITE = {
    "POST /projects",
    "PATCH /projects/{project_id}",
    "DELETE /projects/{project_id}",
    "POST /task-types",
    "PUT /task-types/clarifications",
    "PATCH /task-types/{task_type_id}",
    "POST /tasks",
    "PATCH /tasks/{task_id}",
    "DELETE /tasks/{task_id}",
    "POST /tasks/{task_id}/complete",
    "POST /tasks/{task_id}/undo-completion",
    "POST /tasks/{task_id}/reopen",
    "POST /tasks/{task_id}/restore",
    "POST /tasks/{task_id}/unarchive",
    "POST /tasks/archive-completed",
    "POST /subtasks/{subtask_id}/check",
    "POST /subtasks/{subtask_id}/uncheck",
    "POST /days/plan",
    "POST /days/{date}/blocks",
    "PATCH /days/{date}/blocks/{block_id}",
    "DELETE /days/{date}/blocks/{block_id}",
    "POST /habits/{template_id}/days/{day}",
    "DELETE /habits/{template_id}/days/{day}",
    "POST /habits/{template_id}/items/{item_id}/days/{day}",
    "DELETE /habits/{template_id}/items/{item_id}/days/{day}",
    "POST /recurring-templates",
    "PATCH /recurring-templates/{template_id}",
    "POST /recurring-templates/{template_id}/pause",
    "POST /recurring-templates/{template_id}/resume",
    "POST /recurring-templates/{template_id}/end",
    "POST /time-goals",
    "PATCH /time-goals/{goal_id}/target",
    "POST /time-goals/{goal_id}/replace",
    "DELETE /time-goals/{goal_id}",
    "POST /mcp/activity/commands",
    "POST /activity/workouts",
    "PUT /activity/reporting-timezone",
}
NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}
SCOPES = {"timebox", "timebox.write"}


class Registration(BaseModel):
    client_name: str = Field(default="MCP client", min_length=1, max_length=120)
    redirect_uris: list[str] = Field(min_length=1, max_length=8)
    token_endpoint_auth_method: str = "none"
    scope: str = "timebox"


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approve: StrictBool
    write: StrictBool = False


def _url(value: str) -> bool:
    try:
        url = urlsplit(value)
        return bool(
            len(value) <= 2048
            and value.isascii()
            and value.isprintable()
            and url.hostname
            and not any(char in value for char in " @?#\\")
            and (
                url.scheme == "https"
                or (url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"} and url.port)
            )
        )
    except ValueError:
        return False


def _redirect_allowed(uri: str) -> bool:
    return _url(uri) and (
        uri.startswith("http://") or uri in os.getenv("TIMEBOX_MCP_REDIRECT_URIS", "").split(",")
    )


def _resource() -> str:
    resource = os.getenv("TIMEBOX_MCP_PUBLIC_URL", "")
    if not _url(resource) or urlsplit(resource).path != "/mcp":
        raise HTTPException(503, "MCP is not configured")
    return resource


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _planner_token(access: str, grant: MCPGrant) -> str:
    return "tbm_" + _digest(f"timebox:planner:{grant.challenge}:{access}")


def _error(code: str):
    return JSONResponse({"error": code}, status_code=400, headers=NO_STORE)


def _active():
    now = utc_now()
    return (
        select(MCPGrant)
        .join(Account)
        .where(
            Account.status == "active",
            MCPGrant.resource == _resource(),
            MCPGrant.expires_at > now,
            MCPGrant.access_expires_at > now,
        )
    )


def mcp_owner(request: Request, token: str) -> UUID:
    if not getattr(request.app.state, "mcp_enabled", False):
        raise HTTPException(401, "MCP unavailable")
    with Session(get_engine()) as db:
        grant = db.scalar(_active().where(MCPGrant.planner_hash == _digest(token)))
        if not grant:
            raise HTTPException(401, "Invalid MCP grant", headers={"WWW-Authenticate": "Bearer"})
        endpoint = f"{request.method} {request.scope['route'].path}"
        if endpoint not in READ and not (grant.can_write and endpoint in WRITE):
            raise HTTPException(403, "Not allowed by this MCP grant")
        if request.headers.get("X-Timebox-Source") != "mcp":
            raise HTTPException(403, "MCP source required")
        request.state.mcp_grant_id = grant.id
        return grant.account_id


async def _form(request: Request) -> dict[str, str]:
    if request.headers.get("content-type", "").split(";")[0] != "application/x-www-form-urlencoded":
        return {}
    try:
        raw = await request.body()
        if len(raw) > 16384:
            return {}
        pairs = parse_qsl(raw.decode(), keep_blank_values=True, max_num_fields=20, strict_parsing=True)
        return dict(pairs) if len(dict(pairs)) == len(pairs) else {}
    except ValueError:
        return {}


def _pending(db: Session, request_id: UUID, owner: UUID) -> MCPRequest:
    pending = db.get(MCPRequest, request_id, with_for_update=True)
    if (
        not pending
        or pending.account_id not in (None, owner)
        or as_utc(pending.expires_at) <= utc_now()
        or pending.resource != _resource()
        or not _redirect_allowed(pending.redirect_uri)
    ):
        raise HTTPException(404, "Authorization request unavailable")
    return pending


class AssistantAccess(BaseModel):
    allow_changes: StrictBool


def _assistant_id(grant: MCPGrant, name: str) -> str:
    # Hosted clients can register again. Loopback listeners have no stable identity.
    callback = grant.redirect_uri
    identity = callback if callback.startswith("https://") and _redirect_allowed(callback) else str(grant.client_id)
    return _digest(json.dumps([grant.resource, name, identity]))


def _connections(owner: UUID):
    return (
        select(MCPGrant, MCPClient.name)
        .join(MCPClient)
        .where(MCPGrant.account_id == owner, MCPGrant.expires_at > utc_now())
        .order_by(MCPGrant.created_at.desc(), MCPGrant.id)
    )


def _assistant_grants(db: Session, owner: UUID, assistant_id: str):
    rows = db.execute(_connections(owner).with_for_update(of=MCPGrant))
    matches = [grant for grant, name in rows if _assistant_id(grant, name) == assistant_id]
    if not matches:
        raise HTTPException(404, "Assistant unavailable")
    return matches


def include_mcp_auth(app: FastAPI, owner_dependency, recent_owner_dependency, identity_dependency):
    issuer = os.getenv("TIMEBOX_OAUTH_ISSUER", "").rstrip("/")
    consent_url = os.getenv("TIMEBOX_MCP_CONSENT_URL", "")

    @app.get("/account/grants")
    def grants(response: Response, owner: UUID = Depends(owner_dependency), db: Session = Depends(get_db)):
        response.headers.update(NO_STORE)
        rows = db.execute(_connections(owner).where(MCPGrant.code_hash.is_(None)))
        return [
            dict(
                id=grant.id,
                client=name,
                assistant_id=_assistant_id(grant, name),
                write_paused=grant.write_paused,
                created_at=as_utc(grant.created_at),
                permissions=["read", "write"] if grant.can_write else ["read"],
            )
            for grant, name in rows
        ]

    @app.patch("/account/assistants/{assistant_id}", status_code=204)
    def change_access(
        assistant_id: str,
        body: AssistantAccess,
        owner: UUID = Depends(recent_owner_dependency),
        identity: GoogleIdentity = Depends(identity_dependency),
    ):
        with controls(owner, identity) as (db, _):
            grants = _assistant_grants(db, owner, assistant_id)
            writers = [grant for grant in grants if grant.can_write or grant.write_paused]
            if body.allow_changes and not writers:
                raise HTTPException(409, "Reconnect the assistant and approve changes first")
            for grant in writers:
                grant.can_write = body.allow_changes
                grant.write_paused = not body.allow_changes
            audit(db, "mcp_write_resumed" if body.allow_changes else "mcp_write_paused", owner, owner)

    @app.delete("/account/assistants/{assistant_id}", status_code=204)
    def disconnect(
        assistant_id: str,
        grant: list[UUID] | None = Query(None),
        owner: UUID = Depends(recent_owner_dependency),
        identity: GoogleIdentity = Depends(identity_dependency),
    ):
        # Clients name the connections they showed, so one added since then keeps its access.
        # Older apps send no list and still remove the whole group.
        with controls(owner, identity) as (db, _):
            removed = [
                row for row in _assistant_grants(db, owner, assistant_id) if grant is None or row.id in grant
            ]
            if not removed:
                raise HTTPException(404, "Assistant unavailable")
            for row in removed:
                db.delete(row)
            audit(db, "mcp_disconnected", owner, owner)

    @app.delete("/account/grants/{grant_id}", status_code=204)
    def revoke(
        grant_id: UUID,
        owner: UUID = Depends(recent_owner_dependency),
        identity: GoogleIdentity = Depends(identity_dependency),
    ):
        with controls(owner, identity) as (db, _):
            removed = db.execute(
                delete(MCPGrant).where(MCPGrant.account_id == owner, MCPGrant.id == grant_id)
            )
            if not removed.rowcount:
                raise HTTPException(404, "Grant unavailable")
            audit(db, "mcp_revoked", owner, owner)

    if not issuer and not consent_url:
        return
    if not _url(issuer) or urlsplit(issuer).path or not _url(consent_url):
        raise RuntimeError("Configure the MCP issuer origin and consent URL (HTTPS or HTTP loopback)")
    resource = _resource()
    app.state.mcp_enabled = True

    @app.post(
        "/mcp/activity/commands",
        response_model=ActivitySnapshot,
        dependencies=[
            Depends(guard_legacy_actual_writes),
            Depends(activity.require_activity),
            Depends(change_history.track_writes),
        ],
    )
    def command(
        request: Request,
        body: ActivityCommand,
        db: Session = Depends(get_db),
        settings: Settings = Depends(get_settings),
    ):
        if (
            not getattr(request.state, "mcp", False)
            or body.device_id != "timebox-mcp"
            or body.kind == "check_in"
            or body.quick_tracking_id
            or body.assistant_proposal_id
            or body.predecessor_id
            or body.selection_snapshot
            or body.check_in
            or body.sequence != body.base_cursor + 1
            or body.effective.mode == "server_now"
            or (body.kind in {"start", "add"} and body.target_id is not None)
            or (
                body.kind not in {"edit", "delete"}
                and (body.target_source is not None or body.target_start_at)
            )
            or (
                body.kind in {"edit", "delete"}
                and not (
                    body.target_id and body.target_source and body.target_start_at and body.effective.end
                )
            )
        ):
            raise HTTPException(403, "Unsupported MCP command")
        state = db.get(ActivityState, 1, with_for_update=True, populate_existing=True)
        if not state or state.cursor != body.base_cursor:
            raise HTTPException(409, "Activity changed. Read the current state before retrying.")
        return activity.command(body, db, settings)

    @app.get("/.well-known/oauth-authorization-server")
    def metadata():
        return dict(
            issuer=issuer,
            authorization_endpoint=issuer + "/oauth/authorize",
            token_endpoint=issuer + "/oauth/token",
            registration_endpoint=issuer + "/oauth/register",
            revocation_endpoint=issuer + "/oauth/revoke",
            response_types_supported=["code"],
            grant_types_supported=["authorization_code", "refresh_token"],
            scopes_supported=sorted(SCOPES),
            code_challenge_methods_supported=["S256"],
            token_endpoint_auth_methods_supported=["none"],
            revocation_endpoint_auth_methods_supported=["none"],
        )

    @app.post("/oauth/register", status_code=201)
    def register(body: Registration):
        if not all(_redirect_allowed(uri) for uri in body.redirect_uris):
            return _error("invalid_redirect_uri")
        if (
            body.token_endpoint_auth_method != "none"
            or set(body.scope.split()) - SCOPES
            or not body.client_name.isprintable()
        ):
            return _error("invalid_client_metadata")
        with Session(get_engine()) as db, db.begin():
            client = MCPClient(name=body.client_name, redirects=body.redirect_uris)
            db.add(client)
            db.flush()
            return dict(
                client_id=str(client.id),
                **body.model_dump(),
                grant_types=["authorization_code", "refresh_token"],
                response_types=["code"],
            )

    @app.get("/oauth/authorize")
    def authorize(
        request: Request,
        client_id: UUID,
        redirect_uri: str,
        response_type: str,
        code_challenge: str,
        code_challenge_method: str,
        scope: str = "timebox",
        state: str | None = None,
    ):
        params = request.query_params
        if len(params.multi_items()) != len(params) or len(state or "") > 2048:
            return _error("invalid_request")
        if params.get("resource") != resource:
            return _error("invalid_target")
        if (
            response_type != "code"
            or code_challenge_method != "S256"
            or not re.fullmatch(r"[a-zA-Z0-9_-]{43}", code_challenge)
        ):
            return _error("invalid_request")
        scopes = set(scope.split())
        if "timebox" not in scopes or scopes - SCOPES:
            return _error("invalid_scope")
        with Session(get_engine()) as db, db.begin():
            client = db.get(MCPClient, client_id)
            if not client or redirect_uri not in client.redirects or not _redirect_allowed(redirect_uri):
                return _error("invalid_request")
            now = utc_now()
            db.execute(delete(MCPRequest).where(MCPRequest.expires_at <= now))
            db.execute(delete(MCPGrant).where(MCPGrant.expires_at <= now))
            pending = MCPRequest(
                client_id=client_id,
                redirect_uri=redirect_uri,
                challenge=code_challenge,
                state=state,
                resource=resource,
                write_requested="timebox.write" in scopes,
                expires_at=now + timedelta(minutes=10),
            )
            db.add(pending)
            db.flush()
            return RedirectResponse(f"{consent_url}?mcp={pending.id}", status_code=302, headers=NO_STORE)

    @app.get("/account/mcp/consent/{request_id}")
    def review(request_id: UUID, owner: UUID = Depends(owner_dependency), db: Session = Depends(get_db)):
        pending = _pending(db, request_id, owner)
        pending.account_id = owner
        result = dict(
            client=db.get(MCPClient, pending.client_id).name,
            redirect_uri=pending.redirect_uri,
            write_requested=pending.write_requested,
        )
        db.commit()
        return JSONResponse(result, headers=NO_STORE)

    @app.post("/account/mcp/consent/{request_id}")
    def decide(
        request_id: UUID,
        body: Decision,
        owner: UUID = Depends(recent_owner_dependency),
        identity: GoogleIdentity = Depends(identity_dependency),
    ):
        with controls(owner, identity) as (db, _):
            pending = _pending(db, request_id, owner)
            if pending.account_id != owner or (body.write and not pending.write_requested):
                raise HTTPException(403, "Invalid consent")
            params = {"state": pending.state} if pending.state is not None else {}
            if body.approve:
                now = utc_now()
                audit(db, "mcp_write_approved" if body.write else "mcp_read_approved", owner, owner)
                params["code"] = secrets.token_urlsafe(32)
                db.add(
                    MCPGrant(
                        account_id=owner,
                        client_id=pending.client_id,
                        redirect_uri=pending.redirect_uri,
                        challenge=pending.challenge,
                        resource=resource,
                        can_write=body.write,
                        created_at=now,
                        expires_at=now + timedelta(minutes=2),
                        code_hash=_digest(params["code"]),
                    )
                )
            else:
                params["error"] = "access_denied"
            location = pending.redirect_uri + "?" + urlencode(params)
            db.delete(pending)
        return JSONResponse({"redirect_url": location}, headers=NO_STORE)

    @app.post("/oauth/token")
    def issue(form: dict = Depends(_form)):
        if form.get("resource") != resource:
            return _error("invalid_target")
        kind = form.get("grant_type")
        if kind == "authorization_code":
            condition = MCPGrant.code_hash == _digest(form.get("code", ""))
        elif kind == "refresh_token":
            condition = MCPGrant.refresh_hash == _digest(form.get("refresh_token", ""))
        else:
            return _error("unsupported_grant_type")
        with Session(get_engine()) as db, db.begin():
            now = utc_now()
            grant = db.scalar(
                select(MCPGrant)
                .join(Account)
                .where(
                    condition,
                    Account.status == "active",
                    MCPGrant.expires_at > now,
                    MCPGrant.resource == resource,
                )
                .with_for_update(of=MCPGrant)
            )
            if (
                not grant
                or str(grant.client_id) != form.get("client_id")
                or not _redirect_allowed(grant.redirect_uri)
            ):
                return _error("invalid_grant")
            if kind == "authorization_code":
                verifier = form.get("code_verifier", "")
                if (
                    not re.fullmatch(r"[a-zA-Z0-9._~-]{43,128}", verifier)
                    or form.get("redirect_uri") != grant.redirect_uri
                ):
                    return _error("invalid_grant")
                challenge = (
                    base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
                )
                if not secrets.compare_digest(challenge, grant.challenge):
                    return _error("invalid_grant")
                grant.code_hash = None
                grant.challenge = secrets.token_urlsafe(32)
                grant.expires_at = now + timedelta(days=30)
            elif "scope" in form and set(form["scope"].split()) != set(grant.scope.split()):
                return _error("invalid_scope")
            access = "tba_" + secrets.token_urlsafe(32)
            refresh = "tbr_" + secrets.token_urlsafe(32)
            grant.access_hash = _digest(access)
            grant.planner_hash = _digest(_planner_token(access, grant))
            grant.refresh_hash = _digest(refresh)
            grant.access_expires_at = min(now + timedelta(hours=1), as_utc(grant.expires_at))
            return JSONResponse(
                dict(
                    access_token=access,
                    refresh_token=refresh,
                    token_type="Bearer",
                    scope=grant.scope,
                    expires_in=int((grant.access_expires_at - now).total_seconds()),
                ),
                headers=NO_STORE,
            )

    @app.post("/oauth/revoke")
    def withdraw(form: dict = Depends(_form)):
        digest = _digest(form.get("token", ""))
        with Session(get_engine()) as db, db.begin():
            grant = db.scalar(
                select(MCPGrant)
                .where((MCPGrant.refresh_hash == digest) | (MCPGrant.access_hash == digest))
                .with_for_update()
            )
            if grant and str(grant.client_id) == form.get("client_id"):
                audit(db, "mcp_revoked", grant.account_id, grant.account_id)
                db.delete(grant)
        return {}

    @app.post("/oauth/mcp/exchange")
    def exchange(credentials: HTTPAuthorizationCredentials = Depends(HTTPBearer())):
        access = credentials.credentials
        with Session(get_engine()) as db:
            grant = db.scalar(_active().where(MCPGrant.access_hash == _digest(access)))
            if not grant:
                raise HTTPException(401, "Invalid MCP access token")
            return JSONResponse(
                dict(
                    token=_planner_token(access, grant),
                    client_id=str(grant.client_id),
                    sub=str(grant.account_id),
                    scope=grant.scope,
                    aud=grant.resource,
                    iss=issuer,
                    exp=int(as_utc(grant.access_expires_at).timestamp()),
                ),
                headers=NO_STORE,
            )
