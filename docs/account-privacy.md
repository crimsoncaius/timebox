# Timebox account privacy — integration review

This notice describes the multi-user build, not a production rollout. **Backup retention has not been verified.** Do not enable invitations or publish a final retention promise until the operator checks below pass.

## What Timebox stores and who can see it

Google provides sign-in through Supabase Auth. Timebox matches the verified Google identity and Supabase user ID, not just the email address. A one-use invitation is valid for 30 days. The administrator can see invitation addresses and issue dates, and account IDs, email addresses, registration dates, last known sign-in times, provider and status. Administrator access does not include browsing or exporting anyone else's planner. Only an administrator who signed in within the past 15 minutes can manage access. The sole administrator cannot be suspended or deleted through the app.

The intended deployment uses Vercel for the web client and Railway for the API and PostgreSQL. The planner contains your Tasks, Blocks, notes, history, synced preferences and Assistant conversations. Google Calendar is a separate opt-in connection. A connected assistant client can read planner data, and can change it only with write permission. Using the built-in Assistant sends the context needed to answer your request to the configured model service; depending on deployment this can include OpenAI or OpenRouter and its selected model provider. Review the configured model routes and optional tracing destinations before enabling them. Data already sent to another provider is subject to that provider's retention policy.

On Android 13 and later, voice input uses cloud transcription with automatic on-device fallback where supported. Before the first upload, confirm voice input or cancel and type instead. With your approval, cloud transcription sends up to 30 seconds of audio per request through Timebox to Microsoft MAI-Transcribe 2.5 via OpenRouter. A separate personal hints switch can send task types, activity names and task or habit titles to the speech services. Personal hints start off. Consent and personal hints reset when the planner session changes or the app process restarts. Timebox does not save audio files. Submitted text follows normal planner and Assistant history rules.

## Your controls

- Sign out on one device to leave other devices signed in. Signing out everywhere blocks all existing interactive Timebox sessions, including their refreshed tokens. It does not sign you out of Google or disconnect separate Calendar or assistant grants. Revoke those individually.
- A fresh Google sign-in within 15 minutes is required for sensitive changes and export. Refreshing an access token does not restart that window. Export downloads versioned JSON containing its creation time, your planner records, conversation questions and answers, and synced settings. It omits credentials, operation tokens, security logs, device-local preferences and other planners. Store the download privately.
- Suspension stops planner access and disconnects integrations. Inactivity alone does not trigger deletion. A deletion request stops access immediately. Sign in again with the same Google identity and cancel **before 30 days have elapsed** to recover your records. Connections must be authorized again. After 30 days recovery is blocked and the next maintenance run purges the planner and Timebox account. Joining again requires a new invitation and starts an empty planner. This does not delete your Google account.
- Security events record the action, time and applicable internal account IDs, not email addresses, planner text or tokens. Only restricted operators can read them. Maintenance removes events at 90 days, including events for accounts already purged. Backups may retain older data until they expire.

## Operator checks before release

1. Confirm the actual processors, enabled telemetry, log retention, Google/Supabase identity cleanup and credential revocation procedures. Disable or redact request logging of authorization headers, bodies, OAuth query strings and invitation paths containing email addresses. The Timebox cutoff rejects prior sessions; it is not a deletion of the upstream Supabase identity.
2. Restrict the runtime role to `INSERT` on `account_security_events`. Keep maintenance credentials out of the web process. Schedule `python -m scripts.account_maintenance` hourly from `backend/` with a dedicated `TIMEBOX_MAINTENANCE_URL` and the same `TIMEBOX_ADMIN_ACCOUNT_ID` as the API. Monitor success and overdue records and alert on failure. This separate job requires `BYPASSRLS`, filters each planner delete by account ID, and removes expired diagnostics even for suspended accounts. Inactivity never triggers account deletion. See the [rollout checklist](account-rollout.md).
3. Inventory managed backups, point-in-time recovery, off-site exports and manual snapshots. Record verified maximum lifetimes, evidence date and an owner for each. Do not infer retention from a hosting plan. Keep a separately protected current record of account lifecycle changes and purge IDs covering every restorable snapshot. If the available reconciliation history is shorter than the backup lifetime, disallow restoring those older snapshots.
4. **Never serve a restored snapshot directly.** Restore in isolation with network access, workers and sign-in disabled. Compare account IDs and status against the independent current record, not the restored security log. Exclude purged IDs and their entire planners; reapply suspensions, pending deletion dates and current revocation cutoffs. Discard old invitations, Calendar credentials and assistant authorizations. Invalidate restored sessions, run maintenance and verify that purged IDs have zero rows in every owned table. Fail closed if the current record is missing or incomplete. Rehearse this with synthetic data and retain redacted proof before approving a restore.

## Monitoring the hourly job

Run `python -m scripts.account_maintenance --check` independently of the hourly purge, using the same protected job environment. Do not give the database URL to a third-party monitor. Report only the exit status and alert on any nonzero exit or a missing check. The check opens a read-only transaction. It fails without a committed `maintenance_complete` security event within the last 90 minutes, on a future timestamp, or if deletions, diagnostics, invitations, MCP requests/grants or security events are overdue by 90 minutes. Run maintenance after a restore before trusting a restored heartbeat. Existing maintenance roles need the updated column grant for `account_security_events.action`; the API remains insert-only on that table.

The December 13 disposable PostgreSQL 18 restore rehearsal checked missing, fresh and stale heartbeats, overdue deletions and invitations, CLI failure and success, and repeat cleanup. The check left the expired invitation in place for the next purge. No live scheduler or alert was configured.

In a separate December 13 rehearsal, two temporary macOS `launchd` jobs ran cleanup and `--check` independently against disposable PostgreSQL 18 at accelerated intervals. The monitor signaled failure before cleanup, succeeded after cleanup and signaled failure again after the heartbeat was aged two hours. Two cleanups committed and removed an expired invitation. Both jobs were unloaded. This tested exit signals, not delivery of an operator notification. The production database was still at `049_change_history` with no `pg_cron` extension available or public TCP proxy. Keep the database private; do not run the job against the legacy schema.

## Reproducible checks

For a new maintenance login, provision `timebox_maintenance` separately on the converted cluster with `LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT BYPASSRLS`, no memberships, and no schema creation privileges. Restrict network and database access to that job and database. From `backend/`, run `.venv/bin/python -m scripts.account_maintenance --print-grants` without credentials. Review the emitted SQL before a migration operator applies it **only on the converted database**. The account column update privilege is for row locking. This role can delete planner rows across accounts; never share it with the API. Do not substitute an administrator login if the host cannot isolate these privileges.

On December 13, 2026, `DATABASE_URL=sqlite:///:memory: .venv/bin/python -m scripts.check_account_restore` restored a synthetic PostgreSQL 18 account snapshot and ran the purge twice under that separate non-superuser role. It also verified the role could not read project names, provider subjects or Calendar credentials, update account status or truncate tasks. This test does not establish a live monitoring or backup policy.

From `backend/`, with the development dependencies and Docker available:

```sh
DATABASE_URL=sqlite:///:memory: TIMEBOX_TEST_ACCOUNT_POSTGRES=1 \
  .venv/bin/python -m pytest -q tests/test_account_controls.py tests/test_accounts.py \
  tests/test_supabase_auth.py tests/test_dev_accounts.py
```

Integration run, December 12, 2026: 82 passed, two SQLite-inapplicable row-lock tests skipped. The opt-in test migrated a disposable PostgreSQL database, used the restricted runtime role and synthetic identities, checked both sides of the recovery deadline, protected the administrator, denied stale and assistant access, stopped running attempts, isolated exports, removed expired events and verified a fresh empty planner after re-invitation. A separate disposable PostgreSQL run of `test_accounts.py` and `test_supabase_auth.py` passed 69 tests including both concurrent redemption cases. No production records, provider credentials or backup settings were inspected.
