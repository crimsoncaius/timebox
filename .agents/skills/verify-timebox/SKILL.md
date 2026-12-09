---
name: verify-timebox
description: Verify Timebox web changes by driving real Day, Battle Plan, Chronicle, Recurring, or Task Types flows against a disposable Postgres database. Capture browser and API evidence. For Android changes, follow the repository's T3 device workflow.
---

# Verify Timebox

Use the [feature map](features/README.md) to pick the affected user entry points and the persisted state to check. Timebox has a React web app and a native Android app backed by FastAPI and Postgres. This launcher is for isolated web and API checks. For Android builds, installs, launches, evidence and shutdown, follow [T3 device workflow](../../../docs/agents/t3-devices.md) and [APK distribution](../../../docs/agents/apk-distribution.md). The Android build has its own configured server. A web pass does not cover Android.

## Launch

From the repository root on a macOS or Linux dev machine, use Bash, `curl`, `lsof`, Node 20.19+ (20.x) or 22.12+, `uv`, and Postgres 15+ binaries. Set `PG_BIN` when `pg_config --bindir` points at the wrong installation. For example, with Homebrew Postgres 17 already installed:

```bash
export PG_BIN="$(brew --prefix postgresql@17)/bin"
```

On a fresh checkout or after a lockfile change, prepare the dependencies. Install the pinned Chromium build if it is missing:

```bash
(cd backend && uv sync --locked --inexact)
(cd frontend && npm ci)
(cd frontend && PLAYWRIGHT_SKIP_BROWSER_GC=1 npm exec -- playwright install chromium)
```

Run the packaged Battle Plan journey from the root:

```bash
.agents/skills/verify-timebox/scripts/with-timebox \
  .agents/skills/verify-timebox/scripts/battle-plan.mjs
```

`with-timebox` initializes Postgres in a private temporary directory with a Unix socket and no TCP listener. It runs `alembic upgrade head`, launches this checkout's API and Vite on loopback, and runs the supplied command only after the doctor check passes. The starting fixture is the migrated, empty application database in UTC, with no account setup required. API-key auth, AI integrations and calendar credentials are disabled for this run. Drive any additional test data through the UI or use the public API for setup outside the feature being verified.

For a targeted Playwright recipe, give the launcher a local command that reads `TIMEBOX_VERIFY_URL` and writes under `TIMEBOX_VERIFY_EVIDENCE`. Both are exported to that command. For a manually driven session, pass `bash` in an interactive terminal; `exit` cleans it up. Keep the default ports `18002` (API) and `15175` (web) or give a parallel run distinct free ports with `TIMEBOX_VERIFY_API_PORT` and `TIMEBOX_VERIFY_WEB_PORT`. The launcher refuses to use an occupied port. Evidence and database directories are unique to each invocation. The normal review and Playwright suite ports are separate. For ordinary browser tests, [the existing E2E suite](../../../frontend/playwright.config.ts) is still available and uses SQLite.

## Doctor

Require the launcher's `Ready:` line before driving the app. The read-only check verifies that both listener PIDs belong to this run and that the Vite proxy reaches `/api/ready` and `/api/projects` successfully. A ready response includes `database: ok` and matching `alembic.current` and `alembic.head`. If a live session looks wrong, run `curl -fsS "$TIMEBOX_VERIFY_URL/api/ready"` inside it and confirm listener PIDs with `lsof -nP -iTCP:15175 -iTCP:18002 -sTCP:LISTEN` (substitute custom ports). Compare with the PIDs printed at launch. If the check fails, inspect `alembic.log`, `postgres.log`, `api.log`, and `web.log` to find the failed stage. `git-head.txt` and `git-status.txt` identify the revision and whether the checkout had edits at launch.

## Drive

Start with a fresh browser context and the run URL. Use [the Battle Plan helper](scripts/battle-plan.mjs) as the Playwright example: exact accessible names, a separate read after reload, and tracing. Use the baseline and locators in the matching feature recipe. If browser work in T3 was requested, use that thread's preview tools for interactive driving and close the tab you opened when done. Use the real UI for the action whose behavior you are proving.

## Evidence

Each run prints its path under `artifacts/verify-timebox/`. Record the feature and entry point, the action and resulting state, and any unmet precondition. Capture an ARIA snapshot and screenshot for a UI assertion, plus a trace or screenshots before and after for the action. For a write, reload and check the corresponding public API read through the same proxy. The bundled journey saves `task-before-save.png`, `task-after-reload.png`, `battle-plan.aria.txt`, `battle-plan-trace.zip`, and `stored-task.json`. Use `npm exec -- playwright show-trace` from `frontend/` with the absolute trace path to inspect the steps.

## Cleanup

On success, failure or normal interruption, the launcher stops its Vite and API processes, shuts down the disposable Postgres cluster, and removes its scratch directory. After it exits, confirm its ports have no listeners from the run and the named evidence still exists. If Postgres cannot stop, the launcher reports its scratch directory and preserves it. Close only the browser or device session opened for verification, using the T3 device doc for Android shutdown.

## Helpers

- `scripts/with-timebox command [argument ...]` manages the isolated stack and exports the run URL and evidence directory.
- `scripts/battle-plan.mjs` runs the packaged UI journey when passed to `with-timebox` as shown above.
