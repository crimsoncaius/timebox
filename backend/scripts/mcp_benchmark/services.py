"""Benchmark databases and the processes that serve each case."""

from __future__ import annotations

import os
import re
import secrets
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from scripts.mcp_benchmark.clock import REPO_ROOT, Anchor

BACKEND_DIR = REPO_ROOT / "backend"
PLUGIN_DIR = REPO_ROOT / "plugins" / "timebox"
ADMIN_URL = os.environ.get("MCP_BENCHMARK_PG", "postgresql://127.0.0.1:5432/postgres")
NAME = re.compile(r"^timebox_bench_[a-z0-9_]{1,50}$")
BENCHMARK_TOKEN = secrets.token_urlsafe(32)


def database_url(name: str) -> str:
    return make_url(ADMIN_URL).set(database=name).render_as_string(hide_password=False)


def _admin(statement: str, **params):
    engine = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as connection:
            result = connection.execute(text(statement), params)
            return result.fetchall() if result.returns_rows else []
    finally:
        engine.dispose()


def _checked(name: str) -> str:
    if not NAME.match(name):
        raise ValueError(f"Benchmark databases are named timebox_bench_*: {name!r}")
    return name


def database_exists(name: str) -> bool:
    return bool(_admin("SELECT 1 FROM pg_database WHERE datname = :name", name=_checked(name)))


def create_database(name: str, template: str | None = None) -> None:
    clause = f' TEMPLATE "{_checked(template)}"' if template else ""
    _admin(f'CREATE DATABASE "{_checked(name)}"{clause}')


def drop_database(name: str) -> None:
    _admin(f'DROP DATABASE IF EXISTS "{_checked(name)}" WITH (FORCE)')


def list_databases(prefix: str = "timebox_bench_") -> list[str]:
    rows = _admin("SELECT datname FROM pg_database WHERE datname LIKE :p ORDER BY datname", p=prefix + "%")
    return [row[0] for row in rows]


def migrate(name: str, log: Path) -> None:
    env = {**os.environ, "DATABASE_URL": database_url(name)}
    with log.open("ab") as out:
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=BACKEND_DIR, env=env, stdout=out, stderr=subprocess.STDOUT, check=True,
        )


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class Service:
    """A child process with its own log, stopped with its whole process group."""

    def __init__(self, name: str, command: list[str], *, env: dict, cwd: Path, log: Path):
        self.name, self.log = name, log
        self.output = log.open("ab")
        self.process = subprocess.Popen(
            command, cwd=cwd, env=env, stdout=self.output, stderr=subprocess.STDOUT, start_new_session=True
        )

    def wait_until(self, ready, timeout: float = 60) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError(f"{self.name} exited with {self.process.returncode}; see {self.log}")
            try:
                if ready():
                    return
            except (httpx.HTTPError, OSError):
                pass
            time.sleep(0.25)
        raise TimeoutError(f"{self.name} was not ready after {timeout}s; see {self.log}")

    def stop(self) -> None:
        if self.process.poll() is None:
            try:
                os.killpg(self.process.pid, 15)
                self.process.wait(timeout=10)
            except (ProcessLookupError, subprocess.TimeoutExpired):
                try:
                    os.killpg(self.process.pid, 9)
                except ProcessLookupError:
                    pass
        self.output.close()


def start_backend(name: str, anchor: Anchor, log: Path) -> tuple[Service, str]:
    """Serve the database with the backend clock pinned to the anchor, still ticking."""

    port = free_port()
    env = {
        **os.environ,
        "DATABASE_URL": database_url(name),
        "APP_TIMEZONE": anchor.timezone,
        "ACTIVITY_TRACKING_DEV": "true",
        "API_KEY": "",
        "TIMEBOX_MCP_BENCHMARK_TOKEN": BENCHMARK_TOKEN,
    }
    command = [
        sys.executable, "-m", "scripts.mcp_benchmark.pinned_backend",
        "--port", str(port), "--anchor", anchor.instant.isoformat(),
    ]
    service = Service(f"backend:{name}", command, env=env, cwd=BACKEND_DIR, log=log)
    url = f"http://127.0.0.1:{port}"
    try:
        service.wait_until(lambda: httpx.get(f"{url}/health", timeout=2).status_code == 200)
        health = httpx.get(f"{url}/health", timeout=5).json()
        if health["today"] != anchor.date.isoformat():
            raise RuntimeError(f"Backend reports today {health['today']}, expected {anchor.date}")
    except Exception:
        service.stop()
        raise
    return service, url


def start_mcp_server(api_url: str, log: Path) -> tuple[Service, str]:
    """Run the plugin's MCP server from its locked environment over local Streamable HTTP."""

    port = free_port()
    env = {
        **os.environ,
        "TIMEBOX_API_URL": api_url,
        "TIMEBOX_API_KEY": "",
        "TIMEBOX_MCP_MODE": "benchmark",
        "TIMEBOX_MCP_BENCHMARK_TOKEN": BENCHMARK_TOKEN,
    }
    command = [
        "uv", "run", "--isolated", "--frozen", "--directory", str(PLUGIN_DIR),
        "server.py", "--transport", "local-http", "--port", str(port),
    ]
    service = Service("mcp-server", command, env=env, cwd=PLUGIN_DIR, log=log)

    def listening():
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True

    try:
        service.wait_until(listening, timeout=120)
    except Exception:
        service.stop()
        raise
    return service, f"http://127.0.0.1:{port}/mcp"
