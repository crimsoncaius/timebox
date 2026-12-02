# Assistant response attempts are leased in the database, so the API can run multiple workers

Accepted 2026-12-02. Until now the API had to run as one worker. Three things lived only in process memory: which response attempt was running in each Assistant Conversation, the asyncio task that Stop cancelled, and a cache of conversation context. A Stop request routed to a different worker couldn't find the run. The single-run-per-conversation rule only held inside one process. Startup recovery marked every running attempt interrupted, including runs other workers were still streaming. Separately, every Assistant write took the global exclusive writer-admission lock. That included each checkpoint of a streaming answer, so concurrent responses blocked each other and every other API request.

## Decision

**Ownership is a lease on the attempt row.** A server-started attempt records its owning worker (`owner`) and a `lease_expires_at`. The streaming worker renews the lease every 2 seconds. Saving a new message takes the conversation's scope lock (below), ends presumed-dead runs, and refuses with 409 while another live run exists. This is the one-active-response rule, now enforced on every worker.

**Stop is a database request.** Any worker records `stop_requested_at`. If the run is live on another worker, that is all it does. The owner sees the request at its next heartbeat, cancels generation and captures the attempt as `stopped`, exactly as a local Stop does. A closed conversation (New conversation, or the close endpoint on any worker) stops its run the same way. A worker whose lease was taken over also stops generating.

**Dead workers are fenced by time.** A run is presumed dead when its 45-second lease lapses, or when a stop request has gone unhonoured for 15 seconds. The lease exceeds the worst event-loop stall, a synchronous checkpoint waiting out the admission and transaction budgets. A dead run is ended (`interrupted`, or `stopped` if Stop was requested) with its captured partial output intact. Nothing resumes generation. This happens lazily, when the next message is sent, when a proposal is kept, or when a worker starts. The user's retry is an ordinary new message. Startup recovery ends only runs no live worker owns, and only those runs' unfinished proposals and Review later results. Running rows without a lease, from before this change or from direct storage use, are still ended at startup.

**Context is reloaded for every response.** Each new response attempt rebuilds its context from stored acknowledged exchanges, as ADR 0012 already allowed after a cache miss. So an acknowledgement or close handled by another worker is never missed. The per-process map now holds only the asyncio tasks of local runs and a disposable cache.

**Assistant bookkeeping takes scoped admission.** Writes that touch only Assistant rows hold *shared* writer admission plus an exclusive advisory lock per Assistant Conversation. These are attempt capture, acknowledgement, Stop, close, proposal creation, dismissal, keeping and status. Activity cutover still drains them. Different conversations no longer serialize, and ordinary API requests no longer wait for streaming checkpoints. Scope locks are always acquired before writer admission, and writer-admission holders never wait for a scope, so the two locks cannot deadlock. SQLite remains single-process and keeps its one process lock.

**Confirmation narrows ADR 0019's exclusive boundary without weakening it.** The conversation scope lock spans the durable claim and the domain commit. A duplicate submission or a status request therefore waits, and stays inconclusive, rather than fencing an in-flight submission. The claim itself needs only shared admission. Then:

- A set that touches saved Tasks (patches, Subtask changes, completion, reopen, Undo) escalates to exclusive writer admission for the guard rebuild, apply and commit. Its guards cover planned blocks, tracking and saved fields that ordinary writers change without lockable rows, so row locks can't replace exclusion. The existing PostgreSQL writer-race tests demonstrate this. If escalation times out after the claim, the submission is a conclusive `rolled_back` and a new submission may retry.
- A creation-only set guards only its referenced Project/Task Type rows and the Reporting Time Zone. It holds those rows `FOR SHARE` until commit instead of excluding all writers. Unrelated task-creation confirmations therefore commit concurrently with each other and with ordinary requests.

ADR 0019's guarantees are unchanged: one atomic transaction, comparison of the reviewed state at confirmation, durable claims and terminal outcomes.

## Consequences

- The API can run several Uvicorn workers or replicas against PostgreSQL. SQLite deployments must stay single-process.
- A Stop received by another worker takes effect within about one heartbeat instead of immediately. A dead worker's run blocks its conversation for at most 45 seconds, or 15 seconds after a Stop.
- Each live response writes one heartbeat every 2 seconds.
- Polling was chosen over PostgreSQL LISTEN/NOTIFY. It needs no long-lived listener connection per worker, behaves identically on SQLite tests, and its latency is acceptable for Stop.
- During a rolling deploy, a worker still on the previous version writes runs without leases. A newly started worker ends them, as single-worker startup always did.
