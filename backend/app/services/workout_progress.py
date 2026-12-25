"""Derive records in reporting units without altering the original measurements."""

from decimal import Decimal

KG_PER_LB = Decimal("0.45359237")


def converted(value, source, target):
    weight = Decimal(str(value))
    if source == target:
        return weight
    return weight * KG_PER_LB if source == "lb" else weight / KG_PER_LB


def summary(sets, mode, unit):
    metrics = dict(count=0, reps=0, seconds=0, max=None, volume=None, best={}, one_rm=None)
    for entry in sets:
        if not entry["done"] or entry["kind"] == "warm-up":
            continue
        metrics["count"] += 1
        metrics["seconds"] += entry.get("seconds") or 0
        reps = entry["reps"] or 0
        if mode == "unilateral":
            left = entry.get("left_reps") or reps
            right = entry.get("right_reps") or reps
            metrics["reps"] += left + right
            # Report the best single side, but count every repetition in volume.
            reps = max(left, right)
            volume_reps = left + right
        else:
            metrics["reps"] += reps
            volume_reps = reps * (2 if mode == "per hand" else 1)
        if entry["weight"] is None or not reps:
            continue
        weight = converted(entry["weight"], entry["unit"], unit)
        label = format(weight.quantize(Decimal("0.001")).normalize(), "f")
        metrics["best"][label] = max(metrics["best"].get(label, 0), reps)
        if mode == "assisted":
            continue
        metrics["max"] = max(metrics["max"] or 0, weight)
        if mode in ("total", "per hand", "unilateral"):
            metrics["volume"] = (metrics["volume"] or 0) + weight * volume_reps
            if 1 <= reps <= 10:
                estimate = weight if reps == 1 else weight * (1 + Decimal(reps) / 30)
                metrics["one_rm"] = max(metrics["one_rm"] or 0, estimate)
    for key in ("max", "one_rm", "volume"):
        if metrics[key] is not None:
            metrics[key] = float(round(metrics[key], 3))
    return metrics


def annotate(workouts, library, unit):
    """Rebuild personal bests chronologically, including backdated corrections."""
    best = {}
    for workout in sorted(workouts.values(), key=lambda w: (w["start"], w["id"])):
        for exercise in workout["exercises"]:
            key = exercise["id"]
            mode = library[key]["mode"]
            scores = summary(exercise["sets"], mode, unit)
            exercise["metrics"] = scores
            records = exercise["records"] = []
            previous = best.setdefault(key, {})
            candidates = {
                "max": ("Heaviest", unit),
                "one_rm": ("Estimated 1RM", unit),
                "volume": ("Volume", unit),
                "seconds": ("Duration", "s"),
            }
            if mode == "bodyweight":
                scores["best"]["bodyweight"] = max(
                    (s["reps"] or 0 for s in exercise["sets"] if s["done"] and s["kind"] != "warm-up"),
                    default=0,
                )
            for metric, (label, suffix) in candidates.items():
                value = scores[metric]
                if value and value > previous.get(metric, 0):
                    if metric in previous:
                        records.append(f"{label} · {value:g} {suffix}")
                    previous[metric] = value
            for weight, reps in scores["best"].items():
                if reps > previous.get(weight, 0):
                    if weight in previous:
                        load = "bodyweight" if weight == "bodyweight" else f"{weight} {unit}"
                        records.append(f"{load} · {reps} reps")
                    previous[weight] = reps
