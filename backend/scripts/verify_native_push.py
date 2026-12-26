"""Run a disposable account API for native push. Default to an offline rehearsal."""

import argparse
import asyncio
import datetime as dt
import os
import re
import shutil
import signal
import subprocess
import tempfile
from contextlib import asynccontextmanager, contextmanager
from dataclasses import replace
from pathlib import Path
from queue import Empty, Queue
from unittest.mock import patch
from uuid import uuid4

ANDROID = ("TIMEBOX_FCM_CREDENTIALS",)
IOS = ("TIMEBOX_APNS_KEY", "TIMEBOX_APNS_KEY_ID", "TIMEBOX_APNS_TEAM_ID")
REVIEW = {"TIMEBOX_APNS_SANDBOX": "1", "TIMEBOX_APNS_TOPIC": "com.timebox.ios.review"}
ANSWER = "Your native push test is complete."
AUTH = ("TIMEBOX_PUSH_TEST_PROJECT", "TIMEBOX_PUSH_TEST_PUBLISHABLE_KEY", "TIMEBOX_PUSH_TEST_EMAIL")


def environment(live, source):
    # Allowlist before importing the application. In particular, never inherit a
    # database URL, model configuration, analytics destination or Web Push keys.
    env = {key: source[key] for key in ("PATH", "HOME", "PG_BIN") if key in source}
    env.update(TIMEBOX_ASSISTANT_PUSH="1", TIMEBOX_NOTIFICATION_CENTRE="1")
    if not live:
        # Exercise configured() without providing anything a transport can use.
        env.update(REVIEW)
        env.update(dict.fromkeys(ANDROID + IOS, "offline"))
        return env

    if any(source.get(name) == "0" for name in ("TIMEBOX_ASSISTANT_PUSH", "TIMEBOX_NOTIFICATION_CENTRE")):
        raise ValueError("Live delivery is disabled in the launch environment.")
    names = AUTH + {"android": ANDROID, "ios": IOS, "both": ANDROID + IOS}[live]
    missing = [key for key in names if not source.get(key, "").strip()]
    if missing:
        raise ValueError("Missing test settings: " + ", ".join(missing))
    if not re.fullmatch("[a-z0-9]{20}", source["TIMEBOX_PUSH_TEST_PROJECT"]) or not re.fullmatch(
        "sb_publishable_[A-Za-z0-9_-]+", source["TIMEBOX_PUSH_TEST_PUBLISHABLE_KEY"]
    ):
        raise ValueError("Expected a staging Supabase project reference and publishable key.")
    if not re.fullmatch(r"[^@\s]+@[^@\s]+", source["TIMEBOX_PUSH_TEST_EMAIL"]):
        raise ValueError("TIMEBOX_PUSH_TEST_EMAIL must name one staging tester.")
    if live != "android":
        for key, value in REVIEW.items():
            if source.get(key, value) != value:
                raise ValueError(f"{key} must match the sandbox Timebox Review build.")
        env.update(REVIEW)
    for key in names:
        if key in ("TIMEBOX_FCM_CREDENTIALS", "TIMEBOX_APNS_KEY"):
            path = Path(source[key])
            if not path.is_absolute() or not path.is_file() or not os.access(path, os.R_OK):
                raise ValueError(f"{key} must point to a readable file using an absolute path.")
        env[key] = source[key]
    return env


@contextmanager
def postgres():
    # Keep even the Postgres subprocesses outside the provider environment.
    env = {"PATH": os.environ["PATH"], "LC_ALL": "C"}
    hint = "Set PG_BIN to the bin directory of a local PostgreSQL 15 or later installation."
    try:
        binaries = Path(
            os.getenv("PG_BIN")
            or subprocess.check_output(["pg_config", "--bindir"], env=env, text=True).strip()
        )
        version = subprocess.check_output([binaries / "initdb", "--version"], env=env, text=True)
    except (OSError, subprocess.CalledProcessError):
        raise SystemExit(hint) from None
    if not (major := re.search(r"\b(\d+)\.", version)) or int(major[1]) < 15:
        raise SystemExit(hint)
    root = Path(tempfile.mkdtemp(prefix="timebox-push-", dir="/tmp"))
    data = root / "db"

    def run(program, *args):
        subprocess.run(
            [binaries / program, "-D", data, *args], env=env, check=True, stdout=subprocess.DEVNULL
        )

    try:
        run("initdb", "--auth-host=reject", "--auth-local=trust", "--username=timebox", "--encoding=UTF8")
        run("pg_ctl", "-l", root / "postgres.log", "-o", f"-h '' -k {root}", "-w", "start")
        os.environ["PGPASSFILE"] = str(root / "unused")
        yield f"postgresql://timebox@/postgres?host={root}"
    finally:
        if (data / "postmaster.pid").exists():
            run("pg_ctl", "-m", "fast", "-w", "stop")
        shutil.rmtree(root)


@asynccontextmanager
async def delivery_worker(app):
    from app.ai import providers
    from app.api.routes import assistant
    from app.services.assistant_delivery import dispatch
    from app.services.command_worker import recover

    # Give testers time to background the app. The command queue and persisted
    # answer are real, but the prompt never needs to leave this process.
    async def scripted_answer(body, *args, ambient_screen=None, **kwargs):
        # The Day microphone opens Ambient. Route it to the same scripted
        # answer as Conversation before either path can select a provider.
        if ambient_screen:
            yield (
                "owner",
                {
                    "page": "internal",
                    "origin_page": ambient_screen["page"],
                    "run_id": str(body.run_id),
                    "attempt_id": str(uuid4()),
                },
            )
        await asyncio.sleep(12 if os.getenv("TIMEBOX_PUSH_TEST_PROJECT") else 1)
        yield "text_delta", {"text": ANSWER}

    with (
        patch.object(providers, "chat_ready", lambda: True),
        patch.object(assistant, "response_events", scripted_answer),
    ):
        async with asyncio.TaskGroup() as tasks:
            worker = tasks.create_task(dispatch())
            recovery = tasks.create_task(recover(accounts=True))
            try:
                yield
            finally:
                worker.cancel()
                recovery.cancel()


def account_app(url, emails):
    import sqlalchemy as sa
    from alembic.config import Config
    from fastapi import APIRouter

    from alembic import command
    from app.core.config import get_settings
    from app.db.session import get_engine
    from app.multi_user import create_app
    from scripts.dev_accounts import configure_battle_plan_sync, prepare_invitations

    settings = get_settings()
    settings.database_url = url
    settings.supabase_url = f"https://{os.getenv('TIMEBOX_PUSH_TEST_PROJECT', 'offline')}.supabase.co"
    settings.supabase_publishable_key = os.getenv("TIMEBOX_PUSH_TEST_PUBLISHABLE_KEY", "offline")
    settings.cors_origins = ""
    command.upgrade(Config("alembic.ini"), "head")
    admin = sa.create_engine(url, hide_parameters=True)
    try:
        with admin.begin() as conn:
            conn.exec_driver_sql("CREATE ROLE planner LOGIN NOBYPASSRLS")
        prepare_invitations(admin, emails)
        settings.database_url = str(admin.url.set(username="planner"))
        get_engine.cache_clear()
        app = create_app(review=True)
        configure_battle_plan_sync(app, admin)
        # Let FastAPI compose the workers with the planner cache and change listener.
        app.include_router(APIRouter(lifespan=delivery_worker))
        return app
    finally:
        admin.dispose()


def check_offline(url):
    from fastapi.testclient import TestClient

    from app.services import assistant_push
    from scripts.dev_accounts import fixture_profiles

    profiles = fixture_profiles()
    app = account_app(url, [profiles[name].email for name in ("alice", "bob")])
    packets = Queue()

    def capture(packet):
        packets.put(packet)
        return "accepted"

    # These overrides exist only in the in-process test client. Never serve them.
    with patch.object(assistant_push, "send", capture), TestClient(app) as client:
        client.get("/ready").raise_for_status()
        for platform, name in (("android", "alice"), ("ios", "bob")):
            check_device(client, platform, profiles[name], packets)


def check_device(client, platform, profile, packets):
    from app.core.time import utc_now
    from app.multi_user import google_identity

    def receive():
        try:
            packet = packets.get(timeout=15)
        except Empty:
            raise RuntimeError("The delivery worker did not produce the expected packet.") from None
        if packet.platform != platform or packet.data["binding"] != device["binding"]:
            raise RuntimeError("Unexpected notification destination.")
        return packet.data

    def change(action, **fields):
        body = dict(device, action=action, **fields)
        return client.post("/assistant/delivery", json=body).raise_for_status().json()

    identity = replace(profile, authenticated_at=utc_now())
    client.app.dependency_overrides[google_identity] = lambda: identity
    client.post("/auth/session", json={"timezone": "UTC"}).raise_for_status()
    # Both signed clients load a planner window immediately after sign-in.
    response = client.post(
        "/sync/battle-plan/snapshot",
        params={"incremental": True},
        json={"revision": None, "window": True, "operations": []},
    )
    snapshot = response.raise_for_status().json()
    if not snapshot.get("token") or snapshot.get("tasks") is None:
        raise RuntimeError("Missing initial planner window.")

    device = dict(platform=platform, installation=str(uuid4()), binding=str(uuid4()))
    change("join")
    if not change("enable", address={"token": "a" * 64})["subscribed"]:
        raise RuntimeError("Offline registration failed.")

    other = dict(platform="web", installation=str(uuid4()), binding=str(uuid4()))
    origin = {"X-Timebox-Installation": device["installation"]}
    reader = {"X-Timebox-Installation": other["installation"]}
    for page, capabilities in (("assistant", ["internal_v1"]), ("day", ["ambient_v1", "day_actions_v1"])):
        key = str(uuid4())
        client.post(
            "/assistant/commands",
            headers=origin,
            json={
                "run_id": key,
                "message": "Test push",
                "screen": {"page": page},
                "capabilities": capabilities,
            },
        ).raise_for_status()
        change("away")
        answer = receive()
        result = client.get(f"/assistant/commands/{key}").raise_for_status().json()
        if (
            answer["id"] != key
            or answer["text"] != "Your Assistant result is ready."
            or result["answer"] != ANSWER
        ):
            raise RuntimeError(f"Missing background Assistant result from {page}.")
        client.post("/assistant/delivery", json=dict(other, action="join")).raise_for_status()
        client.post(
            "/assistant/notifications",
            headers=reader,
            json={"action": "read", "items": [{"id": key, "version": answer["version"]}]},
        ).raise_for_status()
        withdrawn = receive()
        if not withdrawn["withdraw"] or withdrawn["id"] != key:
            raise RuntimeError("Missing Assistant withdrawal.")
        inbox = client.get("/assistant/notifications", headers=origin).raise_for_status().json()
        if [row["unread"] for row in inbox["items"] if row["id"] == key] != [False]:
            raise RuntimeError("Read state did not reach the originating phone.")
        client.post("/assistant/delivery", json=dict(other, action="away")).raise_for_status()
        change("away")

    reminder = {"title": "Test reminder", "reminder_at": (utc_now() + dt.timedelta(seconds=1)).isoformat()}
    task = client.post("/tasks", json=reminder).raise_for_status().json()
    changed = client.get("/sync/battle-plan/changes", params={"revision": snapshot["revision"]})
    if changed.raise_for_status().json() is not True:
        raise RuntimeError("Planner did not report the new reminder task.")
    data = receive()
    if data["text"] != "Task reminder.":
        raise RuntimeError("Unexpected reminder preview.")
    path = f"/tasks/{task['id']}"
    if client.get(path).raise_for_status().json()["reminder_delivered_at"]:
        raise RuntimeError("Provider acceptance counted as display.")
    change("display", id=data["id"], version=data["version"])
    if not client.get(path).raise_for_status().json()["reminder_delivered_at"]:
        raise RuntimeError("Missing display acknowledgement.")
    print(
        f"{platform} offline planner sync, registration, background answer, withdrawal and reminder display passed.",
        flush=True,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--live", choices=["android", "ios", "both"], help="Serve signed Review clients with real push."
    )
    parser.add_argument("--port", type=int, default=18569, help="Loopback API port for --live.")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("Invalid port.")
    try:
        env = environment(args.live, os.environ)
    except ValueError as exc:
        parser.error(str(exc))
    os.environ.clear()
    os.environ.update(env)
    # Restrict this CLI process to its explicit settings, even with backend/.env present.
    from app.core.config import Settings

    Settings.model_config["env_file"] = None
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    with postgres() as url:
        if not args.live:
            check_offline(url)
            return

        import uvicorn

        from app.services import assistant_push

        app = account_app(url, [os.environ["TIMEBOX_PUSH_TEST_EMAIL"].lower()])
        send = assistant_push.send

        def report(packet):
            result = send(packet)
            print(
                f"{packet.platform} {'withdrawal' if packet.data['withdraw'] else 'push'} {result}",
                flush=True,
            )
            return result

        print(f"Live native push enabled for {args.live}. Sign in after startup.", flush=True)
        with patch.object(assistant_push, "send", report):
            uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
