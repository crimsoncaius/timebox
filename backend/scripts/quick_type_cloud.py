"""Paired replay of the frozen Task Type phrases. Only --live makes paid calls."""

import argparse
import asyncio
import datetime as dt
import hashlib
import json
from collections import Counter
from math import ceil
from pathlib import Path
from statistics import median
from time import perf_counter

from app.ai import chat, decisions, providers
from app.services.quick_tracking_interpretation import interpret_specialist
from app.services.task_type_recommendation import MIN_CONFIDENCE
from scripts.quick_type_native import NONE, PROMPTS, SNAPSHOT

NOW = dt.datetime.fromisoformat("2026-12-23T15:00:00+08:00")
PROMPT = json.loads(PROMPTS.read_text())["existing"]


def snapshot(path):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != SNAPSHOT:
        raise ValueError("Unexpected benchmark snapshot")
    return json.loads(raw)


async def predict(provider, paths, phrase):
    if provider == "subq":
        choices = {f"type_{i}": path for i, path in enumerate(paths)}
        choices["none"] = NONE
        body = decisions.payload({"name": phrase}, {"task_type": (PROMPT, choices)})
        result = await decisions.send(body, timeout=4)
        answer = decisions.usable(result["answers"]["task_type"], choices)
        if answer is None:
            raise ValueError("Invalid SubQ answer")
        choice = answer.choice
        return dict(
            outcome="none" if choice == "none" else "track",
            index=None if choice == "none" else int(choice.removeprefix("type_")),
            confidence=answer.confidence,
            usage=result.get("usage", {}),
        )
    state = {"timezone": "Asia/Singapore", "task_types": [*paths, "unspecified"], "blocks": []}
    decision, usage, validation = await interpret_specialist(state, phrase, NOW)
    path = decision.task_type
    return dict(
        outcome="rejected" if "rejection" in validation else validation["choice"],
        index=paths.index(path) if path in paths else None,
        usage=usage,
    )


async def collect(provider, paths, rows, dest, workers, limit, model):
    log = dest / f"{provider}.jsonl"
    done = {r["case"] for r in read(log) if "error" not in r}
    pending = iter(i for i in range(limit) if i not in done)
    failures = 0

    async def worker():
        nonlocal failures
        for i in pending:
            start = perf_counter()
            try:
                result = await predict(provider, paths, rows[i][0])
            except Exception as exc:
                cause = exc.__cause__ or exc
                result = {"error": type(cause).__name__, "status": chat.status_code(cause)}
                print(provider, i, result, flush=True)
                failures += 1
            ms = round((perf_counter() - start) * 1000, 2)
            with log.open("a") as f:
                print(json.dumps(dict(case=i, model=model, ms=ms, **result)), file=f)
            if "error" not in result:
                done.add(i)
                if len(done) % 25 == 0 or len(done) == limit:
                    print(provider, len(done), "complete", flush=True)
            if failures >= 5:
                return

    await asyncio.gather(*(worker() for _ in range(workers)))


def read(log):
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


async def run(args, paths, rows):
    from app.services import assistant_agent  # noqa: F401  Import before starting the clock.

    if not providers.decisions_ready() or not providers.chat_ready() or providers.chat_provider() != "openai":
        raise ValueError("Configure SubQ and the direct OpenAI Assistant")
    models = {"subq": decisions.MODEL, "assistant": chat.chat_model_ids()[0]}
    if any("gpt-6.3-astra" in m.lower() for m in chat.chat_model_ids()):
        raise ValueError("Excluded benchmark model")
    args.output.mkdir(parents=True, exist_ok=True)
    config = args.output / "run.json"
    spec = dict(models=models, snapshot=SNAPSHOT, prompt=PROMPT, now=NOW.isoformat(), workers=args.workers)
    if config.exists() and json.loads(config.read_text()) != spec:
        raise ValueError("Use a fresh output directory for changed settings")
    config.write_text(json.dumps(spec, indent=2))
    print(models, flush=True)
    await asyncio.gather(
        *(collect(k, paths, rows, args.output, args.workers, args.limit, v) for k, v in models.items())
    )


def grade(result, targets):
    if result["index"] is not None:
        return "correct" if result["index"] in targets else "wrong"
    if result["outcome"] in ("track", "none"):
        return "miss" if targets else "correct"
    return "unresolved"


def accepted(result):
    return result["index"] is not None and result["confidence"] >= MIN_CONFIDENCE


def summarize(rows, results):
    counts = Counter()
    groups = Counter()
    for (_, targets, group), result in zip(rows, results, strict=True):
        category = grade(result, targets)
        counts[category] += 1
        groups[group] += int(category == "correct")
    return dict(
        counts=dict(counts),
        group_hits=dict(groups),
        assigned=sum(r["index"] is not None for r in results),
        outcomes=dict(Counter(r["outcome"] for r in results)),
    )


def report(rows, dest):
    pairs = {}
    summary = {}
    for name in ("subq", "assistant"):
        records = read(dest / f"{name}.jsonl")
        by_case = {r["case"]: r for r in records if "error" not in r}
        if sorted(by_case) != list(range(len(rows))):
            raise ValueError(f"{name} has {len(by_case)}/{len(rows)} responses. Resume with --live.")
        results = pairs[name] = [by_case[i] for i in range(len(rows))]
        times = sorted(r["ms"] for r in results)
        summary[name] = dict(
            model=results[0]["model"],
            **summarize(rows, results),
            p50_ms=round(median(times), 2),
            p95_ms=times[ceil(0.95 * len(times)) - 1],
            errors=sum("error" in r for r in records),
        )
    subq, assistant = pairs.values()
    paired = Counter()
    selected = Counter()
    hybrid = []
    for (_, targets, _), s, a in zip(rows, subq, assistant, strict=True):
        wins = (grade(s, targets) == "correct", grade(a, targets) == "correct")
        bucket = {
            (True, True): "both",
            (True, False): "subq_only",
            (False, True): "assistant_only",
            (False, False): "neither",
        }[wins]
        paired[bucket] += 1
        if accepted(s):
            selected[bucket] += 1
        hybrid.append(s if accepted(s) else a)
    summary.update(
        paired=dict(paired), cutoff=MIN_CONFIDENCE, selected=dict(selected), fallback=summarize(rows, hybrid)
    )
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--limit", type=int, default=300)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    paths, rows = snapshot(args.snapshot)
    if not 1 <= args.limit <= len(rows) or not 1 <= args.workers <= 8:
        parser.error("Expected 1–300 cases and 1–8 workers per provider")
    if args.live:
        asyncio.run(run(args, paths, rows))
        if args.limit < len(rows):
            return
    print(json.dumps(report(rows, args.output), indent=2))


if __name__ == "__main__":
    main()
