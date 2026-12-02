# Assistant Habit, Time Goal and settings proposals

The Assistant can read Habits, Time Goals and app settings, and can propose ticking or unticking Habit days, changing a Time Goal, or changing a setting. Like Task Proposals (ADR 0019), nothing changes until the user confirms it in the app. We use a lighter proposal than ADR 0019's, which needs operation and submission identities and journaled recovery because one confirmed set can create Tasks and restart tracking. These changes are idempotent by construction: the proposal ID alone identifies the single possible execution.

## Decision

- **Reads.** `read_habits`, `read_time_goals` and `read_settings` are ordinary read tools in the bounded read rounds (ADR 0017). `read_habits` uses the Habits view's own read, which synchronizes recurring occurrences exactly as opening the Habits view does. It never changes a Habit outcome. `read_time_goals` derives progress from Actual Blocks (ADR 0017, Time Goals) and lists every goal's lifecycle and target history. `read_settings` returns the Reporting Time Zone and whatever device-local settings the sending device reported with the message.
- **Server-confirmed proposals.** Habit ticks, Time Goal changes and the Reporting Time Zone go through `assistant_domain_proposals`. Proposing validates against current state and saves an immutable review with the guarded state it was built from. Confirmation requires the originating response to have completed and the proposal to be pending and unexpired (15 minutes). It runs under exclusive writer admission: the claim starts one database transaction, and the existing domain services (Habit tick/untick per ADR 0015 and 0016, Time Goal create/target/replace/delete, the Reporting Time Zone setter) run on savepoints inside it. A later failure therefore rolls back every change in the set together with the claim. Any guarded state that changed since review makes the whole proposal `stale`, and the user asks again. Repeating a confirmation returns the saved receipt.
- **Device-applied proposals.** Focus Mode's keep-awake preference, Inactivity Prompts (check-ins), Daily Reminders and Planned Block Reminders are device-local (CONTEXT.md). The server validates and saves those proposals but never executes them. The client applies them to its own preferences when the user confirms, as with Tracking Proposals (ADR 0014), and other devices keep their own values. The server's confirm endpoint refuses them.
- **Negotiation.** Proposal tools are bound only for conversations that negotiated `domain_proposals_v1`, because older clients reject unknown stream events. Read tools are always available. A response still makes at most one proposal of any kind.

## Considered Options

- **Reuse ADR 0019's task proposal tables and recovery.** Rejected: its operation/submission identities, Undo and local recovery journal exist for Task-specific hazards (creates, tracking side effects). Habit ticks and goal edits are guarded against their reviewed state instead, so a retry can only reapply the same reviewed transition or be refused as stale.
- **Apply Habit ticks one by one without a shared transaction.** Rejected: the tick services commit internally, so a failure partway through a multi-day request would leave some days changed. Savepoints keep the set all-or-nothing without changing those services.
- **Store device settings on the server.** Rejected: CONTEXT.md defines them as device-local, and syncing them would change their meaning.

## Consequences

- Habit reads have the same side effect as viewing Habits: they materialize due occurrences.
- Confirmed outcomes are not yet fed back into later model context the way `task_outcomes_v1` is. The model learns about them only by reading again.
- Device settings can only be read when the client reports them. Web does not yet, so on web the Assistant says they are unknown.
