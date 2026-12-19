"""Offline failure ledger for evolution traces, saved semantic grades and grouping probes."""

import argparse
import json
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path

from scripts.task_type_evolution import matches, remember_moves, reviewed_child
from scripts.task_type_evolution_grade import key

# Extend the frozen rubric only at the same depth. Do not canonicalize user-owned roots.
ROOT_ALIASES = {
    "design": {"creative design"},
    "entertainment": {"watching entertainment"},
    "cooking": {"meal preparation", "food preparation", "meal prep"},
    "meals": {"meal time"},
    "meetings": {"team meetings", "meeting attendance"},
    "sleep": {"sleeping"},
    "communication": {"email communication", "email correspondence"},
    "administration": {"administrative work", "financial administration", "financial management"},
    "planning": {"schedule planning"},
    "chores": {"household cleaning"},
    "healthcare": {"receiving healthcare"},
    "rest": {"taking a break"},
    "caregiving": {"dependent care"},
}
LEAF_ALIASES = {
    "fiction": {"reading fiction", "read fiction", "read novels", "reading novels", "novel reading"},
    "academic": {"read textbooks", "reading textbooks", "reading for study"},
}


def assess(row, final):
    path = row["path" if final else "captured"]
    specialized = final or row["post_split"]
    strict = matches(row, path, specialized) if final else row["capture_ok"]
    if row["root"] is None:
        strict = strict and row["capture_ok"]
    if strict:
        return True, True
    if not path:
        return False, False
    root, sep, leaf = path.partition("/")
    if root in ROOT_ALIASES.get(row["root"], ()):
        root = row["root"]
    if specialized and leaf in LEAF_ALIASES.get(row.get("child"), ()):
        return False, matches(row, root, False)
    return False, matches(row, root + sep + leaf, specialized)


def cause(row, final, passed, created):
    if passed:
        return "grader", "Missing equivalent wording in the strict rubric"
    path = row["path" if final else "captured"]
    if row["root"] is None:
        return "capture", "Expected a valid abstention"
    if not path:
        return "capture", "Missing or invalid assignment"
    root, sep, _ = path.partition("/")
    if not matches(row, root, False) and root not in ROOT_ALIASES.get(row["root"], ()):
        if row["root"] == "fitness":
            return "capture", "Failed to preserve the planner's existing root"
        return "capture", "Wrong activity or root scope"
    if sep:
        if path in created and row["task"] in created[path]:
            return "review", "Child name or scope chosen during subdivision"
        return "capture", "Selected an unsuitable existing child"
    if any(p.startswith(root + "/") for p in created) and row["post_split"]:
        return "capture", "Remained at parent after subdivision"
    return "review", "Missing expected specialization"


def replay_memory(h):
    """One-step capture counterfactual. Freeze subsequent proposals and model responses."""
    assignments = defaultdict(set)
    corrections = {}
    tasks = {r["id"]: r["task"] for r in h["records"]}
    snapshots = iter(h["snapshots"])
    s = next(snapshots, None)
    changes = []
    for r in h["records"]:
        while s and s["week"] < r["week"]:
            remember_moves(assignments, tasks, s["proposals"])
            s = next(snapshots, None)
        if "lock" in r:
            corrections[r["task"]] = r["lock"]
            continue
        path = reviewed_child(r["task"], r["captured"], assignments, corrections)
        if path != r["captured"]:
            updated = dict(r, captured=path, capture_ok=matches(r, path, r["post_split"]))
            changes.append(
                dict(
                    history=h["id"],
                    catalog=h["catalog"],
                    architecture=h["architecture"],
                    repetition=h["repetition"],
                    record=r["id"],
                    task=r["task"],
                    original=r["captured"],
                    proposed=path,
                    before=assess(r, False)[1],
                    after=assess(updated, False)[1],
                )
            )
    return changes


def audit(histories, grades):
    counts = defaultdict(Counter)
    issues = []
    history_issues = []
    for h in histories:
        identity = {k: h[k] for k in ("architecture", "repetition", "catalog")}
        identity["history"] = h["id"]
        tasks = {r["id"]: r["task"] for r in h["records"]}
        created = defaultdict(set)
        assigned = {r["id"]: r["captured"] for r in h["records"]}
        expected_roots = {r["root"] for r in h["records"] if r["root"]}
        roots = [p for p in h["snapshots"][-1]["paths"] if "/" not in p]
        if len(roots) > len(expected_roots):
            history_issues.append(dict(**identity, owner="capture", reason="Excess roots", paths=roots))
        for snapshot in h["snapshots"]:
            for proposal in snapshot["proposals"]:
                for move in proposal["moves"]:
                    created[move["to"]].add(tasks[move["id"]])
                    assigned[move["id"]] = move["to"]
            for r in h["records"]:
                if r["week"] > snapshot["week"]:
                    continue
                path = assigned[r["id"]]
                if "lock" in r:
                    if path != r["lock"]:
                        history_issues.append(
                            dict(
                                **identity,
                                record=r["id"],
                                week=snapshot["week"],
                                owner="review",
                                reason="Changed locked choice",
                            )
                        )
                    continue
                if not r.get("child"):
                    continue
                specialized = bool(path and "/" in path)
                if specialized != snapshot["expected_split"]:
                    owner = "review" if path and matches(r, path.partition("/")[0], False) else "capture"
                    history_issues.append(
                        dict(
                            **identity,
                            record=r["id"],
                            week=snapshot["week"],
                            owner=owner,
                            reason="Premature split" if specialized else "Missing child at review",
                            actual=path,
                        )
                    )
        for row in h["records"]:
            if "lock" in row:
                continue
            for phase in ("capture", "final"):
                final = phase == "final"
                strict, passed = assess(row, final)
                grade = grades[key(row, final)]
                if row["root"] is None and not row["capture_ok"]:
                    grade = "wrong"
                for group in ("all", h["architecture"], h["catalog"] + "/" + h["architecture"]):
                    totals = counts[group]
                    totals[phase + "_total"] += 1
                    totals[phase + "_strict"] += strict
                    totals[phase + "_reviewed"] += passed
                if strict and grade == "equivalent":
                    continue
                owner, reason = cause(row, final, passed, created)
                if strict:
                    reason = "Semantic judge rejected an accepted fixture label"
                _, expected, actual = json.loads(key(row, final))
                issues.append(
                    dict(
                        **identity,
                        record=row["id"],
                        task=row["task"],
                        phase=phase,
                        expected=expected,
                        actual=actual,
                        strict=strict,
                        reviewed=passed,
                        judge=grade,
                        owner=owner,
                        reason=reason,
                    )
                )
    return dict(
        counts=counts,
        issues=issues,
        history_issues=history_issues,
        memory_replay=[change for h in histories for change in replay_memory(h)],
    )


def audit_probes(data):
    issues = []
    rows = data["rows"] + data.get("transfer", [])
    for row in rows:
        expected = row["expected"]
        actual = row["answer"]
        if actual is None:
            issues.append(dict(id=row["id"], owner="clustering", reason="Invalid partition"))
            actual = list(range(len(expected)))
        for i, j in combinations(range(len(expected)), 2):
            together = expected[i] == expected[j]
            if together != (actual[i] == actual[j]):
                issues.append(
                    dict(
                        id=row["id"],
                        owner="clustering",
                        reason="Missed link" if together else "False merge",
                        labels=[row["labels"][i], row["labels"][j]],
                    )
                )
    return dict(total=len(rows), correct=sum(r["correct"] for r in rows), issues=issues)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path, nargs="+")
    parser.add_argument("--rubric", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    grades = json.loads(args.rubric.read_text(encoding="utf-8"))["grades"]
    results = {}
    for path in args.inputs:
        if path.is_dir():
            results[path.name] = audit(
                json.loads((path / "results.json").read_text(encoding="utf-8")), grades
            )
        else:
            results[path.name] = audit_probes(json.loads(path.read_text(encoding="utf-8")))
    args.output.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
