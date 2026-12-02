# Assistant reads run concurrently and proposal claims are enforced structurally

Accepted 2026-12-02. Amends [ADR 0017](0017-assistant-bounded-read-loop.md) and supports [ADR 0014](0014-assistant-proposes-tracking-client-applies.md) and [ADR 0019](0019-assistant-task-confirmation-is-atomic-and-recoverable.md).

## Concurrent reads within a round

ADR 0017 executed the calls of an admitted read round sequentially "until measured tool latency justifies" concurrency. Rounds with several independent reads now run them concurrently, up to `ASSISTANT_READ_CONCURRENCY` (default four). Each read already opens its own database session in a worker thread, so a pooled database serves them on separate connections. SQLite runs them one at a time: the in-memory test database shares one connection, and file databases serialize the Assistant's query-evidence writes.

Everything else in ADR 0017 holds. Results return to the model in request order with their original call IDs, and the server releases read data events (`snapshot_read`, `read_error`) in the same order regardless of completion order. Progress events (`tool_started`/`tool_completed`) may interleave. A failed read is still its own error result; cancellation and the response deadline still stop the whole round. Rejected batches still execute nothing.

## Structural proposal enforcement

The prompt required the model to call `propose_tracking` or `propose_task_changes` before inviting confirmation, but a tool-free reply always completed, so the model could promise a proposal that never existed (issue #299). A tool-free answer written while this response has no valid proposal is now checked for proposal wording: invitations to confirm, first-person claims of having proposed or prepared a change, proposal-shaped JSON, or a proposal tool name. Promises such as "I'll propose it" are ignored when the reply asks a question, so clarifications stay ordinary answers.

A violation discards that answer (retracted with `answer_reset` when it already streamed) and makes **one corrective model call** that offers only the available proposal tools, forcing the matching tool when the reply contained its arguments or name. If no proposal tool is available (the proposal was already attempted and failed), the corrective call is tool-free and must answer without claiming a proposal. A second violation fails the attempt with an explicit message; it is never completed silently. Proposals still require user confirmation, and server validation of proposal arguments is unchanged.

The correction is outside ADR 0017's seven-call count, so a response attempt makes at most eight model calls. Automatic retries of a single model call (below) are not additional calls.

## Model fallback and retries

The chat model and an ordered fallback list are settings (`ASSISTANT_CHAT_MODEL`, `ASSISTANT_CHAT_FALLBACK_MODELS`). A model request that fails with a timeout, connection error, 429 or 5xx before producing any output is retried (`ASSISTANT_MODEL_RETRIES`, default one) and then handed to the next model; an unavailable model (404) is handed on directly. A request that has produced output is never retried, so streamed text is never duplicated. Authentication, credit and validation failures are not retried. The 120-second response deadline is unchanged.

## Consequences

Read rounds on Postgres finish in roughly the slowest read's time rather than their sum. Worst-case model calls rise by one, only for a reply that violated the proposal rule. Heuristic detection can misfire on unusual wording; the cost of a false positive is one corrective call, and a repeated false positive fails the attempt rather than misleading the user.
