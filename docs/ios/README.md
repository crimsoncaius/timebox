# Timebox for iPhone

Migration plan · 20 December 2026 · Original Android reference `1d8dad83e5e4` · [Android catch-up through `e749b2d9`](evidence.md#android-catch-up)

[Run the native iPhone app](../../ios/README.md) · [Parity ledger](parity.md) · [Observed results and remaining checks](evidence.md) · [Platform readiness](platform.md)

**Simulator review is ready.** Use [Timebox Dev with a populated Day](../../ios/README.md#review-a-populated-day) to try the shared account, or open the separate fixed sample without a server. The first journey below has been exercised on iPhone and Android Dev. The [offline staging rehearsal](../../ios/Testing/Staging.md) checks the Review build before deployment. The [deferred checks](platform.md#deferred-checks) separate physical hardware from live service access and distribution.

Build a native Swift and SwiftUI client for the **same Timebox account**. Someone should be able to put down an Android phone, sign in on an iPhone, pick up the same Current Activity, and continue planning. Android and web stay in service. The release target is an invitation-only TestFlight beta.

**Start with one complete journey.** Sign in as Alice, create a Task offline, rename it before it has a server ID, terminate the app, reopen it, reconnect and find exactly one renamed Task on Android. Sign in as Bob and find no trace of Alice. This exercises the hardest shared dependency before multiple agents build screens on top of it.

- [Agent assignments and dependencies](work.md) gives the first dispatch, 40 work packages and handoff rules.
- [Verification plan](verification.md) defines the scenarios, comparison data, release gates and evidence to collect.

## What counts as parity

Use the [Android feature map](../../FEATURES.md), [navigation graph](../../android/app/src/main/java/com/timebox/android/ui/TimeboxNavHost.kt), [account composition](../../android/app/src/main/java/com/timebox/android/AccountPlanner.kt) and [domain vocabulary](../../CONTEXT.md). Compare actions, visibility, saved data, failure recovery and Undo. Web can verify shared data. Web-only controls and administration are outside scope.

The reference is the **configured Android account build**. Also inventory single-user Android workflows so nothing disappears silently. [Build variants](../../android/app/build.gradle.kts), the [account manifest](../../android/app/src/accountReview/AndroidManifest.xml) and [Settings](../../android/app/src/main/java/com/timebox/android/ui/settings/SettingsScreen.kt) differ. For instance, account builds remove background reminder receivers. Android's older online-only Day description is superseded for accounts by the [sync contract](../agents/battle-plan-sync.md).

| Android behavior | iPhone decision | How to count it |
| --- | --- | --- |
| Battle Plan, Day, recording, Focus Mode, recurring work, progress, Assistant, accounts and integrations | Reproduce the Android journeys and their persistence rules. Follow the work packages for each action. | Required |
| More, customizable shortcuts, gestures, back navigation, editors | Keep the destinations and state. Use native sheets, navigation, pickers, keyboard handling and accessible alternatives to drag. | Same outcomes, adapted controls |
| Digital Assistant gesture and Quick Settings tile | Offer in-app Quick Tracking plus a [system control](https://developer.apple.com/documentation/widgetkit/creating-controls-to-perform-actions-across-the-system) opening capture. Require unlock and an active account before access. Never expose planner contents on the lock screen. | Prove the replacement on a signed phone |
| Reminder fields, delivery and inactivity | Match Focus and preserve existing reminder data. Signed-in Android hides the Task Reminder editor and disables delivery and check-ins. Evaluate single-user differences under P28. App backgrounding alone proves no inactivity. | Track single-user differences separately. Record any unsupported outcome and get a decision before calling it equivalent. |
| Personal ChatGPT plan | Keep phone-specific connection, model selection and disconnect. Prove the provider return path early. A working default Assistant alone leaves a parity gap. | Required |
| Manual server/API key, debug router experiments and component gallery | Keep developer diagnostics and gallery in Dev where useful. No legacy single-user credentials or experimental router in the beta. | Build tooling |

Start with iPhone only. Defer iPad layouts, watchOS, general widgets, Live Activities, Siri automation, Apple Calendar and public App Store submission. Google Calendar remains in scope. The system control above serves one existing Android action.

### Moving between devices

Reuse FastAPI, Postgres, account admission and the existing services. No bulk import, new planner database on the server or Android data conversion is planned. Before switching, sync or resolve pending edits on Android. Unsent journals, drafts, device settings, speech permissions, phone credentials and retry ownership remain on the originating installation. An iPhone can inspect shared Change History. It cannot replay another phone's failed request. Changing phones must never stop a Current Activity or create a second one.

## Delivery sequence

| Milestone | Work | Demonstration required to advance |
| --- | --- | --- |
| 0 · Establish the reference | P01–P06, start P11–P12 as dependencies clear | iPhone Dev builds and runs a deterministic test. Android behaviors, fixtures and Apple risks have owners. |
| 1 · Prove durable writes | P07–P09, continue P10–P12 in parallel | Pass the Alice/Bob journey above, including a lost server reply. Re-estimate subsequent work from the first integration. |
| 2 · Use it for a day | P13–P22, with the Day prototype from P11 | Create a Project and Task, schedule it, track, correct, complete, Undo and reopen on Android. Repeat across midnight and after a network interruption. This is an internal development checkpoint. |
| 3 · Match the remaining workflows | P23–P29 and P30–P36 can overlap | A recurring week, imported meeting, habit and goal agree on both phones. Voice, Assistant changes, history and recovery pass with explicit permission and denied permission. |
| 4 · Qualify the beta | P37–P40 | An independently verified, signed build survives upgrade and account changes on physical iPhones. The parity ledger and release checks are complete. |

The critical sequence is account admission → durable local command → Day and Activity Tracking → confirmation and Undo across all writers → device qualification. Calendar, identity and provider feasibility run early because external dependencies can outlast implementation. Do not wait for the last screen to start testing.

**Sizing assumption.** Budget by accepted work, with two to three implementation agents and an integrator who also schedules independent review. One work package can require several agent runs. Estimate the calendar after P09 using measured accepted slices per week, remaining serial dependencies and time for device review. Reforecast at P22 and P37. Keep Apple review and provider access separate from coding time.

## Technical design

Use an `ios/` Xcode project with a small app target and local Swift packages. The deployment target is iOS 18. Check actual tester devices and supported toolchains before freezing it. The planning machine has Xcode 27.3 and iOS 27.2 iPhone simulators. Minimum-version coverage and signing remain unverified.

| Owner | Responsibility |
| --- | --- |
| App | Creates one session per verified deployment and account, injects dependencies, routes links and handles app lifecycle. SwiftUI views observe main-actor state. Switching sessions cancels tasks and invalidates pending callbacks. |
| Core and API | Typed IDs, dates, intervals, an injectable clock, `URLSession`, `Codable`, async/await, chunked event decoding and WebSocket transport. Model omitted, explicit null and value separately. Match [Android HTTP](../../android/app/src/main/java/com/timebox/android/data/remote/) and [Assistant transport](../../android/app/src/main/java/com/timebox/android/ui/assistant/AssistantTransport.kt). |
| Storage and sync | SQLite transactions, versioned migrations, protected account files, encrypted sensitive records and Keychain-held secrets. Serialize changes with Swift actors. Keep one observable planner store and separate Activity and Assistant recovery journals. |
| Design and features | Design tokens, reusable editors, loading and failure states, independent feature folders and feature tests. Views issue domain actions through the owning store. No per-screen queues. Limit UIKit interop to native services such as the privacy cover that also shields presented sheets. |
| Platform and test support | Authentication sessions, voice, notifications, app control, secure storage adapters, synthetic clocks, fixture transport, fault injection and UI launch scenarios. Test-only routes and account selection stay out of Beta. |

**Preserve three kinds of writes.**

1. **Planner.** Follow [ADR 0032](../adr/0032-local-first-planner-sync.md). After admission and bootstrap, commit supported changes before showing success. Overlay pending work on the confirmed snapshot. Maintain operation IDs, provisional IDs, dependencies, receipts and checkpoints. Catch up on resume and reconnect. Keep rejected intent available for review.
2. **Activity Tracking.** Use the [activity journal](../../android/app/src/main/java/com/timebox/android/data/ActivityRepository.kt) for recording and correction. Calculate Running Time from instants on resume. A background timer is unnecessary. Preserve the distinction between recording and Task Completion.
3. **Online or reviewed changes.** Reconcile overlapping local writes first. Use the existing service for each operation, persist recovery identities before submission and query uncertain results before retrying. Apply [Assistant confirmation](../adr/0019-assistant-task-confirmation-is-atomic-and-recoverable.md) and [Day policy](../adr/0034-day-ambient-actions.md) in the correct context. The following scope extends those Android decisions to iPhone.

### Assistant confirmation on iPhone

[The iPhone session](../../ios/Timebox/Assistant/AssistantSession.swift) extends the Android rules in [ADR 0034](../adr/0034-day-ambient-actions.md) only to an Ambient turn on Day with the same capabilities and review mode. The server still decides which edits qualify for a reversible save. Other pages cannot claim Day privileges. A reply continues scheduling only while its original Day question and authorization remain valid. Explicit review, imported events and stale Undo use the same server guards as Android.

[Review preferences](../../ios/Timebox/Assistant/AssistantReviewPreferences.swift) belong to the admitted session. Ambient and Quick Tracking allow eligible live recording by default. Internal conversations require confirmation by default. **Always confirm changes** overrides both. Cloud transcription and personal hints have separate consent. The [recovery store](../../ios/Timebox/Assistant/ProposalDecisions.swift) records the original action identity before sending, checks an uncertain outcome before retrying and keeps conflicting edits blocked while a result is unresolved.

**Design review.** Follow [DESIGN.md](../../DESIGN.md). Reuse Manrope and Inter with their [licenses](../../android/app/src/main/res/raw/), neutral surfaces, blue Planned and teal Actual lanes and distinct non-color state cues. Use scalable text, native controls, safe areas, SF Symbols, VoiceOver actions, Reduce Motion and light/dark appearances. Compare the same seeded Day and Task on both platforms. Judge hierarchy, information density and reachability at large text sizes alongside appearance.

| Android reference | Proposed iPhone implementation | Preserve |
| --- | --- | --- |
| [NavigationLayout](../../android/app/src/main/java/com/timebox/android/ui/components/NavigationLayout.kt) and NavHost | A `NavigationStack` per destination with a shared shortcut bar and More sheet | Pin order, visibility, scroll position and contextual return |
| [DayColumn](../../android/app/src/main/java/com/timebox/android/ui/day/DayColumn.kt) | SwiftUI scroll container, positioned accessible blocks and shared gesture state | One continuous timeline, exact editing, original offsets and distinct lane meaning |
| [TaskFieldsSheet](../../android/app/src/main/java/com/timebox/android/ui/battleplan/TaskFieldsSheet.kt) and [BlockSheet](../../android/app/src/main/java/com/timebox/android/ui/day/BlockSheet.kt) | Native sheets, focus management, date pickers and explicit destructive confirmations | Which edits save immediately, which save on dismissal and what Cancel discards |
| [TransientFeedback](../../android/app/src/main/java/com/timebox/android/ui/components/TransientFeedback.kt) | One accessible feedback presenter, above the keyboard and safe area | Correct Undo identity, duration and action. Persistent sync failures stay visible. |
| [Ambient Assistant](../../android/app/src/main/java/com/timebox/android/ui/assistant/AssistantTextDock.kt) | Shared bottom inset with inline voice, reply and review presentation | In-progress questions survive navigation. Review and Cancel remain reachable. |

## Early decisions that can change the schedule

- **Login.** [Timebox account admission](../../backend/app/services/accounts.py) checks a verified Google identity and Supabase subject. Review [Apple guidelines 2.2, 4.8 and 5.1](https://developer.apple.com/app-store/review/guidelines/) before beta distribution. Check the applicable login exception or plan an equivalent option such as Sign in with Apple. If required, scope identity linking, invitations, recovery and regression tests as a separate backend change. Never join accounts by email alone. TestFlight is the delivery milestone. Confirm the intended distribution fits Apple's beta terms before uploading.
- **Callbacks.** Prove Timebox login, optional Google Calendar authorization and the [phone ChatGPT connection](../assistant.md#use-a-chatgpt-plan-on-an-android-account) independently. Android uses a loopback listener and Android browser return link for ChatGPT. Confirm a supported iPhone redirect with the provider. Keep a failing route open in the ledger.
- **Deployment.** Use synthetic accounts and isolated HTTPS staging. The [account privacy checks](../account-privacy.md) and [sync rollout hold](../agents/battle-plan-sync.md) still apply. No production cutover is implied. Confirm Apple Developer team access, tester eligibility, signing, callback host ownership and access to a physical iPhone during P03.

Use [the verification record](evidence.md) to choose the next unverified action. Keep the [signed-phone and distribution gates](verification.md#testflight-runbook) open until a reviewer can reproduce them on a configured candidate.
