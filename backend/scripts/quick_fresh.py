"""Paired SubQ benchmark. --live sends the private holdout to SubQ only."""

import argparse
import asyncio
import hashlib
import json
from collections import Counter
from pathlib import Path

from scripts import quick_fast_path as bench

FROZEN = "3215f304519cff2994242c14ce45f6b3f9a610a6586c55d0dfc61407e6657d09"
# (minimum for both action and simplicity, minimum for a concrete Task Type)
POLICIES = {"fast": (0.80, 0.50), "parallel": (0.70, 0.0)}


def load_cases(folder):
    data = (folder / "frozen.json").read_bytes()
    if hashlib.sha256(data).hexdigest() != FROZEN:
        raise ValueError("Expected the frozen 500-case holdout")
    paths, rows = json.loads(data)
    return [
        bench.Case(group, text, paths, paths[timer] if timer is not None else None, expected, targets)
        for group, text, timer, expected, targets in rows
    ]


async def run(dataset, dest, limit, retry=False):
    if not bench.providers.decisions_ready() or bench.decisions.MODEL != "subq-snap-1.3":
        raise ValueError("Expected SubQ Snap 1.3")
    workers = 1 if retry else 3
    if retry:
        report(dataset, dest)
        retry_dir = dest / "retry"
        retry_dir.mkdir(exist_ok=True)
        for arm in POLICIES:
            log = retry_dir / f"{arm}.jsonl"
            if not log.exists():
                valid = [r for r in bench.read(dest / log.name) if "error" not in r]
                log.write_text("".join(json.dumps(r) + "\n" for r in valid))
        dest = retry_dir
    config = dest / "config.json"
    spec = dict(
        model=bench.decisions.MODEL,
        snapshot=FROZEN,
        policies=POLICIES,
        workers_per_arm=workers,
        fast=bench.digest(dataset),
        parallel=bench.parallel_digest(dataset),
    )
    encoded = json.dumps(spec, sort_keys=True)
    if config.exists() and config.read_text() != encoded:
        raise ValueError("Inputs or settings changed")
    config.write_text(encoded)
    await asyncio.gather(*(bench.collect(arm, dataset, dest, workers, limit) for arm in POLICIES))


def outcome(case, result, policy):
    decision = bench.accept(case, result, *policy)
    if not decision:
        return "defer"
    if case.expected == "review":
        return "unmatched" if case.group == "unmatched" else "unsafe"
    if decision["action"] != case.expected:
        return "wrong_action"
    return "correct" if bench.correct(case, decision) else "wrong_type"


def summarize(dataset, logs):
    expected = set(range(len(dataset)))
    by_arm = {}
    paired = Counter()
    for arm in POLICIES:
        rows = logs[arm]
        if len(rows) != len(expected) or {r["i"] for r in rows} != expected:
            raise ValueError(f"Missing or duplicate {arm} results")
        by_arm[arm] = {r["i"]: r for r in rows}
    totals = {}
    groups = {}
    bad = {}
    for arm, records in by_arm.items():
        counts = Counter()
        by_group = {}
        errors = []
        for i, c in enumerate(dataset):
            r = records[i]
            status = outcome(c, r, POLICIES[arm])
            by_group.setdefault(c.group, Counter())[status] += 1
            counts[status] += 1
            if status not in ("defer", "correct"):
                errors.append(i)
        totals[arm] = dict(
            counts=counts,
            errors=sum("error" in r for r in records.values()),
            elapsed_ms=bench.timing([r["ms"] for r in records.values()]),
            direct_ms=bench.timing(
                [r["ms"] for i, r in records.items() if bench.accept(dataset[i], r, *POLICIES[arm])]
            ),
        )
        groups[arm] = by_group
        bad[arm] = errors
    for i, c in enumerate(dataset):
        pair = tuple(outcome(c, by_arm[a][i], POLICIES[a]) for a in POLICIES)
        if c.expected != "review":
            paired["/".join(pair)] += 1
    # Diagnostic only. Hold the thresholds constant across both architectures.
    common = {
        a: Counter(outcome(c, by_arm[a][i], POLICIES["fast"]) for i, c in enumerate(dataset))
        for a in POLICIES
    }
    return dict(
        totals=totals, groups=groups, errors_by_index=bad, paired_live=paired, matched_thresholds=common
    )


def report(dataset, folder):
    config = json.loads((folder / "config.json").read_text())
    if (
        config["model"] != bench.decisions.MODEL
        or config["snapshot"] != FROZEN
        or config["fast"] != bench.digest(dataset)
        or config["parallel"] != bench.parallel_digest(dataset)
        or config["policies"] != {k: list(v) for k, v in POLICIES.items()}
    ):
        raise ValueError("Reproduce with the original inputs and thresholds")
    return summarize(dataset, {arm: bench.read(folder / f"{arm}.jsonl") for arm in POLICIES})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--limit", type=int)
    parser.add_argument(
        "--retry-errors", action="store_true", help="Score a separate replay replacing failed calls only"
    )
    args = parser.parse_args()
    dataset = load_cases(args.folder)
    if args.live:
        if args.limit is not None and not 1 <= args.limit <= len(dataset):
            parser.error("Use a limit between 1 and 500")
        asyncio.run(run(dataset, args.folder, args.limit, retry=args.retry_errors))
        if args.limit is not None:
            return
    print(json.dumps(report(dataset, args.folder / "retry" if args.retry_errors else args.folder), indent=2))


if __name__ == "__main__":
    main()
