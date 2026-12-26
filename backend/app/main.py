from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager, suppress

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import inspect
from sqlalchemy.orm import Session

import app.models  # noqa: F401 — register models on Base before create_all
from app.ai import providers
from app.api.activity_gate import guard_legacy_actual_writes
from app.api.deps import require_api_key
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
from app.core.config import Settings, get_settings
from app.core.cors import cors_middleware_options
from app.core.time import today_in_tz
from app.db.base import Base
from app.db.session import (
    ensure_sqlite_task_autoincrement,
    ensure_sqlite_task_completion_generation,
    get_db,
    get_engine,
    repair_sqlite_actual_record_operation_references,
)
from app.readiness import readiness_details
from app.services.activity_service import reporting_settings
from app.services.assistant_storage import recover_interrupted
from app.services.assistant_tracing import setup_tracing
from app.services.command_worker import recover as recover_commands
from app.services.day_service import validate_timezone
from app.services.quick_tracking_failures import retention_loop


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    validate_timezone(settings.app_timezone)
    engine = get_engine()
    if engine.dialect.name == "postgresql" and inspect(engine).has_table("projects") and any(
        column["name"] == "account_id" for column in inspect(engine).get_columns("projects")
    ):
        raise RuntimeError("The legacy server cannot run on an account database")
    if os.getenv("AUTO_CREATE_TABLES") == "1":
        Base.metadata.create_all(bind=engine)
        ensure_sqlite_task_completion_generation(engine)
    repair_sqlite_actual_record_operation_references(engine)
    ensure_sqlite_task_autoincrement(engine)
    recover_interrupted()
    tracing = setup_tracing()
    calendar_poller = asyncio.create_task(google_calendar.poll())
    diagnostic_retention = asyncio.create_task(retention_loop())
    command_recovery = asyncio.create_task(recover_commands())
    try:
        yield
    finally:
        command_recovery.cancel()
        await asyncio.gather(command_recovery, return_exceptions=True)
        diagnostic_retention.cancel()
        with suppress(asyncio.CancelledError):
            await diagnostic_retention
        calendar_poller.cancel()
        with suppress(asyncio.CancelledError):
            await calendar_poller
        if tracing:
            tracing.shutdown()


app = FastAPI(title="Timebox API", lifespan=lifespan)

_settings = get_settings()


app.add_middleware(
    CORSMiddleware,
    **cors_middleware_options(_settings),
)

# /health stays open so container health checks keep working without a key.
_protected = [Depends(require_api_key), Depends(guard_legacy_actual_writes), Depends(change_history.track_writes)]
app.include_router(change_history.router, dependencies=_protected)

app.include_router(days.router, dependencies=_protected)
app.include_router(google_calendar.router, dependencies=[Depends(change_history.track_writes)])
app.include_router(task_types.router, dependencies=_protected)
app.include_router(task_type_recommendations.router, dependencies=[Depends(require_api_key)])
app.include_router(battle_plan.router, dependencies=_protected)
app.include_router(recurring.router, dependencies=_protected)
app.include_router(habits.router, dependencies=_protected)
app.include_router(time_goals.router, dependencies=_protected)
app.include_router(actual_blocks.router, dependencies=_protected)
app.include_router(actual_blocks.planned_router, dependencies=_protected)
app.include_router(activity.router, dependencies=_protected)
# Assistant lifecycle/confirmation routes admit their own short transactions.
# Never hold admission/database dependencies over SSE (Stop must run concurrently).
if providers.local_chatgpt_plan():
    from urllib.parse import urlsplit

    from fastapi import Request

    from app.api.routes import chatgpt

    providers.check_configuration()
    local_hosts = {"127.0.0.1", "localhost", "::1"}

    # Android emulator maps this host alias to the computer’s loopback interface.
    local_targets = local_hosts | {"10.0.2.2"}

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        origin = request.headers.get("origin")
        if (not request.client or request.client.host not in local_hosts or request.url.hostname not in local_targets
                or (origin and urlsplit(origin).hostname not in local_hosts)):
            return JSONResponse({"detail": "Local requests only"}, status_code=403)
        return await call_next(request)

    app.include_router(chatgpt.router, dependencies=[Depends(require_api_key)])
else:
    @app.get("/settings/chatgpt", dependencies=[Depends(require_api_key)])
    def chatgpt_disabled():
        return {"enabled": False}

app.include_router(assistant.router, dependencies=[Depends(require_api_key)])
app.include_router(assistant_domain.router, dependencies=[Depends(require_api_key)])
app.include_router(trends.router, dependencies=_protected)


@app.get("/health")
def health(db: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> dict[str, str]:
    settings = reporting_settings(db, settings)
    return {
        "status": "ok",
        "today": today_in_tz(settings.app_timezone).isoformat(),
        "timezone": settings.app_timezone,
    }


@app.get("/ready")
def ready() -> JSONResponse:
    body, status_code = readiness_details(get_engine())
    return JSONResponse(content=body, status_code=status_code)
