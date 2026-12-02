"""Benchmark environment commands.

    template  build or reuse the seeded template database for an anchor date
    check     verify the environment end to end (milestone 1 exit criteria)
    probe     grade the scripted oracle (must pass every case) or null agent (must fail every case)
    clean     drop leftover case databases, and templates with --templates
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys

from scripts.mcp_benchmark import services
from scripts.mcp_benchmark.cases import SPLITS, load_cases
from scripts.mcp_benchmark.clock import DEFAULT_DATE, Anchor
from scripts.mcp_benchmark.environment import ARTIFACTS, CaseEnvironment, build_template
from scripts.mcp_benchmark.probe import call, rpc, run_all
from scripts.mcp_benchmark.proxy import lost_write_error
from scripts.mcp_benchmark.snapshot import diff, normalize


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


def run_probe(anchor: Anchor, agent: str, splits: list[str], only: list[str], workers: int) -> int:
    cases = [case for case in load_cases(splits) if not only or case["id"] in only]
    if only and len(cases) != len(set(only)):
        print(f"Unknown case: {sorted(set(only) - {case['id'] for case in cases})}")
        return 2
    template = build_template(anchor)
    print(f"{agent} agent, {len(cases)} case(s), anchor {anchor.instant.isoformat()}, template {template.name}")
    outcomes = run_all(agent, cases, template, workers)
    want_pass = agent == "oracle"
    wrong = []
    for outcome in outcomes:
        g = outcome.grade
        ok = g.passed == want_pass
        wrong += [] if ok else [g.case]
        status = ("PASS" if g.passed else "FAIL") + ("" if ok else " (unexpected)")
        pending = f" [{len(g.pending)} judge rubric(s) pending]" if g.pending and g.passed else ""
        print(f"  {status:<18} {g.case}{pending}")
        if not ok and want_pass:
            for failure in g.failures:
                print(f"      {failure}")
        if not ok and not want_pass:
            print("      every deterministic check passed with no calls and an empty answer")
    stamp = dt.datetime.now().strftime("%Y%m%dT%H%M%S")
    out = ARTIFACTS / "runs" / f"probe-{agent}-{stamp}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps([{
        "case": o.grade.case, "passed": o.grade.passed, "failures": o.grade.failures, "pending": o.grade.pending,
        "soft": o.grade.soft, "seconds": round(o.seconds, 1), "answers": o.answers,
        "calls": [{k: c.get(k) for k in ("turn", "tool", "arguments", "result", "fault")} for c in o.calls],
    } for o in outcomes], indent=1, default=str))
    expected = "pass" if want_pass else "fail"
    print(f"{len(outcomes) - len(wrong)}/{len(outcomes)} cases {expected} as expected; results in {out}")
    return 1 if wrong else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("template", "check", "probe", "clean"))
    parser.add_argument("--date", type=dt.date.fromisoformat, default=DEFAULT_DATE,
                        help="anchor date, a Wednesday (default %(default)s)")
    parser.add_argument("--force", action="store_true", help="rebuild the template")
    parser.add_argument("--templates", action="store_true", help="clean also drops templates")
    parser.add_argument("--agent", choices=("oracle", "null"), default="oracle", help="probe: which scripted agent")
    parser.add_argument("--split", choices=(*SPLITS, "all"), default="all", help="probe: which cases")
    parser.add_argument("--case", action="append", default=[], help="probe: one case ID (repeatable)")
    parser.add_argument("--workers", type=int, default=6, help="probe: cases run in parallel")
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
    if args.command == "probe":
        splits = list(SPLITS) if args.split == "all" else [args.split]
        return run_probe(anchor, args.agent, splits, args.case, args.workers)
    for name in services.list_databases():
        if name.startswith("timebox_bench_case_") or args.templates:
            services.drop_database(name)
            print(f"dropped {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
