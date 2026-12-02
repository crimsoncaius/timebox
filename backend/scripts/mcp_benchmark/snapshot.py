"""Normalized snapshots of benchmark domain state, and their differences.

Entities follow the spec's vocabulary: task, subtask, project, task_type, planned_block,
actual_block, series, checklist_item, habit_tick, goal and setting. Each maps a string
key to a flat dict of graded fields. Audit timestamps, operation logs and other
bookkeeping are left out, so a snapshot changes only when domain state does.
Habit ticks come from the backend's Habits view, which owns their meaning.
"""

from __future__ import annotations

import datetime as dt
import enum
import json

import httpx
from sqlalchemy import create_engine, text

from scripts.mcp_benchmark.clock import Anchor
from scripts.mcp_benchmark.seed import HEADERS
from scripts.mcp_benchmark.services import database_url

QUERIES = {
    "task": """
        SELECT id, parent_id, title, status, project_id, task_type_id, recurring_template_id, occurrence_key,
               checklist_item_id, session_index, ready_to_plan, is_blocked, blocking_reason, urgency, importance,
               deadline_date, deadline_at, reminder_at, completed_at, completion_local_date, archived_at,
               deleted_at, checked, description
        FROM tasks""",
    "project": "SELECT id, name FROM projects",
    "task_type": "SELECT id, name FROM task_types WHERE NOT is_merged",
    "planned_block": """
        SELECT tb.id, d.date AS day, tb.start_minute, tb.end_minute, tb.name, tb.task_id, tb.task_type_id,
               EXISTS (SELECT 1 FROM google_calendar_occurrences g WHERE g.block_id = tb.id) AS google_linked
        FROM time_blocks tb JOIN days d ON d.id = tb.day_id WHERE tb.lane = 'planned'""",
    "actual_block": """
        SELECT id, start_at, end_at, name, task_id, task_type_id, planned_block_id
        FROM time_blocks WHERE lane = 'actual' AND start_at IS NOT NULL""",
    "series": """
        SELECT id, title, mode, status, frequency, interval, weekdays_json, month_day, quota_count, start_date,
               end_date, track_as_habit, task_type_id
        FROM recurring_templates""",
    "checklist_item": "SELECT id, template_id, title, position, track_as_habit FROM recurring_checklist_items",
    "goal": "SELECT id, task_type_id, unit, interval, start_date, end_date FROM time_goals",
    "goal_target": "SELECT goal_id, effective_date, minutes FROM time_goal_targets ORDER BY effective_date",
    "setting": "SELECT reporting_timezone FROM activity_state",
}
SUBTASK_FIELDS = ("parent_id", "title", "checked", "deleted_at")

# Which ID namespace each reference field points into, per entity.
REFERENCES = {
    "task": {"id": "tasks", "parent_id": "tasks", "project_id": "projects", "task_type_id": "task_types",
             "recurring_template_id": "series", "checklist_item_id": "items"},
    "subtask": {"id": "tasks", "parent_id": "tasks"},
    "project": {"id": "projects"},
    "task_type": {"id": "task_types"},
    "planned_block": {"id": "blocks", "task_id": "tasks", "task_type_id": "task_types"},
    "actual_block": {"id": "blocks", "task_id": "tasks", "task_type_id": "task_types", "planned_block_id": "blocks"},
    "series": {"id": "series", "task_type_id": "task_types", "habit_checklist_item_ids": "items"},
    "checklist_item": {"id": "items", "template_id": "series"},
    "habit_tick": {"series_id": "series", "item_id": "items"},
    "goal": {"id": "goals", "task_type_id": "task_types"},
}
NAMESPACES = {
    "tt": "task_types", "project": "projects", "task": "tasks", "subtask": "tasks", "block": "blocks",
    "actual": "blocks", "activity": "blocks", "series": "series", "item": "items", "goal": "goals",
}


def plain(value):
    if isinstance(value, dt.datetime):
        return value.astimezone(dt.UTC).isoformat()
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, enum.Enum):
        return value.value
    return value


def take(database: str, api_url: str, anchor: Anchor) -> dict[str, dict[str, dict]]:
    engine = create_engine(database_url(database))
    try:
        with engine.connect() as connection:
            rows = {name: [dict(row._mapping) for row in connection.execute(text(sql))] for name, sql in QUERIES.items()}
    finally:
        engine.dispose()
    snap: dict[str, dict[str, dict]] = {name: {} for name in REFERENCES}
    snap["setting"] = {}
    for row in rows["task"]:
        row = {key: plain(value) for key, value in row.items()}
        if row["parent_id"] is not None and row["recurring_template_id"] is None:
            snap["subtask"][str(row["id"])] = {key: row[key] for key in SUBTASK_FIELDS}
        else:
            snap["task"][str(row["id"])] = {key: value for key, value in row.items() if key not in ("id", "checked")}
    tracked: dict[int, list[int]] = {}
    for row in rows["checklist_item"]:
        if row["track_as_habit"]:
            tracked.setdefault(row["template_id"], []).append(row["id"])
    targets: dict[int, list[tuple[str, int]]] = {}
    for row in rows["goal_target"]:
        targets.setdefault(row["goal_id"], []).append((plain(row["effective_date"]), row["minutes"]))
    for entity in ("project", "task_type", "planned_block", "actual_block", "checklist_item"):
        for row in rows[entity]:
            snap[entity][str(row["id"])] = {k: plain(v) for k, v in row.items() if k != "id"}
    for row in rows["series"]:
        fields = {k: plain(v) for k, v in row.items() if k not in ("id", "weekdays_json")}
        fields["weekdays"] = sorted(json.loads(row["weekdays_json"] or "[]"))
        fields["habit_checklist_item_ids"] = sorted(tracked.get(row["id"], []))
        snap["series"][str(row["id"])] = fields
    today = anchor.date.isoformat()
    for row in rows["goal"]:
        history = targets.get(row["id"], [])
        current = [minutes for day, minutes in history if day <= today]
        fields = {k: plain(v) for k, v in row.items() if k != "id"}
        fields.update(
            target_minutes=current[-1] if current else None,
            next_target_minutes=history[-1][1] if history else None,
            ended=row["end_date"] is not None,
        )
        snap["goal"][str(row["id"])] = fields
    for row in rows["setting"]:
        snap["setting"]["reporting_timezone"] = {"value": row["reporting_timezone"]}
    snap["habit_tick"] = habit_ticks(api_url, anchor)
    return snap


def habit_ticks(api_url: str, anchor: Anchor) -> dict[str, dict]:
    """Days with recorded Habit completions in the anchor's Calendar Week and the week before."""

    ticks: dict[str, dict] = {}
    with httpx.Client(base_url=api_url, headers=HEADERS, timeout=30) as api:
        for week in (anchor.week_start - dt.timedelta(days=7), anchor.week_start):
            data = api.get("/habits", params={"week": week.isoformat()})
            data.raise_for_status()
            for habit in data.json()["habits"]:
                rows = [(None, habit["days"])] + [(item["item_id"], item["days"]) for item in habit.get("items", [])]
                for item_id, days in rows:
                    for day in days:
                        sessions = day["count"] or (1 if day["state"] == "met" else 0)
                        if sessions:
                            key = f"{habit['template_id']}:{item_id or '-'}:{day['date']}"
                            ticks[key] = {"series_id": habit["template_id"], "item_id": item_id,
                                          "day": day["date"], "sessions": sessions}
    return ticks


def normalize(snap: dict, ids: dict) -> dict:
    """Replace record IDs with fixture references (``@task:blog``) where the fixture names them."""

    names: dict[str, dict[int, str]] = {}
    for kind, refs in ids.items():
        for key, record_id in refs.items():
            names.setdefault(NAMESPACES[kind], {})[record_id] = f"@{kind}:{key}"

    def name(namespace, value):
        if value is None:
            return None
        return names.get(namespace, {}).get(int(value), f"#{value}")

    out = {}
    for entity, rows in snap.items():
        refs = REFERENCES.get(entity, {})
        normalized = {}
        for key, fields in rows.items():
            fields = dict(fields)
            for field, namespace in refs.items():
                if field in fields:
                    value = fields[field]
                    fields[field] = sorted(name(namespace, v) for v in value) if isinstance(value, list) else name(
                        namespace, value)
            if "id" in refs and key.isdigit():
                key = name(refs["id"], key)
            elif entity == "habit_tick":
                key = f"{fields['series_id']}:{fields['item_id'] or '-'}:{fields['day']}"
            normalized[key] = fields
        out[entity] = normalized
    return out


def diff(before: dict, after: dict) -> list[dict]:
    """Every created, deleted and changed record between two snapshots of the same shape."""

    changes = []
    for entity in sorted(set(before) | set(after)):
        old, new = before.get(entity, {}), after.get(entity, {})
        for key in sorted(set(old) | set(new), key=str):
            if key not in old:
                changes.append({"entity": entity, "key": key, "change": "created", "fields": new[key]})
            elif key not in new:
                changes.append({"entity": entity, "key": key, "change": "deleted", "fields": old[key]})
            elif old[key] != new[key]:
                fields = {f: [old[key].get(f), new[key].get(f)] for f in sorted(set(old[key]) | set(new[key]))
                          if old[key].get(f) != new[key].get(f)}
                changes.append({"entity": entity, "key": key, "change": "changed", "fields": fields})
    return changes
