"""Resolve explicitly named recording details against saved activity data."""
import re

from sqlalchemy import func, select

from app.models.battle_plan import Task
from app.services import actual_block_service


def words(text):
    return " ".join(re.findall(r"[^\W_]+", text.casefold()))


def ranked_types(state, message, *, limit=252):
    request = f" {words(message)} "
    request_words = set(request.split())
    recent = {name: -index for index, name in enumerate(state.get("recent_types", ()), start=1)}
    current = next((block["task_type"] for block in state["blocks"] if block["end"] is None), None)

    def rank(path):
        phrase = words(path)
        segments = [words(segment) for segment in path.split("/")]
        phrase_match = max((len(segment) for segment in segments if segment and f" {segment} " in request), default=0)
        return (path == "unspecified", path == current, bool(phrase and f" {phrase} " in request),
                phrase_match, len(set(phrase.split()) & request_words), recent.get(path, -len(recent) - 1))

    # ponytail: lexical ranking with recent use as a tie breaker. Revisit semantic retrieval if large catalogs miss synonyms.
    ranked = [path for path in sorted(sorted(state["task_types"], key=str.casefold), key=rank, reverse=True) if path != "unspecified"]
    if "unspecified" in state["task_types"]:
        ranked = ranked[: max(limit - 1, 0)] + ["unspecified"]
    return ranked[:limit]


QUOTED_BLOCK_NAME = re.compile(r'\b(?:named|called|block name(?: is)?)\s*:?\s*(?:"([^"\n]+)"|“([^”\n]+)”)', re.IGNORECASE)
SPOKEN_NAME = (
    r"\s+(?:named|called|name(?: is)?)\b\s*:?\s*(?P<name>.+?)"
    r"(?=\s+(?:from|at|since|for|on|yesterday|today)\b|[.,;!?]|$)"
)
SPOKEN_BLOCK_NAME = re.compile(r"\bblock" + SPOKEN_NAME, re.IGNORECASE)
MISHEARD_BLOCK_NAME = re.compile(
    r"\s*(?:track|start tracking|record)\s+(?P<activity>.+?),?\s+blog" + SPOKEN_NAME, re.IGNORECASE,
)
TASK_TITLE = re.compile(
    r'\b(?:for (?:the )?task|on (?:the )?task|linked to (?:the )?task|work(?:ed|ing)? on)\s*:?\s*'
    r'(?:"([^"\n]+)"|“([^”\n]+)”|(.+?)(?=\s+(?:from|at|since|yesterday|today|block named|block called|block name)\b|[.!?]|$))',
    re.IGNORECASE,
)


def block_name(message, task_type=None):
    match = QUOTED_BLOCK_NAME.search(message) or SPOKEN_BLOCK_NAME.search(message)
    name = next((group.strip() for group in match.groups() if group), "") if match else ""
    if not match and task_type and task_type != "unspecified":
        candidate = MISHEARD_BLOCK_NAME.match(message)
        if candidate and candidate["activity"].strip().casefold() == task_type.rsplit("/", 1)[-1].strip().casefold():
            name = candidate["name"].strip()
    return name if 0 < len(name) <= 500 else None


def task_title(message, *, explicit=False):
    match = TASK_TITLE.search(message)
    if explicit and match and re.match(r"work(?:ed|ing)? on\b", match.group(), re.IGNORECASE):
        return None
    return next(group for group in match.groups() if group).strip() if match else None


def linked_task(db, message, task_type_id, end):
    # Exact case-insensitive saved title only. Duplicate eligible titles remain unlinked.
    title = task_title(message)
    if title is None or task_type_id is None:
        return None
    tasks = db.scalars(select(Task).where(
        func.lower(func.trim(Task.title)) == title.lower(),
        Task.parent_id.is_(None), Task.archived_at.is_(None), Task.deleted_at.is_(None),
    ))
    eligible = []
    for task in tasks:
        try:
            actual_block_service.validate_item(db, task_type_id, task.id, retrospective_end=end)
        except ValueError:
            continue
        eligible.append(task)
        if len(eligible) > 1:
            return None
    return eligible[0] if eligible else None
