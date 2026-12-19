from typing import Any

from pydantic import Field
from tool_inputs import ADD, CHANGE, Day, Fields, Id, Minute


class Placement(Fields):
    date: Day
    task_id: Id
    start_minute: Minute
    end_minute: Minute
    task_type_id: Id | None = None


class BlockChanges(Fields):
    day: Day | None = None
    start_minute: Minute | None = None
    end_minute: Minute | None = None
    name: str | None = Field(default=None, max_length=500)
    task_id: Id | None = None
    task_type_id: Id | None = None


def register(server, request, day_details, resolve_days):
    async def check_planned(day, block_id):
        data = await request("GET", f"/days/{day}")
        row = next((b for b in data["time_blocks"] if b["lane"] == "planned" and b["id"] == block_id), None)
        if row is None:
            raise ValueError("No Planned Block with that ID was found on the specified day.")
        if row.get("google_calendar") is not None:
            raise ValueError("This Planned Block is linked to Google Calendar. Edit it there. No changes were made.")

    @server.tool(annotations=ADD)
    async def commit_plan(placements: list[Placement]) -> dict[str, Any]:
        """Schedule incomplete, unblocked tasks atomically, including To Do tasks. For tomorrow use {"day_offset": 1} as each placement's date."""
        days = await resolve_days(*(placement.date for placement in placements))
        body = [{**placement.body(), "date": day.isoformat()} for placement, day in zip(placements, days, strict=True)]
        data = await request("POST", "/days/plan", json={"placements": body})
        return {"days": [day_details(day) for day in data["days"]]}

    @server.tool(annotations=CHANGE)
    async def update_planned_block(day: Day, block_id: Id, changes: BlockChanges) -> dict[str, Any]:
        """Move, resize, rename, or relink a Timebox-managed Planned Block. day identifies its original day.
        changes.day moves it to another date. Null name or task_id clears that field. Returns the original day.
        """
        original_day, new_day = await resolve_days(day, changes.day)
        body = changes.body()
        if "day" in body:
            del body["day"]
            body["date"] = new_day.isoformat() if new_day is not None else None
        for key in ("start_minute", "end_minute", "task_type_id"):
            if key in body and body[key] is None:
                raise ValueError(f"Supply a value for {key} or omit it.")
        await check_planned(original_day, block_id)
        return day_details(await request("PATCH", f"/days/{original_day}/blocks/{block_id}", json=body))

    @server.tool(annotations=CHANGE)
    async def delete_planned_block(day: Day, block_id: Id) -> dict[str, Any]:
        """Remove a Timebox-managed Planned Block and return the updated day."""
        resolved_day, = await resolve_days(day)
        await check_planned(resolved_day, block_id)
        return day_details(await request("DELETE", f"/days/{resolved_day}/blocks/{block_id}"))
