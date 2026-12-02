from datetime import date
from typing import Any

from pydantic import Field
from tool_inputs import ADD, CHANGE, Fields, Id, Minute


class Placement(Fields):
    date: date
    task_id: Id
    start_minute: Minute
    end_minute: Minute
    task_type_id: Id | None = None


class BlockChanges(Fields):
    day: date | None = None
    start_minute: Minute | None = None
    end_minute: Minute | None = None
    name: str | None = Field(default=None, max_length=500)
    task_id: Id | None = None
    task_type_id: Id | None = None


def register(server, request, day_details):
    async def check_planned(day, block_id):
        data = await request("GET", f"/days/{day}")
        row = next((b for b in data["time_blocks"] if b["lane"] == "planned" and b["id"] == block_id), None)
        if row is None:
            raise ValueError("No Planned Block with that ID was found on the specified day.")
        if row.get("google_calendar") is not None:
            raise ValueError("This Planned Block is linked to Google Calendar. Edit it there. No changes were made.")

    @server.tool(annotations=ADD)
    async def commit_plan(placements: list[Placement]) -> dict[str, Any]:
        """Schedule multiple Ready to Plan tasks in one atomic planning request. Each placement names a day and interval."""
        data = await request("POST", "/days/plan", json={"placements": [p.body() for p in placements]})
        return {"days": [day_details(day) for day in data["days"]]}

    @server.tool(annotations=CHANGE)
    async def update_planned_block(day: date, block_id: Id, changes: BlockChanges) -> dict[str, Any]:
        """Move, resize, rename, or relink a Timebox-managed Planned Block. day identifies its original day.
        changes.day moves it to another date. Null name or task_id clears that field. Returns the original day.
        """
        await check_planned(day, block_id)
        body = changes.body()
        if "day" in body:
            body["date"] = body.pop("day")
        for key in ("start_minute", "end_minute", "task_type_id"):
            if key in body and body[key] is None:
                raise ValueError(f"Supply a value for {key} or omit it.")
        return day_details(await request("PATCH", f"/days/{day}/blocks/{block_id}", json=body))

    @server.tool(annotations=CHANGE)
    async def delete_planned_block(day: date, block_id: Id) -> dict[str, Any]:
        """Remove a Timebox-managed Planned Block and return the updated day."""
        await check_planned(day, block_id)
        return day_details(await request("DELETE", f"/days/{day}/blocks/{block_id}"))
