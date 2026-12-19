"""Replay capture, review and historical reassignment over synthetic weeks."""

import argparse
import json
import os
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import httpx

from scripts.task_type_benchmark import DATA, ROOT, lexical, predict, validate
from scripts.task_type_clarification import Clarifier, detect, scenarios
from scripts.task_type_refinement import FIXTURES, LIMITS, propose, qualifies

EVOLUTION = DATA.with_name("evolution.json")
SEEDS = json.loads(DATA.with_name("seeds.json").read_text(encoding="utf-8"))
CATALOGS = ("empty", "names", "unused", "masked", "defined")
ROOTS = json.loads(DATA.with_name("rubric-v2.json").read_text())["aliases"]
CHILDREN = json.loads(FIXTURES.read_text())["labels"]


def mask(seed):
    """Keep the name, structure and word counts while withholding semantic hints."""

    def blank(value):
        return " ".join("item" for _ in value.split())

    return dict(
        name=seed["name"],
        definition=blank(seed["definition"]),
        includes=list(map(blank, seed["includes"])),
        excludes=list(map(blank, seed["excludes"])),
    )


SEED_SYNONYMS = {
    "exercise": {"fitness", "workouts", "physical activity", "workout"},
    "eating": {"meals", "dining"},
    "cooking": {"meal preparation"},
    "household chores": {"housework", "chores"},
    "learning": {"study", "studying"},
    "socialising": {"socializing"},
}


def with_catalog(state, catalog, decide, suppressed=(), *, revised=False):
    """Only a selected suggestion becomes a root in this planner's simulated paths."""
    if catalog == "empty" and not revised:
        return decide(state)
    removed = {name.strip().lower() for name in suppressed}
    hidden = set(state["paths"]) | removed
    if revised:
        for seed, aliases in SEED_SYNONYMS.items():
            if aliases.intersection(hidden):
                hidden.add(seed)
    available = {seed["name"].lower(): seed for seed in SEEDS if seed["name"].lower() not in hidden}
    seeds = [s["name"] if catalog == "names" else s for s in available.values()]
    if catalog in ("defined", "masked"):
        # Keep definitions visible after activation, without offering duplicate roots.
        active = [
            s for s in SEEDS if s["name"].lower() in state["paths"] and s["name"].lower() not in removed
        ]
        if catalog == "masked":
            active = list(map(mask, active))
            seeds = list(map(mask, seeds))
        if active:
            state = dict(state, active_definitions=active)
    answer = decide(state if catalog == "empty" else dict(state, seeds=seeds))
    if isinstance(answer, dict) and set(answer) == {"action", "path"} and isinstance(answer["path"], str):
        path = answer["path"].strip().lower()
        if revised and answer["action"] in ("create", "reuse") and path not in state["paths"]:
            for seed, aliases in SEED_SYNONYMS.items():
                equivalents = aliases | {seed}
                existing = equivalents.intersection(state["paths"])
                if path in equivalents and len(existing) == 1:
                    return dict(action="reuse", path=next(iter(existing)))
        if answer["action"] in ("create", "reuse") and path in removed and path not in state["paths"]:
            return dict(action="abstain", path="")
        if catalog != "empty" and answer["action"] == "reuse" and path in available:
            return dict(action="create", path=path)
    return answer


def matches(record, path, specialized):
    root = record["root"]
    if root is None:
        return path is None
    if not path:
        return False
    actual, _, leaf = path.partition("/")
    if actual not in [root, *ROOTS.get(root, []), *record.get("aliases", [])]:
        return False
    if specialized and record.get("child"):
        return leaf in CHILDREN[record["child"]]
    return not leaf


def review(records, paths, decide, cluster=None):
    buckets = defaultdict(lambda: defaultdict(list))
    for record in records:
        if record["path"] and "lock" not in record:
            buckets[record["path"]][record["task"].strip().casefold()].append(record)
    proposals = []
    for parent, activities in buckets.items():
        if cluster:
            activities = cluster(parent, activities)
        members = []
        groups = []
        for rows in activities.values():
            weeks = len({r["week"] for r in rows})
            minutes = sum(r["minutes"] for r in rows)
            if qualifies(weeks, len(rows), minutes):
                members.append(rows)
                groups.append(
                    dict(activity=rows[0]["task"], weeks=weeks, sessions=len(rows), total_minutes=minutes)
                )
        if len(groups) < 2:
            continue
        case = dict(parent=parent, groups=groups)
        answer = decide(case)
        moves = []
        proposals.append(dict(**case, answer=answer, moves=moves))
        if (
            not isinstance(answer, list)
            or len(answer) != len(groups)
            or not all(isinstance(x, str) for x in answer)
        ):
            continue
        names = [s.strip().lower() for s in answer]
        children = set(names) - {""}
        if len(children) < 2 or any(
            "/" in s or s in ("unspecified", parent.split("/")[-1]) for s in children
        ):
            continue
        for rows, name in zip(members, names, strict=True):
            if name:
                path = f"{parent}/{name}"
                if path not in paths:
                    paths.append(path)
                for row in rows:
                    row["path"] = path
                    moves.append(dict(id=row["id"], to=path))
    return proposals


def reviewed_child(task, path, assignments, corrections):
    if not path or "/" in path or task in corrections:
        return path
    candidates = assignments.get((task, path), set())
    return next(iter(candidates)) if len(candidates) == 1 else path


def remember_moves(assignments, tasks, proposals):
    for proposal in proposals:
        for move in proposal["moves"]:
            assignments[(tasks[move["id"]], proposal["parent"])].add(move["to"])


def simulate(history, reviews, capture, refine, cluster=None, *, remember=False):
    paths = history["initial"].copy()
    records = []
    snapshots = []
    corrections = {}
    assignments = defaultdict(set)
    split_week = history["split_week"]
    for week in range(1, max(reviews) + 1):
        for i, series in enumerate(history["series"]):
            if not series["first"] <= week <= series["last"]:
                continue
            task = series["task"]
            if "lock" in series:
                path = corrections[task] = series["lock"]
                answer = None
                action = "locked"
            else:
                answer = capture(dict(task=task, paths=paths.copy(), corrections=corrections.copy()))
                action, path = validate(answer, paths)
                if action == "invalid" and isinstance(answer, dict) and answer.get("action") == "create":
                    action, path = validate(dict(answer, action="reuse"), paths)
                if action == "create":
                    paths.append(path)
                if remember and action == "reuse":
                    path = reviewed_child(task, path, assignments, corrections)
            after = split_week is not None and week > split_week and "child" in series
            records.append(
                dict(
                    **series,
                    id=f"{week}-{i}",
                    week=week,
                    answer=answer,
                    captured=path,
                    path=path,
                    post_split=after,
                    capture_ok=matches(series, path, after) and action != "invalid",
                )
            )
        if week in reviews:
            proposals = review(records, paths, refine, cluster)
            if remember:
                remember_moves(assignments, {r["id"]: r["task"] for r in records}, proposals)
            due = split_week is not None and week >= split_week
            good = [
                matches(r, r["path"], due) and (r["root"] is not None or r["capture_ok"]) for r in records
            ]
            snapshots.append(
                dict(
                    week=week,
                    paths=paths.copy(),
                    proposals=proposals,
                    expected_split=due,
                    split=any("/" in p for p in paths),
                    total=len(records),
                    correct=sum(good),
                    total_minutes=sum(r["minutes"] for r in records),
                    correct_minutes=sum(r["minutes"] for r, ok in zip(records, good, strict=True) if ok),
                )
            )
    return dict(id=history["id"], records=records, snapshots=snapshots)


def grouped_correctly(rows):
    """Require the right root and a one-to-one child partition, ignoring child wording."""
    mapping = {}
    roots = {}
    for row in rows:
        path = row["path"]
        if "lock" in row and path != row["lock"]:
            return False
        if row["root"] is None:
            if path is not None:
                return False
            continue
        root, _, child = (path or "").partition("/")
        if not matches(row, root, False) or roots.setdefault(row["root"], root) != root:
            return False
        if "/" in child or bool(child) != bool(row.get("child")):
            return False
        if child and mapping.setdefault((root, row["child"]), path) != path:
            return False
    return len(set(mapping.values())) == len(mapping)


def summarize(reports):
    results = []
    for report in reports:
        snapshots = report["snapshots"]
        final = snapshots[-1]
        expected = next((s["week"] for s in snapshots if s["expected_split"]), None)
        rows = report["records"]
        # A split in an unrelated branch cannot satisfy the expected review.
        targets = [r for r in rows if r.get("child")]
        actual = next(
            (
                s["week"]
                for s in snapshots
                for p in s["proposals"]
                if p["moves"] and (not targets or any(matches(r, p["parent"], False) for r in targets))
            ),
            None,
        )
        automated = [r for r in rows if "lock" not in r]
        future = [r for r in automated if r["post_split"]]
        proposals = [p for s in snapshots for p in s["proposals"]]
        # Check the historical assignments at the intended review, before a later review can repair them.
        moved = {
            m["id"]: m["to"]
            for s in snapshots
            if expected and s["week"] <= expected
            for p in s["proposals"]
            for m in p["moves"]
        }
        past = [r for r in automated if expected and r["week"] <= expected and "child" in r]
        roots = [p for p in final["paths"] if "/" not in p]
        cold = report["id"] == "cold-sport"
        excess = max(0, len(roots) - len({r["root"] for r in rows if r["root"]}))
        usage = report.get("usage", {})
        results.append(
            dict(
                catalog=report.get("catalog", "empty"),
                calls=usage.get("calls", 0),
                tokens=usage.get("tokens", 0),
                fragmented=excess > 0,
                excess_roots=excess,
                cold_histories=int(cold),
                cold_grouping_ok=cold and grouped_correctly(rows),
                cold_first_ok=cold and automated[0]["capture_ok"],
                architecture=report["architecture"],
                repetition=report["repetition"],
                history=report["id"],
                expected_week=expected,
                actual_week=actual,
                timing_ok=expected == actual
                and not any(s["split"] and not s["expected_split"] for s in snapshots),
                final_grouping_ok=grouped_correctly(rows),
                historical_grouping_ok=bool(past)
                and grouped_correctly([dict(r, path=moved.get(r["id"], r["captured"])) for r in past]),
                expected_splits=int(expected is not None),
                captures=len(automated),
                capture_correct=sum(r["capture_ok"] for r in automated),
                historical=len(past),
                historical_correct=sum(matches(r, moved.get(r["id"], r["captured"]), True) for r in past),
                future=len(future),
                future_correct=sum(r["capture_ok"] for r in future),
                locked=sum("lock" in r for r in rows),
                lock_errors=sum("lock" in r and r["path"] != r["lock"] for r in rows),
                final_correct=final["correct"],
                total=final["total"],
                minutes=final["total_minutes"],
                correct_minutes=final["correct_minutes"],
                review_candidates=len(proposals),
                final_paths=final["paths"],
            )
        )

    def aggregate(subset):
        return dict(
            histories=len(subset),
            **{
                key: sum(r[key] for r in subset)
                for key in (
                    "tokens",
                    "calls",
                    "fragmented",
                    "excess_roots",
                    "cold_histories",
                    "cold_grouping_ok",
                    "cold_first_ok",
                    "timing_ok",
                    "final_grouping_ok",
                    "historical_grouping_ok",
                    "expected_splits",
                    "captures",
                    "capture_correct",
                    "historical",
                    "historical_correct",
                    "future",
                    "future_correct",
                    "locked",
                    "lock_errors",
                    "final_correct",
                    "total",
                    "minutes",
                    "correct_minutes",
                    "review_candidates",
                )
            },
        )

    catalogs = {}
    totals = {}
    for catalog in sorted({r["catalog"] for r in results}):
        subset = [r for r in results if r["catalog"] == catalog]
        catalogs[catalog] = aggregate(subset)
        for mode in sorted({r["architecture"] for r in subset}):
            key = mode if catalog == "empty" else f"{catalog}/{mode}"
            totals[key] = aggregate([r for r in subset if r["architecture"] == mode])
    return dict(catalogs=catalogs, totals=totals, histories=results)


def write_summary(folder):
    summary = summarize(json.loads((folder / "results.json").read_text(encoding="utf-8")))
    (folder / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary["totals"], indent=2))


def first_tasks():
    tasks = json.loads(DATA.with_name("first-tasks.json").read_text(encoding="utf-8"))
    return dict(
        version=1,
        reviews=[1],
        histories=[
            dict(
                id=task["id"],
                initial=[],
                split_week=None,
                series=[
                    dict(
                        task=task["task"],
                        root=task["root"],
                        aliases=task["aliases"],
                        first=1,
                        last=1,
                        minutes=1,
                    )
                ],
            )
            for task in tasks
        ],
    )


class EvaluationClient(httpx.Client):
    """Retry transient failures on one request without replaying earlier paid decisions."""

    def post(self, *args, **kwargs):
        for attempt in range(4):
            try:
                response = super().post(*args, **kwargs)
                if response.status_code not in (429, 500, 502, 503, 504) or attempt == 3:
                    return response
            except httpx.TransportError:
                if attempt == 3:
                    raise
            time.sleep(2**attempt)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model")
    parser.add_argument(
        "--hybrid",
        action="store_true",
        help="Include joint classification with independent ambiguity detection",
    )
    parser.add_argument(
        "--controls", type=Path, help="Reuse matching joint and split traces from a comparison"
    )
    parser.add_argument(
        "--compare", action="store_true", help="Compare joint, split and selective clarification"
    )
    parser.add_argument(
        "--remember", action="store_true", help="Reuse unique prior review moves for repeated tasks"
    )
    parser.add_argument(
        "--generalize", action="store_true", help="Test reusable child names with revised capture"
    )
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument(
        "--revised", action="store_true", help="Use improved capture and guarded family review"
    )
    parser.add_argument("--catalog", choices=(*CATALOGS, "all"), default="empty")
    suite_args = parser.add_mutually_exclusive_group()
    suite_args.add_argument("--clarification", action="store_true", help="Opposing planner preferences")
    suite_args.add_argument("--first-tasks", action="store_true", help="Isolated first-task coverage probes")
    suite_args.add_argument("--expanded", action="store_true", help="Held-out mixed histories")
    args = parser.parse_args()
    if args.hybrid:
        args.compare = True
    if args.controls and not args.compare:
        parser.error("--controls requires --compare")
    if args.compare:
        if not args.model:
            parser.error("--compare requires --model")
        args.remember = True
    if args.remember:
        args.generalize = True
    if args.generalize:
        args.revised = True
    if args.repeat < 1 or (args.model and not os.getenv("OPENAI_API_KEY")):
        parser.error("Use positive repetitions and set OPENAI_API_KEY for live runs")
    suite = (
        "clarification"
        if args.clarification
        else "first-tasks"
        if args.first_tasks
        else "expanded"
        if args.expanded
        else "evolution"
    )
    data = (
        scenarios()
        if args.clarification
        else first_tasks()
        if args.first_tasks
        else json.loads(DATA.with_name(suite + ".json").read_text(encoding="utf-8"))
    )
    folder = ROOT / "artifacts/task-types" / datetime.now(UTC).strftime(suite + "-%Y%m%dT%H%M%S%fZ")
    folder.mkdir(parents=True)
    print(folder, flush=True)
    controls = {}
    if args.controls:
        for report in json.loads((args.controls / "results.json").read_text(encoding="utf-8")):
            if (
                report["protocol"] != 10
                or report["suite"] != suite
                or report["model"] != args.model
                or report["version"] != data["version"]
                or report["limits"] != LIMITS
            ):
                parser.error("Incompatible control traces")
            controls[report["repetition"], report["architecture"], report["id"], report["catalog"]] = report

    def evaluate(item):
        rep, mode, h, catalog = item
        if args.controls and mode != ("hybrid" if args.hybrid else "selective"):
            return dict(controls[rep, mode, h["id"], catalog], source=args.controls.name)
        usage = dict(calls=0, tokens=0)
        trace = []
        cache = {}
        clarifier = Clarifier(h["id"]) if mode in ("selective", "hybrid") else None
        detections = {}

        def count(response):
            response.read()
            if response.is_success:
                usage["calls"] += 1
                usage["tokens"] += response.json()["usage"]["total_tokens"]

        def capture(state, uncertainty=None):
            return (
                predict(
                    client,
                    args.model,
                    args.model if mode == "split" else None,
                    state,
                    revised=args.revised,
                    uncertainty=uncertainty,
                )
                if args.model
                else lexical(
                    dict(
                        state,
                        paths=state["paths"]
                        + [
                            seed if isinstance(seed, str) else seed["name"].lower()
                            for seed in state.get("seeds", [])
                        ],
                    )
                )
            )

        def refine(case):
            return propose(
                client,
                args.model,
                case,
                {f"group_{i}": g for i, g in enumerate(case["groups"])},
                revised=args.revised,
                generalize=args.generalize,
            )

        def decide(state):
            if mode == "hybrid":

                def independent(info, count):
                    key = (state["task"], tuple(state["paths"]))
                    if key not in detections:
                        detections[key] = detect(client, args.model, state)
                    info.update(detections[key])
                    return joint(state)

                return clarifier.decide(state, independent)
            if clarifier:

                def predict_with_confidence(info, count):
                    context = dict(state, occurrence=min(count, 2))
                    key = json.dumps(context, sort_keys=True)
                    if key in cache:
                        answer, saved = cache[key]
                        info.update(saved)
                        return answer
                    answer = with_catalog(
                        context, catalog, lambda s: capture(s, info), h.get("suppressed", []), revised=True
                    )
                    if validate(answer, state["paths"])[0] != "invalid":
                        cache[key] = (answer, info.copy())
                    return answer

                return clarifier.decide(state, predict_with_confidence)
            return joint(state)

        def joint(state):
            key = json.dumps(state, sort_keys=True)
            if args.revised and key in cache:
                return cache[key]
            answer = with_catalog(state, catalog, capture, h.get("suppressed", []), revised=args.revised)
            if args.revised and validate(answer, state["paths"])[0] != "invalid":
                cache[key] = answer
            return answer

        def cluster(parent, activities):
            from scripts.task_type_clustering import classify, combine

            return combine(
                parent,
                activities,
                lambda p, t: classify(client, args.model, p, t, families=True, check=True),
                trace,
                preserve_eligible=True,
            )

        with EvaluationClient(
            timeout=90,
            headers={"Authorization": "Bearer " + os.getenv("OPENAI_API_KEY", "")},
            event_hooks={"response": [count]},
        ) as client:
            result = simulate(
                h,
                data["reviews"],
                decide,
                refine,
                cluster if args.revised and args.model else None,
                remember=args.remember,
            )
        if clarifier:
            for row, event in zip(
                (r for r in result["records"] if "lock" not in r), clarifier.events, strict=True
            ):
                row["clarification"] = event
        report = dict(
            gate="activity-and-reporting-paths"
            if mode == "hybrid"
            else "intent-first"
            if clarifier
            else None,
            catalog=catalog,
            usage=usage,
            suite=suite,
            model=args.model or "lexical",
            architecture=mode,
            repetition=rep,
            version=data["version"],
            protocol=10
            if args.compare
            else 9
            if args.remember
            else 8
            if args.generalize
            else 7
            if args.revised
            else 2,
            clusters=trace,
            limits=LIMITS,
            **result,
        )
        (folder / f"{catalog}-{rep}-{mode}-{h['id']}.json").write_text(
            json.dumps(report, indent=2), encoding="utf-8"
        )
        print(catalog, rep, mode, h["id"], [s["correct"] for s in result["snapshots"]], flush=True)
        return report

    modes = ["joint", "split"] if args.model else ["offline"]
    if args.compare:
        modes.append("selective")
    if args.hybrid:
        modes.append("hybrid")
    catalogs = CATALOGS if args.catalog == "all" else [args.catalog]
    items = [
        (rep, m, h, c)
        for rep in range(1, args.repeat + 1)
        for h in data["histories"]
        for c in catalogs
        for m in modes
    ]
    with ThreadPoolExecutor(12) as pool:
        reports = list(pool.map(evaluate, items))
    (folder / "results.json").write_text(json.dumps(reports, indent=2), encoding="utf-8")
    write_summary(folder)


if __name__ == "__main__":
    main()
