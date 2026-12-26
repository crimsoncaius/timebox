# Timebox

Timebox combines a dual-lane daily planner with a task and project backlog. The **React + Tailwind** web app, native **Kotlin + Compose** Android app and [SwiftUI iPhone client](ios/README.md) share a **FastAPI + Postgres** backend. The iPhone client supports synthetic Dev accounts and requires separate configuration for signed testing.

Plan and track **planned** vs **actual** time blocks on a 30-minute grid, pull Ready to Plan tasks onto the day, and manage projects, subtasks, deadlines, reminders, recurring work, archives, and trash. The backend uses a **fixed app timezone** (`APP_TIMEZONE`) so every device agrees on “today”.

There is also a native **Kotlin + Compose** Android client in [android/](android/README.md), talking to the same API.

## Benchmarks

The [benchmark catalog](benchmarks/README.md) lists the routing, Assistant, voice, MCP and Android suites, with their datasets, commands, costs and reports.

## MCP plugins and connectors

Manage tasks, plans, recorded activity, Habits, recurring routines, Time Goals, and the shared Reporting Time Zone from ChatGPT, Codex, or Claude. Read Chronicle and Trends for progress reports. [Install the Timebox MCP plugin or connect a hosted server](plugins/timebox/README.md).

## Prerequisites

- Node.js 20+
- Python 3.11+
- [uv](https://docs.astral.sh/uv/getting-started/installation/) (recommended for the backend; manages `.venv` and `uv.lock`)
- Postgres 15+ (local or Docker)

## Environment

[.env.example](.env.example) documents all supported variables. Environment files are resolved relative to the process working directory:

- When starting the API from `backend/`, put backend values in `backend/.env` or export them in the shell.
- When starting Vite from `frontend/`, put `VITE_*` values in `frontend/.env` or export them in the shell.
- A repo-root `.env` is not loaded automatically by those commands.

The backend reads `DATABASE_URL`, `APP_TIMEZONE`, `CORS_ORIGINS`, optional `CORS_ORIGIN_REGEX`, and optional `API_KEY`. Vite uses `VITE_API_BASE_URL` for direct API requests, or proxies `/api` to `VITE_API_PROXY_TARGET` during development.

| Frontend command (from `frontend/`) | UI port | Default `/api` proxy target |
| --- | ---: | --- |
| `npm run dev` | 5174 | `http://127.0.0.1:8000` |
| `npm run dev:review` | 5176 | `http://127.0.0.1:8001` |

Set `VITE_API_PROXY_TARGET` in `frontend/.env` or the shell to override either default. Vite reads `frontend/.env` from the frontend working directory. Both commands stop if their UI port is already occupied.

## Database

Create a database and user matching `DATABASE_URL`, then run migrations from `backend/`:

```bash
cd backend
uv sync --extra dev
alembic upgrade head
```

If you previously ran an older schema (with `hour_entries`), `alembic upgrade head` applies the follow-up migration that drops `hour_entries` and creates `time_blocks`. Later migrations add the global day window, hierarchical task types, linked planned/actual blocks, Battle Plan projects and tasks, Ready to Plan scheduling, recurring templates, and blocked-task state. Always back up production data before migrating.

Without uv: `python -m pip install -e ".[dev]"` (from `backend/`).

## Run locally

On Windows, the review launcher verifies the registered ports, Postgres identity, database URL, Alembic revision, API readiness, Vite proxy, and Android foreground activity before reporting success:

```powershell
.\scripts\launch-timebox.ps1
```

It writes logs and machine-readable `status.json` under `%LOCALAPPDATA%\Temp\timebox-launch`. Use `.\scripts\stop-timebox.ps1` to stop only processes and containers whose Timebox identity is verified. Pass `-KeepDatabase` or `-KeepAndroid` when those surfaces should remain running.

To use a personal ChatGPT subscription for Assistant, follow [Use a ChatGPT plan locally](docs/assistant.md#use-a-chatgpt-plan-locally) before starting the API.

**Terminal 1 — API**

```bash
cd backend
uv sync --extra dev
uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8001
```

Set `DATABASE_URL`, `APP_TIMEZONE`, and `CORS_ORIGINS=http://localhost:5176,http://127.0.0.1:5176` in `backend/.env` or the shell first. In PowerShell, temporary values use `$env:NAME="value"`; on macOS/Linux, use `export NAME="value"`.

**Terminal 2 — UI**

```bash
cd frontend
npm install
npm run dev:review
```

The review command proxies `/api` to `http://127.0.0.1:8001` by default. Open `http://127.0.0.1:5176`.

These commands use the workspace's registered Timebox ports. The Android emulator's debug build also defaults to API port `8001`.

## Tests

Keep tests for persisted behavior, validation, time calculations, offline recovery, concurrency, accessibility, and destructive actions. Prefer one representative browser/device journey over repeated integration tests of the same logic. Screenshot capture without baseline comparison, fixed palette/spacing assertions, and retired UI flows are excluded.

```bash
cd backend && uv run --extra dev --extra eval python -m pytest
cd frontend && npm test
cd frontend && npm run lint
cd frontend && npm run build
cd frontend && npm run e2e
```

The Windows launcher safety helpers have a focused Pester suite:

```powershell
Invoke-Pester .\scripts\tests\Timebox.Launch.Tests.ps1
```

`npm test` runs Vitest unit/component tests. `npm run e2e` starts isolated API and web servers with a SQLite test database, then checks core routes, task lifecycle, planning placement, themes, and responsive layouts. Install its browser once with `npx playwright install chromium`. Recurrence rules and editing remain covered by backend and component tests. The backend command includes the optional `eval` dependencies required by its controlled optimizer tests; it makes no paid model calls.

**E2E note:** Playwright uses the dedicated ports declared in [frontend/playwright.config.ts](frontend/playwright.config.ts) and may reuse listeners already occupying those exact ports outside CI. If a stale E2E server or schema causes failures, stop that listener or delete `backend/e2e.sqlite` so Playwright can start a fresh API using `AUTO_CREATE_TABLES=1`.

Android unit tests and builds use the checked-in Gradle wrapper. On Windows, use the repository launcher so Gradle automatically uses an installed JDK 17+ without changing the machine-wide Java configuration:

```powershell
.\scripts\android-gradle.ps1 testDebugUnitTest assembleDebug
```

Android instrumentation tests use the [isolated emulator helper](docs/agents/android-emulators.md).
Check its SDK image prerequisites first. From the repository root run

```sh
python3 scripts/android-emulator.py test --owner "your-task-id"
```

It selects an isolated emulator and releases it after testing. Interactive work
and reviews use T3 Code's Device panel; see [T3 Code device workflow](docs/agents/t3-devices.md).
For helper review holds and recovery, see [Android emulator ownership](docs/agents/android-emulators.md).

On macOS or Linux, set `JAVA_HOME` to JDK 17+ and run `cd android && ./gradlew testDebugUnitTest assembleDebug`.

## Design and behavior references

The visual source of truth is [DESIGN.md](DESIGN.md). Native Android setup and behavior are documented in [android/README.md](android/README.md). Current domain vocabulary and decisions live in [CONTEXT.md](CONTEXT.md) and [docs/adr/](docs/adr/); implementation-specific design and verification notes are organized under [docs/design/](docs/design/), [docs/specs/](docs/specs/), and [docs/reports/](docs/reports/).

## Product surfaces

See the [feature map](FEATURES.md) for platform availability, implementation links and verification steps across the product.

- **Day:** Planned and actual lanes, Ready to Plan scheduling, linked completions, notes, and overlap validation.
- **Chronicle:** Browse dates through Today with plans, recorded activity, or Task Completion.
- **Battle Plan:** Projects and admin tasks, subtasks, status and priority metadata, deadlines, reminders, manual ordering, archive, and trash.
- **Recurring:** Scheduled and quota-based templates with preview, pause, resume, end, and deletion workflows.
- **Task types:** Reusable hierarchical slash-path categories shared by blocks, tasks, and recurring templates.
- **Settings:** One page grouped the same way on web and Android: Day & time (Reporting Time Zone, shared by all devices), then device-only Focus & check-ins, reminders and notifications, appearance, and (Android) server connection.

## API assumptions

- **Timezone:** The backend owns `APP_TIMEZONE`; the UI uses `meta` from day responses for “today” and server time.
- **Auth and readiness:** The legacy `app.main:app` and local `npm run build` use single-user access. Never unset `API_KEY` on an exposed legacy server. Google Calendar consent does not authenticate planner access. The [account rollout](docs/account-rollout.md) pairs `app.multi_user:create_app --factory` with `npm run build:accounts`, Google sign-in via Supabase, and an ownership-converted PostgreSQL database with the [planner sync schema](docs/agents/battle-plan-sync.md#defaults-and-emergency-controls). Account builds default to local planner saves. Vercel builds target this pair. `/health` and `/ready` remain open; account readiness checks the restricted database role, migration revision and planner policies.
- **Day summary:** `GET /days/{date}/summary` returns planned/actual totals plus per-task-type minutes without creating the day. The old Android Day Review UI was removed while reporting is reconsidered; this endpoint remains as a possible reporting primitive.
- **Day preview:** `GET /days/{date}/preview` returns renderable day data without creating a missing day. The Android client uses it for the neighbouring dates in its Day column.
- **Day and Chronicle reads:** `GET /days/{date}` renders missing dates without saving a Day row. `GET /days/chronicle?month=YYYY-MM` returns qualifying dates for the requested month, defaulting to the current month in the Reporting Time Zone. Empty saved Day rows stay stored but do not appear in Chronicle.
- **E2E / SQLite:** Setting `AUTO_CREATE_TABLES=1` lets the API create tables on startup (used by Playwright). Do **not** use this for production Postgres; use Alembic instead.
- **Whole-day timeline:** Every Day spans midnight to midnight in the Reporting Time Zone; see [ADR 0020](docs/adr/0020-day-always-shows-whole-day.md).
- **Task types:** Manage reusable **path** categories under **Task types** (`GET`/`POST /task-types`, `PATCH /task-types/{id}`). Before deleting, show the user the Task Type, references and goal histories from `GET /task-types/{id}/delete-preview`. Send its `preview_token` with the chosen options on `DELETE /task-types/{id}`. A missing or stale token returns HTTP 412. Fetch a new review and ask for confirmation again. Names are canonical lowercase slash paths (e.g. `coding`, `coding/ai`, `exercise/cardio`); creating a deep path materializes ancestors; renames cascade to descendants. Every stored Block references a Task Type. Planned Block creation may omit `task_type_id`: the backend uses a linked Task's type when available or atomically materializes `unspecified`. Planned Blocks may also include an optional 500-character Block Name and a separate optional `note`. See the [Task Type path decisions](docs/adr/0005-task-type-copied-then-independent.md), especially [path matching and canonicalization](docs/adr/0007-task-type-path-matching-and-canonicalization.md).
- **Battle Plan:** `/projects`, `/tasks`, and `/reminders` provide project organization, nested tasks, lifecycle actions, Ready to Plan state, and reminder delivery.
- **Recurring work:** `/recurring-templates` supports previews and the complete template lifecycle. Generated tasks retain their recurrence metadata and can enter Ready to Plan like ordinary tasks.
