# Ambient Agent and Internal Agent

Android architecture · 2026-12-16.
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
2. Finish routing before starting a chat model. The backend can accept an
   optional Android score for the first decision. It starts the first SubQ
   Snap decision and one combined redirect call concurrently and applies the
   answers in order.
3. Give only the selected agent access to its scoped tools. A specialist may
   hand off the whole request to Internal on its first model call, before it
   publishes an answer or runs a tool. Preserve the original run and screen.
4. Check ownership, account, capabilities, revision and permissions before
   applying changes. Routing never authorizes a write.

### Router contract

For ordinary Ambient page requests, the backend uses SubQ Snap 1.3 by default.
Without `SUBQ_API_KEY`, it selects the originating specialist even if Android
sent a score. Quick Tracking and pending review commands have separate handling.
The diagram shows which results are used, not when the calls start.

```mermaid
flowchart TD
    A[Android sends message, screen and optional score] --> B{SubQ configured?}
    B -->|No| O[Origin specialist]
    B -->|Yes| G{Backend accepts local decision?}
    G -->|No| S{Snap 1. Stay or route?}
    G -->|Stay outside Day| O
    G -->|Route| D{Snap 2. Which destination?}
    S -->|Stay or uncertain| O
    S -->|Day date only| N[Navigate and finish]
    S -->|Route| D
    D -->|Uncertain| O
    D -->|Destination selected| T{Snap 2. Navigation enough, and which day?}
    T -->|Yes, no day or a supported relative day| N
    T -->|No, another date or uncertain| W[Selected specialist or Internal Agent]
```

#### Optional Android first decision

The experiment is off by default. A single-user debug build with
`-PambientLocalRouter=true` and separately installed model and tokenizer files
can run TS-Ettin 150M on device. Android scores nonblank messages of up to
256 printable ASCII characters on supported pages with no selection or date
range. It sends the raw score as `ts150_dense_v1` alongside the original
request. Missing files or inference errors leave the score out.

With `AMBIENT_LOCAL_ROUTER=true`, the backend checks for a finite score,
a supported specialist, no prior references, no selected IDs and no end date.
It requires calibrated confidence of at least about 95.34%. A rejected or
missing score falls through to Snap decision 1.

- **Route** makes only the combined redirect call. Only Snap chooses the
  destination, action and day.
- **Stay** selects the origin on other pages. On **Day**, even a confident
  stay goes to decision 1 so “show me tomorrow” can navigate without starting
  a chat model. The binary classifier cannot select a date.

See the [backend gate](../../backend/app/services/assistant_ambient.py)
for the exact threshold and the [routing experiments](../experiments/ambient-routing.md#android-opt-in)
for setup and evaluation.

#### Concurrent Snap calls

1. **Stay or route?** Supply the message, origin page and dates, and current
   scope, without prior references. Stay when the page can handle the whole
   request, including any necessary clarification. This ends routing. On Day,
   the same model call can select yesterday, today or tomorrow for navigation
   on Day itself.
2. **Where, and is navigation enough?** One request with bounded previous
   screen references asks three questions against the same state:
   - **Destination:** every other page and Internal. Exclude the originating
     page and Quick Tracking. Internal handles cross-domain or unclear work.
   - **Action:** navigate when opening or viewing a page satisfies the whole
     request, otherwise act.
   - **Day:** none, yesterday, today, tomorrow, or other for any other date,
     weekday or period.

   Navigation needs a confident navigate and either no day or a relative day
   on Day, Habits or Time Goals. It produces one navigation event and ends the
   turn. Dates are relative to the Reporting Time Zone. Any other day,
   question or change goes to the selected agent. “Tick the second one” still
   refers to the original screen order. Recheck identity before proposing any
   change.

Asking the destination, action and day together is deliberate. The action
answer is better calibrated when the same request lists the available pages,
and a separate day question stops a named date from competing with act or
being dropped from navigation. Folding the stay decision into the same request
made it less reliable, so it remains a separate call. See the
[routing benchmark](../../benchmarks/routing/README.md#recorded-runs).

Each Snap answer has a three-second timeout and a 0.8 confidence threshold.
On an unavailable service, or an invalid or uncertain stay or destination,
defer to the original specialist. No page navigation parser overrides a
decision or supplies a fallback. On an uncertain action or day, keep the chosen
agent so a request for work cannot silently become navigation. Quick Tracking
uses [separate local-first routing](../quick-tracking.md#quick-routing), an
explicit navigation shortcut, its own interpreter and verified redirects. Pending review commands retain their existing lifecycle handling.

On a stay or Day date result, cancel the redirect call before returning. Stop
also cancels in-flight calls. The optimistic redirect call can send bounded
prior references and can incur a charge even if its result is not used.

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
for supported reversible actions, including related Day edits saved together. A global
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

[ADR 0034](../adr/0034-day-ambient-actions.md) lets Day save eligible
Planned Block changes, Task sets and journal operations. A plan sequence
must validate as a whole and offer one Undo. A failed step leaves the plan
unchanged. Review imported changes, mixed requests and actions without a
reliable inverse before applying them. Keep separate approvals for independent
proposals. Habit ticks and settings changes still require confirmation.
Preserve Quick Tracking recovery and journal protections from ADRs 0022 and
0030. Keep voice input user-initiated and feedback visual in v1.

## Acceptance checks

Preserve the existing path for older clients. Exercise each page's scoped reads
and reject out-of-scope operations even when a shared tool supports them elsewhere.

- From Day, “Schedule the second task tomorrow at three” stays on Day and
  retains the original Task even if the list reorders.
- From Battle Plan, “Add a task to book a hotel” offers a Task review. It
  does not create a Task until confirmed or open an Internal conversation.
- “Open Trends” navigates without running a chat model. A follow-up about the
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
