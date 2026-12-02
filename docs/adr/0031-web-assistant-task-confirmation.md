# Web confirms Assistant proposals with the same paths as Android

Accepted on 2026-12-02. Extends [ADR 0014](0014-assistant-proposes-tracking-client-applies.md) and [ADR 0019](0019-assistant-task-confirmation-is-atomic-and-recoverable.md) to the web client. Both previously assumed Android was the only confirming client.

Web confirms Tracking Proposals through its existing activity journal, the same path as manual web tracking, rather than through a new server tracking command. Web's journal already provides offline queueing, operation acknowledgement and the switch Undo. Proposal confirmation adds no new write path; it adds only a backdated Start (behind `start_history_ready`) and an Undo notification.

Web confirms Task Proposals through the existing atomic `/task-proposals/*` and `/task-operations/*` endpoints. As on Android, operation and submission identities are distinct. The submission pointer is written to `localStorage` before any mutation request. An inconclusive reply is resolved by status queries, and Retry reuses the same submission identity only after the server reports `not_seen`.

Web does not reproduce Android's local writer barrier, which blocks every overlapping local change until an outcome is known. Instead it requires the activity journal to be synced before confirming a change that stops tracking. The server's guard comparison still rejects a review whose relevant state changed (stale). The narrower barrier is accepted because web holds no offline Task writes. Pointers survive a reload, but the conversation view does not yet replay them; recovery after a reload is through status checks and the Assistant's server-side outcome context.
