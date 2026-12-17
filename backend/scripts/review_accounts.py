"""Launch an empty loopback planner using the two existing auth-proof test users."""

import json
import os
import subprocess
from uuid import uuid4

import sqlalchemy as sa
import uvicorn

from app.core.config import get_settings
from app.core.time import utc_now
from app.db.session import get_engine
from app.models.account import Account, Invitation
from app.multi_user import create_app
from scripts.account_cutover import rehearse
from scripts.check_account_cutover import disposable_database, grant_runtime

PROJECT = "eknjvuqvhktvzjfhuxpq"
API_PORT = 18053


def cli(*args):
    return json.loads(subprocess.check_output(["supabase", *args, "--remote=" + PROJECT, "-o", "json"]))


def main():
    rows = cli(
        "db",
        "query",
        "--yes",
        """
        BEGIN READ ONLY;
        SELECT lower(email) AS email FROM auth.users
        WHERE email_confirmed_at IS NOT NULL AND raw_app_meta_data->>'provider' = 'google'
    """,
    )["rows"]
    if len(rows) != 2:
        raise RuntimeError("Expected exactly two Google test accounts")
    settings = get_settings()
    settings.supabase_url = f"https://{PROJECT}.supabase.co"
    settings.supabase_publishable_key = next(
        entry["api_key"] for entry in cli("projects", "api-keys") if entry["type"] == "publishable"
    )
    settings.cors_origins = "http://127.0.0.1:4174"
    settings.cors_origin_regex = None
    settings.google_client_id = settings.google_client_secret = None
    settings.google_redirect_uri = settings.google_token_key = None
    settings.jev_api_key = None
    settings.openrouter_api_key = None
    settings.openai_api_key = None
    settings.subq_api_key = None
    os.environ.update(
        TIMEBOX_OAUTH_ISSUER=f"http://127.0.0.1:{API_PORT}",
        TIMEBOX_MCP_PUBLIC_URL="http://127.0.0.1:8765/mcp",
        TIMEBOX_MCP_CONSENT_URL="http://127.0.0.1:4174/",
        TIMEBOX_MCP_REDIRECT_URIS="",
    )
    with disposable_database() as (admin, runtime):
        owner, provider = uuid4(), uuid4()
        with admin.begin() as connection:
            connection.execute(
                sa.insert(Account).values(
                    id=owner,
                    supabase_id=provider,
                    google_subject="fixture",
                    email="fixture@example.invalid",
                    created_at=utc_now(),
                )
            )
            grant_runtime(connection)
        rehearse(admin, owner, provider, "fixture")
        with admin.begin() as connection:
            connection.execute(sa.insert(Invitation), [dict(row, issued_at=utc_now()) for row in rows])
        settings.database_url = runtime.url.render_as_string(hide_password=False)
        get_engine.cache_clear()
        app = create_app(review=True)
        if os.getenv("TIMEBOX_BATTLE_PLAN_SYNC", "1") == "1":
            from app.api.routes.battle_plan_sync import router
            from scripts.install_battle_plan_sync import install_schema

            install_schema(admin)
            app.state.battle_plan_writes = os.getenv("TIMEBOX_BATTLE_PLAN_WRITES", "1") == "1"
            app.include_router(router, prefix="/sync")
        web = subprocess.Popen(
            ["node_modules/.bin/vite", "--mode", "multi-user", "--host", "127.0.0.1", "--port", "4174"],
            cwd="../frontend",
            env={
                **os.environ,
                "VITE_API_BASE_URL": "/api",
                "VITE_API_PROXY_TARGET": f"http://127.0.0.1:{API_PORT}",
                "VITE_SUPABASE_URL": settings.supabase_url,
                "VITE_SUPABASE_PUBLISHABLE_KEY": settings.supabase_publishable_key,
            },
        )
        try:
            uvicorn.run(app, host="127.0.0.1", port=API_PORT, access_log=False)
        finally:
            web.terminate()
            web.wait()


if __name__ == "__main__":
    main()
