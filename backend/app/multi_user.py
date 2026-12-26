import asyncio
import logging
import os
import re
from contextlib import asynccontextmanager
from uuid import UUID
from zoneinfo import ZoneInfoNotFoundError

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.requests import HTTPConnection

from app.ai import providers
from app.api.activity_gate import guard_legacy_actual_writes
from app.api.routes import (
    activity,
    actual_blocks,
    assistant,
    assistant_domain,
    battle_plan,
    change_history,
    days,
    google_calendar,
    habits,
    recurring,
    task_type_recommendations,
    task_types,
    time_goals,
    trends,
)
from app.api.routes.account_controls import include_account_controls
from app.api.routes.mcp_auth import include_mcp_auth, mcp_owner
from app.api.routes.signup_hook import include_signup_hook
from app.core.config import get_settings
from app.core.cors import cors_middleware_options
from app.core.time import get_zone, today_in_tz
from app.db.ownership import PLANNER_ISOLATED, sync_installed
from app.db.session import get_db, get_engine, request_admission
from app.models.account import Account
from app.readiness import expected_alembic_head
from app.services import command_worker, product_analytics
from app.services.account_context import current_owner
from app.services.account_controls import require_recent
from app.services.accounts import AccessDenied, GoogleIdentity, active_owner, planner_session, sign_in
from app.services.assistant_db import maintain_assistants
from app.services.reporting import reporting_settings
from app.services.supabase_auth import authenticate_google


class SignIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    timezone: str = Field(min_length=1, max_length=128)


async def account_bearer(request: HTTPConnection):
    return await HTTPBearer(auto_error=False)(request)


def google_identity(
    request: HTTPConnection, credentials: HTTPAuthorizationCredentials | None = Depends(account_bearer)
):
    settings = get_settings()
    if credentials and credentials.credentials.startswith("tbm_"):
        owner = mcp_owner(request, credentials.credentials)
        request.state.mcp = True
        return owner
    if credentials and not credentials.credentials.startswith("tba_"):
        try:
            return authenticate_google(
                credentials.credentials,
                url=settings.supabase_url,
                publishable_key=settings.supabase_publishable_key,
            )
        except AccessDenied:
            pass
    raise HTTPException(401, "Sign in required", headers={"WWW-Authenticate": "Bearer"})


def interactive_identity(identity=Depends(google_identity)) -> GoogleIdentity:
    if not isinstance(identity, GoogleIdentity):
        raise AccessDenied
    return identity


def planner_owner(request: HTTPConnection, identity=Depends(google_identity)) -> UUID:
    if isinstance(identity, UUID):
        owner = identity
    else:
        with get_engine().connect() as connection:
            owner = active_owner(connection, identity)
    if request.app.state.trial_owner not in (None, owner):
        raise AccessDenied
    return owner


def interactive_owner(identity=Depends(interactive_identity), owner=Depends(planner_owner)) -> UUID:
    return owner


def recent_owner(identity=Depends(interactive_identity), owner=Depends(interactive_owner)) -> UUID:
    require_recent(identity)
    return owner


async def assistant_scope(owner: UUID = Depends(interactive_owner)):
    token = current_owner.set(owner)
    try:
        yield
    finally:
        current_owner.reset(token)


def account_db(request: Request, owner: UUID = Depends(planner_owner)):
    request.state.account_id = owner
    with request_admission(request, get_engine()) as connection:
        with planner_session(connection, owner) as db:
            yield db


def maintain_accounts():
    with get_engine().connect() as connection:
        owners = connection.scalars(select(Account.id).where(Account.status == "active")).all()
    for owner in owners:
        token = current_owner.set(owner)
        try:
            maintain_assistants()
        except Exception:
            logging.getLogger(__name__).error("Account maintenance failed; will retry next cycle")
        finally:
            current_owner.reset(token)


async def maintenance_loop():
    while True:
        try:
            await asyncio.to_thread(maintain_accounts)
        except SQLAlchemyError:
            logging.getLogger(__name__).error("Account inventory unavailable; will retry next cycle")
        await asyncio.sleep(3600)


@asynccontextmanager
async def lifespan(app: FastAPI):
    from app.services.assistant_delivery import dispatch
    jobs = [asyncio.create_task(dispatch()), asyncio.create_task(maintenance_loop()), asyncio.create_task(command_worker.recover(accounts=True))]
    with product_analytics.calendar_sync(app.state.analytics):
        jobs.append(asyncio.create_task(google_calendar.poll_accounts()))
    try:
        yield
    finally:
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)


def isolated_database() -> bool:
    engine = get_engine()
    if engine.dialect.name != "postgresql":
        return False
    try:
        with engine.connect() as connection:
            return (
                connection.scalar(select(PLANNER_ISOLATED)) is True
                and connection.scalars(text("SELECT version_num FROM alembic_version")).all()
                == [expected_alembic_head()]
                and connection.scalar(
                    text("""
                    SELECT current_user = 'planner' AND NOT (rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb)
                        AND NOT has_schema_privilege('public','CREATE')
                        AND NOT has_table_privilege('account_security_events','SELECT,UPDATE,DELETE,TRUNCATE')
                        AND NOT has_table_privilege('accounts','DELETE,TRUNCATE')
                        AND NOT has_column_privilege('accounts','supabase_id','UPDATE')
                        AND NOT has_column_privilege('accounts','google_subject','UPDATE')
                    FROM pg_roles WHERE rolname=current_user
                """)
                )
                is True
            )
    except SQLAlchemyError:
        return False


def create_app(*, review: bool = False) -> FastAPI:
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = get_settings()
    if providers.local_chatgpt_plan():
        raise RuntimeError("LOCAL_CHATGPT is only available on the local single-user server")
    if not settings.supabase_url or not settings.supabase_publishable_key:
        raise RuntimeError("Supabase authentication is required")
    if not isolated_database():
        raise RuntimeError("Planner row security is required")
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=None if review else lifespan)
    app.state.trial_owner = None
    app.state.analytics = None
    if not review:
        if not re.fullmatch(
            r"https://[a-z0-9]{20}\.supabase\.co/?", settings.supabase_url
        ) or not re.fullmatch(r"sb_publishable_[A-Za-z0-9_-]+", settings.supabase_publishable_key):
            raise RuntimeError("A hosted Supabase URL and publishable key are required")
        origins = settings.cors_origins.split(",")
        if (
            settings.api_key
            or settings.cors_origin_regex
            or any(
                not re.fullmatch(r"https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?", origin.strip())
                for origin in origins
            )
        ):
            raise RuntimeError("Account deployments require exact HTTPS origins and no API_KEY")
        admin = UUID(os.environ["TIMEBOX_ADMIN_ACCOUNT_ID"])
        with get_engine().connect() as connection:
            if connection.scalar(select(Account.status).where(Account.id == admin)) != "active":
                raise RuntimeError("Verified active administrator required")
            if os.getenv("TIMEBOX_ENABLE_INVITATIONS") != "1":
                if connection.scalar(select(Account.id).where(Account.id != admin)) is not None:
                    raise RuntimeError("Owner-only trial requires a single account")
                app.state.trial_owner = admin
            else:
                include_signup_hook(app, os.getenv("SUPABASE_SIGNUP_HOOK_SECRET", ""))
        app.state.analytics = product_analytics.Destination.configured()
        if app.state.analytics:
            app.add_middleware(product_analytics.PlatformContext, destination=app.state.analytics)
    app.add_middleware(CORSMiddleware, **cors_middleware_options(settings))
    app.dependency_overrides[get_db] = account_db

    @app.exception_handler(AccessDenied)
    async def denied(request, exc):
        return JSONResponse({"detail": "Access denied"}, status_code=403)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/planner/health")
    def planner_health(db: Session = Depends(get_db)):
        zone = reporting_settings(db, settings).app_timezone
        return {"status": "ok", "today": today_in_tz(zone).isoformat(), "timezone": zone}

    @app.get("/ready")
    def ready():
        if not isolated_database():
            raise HTTPException(503, "Not ready")
        return health()

    @app.post("/auth/session")
    def session(
        body: SignIn, identity: GoogleIdentity = Depends(interactive_identity)
    ) -> dict[str, UUID | str | bool]:
        try:
            get_zone(body.timezone)
        except (ValueError, ZoneInfoNotFoundError) as error:
            raise HTTPException(422, "Invalid timezone") from error
        engine = get_engine()
        with Session(engine) as db:
            with db.begin():
                existing = db.execute(
                    select(Account.id, Account.status).where(
                        Account.supabase_id == identity.supabase_id,
                        Account.google_subject == identity.subject,
                    )
                ).one_or_none()
                if app.state.trial_owner and (not existing or existing.id != app.state.trial_owner):
                    raise AccessDenied
                if existing and existing.status == "pending_deletion":
                    raise HTTPException(403, "Account pending deletion")
            try:
                owner = sign_in(db, identity, body.timezone)
            except IntegrityError as error:
                raise AccessDenied from error
        with planner_session(engine, owner) as db:
            timezone = reporting_settings(db, settings).app_timezone
        profile = {"email": identity.email}
        if identity.name:
            profile["name"] = identity.name
        product_analytics.publish(owner, [("session_started", {"$set": profile})])
        result = {"account_id": owner, "timezone": timezone}
        if product_analytics.enabled(owner):
            result["analytics"] = True
        return result

    @app.post("/analytics/screen")
    def screen_viewed(page: str, owner: UUID = Depends(interactive_owner)):
        if page not in {"day", "battle_plan", "chronicle", "trends", "habits", "recurring", "goals",
                        "assistant", "change_history", "task_types", "settings"}:
            raise HTTPException(422, "Unknown screen")
        product_analytics.publish(owner, [("screen_viewed", {"screen": page})])
        return {"ok": True}

    for router in (
        change_history.router,
        days.router,
        task_types.router,
        task_type_recommendations.router,
        battle_plan.router,
        recurring.router,
        habits.router,
        time_goals.router,
        actual_blocks.router,
        actual_blocks.planned_router,
        activity.router,
        trends.router,
    ):
        app.include_router(
            router, dependencies=[Depends(guard_legacy_actual_writes), Depends(change_history.track_writes)]
        )
    if not review and os.getenv("TIMEBOX_BATTLE_PLAN_SYNC", "1") == "1":
        from app.api.routes.battle_plan_sync import router as sync_router

        with get_engine().connect() as connection:
            if not sync_installed(connection):
                raise RuntimeError("Install account-isolated Battle Plan sync before enabling it")
        app.state.battle_plan_writes = os.getenv("TIMEBOX_BATTLE_PLAN_WRITES", "1") == "1"
        app.include_router(sync_router, prefix="/sync")
    include_account_controls(app, interactive_owner, interactive_identity)
    include_mcp_auth(app, interactive_owner, recent_owner, interactive_identity)
    google_calendar.include_account_calendar(app, planner_owner)
    from app.api.routes.device_inference import run
    app.add_api_websocket_route("/assistant/device-turn", run, dependencies=[Depends(assistant_scope)])
    for router in (assistant.router, assistant_domain.router):
        app.include_router(router, dependencies=[Depends(assistant_scope)])
    return app
