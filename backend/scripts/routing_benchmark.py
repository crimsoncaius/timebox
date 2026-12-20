"""Score the production Ambient and Quick routers without starting agents or touching planner data."""

import argparse
import asyncio
import hashlib
import json
import math
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

from app.services import assistant_ambient as router

ROOT = Path(__file__).resolve().parents[2]
DATASET = ROOT / "benchmarks/routing/cases.json"
CASES = json.loads(DATASET.read_text())
STAGES = ("stay", "destination", "action", "owner")


def expected(origin, page, action):
    if origin == "quick":
        return {} if action == "direct" else {"owner": page}
    if origin == page:
        return {"stay": "stay" if action == "act" else action}
    return {"stay": "route", "destination": page, "action": action}


async def evaluate(case, *, live):
    name, origin, message, page, action = case
    wanted = expected(origin, page, action)
    steps = {}
    send = router.assistant_commands._request
    decide = router.decision

    async def request(url, key, payload, timeout):
        (stage,) = payload["questions"]
        row = steps[stage]
        row["model"] = payload["model"]
        if not live:
            await asyncio.sleep(0)  # Exercise speculation even with scripted replies.
            choice = wanted.get(stage) or next(iter(payload["questions"][stage]["criteria"]))
            return {"answers": {stage: {"type": "choice", "choice": choice, "confidence": 1}}}
        data = await send(url, key, payload, timeout)
        if isinstance(data, dict) and isinstance(data.get("answers"), dict):
            answer = data["answers"].get(stage)
            if isinstance(answer, dict):
                row.update(raw=answer.get("choice"), confidence=answer.get("confidence"))
        return data

    async def record(stage, state, instructions, choices):
        if stage == "destination" and origin in choices:
            raise AssertionError("The current page was offered as a destination")
        row = steps[stage] = {"stage": stage, "expected": wanted.get(stage), "choice": None}
        start = perf_counter()
        try:
            row["choice"] = await decide(stage, state, instructions, choices)
            return row["choice"]
        except asyncio.CancelledError:
            row["cancelled"] = True
            raise
        finally:
            row["ms"] = round(1000 * (perf_counter() - start), 2)

    with (
        patch.object(router.assistant_commands, "_request", request),
        patch.object(router, "decision", record),
    ):
        start = perf_counter()
        if origin == "quick":
            dest = await router.decide_quick(message)
            outcome = {"continue": "interpret", "clarify": "clarify"}.get(dest, "handoff")
            result = [dest, outcome if steps else "direct"]
        else:
            route = await router.decide(message, {"page": origin, "date": "2026-12-15"}, {})
            dest = "internal" if route.page == "assistant" else route.page
            result = [dest, route.relative or ("navigate" if route.navigation_only else "act")]
        ms = round(1000 * (perf_counter() - start), 2)
    return dict(
        case=name,
        origin=origin,
        message=message,
        expected=[page, action],
        actual=result,
        correct=result == [page, action],
        path_correct=all(steps.get(stage, {}).get("choice") == choice for stage, choice in wanted.items()),
        ms=ms,
        steps=list(steps.values()),
    )


def metrics(rows):
    times = sorted(row["ms"] for row in rows)
    return {
        "count": len(rows),
        "p50_ms": times[math.ceil(0.5 * len(times)) - 1],
        "p95_ms": times[math.ceil(0.95 * len(times)) - 1],
    }


def summarize(rows):
    steps = [s for row in rows for s in row["steps"]]
    stages = {}
    for stage in STAGES:
        seen = [s for s in steps if s["stage"] == stage]
        if seen:
            stages[stage] = {
                **metrics(seen),
                "correct": sum(s["choice"] is not None and s["choice"] == s["expected"] for s in seen),
                "rejected": sum(s["choice"] is None and not s.get("cancelled") for s in seen),
                "cancelled": sum(bool(s.get("cancelled")) for s in seen),
            }
    return {
        **metrics(rows),
        "correct": sum(r["correct"] for r in rows),
        "exact_paths": sum(r["path_correct"] for r in rows),
        "calls": len(steps),
        "stages": stages,
        "by_origin": {
            origin: {"count": len(group), "correct": sum(r["correct"] for r in group)}
            for origin in sorted({r["origin"] for r in rows})
            if (group := [r for r in rows if r["origin"] == origin])
        },
        "failures": [r["case"] for r in rows if not (r["correct"] and r["path_correct"])],
    }


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Send synthetic cases to SubQ (billable)")
    parser.add_argument("--case", action="append", choices=[row[0] for row in CASES])
    parser.add_argument("--repeat", type=int, default=1)
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("--repeat must be positive")
    settings = router.get_settings()
    if args.live and not settings.subq_api_key:
        parser.error("Set SUBQ_API_KEY for --live")
    cases = [c for c in CASES if not args.case or c[0] in args.case]
    mode = "live" if args.live else "scripted"
    out = ROOT / "artifacts/routing" / (datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ") + "-" + mode)
    out.mkdir(parents=True)
    rows = []
    with (
        patch.object(settings, "subq_api_key", settings.subq_api_key if args.live else "offline"),
        (out / "cases.jsonl").open("w") as file,
    ):
        for trial in range(args.repeat):
            for case in cases:
                row = await evaluate(case, live=args.live)
                row["trial"] = trial + 1
                rows.append(row)
                print(json.dumps(row), file=file, flush=True)
    summary = {
        "mode": mode,
        "dataset_sha256": hashlib.sha256(DATASET.read_bytes()).hexdigest(),
        "router_sha256": hashlib.sha256(Path(router.__file__).read_bytes()).hexdigest(),
        "scopes_sha256": hashlib.sha256(
            json.dumps({p: s.scope for p, s in router.PAGES.items()}).encode()
        ).hexdigest(),
        **summarize(rows),
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(out)
    print(json.dumps(summary, indent=2))
    return int(bool(summary["failures"]))


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
