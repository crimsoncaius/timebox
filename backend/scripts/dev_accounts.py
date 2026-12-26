"""Launch Timebox with synthetic accounts on loopback and a disposable database."""

import os
from dataclasses import dataclass, replace
from secrets import token_urlsafe
from time import monotonic
from typing import Annotated, Literal
from uuid import uuid4

import sqlalchemy as sa
import uvicorn
from fastapi import Body, Depends, FastAPI, HTTPException, Response
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.orm import Session
from starlette.requests import HTTPConnection

from app.core.config import get_settings
from app.core.time import today_in_tz, utc_now
from app.db.session import get_engine
from app.models.account import Account, Invitation
from app.multi_user import account_bearer, create_app, google_identity
from app.schemas.battle_plan import TaskCreate
from app.schemas.time_block import PlannedBlockCreate
from app.services.accounts import GoogleIdentity, planner_session, sign_in
from app.services.battle_plan.tasks import create_task
from app.services.day_service import create_time_block
from scripts.account_cutover import rehearse
from scripts.check_account_cutover import disposable_database, grant_runtime

API_PORT = 18054
TIMEZONE = "Asia/Singapore"
ACCESS_LIFETIME = 3600
TASKS = {
    "alice": (
        TaskCreate(title="Draft weekly plan"),
        TaskCreate(title="Review project notes", status="in_progress"),
        TaskCreate(
            title="Confirm meeting agenda", is_blocked=True, blocking_reason="Waiting for the draft agenda"
        ),
    ),
    "bob": (TaskCreate(title="Update reading list"),),
    "new": (),
}

Bearer = Annotated[HTTPAuthorizationCredentials | None, Depends(account_bearer)]


@dataclass(frozen=True)
class TokenPair:
    identity: GoogleIdentity
    access_token: str
    refresh_token: str
    expires_at: float


def fixture_profiles() -> dict[str, GoogleIdentity]:
    return {name: GoogleIdentity(uuid4(), f"dev-{name}", f"{name}@example.invalid") for name in TASKS}


def install_dev_auth(app: FastAPI, profiles: dict[str, GoogleIdentity]) -> None:
    sessions: dict[str, TokenPair] = {}

    def unauthorized() -> HTTPException:
        return HTTPException(401, "Sign in required", headers={"WWW-Authenticate": "Bearer"})

    async def session(credentials: Bearer) -> TokenPair:
        pair = sessions.get(credentials.credentials) if credentials else None
        if pair is None:
            raise unauthorized()
        return pair

    async def identity(request: HTTPConnection, credentials: Bearer):
        if credentials and credentials.credentials.startswith("tbm_"):
            return google_identity(request, credentials)
        pair = await session(credentials)
        if pair.expires_at <= monotonic():
            raise unauthorized()
        return pair.identity

    app.dependency_overrides[google_identity] = identity

    @app.post("/auth/v1/token")
    async def token(grant_type: str, body: Annotated[object, Body()] = None) -> Response:
        payload = body if isinstance(body, dict) else {}
        if grant_type == "dev":
            profile = payload.get("profile")
            if payload.keys() != {"profile"} or not isinstance(profile, str) or profile not in profiles:
                return JSONResponse({"error_code": "unknown_profile"}, status_code=400)
            account = replace(profiles[profile], authenticated_at=utc_now())
        elif grant_type == "refresh_token":
            refresh_token = payload.get("refresh_token")
            previous = next((pair for pair in sessions.values() if pair.refresh_token == refresh_token), None)
            if previous is None:
                return JSONResponse({"error_code": "refresh_token_not_found"}, status_code=400)
            account = previous.identity
            del sessions[previous.access_token]
        else:
            return JSONResponse({"error_code": "unsupported_grant_type"}, status_code=400)

        pair = TokenPair(account, token_urlsafe(32), token_urlsafe(32), monotonic() + ACCESS_LIFETIME)
        sessions[pair.access_token] = pair
        return JSONResponse(
            {
                "access_token": pair.access_token,
                "refresh_token": pair.refresh_token,
                "expires_in": ACCESS_LIFETIME,
                "token_type": "bearer",
            },
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/auth/v1/logout", status_code=204)
    async def logout(scope: Literal["local"], pair: Annotated[TokenPair, Depends(session)]) -> Response:
        del sessions[pair.access_token]
        return Response(status_code=204)


def prepare_invitations(admin: sa.Engine, emails: list[str]) -> None:
    owner, provider = uuid4(), uuid4()
    with admin.begin() as connection:
        connection.execute(
            sa.insert(Account).values(
                id=owner,
                supabase_id=provider,
                google_subject="dev-bootstrap",
                email="bootstrap@example.invalid",
                created_at=utc_now(),
            )
        )
        grant_runtime(connection)
    rehearse(admin, owner, provider, "dev-bootstrap")
    with admin.begin() as connection:
        connection.execute(
            sa.insert(Invitation),
            [dict(email=email, issued_at=utc_now()) for email in emails],
        )


def prepare_database(admin: sa.Engine, runtime: sa.Engine, profiles: dict[str, GoogleIdentity]):
    prepare_invitations(admin, [profile.email for profile in profiles.values()])
    settings = get_settings()
    for name, tasks in TASKS.items():
        if not tasks:
            continue
        with Session(runtime) as db:
            account_id = sign_in(db, replace(profiles[name], authenticated_at=utc_now()), TIMEZONE)
        with planner_session(runtime, account_id) as db:
            task_ids = [create_task(db, task, settings).id for task in tasks]
            if name == "alice":
                administrator = account_id
                create_time_block(
                    db,
                    today_in_tz(TIMEZONE),
                    PlannedBlockCreate(task_id=task_ids[0], start_minute=540, end_minute=600),
                )
    return administrator


def configure_battle_plan_sync(app: FastAPI, admin: sa.Engine) -> None:
    if os.getenv("TIMEBOX_BATTLE_PLAN_SYNC", "1") == "1":
        from app.api.routes.battle_plan_sync import router
        from scripts.install_battle_plan_sync import install_schema

        install_schema(admin)
        app.state.battle_plan_writes = os.getenv("TIMEBOX_BATTLE_PLAN_WRITES", "1") == "1"
        app.include_router(router, prefix="/sync")
        # Compatibility for the original Dev APK.
        for route in router.routes:
            if route.path.endswith(("/snapshot", "/commands")):
                app.add_api_route("/dev" + route.path, route.endpoint, methods=["POST"])


def main() -> None:
    settings = get_settings()
    settings.supabase_url = f"http://127.0.0.1:{API_PORT}"
    settings.supabase_publishable_key = "sb_publishable_dev_accounts"
    settings.cors_origins = ""
    settings.cors_origin_regex = None
    settings.google_client_id = settings.google_client_secret = None
    settings.google_redirect_uri = settings.google_token_key = None
    settings.jev_api_key = None
    settings.openrouter_api_key = None
    settings.openai_api_key = None
    settings.subq_api_key = None
    profiles = fixture_profiles()
    with disposable_database() as (admin, runtime):
        os.environ["TIMEBOX_ADMIN_ACCOUNT_ID"] = str(prepare_database(admin, runtime, profiles))
        settings.database_url = runtime.url.render_as_string(hide_password=False)
        get_engine.cache_clear()
        app = create_app(review=True)
        install_dev_auth(app, profiles)
        configure_battle_plan_sync(app, admin)
        uvicorn.run(
            app,
            host="127.0.0.1",
            port=API_PORT,
            workers=1,
            access_log=False,
        )


if __name__ == "__main__":
    main()
