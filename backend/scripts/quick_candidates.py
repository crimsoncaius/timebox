"""Development-only Quick owner comparison. Only --live calls SubQ."""

import argparse
import asyncio
import hashlib
import json
from pathlib import Path
from time import perf_counter

from app.ai import decisions, providers
from app.services import assistant_ambient as router
from scripts.quick_context import families
from scripts.quick_owner_benchmark import ROOT, case_id, read_rows, score

OUT = ROOT.parents[2] / "artifacts/q1-candidates"
PROMPT = router.QUICK_OWNER_PROMPT
CHOICES = router.QUICK_OWNER_CHOICES


def key(state):
    return hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()[:16]


def matrix(split="development"):
    if split not in {"development", "holdout"}:
        raise ValueError("Unknown split")
    inputs, rows = {}, []

    def register(message, activity=None):
        state = dict(message=message, origin={"page": "quick"}, references={})
        if activity:
            state["current_activity"] = {"label": activity}
        uid = key(state)
        inputs[uid] = state
        return uid

    for c in read_rows(ROOT / f"{split}.jsonl"):
        uid = register(c["message"])
        rows.append(dict(c, base=uid, visible=uid, scenario=split))
    for f in families(split):
        msg = f["message"]
        base = register(msg)
        for kind, label in [("idle", None), ("related", f["label"]), ("unrelated", "Driving")]:
            # Explicit requests keep their intent, even with a tempting timer match.
            owner = f["explicit"] or ("continue" if kind == "related" else "habits")
            rows.append(
                dict(
                    message=msg,
                    owner=owner,
                    base=base,
                    visible=register(msg, label),
                    scenario=kind,
                    explicit=bool(f["explicit"]),
                )
            )
    return inputs, rows


async def collect(inputs, path):
    if not providers.decisions_ready():
        raise ValueError("SubQ key required")
    signature = key(decisions.payload({}, {"owner": (PROMPT, CHOICES)}))
    done = read_rows(path) if path.exists() else []
    if any(p["contract"] != signature for p in done):
        raise ValueError("Use a new results directory for different instructions")
    known = {p["id"] for p in done}
    gate = asyncio.Semaphore(4)
    with path.open("a") as file:

        async def run(uid, state):
            async with gate:
                start = perf_counter()
                try:
                    result = await decisions.choose(
                        state, {"owner": (PROMPT, CHOICES)}, timeout=3, stage="owner"
                    )
                except providers.ProviderUnavailable:
                    return
                answer = result["owner"]
                if answer:
                    print(
                        json.dumps(
                            dict(
                                id=uid,
                                contract=signature,
                                choice=answer.choice,
                                confidence=answer.confidence,
                                ms=(perf_counter() - start) * 1000,
                            )
                        ),
                        file=file,
                        flush=True,
                    )

        await asyncio.gather(*(run(k, s) for k, s in inputs.items() if k not in known))
    print("SubQ predictions", len(read_rows(path)), "of", len(inputs))


def report(inputs, rows, path):
    predictions = read_rows(path)
    by_id = {p["id"]: p for p in predictions}
    if len(predictions) != len(inputs) or by_id.keys() != inputs.keys():
        raise ValueError("Expected exactly one answer per visible state")

    def summarize(group, arm):
        return score(group, [dict(by_id[r[arm]], id=case_id(r)) for r in group])

    results = {}
    for kind in ("development", "idle", "related", "unrelated"):
        group = [r for r in rows if r["scenario"] == kind]
        results[kind] = summarize(group, "visible")
        if kind in ("related", "unrelated"):
            results[kind]["blind"] = summarize(group, "base")
            for measure in ("raw", "effective"):
                changes = []
                for row in group:
                    pair = [summarize([row], arm)[measure] for arm in ("base", "visible")]
                    changes.append(pair[1] - pair[0])
                results[kind][measure + "_changes"] = dict(corrected=changes.count(1), lost=changes.count(-1))
            for explicit in (True, False):
                subset = [r for r in group if r["explicit"] == explicit]
                for field in ("visible", "base"):
                    results[kind][f"{explicit}_{field}"] = summarize(subset, field)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--score", type=str)
    args = parser.parse_args()
    inputs, rows = matrix()
    if args.score:
        print(json.dumps(report(inputs, rows, Path(args.score)), indent=2))
        return
    OUT.mkdir(exist_ok=True, parents=True)
    (OUT / "inputs.json").write_text(json.dumps(inputs))
    if args.live:
        asyncio.run(collect(inputs, OUT / "snap.jsonl"))


if __name__ == "__main__":
    main()
