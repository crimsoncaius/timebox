from datetime import date
from typing import Annotated, Any, Literal

from pydantic import Field
from tool_inputs import ADD, CHANGE, READ, Fields, Id, Minute, Month, Priority, Title

Frequency = Literal["daily", "weekly", "monthly"]
Weekday = Annotated[int, Field(ge=0, le=6)]
GoalUnit = Literal["day", "week", "month"]
GoalMinutes = Annotated[int, Field(ge=1, le=525600)]
GoalInterval = Annotated[int, Field(ge=1, le=100)]


RecurrenceInterval = Annotated[int, Field(ge=1, le=365)]
QuotaCount = Annotated[int, Field(ge=1, le=100)]


class Rule(Fields):
    mode: Literal["scheduled", "quota"]
    frequency: Frequency
    start_date: date
    interval: RecurrenceInterval = 1
    weekdays: list[Weekday] = Field(default_factory=list)
    month_day: Annotated[int, Field(ge=1, le=31)] | None = None
    quota_count: QuotaCount | None = None
    end_date: date | None = None
    cycle_limit: Id | None = None


class Slot(Fields):
    start_minute: Minute
    end_minute: Minute
    weekday: Weekday | None = None
    key: str | None = None


class Schedule(Fields):
    slots: list[Slot] = Field(min_length=1)


class SeriesOptions(Fields):
    description: str = ""
    checklist_titles: list[str] = Field(default_factory=list)
    task_type_id: Id | None = Field(
        default=None, description="Omit to infer from title on create or preserve on edit. Null leaves unclassified. An existing ID overrides inference.",
    )
    urgency: Priority | None = None
    importance: Priority | None = None
    track_as_habit: bool = False
    keep_unfinished_overdue: bool = False
    confirm_backfill: bool = False
    preplanning_mode: Literal["none", "ready_to_plan", "planned_time"] = "none"
    preplanning_schedule: Schedule | None = None


class SeriesChanges(SeriesOptions):
    title: Title | None = None
    frequency: Frequency | None = None
    start_date: date | None = None
    interval: RecurrenceInterval | None = None
    weekdays: list[Weekday] | None = None
    month_day: Annotated[int, Field(ge=1, le=31)] | None = None
    quota_count: QuotaCount | None = None
    end_date: date | None = None
    cycle_limit: Id | None = None
    habit_checklist_item_ids: list[Id] | None = None


def series_details(series):
    return {key: value for key, value in series.items() if key != "description"}


def minutes(seconds):
    return round(seconds / 60)


def trend_rows(nodes):
    """One row per Task Type path that has time recorded directly on it, children included."""
    for node in nodes:
        if node["direct_seconds"] > 0:
            yield {
                "path": node["path"],
                "minutes": minutes(node["direct_seconds"]),
                "days": {day: minutes(value) for day, value in node["direct_days"].items() if value > 0},
            }
        yield from trend_rows(node.get("children", []))


def trends_details(result):
    """Lead with each recorded Task Type path, so a parent's single child is not folded into it."""
    return {
        "start": result["start"],
        "end": result["end"],
        "today": result["today"],
        "timezone": result["timezone"],
        "total_minutes": minutes(result["duration_seconds"]),
        "by_task_type": sorted(trend_rows(result["types"]), key=lambda row: -row["minutes"]),
        "parent_totals": [{"path": node["path"], "minutes": minutes(node["duration_seconds"])}
                          for node in result["types"]],
    }


def register(server, request):
    @server.tool(annotations=READ)
    async def get_trends(
        period: Literal["day", "week", "month", "custom"] = "week",
        anchor: date | None = None,
        start: date | None = None,
        end: date | None = None,
    ) -> dict[str, Any]:
        """Total tracked (Actual Block) minutes by Task Type for a day, Calendar Week (Monday start), month,
        or custom inclusive start and end, such as the last 7 days. by_task_type lists every Task Type path
        with recorded time; parent_totals are rollups of those paths. Report the paths unless the user
        asks for top-level categories.
        """
        if period == "custom":
            if not start or not end or anchor:
                raise ValueError("For a custom range, supply start and end only.")
        elif start or end:
            raise ValueError("Choose custom for a start and end date.")
        return trends_details(await request(
            "GET", "/trends", params={"period": period, "anchor": anchor, "start": start, "end": end}
        ))

    @server.tool(annotations=READ)
    async def get_chronicle(month: Month | None = None) -> dict[str, Any]:
        """Read Chronicle dates with plans, Actual Blocks or Task Completions. Month is YYYY-MM."""
        result = await request("GET", "/days/chronicle", params={"month": month})
        return {
            **result,
            "days": [{k: v for k, v in row.items() if k != "actual_blocks"} for row in result["days"]],
        }

    @server.tool(annotations=READ)
    async def get_habits(week: date | None = None) -> dict[str, Any]:
        """Read weekly Habit completions, eligible days and IDs. Report each Habit in its own unit (days or sessions).
        A session count is independent of tracked time.
        """
        result = await request("GET", "/habits", params={"week": week})
        return {
            **result,
            "recording_options": {
                "habit_completion": "A tick or session count. Ticking a scheduled Habit also completes its "
                                    "occurrence task for that day (task recurring_series_id matches template_id).",
                "tracked_time": "An Actual Block with start and end times. It does not tick the Habit.",
                "when_unspecified": "A request to log an activity could mean either record. "
                                    "Ask which the user wants, even when the activity matches a Habit.",
            },
        }

    @server.tool(annotations=CHANGE)
    async def record_habit(series_id: Id, day: date, tick: bool, item_id: Id | None = None) -> dict[str, Any]:
        """Tick or untick one eligible day. For quota Habits each call adds/removes ONE session.
        When the user reports a session count, look for a matching Habit with get_habits.
        If asked simply to log an activity that also supports time tracking, ask whether to count
        a completion or record time spent. A matching Habit alone does not resolve that choice.
        For a Checklist Item, pass item_id to change only its check. Check the week before retrying.
        """
        path = f"/habits/{series_id}"
        if item_id is not None:
            path += f"/items/{item_id}"
        return await request("POST" if tick else "DELETE", f"{path}/days/{day}")

    @server.tool(annotations=READ)
    async def preview_recurrence(rule: Rule) -> dict[str, Any]:
        """Preview upcoming occurrences and backfill. Weekly scheduled rules use weekdays 0=Monday..6=Sunday."""
        return await request("POST", "/recurring-templates/preview", json=rule.body())

    @server.tool(annotations=READ)
    async def list_recurring_series(
        status: Literal["active", "paused", "ended"] = "active",
    ) -> dict[str, Any]:
        """List Series (routines) with one status. Defaults to active. To include paused routines also request
        status=paused. Routines are not Time Goals; read those with get_time_goals.
        """
        rows = await request("GET", "/recurring-templates", params={"status": status})
        return {"series": [series_details(row) for row in rows]}

    @server.tool(annotations=READ)
    async def get_recurring_series(series_id: Id) -> dict[str, Any]:
        """Read a series, its checklist item IDs, schedule, and upcoming recurrence windows."""
        return series_details(await request("GET", f"/recurring-templates/{series_id}"))

    @server.tool(annotations=READ)
    async def get_routine_calendar(series_id: Id, month: Month | None = None) -> dict[str, Any]:
        """Read a recurring routine's upcoming and completed dates for a YYYY-MM month."""
        return await request(
            "GET",
            f"/recurring-templates/{series_id}/calendar",
            params={"month": f"{month}-01" if month else None},
        )

    @server.tool(annotations=ADD)
    async def create_recurring_series(
        title: Title, rule: Rule, options: SeriesOptions | None = None
    ) -> dict[str, Any]:
        """Create a scheduled or quota series. Only scheduled series support checklist_titles.
        Preview and confirm backfill before accepting past occurrences.
        Use options.track_as_habit to track it. Name the series clearly and omit task_type_id for automatic classification. Planned-time pre-planning uses slots of at least 30 minutes.
        """
        if rule.mode == "quota" and options and options.checklist_titles:
            raise ValueError("Checklist Items require a scheduled Recurring Task Series")
        body = {**rule.body(), "title": title, **(options.body() if options else {})}
        return series_details(await request("POST", "/recurring-templates", json=body))

    @server.tool(annotations=CHANGE)
    async def update_recurring_series(series_id: Id, changes: SeriesChanges) -> dict[str, Any]:
        """Edit only supplied fields. Only scheduled series support checklist_titles and habit_checklist_item_ids.
        Each replaces its complete list. For quotas, use track_as_habit to track sessions.
        track_as_habit toggles the series and its items. Set individual tracked item IDs from get_recurring_series.
        """
        body = changes.body()
        for key in ("title", "frequency", "start_date", "interval", "habit_checklist_item_ids"):
            if key in body and body[key] is None:
                raise ValueError(f"Supply a value for {key} or omit it.")
        return series_details(await request("PATCH", f"/recurring-templates/{series_id}", json=body))

    @server.tool(annotations=CHANGE)
    async def change_recurring_status(
        series_id: Id, action: Literal["pause", "resume", "end"]
    ) -> dict[str, Any]:
        """Pause, resume, or end a Recurring Task Series."""
        return series_details(await request("POST", f"/recurring-templates/{series_id}/{action}"))

    @server.tool(annotations=READ)
    async def get_time_goals(week: date | None = None) -> dict[str, Any]:
        """List Time Goals ("my piano goal") with their IDs: minute targets per Task Type and progress for
        this week or an earlier week. Future weeks cannot be queried. Habit routines are separate (get_habits).
        """
        return await request("GET", "/time-goals", params={"week": week})

    @server.tool(annotations=READ)
    async def get_goal_period(goal_id: Id, anchor: date, week: date) -> dict[str, Any]:
        """Read goal progress and contributing blocks for the period containing anchor, with daily totals for week."""
        return await request("GET", f"/time-goals/{goal_id}/period", params={"anchor": anchor, "week": week})

    @server.tool(annotations=ADD)
    async def create_time_goal(
        task_type_id: Id,
        start_date: date,
        target_minutes: GoalMinutes,
        unit: GoalUnit = "week",
        interval: GoalInterval = 1,
    ) -> dict[str, Any]:
        """Set a repeating target for Actual Block time under a Task Type and its descendants."""
        return await request(
            "POST",
            "/time-goals",
            json={
                "task_type_id": task_type_id,
                "start_date": start_date.isoformat(),
                "target_minutes": target_minutes,
                "unit": unit,
                "interval": interval,
            },
        )

    @server.tool(annotations=CHANGE)
    async def change_goal_target(goal_id: Id, target_minutes: GoalMinutes) -> dict[str, Any]:
        """Change a goal's target for the next period. Re-read the goal for its effective date."""
        return await request(
            "PATCH", f"/time-goals/{goal_id}/target", json={"target_minutes": target_minutes}
        )

    @server.tool(annotations=CHANGE)
    async def replace_time_goal(
        goal_id: Id, task_type_id: Id, unit: GoalUnit, interval: GoalInterval, target_minutes: GoalMinutes
    ) -> dict[str, Any]:
        """End the previous goal and create its replacement starting Today, preserving earlier history."""
        return await request(
            "POST",
            f"/time-goals/{goal_id}/replace",
            json={
                "task_type_id": task_type_id,
                "target_minutes": target_minutes,
                "unit": unit,
                "interval": interval,
            },
        )

    @server.tool(annotations=CHANGE)
    async def delete_time_goal(goal_id: Id) -> dict[str, Any]:
        """Permanently remove a Time Goal and its target history. Actual Blocks and routines are not changed.
        Safe to retry: a goal that is already gone is reported as not found and nothing changes.
        """
        try:
            await request("DELETE", f"/time-goals/{goal_id}")
        except ValueError as exc:
            if str(exc).startswith("Timebox returned HTTP 404"):
                raise ValueError(f"Time Goal {goal_id} was not found; it may already be deleted. "
                                 "Nothing changed. Check get_time_goals.") from None
            raise
        return {"ok": True, "deleted_goal_id": goal_id, "actual_blocks": "unchanged"}
