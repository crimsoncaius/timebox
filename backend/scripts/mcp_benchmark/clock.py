"""The benchmark anchor and the tokens that fixtures and cases write relative to it."""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

REPO_ROOT = Path(__file__).resolve().parents[3]
BENCHMARK_DIR = REPO_ROOT / "tests" / "mcp" / "benchmark"

DEFAULT_DATE = dt.date(2026, 12, 2)
ANCHOR_TIME = dt.time(10, 30)
WEDNESDAY = 2

TOKEN = re.compile(r"\{([^{}]+)\}")
DATE_TOKEN = re.compile(r"^(today|week_start)([+-]\d+)?(?::(long))?$")
NOW_TOKEN = re.compile(r"^now(?:-(\d+)m)?$")
MONTH_TOKEN = re.compile(r"^month([+-]1)?(?::(name))?$")
REF_TOKEN = re.compile(r"^(tt|project|task|subtask|block|actual|activity|series|item|goal):([a-z_]+)$")

REF_SECTIONS = {
    "tt": "task_types",
    "project": "projects",
    "task": "tasks",
    "subtask": "subtasks",
    "block": "planned_blocks",
    "actual": "actual_blocks",
    "activity": "activity",
    "series": "series",
    "item": "checklist_items",
    "goal": "goals",
}


@dataclass(frozen=True)
class Anchor:
    """The pinned instant: 10:30 local time on a Wednesday.

    The fixture's week layout (data on Monday and Tuesday, a Wednesday schedule, last
    Sunday's review) assumes a Wednesday, so other weekdays are refused rather than
    silently changing what each case means.
    """

    date: dt.date
    timezone: str = "Asia/Singapore"

    def __post_init__(self):
        if self.date.weekday() != WEDNESDAY:
            ahead = (WEDNESDAY - self.date.weekday()) % 7
            raise ValueError(
                f"The benchmark anchor must be a Wednesday; {self.date} is a {self.date:%A}. "
                f"The next Wednesday is {self.date + dt.timedelta(days=ahead)}."
            )

    @property
    def zone(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    @property
    def instant(self) -> dt.datetime:
        return dt.datetime.combine(self.date, ANCHOR_TIME, self.zone)

    @property
    def week_start(self) -> dt.date:
        return self.date - dt.timedelta(days=self.date.weekday())

    def month_start(self, offset: int = 0) -> dt.date:
        index = self.date.year * 12 + self.date.month - 1 + offset
        return dt.date(index // 12, index % 12 + 1, 1)

    def local(self, text: str) -> dt.datetime:
        """Parse a resolved fixture instant, written as local wall time without an offset."""

        value = dt.datetime.fromisoformat(text)
        return value if value.tzinfo else value.replace(tzinfo=self.zone)


def long_date(day: dt.date) -> str:
    return f"{day:%A} {day.day} {day:%B}"


def resolve_token(token: str, anchor: Anchor, ids: dict | None = None, now: dt.datetime | None = None):
    """Resolve one ``{token}`` body. Entity references return integer IDs."""

    if match := DATE_TOKEN.match(token):
        base = anchor.date if match[1] == "today" else anchor.week_start
        day = base + dt.timedelta(days=int(match[2] or 0))
        return long_date(day) if match[3] else day.isoformat()
    if match := NOW_TOKEN.match(token):
        instant = (now or anchor.instant) - dt.timedelta(minutes=int(match[1] or 0))
        return instant.isoformat()
    if match := MONTH_TOKEN.match(token):
        first = anchor.month_start(int(match[1] or 0))
        return f"{first:%B}" if match[2] else f"{first:%Y-%m}"
    if match := REF_TOKEN.match(token):
        if ids is None:
            raise KeyError(f"No ID map to resolve {{{token}}}")
        return ids[match[1]][match[2]]
    raise ValueError(f"Unknown token {{{token}}}")


def resolve(value, anchor: Anchor, ids: dict | None = None, now: dt.datetime | None = None):
    """Resolve tokens throughout a JSON value. A string that is exactly one entity
    reference becomes its integer ID; other tokens are substituted as text."""

    if isinstance(value, dict):
        return {key: resolve(item, anchor, ids, now) for key, item in value.items()}
    if isinstance(value, list):
        return [resolve(item, anchor, ids, now) for item in value]
    if not isinstance(value, str):
        return value
    whole = TOKEN.fullmatch(value)
    if whole and REF_TOKEN.match(whole[1]):
        return resolve_token(whole[1], anchor, ids, now)
    return TOKEN.sub(lambda m: str(resolve_token(m[1], anchor, ids, now)), value)
