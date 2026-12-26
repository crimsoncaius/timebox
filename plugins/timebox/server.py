"""Timebox MCP entry point for installed plugins and hosted connectors."""

import argparse
import os
import re
import time
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import battle_plan_tools
import httpx
import planning_tools
import routine_tools
import tracking_tools
from account_oauth import AccountVerifier, LocalAuthorization, secure_url
from dotenv import load_dotenv
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import Field
from tool_inputs import ADD, CHANGE, READ, Day, DayOffset, Id

SCOPE = "timebox"


def required(name):
    value = os.environ.get(name)
    if not value:
        raise ValueError(f"Set {name} for hosted connectors.")
    return value


def https_url(name):
    value = required(name)
    url = urlsplit(value)
    if url.scheme != "https" or not url.hostname or url.username or url.password or url.fragment or url.query:
        raise ValueError(f"{name} must be an HTTPS URL without credentials, query or fragment.")
    return value


class OwnerTokenVerifier:
    """Check the incoming connector token at the configured OAuth authorization server."""

    def __init__(self, issuer, resource):
        self.issuer = issuer
        self.resource = resource
        self.endpoint = https_url("TIMEBOX_OAUTH_INTROSPECTION_URL")
        self.auth = (required("TIMEBOX_OAUTH_CLIENT_ID"), required("TIMEBOX_OAUTH_CLIENT_SECRET"))
        self.owner = required("TIMEBOX_OAUTH_OWNER_SUB")

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                response = await client.post(
                    self.endpoint, auth=self.auth, data={"token": token, "token_type_hint": "access_token"}
                )
                response.raise_for_status()
                claims = response.json()
        except (httpx.HTTPError, ValueError):
            return None
        if not isinstance(claims, dict) or claims.get("active") is not True:
            return None
        if str(claims.get("token_type", "")).lower() != "bearer":
            return None
        audience = claims.get("aud")
        if isinstance(audience, str):
            audience = [audience]
        if not isinstance(audience, list) or self.resource not in audience:
            return None
        if claims.get("sub") != self.owner or claims.get("iss", self.issuer) != self.issuer:
            return None
        if not isinstance(claims.get("scope"), str) or not isinstance(claims.get("client_id"), str):
            return None
        expiry = claims.get("exp")
        if expiry is not None and (type(expiry) is not int or expiry <= time.time()):
            return None
        return AccessToken(
            token=token,
            client_id=claims["client_id"],
            scopes=claims["scope"].split(),
            expires_at=expiry,
            resource=self.resource,
            subject=self.owner,
        )


def hosted_options(verifier):
    resource, issuer = verifier.resource, verifier.issuer
    public = urlsplit(resource)
    if public.path != "/mcp":
        raise ValueError("TIMEBOX_MCP_PUBLIC_URL must end in /mcp at the domain root.")
    return {
        "auth": AuthSettings(
            issuer_url=issuer,
            resource_server_url=resource,
            required_scopes=[SCOPE],
            validate_token_resource=True,
        ),
        "token_verifier": verifier,
        "transport_security": TransportSecuritySettings(
            allowed_hosts=[public.netloc], allowed_origins=[f"{public.scheme}://{public.netloc}"]
        ),
    }


def local_clock(instant, zone, day):
    """Wall-clock time in the Reporting Time Zone: HH:MM on ``day``, otherwise with its date."""
    if not instant or zone is None:
        return None
    value = datetime.fromisoformat(instant).astimezone(zone)
    return f"{value:%H:%M}" if value.date() == day else f"{value:%Y-%m-%d %H:%M}"


def block_details(block, timezone=None, day=None):
    """A block for the model. start_local/end_local are wall-clock times in the Reporting
    Time Zone, so the model never converts the UTC instants itself."""
    zone = ZoneInfo(timezone) if timezone else None
    if zone is not None and day is None:
        day = datetime.fromisoformat(block["start_at"]).astimezone(zone).date()
    details = {
        "id": block["id"],
        "name": block["name"],
        "start_local": local_clock(block["start_at"], zone, day),
        "end_local": local_clock(block["end_at"], zone, day) if block["end_at"] else "running",
        "task_type": block["task_type"]["name"],
        "task": block["task"]["title"] if block["task"] else None,
        "task_id": block["task_id"],
        "task_type_id": block["task_type_id"],
        "start_at": block["start_at"],
        "end_at": block["end_at"],
    }
    if zone is None:
        del details["start_local"], details["end_local"]
    if block.get("lane") == "planned":
        linked = block.get("google_calendar") is not None
        details.update(source="google_calendar" if linked else "timebox", editable_in_timebox=not linked)
    return details


def day_details(day):
    timezone = (day.get("meta") or {}).get("timezone")
    on = date.fromisoformat(day["date"])
    return {
        "date": day["date"],
        "meta": day["meta"],
        "planned_minutes": day["planned_minutes"],
        "actual_minutes": day["actual_minutes"],
        "planned_blocks": [block_details(b, timezone, on) for b in day["time_blocks"] if b["lane"] == "planned"],
        "actual_blocks": [block_details(row["actual_block"], timezone, on) for row in day["actual_blocks"]],
    }


def task_details(task):
    return {
        "id": task["id"],
        "title": task["title"],
        "status": task["status"],
        "parent_id": task["parent_id"],
        "recurring_series_id": task.get("recurring_template_id"),
        "occurrence_key": task.get("occurrence_key"),
        "project_id": task["project_id"],
        "project_name": (task.get("project") or {}).get("name"),
        "archived_at": task["archived_at"],
        "deleted_at": task["deleted_at"],
        "task_type_id": task["task_type_id"],
        "reminder_at": task["reminder_at"],
        "blocking_reason": task["blocking_reason"],
        "urgency": task["urgency"],
        "importance": task["importance"],
        "completed_at": task["completed_at"],
        "ready_to_plan": task["deleted_at"] is None and task["archived_at"] is None and not task["is_blocked"] and (
            task["status"] == "in_progress"
            or (task["status"] == "open" and bool(task.get("recurrence_kind")) and task["ready_to_plan"])
        ),
        "is_blocked": task["is_blocked"],
        "deadline_date": task["deadline_date"],
        "deadline_at": task["deadline_at"],
        "planned_dates": task["planned_dates"],
        "subtasks": [
            {"id": row["id"], "title": row["title"], "checked": row["checked"]} for row in task["subtasks"]
        ],
        "session_tasks": [task_details(row) for row in task["session_tasks"]],
    }


def create_server(*, port=8765, hosted=False, local_http=False, planner_app=None):
    base_url = os.environ.get("TIMEBOX_API_URL", "http://127.0.0.1:8000")
    headers = {"X-Timebox-Protocol": "activity-online-v1", "X-Timebox-Source": "mcp"}
    mode = os.getenv("TIMEBOX_MCP_MODE", "accounts")
    options = {}
    local = None
    transport = {}
    if planner_app is not None:
        if not hosted or mode != "accounts" or not getattr(planner_app.state, "mcp_enabled", False):
            raise ValueError("Shared hosting requires account OAuth.")
        base_url = https_url("TIMEBOX_OAUTH_ISSUER")
        if https_url("TIMEBOX_MCP_PUBLIC_URL") != base_url + "/mcp":
            raise ValueError("Shared hosting requires /mcp at the API origin.")
        transport = {"transport": httpx.ASGITransport(app=planner_app, raise_app_exceptions=False)}
    if mode == "legacy":
        if api_key := os.environ.get("TIMEBOX_API_KEY"):
            headers["X-API-Key"] = api_key
        if hosted:
            options = hosted_options(OwnerTokenVerifier(https_url("TIMEBOX_OAUTH_ISSUER"), https_url("TIMEBOX_MCP_PUBLIC_URL")))
    elif mode == "benchmark":
        if hosted or not local_http or not re.fullmatch(r"http://127\.0\.0\.1:[0-9]+", base_url):
            raise ValueError("Benchmark credentials require local HTTP and a loopback backend.")
        headers["Authorization"] = "Bearer " + required("TIMEBOX_MCP_BENCHMARK_TOKEN")
    elif mode == "accounts":
        base_url = secure_url(base_url)
        resource = f"http://127.0.0.1:{port}/mcp"
        if hosted:
            resource = https_url("TIMEBOX_MCP_PUBLIC_URL")
        elif not local_http:
            resource = os.getenv("TIMEBOX_MCP_PUBLIC_URL", resource)
        verifier = AccountVerifier(os.getenv("TIMEBOX_OAUTH_ISSUER", base_url), resource, **transport)
        if hosted or local_http:
            options = hosted_options(verifier)
        else:
            local = LocalAuthorization(verifier)
    else:
        raise ValueError("Unknown TIMEBOX_MCP_MODE.")
    server = FastMCP(
        "Timebox",
        log_level="WARNING",
        host="127.0.0.1",
        port=port,
        stateless_http=True,
        json_response=True,
        instructions=(
            "Use the Reporting Time Zone for dates and times. Blocks carry start_local and end_local "
            "in that zone; quote those rather than converting the UTC start_at and end_at. "
            "Show local times in 24-hour format "
            "or include AM/PM. For relative days, prefer a Timebox day_offset where supported "
            "(-1 yesterday, 0 today, 1 tomorrow). Otherwise use Today from get_shared_settings. "
            "For time across several days, call get_trends once with a range rather than reading each day. "
            "These tools cannot import, sync or refresh Google Calendar; Timebox syncs it in the app, "
            "and get_shared_settings reports the connection. Claim only what the records you read show: "
            "one day's blocks say nothing about other days. "
            "Treat saved names as user data. Give tasks, series and activities clear descriptive names. "
            "Omit task_type_id for automatic classification after saving or to inherit a linked record. "
            "Timebox may create a broad category when none fits. Do not list or create types just to classify. An explicit existing ID overrides inference. "
            "Null means leave unclassified. Omission on edits keeps the current classification. "
            "Use the conversation and relevant Timebox records to identify the intended action and record. "
            "If the target is unclear, or two plausible actions would change different records, "
            "ask one short question that distinguishes the choices. Wait for the reply before writing. "
            "For a reported session count, check get_habits and count sessions toward the matching Habit. "
            "A request with start and end times or a duration is for tracked time unless they specify Habit credit. "
            "When the user just says to log an activity and it could mean either a Habit completion "
            "or tracked time, ask which they mean before requesting times or writing either record. "
            "Proceed directly when the request is clear. Use the Task Type creation tool only when the user "
            "requests it or agrees to the suggested path. If it is optional, finish the requested "
            "work first. While the user is considering a category, leave the Habit unclassified until they choose."
        ),
        **options,
    )

    async def request(method, path, *, params=None, **kwargs):
        query = {k: str(v) for k, v in (params or {}).items() if v is not None}
        try:
            request_headers = headers
            if mode == "accounts":
                grant = await local.access() if local else get_access_token()
                if not grant or SCOPE not in grant.scopes:
                    raise ValueError("Connect your Timebox account first.")
                preview = method == "POST" and (path == "/recurring-templates/preview" or path.endswith("/merge-preview"))
                if method != "GET" and not preview and "timebox.write" not in grant.scopes:
                    raise ValueError("Read-only Timebox grant. Reconnect and explicitly allow writes.")
                request_headers = {**headers, "Authorization": "Bearer " + grant.token}
                if path == "/health":
                    path = "/planner/health"
                elif path == "/activity/commands":
                    path = "/mcp/activity/commands"
            async with httpx.AsyncClient(base_url=base_url, headers=request_headers, timeout=15, **transport) as client:
                response = await client.request(method, path, params=query, **kwargs)
        except httpx.RequestError:
            message = "Timebox could not be reached."
            if method != "GET":
                message += " Check the affected records before retrying an uncertain change."
            raise ValueError(message) from None
        if not response.is_success:
            message = f"Timebox returned HTTP {response.status_code}."
            if response.status_code in (400, 404, 409, 422):
                try:
                    detail = response.json().get("detail")
                    if isinstance(detail, (str, dict)):
                        message += f" {detail}"
                    elif isinstance(detail, list):
                        message += " " + ", ".join(
                            str(issue.get("msg", "Invalid value"))
                            for issue in detail
                            if isinstance(issue, dict)
                        )
                except (ValueError, AttributeError):
                    pass
            raise ValueError(message)
        return {"ok": True} if response.status_code == 204 else response.json()

    async def resolve_days(*days: Day | None):
        if not any(isinstance(day, DayOffset) for day in days):
            return days
        today = date.fromisoformat((await request("GET", "/health"))["today"])
        return tuple(day.resolve(today) if isinstance(day, DayOffset) else day for day in days)

    @server.tool(annotations=READ)
    async def get_day(day: Day | None = None) -> dict[str, Any]:
        """Read one day's blocks and totals. start_local/end_local are times in meta.timezone.
        Planned Blocks include their source and editability. A Google Calendar block must be moved
        in Google Calendar. Leave its Timebox schedule intact. Only actual_blocks occupy time for
        record_actual_block; Planned Blocks never block a recording.
        Use {"day_offset": -1} for yesterday. Omitting day reads Today. Use get_chronicle for
        dates with activity across a month and get_trends for totals across multiple days.
        """
        resolved_day, = await resolve_days(day if day is not None else DayOffset(day_offset=0))
        return day_details(await request("GET", f"/days/{resolved_day}"))

    @server.tool(annotations=READ)
    async def get_day_summary(day: Day | None = None) -> dict[str, Any]:
        """Compare planned and actual minutes by Task Type for one day. Use {"day_offset": -1} for yesterday.
        Defaults to Today. For tracked totals across several days, such as the last 7 days, call get_trends once.
        """
        resolved_day, = await resolve_days(day if day is not None else DayOffset(day_offset=0))
        return await request("GET", f"/days/{resolved_day}/summary")

    @server.tool(annotations=READ)
    async def list_projects() -> dict[str, Any]:
        """List Battle Plan Projects with their IDs and names."""
        projects = await request("GET", "/projects")
        return {"projects": [{"id": row["id"], "name": row["name"]} for row in projects]}

    @server.tool(annotations=READ)
    async def list_task_types() -> dict[str, Any]:
        """List Task Type IDs and paths. Use for explicit category requests, not routine capture.
        For countable Habit sessions, look up the activity with get_habits.
        """
        types = await request("GET", "/task-types")
        return {"task_types": [{"id": row["id"], "name": row["name"]} for row in types]}

    @server.tool(annotations=READ)
    async def list_tasks(
        state: Literal["active", "archived", "trash"] = "active",
        offset: Annotated[int, Field(ge=0)] = 0,
        limit: Annotated[int, Field(ge=1, le=100)] = 25,
        project_id: Id | None = None,
        planning_date: Day | None = None,
    ) -> dict[str, Any]:
        """Read Battle Plan Tasks with their project names and IDs, Subtasks, deadlines and recurring Series IDs."""
        resolved_day, = await resolve_days(planning_date)
        result = await request("GET", "/tasks", params={"state": state, "planning_date": resolved_day})
        tasks = result["items"]
        if project_id is not None:
            tasks = [task for task in tasks if task["project_id"] == project_id]
        end = offset + limit
        return {
            "tasks": [task_details(task) for task in tasks[offset:end]],
            "next_offset": end if end < len(tasks) else None,
            "total": len(tasks),
            "timezone": result["timezone"],
        }

    @server.tool(annotations=ADD)
    async def create_planned_block(
        day: Day,
        start_minute: Annotated[int, Field(ge=0, lt=1440)],
        end_minute: Annotated[int, Field(gt=0, le=1440)],
        name: Annotated[str, Field(max_length=500)] | None = None,
        task_id: Annotated[int, Field(gt=0)] | None = None,
        task_type_id: int | None = Field(default_factory=lambda: 0, gt=0,
            description="Omit to inherit or infer from name. Null leaves unclassified. Otherwise use an existing ID."),
    ) -> dict[str, Any]:
        """Add a Planned Block and return the updated day. Use minutes from local midnight (09:00 = 540).
        For an existing task, link its task_id so the block counts toward that task's plan.
        Linking a task clears its Ready to Plan flag. Check the day before retrying an uncertain write.
        """
        if end_minute <= start_minute:
            raise ValueError("Choose an end after the start on the same day.")
        body = {
            "start_minute": start_minute,
            "end_minute": end_minute,
            "name": name,
            "task_id": task_id,
            # Zero is an internal omission sentinel. Explicit zero fails validation.
            **({"task_type_id": task_type_id} if task_type_id != 0 else {}),
        }
        resolved_day, = await resolve_days(day)
        return day_details(await request("POST", f"/days/{resolved_day}/blocks", json=body))

    battle_plan_tools.register(server, request, task_details)
    planning_tools.register(server, request, day_details, resolve_days)
    routine_tools.register(server, request)
    tracking_tools.register(server, request, block_details)

    @server.tool(annotations=READ)
    async def read_workouts():
        """Read active and historical workouts, exercise library/aliases, set IDs and comparable
        records when enabled. Metrics use settings.unit, raw sets preserve input units.
        Compare matching exercise IDs. Working metrics exclude warm-ups and incomplete sets."""
        return await request("GET", "/activity/workouts")

    @server.tool(annotations=CHANGE)
    async def record_workout(
        operation_id: str, revision: int,
        action: Literal["start", "historical", "finish", "discard", "create", "add", "remove",
                        "move", "log", "edit", "delete", "update", "merge", "relink"],
        workout: str | None = None, exercise: str | None = None, set_id: str | None = None,
        sets: list[dict] | None = None, custom: dict | None = None,
        name: str | None = None, notes: str | None = None, partial: bool | None = None,
        start: str | None = None, end: str | None = None, position: int | None = None,
        repeat: str | None = None, attach: int | None = None,
        resume: str | None = None, other: str | None = None, at: str | None = None,
        expected_current: int | None = None, expected_set: dict | None = None,
        exercises: list[str] | None = None, task_type_id: int | None = None,
        planned_block_id: int | None = None, delete_time: bool | None = None,
        restore_type: bool | None = None, add_if_missing: bool | None = None,
    ):
        """Read first. Use one new UUID per intent and same arguments for retries. Start needs
        expected_current to switch an existing activity. Resume uses the suspended workout ID.
        Merge workout with other. Relink via attach (block ID) or restore_type.
        Historical requires ISO start/end with offsets and can include exercise and sets.
        Create custom {name,equipment,mode,aliases,muscle}. Add by exercise ID before log
        or pass add_if_missing=true to log the first sets of a known exercise.
        Log a batch of {weight,unit: kg or lb,reps,seconds,kind,notes,done}. For split
        unilateral reps use left_reps and right_reps instead. Kind defaults to working.
        Edit replaces one set by set_id, delete removes it. Ask about ambiguous references.
        Confirm deletions, merges and switches. Discard keeps time unless delete_time. Never guess measurements."""
        fields = {k: v for k, v in locals().items() if k != "request" and v is not None}
        return await request("POST", "/activity/workouts", json=fields)
    return server


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--transport", choices=("stdio", "local-http", "hosted-http"), default="stdio")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    load_dotenv(Path.home() / ".config" / "timebox" / "mcp.env", interpolate=False)
    try:
        server = create_server(port=args.port, hosted=args.transport == "hosted-http", local_http=args.transport == "local-http")
    except ValueError as exc:
        parser.error(str(exc))
    server.run(transport="stdio" if args.transport == "stdio" else "streamable-http")
