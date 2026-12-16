---
name: launch-timebox
description: Launch the Timebox frontend, backend, Android app, and local emulator dashboard.
---

# Launch Timebox

For Android in T3 Code, follow the [device workflow](../../../docs/agents/t3-devices.md) on every platform. Use [Timebox Dev](../../../android/README.md#local-accounts-without-google-353) for local planner work.

## macOS and Linux

Follow [database setup](../../../README.md#database) and [the two-terminal launch](../../../README.md#run-locally) with a local development database. Check that ports 8001 and 5176 are free before starting. Verify the API through `http://127.0.0.1:5176/api/ready`, then confirm the changed flow at `http://127.0.0.1:5176`. Leave the review processes running. For disposable web checks, use [Verify Timebox](../verify-timebox/SKILL.md).

## Windows in T3 Code

Run `scripts\launch-timebox.ps1 -SkipAndroid -Json` for the API and web app. Check the launcher result and database fields as described below. Use T3 for Android so the launcher does not start its own emulator.

## Windows PowerShell launcher outside T3

1. Confirm this checkout still owns frontend `5176`, API `8001`, Postgres `15433`, and the registered Android ports.
2. From the repository root, run `scripts\launch-timebox.ps1 -Json`. This is the source of truth for container/process identity, the local-only database target, backup-first migrations, API and proxy probes, Android installation, and foreground verification.
3. Treat a nonzero exit as a failed launch. Preserve the API-stopped state after any backup, migration, or invariant failure and report the emitted backup path and error.
4. On success, read `%LOCALAPPDATA%\Temp\timebox-launch\status.json`, open `http://127.0.0.1:5176/` for review, and report all three surfaces plus the Alembic and database fields.
5. Start or reuse the local emulator dashboard as described below, open it alongside Timebox, and include its URL in the launch result. Report a dashboard failure separately from the application launch result.

When `alembicCurrent` equals `alembicHead`, report the schema invariant as satisfied and the backup as not applicable. When a migration ran, report the verified backup path, size, and SHA-256 from the launcher output.

### Local emulator dashboard

The dashboard lives in the Git-ignored `.emulator-dashboard/` directory. Use this checkout's copy if present; from another worktree, use `C:\Users\Caius\Desktop\timebox\.emulator-dashboard\server.py`. If neither exists, report that the local dashboard is unavailable and complete the application launch.

Read `PORT` from that `server.py` and use `http://127.0.0.1:<PORT>/`. Reuse a running dashboard when `/api/status` returns the expected reservation JSON with a `slots` array. Otherwise, start `python` with the absolute server path using `Start-Process -WindowStyle Hidden`, set the working directory to its repository root, and redirect stdout and stderr into `.emulator-dashboard/`. Keep the configured port; inspect an occupied port before attempting another process.

Verify `/api/status` succeeds, then open the dashboard in a visible browser tab, reusing an existing matching tab. Verify reservation cards appear and retain the tab for user review. Leave the server running. Launching the dashboard does not acquire, resume, or release emulator reservations; those controls remain available for the user's review workflow. Keep its files ignored by Git.
