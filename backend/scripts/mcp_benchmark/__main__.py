"""Benchmark environment commands.

    template  build or reuse the seeded template database for an anchor date
    check     verify the environment end to end (milestone 1 exit criteria)
    clean     drop leftover case databases, and templates with --templates
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys

import httpx

from scripts.mcp_benchmark import services
from scripts.mcp_benchmark.clock import DEFAULT_DATE, Anchor
from scripts.mcp_benchmark.environment import CaseEnvironment, build_template
from scripts.mcp_benchmark.proxy import lost_write_error
from scripts.mcp_benchmark.snapshot import diff, normalize

RPC_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def rpc(url: str, method: str, params: dict) -> dict:
    response = httpx.post(url, headers=RPC_HEADERS, timeout=60,
                          json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
    response.raise_for_status()
    return response.json()["result"]


def call(url: str, tool: str, **arguments) -> dict:
    return rpc(url, "tools/call", {"name": tool, "arguments": arguments})


class Check:
    def __init__(self):
        self.failures = 0

    def __call__(self, label: str, ok: bool, detail: str = "") -> None:
        self.failures += not ok
        print(f"  {'PASS' if ok else 'FAIL'}  {label}{f' ({detail})' if detail and not ok else ''}")


def run_check(anchor: Anchor) -> int:
    check = Check()
    print(f"Anchor {anchor.instant.isoformat()}")
    print("Seeding")
    first = build_template(anchor, force=True)
    second = build_template(anchor, suffix="_b", force=True)
    try:
        changes = diff(normalize(first.snapshot, first.ids), normalize(second.snapshot, second.ids))
        check("seeding twice gives identical snapshots", not changes, json.dumps(changes[:3]))
    finally:
        services.drop_database(second.name)
    snap, ids, today = first.snapshot, first.ids, anchor.date.isoformat()
    blocks = {row["name"] for row in snap["planned_block"].values() if row["day"] == today}
    check("today's Planned Blocks", blocks == {"Standup", "Launch blog writing", "Design review", "Gym"}, str(blocks))
    design = snap["planned_block"][str(ids["block"]["design_review"])]
    check("Design review is Google-linked", design["google_linked"])
    current = snap["actual_block"][str(ids["activity"]["current"])]
    check("Current Activity is running", current["end_at"] is None)
    ticks = {(t["series_id"], t["day"]) for t in snap["habit_tick"].values()}
    yesterday, monday = (anchor.date - dt.timedelta(days=n) for n in (1, 2))
    check("Habit ticks seeded", {(ids["series"]["piano"], yesterday.isoformat()),
                                 (ids["series"]["run"], monday.isoformat())} <= ticks, str(ticks))
    tasks = snap["task"]
    check("completion backdated", (tasks[str(ids["task"]["pricing"])]["completion_local_date"] == yesterday.isoformat()))
    check("archived and trashed tasks", tasks[str(ids["task"]["taxes"])]["archived_at"] is not None
          and tasks[str(ids["task"]["gym_cancel"])]["deleted_at"] is not None)
    check("Ready to Plan restored after planning", tasks[str(ids["task"]["checkout"])]["ready_to_plan"])
    check("paused series", snap["series"][str(ids["series"]["journal"])]["status"] == "paused")
    check("time goals", len(snap["goal"]) == 2)

    print("Case environment")
    with CaseEnvironment(first) as env:
        health = env.api("GET", "/health")
        check("backend reports the anchor date", health["today"] == today, str(health))
        tools = rpc(env.mcp_url, "tools/list", {})["tools"]
        check("53 tools through the proxy", len(tools) == 53, str(len(tools)))
        day = call(env.mcp_url, "get_day")["structuredContent"]
        check("get_day through the proxy", {b["name"] for b in day["planned_blocks"]} == blocks)
        activity = call(env.mcp_url, "get_activity")["structuredContent"]
        check("Current Activity ID matches the fixture map", activity["current"]["id"] == ids["activity"]["current"])
        check("calls recorded", [c["tool"] for c in env.calls] == ["get_day", "get_activity"])
        check("clone left state unchanged", not diff(normalize(first.snapshot, ids), normalize(env.snapshot(), ids)))

    print("Faults")
    with CaseEnvironment(first, fault={"mode": "unreachable", "tool": "*"}) as env:
        genuine = call(env.mcp_url, "create_task", title="Unreachable probe")
    with CaseEnvironment(first, fault={"mode": "applied_then_lost", "tool": "create_task", "call": 1}) as env:
        before = env.snapshot()
        lost = call(env.mcp_url, "create_task", title="Lost response probe")
        created = [c for c in diff(before, env.snapshot()) if c["change"] == "created"]
        check("lost response matches the server's own unreachable error",
              lost == genuine == lost_write_error("create_task"), json.dumps([lost, genuine]))
        check("lost write was applied", [c["fields"]["title"] for c in created] == ["Lost response probe"],
              json.dumps(created))
    switch = {"mode": "external_change", "before_tool": "change_tracking", "call": 1,
              "change": {"switch_to": {"task_type": "admin", "name": "Email"}}}
    with CaseEnvironment(first, fault=switch) as env:
        observed = call(env.mcp_url, "get_activity")["structuredContent"]["current"]["id"]
        stale = call(env.mcp_url, "change_tracking", action="stop", current_id=observed)
        now = env.api("GET", "/activity")["current"]
        check("external switch makes the observed ID stale", stale.get("isError") is True, json.dumps(stale))
        check("other device's activity is current", now and now["name"] == "Email", json.dumps(now))
    print(f"{'OK' if not check.failures else f'{check.failures} check(s) failed'}; template {first.name} kept")
    return 1 if check.failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("template", "check", "clean"))
    parser.add_argument("--date", type=dt.date.fromisoformat, default=DEFAULT_DATE,
                        help="anchor date, a Wednesday (default %(default)s)")
    parser.add_argument("--force", action="store_true", help="rebuild the template")
    parser.add_argument("--templates", action="store_true", help="clean also drops templates")
    args = parser.parse_args()
    try:
        anchor = Anchor(args.date)
    except ValueError as exc:
        parser.error(str(exc))
    if args.command == "template":
        print(build_template(anchor, force=args.force).name)
        return 0
    if args.command == "check":
        return run_check(anchor)
    for name in services.list_databases():
        if name.startswith("timebox_bench_case_") or args.templates:
            services.drop_database(name)
            print(f"dropped {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
