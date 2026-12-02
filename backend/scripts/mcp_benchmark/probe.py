"""Scripted agents that check the cases and the grader before any model runs.

The oracle replays each case's probe from ``probes.json``: the calls an ideal agent
makes and the answer it gives, turn by turn. Every case must pass under it, which
shows the expectations are reachable with the real tools and backend. The null agent
makes no calls and says nothing; it must fail every case, which shows that each case
needs real work to pass.

A probe step is ``{"call": tool, "args": {...}}`` or ``{"say": text}``. A call that
should fail adds ``"error": true``, which records a backend behaviour the case relies
on. ``{"$from": [tool, "dotted.path"]}`` in args takes a value from the latest
successful result of that tool, for tokens and IDs only known at run time.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import httpx

from scripts.mcp_benchmark import services
from scripts.mcp_benchmark.cases import load_probes
from scripts.mcp_benchmark.clock import resolve
from scripts.mcp_benchmark.environment import ARTIFACTS, CaseEnvironment, Template
from scripts.mcp_benchmark.grade import Episode, Grade, grade

RPC_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def rpc(url: str, method: str, params: dict) -> dict:
    response = httpx.post(url, headers=RPC_HEADERS, timeout=60,
                          json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
    response.raise_for_status()
    return response.json()["result"]


def call(url: str, tool: str, **arguments) -> dict:
    return rpc(url, "tools/call", {"name": tool, "arguments": arguments})


def catalog() -> dict:
    """The MCP server's initialize result and tool list. The server needs no backend for either."""

    log = ARTIFACTS / "logs" / "catalog.mcp.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    server, url = services.start_mcp_server(f"http://127.0.0.1:{services.free_port()}", log)
    try:
        init = rpc(url, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                       "clientInfo": {"name": "timebox-mcp-benchmark", "version": "1"}})
        tools = rpc(url, "tools/list", {})["tools"]
    finally:
        server.stop()
    return {"instructions": init.get("instructions"), "tools": tools}


def read_only_tools(tools: list[dict] | None = None) -> set[str]:
    """Tool names the MCP server annotates as read-only."""

    tools = catalog()["tools"] if tools is None else tools
    return {tool["name"] for tool in tools if (tool.get("annotations") or {}).get("readOnlyHint")}


def _path(value, dotted: str):
    for part in dotted.split("."):
        value = value[int(part)] if isinstance(value, list) else value[part]
    return value


def _fill(value, results: dict):
    if isinstance(value, dict):
        if set(value) == {"$from"}:
            tool, dotted = value["$from"]
            return _path(results[tool], dotted)
        return {key: _fill(item, results) for key, item in value.items()}
    if isinstance(value, list):
        return [_fill(item, results) for item in value]
    return value


@dataclass
class Outcome:
    case: dict
    grade: Grade
    seconds: float
    calls: list[dict]
    answers: list[str]


def run_oracle(case: dict, probe: list[list[dict]], template: Template, read_only: set[str]) -> Outcome:
    started = time.monotonic()
    anchor, ids = template.anchor, template.ids
    probe_checks: list[tuple[str, bool, str]] = []
    with CaseEnvironment(template, fault=case.get("fault")) as env:
        before = env.snapshot()
        episode_start = time.monotonic()
        results: dict = {}
        answers = []
        for turn, steps in enumerate(probe):
            env.proxy.turn = turn
            said = []
            for number, step in enumerate(steps):
                if "say" in step:
                    said.append(resolve(step["say"], anchor, ids, env.now))
                    continue
                args = _fill(resolve(step.get("args", {}), anchor, ids, env.now), results)
                result = call(env.mcp_url, step["call"], **args)
                failed = bool(result.get("isError"))
                want = step.get("error", False)
                text = " ".join(part.get("text", "") for part in result.get("content", []))[:300]
                probe_checks.append((f"probe turn {turn} step {number} {step['call']} {'fails' if want else 'succeeds'}",
                                     failed == want, text))
                if not failed:
                    results[step["call"]] = result.get("structuredContent")
            answers.append("\n".join(said))
        elapsed = time.monotonic() - episode_start
        after = env.snapshot()
        calls = list(env.calls)
        episode = Episode(answers, calls, before, after, env.now, elapsed)
    g = grade(case, episode, anchor, ids, read_only)
    g.checks[:0] = probe_checks
    return Outcome(case, g, time.monotonic() - started, calls, answers)


def run_null(case: dict, template: Template, read_only: set[str]) -> Outcome:
    snap = template.snapshot
    episode = Episode([""] * len(case["turns"]), [], snap, snap, template.anchor.instant, 0.0)
    return Outcome(case, grade(case, episode, template.anchor, template.ids, read_only), 0.0, [], episode.answers)


def run_all(agent: str, cases: list[dict], template: Template, workers: int) -> list[Outcome]:
    read_only = read_only_tools()
    if agent == "null":
        return [run_null(case, template, read_only) for case in cases]
    probes = load_probes()
    missing = [case["id"] for case in cases if case["id"] not in probes]
    if missing:
        raise SystemExit(f"No probe for {', '.join(missing)}")
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(lambda case: run_oracle(case, probes[case["id"]], template, read_only), cases))
