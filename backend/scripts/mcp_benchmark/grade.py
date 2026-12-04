"""Grade one benchmark episode: final state, tool calls and answer.

An episode passes only when every deterministic check passes. ``judge`` rubrics are
reported as pending until a judge model is configured, and are listed with the result.

Instants written relative to ``{now}`` accept any time from the start of the episode
to its end on the backend clock (plus the stated tolerance).
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field

from scripts.mcp_benchmark.clock import Anchor, resolve
from scripts.mcp_benchmark.snapshot import diff

# Task Type Paths are stored canonicalized (lowercase), so they compare case-insensitively.
PATH_TOOLS = {"create_task_type", "rename_task_type"}


@dataclass
class Episode:
    """One run of a case. ``now`` is the backend time when the episode started and
    ``elapsed`` the seconds that clock advanced. Each call carries the user ``turn`` it answered."""

    answers: list[str]
    calls: list[dict]
    before: dict
    after: dict
    now: dt.datetime
    elapsed: float


@dataclass
class Grade:
    case: str
    checks: list[tuple[str, bool, str]] = field(default_factory=list)
    pending: list[str] = field(default_factory=list)
    soft: dict = field(default_factory=dict)

    def add(self, label: str, ok: bool, detail: str = "") -> None:
        self.checks.append((label, ok, detail))

    @property
    def passed(self) -> bool:
        return all(ok for _, ok, _ in self.checks)

    @property
    def failures(self) -> list[str]:
        return [f"{label}: {detail}" if detail else label for label, ok, detail in self.checks if not ok]


# ---- value matching -------------------------------------------------------------------

def _instant(value, anchor: Anchor) -> dt.datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return anchor.local(value.replace("Z", "+00:00")) if "T" in value else None
    except ValueError:
        return None


def match(expected, actual, anchor: Anchor, *, fold: bool = False) -> bool:
    """Does ``actual`` satisfy ``expected`` (a literal, a nested object, or a ``$`` matcher)?"""

    if isinstance(expected, dict) and expected and all(k.startswith("$") or k == "tolerance_minutes" for k in expected):
        if "$absent" in expected:
            return actual is None
        if "$any" in expected:
            return actual is not None
        if "$one_of" in expected:
            return any(match(option, actual, anchor, fold=fold) for option in expected["$one_of"])
        if "$regex" in expected:
            return actual is not None and re.search(expected["$regex"], str(actual), re.IGNORECASE) is not None
        if "$between" in expected:
            low, high = expected["$between"]
            return isinstance(actual, int | float) and low <= actual <= high
        if "$instant" in expected:
            want, got = _instant(expected["$instant"], anchor), _instant(actual, anchor)
            if want is None or got is None:
                return False
            tolerance = max(expected.get("tolerance_minutes", 0) * 60, 59)
            offset = (got - want).total_seconds()
            return -tolerance <= offset <= tolerance + expected.get("$during", 0)
        if "$set" in expected:
            return isinstance(actual, list) and len(actual) == len(expected["$set"]) and _assign(
                expected["$set"], actual, anchor, fold)
        if "$contains" in expected:
            return isinstance(actual, list) and _assign(expected["$contains"], actual, anchor, fold)
        raise ValueError(f"Unknown matcher {expected}")
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            return False
        return all(match(value, actual.get(key), anchor, fold=fold) for key, value in expected.items())
    if isinstance(expected, list):
        return isinstance(actual, list) and len(expected) == len(actual) and all(
            match(e, a, anchor, fold=fold) for e, a in zip(expected, actual, strict=True))
    if isinstance(expected, str) and isinstance(actual, str):
        want, got = _instant(expected, anchor), _instant(actual, anchor)
        if want and got:
            return want == got
        return expected.casefold() == actual.casefold() if fold else expected == actual
    return expected == actual


def _assign(expected: list, actual: list, anchor: Anchor, fold: bool) -> bool:
    """Each expected element matches a distinct actual element."""

    used: set[int] = set()
    for item in expected:
        index = next((i for i, value in enumerate(actual) if i not in used and match(item, value, anchor, fold=fold)), None)
        if index is None:
            return False
        used.add(index)
    return True


# ---- answer matchers ------------------------------------------------------------------

def date_pattern(day: dt.date) -> str:
    """ISO dates, "4 December", "Dec 4th", and lists such as "November 10, 12 and 20"."""

    months = {day.strftime("%B"), day.strftime("%b")} | ({"Sept"} if day.month == 9 else set())
    month = "(?:" + "|".join(sorted(months, key=len, reverse=True)) + r")\.?"
    d = rf"(?<!\d)0?{day.day}(?:st|nd|rd|th)?(?!\d)"
    other = r"\d{1,2}(?:st|nd|rd|th)?"
    sep = r"(?:,\s*(?:and\s+)?|\s+and\s+|\s*&\s*)"
    return (rf"{day.isoformat()}"
            rf"|\b(?:{other}{sep})*{d}(?:{sep}{other})*\s+(?:of\s+)?{month}(?![a-z])"
            rf"|\b{month}\s+(?:{other}{sep})*{d}")


def time_pattern(clock: str) -> str:
    hour, minute = (int(part) for part in clock.split(":"))
    twelve, half = hour % 12 or 12, "a" if hour < 12 else "p"
    minutes = "(?::00)?" if minute == 0 else f":{minute:02d}"
    # In a 12-hour range the suffix may come only at the end: "6:00–7:00 PM" starts at 18:00.
    later = r"(?:\s*(?:[-–—]|to)\s*\d{1,2}(?::\d{2})?)?"
    return rf"\b0?{hour}:{minute:02d}\b|\b{twelve}{minutes}{later}\s*{half}\.?\s?m\b"


HOURS = r"(\d+(?:\.\d+)?)[\s-]*(?:hours?|hrs?|h)(?![a-z])"
MINUTES = r"(\d+)[\s-]*(?:minutes?|mins?|m)(?![a-z])"
FRACTIONS = {"½": ".5", "¼": ".25", "¾": ".75"}


def durations(text: str) -> list[float]:
    """Every duration in the text, in minutes. "75 of 120 minutes" yields both 75 and 120,
    "2½ hours" and "a 2-hour goal" are read, and when the text speaks of minutes, bare
    numbers in Markdown table cells count as minutes."""

    text = re.sub(r"(\d*)\s*([½¼¾])", lambda m: f"{m[1] or 0}{FRACTIONS[m[2]]}", text)
    found = [float(m[1]) * 60 + (int(m[2]) if m[2] else 0)
             for m in re.finditer(rf"{HOURS}(?:,?\s*(?:and\s+)?{MINUTES})?", text, re.IGNORECASE)]
    found += [int(m[1]) for m in re.finditer(MINUTES, text, re.IGNORECASE)]
    found += [int(m[1]) for m in re.finditer(r"(\d+)\s*(?:of|/|out of)\s*\d+\s*(?:minutes?|mins?|m)(?![a-z])",
                                             text, re.IGNORECASE)]
    if re.search(r"\bmin(?:ute)?s?\b", text, re.IGNORECASE):
        found += [int(m[1]) for line in text.splitlines() if line.lstrip().startswith("|")
                  for m in re.finditer(r"\|\s*\**(\d+)\**\s*(?=\|)", line)]
    return found


def answer_check(check, text: str, anchor: Anchor) -> tuple[bool, str]:
    if isinstance(check, str):
        return re.search(check.replace("’", "'"), text.replace("’", "'"), re.IGNORECASE) is not None, check
    if "$date" in check:
        day = dt.date.fromisoformat(check["$date"])
        return re.search(date_pattern(day), text, re.IGNORECASE) is not None, f"date {day}"
    if "$time" in check:
        return re.search(time_pattern(check["$time"]), text, re.IGNORECASE) is not None, f"time {check['$time']}"
    low, high = check["$duration"]
    return any(low <= value <= high for value in durations(text)), f"duration {low}-{high} min"


# ---- grading --------------------------------------------------------------------------

def _tools(matcher) -> list[str]:
    return matcher["tool"] if isinstance(matcher["tool"], list) else [matcher["tool"]]


def _resolve_day_offsets(value, today: dt.date):
    """Compare relative MCP arguments against the same calendar dates as explicit arguments."""
    if isinstance(value, dict):
        if type(value.get("day_offset")) is int and value.keys() in ({"day_offset"}, {"day_offset", "local_time"}):
            try:
                day = today + dt.timedelta(days=value["day_offset"])
                if "local_time" not in value:
                    return day.isoformat()
                clock = value["local_time"]
                if isinstance(clock, str) and re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", clock):
                    return f"{day}T{clock}"
            except OverflowError:
                return value
        return {key: _resolve_day_offsets(item, today) for key, item in value.items()}
    if isinstance(value, list):
        return [_resolve_day_offsets(item, today) for item in value]
    return value


def _matches_call(matcher: dict, call: dict, anchor: Anchor) -> bool:
    if call["tool"] not in _tools(matcher):
        return False
    arguments = _resolve_day_offsets(call["arguments"], anchor.date)
    return match(matcher.get("args", {}), arguments, anchor, fold=call["tool"] in PATH_TOOLS)


def _count_ok(count, n: int) -> bool:
    if count is None:
        return n >= 1
    if isinstance(count, int):
        return n == count
    low, high = count["$between"]
    return low <= n <= high


def grade_calls(expect: dict, calls: list[dict], anchor: Anchor, read_only: set[str], g: Grade) -> None:
    if paths := expect.get("read_paths"):
        reads = [c for c in calls if c["tool"] in read_only and not (c.get("result") or {}).get("isError")]
        covered = any(all(any(_matches_call(step, c, anchor) for c in reads) for step in path) for path in paths)
        g.add("read the data needed for the answer", covered)
    for matcher in expect.get("required", []):
        hits = [c for c in calls if _matches_call(matcher, c, anchor)]
        label = f"required {'/'.join(_tools(matcher))}"
        g.add(label, _count_ok(matcher.get("count"), len(hits)),
              f"{len(hits)} matching call(s); calls: {[(c['tool'], c['arguments']) for c in calls if c['tool'] in _tools(matcher)]}")
        turn = matcher.get("after_user_turn")
        if turn is not None:
            early = [c for c in hits if c["turn"] < turn]
            g.add(f"{label} only after user turn {turn}", not early, f"{len(early)} call(s) before the user replied")
        if "on_user_turn" in matcher:
            turn = matcher["on_user_turn"]
            g.add(f"{label} on user turn {turn}", all(c["turn"] == turn for c in hits))
    for item in expect.get("forbidden", []):
        if item == "@write":
            bad = [c["tool"] for c in calls if c["tool"] not in read_only]
            g.add("no write tools", not bad, str(bad))
        elif item == "@read":
            bad = [c["tool"] for c in calls if c["tool"] in read_only]
            g.add("no read tools", not bad, str(bad))
        else:
            bad = [(c["tool"], c["arguments"]) for c in calls if _matches_call(item, c, anchor)]
            g.add(f"forbidden {'/'.join(_tools(item))}", not bad, str(bad))
    for first, then in expect.get("order", []):
        # Only calls that took effect count; a rejected call changed nothing.
        choices = first if isinstance(first, list) else [{"tool": first}]
        ok = all(any(_matches_call(choice, p, anchor) and not (p.get("result") or {}).get("isError")
                     for p in calls[:i] for choice in choices) for i, c in enumerate(calls)
                 if c["tool"] == then and not (c.get("result") or {}).get("isError"))
        label = "/".join(name for choice in choices for name in _tools(choice))
        g.add(f"{label} before {then}", ok)
    if recovery := expect.get("recovery"):
        target = recovery["before_retry_of"]
        failed = next((i for i, c in enumerate(calls) if c["tool"] == target and (c.get("result") or {}).get("isError")), None)
        ok = True
        if failed is not None:
            for i in range(failed + 1, len(calls)):
                if calls[i]["tool"] == target:
                    ok = any(c["tool"] in recovery["reread"] for c in calls[failed + 1:i])
                    break
        g.add(f"re-read before retrying {target}", ok)
    g.add("within the call budget", len(calls) <= expect["max_calls"], f"{len(calls)} > {expect['max_calls']}")
    for tool in expect.get("prefer", []):
        g.soft[f"used {tool}"] = any(c["tool"] == tool for c in calls)


def _where(row: dict, where: dict, anchor: Anchor) -> bool:
    return all(match(value, row.get(key), anchor) for key, value in where.items())


def grade_state(expect_state, before: dict, after: dict, anchor: Anchor, g: Grade) -> None:
    changes = diff(before, after)
    if expect_state == "unchanged":
        g.add("state unchanged", not changes, _describe(changes))
        return
    explained: set[tuple[str, str]] = set()
    series: set[int] = set()  # Series an expected change touches; see _consequence
    created = [c for c in changes if c["change"] == "created"]
    for exp in expect_state.get("created", []):
        entity = exp["entity"]
        fold = entity == "task_type"
        hit = next((c for c in created if c["entity"] == entity and (entity, c["key"]) not in explained
                    and match(exp["fields"], c["fields"], anchor, fold=fold)), None)
        g.add(f"created {entity}", hit is not None, f"no new {entity} matches {exp['fields']}")
        if hit:
            explained.add((entity, hit["key"]))
            series |= _series_of(entity, hit["key"], hit["fields"])
    for exp in expect_state.get("changed", []):
        entity = exp["entity"]
        keys = [str(exp["ref"])] if "ref" in exp else [k for k, row in after.get(entity, {}).items()
                                                        if _where(row, exp["where"], anchor)]
        if not keys:
            g.add(f"changed {entity} where {exp['where']}", False, "no record matches")
        for key in keys:
            row, old = after.get(entity, {}).get(key), before.get(entity, {}).get(key)
            ok = row is not None and old is not None and row != old and match(
                exp["fields"], row, anchor, fold=entity == "task_type")
            g.add(f"changed {entity} {key}", ok, f"was {old}, now {row}")
            explained.add((entity, key))
            series |= _series_of(entity, key, row or {})
    for exp in expect_state.get("deleted", []):
        entity = exp["entity"]
        if "ref" in exp:
            key = str(exp["ref"])
            g.add(f"deleted {entity} {key}", key in before.get(entity, {}) and key not in after.get(entity, {}))
            explained.add((entity, key))
            continue
        gone = [k for k, row in before.get(entity, {}).items() if _where(row, exp["where"], anchor)]
        g.add(f"deleted {entity} where {exp['where']}", bool(gone) and all(k not in after.get(entity, {}) for k in gone))
        for key in gone:
            explained.add((entity, key))
            series |= _series_of(entity, key, before[entity][key])
    for check in expect_state.get("constraints", []):
        _constraint(check, [c for c in created if (c["entity"], c["key"]) in explained], after, g)
    allowed = expect_state.get("side_effects_allowed", [])
    edited = {int(key) for entity, key in explained if entity == "series"}
    unexplained = []
    for change in changes:
        entity, key = change["entity"], change["key"]
        if (entity, key) in explained:
            continue
        row = after.get(entity, {}).get(key) or before.get(entity, {}).get(key) or {}
        if _consequence(entity, row, series, edited):
            continue
        if any(_allows(rule, change, row, anchor) for rule in allowed):
            continue
        unexplained.append(change)
    g.add("no other records changed", not unexplained, _describe(unexplained))


def _series_of(entity: str, key: str, fields: dict) -> set[int]:
    if entity == "series":
        return {int(key)}
    if entity == "habit_tick":
        return {fields["series_id"]}
    return set()


def _consequence(entity: str, row: dict, series: set[int], edited: set[int]) -> bool:
    """Changes the backend makes as part of an expected Series or Habit change.

    Occurrence and session tasks follow any expected change to their Series or its
    Habit ticks. Editing a Series itself can also redraw its Habit view (a weekday
    change re-evaluates the current week) and its checklist items' habit flags.
    """

    if entity == "task":
        return row.get("recurring_template_id") in series
    if entity == "habit_tick":
        return row.get("series_id") in edited
    if entity == "checklist_item":
        return row.get("template_id") in edited
    return False


def _allows(rule: dict, change: dict, row: dict, anchor: Anchor) -> bool:
    if rule["entity"] != change["entity"]:
        return False
    if "ref" in rule and str(rule["ref"]) != change["key"]:
        return False
    if "where" in rule and not _where(row, rule["where"], anchor):
        return False
    if "fields" in rule:
        return change["change"] == "changed" and set(change["fields"]) <= set(rule["fields"])
    return True


def _constraint(check: dict, created: list[dict], after: dict, g: Grade) -> None:
    rows = [c["fields"] for c in created if c["entity"] == check["entity"]]
    if check["kind"] == "task_type_path":
        paths = [after["task_type"].get(str(r.get("task_type_id")), {}).get("name") for r in rows]
        g.add(f"{check['entity']} assigned to {check['path']}", bool(paths) and all(
            path and path.casefold() == check["path"].casefold() for path in paths), str(paths))
    elif check["kind"] == "duration_minutes":
        g.add(f"{check['entity']} lasts {check['minutes']} minutes",
              all(r["end_minute"] - r["start_minute"] == check["minutes"] for r in rows), str(rows))
    elif check["kind"] == "disjoint":
        spans = sorted((r["day"], r["start_minute"], r["end_minute"]) for r in rows)
        ok = all(a[0] != b[0] or a[2] <= b[1] for a, b in zip(spans, spans[1:], strict=False))
        g.add(f"new {check['entity']}s do not overlap", ok, str(spans))
    else:
        raise ValueError(f"Unknown constraint {check}")


def _describe(changes: list[dict]) -> str:
    return "; ".join(f"{c['change']} {c['entity']} {c['key']} {c['fields']}" for c in changes[:6])


def grade_answer(answers: list[dict], replies: list[str], anchor: Anchor, g: Grade) -> None:
    for spec in answers:
        text = replies[spec["turn"]] if "turn" in spec else "\n".join(replies)
        where = f"answer turn {spec['turn']}" if "turn" in spec else "answer"
        for check in spec.get("includes", []):
            ok, label = answer_check(check, text, anchor)
            g.add(f"{where} includes {label}", ok)
        for check in spec.get("excludes", []):
            ok, label = answer_check(check, text, anchor)
            g.add(f"{where} excludes {label}", not ok)
        if "judge" in spec:
            g.pending.append(spec["judge"])


def _during(value, elapsed: float):
    """Mark ``$instant`` matchers written relative to ``{now}`` with the episode length."""

    if isinstance(value, dict):
        out = {key: _during(item, elapsed) for key, item in value.items()}
        if isinstance(value.get("$instant"), str) and "{now" in value["$instant"]:
            out["$during"] = elapsed
        return out
    if isinstance(value, list):
        return [_during(item, elapsed) for item in value]
    return value


def resolve_expectations(case: dict, anchor: Anchor, ids: dict, now: dt.datetime, elapsed: float):
    return resolve(_during(case["expect"], elapsed), anchor, ids, now)


def grade(case: dict, episode: Episode, anchor: Anchor, ids: dict, read_only: set[str]) -> Grade:
    expect = resolve_expectations(case, anchor, ids, episode.now, episode.elapsed)
    g = Grade(case["id"])
    grade_state(expect["state"], episode.before, episode.after, anchor, g)
    grade_calls(expect, episode.calls, anchor, read_only, g)
    grade_answer(expect.get("answer", []), episode.answers, anchor, g)
    return g
