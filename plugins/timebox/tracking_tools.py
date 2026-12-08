from datetime import datetime, time
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime, Field
from tool_inputs import ADD, CHANGE, READ, DayOffset, Fields, Id, Title


class Selection(Fields):
    task_type_id: Id | None = Field(default=None, description="ID of the existing category for this activity. "
                                    "Look it up with list_task_types unless a past record or routine already shows it.")
    task_id: Id | None = Field(default=None, description="Link an identified Battle Plan Task by its ID.")
    name: Title | None = Field(default=None, description="Optional block name. A name alone records the time under "
                               "'unspecified'; unless the user wants no category, also pass task_type_id or task_id.")


class ActualChanges(Selection):
    start_at: AwareDatetime | None = None
    end_at: AwareDatetime | None = None


class RelativeLocalTime(DayOffset):
    local_time: Annotated[str, Field(pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$", description="Local time in HH:MM.")]

    def instant(self, now: datetime) -> datetime:
        value = datetime.combine(self.resolve(now.date()), time.fromisoformat(self.local_time), now.tzinfo)
        if value.utcoffset() != value.replace(fold=1).utcoffset():
            raise ValueError("This local time is ambiguous or does not exist. Use a timestamp with an explicit UTC offset.")
        return value


def overlaps(records, start, end):
    """Recorded Actual Blocks that share time with [start, end), by the backend's rule."""
    return [
        row for row in records
        if datetime.fromisoformat(row["start_at"]) < end
        and (row["end_at"] is None or start < datetime.fromisoformat(row["end_at"]))
    ]


def register(server, request, block_details):
    def summary(snapshot):
        current = snapshot["current"]
        return {
            "current": block_details(current, snapshot["reporting_timezone"]) if current else None,
            "cursor": snapshot["cursor"],
            "server_at": snapshot["server_at"],
            "timezone": snapshot["reporting_timezone"],
        }

    async def submit(snapshot, kind, effective, **fields):
        # The cursor advances on every accepted command. Concurrent MCP submissions
        # from the same snapshot contend for one sequence rather than applying twice.
        server_at = snapshot["server_at"]
        operation_id = str(uuid4())
        body = {
            "kind": kind,
            "device_id": "timebox-mcp",
            "sequence": snapshot["cursor"] + 1,
            "operation_id": operation_id,
            "base_cursor": snapshot["cursor"],
            "action_at": server_at,
            "calibration": {"server_at": server_at, "offset_ms": 0},
            "effective": effective,
            **fields,
        }
        result = await request("POST", "/activity/commands", json=body)
        ack = result["acknowledgement"]
        if not ack or ack["operation_id"] != operation_id or ack["outcome"] != "applied":
            raise ValueError("The activity change was not applied. Read the current state before retrying.")
        return result

    async def command(snapshot, kind, effective, **fields):
        result = await submit(snapshot, kind, effective, **fields)
        return {**summary(result), "acknowledgement": result["acknowledgement"]}

    @server.tool(annotations=READ)
    async def get_shared_settings() -> dict[str, Any]:
        """Read the shared Reporting Time Zone, Today, and whether Google Calendar is connected and syncing.
        Timebox syncs Google Calendar itself; these tools cannot import or refresh it.
        """
        result = await request("GET", "/health")
        settings = {"reporting_timezone": result["timezone"], "today": result["today"]}
        try:  # Older backends lack the status route; the settings stay readable without it.
            calendar = await request("GET", "/google-calendar/status")
            settings["google_calendar"] = {
                "connected": calendar["connected"],
                "last_synced_at": calendar["last_success"],
                "error": calendar["error"],
                "sync": "Automatic in the Timebox app. Not available through these tools.",
            }
        except (ValueError, KeyError, TypeError):
            pass
        return settings

    @server.tool(annotations=CHANGE)
    async def set_reporting_timezone(timezone: str) -> dict[str, Any]:
        """Set the shared IANA Reporting Time Zone, e.g. Asia/Singapore. Changes day boundaries across devices."""
        result = await request("PUT", "/activity/reporting-timezone", json={"timezone": timezone})
        return {"reporting_timezone": result["reporting_timezone"]}

    @server.tool(annotations=READ)
    async def get_activity() -> dict[str, Any]:
        """Read the Current Activity, its ID, and the server clock. Current is null when tracking is stopped."""
        return summary(await request("GET", "/activity"))

    @server.tool(annotations=CHANGE)
    async def change_tracking(
        action: Literal["start", "switch", "stop"],
        current_id: Id | None = None,
        selection: Selection | None = None,
        effective_at: AwareDatetime | None = None,
        planned_block_id: Id | None = None,
    ) -> dict[str, Any]:
        """Start, switch or stop ordinary Activity Tracking. For switch/stop pass the observed Current Activity ID.
        Supply a Task, Task Type, or Planned Block for start/switch. Start can also adopt the covering plan.
        Defaults to now. An earlier effective_at can replace recorded history from that instant onward.
        """
        snap = await request("GET", "/activity")
        current = snap["current"]
        if (current["id"] if current else None) != current_id or (action == "start") != (current is None):
            raise ValueError("Read get_activity and use the matching action and current_id.")
        if action == "stop" and (selection or planned_block_id):
            raise ValueError("Stop takes no activity selection.")
        fields = selection.body() if selection else {}
        if action == "start" and not (
            fields.get("task_type_id") or fields.get("task_id") or planned_block_id
        ):
            instant = effective_at or datetime.fromisoformat(snap["server_at"])
            plan = next(
                (
                    p
                    for p in snap["plans"]
                    if datetime.fromisoformat(p["start_at"]) <= instant < datetime.fromisoformat(p["end_at"])
                ),
                None,
            )
            if not plan:
                raise ValueError("Choose a Task Type or Task when there is no covering Planned Block.")
            planned_block_id = plan["id"]
        return await command(
            snap,
            action,
            {"mode": "instant", "at": effective_at.isoformat() if effective_at else snap["server_at"]},
            target_id=current_id,
            planned_block_id=planned_block_id,
            **fields,
        )

    @server.tool(annotations=CHANGE)
    async def undo_tracking_switch(operation_id: UUID) -> dict[str, Any]:
        """Undo the latest eligible MCP start or switch using its acknowledgement operation_id."""
        snap = await request("GET", "/activity")
        return await command(
            snap,
            "undo_switch",
            {"mode": "instant", "at": snap["server_at"]},
            undo_operation_id=str(operation_id),
            target_id=snap["current"]["id"] if snap["current"] else None,
        )

    @server.tool(annotations=ADD)
    async def record_actual_block(
        start_at: AwareDatetime | RelativeLocalTime,
        end_at: AwareDatetime | RelativeLocalTime,
        selection: Selection,
        check_only: bool = False,
    ) -> dict[str, Any]:
        """Record time spent in an unoccupied interval. For yesterday at 07:00, pass
        {"day_offset": -1, "local_time": "07:00"}. Explicit timestamps include UTC offsets.
        Link the identified Task, or pass a Task Type from list_task_types, for accurate reports.
        An interval that overlaps an existing Actual Block is refused with that block named; tell the
        user which block it is and ask before changing it. check_only lists conflicts without writing.
        When the user gives a time range or a duration and start time, record the interval directly.
        A session count alone can be recorded with get_habits and record_habit.
        If either interpretation fits, ask whether the user wants Habit credit or a time entry.
        """
        snap = await request("GET", "/activity")
        if isinstance(start_at, RelativeLocalTime) or isinstance(end_at, RelativeLocalTime):
            now = datetime.fromisoformat(snap["server_at"]).astimezone(ZoneInfo(snap["reporting_timezone"]))
            if isinstance(start_at, RelativeLocalTime):
                start_at = start_at.instant(now)
            if isinstance(end_at, RelativeLocalTime):
                end_at = end_at.instant(now)
        timezone = snap["reporting_timezone"]
        if end_at <= start_at:
            raise ValueError("Choose an end after the start.")
        conflicts = [block_details(row, timezone) for row in overlaps(snap["records"], start_at, end_at)]
        if check_only:
            return {"conflicts": conflicts, "timezone": timezone}
        if conflicts:
            named = "; ".join(
                f"Actual Block {row['id']} '{row['name'] or row['task'] or row['task_type']}' "
                f"{row['start_local']}-{row['end_local']}" for row in conflicts
            )
            raise ValueError(
                f"This interval overlaps recorded time ({timezone}): {named}. Nothing was recorded. "
                "Ask the user whether to change that block or record a different interval."
            )
        result = await submit(
            snap,
            "add",
            {"mode": "range", "at": start_at.isoformat(), "end": end_at.isoformat()},
            **selection.body(),
        )
        response = {**summary(result), "acknowledgement": result["acknowledgement"]}
        recorded = next((
            row for row in result.get("records", [])
            if row["end_at"] and datetime.fromisoformat(row["start_at"]) == start_at
            and datetime.fromisoformat(row["end_at"]) == end_at
        ), None)
        if recorded:
            response["recorded"] = block_details(recorded, timezone)
            if response["recorded"]["task_type"] == "unspecified":
                response["note"] = ("Recorded without a Task Type. If one fits, set it with update_actual_block "
                                    "using a task_type_id from list_task_types.")
        return response

    async def correct(actual_block_id, kind, fields):
        snap = await request("GET", "/activity")
        row = next((r for r in snap["records"] if r["id"] == actual_block_id), None)
        if not row or not row["end_at"]:
            raise ValueError("Choose an ended Actual Block. Use change_tracking for the Current Activity.")
        effective = {
            "mode": "range",
            "at": fields.pop("start_at", row["start_at"]),
            "end": fields.pop("end_at", row["end_at"]),
        }
        if not effective["at"] or not effective["end"]:
            raise ValueError("Supply both instants for an ended block or omit them to retain its times.")
        return await command(
            snap,
            kind,
            effective,
            target_id=actual_block_id,
            target_start_at=row["start_at"],
            target_source=snap["provenance"].get(str(actual_block_id), f"baseline:{actual_block_id}"),
            **fields,
        )

    @server.tool(annotations=CHANGE)
    async def update_actual_block(actual_block_id: Id, changes: ActualChanges) -> dict[str, Any]:
        """Correct supplied fields on an ended Actual Block, such as its times or Task Type.
        Use get_day to read the corrected history.
        """
        return await correct(actual_block_id, "edit", changes.body())

    @server.tool(annotations=CHANGE)
    async def delete_actual_block(actual_block_id: Id) -> dict[str, Any]:
        """Remove the selected ended Actual Block from recorded time and derived reports."""
        return await correct(actual_block_id, "delete", {})
