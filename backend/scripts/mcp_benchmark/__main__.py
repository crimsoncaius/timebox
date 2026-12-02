"""Benchmark environment commands.

    template  build or reuse the seeded template database for an anchor date
    check     verify the environment end to end (milestone 1 exit criteria)
    probe     grade the scripted oracle (must pass every case) or null agent (must fail every case)
    run       run a model through the cases (--host claude-code|codex|api, --model ...)
    report    summarize one or more run directories
    clean     drop leftover case databases, and templates with --templates
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

from scripts.mcp_benchmark import api_agent, services
from scripts.mcp_benchmark.cases import SPLITS, load_cases
from scripts.mcp_benchmark.clock import DEFAULT_DATE, Anchor
from scripts.mcp_benchmark.environment import ARTIFACTS, CaseEnvironment, build_template, source_hash
from scripts.mcp_benchmark.probe import call, catalog, read_only_tools, rpc, run_all
from scripts.mcp_benchmark.proxy import lost_write_error
from scripts.mcp_benchmark.runner import CLI_AGENTS, run, summarize, workdir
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
        check("52 tools through the proxy", len(tools) == 52, str(len(tools)))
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


def git_state() -> str:
    head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    dirty = subprocess.run(["git", "status", "--porcelain"], capture_output=True, text=True).stdout.strip()
    return head + ("-dirty" if dirty else "")


def print_summary(name: str, summary: dict) -> None:
    print(f"\n{name}")
    for key, value in summary.items():
        if key == "top_failed_checks":
            print("  top failed checks:")
            for label, count in value:
                print(f"    {count:>3}  {label}")
        else:
            print(f"  {key}: {value}")


def run_models(args, parser) -> int:
    if args.host in CLI_AGENTS and not args.fixture_clock:
        today = dt.date.today()
        if args.date not in (DEFAULT_DATE, today):
            parser.error("CLI hosts tell the model the real date, so CLI runs use today's date as the anchor")
        try:
            anchor = Anchor(today)
        except ValueError as exc:
            parser.error(f"{exc} CLI runs happen on Wednesdays.")
    else:
        anchor = Anchor(args.date)
    splits = list(SPLITS) if args.split == "all" else [args.split]
    if "heldout" in splits and not args.heldout:
        parser.error("held-out cases run only with --heldout, to compare frozen catalogs")
    cases = [case for case in load_cases(splits) if not args.case or case["id"] in args.case]
    if not cases:
        parser.error("no cases selected")
    template = build_template(anchor)
    tools = catalog()
    stamp = dt.datetime.now().strftime("%Y%m%dT%H%M%S")
    run_dir = Path(args.resume).resolve() if args.resume else ARTIFACTS / "runs" / f"{stamp}-{args.host}-{args.model}"
    meta = {
        "host": args.host, "model": args.model, "anchor": anchor.instant.isoformat(), "splits": splits,
        "trials": args.trials, "cases": [case["id"] for case in cases], "harness": git_state(),
        "fixture": source_hash()[:10], "started": dt.datetime.now().astimezone().isoformat(),
        "catalog": hashlib.sha256(json.dumps(tools, sort_keys=True).encode()).hexdigest()[:12],
    }
    print(f"{args.host} {args.model}: {len(cases)} case(s) × {args.trials} trial(s), anchor {anchor.instant.isoformat()}")
    print(f"Run directory {run_dir}")
    budget = None
    if args.host in CLI_AGENTS:
        agent_class, home = CLI_AGENTS[args.host], workdir()

        def make_agent(case, env, transcript):
            return agent_class(args.model, env.mcp_url, home, transcript)

        meta["fixture_clock"] = args.fixture_clock
    else:
        price = api_agent.price_for(args.provider, args.model, args.price)
        if price is None:
            parser.error(f"no price known for {args.model}; pass --price INPUT,OUTPUT in USD per million tokens")
        if args.provider != "replay":
            if args.max_usd is None:
                parser.error("paid API runs need a spending cap: --max-usd")
            if not any(os.environ.get(name) for name in api_agent.KEY_VARIABLES[args.provider]):
                parser.error(f"set {' or '.join(api_agent.KEY_VARIABLES[args.provider])} for the {args.provider} API")
            budget = api_agent.Budget(args.max_usd)
        meta.update(provider=args.provider, price=vars(price), max_usd=args.max_usd)
        make_agent = api_agent.factory(args.provider, args.model, tools, template, price, budget)
    rows = run(cases, args.trials, make_agent, template, read_only_tools(tools["tools"]), run_dir, args.workers, meta)
    summary = summarize(rows)
    if budget:
        print(f"Spent ${budget.spent:.4f} of the ${budget.max_usd:.2f} cap")
    (run_dir / "summary.json").write_text(json.dumps(summary, indent=1))
    print_summary(f"{args.host} {args.model}", summary)
    return 0


def report(paths: list[str]) -> int:
    from scripts.mcp_benchmark.runner import load_episodes

    for path in paths:
        run_dir = Path(path)
        meta = json.loads((run_dir / "run.json").read_text())
        print_summary(f"{meta['host']} {meta['model']} ({run_dir.name})", summarize(load_episodes(run_dir)))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("template", "check", "probe", "run", "report", "clean"))
    parser.add_argument("paths", nargs="*", help="report: run directories")
    parser.add_argument("--date", type=dt.date.fromisoformat, default=DEFAULT_DATE,
                        help="anchor date, a Wednesday (default %(default)s)")
    parser.add_argument("--force", action="store_true", help="rebuild the template")
    parser.add_argument("--templates", action="store_true", help="clean also drops templates")
    parser.add_argument("--agent", choices=("oracle", "null"), default="oracle", help="probe: which scripted agent")
    parser.add_argument("--split", choices=(*SPLITS, "all"), default=None,
                        help="which cases (probe default all, run default dev)")
    parser.add_argument("--case", action="append", default=[], help="one case ID (repeatable)")
    parser.add_argument("--fixture-clock", action="store_true",
                        help="CLI runs: include the simulated account date in the first user turn")
    parser.add_argument("--workers", type=int, default=None, help="episodes run in parallel (probe 6, run 4)")
    parser.add_argument("--host", choices=(*CLI_AGENTS, "api"), help="run: the agent host")
    parser.add_argument("--provider", choices=api_agent.PROVIDERS,
                        help="run --host api: the model API (replay plays the probes, at no cost)")
    parser.add_argument("--max-usd", type=float, help="run --host api: the run's spending cap, required for paid APIs")
    parser.add_argument("--price", type=lambda text: tuple(float(part) for part in text.split(",")),
                        help="run --host api: USD per million tokens as INPUT,OUTPUT[,CACHE_WRITE,CACHE_READ], for models "
                        "not in the price table (cache writes default to 1.25x input, reads to 0.1x)")
    parser.add_argument("--model", help="run: the model ID the host should use")
    parser.add_argument("--trials", type=int, default=3, help="run: trials per case (default 3)")
    parser.add_argument("--heldout", action="store_true", help="run: allow held-out cases")
    parser.add_argument("--resume", help="run: continue an interrupted run directory")
    args = parser.parse_intermixed_args()
    if args.command == "report":
        return report(args.paths)
    if args.paths:
        parser.error(f"unexpected arguments {args.paths}; only report takes paths")
    if args.command == "run":
        if args.host == "api" and args.provider == "replay":
            args.model = args.model or "replay"
        if not (args.host and args.model):
            parser.error("run needs --host and --model")
        if (args.host == "api") != bool(args.provider):
            parser.error("--provider goes with --host api, and --host api needs it")
        args.split = args.split or "dev"
        args.workers = args.workers or 4
        return run_models(args, parser)
    args.split = args.split or "all"
    args.workers = args.workers or 6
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
