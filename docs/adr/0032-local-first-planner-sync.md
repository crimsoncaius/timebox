# Save planner changes locally and synchronize across devices

Accepted direction, 2026-12-13. [Initiative #368](https://github.com/crimsoncaius/timebox/issues/368) owns the technical specification, performance budgets and rollout gates. [Android Battle Plan proof #369](https://github.com/crimsoncaius/timebox/issues/369) is the first implementation milestone. This decision does not enable new behavior.

## Decision

Speed is the primary goal. Once the correct account is admitted and a working set is synchronized, routine interactions in that scope must not wait for a network response. Android and web will implement one synchronization contract using platform-native storage. Each client will share one reactive store across screens, rather than build separate queues and caches per feature.

**Saving is local.** Before showing an edit as accepted, durably record the user's intent and everything needed to reconstruct it. If storage fails, retain the input, explain that it was not saved and do not send it. A new Battle Plan Task can be renamed before the server assigns its ID. The rename refers to the local identity and survives a restart with the creation.

**Confirmation is remote.** The server remains authoritative for validation, shared state and side effects. It commits each accepted operation, its deduplication receipt and replication marker together. A lost reply must not create a second Task. Retry transient failures using the same identity. Preserve rejected intent for correction or explicit discard, rather than silently rolling back or recreating a deleted record.

**Rendering follows the store.** Project unconfirmed actions over the latest confirmed state. Reconcile identity mappings, receipts and incoming changes transactionally. Neither a refresh nor a delayed acknowledgement may erase a later edit. Acknowledging one write does not prove the client has seen other writes.

## Replication boundary

Bootstrap a bounded scope with a consistent snapshot and matching checkpoint. A foreground notification prompts catch-up; it is not the record of changes. Repair missed notifications on reconnect, resume and periodic checks. Replace small changed scopes initially; use incremental records where measurements justify them. Rebuilding a snapshot must preserve outstanding operations. Change History is a user-facing record, not a replication log.

The server owns scope membership, including which Task Occurrences appear under [ADR 0001](0001-non-accumulating-recurring-occurrences.md). A Task can leave the active list without being deleted. Reevaluate time-sensitive views at Reporting Time Zone boundaries even without a change notification. Initial authentication, missing history and genuinely server-dependent work may require connectivity. Full offline feature parity is not the objective.

## Existing guarantees

- Partition by deployment and verified account. Stop old sessions and ignore late responses. Never open another user's data to improve startup time. Separate disposable caches from outstanding intent. Resolve protected same-account recovery versus mandatory erasure with the [account initiative](https://github.com/crimsoncaius/timebox/issues/343) before enabling durable writes across sign-out.
- Preserve [Ready to Plan coordination](0004-ready-to-plan-mutation-coordination.md), including manual retry and unschedulable pending additions. Keep the [Activity Tracking journal](0030-quick-tracking-uses-the-journal-for-history-and-undo.md) as the sole owner of its commands. Shared transport rules do not replace domain-specific conflict or Undo policies.
- [ADR 0031](0031-web-assistant-task-confirmation.md) permits a narrower web confirmation barrier because web holds no offline Task writes. That premise ends when durable Task writes ship. Before enabling them, reconcile overlapping writes before confirmation or Undo and block overlapping submissions until uncertain outcomes are resolved. Preserve [atomic Task confirmation](0019-assistant-task-confirmation-is-atomic-and-recoverable.md), [server-confirmed planning](0027-assistant-planning-proposals-use-server-confirmation.md) and [review guards](0029-assistant-task-coverage-and-undo.md).

## Trade-offs

Prefetching alone makes some reads faster but leaves edits network-bound. In-memory optimism can lose an accepted change on process death. Durable local writes instead require recovery, schema migration and conflict handling on both clients. Introduce them one operation at a time, with an explicit rollback path that stops new admissions without abandoning queued work. Prove create → rename under latency and restart before generalizing the engine.
