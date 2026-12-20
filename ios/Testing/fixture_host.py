"""Shared loopback-only process setup for scripted iPhone Dev fixtures."""

import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path

import httpx

BACKEND = Path(__file__).resolve().parents[2] / "backend"
HOST = "127.0.0.1"


def check_port(port: int):
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((HOST, port))
        except OSError:
            raise SystemExit(f"Port {port} unavailable. Leave the existing service running.") from None


def only_loopback(event, args):
    # The Dev database runs on a separate loopback port. No fallback model or
    # telemetry exporter should ever contact an external provider.
    if event == "socket.getaddrinfo" and args[0] not in (None, HOST, "::1", "localhost"):
        raise PermissionError("Fixture cannot resolve external hosts")
    if event == "socket.connect" and isinstance(args[1], tuple) and args[1][0] not in (HOST, "::1"):
        raise PermissionError("Fixture requires loopback")


def prepare_fixture(port: int, **environment: str):
    """Run in the child only, before the first backend import."""
    check_port(port)
    # Never pull an image as a side effect of a test.
    subprocess.run(
        ["docker", "image", "inspect", "postgres:17-alpine"], stdout=subprocess.DEVNULL, check=True
    )
    os.chdir(BACKEND)
    sys.path.insert(0, str(BACKEND))
    sys.addaudithook(only_loopback)
    os.environ.update(
        DATABASE_URL="sqlite:///:memory:",
        TIMEBOX_BATTLE_PLAN_SYNC="1",
        TIMEBOX_BATTLE_PLAN_WRITES="1",
        OPENAI_API_KEY="",
        OPENROUTER_API_KEY="",
        SUBQ_API_KEY="",
        JEV_API_KEY="",
        LOCAL_CHATGPT="false",
        ASSISTANT_TRACE_ENDPOINT="",
        ASSISTANT_POLICY_PATH="",
        LANGCHAIN_TRACING_V2="false",
        LANGSMITH_TRACING="false",
        **environment,
    )
    from app.core.config import Settings

    Settings.model_config["env_file"] = None


@contextmanager
def disposable_fixture(
    script: str, port: int, name: str, path: str, ready: Callable[[dict], bool], *args: str
):
    """Wait for the fixture's marker, then stop only this child and its database."""
    check_port(port)
    command = [sys.executable, str(Path(script).resolve()), *args]
    with subprocess.Popen(command, start_new_session=True) as server:
        try:
            deadline = time.monotonic() + 100
            with httpx.Client(base_url=f"http://{HOST}:{port}", trust_env=False, timeout=2) as client:
                while server.poll() is None and time.monotonic() < deadline:
                    try:
                        response = client.get(path)
                        if response.is_success and ready(response.json()):
                            break
                    except httpx.TransportError:
                        pass
                    time.sleep(0.25)
                else:
                    raise SystemExit(f"{name} fixture failed to start.")
            yield
        finally:
            if server.poll() is None:
                server.send_signal(signal.SIGINT)
            server.wait(timeout=60)
