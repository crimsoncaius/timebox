"""Seed the benchmark fixture into an empty, migrated database through the backend API.

The API is used wherever it can express the record, so seeding follows backend
validation. Direct writes cover only what the API cannot: backdated completion
times and the Google-linked Planned Block.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import httpx
from sqlalchemy import create_engine, text

from scripts.mcp_benchmark.clock import BENCHMARK_DIR, Anchor, resolve
from scripts.mcp_benchmark.services import BENCHMARK_TOKEN, database_url

FIXTURE = BENCHMARK_DIR / "fixture.json"
HEADERS = {"X-Timebox-Protocol": "activity-online-v1", "Authorization": f"Bearer {BENCHMARK_TOKEN}"}


def load_fixture(path: Path = FIXTURE) -> dict:
    return json.loads(path.read_text())


def activity_command(api: httpx.Client, kind: str, effective: dict, device: str, **fields) -> dict:
    """Submit one Activity command from a fresh snapshot, as the MCP server does."""

    snap = _ok(api.get("/activity"))
    operation_id = str(uuid.uuid4())
    body = {
        "kind": kind,
        "device_id": device,
        "sequence": snap["cursor"] + 1,
        "operation_id": operation_id,
        "base_cursor": snap["cursor"],
        "action_at": snap["server_at"],
        "calibration": {"server_at": snap["server_at"], "offset_ms": 0},
        "effective": effective,
        **{key: value for key, value in fields.items() if value is not None},
    }
    result = _ok(api.post("/activity/commands", json=body))
    ack = result["acknowledgement"]
    if not ack or ack["operation_id"] != operation_id or ack["outcome"] != "applied":
        raise RuntimeError(f"Activity {kind} was not applied: {ack}")
    return result


def _ok(response: httpx.Response):
    if not response.is_success:
        raise RuntimeError(f"{response.request.method} {response.request.url.path} -> {response.status_code}: {response.text}")
    return None if response.status_code == 204 else response.json()


class Seeder:
    def __init__(self, api_url: str, database: str, anchor: Anchor, fixture: dict):
        self.api = httpx.Client(base_url=api_url, headers=HEADERS, timeout=30)
        self.engine = create_engine(database_url(database))
        self.anchor = anchor
        self.f = resolve(fixture, anchor)
        self.ids: dict[str, dict[str, int]] = {kind: {} for kind in (
            "tt", "project", "task", "subtask", "block", "actual", "activity", "series", "item", "goal")}

    def close(self):
        self.api.close()
        self.engine.dispose()

    def scalar(self, statement: str, **params):
        with self.engine.connect() as connection:
            value = connection.execute(text(statement), params).scalar_one_or_none()
        if value is None:
            raise LookupError(f"No row for {statement} {params}")
        return value

    def execute(self, statement: str, **params):
        with self.engine.begin() as connection:
            connection.execute(text(statement), params)

    def instant(self, value: str) -> str:
        return self.anchor.local(value).isoformat()

    def run(self) -> dict[str, dict[str, int]]:
        f, ids = self.f, self.ids
        _ok(self.api.put("/activity/reporting-timezone", json={"timezone": self.anchor.timezone}))
        for key, name in f["task_types"].items():
            ids["tt"][key] = self.task_type(name)
        for key, name in f["projects"].items():
            ids["project"][key] = _ok(self.api.post("/projects", json={"name": name}))["id"]
        for key, task in f["tasks"].items():
            ids["task"][key] = self.create_task(task)
        for key, sub in f["subtasks"].items():
            row = _ok(self.api.post("/tasks", json={"parent_id": ids["task"][sub["task"]], "title": sub["title"]}))
            ids["subtask"][key] = row["id"]
            if sub["checked"]:
                _ok(self.api.post(f"/subtasks/{row['id']}/check"))
        for key, series in f["series"].items():
            ids["series"][key] = self.create_series(key, series)
        for key, block in f["planned_blocks"].items():
            ids["block"][key] = self.create_planned_block(key, block)
        for key, block in sorted(f["actual_blocks"].items(), key=lambda kv: kv[1]["start"]):
            ids["actual"][key] = self.record_actual(block)
        for key, block in f["activity"].items():
            ids["activity"][key] = self.start_activity(block)
        for tick in f["habit_ticks"]:
            _ok(self.api.post(f"/habits/{ids['series'][tick['series']]}/days/{tick['day']}"))
        for key, goal in f["goals"].items():
            body = {k: goal[k] for k in ("target_minutes", "unit", "interval", "start_date")}
            ids["goal"][key] = _ok(self.api.post(
                "/time-goals", json={**body, "task_type_id": ids["tt"][goal["task_type"]]}))["id"]
        self.finish_tasks()
        return ids

    def task_type(self, name: str) -> int:
        response = self.api.post("/task-types", json={"name": name})
        if response.is_success:
            return response.json()["id"]
        rows = _ok(self.api.get("/task-types"))
        match = next((row for row in rows if row["name"].lower() == name.lower()), None)
        if match is None:
            _ok(response)
        return match["id"]

    def create_task(self, task: dict) -> int:
        ids = self.ids
        body = {key: task[key] for key in (
            "title", "status", "description", "urgency", "importance", "deadline_date", "is_blocked",
            "blocking_reason") if key in task}
        if "project" in task:
            body["project_id"] = ids["project"][task["project"]]
        if "task_type" in task:
            body["task_type_id"] = ids["tt"][task["task_type"]]
        if "reminder_at" in task:
            body["reminder_at"] = self.instant(task["reminder_at"])
        return _ok(self.api.post("/tasks", json=body))["id"]

    def create_series(self, key: str, series: dict) -> int:
        items = {item_key: item for item_key, item in self.f["checklist_items"].items() if item["series"] == key}
        body = {
            **series["rule"],
            "title": series["title"],
            "track_as_habit": series.get("track_as_habit", False),
            "checklist_titles": [items[item]["title"] for item in series.get("checklist", [])],
            "confirm_backfill": True,
        }
        if "task_type" in series:
            body["task_type_id"] = self.ids["tt"][series["task_type"]]
        row = _ok(self.api.post("/recurring-templates", json=body))
        by_title = {item["title"]: item["id"] for item in row.get("checklist_items", [])}
        for item_key, item in items.items():
            self.ids["item"][item_key] = by_title[item["title"]]
        if series.get("status") == "paused":
            _ok(self.api.post(f"/recurring-templates/{row['id']}/pause"))
        return row["id"]

    @staticmethod
    def minute(clock: str) -> int:
        hours, minutes = clock.split(":")
        return int(hours) * 60 + int(minutes)

    def create_planned_block(self, key: str, block: dict) -> int:
        start, end = self.minute(block["start"]), self.minute(block["end"])
        body = {"start_minute": start, "end_minute": end, "name": block["name"],
                "task_type_id": self.ids["tt"][block["task_type"]]}
        if "task" in block:
            body["task_id"] = self.ids["task"][block["task"]]
        _ok(self.api.post(f"/days/{block['day']}/blocks", json=body))
        block_id = self.scalar(
            "SELECT tb.id FROM time_blocks tb JOIN days d ON d.id = tb.day_id WHERE tb.lane = 'planned' "
            "AND d.date = :day AND tb.start_minute = :start AND tb.end_minute = :end",
            day=block["day"], start=start, end=end,
        )
        if block.get("google_linked"):
            self.execute(
                "INSERT INTO google_calendar_occurrences (id, account, block_id, task_type_id, data) "
                "VALUES (:id, 'benchmark@example.invalid', :block, :tt, CAST(:data AS JSON))",
                id=f"benchmark-{key}", block=block_id, tt=body["task_type_id"],
                data=json.dumps({"calendar_id": "primary", "url": None, "frozen": False}),
            )
        return block_id

    def selection(self, block: dict) -> dict:
        fields = {"name": block["name"], "task_type_id": self.ids["tt"][block["task_type"]]}
        if "task" in block:
            fields["task_id"] = self.ids["task"][block["task"]]
        return fields

    def actual_id(self, start: str) -> int:
        return self.scalar(
            "SELECT id FROM time_blocks WHERE lane = 'actual' AND start_at = CAST(:start AS timestamptz)", start=start)

    def record_actual(self, block: dict) -> int:
        start, end = self.instant(block["start"]), self.instant(block["end"])
        activity_command(self.api, "add", {"mode": "range", "at": start, "end": end}, "benchmark-seed",
                         **self.selection(block))
        return self.actual_id(start)

    def start_activity(self, block: dict) -> int:
        start = self.instant(block["start"])
        activity_command(self.api, "start", {"mode": "instant", "at": start}, "benchmark-seed",
                         **self.selection(block))
        return self.actual_id(start)

    def finish_tasks(self) -> None:
        tasks, ids = self.f["tasks"], self.ids["task"]
        for key, task in tasks.items():
            if "completed_at" in task:
                _ok(self.api.post(f"/tasks/{ids[key]}/complete"))
                completed = self.anchor.local(task["completed_at"])
                self.execute(
                    "UPDATE tasks SET completed_at = :at, completion_local_date = :day WHERE id = :id",
                    at=completed, day=completed.date(), id=ids[key],
                )
        # The API stamps archive and Trash times with the ticking clock; pin them so
        # every seeding produces the same records.
        archived = [key for key, task in tasks.items() if "archived_at" in task]
        if archived:
            _ok(self.api.post("/tasks/archive-completed", json={"task_ids": [ids[key] for key in archived]}))
        for key in archived:
            self.execute("UPDATE tasks SET archived_at = :at WHERE id = :id",
                         at=self.anchor.local(tasks[key]["archived_at"]), id=ids[key])
        for key, task in tasks.items():
            if "trashed_at" in task:
                _ok(self.api.delete(f"/tasks/{ids[key]}"))
                self.execute("UPDATE tasks SET deleted_at = :at WHERE id = :id",
                             at=self.anchor.local(task["trashed_at"]), id=ids[key])
            if task.get("ready_to_plan"):
                _ok(self.api.patch(f"/tasks/{ids[key]}", json={"ready_to_plan": True}))
