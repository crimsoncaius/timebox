# Confirm Assistant Planning Proposals on the server

Day Planning, Google Calendar, Projects, and Task Types use the server-confirmed pattern of [ADR 0019](0019-assistant-task-confirmation-is-atomic-and-recoverable.md). A draft contains one immutable change with a server-generated review. Only a completed Assistant response makes it eligible. The server checks the reviewed state under exclusive writer admission, applies the domain operation, and saves the receipt in one transaction. Retries and status checks use the proposal ID. A changed review requires a new proposal and another confirmation.

- Planned Block confirmation reuses Day mutations so interval validation, Ready to Plan, Task Type copying, and linked activity are handled together.
- Google Calendar confirmation checks the upstream calendar before resolving a conflict. Refresh and reconciliation belong to the server holding the read-only Google connection. If a recheck changes the reviewed facts, the sync can succeed while the proposed edits are rejected as stale.
- Project Deletion and Task Type changes can affect many linked records. Confirmation uses the existing cascade, rename, merge, and reference-clearing behavior. [ADR 0013](0013-task-type-branch-merge.md) selects rename collisions as the manual merge entry point. An explicit request to merge two existing branches in the Assistant adds a conversational entry point with the same permanent impact disclosure and branch recheck.

Client-applied proposals would require multiple domain requests for some operations and leave ambiguous outcomes after a lost reply. Direct Activity Tracking retains its separate client-applied journal under [ADR 0014](0014-assistant-proposes-tracking-client-applies.md).
