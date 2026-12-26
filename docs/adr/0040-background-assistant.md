# 0040. Keep accepted Assistant commands independent of the response stream

Status — implemented in stages under [#330](https://github.com/crimsoncaius/timebox/issues/330).

## Decision

An authenticated server submission with `background_v1` opts into a durable command.
Its run ID (request ID for Quick Tracking) identifies the submission and links to the
ordinary attempt, any handoff, saved effect, question, review and Undo. Scope is the
deployment and the active planner account. A retry must match the original body,
conversation and protocol. The receipt freezes the acceptance instant, reporting zone,
Activity cursor, selected AI provider, screen and requested permissions.

Use the existing database and scoped writer admission. Commit the command before
replying or calling a provider. Serialize claims under the planner queue lock. Count unexpired running leases
across workers. Take the oldest runnable command, skipping blocked dependants.
Keep one attempt per submission and one response position in acceptance order.
Legacy streams retain the conversation exclusion rule of ADR 0023.
The API process owns a separate asynchronous task that can outlive an observer.
Each owner has a random token and a renewable 45-second database lease. Begin and
automatic saves check that token, expiry and Stop under a row lock in the write
transaction. Ordinary attempts retain the leases and tool limits of ADR 0023.
Conversations with detached activity stay available when starting a new chat.

On restart, check the attempt before authorizing more work. If a worker left a
committed result, expose it through the receipt. An incomplete attempt is interrupted
after its own lease expires. Only a command without an attempt may be reclaimed,
at most three times. Never retry a potentially committed write based on a broken
stream. A completed command's terminal frames can be replayed without model calls.
Delivery acknowledgement is separate from both the domain commit and the existing
conversation acknowledgement. Freeze eligible prior exchange IDs on acceptance.
A dependent command waits for the original prerequisite and receives only its
bound context. Explicit corrections may automatically amend one identified
unchanged task or block. The server checks the saved identity and version or
block snapshot. Ambiguity requires a question. A retry must never depend on
its own descendants.

## Confirmation and reversal

`GET /assistant/preferences` returns the account mode, allowed categories,
pause deadline and version. A versioned POST updates them. The first mobile
sync imports restrictive choices into an unconfigured account. Intersect
the categories granted at acceptance with the live policy under writer
admission. Neither a retry nor a more permissive client can promote a review.
The model proposes changes. Domain handlers own validation and execution.

Automatic writes require a complete reversible request affecting at most five
items. Keep before values and post-save guards private. Apply an eligible task
and local block pair in one transaction. Refuse the whole reversal on a
conflict. An explicitly selected subset is limited to independent task edits,
creations and unlinked blocks. Revalidate every selection at execution.
A plan with explicit remaining tasks requires review. Only submitted placements
are saved. Resolve remaining links to the unscheduled tasks without replaying
the instruction. Notification expiry does not delete the underlying records.

## Account notifications

The account-scoped notification record holds identity, read and dismissal times,
a state version and the current and previous run IDs. The reserved inbox row
allocates revisions under the account writer lock. The first snapshot imports
active jobs and valid pending questions and proposals. Completed pre-upgrade
history stays in Assistant. Subsequent snapshots project current command,
proposal and saved-effect state from their source records. The centre omits
dismissed items and completed items older than 30 days. No planner or history
rows are deleted.

Active clients fetch `GET /assistant/notifications` on entry and roughly every
2.3 seconds. Each snapshot replaces the signed-in session’s in-memory copy.
Ignore older revisions. Send `POST /assistant/notifications` with an action and
the displayed item IDs and versions. Bulk read and clear skip changed entries.
Other stale actions return 409. Reading does not resolve an action. A reply,
cancellation or retry requires a fresh run ID and moves the original entry to
that command in the acceptance transaction. Replies are bound to the referenced
question and its conversation. Existing domain handlers recheck Stop and Undo.
Review opens the existing proposal controls.

Set `TIMEBOX_NOTIFICATION_CENTRE=0` on the API instances to hide the bell and
disable notification actions independently of background execution. Keep the
schema installed. Re-enabling restores access to the account’s current state.

## Operations

Run Alembic through `060_notification_options` with the migration role before
deploying the API. Both legacy and account API lifespans start a recovery scan every
ten seconds. New submissions also wake a local consumer. No extra broker, worker
service or credentials are needed. Review hosts without a lifespan only wake on
submission. The active job has a 15-minute outer deadline. Individual model calls
and turn budgets can terminate earlier. A provider or reporting zone change interrupts
unstarted work. Use `TIMEBOX_BACKGROUND_ASSISTANT=0` on all API instances to
pause new submissions and claims. Existing work can finish. Re-enable to drain.
Set `TIMEBOX_ASSISTANT_CONCURRENCY` to a value from 1 to 3 on every worker
(default 3). Lowering it only affects future claims. The independent
`TIMEBOX_ASSISTANT_AUTOMATIC=1` switch enables expanded automatic writes on
`account_policy_v1` clients. It defaults off. Existing Day and Quick Tracking
paths still honor stricter settings. Keep the centre available for grouped
review. No change to MCP or connector grants is implied.

Do not downgrade over receipts. The migration refuses a nonempty table. Roll back
the clients first and keep the migrated schema until the queue has drained and
receipts have been archived under the normal data retention process.

Run `python -m scripts.check_assistant_commands` in the backend environment with
the same disposable Postgres setup as `scripts.check_account_cutover`. It races two
sessions, verifies account isolation for identical IDs, checks concurrent
claims, blocked work, duplicate grouped Undo, notification actions and suspension. `tests/test_assistant_notifications.py`
covers read state, pending imports, expiry, cancellation, replies and stale actions.
`tests/test_command_receipts.py` exercises detachment, fencing, replay, provider
changes and Stop. `tests/test_day_actions.py` checks grouped commits, partial plans, conflicts and rollback.

## Boundaries

Phone-dependent turns require the selected phone connection. A lost connection
can interrupt them. Retry from that phone after checking whether anything was
saved. Never substitute a server provider or transfer credentials. Quick Tracking
keeps its existing interpretation, local journal and confirmation boundaries.
Only the server portion can run while the client is absent. The encrypted mobile planner store or browser account partition retains device-only submissions until receipt reconciliation. A reconnect uses the original command identity and timestamp. Server-side admission rechecks the planner, provider, time zone and Activity cursor. Recovery strips unattended write grants. Any ambiguous or outdated request remains available for explicit review.

Account notification defaults and per-installation overrides apply independently to the centre, banners and system delivery. The inbox lock serializes reminder projections and catch-up across devices. Reminder entries carry an occurrence identity without an Assistant run. A client display report is distinct from transport handoff, reading and resolving. Task presentation shares the existing reminder claim with older clients.

[System delivery](../assistant-delivery.md) uses an independent, default-off
account API switch. A command owns one destination claim. The account-scoped
installation tracks each system copy and its provider ticket. Protecting the
ticket and login binding keeps callbacks from changing a later subscription.
Only opaque ownership digests cross planner boundaries. Client actions must
reopen the account and reuse versioned inbox operations. Push workers never claim command execution leases. Reminder delivery updates claim and display metadata only.
