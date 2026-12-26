# Timebox MCP

Connect a Timebox backend to Codex, Claude Code, ChatGPT, or Claude. The server calls the same HTTP API as the Timebox clients. It needs a running Timebox backend and uv. It can run on a separate machine from the backend.

Version 0.4 uses account OAuth by default. Each connection starts read-only (`timebox`). A client can also request `timebox.write`, but the owner must separately check **Also allow changes to my planner**. The tool catalog and annotations describe capabilities, not permissions. Neither scope allows account administration, security settings, export, or linking a calendar.

After migration `055_assistant_access`, Settings groups connections with the same client name, allowlisted HTTPS callback and MCP resource. Local connections group only within a client registration. Expand a group to revoke one connection, or use Disconnect to remove every connection listed for the group. A connection added after the list was loaded keeps its access and appears when the list refreshes. Turning off **Allow changes to my planner** keeps read access. Turning it back on restores only previously approved writes. For a read-only assistant, reconnect and explicitly approve changes first.

Change History labels MCP changes **External agent** and puts them in **Needs review**. The account backend checks the grant on every planner call. `X-Timebox-Source: mcp` alone never grants access. In Timebox Settings, check the client, date and permissions and revoke individual connections. Signing out leaves grants intact. Suspension or a deletion request invalidates them permanently, including unfinished approvals bound to that account.

| Area | Read tools | Write tools |
| --- | --- | --- |
| Battle Plan Tasks | `list_tasks`, `get_task` | `create_task`, `update_task`, `create_subtask`, `set_subtask_checked`, `complete_task`, `undo_task_completion`, `reopen_task`, `trash_task`, `restore_task`, `archive_completed_tasks`, `unarchive_task` |
| Projects | `list_projects` | `create_project`, `rename_project`, `delete_project` |
| Task Types | `list_task_types`, `preview_task_type_merge`, `get_classification_questions` | `create_task_type`, `rename_task_type`, `answer_classification_question` |
| Day Planning | `get_day`, `get_day_summary` | `create_planned_block`, `update_planned_block`, `delete_planned_block`, `commit_plan` |
| Reports | `get_chronicle`, `get_trends` | — |
| Recurring Tasks | `list_recurring_series`, `get_recurring_series`, `get_routine_calendar`, `preview_recurrence` | `create_recurring_series`, `update_recurring_series`, `change_recurring_status` |
| Habits | `get_habits` | `record_habit`. Use `update_recurring_series` to track a series. Only scheduled series support individual Checklist Items. Quotas track sessions. |
| Time Goals | `get_time_goals`, `get_goal_period` | `create_time_goal`, `change_goal_target`, `replace_time_goal`, `delete_time_goal` |
| Activity Tracking | `get_activity`, `get_day` | `change_tracking`, `undo_tracking_switch`, `record_actual_block`, `update_actual_block`, `delete_actual_block` |
| Shared settings | `get_shared_settings` | `set_reporting_timezone` |

### Calling the tools

- **Review a week.** Pass any date in the week to `get_habits` and `get_time_goals` as `week`. For recorded time by Task Type, call `get_trends` with `{"period":"week","anchor":"2026-12-02"}`, or `{"period":"custom","start":"2026-11-26","end":"2026-12-02"}` for the last seven days. Its `by_task_type` lists every recorded path; `parent_totals` are rollups. Calendar Weeks start on Monday in the Reporting Time Zone. Progress and totals are calculated from the underlying records.
- **Record a Habit.** Read the series ID, eligible dates and Checklist Item IDs from `get_habits`. Call `record_habit` with `{"series_id":12,"day":"2026-12-02","tick":true}`. Supply `item_id` to check just one item. For a quota Habit, each tick adds one session and each untick removes one. Read the week after a lost response before retrying.
- **Set up a routine.** Pass a `rule` to `preview_recurrence`, then pass it with a title to `create_recurring_series`. For example, a weekly quota can use `{"mode":"quota","frequency":"weekly","start_date":"2026-12-02","quota_count":3}`. Use `options.track_as_habit` to track it in Habits. A Task Type is optional. If you suggest creating one, set up the Habit first and ask for approval of the new path. For scheduled pre-planning, choose `ready_to_plan` or supply `planned_time` and `preplanning_schedule.slots`. A backfill conflict reports how many past tasks would be created for the user to review.
- **Edit a task.** Use IDs from `list_tasks`. Pass only the fields to change, such as `{"task_id":42,"changes":{"project_id":7,"reminder_at":null}}`. A date-only deadline uses YYYY-MM-DD. Timed reminders and deadlines require a UTC offset. Use `get_task(include_description=true)` when the user asks for their Task Description.
- **Use relative dates.** Day reads, Planned Block tools, each `commit_plan` placement's `date`, and `list_tasks.planning_date` accept a relative day such as `{"day_offset":-1}`. Set `day_offset` to `-1` for yesterday, `0` for today, or `1` for tomorrow in the Reporting Time Zone. For `record_actual_block` timestamps, add a local clock time, such as `{"day_offset":-1,"local_time":"07:00"}`. If the local time is ambiguous or skipped during a daylight saving transition, supply an explicit timestamp with a UTC offset. ISO dates and timestamps remain supported.
- **Plan and record time.** Planned Blocks use minutes from local midnight. The day response identifies their source and whether Timebox can edit them. For a Google-linked block, direct the user to Google Calendar. Use `commit_plan` for an atomic batch of incomplete, unblocked Tasks. Active (`in_progress`) Tasks are suggested automatically. Scheduling a To Do (`open`) Task leaves its status unchanged. Actual Blocks use timestamps with UTC offsets. Every block also carries `start_local` and `end_local` in the Reporting Time Zone. `record_actual_block` refuses an interval that overlaps recorded time and names the block; pass `check_only` to list conflicts without writing. Google Calendar syncs in the Timebox app; `get_shared_settings` reports whether it is connected. For a switch or stop, first call `get_activity` and pass the observed ID as `current_id`. Tracking writes and the Reporting Time Zone setter require Activity Tracking enabled on the backend.
- **Review changes with side effects.** Completing a task can stop linked tracking and remove future plans. The result includes an undo token. Project deletion removes its assigned tasks and requires explicit confirmation. For Task Type merges, show the preview. The user completes the permanent change in Timebox by renaming the source to the existing target under Task Types, then choosing Review merge and Confirm merge. Changing a Time Goal target takes effect in the next period.

## Local plugins

**Upgrading an installed plugin:** update or reinstall it from the updated marketplace checkout, remove `TIMEBOX_API_KEY` and old introspection settings from your environment and `~/.config/timebox/mcp.env`, then restart the client. Old keys and single-owner tokens do not work against the account backend. Reconnect each installation; no grants are migrated. Set `TIMEBOX_MCP_MODE=legacy` only for a separate, pre-account, single-user backend. There is no automatic fallback.

Save the following settings in `~/.config/timebox/mcp.env`, readable only by your user. This gives desktop-launched clients the same configuration as shell clients. Environment variables passed to the process take precedence.

```dotenv
TIMEBOX_API_URL=https://api.example.com
TIMEBOX_MCP_PUBLIC_URL=https://timebox-mcp.example.com/mcp
TIMEBOX_MCP_CLIENT_NAME=Timebox on my laptop
```

Use the account API origin and exact MCP resource configured by the operator. Defaults for local development are `http://127.0.0.1:8000` and `http://127.0.0.1:8765/mcp`. Install [uv](https://docs.astral.sh/uv/getting-started/installation/) on the client's PATH. The plugin starts over stdio; no HTTP MCP listener is needed.

On the first tool call, the plugin opens the system browser. Sign in to Timebox, check the account, client name and temporary loopback return address, then approve or deny. Only approve a request you started. The plugin checks the callback state and uses PKCE. It keeps credentials in memory and refreshes them while running. Each new process requires approval again. To request write access, set `TIMEBOX_MCP_REQUEST_WRITE=1`, restart, and opt in on the approval page. The environment setting alone cannot enable writes.

From the **repository root**, choose your client.

**Codex**

```sh
codex plugin marketplace add .
codex plugin add timebox@timebox-plugins
```

Start a new session and open `/mcp` to see the Timebox tools.

**Claude Code**

```sh
claude plugin marketplace add "$PWD"
claude plugin install timebox@timebox-plugins
```

Start a new session and open `/mcp`. For a one-session preview, use `claude --plugin-dir ./plugins/timebox`.

**Claude Desktop and other stdio clients**

Register `uv` as the command, with the following arguments. Substitute the absolute path to your checkout. Use an absolute path to uv as well if the desktop app cannot find it.

```json
{
  "mcpServers": {
    "timebox": {
      "command": "uv",
      "args": ["run", "--isolated", "--frozen", "--directory", "/absolute/path/to/timebox/plugins/timebox", "server.py"]
    }
  }
}
```

## Hosting account OAuth

The account API is the authorization server. Apply migration `051_mcp_grants` and the account cutover permissions before starting the API. Set these variables on the **account backend** (omit the callback list for loopback clients only):

```dotenv
TIMEBOX_OAUTH_ISSUER=https://api.example.com
TIMEBOX_MCP_PUBLIC_URL=https://timebox-mcp.example.com/mcp
TIMEBOX_MCP_CONSENT_URL=https://app.example.com/
TIMEBOX_MCP_REDIRECT_URIS=https://client.example.com/oauth/callback
```

The issuer is an origin without a path. The consent URL is the Timebox web root. Use only exact, trusted HTTPS callback URLs, comma separated without spaces, query strings or fragments. HTTP callbacks are limited to loopback with a port. Never configure a wildcard or an open redirect. If both issuer and consent URL are omitted, OAuth issuance and planner access via MCP are disabled; owners can still revoke grants.

For **one combined host**, include both `backend/` and `plugins/timebox/` in the deployment context, not just the legacy `backend/` root. Keep the [account API settings and restricted database role](../../docs/account-rollout.md), set `TIMEBOX_MCP_MODE=accounts`, and set `TIMEBOX_MCP_PUBLIC_URL` to the exact issuer origin plus `/mcp`. Build and start from the repository root:

```sh
cd backend
uv sync --locked --extra hosted
PYTHONPATH=../plugins/timebox .venv/bin/uvicorn scripts.host_accounts:create_host \
  --factory --host 0.0.0.0 --port "$PORT" --no-access-log
```

Route the API and both discovery paths to this one port behind HTTPS. Requests to the planner and token exchange stay in process and still pass through the account API's authorization checks. Confirm `/ready`, both discovery documents and 401 on an unauthenticated POST to `/mcp`. Keep proxy rate limits and log redaction in place; disabling Uvicorn access logs and suppressing informational HTTP client logs does not change upstream logging.

For a **separate MCP host**, set `TIMEBOX_API_URL` to the API origin and use the same `TIMEBOX_MCP_PUBLIC_URL` and `TIMEBOX_OAUTH_ISSUER` as the account backend. Start from the repository root:

```sh
uv run --isolated --frozen --directory plugins/timebox server.py --transport hosted-http
```

Proxy the public MCP hostname over TLS to `127.0.0.1:8765`, preserving Host, Authorization, `/mcp` and `/.well-known/oauth-protected-resource/mcp`. Keep the API issuer's `/.well-known/oauth-authorization-server` and `/oauth/` routes reachable. Rate-limit public registration and authorization requests and exclude authorization headers, callback queries and token request/response bodies from logs.

Connect an OAuth-capable client to the exact MCP URL. Use public dynamic registration (`token_endpoint_auth_method=none`), authorization code + S256 PKCE, and that URL as `resource` at authorization, token exchange and refresh. Request `timebox` alone for reads, or `timebox timebox.write` to offer the owner a choice. A client that only requests the default scope remains read-only. Inspect the returned scope. Use the MCP access token only at the MCP resource; never supply an interactive session, backend key or planner credential. The connector exchanges it for a separate, route-limited planner credential. Access lasts up to an hour; rotate the refresh token after each use. A grant ends after 30 days or immediately on revocation.

For **local HTTP**, configure the backend with a loopback issuer, web root and `TIMEBOX_MCP_PUBLIC_URL=http://127.0.0.1:8765/mcp`. Start the command above with `--transport local-http` and use that URL in the client. The port must match `--port` (default 8765). Local HTTP still requires OAuth. A deployment accepts one resource URL; use stdio with the configured resource to connect locally to a hosted deployment.

`TIMEBOX_MCP_MODE=benchmark` is reserved for the synthetic loopback test harness. It requires local HTTP, a loopback API and the harness's ephemeral `TIMEBOX_MCP_BENCHMARK_TOKEN`. Never use it to serve accounts.

## Local verification

From the repository root with locked dependencies and Docker available:

```sh
uv run --isolated --frozen --project plugins/timebox python -m unittest discover -s tests/mcp
(cd backend && DATABASE_URL=sqlite:///:memory: TIMEBOX_MCP_POSTGRES=1 uv run --locked --extra dev --extra hosted python -m pytest -q tests/test_mcp_auth.py)
```

Redacted integration checks (2026-12-12): a synthetic read grant listed projects (200) but could not create one (403); a separately approved writer created one (201). A retired key and an MCP access token sent directly to the planner both failed (401). A revoked planner credential failed on its next call (401), while the other grant survived interactive sign-out. Disposable PostgreSQL isolated two planners and prevented reactivation from restoring grants, pending approvals or unredeemed codes. Connector checks use simulated upstream responses and a real loopback callback, not production identities or live third-party clients.

## Classifying new entries

Give tasks and recurring series descriptive titles. Use `name` for a standalone plan and `selection.name` for starts, switches and backfills. Omit `task_type_id` to inherit a link or let Timebox classify after saving. The immediate result may still show null or `unspecified`. Timebox can create one broad root when no saved path fits, including on the first capture. Never list or create categories just to classify. Pass an existing ID for an explicit choice, or null to leave unclassified. Omission on an edit preserves the current value. An adopted plan keeps its category.

Use `get_classification_questions` on request. Only with the user's explicit permission, call `answer_classification_question` with the offered name and ID to remember it for future matching names. To create an offered root, pass its exact path as `new_root` with a null ID. Leave both null to skip. Answers do not edit previous entries. See [ADR 0034](../../docs/adr/0035-agent-task-type-inference.md).

### Workouts

Enable **Settings → Plugins → Workouts** in Timebox before using the connector. Only the planner can configure the plugin. A read grant can call `read_workouts` to resolve exercise IDs, inspect sets and find the current revision. A write grant can call `record_workout` with one change, including a batch of sets. Reuse the same operation ID and exact arguments after a timeout. Request clarification for ambiguous references and confirm before deleting data or switching activities. See [Workout commands](../../docs/workouts.md#api-and-tools).
