# The Assistant proposes changes to recorded time, one per kind per response

Accepted 2026-12-02. Extends [ADR 0014](0014-assistant-proposes-tracking-client-applies.md) and amends the proposal bounds of [ADR 0017](0017-assistant-bounded-read-loop.md).

## Tracking Proposal schema 2

A Tracking Proposal could only start, switch or stop live tracking. Schema 2 adds, all still proposed by the server and applied by the client through the ordinary activity journal after confirmation:

- linking a Battle Plan Task, or adopting a Planned Block (a linked planned/actual pair), when tracking;
- backfilling a closed past interval (start and end), optionally linked or adopting a Planned Block, with an optional dictated Supporting Note;
- editing a recorded Actual Block's times, Task Type, Block Name, Task link or Supporting Note (replace, append or clear); splitting it at an instant; or deleting it.

Schema 2 is negotiated with the `tracking_proposal_v2` conversation capability. Conversations without it keep the schema 1 tool and payload unchanged, so older clients (including web until it adopts schema 2) keep working; the route refuses a schema 2 payload in such a conversation. Each schema 2 proposal records what it observed (the target Actual Block, the adopted Planned Block); the client applies it only while its local journal still matches and rechecks overlap and future times, so a delayed confirmation cannot act on changed records. Edits use the existing range corrections: a split shortens the block before adding its second part, so neither step overlaps recorded time. Splits are therefore two journal operations, not one; a failure between them is reported and leaves a valid, shorter block.

Proposals carry Supporting Note text only when the user dictated it. The model never reads a note to write one: append is resolved by the client from its local record, consistent with ADR 0018.

Review later executes only live track and stop, now carrying the Task and Planned Block links. Changes to recorded time always require confirmation; in Review later they are reported as not recorded.

Clearing a Task link from a recorded Actual Block is not offered: the journal's correction command cannot express it from Android today.

## One proposal of each kind per response

A response may now carry one Tracking Proposal and one task change proposal, each shown as its own card and confirmed independently (`MAX_PROPOSALS = 2`, `MAX_PROPOSALS_PER_KIND = 1`). Previously a combined request ("I finished the report at 3 — log it and mark it done") needed two turns.

Proposals may be requested together in one batch (one per kind, no reads) or in successive model calls; reads end at the first proposal, and every proposal attempt, valid or not, uses its kind's allowance. The model-call bound becomes `MAX_READ_ROUNDS + MAX_PROPOSALS + 1` (eight). Two proposals of the same kind in one response remain rejected, preserving ADR 0017's bounded recovery.

## Considered options

- Folding edits into `propose_tracking`: rejected; one flat argument model for live, backfill and edit actions was harder for the flash model to fill correctly than a separate `propose_actual_block_change` tool. Both count as the tracking kind.
- A new server write path for edits: rejected for the same reasons as ADR 0014 (offline confirmation, journal reconciliation, one write path).
- Raising the limit to two proposals of any kind: rejected; two Tracking Proposals in one response would compete over the same journal state.
