# Ambient Agent and Internal Agent

Android architecture · 2026-12-13.
See [Assistant](../assistant.md#ambient-and-internal-agents) and
[Quick Tracking](../quick-tracking.md#android-capture) for current behavior.

The page where you ask is the first choice for doing the work. Stay there when
it can handle the whole request. Otherwise take the user to the page that can.
If no single page can do it, open a new Internal Agent conversation.

## Entry points and ownership

The **Ambient Agent** serves the page's voice/text button and Quick Assistant. It uses
one continuous conversation across specialists. The **Internal Agent** is the
generalist in Assistant, with separate, resumable conversations. Dictating in
the Assistant composer stays in that conversation; the microphone alone does
not determine which agent receives a request.

Every page specialist is a full LLM agent using the same bounded runtime. A page
defines its instructions, screen context, allowed tools and navigation target.
The router and runtime use the same capability definitions. Tools may overlap;
the domain operation, validation and recovery path for each tool are shared.
Do not add per-page classifiers or rebuild domain logic in prompts.

| Entry point | Default work |
| --- | --- |
| Day | Plan the displayed or requested date, edit Blocks (including leaving out one imported meeting in Timebox), work with visible Tasks and Activity Tracking |
| Battle Plan | Manage Projects, Battle Plan Tasks, Subtasks, Ready to Plan and scheduling a selected Task |
| Habits | Inspect Habit days, tick and untick Habit outcomes |
| Trends | Compare periods, Task Types and time spent |
| Calendar (Chronicle) | Inspect historical dates, activities and patterns |
| Time Goals | Inspect progress and manage targets |
| Recurring | Manage Recurring Task Series and preview occurrences |
| Task Types | Find and manage Task Type Paths |
| Settings | Inspect and change supported settings on the appropriate device or server |
| Change History | Explain saved changes, reviewed receipts and failed or uncertain attempts without replaying them |
| Quick Assistant | Start, switch, stop or record one activity through the Tracking Agent |
| Assistant | Answer directly or plan across domains using shared tools, without calling specialists |

These are responsibilities, not grants of new write permissions. Enable a
specialist only when the client can supply its context, navigate to it and
present its results. Give Trends its own identity rather than inferring it
from Chronicle. Quick Assistant opens the tracking overlay, not a planner tab.
An explicit “Ask Timebox” from Quick Assistant goes straight to the Internal Agent.

## One request, one owner

1. At invocation, capture the originating page, displayed date, ordered visible
   IDs and labels, and selection. Preserve them even if the user moves. Use the
   accepted final transcript or submitted text, never partial speech. Anchor
   relative times at submission in the Reporting Time Zone. Keep existing voice
   privacy settings and transcript review checks upstream of agent execution.
2. Start the default specialist and one routing decision concurrently. Give the
   router the request, origin, supported destinations and their capabilities,
   plus only the references needed to interpret a follow-up. No raw audio,
   Supporting Notes, Task Descriptions or full conversation dump.
3. While waiting, allow private reasoning and genuinely side-effect-free reads.
   A read that synchronizes recurring occurrences must wait. Buffer output;
   do not publish text, create proposals, navigate, write memory or mutate data.
4. Pick one owner. On redirect, revoke the first attempt's authority before
   cancelling its stream. Start the destination agent and navigation together.
   Keep the original request ID and context; give the new attempt a distinct ID.
   Reject late events and tool calls from losing attempts even if cancellation fails.
5. Only the winning attempt may publish or submit an operation. Recheck ownership,
   account, client capabilities, target revision and execution policy at the write
   boundary. Use existing operation identities and receipts, not a fresh attempt
   ID, to recover from lost replies. Persist one user turn, not both attempts.

### Router contract

Use one constrained choice, initially SubQ Snap when configured. Offer `continue`,
each other available specialist, `internal`, and `clarify`. The router selects
an owner, not tool arguments, confirmation policy or a second navigation flag.

> Prefer the current specialist if it can handle the entire request. Otherwise
> choose one specialist that can. Use internal when the request requires more
> than one specialist or general reasoning. Choose clarify when the intended
> operation or destination is unclear. Never select just one part of a request.

Explicit navigation overrides page preference. “Open Habits” only navigates;
it does not require a second agent response. “Tick the second one” uses the
original ordered IDs, never a destination page's second row. If the target is
missing, stale or ambiguous, ask one focused question before acting.

Use a single specialist redirect at most. A specialist that cannot handle the
whole request may escalate to Internal before publishing or acting, never pass
work to another specialist. Internal uses tools directly. If the router is
unconfigured, unavailable, invalid or below the initial 0.8 confidence threshold,
let the current full agent assess scope under its existing tool restrictions.
It can answer, request clarification or hand off to Internal. Do not add a
second serial routing model. Routing confidence never authorizes a mutation.

## Conversation and navigation

- Maintain a separate Ambient transcript and Internal conversation selection
  per account. Page changes do not start new conversations. Quick Tracking
  receipts remain in Change History; reference them rather than copying them
  into Internal conversations.
- On escalation, create exactly one new Internal conversation per request.
  Transfer the request, originating snapshot and necessary references. Link to
  it from Ambient. Preserve the prior Internal conversation, including pending
  reviews, without closing it. Follow-ups there stay Internal.
- Share relevant recent entity IDs and verified outcomes, not wholesale
  transcripts. Use explicit targets first, then clear screen references, then
  recent conversation references. Ask when these conflict. Re-read live state
  before changes. A proposal is not evidence of a saved change. Preserve the
  [explicit-request rule for private text](../adr/0018-assistant-reads-notes-on-explicit-request.md).
- Back restores the original page, date, selection and scroll position where
  still valid. Never discard an edit or steal focus after the user has moved
  elsewhere. Offer **Open** instead. If the destination cannot display a required
  review, leave the change unapplied. Dismissing captions is not Stop.

## Execution and feedback

Use deterministic, independent autonomy preferences for Ambient and Internal.
Internal defaults to confirmation. Ambient defaults to immediate execution
only for explicitly supported, low-risk, reversible single actions. A global
“Always confirm changes” override wins. Neither preference bypasses mandatory
domain checks. Evaluate all effects, not just the name of the tool.

| Situation | Behaviour |
| --- | --- |
| Navigation | Navigate silently; no extra response if the destination is self-explanatory. |
| Question | Show a concise caption, or a relevant page and Assistant Card for richer results. |
| Unclear target | Stay in place and ask one question. A follow-up uses the pending request's context. |
| Eligible immediate action | Reflect the result on the page, show Transient Feedback with Undo and retain the receipt. |
| Confirmation required | Show the target, change and consequential effects. Require explicit confirmation on the review surface; no bare spoken “yes” in v1. |
| Unknown save outcome | Show that verification is pending. Reconcile by operation ID before retrying; never report success or failure prematurely. |

Start the immediate allowlist with live tracking starts, switches and stops
that have a safe journal inverse. Require confirmation for overwriting recorded
time, destructive or bulk changes, external effects, settings changes and any
action without reliable Undo. For mixed requests, review all proposed effects
before applying any part. Do not imply atomicity across independent operations.
Keep voice input user-initiated and feedback visual in v1. Defer spoken replies.

The intended extension to single Habit ticks, Task creation or completion and
conflict-free Planned Block moves **conflicts with the explicit confirmation
requirements of ADRs 0014, 0019, 0027, 0028 and 0029**. Keep those confirmations
until each operation has an approved policy change, a durable receipt and a
revision-checked inverse covering every side effect. For example, undoing Task
Completion does not restart linked tracking. Keep the existing Quick Tracking
journal and recovery protections from ADRs 0022 and 0030.

## Acceptance checks

Preserve the existing path for older clients. Exercise each page's scoped reads
and reject out-of-scope operations even when a shared tool supports them elsewhere.

- From Day, “Schedule the second task tomorrow at three” stays on Day and
  retains the original Task even if the list reorders.
- From Battle Plan, “Add a task to book a hotel” offers a Task review. It
  does not create a Task until confirmed or open an Internal conversation.
- “Open Trends” navigates without running a model. A follow-up about the
  displayed range uses Trends, not Calendar.
- From Day, “Tick Reading yesterday” navigates to Habits and presents one
  review. A late Day answer or proposal never appears. Back restores Day.
- From Quick Assistant, “Start tracking reading” produces one journal operation
  and one receipt. A lost reply or reconnect cannot duplicate it.
- A request requiring Trends, Time Goals and Day opens one new Internal
  conversation. The prior conversation and its reviews remain accessible.
- Stop during routing, a router timeout, an ambiguous target, a changed account
  and a stale confirmation cannot cause an unauthorized or duplicate write.

Measure time to useful feedback, redirects, incorrect routes, cancelled model
usage and duplicate or stale actions. Compare parallel and sequential routing
on the same synthetic requests before optimizing individual agents.
