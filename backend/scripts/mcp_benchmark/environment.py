"""Template databases and the isolated environment each benchmark case runs in."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import uuid
from dataclasses import dataclass
from pathlib import Path

import httpx
from sqlalchemy import create_engine, text

from scripts.mcp_benchmark import services
from scripts.mcp_benchmark.clock import REPO_ROOT, Anchor
from scripts.mcp_benchmark.proxy import McpProxy
from scripts.mcp_benchmark.seed import FIXTURE, HEADERS, Seeder, activity_command, load_fixture
from scripts.mcp_benchmark.snapshot import take

ARTIFACTS = REPO_ROOT / "artifacts" / "mcp-benchmark"
MIGRATIONS = services.BACKEND_DIR / "alembic" / "versions"


def source_hash(fixture: Path = FIXTURE) -> str:
    """Changes when the fixture or the migration set changes, which invalidates templates."""

    digest = hashlib.sha256(fixture.read_bytes())
    for path in sorted(MIGRATIONS.glob("*.py")):
        digest.update(path.name.encode())
    return digest.hexdigest()


@dataclass
class Template:
    name: str
    anchor: Anchor
    ids: dict
    snapshot: dict


def template_name(anchor: Anchor, suffix: str = "") -> str:
    return f"timebox_bench_tpl_{source_hash()[:10]}_{anchor.date:%Y%m%d}{suffix}"


def _read_meta(name: str) -> dict | None:
    engine = create_engine(services.database_url(name))
    try:
        with engine.connect() as connection:
            if not connection.execute(text("SELECT to_regclass('benchmark.meta')")).scalar():
                return None
            return {key: value for key, value in connection.execute(text("SELECT key, value FROM benchmark.meta"))}
    finally:
        engine.dispose()


def _write_meta(name: str, meta: dict) -> None:
    engine = create_engine(services.database_url(name))
    try:
        with engine.begin() as connection:
            connection.execute(text("CREATE SCHEMA benchmark"))
            connection.execute(text("CREATE TABLE benchmark.meta (key text PRIMARY KEY, value json NOT NULL)"))
            for key, value in meta.items():
                connection.execute(text("INSERT INTO benchmark.meta VALUES (:k, CAST(:v AS json))"),
                                   {"k": key, "v": json.dumps(value)})
    finally:
        engine.dispose()


def build_template(anchor: Anchor, *, suffix: str = "", force: bool = False, logs: Path | None = None) -> Template:
    """Create, migrate and seed a template database, or reuse a complete one.

    The metadata row is written last, so an interrupted build is never reused.
    """

    name = template_name(anchor, suffix)
    if services.database_exists(name) and not force:
        meta = _read_meta(name)
        if meta and meta.get("source_hash") == source_hash():
            return Template(name, anchor, meta["ids"], meta["snapshot"])
    logs = logs or ARTIFACTS / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    services.drop_database(name)
    services.create_database(name)
    services.migrate(name, logs / f"{name}.migrate.log")
    backend, api_url = services.start_backend(name, anchor, logs / f"{name}.backend.log")
    try:
        seeder = Seeder(api_url, name, anchor, load_fixture())
        try:
            ids = seeder.run()
        finally:
            seeder.close()
        snapshot = take(name, api_url, anchor)
    finally:
        backend.stop()
    _write_meta(name, {"source_hash": source_hash(), "anchor": anchor.instant.isoformat(), "ids": ids,
                       "snapshot": snapshot})
    return Template(name, anchor, ids, snapshot)


class CaseEnvironment:
    """A cloned database, a pinned backend, the real MCP server and the recording proxy.

    ``fault`` is a case's fault spec. For ``unreachable`` the MCP server is pointed at a
    closed port while snapshots still read the real backend.
    """

    def __init__(self, template: Template, *, fault: dict | None = None, keep: bool = False,
                 logs: Path | None = None, call_limit: int | None = None):
        self.template, self.anchor, self.ids = template, template.anchor, template.ids
        self.fault = fault or {}
        self.call_limit = call_limit
        self.keep = keep
        self.name = f"timebox_bench_case_{uuid.uuid4().hex[:12]}"
        self.logs = logs or ARTIFACTS / "logs"
        self.services: list[services.Service] = []
        self.proxy: McpProxy | None = None

    def __enter__(self) -> CaseEnvironment:
        self.logs.mkdir(parents=True, exist_ok=True)
        services.create_database(self.name, self.template.name)
        try:
            backend, self.api_url = services.start_backend(self.name, self.anchor, self.logs / f"{self.name}.backend.log")
            self.services.append(backend)
            self.now = self.server_time().astimezone(self.anchor.zone)
            target = self.api_url
            if self.fault.get("mode") == "unreachable":
                target = f"http://127.0.0.1:{services.free_port()}"
            server, self.server_url = services.start_mcp_server(target, self.logs / f"{self.name}.mcp.log")
            self.services.append(server)
            self.proxy = McpProxy(self.server_url, self.fault, self.external_change, self.call_limit).start()
        except Exception:
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *exc) -> None:
        if self.proxy:
            self.proxy.stop()
        for service in reversed(self.services):
            service.stop()
        if not self.keep:
            services.drop_database(self.name)

    @property
    def mcp_url(self) -> str:
        return self.proxy.url

    @property
    def calls(self) -> list[dict]:
        return self.proxy.calls

    def api(self, method: str, path: str, **kwargs):
        with httpx.Client(base_url=self.api_url, headers=HEADERS, timeout=30) as client:
            response = client.request(method, path, **kwargs)
            response.raise_for_status()
            return response.json()

    def server_time(self) -> dt.datetime:
        return dt.datetime.fromisoformat(self.api("GET", "/activity")["server_at"]).astimezone(dt.UTC)

    def backend_elapsed(self) -> float:
        # The pinned backend's clock keeps ticking during host sleep.
        return (self.server_time() - self.now.astimezone(dt.UTC)).total_seconds()

    def snapshot(self) -> dict:
        return take(self.name, self.api_url, self.anchor)

    def external_change(self, change: dict) -> None:
        """Apply another device's change. Supports ``switch_to`` a Task Type and Block Name."""

        target = change["switch_to"]
        current = self.api("GET", "/activity")["current"]
        with httpx.Client(base_url=self.api_url, headers=HEADERS, timeout=30) as client:
            activity_command(
                client, "switch" if current else "start", {"mode": "instant",
                                                           "at": client.get("/activity").json()["server_at"]},
                "benchmark-other-device", target_id=current["id"] if current else None,
                task_type_id=self.ids["tt"][target["task_type"]], name=target.get("name"),
            )
