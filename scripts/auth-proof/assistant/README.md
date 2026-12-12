# Authenticated MCP loopback proof

From the repository root, with Docker Compose, Node and uv:

```sh
npm ci --prefix scripts/auth-proof/assistant --ignore-scripts
PYTHONPATH=plugins/timebox uv run --project plugins/timebox --frozen python scripts/auth-proof/assistant_probe.py
```

The Python MCP SDK (1.30.0) starts without credentials, discovers the separate issuer from FastMCP’s HTTP challenge and protected resource metadata, registers a public client and performs PKCE with scripted login and consent. It lists the synthetic tools and reads the first account’s value. The fixture uses a temporary loopback `/mcp` audience rather than the example HTTPS resource.

Advertising scopes only in discovery failed SDK registration with `400 invalid_client_metadata`. The fixture now configures the scopes on the provider and records consent for both provider and resource scopes. It defaults registrations to native for the loopback callback. The SDK requests the baseline `timebox` scope; the explicit write request and refresh/revocation exchanges use the probe’s HTTP OAuth client, not SDK scope escalation or automatic refresh.

December 12, 2026: authenticated SDK calls with those grants rejected a read-only write without mutation, allowed an opted-in write, and kept the other account’s value unchanged. The next call on the open reader session after revocation failed with HTTP 401. The writer and a second client for the reader still read their respective values.

Test only: two fixed `OwnerTokenVerifier` instances try live introspection in sequence. No production multi-user routing, planner storage, hosted connector, real consent UI or HTTPS deployment is exercised. The local issuer and disposable database stop on exit.
