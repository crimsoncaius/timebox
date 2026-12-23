"""Local owner evaluation. --live collects only the new synthetic cloud reference."""

import argparse
import asyncio
import hashlib
import json
import math
import random
import re
from pathlib import Path

from scripts import quick_fallback as benchmark
from scripts.quick_holdout import frozen_inputs

HERE = benchmark.ROOT / "local"
OUT = benchmark.OUT.parent / "q1-local"


def fresh():
    raw = (HERE / "fresh.psv").read_bytes()
    if hashlib.sha256(raw).hexdigest() != "a7ebd23718da6b6a457a2d9020b081b18c8f9c2999bff33571574c96b5add5fe":
        raise ValueError("Changed fresh data")
    inputs, rows = {}, []
    for line in raw.decode().splitlines():
        owner, message = line.split("|")
        state = dict(message=message, origin={"page": "quick"}, references={})
        uid = benchmark.key(state)
        inputs[uid] = state
        rows.append(dict(visible=uid, owner=owner, message=message))
    if len(inputs) != len(rows) or len(rows) != 120:
        raise ValueError("Duplicate or missing data")
    return inputs, rows


def export():
    inputs, _ = fresh()
    old, _ = frozen_inputs()
    for uid, state in old.items():
        if "current_activity" not in state:
            inputs[uid] = state
    # Export only message text. Include the 12 idle baselines for retrospective timer checks.
    OUT.mkdir(exist_ok=True, parents=True)
    if (OUT / "train.json").exists():

        def norm(t):
            return " ".join(re.findall(r"\w+", t.casefold()))

        training = {norm(t) for t, _, _ in json.loads((OUT / "train.json").read_text())}
        if any(norm(s["message"]) in training for s in inputs.values()):
            raise ValueError("Training overlap")
    (OUT / "messages.json").write_text(json.dumps({k: inputs[k]["message"] for k in sorted(inputs)}))


def compare(rows, local, snap, rule):
    differences = []
    for row in rows:
        allowed = {row["owner"], *row.get("acceptable", [])}
        uid = row["visible"]
        differences.append(int(rule(local[uid]) in allowed) - int(rule(snap[uid]) in allowed))
    rng = random.Random(211)
    samples = sorted(sum(rng.choices(differences, k=len(rows))) / len(rows) for _ in range(10000))
    return dict(
        local=benchmark.evaluate(rows, local, rule),
        snap=benchmark.evaluate(rows, snap, rule),
        local_only=differences.count(1),
        snap_only=differences.count(-1),
        delta=sum(differences) / len(rows),
        paired_interval=[samples[249], samples[9749]],
    )


def report(answers=HERE):
    states, rows = fresh()
    old, prior = frozen_inputs()
    local = benchmark.read_rows(answers / "local.jsonl")
    snap = benchmark.read_rows(answers / "snap.jsonl")
    for records, expected in [
        (local, states.keys() | {k for k, s in old.items() if "current_activity" not in s}),
        (snap, states.keys()),
    ]:
        if len(records) != len(expected) or {r["id"] for r in records} != expected:
            raise ValueError("Unexpected prediction IDs")
    for row in snap:
        benchmark.validate(row)
    for row in local:
        probs = row["probabilities"]
        if (
            probs.keys() != set(benchmark.CHOICES)
            or not all(0 <= v <= 1 for v in probs.values())
            or not math.isclose(sum(probs.values()), 1, abs_tol=1e-5)
            or not row["confidence"] == probs[row["choice"]] == max(probs.values())
        ):
            raise ValueError("Invalid local owner distribution")
    device = {r["id"]: r for r in local}
    cloud = {r["id"]: r for r in snap + benchmark.read_rows(benchmark.DIRECTORY / "holdout.jsonl")}
    results = {}
    retrospective = [r for r in prior if r["scenario"] == "holdout"]
    disputed = {"transition-4", "units-1", "units-4"}
    groups = {
        "fresh": rows,
        "retrospective": retrospective,
        "excluding_disputed": [r for r in retrospective if r["id"] not in disputed],
        "allow_clarification": [
            dict(r, acceptable=["clarify"]) if r["id"] in disputed else r for r in retrospective
        ],
    }
    for name, group in groups.items():
        results[name] = {}
        for policy in ("winner", "tracking_only_0.8"):
            rule = benchmark.policies(False)[policy]
            if name == "fresh":
                results[name][policy] = compare(group, device, cloud, rule)
            else:
                results[name][policy] = {
                    label: benchmark.evaluate(group, preds, rule)
                    for label, preds in (("local", device), ("snap", cloud))
                }
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--live", action="store_true")
    group.add_argument("--export", action="store_true")
    group.add_argument("--answers", type=Path, help="Replay local.jsonl and snap.jsonl from this directory")
    args = parser.parse_args()
    if args.live:
        frozen_inputs()
        asyncio.run(benchmark.collect(fresh()[0], OUT / "snap.jsonl"))
    elif args.export:
        export()
    else:
        print(json.dumps(report(args.answers or HERE), indent=2))
