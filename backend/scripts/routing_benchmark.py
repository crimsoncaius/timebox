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

from app.ai import decisions
from app.services import assistant_ambient as router

ROOT = Path(__file__).resolve().parents[2]
DATASETS = {name: ROOT / f"benchmarks/routing/{name}.json" for name in ("cases", "holdout")}
CASES = json.loads(DATASETS["cases"].read_text())
QUESTIONS = ("stay", "destination", "action", "day", "owner")


def expected(origin, page, action):
    if origin == "quick":
        return {} if action == "direct" else {"owner": page}
    if origin == page:
        return {"stay": "stay" if action == "act" else action}
    wanted = {"stay": "route", "destination": page, "action": "act" if action == "act" else "navigate"}
    if action != "act":
        wanted["day"] = "none" if action == "navigate" else action
    return wanted


async def evaluate(case, *, live):
    name, origin, message, page, action = case
    wanted = expected(origin, page, action)
    steps = {}
    send = decisions.send
    decide = router.decision
    predict = router.quick_owner.predict

    async def local_owner(text):
        if not live:
            return router.quick_owner.Prediction(reason="scripted")
        return await predict(text)

    async def request(payload, timeout):
        row = next(s for s in steps.values() if set(s["questions"]) == set(payload["questions"]))
        row["model"] = payload["model"]
        if not live:
            await asyncio.sleep(0)  # Exercise speculation even with scripted replies.
            return {"answers": {
                q: {"type": "choice", "choice": wanted.get(q) or next(iter(spec["criteria"])), "confidence": 1}
                for q, spec in payload["questions"].items()
            }}
        data = await send(payload, timeout)
        if isinstance(data, dict):
            usage = data.get("usage")
            if isinstance(usage, dict):
                row["input_tokens"] = usage.get("input_tokens")
            answers = data.get("answers") if isinstance(data.get("answers"), dict) else {}
            for q, answer in answers.items():
                if q in row["questions"] and isinstance(answer, dict):
                    row["questions"][q].update(raw=answer.get("choice"), confidence=answer.get("confidence"))
        return data

    async def record(call, state, questions):
        if "destination" in questions and origin in questions["destination"][1]:
            raise AssertionError("The current page was offered as a destination")
        row = steps[call] = {"call": call, "questions": {
            q: {"expected": wanted.get(q), "choice": None} for q in questions}}
        start = perf_counter()
        try:
            answers = await decide(call, state, questions)
            for q, choice in answers.items():
                row["questions"][q]["choice"] = choice
            return answers
        except asyncio.CancelledError:
            row["cancelled"] = True
            raise
        finally:
            row["ms"] = round(1000 * (perf_counter() - start), 2)

    with (
        patch.object(decisions, "send", request),
        patch.object(router, "decision", record),
    ):
        start = perf_counter()
        if origin == "quick":
            if not router.quick_navigation(message):
                steps["owner"] = {"call": "owner", "questions": {"owner": {"expected": page}}}
            with patch.object(router.quick_owner, "predict", local_owner):
                dest = await router.decide_quick(message)
            if steps:
                steps["owner"]["questions"]["owner"]["choice"] = dest
                steps["owner"]["ms"] = round(1000 * (perf_counter() - start), 2)
            outcome = {"continue": "interpret", "clarify": "clarify"}.get(dest, "handoff")
            result = [dest, outcome if steps else "direct"]
        else:
            route = await router.decide(message, {"page": origin, "date": "2026-12-15"}, {})
            dest = "internal" if route.page == "assistant" else route.page
            result = [dest, route.relative or ("navigate" if route.navigation_only else "act")]
        ms = round(1000 * (perf_counter() - start), 2)
    answers = {q: a["choice"] for s in steps.values() for q, a in s["questions"].items()}
    if wanted.get("action") == "act" and answers.get("day") == "other":
        answers["action"] = "act"  # Navigation cannot open another date or period, so the agent acts.
    return dict(
        case=name,
        origin=origin,
        message=message,
        expected=[page, action],
        actual=result,
        correct=result == [page, action],
        path_correct=all(answers.get(q) == choice for q, choice in wanted.items()),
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
    # A local owner is still a scored question, but has no SubQ request.
    requests = [s for s in steps if "model" in s]
    calls = {}
    for call in sorted({s["call"] for s in requests}):
        seen = [s for s in requests if s["call"] == call]
        calls[call] = {**metrics(seen), "cancelled": sum(bool(s.get("cancelled")) for s in seen)}
    questions = {}
    for q in QUESTIONS:
        seen = [(s, s["questions"][q]) for s in steps if q in s["questions"]]
        scored = [a for s, a in seen if a["expected"] is not None and not s.get("cancelled")]
        if seen:
            questions[q] = {
                "count": len(seen),
                "scored": len(scored),
                "correct": sum(a["choice"] == a["expected"] for a in scored),
                "rejected": sum(a["choice"] is None for s, a in seen if not s.get("cancelled")),
                "cancelled": sum(bool(s.get("cancelled")) for s, _ in seen),
            }
    tokens = [s["input_tokens"] for s in steps if isinstance(s.get("input_tokens"), int)]
    return {
        **metrics(rows),
        "correct": sum(r["correct"] for r in rows),
        "exact_paths": sum(r["path_correct"] for r in rows),
        "calls": len(requests),
        "reported_input_tokens": sum(tokens),
        "by_call": calls,
        "questions": questions,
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
    parser.add_argument("--dataset", choices=DATASETS, default="cases",
                        help="cases is the development set; holdout checks paraphrases not used to tune prompts")
    parser.add_argument("--case", action="append")
    parser.add_argument("--repeat", type=int, default=1)
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("--repeat must be positive")
    dataset = DATASETS[args.dataset]
    all_cases = json.loads(dataset.read_text())
    if unknown := set(args.case or ()) - {c[0] for c in all_cases}:
        parser.error(f"Unknown case for {args.dataset}: {', '.join(sorted(unknown))}")
    settings = router.get_settings()
    if args.live and not settings.subq_api_key:
        parser.error("Set SUBQ_API_KEY for --live")
    cases = [c for c in all_cases if not args.case or c[0] in args.case]
    if args.live and any(case[1] == "quick" for case in cases):
        router.quick_owner.load()
    mode = "live" if args.live else "scripted"
    out = ROOT / "artifacts/routing" / (datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ") + f"-{args.dataset}-{mode}")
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
        "dataset": args.dataset,
        "dataset_sha256": hashlib.sha256(dataset.read_bytes()).hexdigest(),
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
