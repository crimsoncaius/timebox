# Timebox MCP

Connect a Timebox backend to Codex, Claude Code, ChatGPT, or Claude. The server calls the same HTTP API as the Timebox clients. It needs a running Timebox backend and uv. It can run on a separate machine from the backend.

| Tool | What it does |
| --- | --- |
| `get_day` | Returns Planned Blocks and Actual Blocks for a date, including full start and end instants. An open Actual Block has a null end. |
| `get_day_summary` | Compares planned and actual minutes by Task Type. Both day tools default to Today in the Reporting Time Zone. |
| `list_projects` | Looks up Battle Plan Project names and IDs. |
| `list_tasks` | Pages through active, archived, or trashed Battle Plan Tasks, including Subtasks and Session Tasks. |
| `list_task_types` | Looks up Task Type paths and IDs for scheduling. |
| `create_planned_block` | Adds a block within one local day. An optional Task link clears that Task's Ready to Plan flag. Overlap and scheduling rules come from Timebox. |

Try “How much time did I plan and record today?” or “Schedule a block called Weekly review tomorrow from 09:00 to 09:30.” The latter changes the plan. The tools expose names and scheduling details. Supporting Notes and Task Descriptions stay in Timebox.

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

For the **Claude Messages API**, include these fields alongside the model and messages. Use the MCP connector beta header for your API version (currently `anthropic-beta: mcp-client-2025-11-20`). Applications that enable the write tool should obtain the user's scheduling intent before sending the request. [Claude MCP connector reference](https://platform.claude.com/docs/en/agents-and-tools/mcp-connector)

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
