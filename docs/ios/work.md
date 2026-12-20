# Agent work plan

[Migration decisions](README.md) · [Test scenarios](verification.md)

## Opening dispatch

Start three assignments in parallel. Reserve the fourth slot for review or the first unblocked implementation. Each agent works from the same reference revision in an isolated checkout. Keep the initial handoffs small enough to review in one sitting.

| Start | Give the agent | Collect before moving on |
| --- | --- | --- |
| P01 · Parity reviewer | [FEATURES.md](../../FEATURES.md), [Android variants](../../android/app/build.gradle.kts), [routes](../../android/app/src/main/java/com/timebox/android/ui/AppRoutes.kt) and [tests](../../android/app/src/test/) | An action-level ledger. Start with Task create, rename, loss of reply and account switch so P04 can use it. |
| P02 · Integrator | Empty `ios/`, local Xcode and T3 simulator inventory | A clean simulator build, one passing unit test and one launch test. Publish public module boundaries and the exact test command. |
| P03 · Platform agent | [Account deployment](../account-rollout.md), [phone connection](../assistant.md#use-a-chatgpt-plan-on-an-android-account) and [beta checks](verification.md#testflight-runbook) | A list of verified prerequisites, missing access, owners, and fallback choices. No external account changes or uploads. |

Then run **P04, P05 and P06** in parallel as prerequisites clear. Build P07 → P08 → P09 on those contracts. Use a free UI slot for P11 and a platform slot for P10 and P12. If signing or provider access is unavailable, continue the Dev journey and record what remains unverified. After P09, give one agent the planner, one Activity Tracking and one the Day UI against fixed fixtures. Integrate and recheck before splitting further.

## How the agents work together

The owner names below are roles. Reuse agents across roles as work finishes. Keep at most four active, including the integrator. A reviewer must be independent of the implementation being assessed.

| Role | Owns | Boundary |
| --- | --- | --- |
| Integrator | Xcode project, package manifest, app composition, routes, signing configuration, build scripts and integration branch | Only writer to shared project files. Publishes stable protocols and assigns one writer per shared module. |
| Data | API contracts, account partition, clock, planner, recording and recovery | Split by store after P09. Store owners review every new mutation. Keep migrations ordered through the integrator. |
| Feature | One feature folder, previews, local view state and its tests | Consume the agreed interfaces. Request a missing operation from its owner. Keep domain rules out of views. |
| Platform | Authentication adapters, device capabilities, Apple configuration and vendor feasibility | Keep provider credentials out of repositories, fixtures, logs and handoffs. Separate Dev from signed builds. |
| Reviewer | Fixture harness, cross-client scenarios, parity evidence, accessibility and regression checks | Reproduce from a clean build and inspect saved state. Return a failing case to the owner before accepting a fix. |

**Dispatch rule.** Each row below is an outcome. Give an agent one independently testable behavior at a time. Keep the parent ID, tests and prerequisites. Close the parent when its pieces work together. For the largest packages use this order.

| Package | First slice | Next slices in order |
| --- | --- | --- |
| P14 | Replay a Task edit over a newer snapshot | Project and Subtask dependencies → lifecycle and completion → Task Type paths → Day window → conflict and drain rehearsal |
| P15 | Start and stop through one durable journal | Switch and Undo → corrections → uncertain result after restart → concurrent remote writer |
| P19 | Place one block from Ready to Plan | Move and resize → atomic multi-block session → exact intervals → conflict rollback |
| P31 | Confirm a Task once despite a lost reply | Direct tracking → planning → other server proposals → local settings → overlapping writes and stale Undo |

- Once implementation is authorized, follow the [issue workflow](../agents/issue-tracker.md). Map IDs to GitHub issues, record blockers and assign a single owner. The IDs here are planning references. No issues have been published.
- Give each agent the accepted parent revision, allowed paths, test IDs, synthetic fixture and forbidden side effects. Independent work can proceed against a fixture. Integration requires passing against real dependencies.
- Avoid two writers to the same files, simulator or mutable account. Use distinct databases or serialize tests on a shared Dev server. Coordinate cross-client tests as one assignment. Review and integrate small changes on the working branch in dependency order. Follow [repo review rules](../../AGENTS.md) for publication and merges.
- If an API gap appears, capture a failing contract example. Assign a separate backwards-compatible server change and check affected Android, web, Assistant and MCP callers. Preserve old-client operation during rollout. Return the server test and contract to the iPhone owner.

## Work packages

**Needs** lists prerequisite outputs. A dash means ready now. **Checks** refer to the [verification matrix](verification.md#scenario-matrix). Builders write focused tests in every slice. The reviewer independently runs the indicated journeys at integration.

### Establish the reference and prove a complete journey

| ID | Owner | Needs | Deliverable and acceptance | Checks |
| --- | --- | --- | --- | --- |
| P01 | Reviewer | — | Map Android actions to build variants, services, offline limits, iPhone owner and expected outcomes. Include indirect actions, background entry points and disabled states. | Q01, Q22 |
| P02 | Integrator | — | Create shared Xcode schemes for Dev, Review and Beta, app and test targets, local packages, build configuration checks and a simulator smoke test. | Q01 |
| P03 | Platform | — | Check OS floor, hardware, team, distribution intent, login options, callback hosts, provider requirements and review access. Mark each verified, blocked or still to prove. | Q02, Q20, Q22 |
| P04 | Data | P01, P02 | Publish typed IDs, Reporting Time Zone clock, serialization, streaming interfaces, status mapping and cancellable HTTP client. Test omitted/null fields and the protocol header. | Q01, Q04, Q07 |
| P05 | Feature | P02 | Implement theme, scalable typography, navigation, local shortcut editor, last destination, Settings shell, device appearance, sheet and error patterns. Show a seeded empty and populated Day preview. | Q05 |
| P06 | Reviewer | P01, P02 | Deliver synthetic fixtures, fixed clock, isolated Postgres runner, response loss and latency controls, redacted read-back and reproducible simulator test commands. | Q01, Q03 |
| P07 | Data | P04, P06 | Admit Dev accounts, rotate credentials, restore a session, scope encrypted persistence and reject prior-session replies. Demonstrate Alice → Bob → New User. | Q02 |
| P08 | Data | P07 | Implement planner snapshot, durable create and rename, provisional ID mapping, replay, rejection and restart. Include a migration test from the first stored format. | Q03 |
| P09 | Feature | P05, P08 | Deliver a minimal real Battle Plan list and editor. Run the [first journey](verification.md#first-journey). The reviewer verifies the result through the API and Android. | Q02, Q03, Q06 |
| P10 | Platform | P03, P07 | Implement invited Google/Supabase sign-in, PKCE, verified callback, cancellation, recovery, expiry and logout on HTTPS Review. If Apple requires another login method, create a linked identity work package before beta. | Q02, Q22 |
| P11 | Feature | P04, P05 | Prototype a dense Day with short, overnight and repeated-hour blocks. Resolve hold, drag, scroll, swipe and pinch conflicts. Document the SwiftUI or UIKit choice and an accessible editing alternative. | Q04, Q05, Q08 |
| P12 | Platform | P02, P03 | Test the feasibility of a signed Quick Tracking control, microphone handoff, notification timing, inactivity evidence and provider-approved ChatGPT return. Record real device results or a blocker for each. | Q14, Q18, Q20 |

### Plan and record a day

| ID | Owner | Needs | Deliverable and acceptance | Checks |
| --- | --- | --- | --- | --- |
| P13 | Platform | P10 | Complete account and consent controls, export, sign out everywhere, deletion and recovery. Manage external assistant grants, groups, read/write consent, pause, resume and revocation. | Q02, Q15 |
| P14 | Data | P09 | Expand planner projection to Projects, Tasks, Subtasks, Task Types, completion, lifecycle and the Day window. Add incremental catch-up, conflict review, schema recovery and drain-only operation. Wire shared Reporting Time Zone changes through Settings and invalidate affected views. | Q03, Q04, Q06, Q07, Q08 |
| P15 | Data | P09 | Give Activity Tracking its own durable journal, revision reconciliation, retry and Undo. Coordinate overlapping writes with the planner owner. Survive backgrounding, device changes and lost replies. | Q03, Q09 |
| P16 | Feature | P14 | Complete Battle Plan lists, Project and Task details, status, priorities, deadlines, reminder preservation, blocking, search, filters, Subtasks, reordering, assignment, archive, Trash, restore and confirmed destruction. | Q06 |
| P17 | Feature | P14 | Deliver one Task Type picker, editable inference, path management, hierarchy, usage, merge preview, rename and deletion. Wire the same picker into all creation flows as they land. | Q07 |
| P18 | Feature | P09, P11 | Render continuous Day, dates, totals, Now Line, neighboring previews, zoom, block detail and persistent display choices. Display Untracked Gaps and reporting-clock transitions. | Q04, Q05, Q08 |
| P19 | Feature | P14, P17, P18 | Schedule from Ready to Plan or search, place, drag and resize, save atomic Plan sessions, edit notes and handle conflict, deletion and exact cross-midnight intervals. | Q03, Q08 |
| P20 | Feature | P15, P17, P18 | Start, adopt, switch, stop, backdate, correct, split, remove and undo Actual Blocks. Include gap entry, Current Activity notes, Plan Now and Record as planned with replacement preview. | Q04, Q09 |
| P21 | Data | P15, P16, P19, P20 | Connect explicit completion, reopen, dated completion and guarded Undo across linked Tasks, plans and recordings. Implement Focus Mode and Subtask actions using those same stores. | Q09, Q10 |
| P22 | Reviewer | P21 | Rehearse a complete day across iPhone and Android. Include conflicting edits, cold restart and an interruption at midnight. Record first performance baselines. | Q03–Q10, Q21 |

### Recurring work, insights and integrations

| ID | Owner | Needs | Deliverable and acceptance | Checks |
| --- | --- | --- | --- | --- |
| P23 | Feature | P16, P17, P19 | Build scheduled and quota Recurring Task Series, checklist, calendar, preview, pre-planning, edits, pause/resume, end and delete. Check suggestions and Session Tasks. | Q11 |
| P24 | Feature | P21, P23 | Implement Habits creation, editing, opt-in, per-item exceptions, weekly ticks, backdating, quota sessions and stopping tracking without deleting the series. | Q11 |
| P25 | Feature | P18, P20 | Deliver Chronicle Calendar, links into Day and Trends with presets, custom ranges, grouping and empty periods. Recompute after Reporting Time Zone changes. | Q04, Q12 |
| P26 | Feature | P17, P20 | Deliver Time Goals creation, detail, target history, future changes, replacement and deletion. Reconcile progress after a correction or Task Type change. | Q12 |
| P27 | Platform | P10, P19 | Add separate Google Calendar consent, calendar selection, sync, retry, conflicts, exclusions, eligible moves and disconnect. Keep Google-owned fields distinct. | Q13 |
| P28 | Platform | P12, P21 | Implement account-safe reminder controls, permission status and notification handling where supported. Separate Daily, Planned Block and Task policies. Prove check-in signals or document the gap. Match disabled account behavior by default. | Q10, Q14 |
| P29 | Feature | P16, P20 | Build Change History, Needs review, source/status sorting and filters, Task-specific history, grouped and individual external review, links to corrections and supported Undo. | Q15 |

### Assistant and Quick Tracking

| ID | Owner | Needs | Deliverable and acceptance | Checks |
| --- | --- | --- | --- | --- |
| P30 | Feature | P05, P07 | Build conversation list, resume, streaming, answer reset, cards, questions, replies, step display, cancellation and incomplete-response recovery using recorded synthetic events. | Q16 |
| P31 | Data | P21, P24, P26–P30 | Implement proposal reviews in slices for Tasks, tracking, planning, Habits, goals and settings. Block overlapping writes, retain submission identity and handle stale, expired and lost confirmations. Verify [delegated Task Type inference](../adr/0035-agent-task-type-inference.md) on save. Enable each capability only when its handler works. | Q07, Q10, Q15, Q17 |
| P32 | Platform | P12, P30 | Add speech and microphone permission handling, waveform, text fallback, cloud opt-in, personal hints, silence and interruption handling. Connect the system control and Assistant composer. | Q18 |
| P33 | Feature | P15, P29, P30, P32 | Deliver Quick Tracking interpretation, routing, progress, recording, Undo and failure history. Reconcile uncertain outcomes and restrict explicit retries to the originating installation. | Q09, Q15, Q18 |
| P34 | Feature | P30, P31, P32 | Build the Ambient Assistant dock, text and voice, screen context, multiple reads, inline questions, review, handoff, cancellation and device review preferences. | Q16, Q17, Q19 |
| P35 | Feature | P19, P33, P34 | Add Day range questions, wheels, draft dragging, offscreen cues, conflict alternatives, reversible saves, arrival feedback and guarded Undo. Test Always confirm changes everywhere. | Q08, Q17, Q19 |
| P36 | Platform | P10, P12, P30 | Connect a personal ChatGPT plan on this phone, choose model, refresh, handle limits, run device turns, disconnect and return to the default service. Verify Assistant and Quick Tracking integration at P37. | Q20 |

### Release qualification

| ID | Owner | Needs | Deliverable and acceptance | Checks |
| --- | --- | --- | --- | --- |
| P37 | Reviewer | P13, P22, P24–P29, P35, P36 | Retest integrated flows on one candidate. Compare Android and iPhone against equivalent fixtures and the same live synthetic account. Recheck the Android diff since the baseline. Resolve every ledger gap or record a release decision. | Q01–Q20 |
| P38 | Platform | P37 | Audit signed configuration, credentials, permissions and privacy. Rehearse clean install, update with pending work, forced revocation, callback failure, suspension and recovery on physical devices. | Q02, Q14, Q18, Q20, Q22 |
| P39 | Reviewer | P37 | Profile a release build, large planner, prolonged use, small and large displays, VoiceOver and reduced motion. Attach measurements, accessibility findings and regression evidence. | Q05, Q21 |
| P40 | Integrator | P38, P39 | Follow the [TestFlight runbook](verification.md#testflight-runbook). Prepare a signed candidate and release record. After distribution authorization, verify installation, tester feedback and recovery. | Q22 |

## Reusable agent brief

> Implement [ID and one action] from [accepted revision]. Own [paths]. Read the linked Android implementation, current feature map, domain terms and relevant ADRs. Reproduce [case] with [fixture]. Add the failing test first, implement the smallest complete behavior, and run [checks]. Verify persistence on reload and account isolation. If the contract is missing, return a reproducible case to the owning agent. List files changed, test commands and results, evidence, remaining risks and rollback steps. Keep external services mocked unless this task explicitly authorizes a specific staging check.

For review, give a different agent the original brief, patch, exact base, candidate revision and fixture. Ask for a reproduction of the happy path and at least one interrupted or conflicting write. A recheck includes the original failure. An unrun check stays **unverified**. Never use screenshots alone to close a persistence or recovery task.
