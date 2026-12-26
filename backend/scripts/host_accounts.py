"""Serve account API and OAuth-protected MCP on one HTTPS origin."""

from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.db.session import get_engine
from app.multi_user import create_app
from app.release_schema import wait_for_schema


def attach_connector(app: FastAPI) -> FastAPI:
    from server import create_server

    connector = create_server(hosted=True, planner_app=app).streamable_http_app()
    api_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application):
        async with api_lifespan(application), connector.router.lifespan_context(connector):
            yield

    app.router.lifespan_context = lifespan
    app.mount("/", connector)
    return app


def create_host() -> FastAPI:
    # GitHub can start the API before the separate migration job has finished.
    # create_app still checks the role, forced row security and schema itself.
    wait_for_schema(get_engine())
    return attach_connector(create_app())
