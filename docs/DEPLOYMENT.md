# Deployment

Railway schema deployment reviewed 2026-12-26.

Timebox deploys directly from GitHub through the Vercel and Railway Git integrations. GitHub Actions are not part of the deployment path.

## Release flow

The production branch is `master`.

1. A push or merge to `master` triggers the Vercel frontend deployment and the Railway API deployment independently.
2. Vercel builds the `frontend/` Vite application and publishes the production site at [timebox-umber.vercel.app](https://timebox-umber.vercel.app).
3. Railway builds the `backend/` FastAPI service and publishes the API at [api-production-db7f.up.railway.app](https://api-production-db7f.up.railway.app).
4. A separate private Railway job applies Alembic changes. The API waits for its expected revision, then checks account isolation before accepting traffic.

Other branches and pull requests receive Vercel preview deployments. Railway production follows its configured `master` trigger branch.

## Provider configuration

### Vercel

- Project: `timebox`
- Root directory: `frontend`
- Framework: Vite
- Build command: `npm run build`
- `VITE_API_BASE_URL` is configured for production, preview, and development and points to the Railway API.
- `frontend/vercel.json` rewrites client-side routes to `/index.html`.

### Railway

- Project: `timebox`
- Environment: `production`
- Service: `api`
- Build from the repository root with the [Dockerfile](../Dockerfile).
- Start the combined API and MCP host with `sh -c 'exec uvicorn scripts.host_accounts:create_host --factory --host 0.0.0.0 --port ${PORT:?} --no-access-log'`.
- Workers: the start command runs Uvicorn's default single worker. Multiple workers (`--workers N`) or replicas are supported against PostgreSQL (ADR 0023): Assistant runs are leased in the database, so Stop and New conversation work on any worker. Each worker also runs its own Google Calendar poller and diagnostic retention loop. Calendar refreshes serialize under exclusive writer admission, and retention deletes are idempotent, but N workers make N Google Calendar reads every five minutes.
- Health check: `/ready` with a 300-second timeout

The API service requires the production `DATABASE_URL`, `APP_TIMEZONE`, and CORS configuration in Railway variables. Never copy resolved database credentials into documentation, source control, logs, or shell history. Production schema changes must use Alembic; `AUTO_CREATE_TABLES=1` is only for disposable local SQLite environments.

### Automatic account schema upgrades

Railway watches `/backend/alembic/**`, `/backend/alembic.ini` and `/backend/app/release_schema.py` on `master` for the `timebox-migrations` service. It uses the same root Dockerfile, runs `python -m app.release_schema upgrade` once and exits. Keep its restart policy at `NEVER`, with no public domain, health check or PR deployments.

The services use separate private `DATABASE_URL` values for the same converted account database. The API logs in as `planner`. Only the migration job logs in as `timebox_migrator`. Don't use the Postgres service's default database URL or put privileged credentials on the API. The migration role owns the account application's tables and associated sequences and can create objects in the public schema. It has no role memberships, superuser rights or row security bypass. Treat changes to the migration image and its source branch as privileged.

The [job](../backend/app/release_schema.py) serializes transactional upgrades and checks the resulting revision before committing. A repeated deployment at the same revision is safe. The [API host](../backend/scripts/host_accounts.py) waits up to four minutes for the matching schema. Its normal role and isolation checks still apply. Use backward-compatible migrations because the previous release can still be serving requests during the upgrade.

For new tables, include the required ownership rules, explicit grants and account policies in the migration. Cross-account backfills, extensions, sync functions and nontransactional changes may need a separate administrative procedure. Use an administrator for full backups. Provision the owner and runtime roles before restoring a dump with ownership and grants.

Verify the job log says `Account schema verified` for the intended revision, then check the matching API deployment and [production readiness](https://api-production-db7f.up.railway.app/ready). A healthy older deployment alone does not verify the new release.

## CORS configuration

Decision for #280 (2026-09-23): keep production permissive for now by explicitly
setting `CORS_ORIGINS=*` on the Railway `api` service. This is a deployment choice,
not a change to the application's localhost defaults.

| Configuration | Allowed origins |
| --- | --- |
| `CORS_ORIGINS` omitted from environment and dotenv files | Existing localhost defaults on port 5174 |
| Explicit `*` | Every origin |
| Comma-separated origins | Those exact origins, after trimming whitespace |
| Empty, whitespace, or comma-only value | None through this list; the server still starts |

`CORS_ORIGIN_REGEX` independently allows matching origins, even when the list is
empty. To deny all cross-origin access, leave both settings explicitly empty.
Credentials, methods, headers, and optional API-key authentication retain their
existing behavior. CORS controls browser access to responses; it is not authentication.

Before rolling out the empty-value change, any deployment relying on an empty list
to allow all origins must explicitly set `*` or configure its intended origins.
Restart or redeploy the API after changing settings. Railway variable changes
normally trigger this automatically.

## Phoenix observability

The production [Phoenix dashboard](https://phoenix-production-6691.up.railway.app)
runs as `phoenix` in the existing Railway `timebox` production environment in
Singapore. It uses `arizephoenix/phoenix:version-20.14.0`, one replica, and a
separate private `phoenix-postgres` service (`postgres:17.6`) with a persistent
volume at `/var/lib/postgresql/data`. Phoenix connects using the Railway reference
`PHOENIX_SQL_DATABASE_URL=${{phoenix-postgres.DATABASE_URL}}`.

Authentication is enabled, with secure cookies and the HTTPS dashboard origin
configured as trusted. Sign in as `admin@localhost`; retrieve the initial password
from the `phoenix` service's `PHOENIX_DEFAULT_ADMIN_INITIAL_PASSWORD` Railway
variable. This variable only initializes the account; later password changes must
be made in Phoenix. Signing and database secrets remain in Railway variables.

The API exports asynchronously to
`ASSISTANT_TRACE_ENDPOINT=http://phoenix.railway.internal:6006/v1/traces` using
`ASSISTANT_TRACE_API_KEY`, a Phoenix system API key sent as Bearer authorization.
The `timebox-assistant` project keeps full messages and tool results for seven
days (`PHOENIX_DEFAULT_RETENTION_POLICY_DAYS=7`); expired data is removed by the
scheduled retention sweep. Keep one API worker for active Assistant response
coordination. Conversation capture is stored separately in the application database
without automatic expiry; it survives API restarts and Phoenix trace cleanup.
Apply Alembic revision `033_assistant_conversations` before starting the updated API.

To disable export during recovery, remove `ASSISTANT_TRACE_ENDPOINT` from the
API service and redeploy it. Preserve the Phoenix database and volume. To rotate
the ingestion key, create a replacement system key in Phoenix, update the API
variable and redeploy, verify a new trace, then revoke the old key. Restarting or
redeploying Phoenix preserves accounts, keys, and traces in PostgreSQL.

## Troubleshooting

- Check the deployment for the matching commit in the Vercel project and Railway `api` service.
- If the frontend loads but API requests fail, check Vercel `VITE_API_BASE_URL`, Railway CORS settings, and the API health endpoint together.
- If a client-side route returns 404 after refresh, verify that `frontend/vercel.json` was included in the Vercel deployment.
- For a revision mismatch, inspect the `timebox-migrations` deployment and its logs first. Correct the migration or its permissions, run the job again and redeploy the matching API if its wait expired. Keep row security enabled and never automatically downgrade a live database.
