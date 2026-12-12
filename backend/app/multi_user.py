from uuid import UUID
from zoneinfo import ZoneInfoNotFoundError

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.activity_gate import guard_legacy_actual_writes
from app.api.routes import (
    activity,
    actual_blocks,
    battle_plan,
    change_history,
    days,
    habits,
    recurring,
    task_type_recommendations,
    task_types,
    time_goals,
    trends,
)
from app.core.config import get_settings
from app.core.cors import cors_middleware_options
from app.core.time import get_zone, today_in_tz
from app.db.ownership import PLANNER_ISOLATED
from app.db.session import get_db, get_engine, request_admission
from app.models.account import Account
from app.services.accounts import AccessDenied, GoogleIdentity, planner_session, sign_in
from app.services.reporting import reporting_settings
from app.services.supabase_auth import authenticate_google


class SignIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    timezone: str = Field(min_length=1, max_length=128)


def google_identity(credentials: HTTPAuthorizationCredentials | None = Depends(HTTPBearer(auto_error=False))):
    settings = get_settings()
    if credentials:
        try:
            return authenticate_google(
                credentials.credentials,
                url=settings.supabase_url,
                publishable_key=settings.supabase_publishable_key,
            )
        except AccessDenied:
            pass
    raise HTTPException(401, "Sign in required", headers={"WWW-Authenticate": "Bearer"})


def account_db(request: Request, identity: GoogleIdentity = Depends(google_identity)):
    with request_admission(request, get_engine()) as connection:
        with connection.begin():
            owner = connection.scalar(
                select(Account.id).where(
                    Account.supabase_id == identity.supabase_id,
                    Account.google_subject == identity.subject,
                    Account.status == "active",
                )
            )
        if owner is None:
            raise AccessDenied
        with planner_session(connection, owner) as db:
            yield db


def isolated_database() -> bool:
    engine = get_engine()
    if engine.dialect.name != "postgresql":
        return False
    try:
        with engine.connect() as connection:
            return connection.scalar(select(PLANNER_ISOLATED)) is True
    except SQLAlchemyError:
        return False


def create_app() -> FastAPI:
    settings = get_settings()
    if not settings.supabase_url or not settings.supabase_publishable_key:
        raise RuntimeError("Supabase authentication is required")
    if not isolated_database():
        raise RuntimeError("Planner row security is required")
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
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
    def session(body: SignIn, identity: GoogleIdentity = Depends(google_identity)) -> dict[str, UUID | str]:
        try:
            get_zone(body.timezone)
        except (ValueError, ZoneInfoNotFoundError) as error:
            raise HTTPException(422, "Invalid timezone") from error
        engine = get_engine()
        with Session(engine) as db:
            try:
                owner = sign_in(db, identity, body.timezone)
            except IntegrityError as error:
                raise AccessDenied from error
        with planner_session(engine, owner) as db:
            return {"account_id": owner, "timezone": reporting_settings(db, settings).app_timezone}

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
        app.include_router(router, dependencies=[Depends(guard_legacy_actual_writes), Depends(change_history.track_writes)])
    return app
