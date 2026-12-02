# Android Assistant

Android streams a conversation from the existing FastAPI backend. Conversations
and response attempts are captured in the application's database without
automatic expiry. There is no conversation-history interface yet.
The LangGraph graph allows up to five read rounds, then at most one proposal
(`propose_tracking` or `propose_task_changes`), then a tool-free answer (ADR 0017).
Independent reads in one round run concurrently (`ASSISTANT_READ_CONCURRENCY`,
one at a time on SQLite); results keep request order (ADR 0023). No reads can
follow a proposal; tool validation failures also consume their allowance. Each
call is checked against the remaining tools on the server.

LangChain's OpenRouter adapter uses `ASSISTANT_CHAT_MODEL` (default
`z-ai/glm-5.3-flash`), then the comma-separated `ASSISTANT_CHAT_FALLBACK_MODELS`
in order. A request that fails with a timeout, connection error, 429 or 5xx
before producing any output is retried `ASSISTANT_MODEL_RETRIES` times (default
one, short backoff honouring `Retry-After`) and then handed to the next model; a
404 hands on directly. Once a request has produced output it is never retried, so
streamed text is not duplicated. Authentication, credit and validation errors are
not retried. Model spans record the model actually used and the attempt count.
The stored attempt records the configured primary model. A response has a
120-second deadline.

Proposal wording is enforced structurally (issue #299, ADR 0023). A tool-free
answer written while the response has no valid proposal is checked for
invitations to confirm, claims of having proposed or prepared a change,
proposal-shaped JSON or a proposal tool name. A violation discards that answer
and makes one corrective call offering only the proposal tools (forcing the
matching one when the reply contained its arguments); if no proposal tool remains
it must answer without the claim. A second violation fails the attempt with "The
Assistant described a proposal but did not create one" instead of completing.
At most eight model calls are made per attempt. Only the latest 20 explicitly acknowledged completed exchanges enter later context.
Android acknowledges the previous completed response before sending the next
message. A lost acknowledgement can be repeated without regenerating an answer.

## Quick Tracking failure recovery

Android retains each failed command (or a capture failure with no transcript),
its readable reason, original time reference, request identities and retry history.
Assistant Review shows these under **Needs attention** on Android and web;
dismissed and resolved attempts remain in **History**. Only the originating
installation on its original server can retry. Retry reconciles local operations
and server receipts, then previews the interpreted activity and original time.
Confirmation rechecks activity state. Commands older than fifteen minutes or
from an earlier Reporting Day require correction in Day. Nothing executes merely
because the connection returns. See [ADR 0022](adr/0022-quick-tracking-failure-recovery.md).

`quick_tracking_failures` stores shared product history without expiry.
`quick_tracking_diagnostics` stores technical events keyed by attempt and request
IDs: exception class, stack frames without messages or locals, HTTP/speech error
codes, app version and Android version. It contains no audio, credentials or
unrelated activity. Diagnostic events expire after 30 days; an hourly backend
cleanup and ingestion cleanup remove expired events, including delayed uploads.
The phone also removes expired queued diagnostics. Original command text and
readable reasons remain product history, separate from these technical details.

Android uploads through authenticated `/assistant/quick-failures` and
`/assistant/quick-failures/{id}/diagnostics`, using a durable queue and a
network-constrained WorkManager job. Upload failure never blocks recording.
`GET /assistant/quick-failures?history=false` lists attention entries; `history=true`
lists resolved/dismissed entries. `POST /assistant/quick-failures/{id}/dismiss`
is independent of client report revisions, so a delayed upload cannot undo it.
Backend interpretation failures are captured before any activity mutation.
This is Quick Tracking diagnostics, not general crash reporting.

Deploy migration `045_quick_failures` and the backend before updated clients.

## Plan cards and compatibility

Conversation creation accepts `capabilities: ["plan_card_v1"]` and echoes the
accepted capabilities. The mode belongs to the conversation. Clients without
card support get a server-rendered textual schedule; a new client talking to an
older server also stays in text mode. Roll out the compatible backend first.

The model selects no cards, one snapshot, or an ordered list of up to three
distinct snapshots using a bounded 512-byte JSON control line. The plural selector
is `{"presentation":"snapshots","snapshot_ids":["id1","id2"]}`; the existing
singular selector remains valid. Each read contributes at most one card, and the
model chooses which reads to display and their order. A Tracking Proposal may
precede these read cards. The backend validates and consumes the header before
emitting ordered `plan_card` events followed by answer text.

Streaming (issue #287) depends on the `answer_reset_v1` conversation capability.
With it, text from every model call streams as it is generated. If that call then
requests a tool, or its answer is rejected by proposal enforcement, the server
emits `answer_reset` (payload: only the run/sequence envelope). The client must
discard the answer text and Assistant Cards it has shown for this attempt;
Tracking and Task Proposals are never retracted, and proposals and cards that
follow a reset are valid in their usual order. The stored answer is reset the same
way. Without the capability, the server keeps the earlier behaviour: each
tool-capable call is held until its terminal confirms a tool-free answer, and only
the forced final call streams (unless a proposal attempt failed, when it is held
too). A rejected answer that already streamed to such a client fails the attempt.
Snapshot IDs,
read times, dates, time zones and rows come from the server. Reading a plan does
not force a card. Completed reads, including undisplayed reads, join temporary
response context only on acknowledgement; stopped and interrupted attempts never do.

For text-only answers the selector is optional: ordinary prose selects no cards.
A leading `{"presentation":"none"}` is still accepted and consumed. Selector
problems degrade instead of interrupting the response: control syntax never
reaches the answer, and the problem is recorded in the
`assistant.presentation_issues` span attribute.

- Malformed, truncated, duplicate-field or over-long selectors are withheld; the
  answer continues as text.
- Unknown, duplicate, choice or excess (more than three) snapshot IDs are dropped;
  valid IDs in the same selector are still shown. Extra fields are ignored.
- A selector glued to text without a newline, or followed by a literal `\n`, is
  accepted.
- A selector after answer text is withheld. Its cards are moved ahead of the text
  when nothing has been shown yet (a held call), or via `answer_reset` for
  `answer_reset_v1` clients; otherwise the cards are dropped.
- An answer that merely begins with `{` but is not a selector is plain text.
- When the user explicitly asks to show their plan, schedule, day or Tasks and the
  answer omits a valid selector, the single displayable read made in this
  response is shown. An explicit `{"presentation":"none"}` or several reads
  disable this recovery.

The study grader stays strict: selector problems and server-recovered cards earn
no credit (`selector_report` in `assistant_presentation.py`). Proposal completion still requires a successful
model terminal; acknowledgement, confirmation and mutation rules are unchanged.

Android uses the approved Conversation layout with a dated inline card, three
initial rows and expansion for longer plans. Retry appends an attempt. Idle time
and exchange count do not end a conversation. Malformed or out-of-order card events cannot become completed
context. Card-only answers require a valid selector and confirmed completion; an
empty answer with no card or proposal still fails.

The implementation handoff is in `docs/specs/assistant-redesign-handoff.md`.
Live card-only generations omitted the original mandatory trailing newline.
The user approved a narrow amendment: after a confirmed normal model completion,
a complete valid snapshot selector alone can produce the card without a newline.
The newline is still required before any answer text. No exception applies to
EOF, cancellation, truncation, malformed selectors or unauthorized references.
The eight-call smoke budget was exhausted during diagnosis; regression replay
checks cover the captured output pattern without additional provider calls.

`read_activity` replaces `read_today_plan`. Its arguments are `lane` (`planned`,
`actual`, `both`), `when` (one ISO date, `today` by default, or `yesterday`),
`group_by: blocks`, optional existing `task_type` subtree, and `include_text`.
Ranges are rejected for blocks. Task Type Paths match case-insensitively, as in
Tracking Proposals; unknown paths are rejected.

The tool resolves Today and date boundaries in the Reporting Time Zone at execution.
It reads stored rows only, never materializing Days or recurring work. Each block
has a server ID, lane, full start/end, whole-minute Block Duration, minutes inside
the date, Block Name, Task Type, linked Task ID/title, and linked Planned Block ID.
Cross-midnight Actual Blocks appear in full; running blocks end at the captured
read time. Future dates contain stored Planned Blocks only, with an explicit
recurring-work caveat and explanation when Actual Blocks were requested.

Schema version 2 snapshots retain the server-owned ID and read time. Version 1
historical plan snapshots remain supported. Until clients support Block Cards,
version 2 selections render a textual schedule even on plan-card-v1 clients.
Supporting Notes and Task Descriptions appear only with `include_text`, capped
at 2,000 characters per field per item. The prompt permits that flag only on an
explicit request (including follow-ups), treats text as untrusted data, and keeps
it out of card/textual-schedule rendering. Included text goes to the provider,
retained snapshots and Phoenix traces, as described in ADR 0018.

## Run

From the repository root, start local Phoenix:

```powershell
docker compose -f compose.assistant.yaml up -d
```

Configure `OPENROUTER_API_KEY` and optionally
`ASSISTANT_TRACE_ENDPOINT=http://127.0.0.1:12022/v1/traces` in the ignored backend
environment file (`backend/.env`, also loaded by the repository launcher). Start
the backend from `backend/`:

```powershell
cd backend
uv sync --extra dev --locked
uv run uvicorn app.main:app --host 127.0.0.1 --port 8001 --workers 1
```

Use the project's existing `DATABASE_URL` and Android API connection settings.
The implementation review instead uses port 12023 and an isolated SQLite database
under `artifacts/assistant/`; its debug APK points to `http://10.0.2.2:12023/`.
Provider credentials belong only on the backend. Android's optional Timebox API
key is a separate existing setting.

Run `uv run alembic upgrade head` before starting the updated backend; revision
`033_assistant_conversations` adds `assistant_conversations` and `assistant_attempts`.
This implementation still requires **one API worker** for active-run coordination.
Restarting the backend retains captured conversations and marks unfinished runs
interrupted. Restarting the Android process begins with a fresh view and context.
New conversation cancels the old run and closes its conversation without deleting
the captured record (the existing DELETE endpoint now means close).

Each attempt stores the submitted message, model, timestamps, accumulated answer,
read snapshots, ordered displayed cards, completion status, safe error message and receipt
acknowledgement. Messages are saved before generation; response text and plan
events are checkpointed as they stream, including partial and stopped attempts.
If saving the message fails, generation does not start. A response-save failure
is reported in the stream, keeping any visible answer and excluding it from later
context. Messages that never reach the server cannot be captured. A process crash
can lose output since the most recent successful checkpoint.

There are 4,000 characters per input and one active response per conversation.
Only the most recent 20 acknowledged completed exchanges enter later context.
Their read data is capped at 64 KiB of serialized JSON: whole snapshots drop
out oldest-first, along with their replayed calls and card selectors. Even a
single oversized read is excluded from later context. Stored reads and cards
are never deleted by this pruning and remain available for rendering. The
legacy `displayed_plan` JSON column stores a dictionary for one card and an
ordered list for multiple cards; no database migration is required. Response
call/card counts, context bounds and the 120-second deadline are centralized
in `backend/app/services/assistant_limits.py`. Idle context can be evicted from the bounded RAM cache
and reloaded from the database. There is no cross-conversation memory or summary.
Stop closes the upstream stream where supported; provider billing cancellation
is not guaranteed. Retry is always explicit.

## Local traces

Production uses the authenticated [Railway Phoenix dashboard](https://phoenix-production-6691.up.railway.app).
The backend exports over Railway private networking with `ASSISTANT_TRACE_ENDPOINT`
and `ASSISTANT_TRACE_API_KEY`. The latter is optional locally and is scrubbed from
exported content along with backend and provider keys. See
[deployment instructions](DEPLOYMENT.md#phoenix-observability) for access, retention,
key rotation, and disabling production export. Local traces are not migrated.

Open [Phoenix](http://127.0.0.1:12022) and choose `timebox-assistant`.
Root, graph, model and tool spans share a trace ID. SSE's `started` event includes
that ID. Full message and tool content is captured; the exporter scrubs backend
and provider keys. Model spans include reported token usage. An interrupted
call without reported usage has no usage count, rather than a fabricated zero.
Export is asynchronous with a bounded queue; an unavailable collector does not
block a response. Omitting the trace endpoint disables tracing.

Phoenix persists SQLite in the Compose `traces` volume. Its default retention
policy is seven days; cleanup follows Phoenix's scheduled retention sweep.
New conversation does not remove traces or captured conversations. Clearing traces
does not delete the conversation records in the application database. To clear the Assistant
project's traces, run from `backend/`:

```powershell
uv run python scripts/assistant_traces.py --clear
```

Stopping Compose preserves traces. The UI and collector bind to loopback only.
See [Phoenix retention documentation](https://arize.com/docs/phoenix/settings/data-retention).

## Verification

### Saved Task reads (task-access slice 1)

The current backend exposes `read_tasks` and `read_task_choices` in the same
three-read model budget as activity reads. Task reads use schema 4; schemas 1–3
and retained conversations remain intact. Query manifests retain fixed membership
and order, with 20-row pages and 15-minute opaque continuations. Their maximum
1,000 saved identities and all partial/unavailable results are explicit. Reads
never synchronize recurrence, purge Trash, or change domain records.

Before each response, `task_refresh_v1` supplies bounded current evidence for
known Tasks, including related labels, Subtasks and saved planned dates. It
uses no provider call, fetches no descriptions, and leaves historical snapshots
unchanged. Attempts retain the exact injected messages, refresh evidence and
read-error markers. Historical reads and current evidence share 64 KiB; current
tool results separately share 64 KiB. Individual task reads are bounded to 32 KiB,
refresh to 40 identities/24 KiB, and database reads to five seconds.

`task_card` uses the normal SSE run/sequence envelope and a separate public
allowlist. Descriptions, source arguments and projection hashes never reach its
payload. Choice snapshots are replayable data, not cards. The subsequent slices
add task execution and Android presentation/recovery; task confirmation is not
enabled by this read slice. Do not release the partial batch as a matched pair.

```powershell
cd backend
uv run python -m pytest
```

Android unit tests cover interrupted streams, Stop/Retry, reset isolation and
completed response acknowledgement. Run with `scripts/android-gradle.ps1
:app:testDebugUnitTest` from the root. Follow `docs/agents/android-emulators.md`
before device work. A live model check requires the backend provider credential
and sends message/tool content to OpenRouter.

### Verified on 2026-09-19

- Backend: 335 tests passed, six skipped. Android: the 304-test unit suite passed,
  followed by five focused Assistant tests after adding the acknowledgement-loss case.
- A real GLM 5.3 Flash request streamed a tool call and a grounded answer from an
  isolated known plan. Android retained the response across tab navigation, and
  a follow-up correctly identified the block's 60-minute duration.
- Real invalid-key authentication and cancellation after partial text were checked.
  Credit/rate errors, tool failures, timeout, missing terminal output, limits and
  expiry were checked deterministically; credits were not deliberately exhausted.
- Phoenix contained correlated root/model/tool spans, full messages, empty tool
  arguments and filtered results, reported usage on completed calls and unknown
  usage on cancellation. Credential and excluded-field sentinels were absent.
  Its stored default retention rule was seven days; explicit clearing removed
  the test traces. Resetting a conversation preserved historical traces.
- The Android debug review uses the isolated review API and seeded data, not the
  main Timebox database. Phoenix and the review API must stay running for review.

### Durable capture verified on 2026-09-25

- 54 focused backend tests passed, covering durable records, database reopen,
  startup recovery, rolling context and snapshot eviction, historical cards,
  partial/cancelled attempts, duplicate runs and storage failures. The new
  migration was tested against a file-backed SQLite database.
- The full backend suite had 471 passes and six skips. Two recurrence tests failed
  because their fixed 01:00 UTC Actual Block start was still in the future; both
  failures reproduced on the unchanged `df4c0ec1` baseline.
- All 327 Android unit tests passed, including fresh-process state and visible
  answer retention after a save failure. Instrumentation compilation was blocked
  by unrelated unresolved trash-undo references in `BattlePlanScreenTest`.
- A real Android request through the updated backend displayed a plan card and
  answer. The database retained both before acknowledgement; New conversation
  reset the screen, closed the conversation and preserved the completed attempt.
- The isolated review API is `http://127.0.0.1:12063/`, with database
  `artifacts/assistant-review/review-current.sqlite`. The review APK points to
  `http://10.0.2.2:12063/`. No production database was changed.

### DSPy presentation policy

DSPy 3.4.0 remains a runtime dependency. The application and optimization share
`app/services/assistant_policy.py` and the native agent executor. DSPy stores and
executes the presentation predictor; the native graph still owns tools, streaming
and proposal handling. This wrapper adds no extra model request.

Set `ASSISTANT_POLICY_PATH` to an absolute path to a reviewed DSPy JSON state file.
Without it, the current built-in presentation instructions are used. Optimization
requires the optional `eval` extra, but inference does not. See the
[study guide](../backend/studies/presentation/README.md) for evaluation and
[historical reports](experiments/assistant-presentation-315/README.md).
