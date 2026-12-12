# Timebox MCP

Connect a Timebox backend to Codex, Claude Code, ChatGPT, or Claude. The server calls the same HTTP API as the Timebox clients. It needs a running Timebox backend and uv. It can run on a separate machine from the backend.

Version 0.3 includes 52 tools. Use the matching Timebox backend for task lookup by ID. Hosted connections with the existing `timebox` OAuth scope receive the updated catalog on upgrade. MCP clients discover required parameters, optional fields, formats, and write annotations through `tools/list`.

The connector sends `X-Timebox-Source: mcp` so Change History labels saved changes **External agent** and puts them in **Needs review**. The header describes the source. It does not authenticate an agent or grant access. Older connectors that omit the header can appear as **Manual**.

| Area | Read tools | Write tools |
| --- | --- | --- |
| Battle Plan Tasks | `list_tasks`, `get_task` | `create_task`, `update_task`, `create_subtask`, `set_subtask_checked`, `complete_task`, `undo_task_completion`, `reopen_task`, `trash_task`, `restore_task`, `archive_completed_tasks`, `unarchive_task` |
| Projects | `list_projects` | `create_project`, `rename_project`, `delete_project` |
| Task Types | `list_task_types`, `preview_task_type_merge` | `create_task_type`, `rename_task_type` |
| Day Planning | `get_day`, `get_day_summary` | `create_planned_block`, `update_planned_block`, `delete_planned_block`, `commit_plan` |
| Reports | `get_chronicle`, `get_trends` | — |
| Recurring Tasks | `list_recurring_series`, `get_recurring_series`, `get_routine_calendar`, `preview_recurrence` | `create_recurring_series`, `update_recurring_series`, `change_recurring_status` |
| Habits | `get_habits` | `record_habit`. Use `update_recurring_series` to configure tracking for the series or individual Checklist Items. |
| Time Goals | `get_time_goals`, `get_goal_period` | `create_time_goal`, `change_goal_target`, `replace_time_goal`, `delete_time_goal` |
| Activity Tracking | `get_activity`, `get_day` | `change_tracking`, `undo_tracking_switch`, `record_actual_block`, `update_actual_block`, `delete_actual_block` |
| Shared settings | `get_shared_settings` | `set_reporting_timezone` |

### Calling the tools

- **Review a week.** Pass any date in the week to `get_habits` and `get_time_goals` as `week`. For recorded time by Task Type, call `get_trends` with `{"period":"week","anchor":"2026-12-02"}`, or `{"period":"custom","start":"2026-11-26","end":"2026-12-02"}` for the last seven days. Its `by_task_type` lists every recorded path; `parent_totals` are rollups. Calendar Weeks start on Monday in the Reporting Time Zone. Progress and totals are calculated from the underlying records.
- **Record a Habit.** Read the series ID, eligible dates and Checklist Item IDs from `get_habits`. Call `record_habit` with `{"series_id":12,"day":"2026-12-02","tick":true}`. Supply `item_id` to check just one item. For a quota Habit, each tick adds one session and each untick removes one. Read the week after a lost response before retrying.
- **Set up a routine.** Pass a `rule` to `preview_recurrence`, then pass it with a title to `create_recurring_series`. For example, a weekly quota can use `{"mode":"quota","frequency":"weekly","start_date":"2026-12-02","quota_count":3}`. Use `options.track_as_habit` to track it in Habits. A Task Type is optional. If you suggest creating one, set up the Habit first and ask for approval of the new path. For scheduled pre-planning, choose `ready_to_plan` or supply `planned_time` and `preplanning_schedule.slots`. A backfill conflict reports how many past tasks would be created for the user to review.
- **Edit a task.** Use IDs from `list_tasks`. Pass only the fields to change, such as `{"task_id":42,"changes":{"project_id":7,"reminder_at":null}}`. A date-only deadline uses YYYY-MM-DD. Timed reminders and deadlines require a UTC offset. Use `get_task(include_description=true)` when the user asks for their Task Description.
- **Use relative dates.** Day reads, Planned Block tools, each `commit_plan` placement's `date`, and `list_tasks.planning_date` accept a relative day such as `{"day_offset":-1}`. Set `day_offset` to `-1` for yesterday, `0` for today, or `1` for tomorrow in the Reporting Time Zone. For `record_actual_block` timestamps, add a local clock time, such as `{"day_offset":-1,"local_time":"07:00"}`. If the local time is ambiguous or skipped during a daylight saving transition, supply an explicit timestamp with a UTC offset. ISO dates and timestamps remain supported.
- **Plan and record time.** Planned Blocks use minutes from local midnight. The day response identifies their source and whether Timebox can edit them. For a Google-linked block, direct the user to Google Calendar. Use `commit_plan` for an atomic batch of Ready to Plan placements. Actual Blocks use timestamps with UTC offsets. Every block also carries `start_local` and `end_local` in the Reporting Time Zone. `record_actual_block` refuses an interval that overlaps recorded time and names the block; pass `check_only` to list conflicts without writing. Google Calendar syncs in the Timebox app; `get_shared_settings` reports whether it is connected. For a switch or stop, first call `get_activity` and pass the observed ID as `current_id`. Tracking writes and the Reporting Time Zone setter require Activity Tracking enabled on the backend.
- **Review changes with side effects.** Completing a task can stop linked tracking and remove future plans. The result includes an undo token. Project deletion removes its assigned tasks and requires explicit confirmation. For Task Type merges, show the preview. The user completes the permanent change in Timebox by renaming the source to the existing target under Task Types, then choosing Review merge and Confirm merge. Changing a Time Goal target takes effect in the next period.

## Local plugins

Save the following settings in `~/.config/timebox/mcp.env`, readable only by your user. This gives desktop-launched clients the same configuration as shell clients. Environment variables passed to the process take precedence.

```dotenv
TIMEBOX_API_URL=http://127.0.0.1:8000
TIMEBOX_API_KEY=your-timebox-backend-key
```

The URL defaults to the address above. Omit the key for a local backend with no `API_KEY`. Install [uv](https://docs.astral.sh/uv/getting-started/installation/) on the client's PATH. The plugin uses its packaged lockfile to start the MCP server over stdio.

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

## Hosted connectors for ChatGPT and Claude

Use a public HTTPS address for the MCP server and keep the Timebox backend private. The hosted transport uses Streamable HTTP and OAuth protected-resource discovery. It authorizes one Timebox owner. The backend API key and the connector's OAuth access token are separate credentials.

1. Choose an OAuth provider with authorization-server or OpenID discovery, authorization code flow with PKCE S256, and RFC 7662 token introspection with HTTP Basic client authentication. Register ChatGPT and Claude as OAuth clients using the callback URLs displayed during their connection setup, or enable compatible dynamic client registration.
2. Configure a resource audience equal to the exact public URL, such as `https://timebox-mcp.example.com/mcp`, and a scope named `timebox`. Grant the owner access. Configure introspection to return `active`, `token_type` (`Bearer` for access tokens), `sub`, `aud`, `scope`, and `client_id`. The server also checks `iss` and `exp` when supplied.
3. On the MCP host, set the backend settings above and the following values in its environment or its user's private MCP configuration file. The client ID and secret here belong to the resource server for introspection. The owner subject is the provider's stable identifier for your user.

```dotenv
TIMEBOX_MCP_PUBLIC_URL=https://timebox-mcp.example.com/mcp
TIMEBOX_OAUTH_ISSUER=https://identity.example.com/realms/timebox
TIMEBOX_OAUTH_INTROSPECTION_URL=https://identity.example.com/realms/timebox/protocol/openid-connect/token/introspect
TIMEBOX_OAUTH_CLIENT_ID=timebox-resource-server
TIMEBOX_OAUTH_CLIENT_SECRET=your-resource-server-secret
TIMEBOX_OAUTH_OWNER_SUB=your-owner-subject
```

4. Start the service from the repository root. Route the public hostname through a TLS reverse proxy to `127.0.0.1:8765`, preserving the public Host header, the Authorization header, `/mcp`, and `/.well-known/oauth-protected-resource/mcp`. Use `--port` to change the listener.

```sh
uv run --isolated --frozen --directory plugins/timebox server.py --transport hosted-http
```

5. In **ChatGPT**, open **Plugins → Add custom MCP server**, enter the HTTPS URL, choose OAuth, and create the plugin. In **Claude**, open **Settings → Connectors → Add custom connector**, enter the same URL, and connect. Enter the corresponding OAuth client ID and secret if using pre-registered clients. Sign in as the configured owner, then ask for today's plan. Workspace settings control which accounts can add custom connectors. [OpenAI Docs](https://developers.openai.com/apps-sdk/deploy/connect-chatgpt) · [Claude connector setup](https://support.claude.com/en/articles/11175166-getting-started-with-custom-connectors-using-remote-mcp)

### API clients

For the **OpenAI Responses API**, include this entry in `tools`. Supply a current owner access token in `authorization`. [OpenAI Docs](https://developers.openai.com/api/docs/guides/tools-connectors-mcp)

```json
{"type":"mcp","server_label":"timebox","server_url":"https://timebox-mcp.example.com/mcp","authorization":"<access-token>","require_approval":"always"}
```

For the **Claude Messages API**, include these fields alongside the model and messages. Use the MCP connector beta header for your API version (currently `anthropic-beta: mcp-client-2025-11-20`). Applications enabling write tools should confirm the intended change and reflect any destructive effects in their approval UI. [Claude MCP connector reference](https://platform.claude.com/docs/en/agents-and-tools/mcp-connector)

```json
{
  "mcp_servers": [{"type":"url","name":"timebox","url":"https://timebox-mcp.example.com/mcp","authorization_token":"<access-token>"}],
  "tools": [{"type":"mcp_toolset","mcp_server_name":"timebox"}]
}
```

## Local verification

For a local HTTP client such as MCP Inspector, start a loopback listener and connect to `http://127.0.0.1:8765/mcp`. This mode trusts local processes. Use `hosted-http` for a reverse proxy or tunnel.

```sh
uv run --isolated --frozen --directory plugins/timebox server.py --transport local-http
```

From the repository root, run the hosted connector tests with the locked dependencies.

```sh
uv run --isolated --frozen --project plugins/timebox python -m unittest discover -s tests/mcp
```
