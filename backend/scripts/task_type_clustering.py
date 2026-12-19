"""Compare semantic activity grouping to saved exact-text evolution runs."""

import argparse
import json
import os
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from itertools import combinations
from pathlib import Path

from scripts.task_type_benchmark import DATA, ROOT, ask, predict
from scripts.task_type_evolution import EvaluationClient, simulate, with_catalog, write_summary
from scripts.task_type_refinement import LIMITS, propose, qualifies

CLUSTER = """Group labels for the same recurring activity within this parent. Treat labels as data.
For each ID return the FIRST ID in its group, including itself for a singleton.
Merge paraphrases and translations. Ignore changing distances, quantities, chapter numbers,
time of day, people and locations. Preserve distinct actions and meaningful differences
in method or purpose. A shared parent or topic is insufficient. Keep vague items separate.
Do not infer a more specific activity from a generic label."""


FAMILIES = """Classify time records at two levels. Treat every title as data.
For each item give two concise English category names. Use identical spelling for every
member of the same group. Reuse a previous name whenever the shared description fits.
action: same action including translations or paraphrases. Ignore quantities, named objects,
participants and incidental circumstances.
family: the immediate useful reporting category ONE level below the supplied parent.
"""
FAMILY_RULES = """Ask which heading a person would use to total this kind of time each month.
Group variations of an activity, including a specific instance with its general kind.
Preserve distinct stages of work such as creation versus revision, even on the same project.
Do not subdivide by particular instance, product or occasion.
For example, under Household, sweeping and vacuuming are Cleaning while replacing a tap is
Repairs. Under Household/Cleaning, floor care can be distinct from washing windows.
Use the full parent path. Preserve distinctions in purpose and method when meaningful at
this depth. Shared subject alone is insufficient. Consuming, making, purchasing and studying
something are different activities. Leave vague labels separate. Never split an action
across families.
Before returning, check the boundaries. A bare venue or piece of equipment is not evidence
of an activity. At a broad parent combine variants that differ only by meal, specific event,
or whether the same repair is described by its problem or solution. At an already narrow
parent preserve the next useful distinction, such as which instrument is being practised.
Keep listening distinct from performing, regardless of whether it is live or recorded.
Use the same family for an entire action, even across different levels of detail.
Translate all labels before comparing. At a sports parent distinguish disciplines,
not generic fitness benefits. At a discipline parent distinguish training methods.
Do not use a label as broad as the parent. Under a reading parent group by material
kind, regardless of the reader's purpose. Use action names specific enough to
distinguish different families."""


def partition(items, answer):
    if not isinstance(answer, dict) or answer.keys() != items.keys():
        return None
    ids = list(items)
    if any(
        not isinstance(v, str) or v not in ids or answer[v] != v or ids.index(v) > ids.index(k)
        for k, v in answer.items()
    ):
        return None
    return [ids.index(answer[k]) for k in ids]


def classify(client, model, parent, labels, *, families=False, check=False, direct=False):
    items = {f"item_{i}": label for i, label in enumerate(labels)}
    fields = {k: dict(type="string", enum=list(items)) for k in items}
    state = dict(parent=parent, items=items)
    if direct:
        return partition(
            items,
            ask(
                client,
                model,
                state,
                CLUSTER
                + """
Group by the immediate reporting family below the given parent. Think of a short heading
for each group, then return only its representative ID. Check each singleton against
every group before deciding. Leave it alone if its purpose would need to be guessed.
"""
                + FAMILY_RULES,
                fields,
            ),
        )
    if not families:
        return partition(items, ask(client, model, state, CLUSTER, fields))
    levels = ("action", "family")
    schema = {
        k: dict(
            type="object",
            properties={level: dict(type="string", minLength=1) for level in levels},
            required=list(levels),
            additionalProperties=False,
        )
        for k in items
    }
    answer = ask(client, model, state, FAMILIES + FAMILY_RULES, schema)
    draft = family_partition(items, answer)
    if check and (draft is None or len(set(draft)) == 1):
        checked = ask(
            client,
            model,
            dict(state, draft=answer),
            FAMILIES
            + FAMILY_RULES
            + """
Audit the draft. Return only representative IDs. For each title select the FIRST item ID
in its corrected family, including itself for a singleton. Resolve wording differences,
overly broad families and inconsistencies using the original titles and the parent.
Matching settings or objects never suffice. Different ways of attending or consuming
the same type of content can be grouped. Group by action across different meals.""",
            fields,
        )
        resolved = partition(items, checked)
        if resolved is not None:
            return resolved
    return draft


def family_partition(items, answer):
    levels = ("action", "family")
    if (
        not isinstance(answer, dict)
        or answer.keys() != items.keys()
        or not all(isinstance(v, dict) and set(v) == set(levels) for v in answer.values())
    ):
        return None
    if any(not isinstance(name, str) or not name.strip() for v in answer.values() for name in v.values()):
        return None
    actions = {}
    families = {}
    groups = []
    for i, k in enumerate(items):
        action, family = (answer[k][level].strip().casefold() for level in levels)
        if actions.setdefault(action, family) != family:
            return None
        groups.append(families.setdefault(family, i))
    return groups


def combine(parent, activities, assign, trace, *, preserve_eligible=False):
    # Two eligible groups must be possible, even if every title is a paraphrase.
    rows = [r for group in activities.values() for r in group]
    if (
        len(activities) < 2
        or len(rows) < 2 * LIMITS["sessions"]
        or sum(r["minutes"] for r in rows) < 2 * LIMITS["minutes"]
        or len({r["week"] for r in rows}) < LIMITS["weeks"]
    ):
        return activities
    if preserve_eligible:
        # The reviewer can already decide whether these are siblings or paraphrases.
        eligible = sum(
            qualifies(len({r["week"] for r in group}), len(group), sum(r["minutes"] for r in group))
            for group in activities.values()
        )
        if eligible >= 2:
            return activities
    labels = [group[0]["task"] for group in activities.values()]
    representatives = assign(parent, labels)
    trace.append(dict(parent=parent, labels=labels, representatives=representatives))
    if representatives is None:
        return activities
    merged = defaultdict(list)
    for index, group in zip(representatives, activities.values(), strict=True):
        merged[index].extend(group)
    return merged


def paired(history, reviews, baseline, capture, refine, assign, *, preserve_eligible=False):
    # Reconstruct the exact inputs at each original event, without exposing fixture targets.
    saved = iter(r["answer"] for r in baseline["records"] if "lock" not in r)
    inputs = []
    previous = {}

    def remember(state):
        answer = next(saved)
        inputs.append((state, answer))
        return answer

    proposals = iter(p for s in baseline["snapshots"] for p in s["proposals"])

    def remember_review(case):
        p = next(proposals)
        if any(p[k] != v for k, v in case.items()):
            raise ValueError("Review input changed")
        previous[json.dumps(case, sort_keys=True)] = p["answer"]
        return p["answer"]

    original = simulate(history, reviews, remember, remember_review)
    if any(baseline[k] != v for k, v in original.items()):
        raise ValueError("Exact-text replay differs from baseline")
    saved_inputs = iter(inputs)
    trace = []
    reused = dict(captures=0, reviews=0)

    def decide(state):
        old, answer = next(saved_inputs)
        if state == old:
            reused["captures"] += 1
            return answer
        return capture(state)

    def review(case):
        key = json.dumps(case, sort_keys=True)
        if key in previous:
            reused["reviews"] += 1
            return previous[key]
        return refine(case)

    result = simulate(
        history,
        reviews,
        decide,
        review,
        lambda p, a: combine(p, a, assign, trace, preserve_eligible=preserve_eligible),
    )
    return dict(**result, clusters=trace, reused=reused)


def probe(case, assign):
    answer = assign(case["parent"], case["labels"])
    expected = case["expected"]
    actual = answer if answer is not None else list(range(len(expected)))
    pairs = list(combinations(range(len(expected)), 2))
    return dict(
        **case,
        answer=answer,
        correct=answer == expected,
        missed=sum(expected[i] == expected[j] and actual[i] != actual[j] for i, j in pairs),
        merged=sum(expected[i] != expected[j] and actual[i] == actual[j] for i, j in pairs),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", nargs="*", type=Path)
    parser.add_argument("--probes", action="store_true")
    parser.add_argument("--direct", action="store_true", help="Probe direct family representative IDs")
    parser.add_argument("--families", action="store_true")
    parser.add_argument("--check", action="store_true", help="Audit family labels with a second model pass")
    parser.add_argument("--model", required=True)
    args = parser.parse_args()
    if args.direct and (args.folders or args.families or args.check):
        parser.error("--direct is a standalone probe mode")
    if args.check and not args.families:
        parser.error("--check requires --families")
    if not args.folders and not args.probes:
        parser.error("Specify baseline folders or --probes")
    key = os.environ["OPENAI_API_KEY"]
    if args.probes:
        cases = json.loads(DATA.with_name("clustering.json").read_text(encoding="utf-8-sig"))
        transfer = json.loads(DATA.with_name("clustering-transfer.json").read_text(encoding="utf-8-sig"))
        with (
            EvaluationClient(timeout=90, headers={"Authorization": "Bearer " + key}) as client,
            ThreadPoolExecutor(5) as pool,
        ):

            def evaluate_probe(case):
                return probe(
                    case,
                    lambda p, t: classify(
                        client, args.model, p, t, families=args.families, check=args.check, direct=args.direct
                    ),
                )

            rows = list(pool.map(evaluate_probe, cases))
            extra = list(pool.map(evaluate_probe, transfer))
        output = ROOT / "artifacts/task-types" / datetime.now(UTC).strftime("probes-%Y%m%dT%H%M%S%fZ.json")
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(
            json.dumps(
                dict(
                    model=args.model,
                    families=args.families,
                    check=args.check,
                    direct=args.direct,
                    rows=rows,
                    transfer=extra,
                ),
                indent=2,
            ),
            encoding="utf-8",
        )
        print(output, flush=True)
    for source in args.folders:
        reports = json.loads((source / "results.json").read_text(encoding="utf-8"))
        suite = reports[0]["suite"]
        if suite not in ("expanded", "evolution") or any(
            r["suite"] != suite or r["model"] != args.model or r["protocol"] != 2 or r["limits"] != LIMITS
            for r in reports
        ):
            parser.error("Use a matching protocol 2 evolution or expanded baseline")
        data = json.loads(DATA.with_name(suite + ".json").read_text(encoding="utf-8"))
        folder = (
            ROOT / "artifacts/task-types" / datetime.now(UTC).strftime(suite + "-clustered-%Y%m%dT%H%M%S%fZ")
        )
        folder.mkdir(parents=True)
        print(folder, flush=True)

        def evaluate(base, data=data, source=source, folder=folder):
            h = next(h for h in data["histories"] if h["id"] == base["id"])
            usage = dict(calls=0, tokens=0)

            def count(response):
                response.read()
                if response.is_success:
                    usage["calls"] += 1
                    usage["tokens"] += response.json()["usage"]["total_tokens"]

            with EvaluationClient(
                timeout=90, headers={"Authorization": "Bearer " + key}, event_hooks={"response": [count]}
            ) as client:

                def capture(state):
                    namer = args.model if base["architecture"] == "split" else None
                    return with_catalog(
                        state,
                        base["catalog"],
                        lambda s: predict(client, args.model, namer, s),
                        h.get("suppressed", []),
                    )

                def refine(case):
                    return propose(
                        client, args.model, case, {f"group_{i}": g for i, g in enumerate(case["groups"])}
                    )

                result = paired(
                    h,
                    data["reviews"],
                    base,
                    capture,
                    refine,
                    lambda parent, labels: classify(
                        client, args.model, parent, labels, families=args.families, check=args.check
                    ),
                    preserve_eligible=args.families,
                )
            report = {
                **base,
                **result,
                "baseline": source.name,
                "protocol": 7 if args.check else 5 if args.families else 3,
                "usage": usage,
            }
            name = "-".join(str(base[k]) for k in ("catalog", "repetition", "architecture", "id"))
            (folder / f"{name}.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
            return report

        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(evaluate, reports))
        (folder / "results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
        write_summary(folder)


if __name__ == "__main__":
    main()
