# iPhone verification and beta runbook

[Migration decisions](README.md) · [Agent assignments](work.md)

**Acceptance rule** — reproduce the Android action, compare the visible result and verify persisted state after relaunch. For shared writes, use a fresh authenticated read and a second client. For local preferences, prove they survive only as long and on the devices intended. A successful request alone does not prove parity.

## Integrated simulator checks

See the [observed results](evidence.md) and [per-action ledger](parity.md). From the repository root with [backend prerequisites](../../ios/README.md#verification) and Docker ready, select a dedicated simulator. The full runner creates and removes its own synthetic accounts.

```sh
SIMULATOR_ID="<iPhone simulator UUID>" backend/.venv/bin/python ios/Testing/verify_account.py
```

The [full runner](../../ios/Testing/verify_account.py) checks all three builds and their control extensions, pure Swift tests, disposable Postgres journeys, Dev app tests and XCUITests. It reads back the moved block, account Task totals, Focus recording, Assistant Undo and typed Quick Tracking question through fresh sessions. [Performance sampling](../../ios/Testing/Performance.md) runs separately. The [CI workflow](../../.github/workflows/ios.yml) covers server-independent checks, Review launches and the unsigned Beta archive. Its hosted result is still unverified.

## Environments

| Environment | Use | Constraints |
| --- | --- | --- |
| Swift package tests | Pure domain logic, fixed clocks, serialization, store replay, injected errors, scripted Assistant and audio events | No network by default. Exercise actual temporary SQLite files and migrations alongside in-memory tests. |
| Dev on iPhone Simulator | SwiftUI journeys, relaunch and real account sync with [disposable Postgres](../../backend/scripts/dev_accounts.py) | Loopback only. Alice for ordinary work, Bob for isolation, New User for empty states. Dev never enters TestFlight. The Dev host disables live model and Google services. |
| Review on iPhone Simulator | [Check configuration and sign-in](../../ios/Testing/Staging.md) before staging access | Choose an isolated simulator with no Review account. The reserved callback host and public settings exercise both launch states without browser authorization. |
| Review on a signed iPhone | Invited staging identity, HTTPS callbacks, audio interruptions, notifications, system control, lock/unlock and app suspension | Use an isolated deployment with the [sync schema](../agents/battle-plan-sync.md#rollout-order-and-rollback). Mock external writes. Provider testing needs an authorized test identity and approved cost. |
| Beta via TestFlight | Verify the actual distributed build, first install, updates, support route and recovery | Use the approved deployment and tester group. Inspect the archive for test accounts, secrets, debug routes and unintended entitlements. |

Use Swift Testing for logic and XCTest with XCUITest for launch, UI and performance. Follow the [iPhone verification instructions](../../ios/README.md#verification). From the repository root, run the package, simulator tests and all three build checks with an isolated iPhone simulator ID.

~~~sh
SIMULATOR_ID="<simulator UUID>" ios/verify.sh
~~~

For interactive review in T3, select an available iPhone with `device_list` and `device_open`. Use the bound device command for installation, launch, interaction and screenshots, then `device_screenshot` to inspect them. Keep automated test destinations separate. Follow the [Android workflow](../agents/t3-devices.md) for the reference phone and check the [instrumentation baseline](../agents/android-instrumentation-baseline.md) before attributing failures.

## First journey

This is the acceptance test for P09. Keep the same disposable backend alive for the entire test. A server restart changes account IDs and destroys the evidence.

1. Check port ownership. Follow the [iPhone fixture instructions](../../ios/Testing/README.md) to start the API on 18057 and its fault proxy on 18056. Point the P07 Dev integration at `http://127.0.0.1:18056` and build Android Dev with `-PdevApiPort=18056`. Run the commands below from the repo root in the same checkout. The Phase 0 preview uses in-memory samples. The automated fixture test exercises the API separately.
2. Start healthy. Sign in as Alice and wait for the snapshot. Confirm the three initial Tasks on a fresh fixture. Use a unique title such as `Pack samples 041`.
3. Simulate loss of connectivity in the iPhone test transport **after admission**. Create that Task, rename it to `Pack blue samples 041` before upload and close the app. Check the independent reader sees neither change. Reopen with account admission available and planner traffic blocked. The renamed Task must survive. Test a cold start without admission separately. It must never expose an unverified planner.
4. Set the proxy to `drop`, then allow iPhone requests. Wait for a committed command whose reply the proxy replaced with 504. Terminate and relaunch the app. Restore `healthy`. Verify one Task with the final title, one effect per logical operation and no outstanding edits. Count IDs and receipts, allowing multiple network attempts. Verify the first title is absent.
5. Read as Alice directly and open Android. Rename the same Task on Android. Verify iPhone catches up on resume. Sign out of iPhone, sign in as Bob, then New User. Neither account may see Alice's data, drafts, search results or pending notifications. Restore healthy mode even after failure.

~~~sh
# Use one line at the corresponding step, after the proxy is running
backend/.venv/bin/python ios/Testing/fixture.py healthy
backend/.venv/bin/python ios/Testing/fixture.py verify --profile alice --count 3
backend/.venv/bin/python ios/Testing/fixture.py paused
backend/.venv/bin/python ios/Testing/fixture.py drop
backend/.venv/bin/python ios/Testing/fixture.py healthy
backend/.venv/bin/python ios/Testing/fixture.py verify --profile alice --title 'Pack samples 041' --count 0
backend/.venv/bin/python ios/Testing/fixture.py verify --profile alice --title 'Pack blue samples 041' --count 1
backend/.venv/bin/python ios/Testing/fixture.py verify --profile bob --title 'Pack blue samples 041' --count 0
~~~

The proxy's `paused` mode returns 503 for selected planner requests. It keeps authentication online. Use it to check **Server Problem** separately from **Offline**. For an actual disconnect, inject a transport failure in Dev and repeat on the signed test phone without connectivity after admission. Test Activity and Assistant response loss with their own fixtures because this proxy targets planner calls.

## Scenario matrix

Use the named Kotlin cases under [Android tests](../../android/app/src/test/java/com/timebox/android/) and Python cases under [backend tests](../../backend/tests/) as behavioral examples. Implement Swift tests that assert the same outcomes. When comparing independent runs normalize generated IDs, keep relational links and compare exact instants. In a shared-account test check the same stable server IDs.

| ID | Exercise | Pass condition and reference |
| --- | --- | --- |
| Q01 | Clean build, fresh launch, API envelopes, partial or unknown fields, request cancellation, 401, 403, 409, 422, 426 and 503 | Dev launches without production secrets. Use bearer auth, `POST /auth/session` and `X-Timebox-Protocol: activity-online-v1` where expected. Preserve input on failure. No blind retry of an uncertain write. See [API factory](../../android/app/src/main/java/com/timebox/android/data/remote/ApiFactory.kt). |
| Q02 | Valid and stale OAuth return, mismatched state, denied invitation, rotating refresh, sign-out during upload, suspension, deletion, recovery and export | Reject wrong identities and late replies. Offer sync or explicit discard for pending planner work on voluntary sign-out. Erase planner state on forced revocation. Verify recent authentication and export isolation. See `test_accounts.py`, `test_account_controls.py` and [account privacy](../account-privacy.md). |
| Q03 | First journey, disk full, queue limit, repeated loss of reply, stale snapshot, missing delta, unrelated concurrent edit, same-field race and migration | Persist before success. Do not send a failed local save. Preserve dependent IDs, rejected input and later edits through full refresh. Reconcile snapshot checkpoints separately from acknowledgements. Check drain-only mode and the 4,096 pending-record limit. See `BattlePlanSyncTest` and `test_dev_battle_plan_sync.py`. |
| Q04 | Singapore midnight, Monday boundary, reporting zone different from phone zone, New York daylight-saving gap and repeated hour | Today and totals follow the shared zone. For New York on 8 March 2026, 01:30 to 03:30 spans 60 minutes. On 1 November the two 01:30 instants differ by 60 minutes. Label the second occurrence and preserve elapsed time. See `DayClockTest` and `test_activity_reporting.py`. |
| Q05 | First launch and restore, pin, reorder, hide, cancel, replace a pin and restore an older layout, contextual navigation and keyboard | Default Day, Tasks and Calendar. Keep three ordered pins. When More is empty, check that unpinning is disabled. More and Settings remain reachable. Preserve session state and contextual return. Test compact and large phones, dark and light, VoiceOver, larger text and Reduce Motion. See [mobile navigation](../adr/0020-full-page-mobile-navigation.md). |
| Q06 | Task and Project creation, assignment, reorder, blocking, Subtasks, deadlines, description, Archive Completed, Trash, Undo and permanent removal | Unblocked Active Tasks appear in Ready to Plan. Search can find To Do Tasks. A pending addition is unschedulable. Subtask checks never complete a Parent Task. Confirm destructive Project deletion. Test online-only collections separately. See `test_battle_plan_api.py`. |
| Q07 | Type a name, race previews, override, clear, cancel, create a nested path, rename, merge and delete | Preview creates nothing. Omission, explicit null, ID and path have distinct effects. Merging shows impact and preserves historical associations. Check linked copying and `unspecified`. See [ADR 0036](../adr/0036-editable-task-type-inference.md) and `test_task_type_merge.py`. |
| Q08 | Browse without creating Days, tap, scroll, pinch, drag, resize, Plan session, Supporting Note, overlap, midnight and offline limits | Yesterday through Today + 6 supports eligible grid edits after bootstrap. Preserve minute offsets through five-minute moves. Test a one-minute block. A failed multi-block save leaves no partial plan. Online cross-midnight drag saves one exact interval. Editing existing exact or imported intervals and uncached dates requires connectivity. Read back both Days. See `PlannedBlockMoveTest` and `test_cross_midnight_plans.py`. |
| Q09 | Start, adopt, backdate, switch, undo, stop, edit boundaries, split, delete, fill a gap, Plan Now and Record as planned | No unintended overlap, duplicate or gap. A 14-minute gap has no prompt, an eligible 15-minute gap does. Check the display preference after restart. Plan Now is one online operation preserving exact instants. A stale Undo cannot overwrite later work. See `test_activity_reconciliation.py`, `test_plan_now.py` and `test_planned_recording.py`. |
| Q10 | Complete linked work with a running Actual Block, future plan and reminder. Reopen and Undo in separate cases. Enter and leave Focus. | Compare the Task, plans, recording and reminder before and after each action. Keep local projections separate from server-confirmed effects. Focus exit leaves tracking running. See `test_completion_tracking.py`. |
| Q11 | Scheduled and quota routines, occupied pre-planning slot, pause/resume, end, weekly Habits, Checklist Item rename, opt-out and backdated tick | Match generated occurrences, skipped periods and quota totals without carryover. A Checklist Item check leaves parent completion unchanged. Removing a Habit preserves the series. See `test_recurrence.py`, `test_routine_calendar.py` and `test_checklist_item_habits.py`. |
| Q12 | Chronicle → Day, Calendar month, Trends filters, empty periods, nested Task Types and Time Goal target change | Match daily attribution, recorded-time indicators, range totals and goal history before and after a correction. No surplus carryover. See `test_chronicle_api.py`, `test_trends.py` and `test_time_goals.py`. |
| Q13 | Connect Calendar separately, select calendars, mock slow sync, exclusion, conflict, changed event, unauthorized or failed move and disconnect | Keep started plans and Timebox-owned metadata. Refresh the planner after authorized moves. Never infer an Actual Block. Use `test_google_calendar_accounts.py` and `test_google_calendar_move.py` with synthetic events. |
| Q14 | Deny notifications, move or adopt a plan, change zone, switch accounts and dismiss a check-in | Match account-build restrictions. Where enabled, skip missed local reminders, cancel obsolete ones and preserve tracking. For Task delivery, claim, hand off, then acknowledge or release within the [30-minute policy](../adr/0009-best-effort-task-reminders.md). Never pre-acknowledge a future notification. Show no invented inactivity. |
| Q15 | Authorize a read-only client, allow and pause writes, revoke a grant or group, inspect external changes and mark reviewed | Verify server permissions and effects. Review singly and in groups, filter by source/status and inspect Task history. Acknowledgement leaves the record intact. See `test_mcp_auth.py`, `test_change_history.py` and [connector checks](../../plugins/timebox/README.md#local-verification). |
| Q16 | Replay split and multiline stream events, `answer_reset`, interrupted turn, Stop, structured questions, cards and resume | Only the final answer remains. Historical cards stay fixed while details show current data. No duplicate run. Reuse [historical response](../../android/app/src/test/resources/assistant-historical-response.json) and [task fixtures](../../android/app/src/test/resources/assistant-tasks.json). |
| Q17 | Cancel, expire, double-confirm and lose a response for each proposal family. Introduce a simultaneous offline edit. | Cancel changes nothing. Reconcile before confirming. Reuse submission IDs and fetch the receipt after uncertainty. Preserve atomicity and device-local settings. Test both Review later and Always confirm changes. See `test_assistant_task_operations.py` and `test_assistant_domain.py`. |
| Q18 | Type, speak, interrupt, deny permission, stay silent, exceed recording limit, switch account mid-capture and retry failure | Switching to text cancels audio. Separate cloud and hints consent resets with the session. No saved audio or automatic resubmission. Only the same installation and server can retry after reconciliation, preview and confirmation. Test a different device and expired retry. See [Quick Tracking](../quick-tracking.md) and `test_quick_failures.py`. |
| Q19 | Ask Day to schedule Gym tomorrow without a time. Adjust a draft, find the next free slot, cancel, save, jump to the result and Undo. Repeat from another screen. | A dismissed draft makes no write. Restrict Day actions to negotiated capabilities and appropriate context. Imported, destructive or mixed requests keep review safeguards. Recover by run ID. See [Day outcomes](../experiments/assistant-scenarios.md#day-autonomy) and `test_day_actions.py`. |
| Q20 | Connect a personal plan, select model, suspend during callback, cancel, refresh, reach a limit, disconnect and switch users | Preserve per-account, per-installation credentials. Exercise `/assistant/device-turn` over authenticated WebSocket, with server-owned tools and confirmations. No provider token enters Timebox history. Test Assistant and Quick Tracking. See `test_device_inference.py`. |
| Q21 | Measure cold and warm launch, typing, durable save, Day interaction, scrolling and cross-client propagation | Report device, OS, build, fixture, samples, p50 and p95. Inspect hitches and memory after repeated navigation. Follow the budgets below. |
| Q22 | Inspect archive, install, upgrade with outstanding work, pause admissions, recover a bad build and validate the ledger | The exact candidate is traceable to its revision. No lost edits, test identities or unauthorized writes. Complete the runbook below. |

## Running and reviewing tests

- **Each slice** runs focused Swift tests plus one relevant UI journey, including failure or cancellation. Attach the test result and a redacted API read-back for writes. Update [FEATURES.md](../../FEATURES.md) and verification links as capabilities ship.
- **Each integration** runs clean simulator build and unit, contract and UI smoke tests. Include disposable Postgres on storage and API changes. Test Android against the same account. For a changed shared contract run relevant existing client checks per [AGENTS.md](../../AGENTS.md). Keep provider calls mocked and check the [benchmark catalog](../../benchmarks/README.md) before any benchmark.
- **Each milestone** replays its full scenario set, including account switching, offline recovery and fresh install. Repeat failures on the reference revision before marking a baseline issue. A rerun cannot erase a flake. Record the reproduction and owner.
- **Each beta candidate** adds the minimum and current supported iOS versions, compact and large iPhones, signed physical-device tests, accessibility and upgrade coverage. Never report simulator-only results as physical-device verification.

Run these focused backend checks from `backend/` with the [test prerequisites](../../README.md#tests) and Docker available. The ordinary test database is in memory. The sync suite requires the explicit flag to start disposable Postgres. Never point the test runner at a shared database.

~~~sh
DATABASE_URL=sqlite:///:memory: TIMEBOX_BATTLE_PLAN_POSTGRES=1 \
  uv run --locked --extra dev --extra eval python -m pytest -q -rs \
  tests/test_dev_accounts.py \
  tests/test_dev_battle_plan_sync.py::test_create_rename_replay_and_isolation \
  tests/test_dev_battle_plan_sync.py::test_drain_does_not_strand_accepted_work_and_revocation_blocks_sync \
  tests/test_dev_battle_plan_sync.py::test_block_edit_saves_a_grid_plan_across_midnight_as_one_exact_plan \
  tests/test_cross_midnight_plans.py
~~~

Baseline at `1d8dad83e5e4` on 20 December 2026 — 23 passed, zero skipped. This covers existing server behavior only. At P14 and P15 expand to the full planner sync and Activity reconciliation suites. Report skipped database-specific cases separately.

**Performance targets.** Start with the [planner budgets](../agents/battle-plan-sync.md#latency-budgets-december-19-2026) as proposed iPhone p95 targets. Use 500 Tasks and 1,000 Subtasks, at least 50 samples per interaction and a separate cold-launch series. Target under 50 ms for typing, 100 ms for Task detail, navigation, filtering, Day swipe and durable save, 200 ms for warm resume, 500 ms for restore after admission and 2 seconds for visible remote commits on a healthy connection. Record exceptions against the device and investigate before widening the beta.

**Evidence format.** Keep one ledger row per action with Android revision and variant, precondition, expected result, work ID, test ID, candidate build, observed API or local outcome, artifact, reviewer, status and follow-up. Use *unverified*, *failed*, *matched*, *adapted and accepted* or *excluded by decision*. A blocker stays visible until resolved. Revisit changed Android behavior before P37.

## TestFlight runbook

1. Confirm [Apple Developer Program access](https://developer.apple.com/programs), team, unique bundle identifiers, signing, App Store Connect app record and [associated domains](https://developer.apple.com/documentation/xcode/supporting-associated-domains). Verify the website association file and exact Supabase redirect allowlist with a signed build.
2. Resolve login and distribution eligibility. Review [Apple's guidance](https://developer.apple.com/app-store/review/guidelines/) on beta distribution, primary login, account deletion and explicit consent for third-party AI. Verify cloud speech, personal hints and Assistant disclosures, usage descriptions, privacy manifests as applicable, and export compliance. Confirm the [operator checks](../account-privacy.md#operator-checks-before-release) before enabling real invitations.
3. Validate notification behavior on hardware. Use [local notifications](https://developer.apple.com/documentation/usernotifications/scheduling-a-notification-locally-from-your-app) for eligible device schedules. [Background execution](https://developer.apple.com/documentation/backgroundtasks/choosing-background-strategies-for-your-app) is system scheduled. If timely account-wide delivery requires a push service, scope that separately with the backend owner. Do not promise exact delivery or infer screen-off intervals.
4. Require no unresolved data loss, account exposure, duplicate writes, bypassed confirmation, broken sign-in or crash in a required journey. Resolve all required parity rows. An approved exception must name the missing behavior, affected users, owner and retest. Report any remaining gap explicitly.
5. Archive Beta with an increasing build number. Retain the revision, symbols, redacted results and recovery instructions. With explicit distribution authorization, upload, finish processing and check compliance. Start with [internal testers](https://developer.apple.com/help/app-store-connect/test-a-beta-version/add-internal-testers/) who already have appropriate access. For other testers use a private [external group](https://developer.apple.com/help/app-store-connect/test-a-beta-version/invite-external-testers/), supply beta review information and a working review path, and allow for first-build review. Avoid the Internal Only upload option for a build intended to go external.
6. Verify a fresh install and in-place update through TestFlight, including one offline edit, one recovered Assistant turn and a second-device read. Collect opt-in feedback and crash reports without planner content. Assign a triage owner. Plan a replacement before the [90-day build expiry](https://developer.apple.com/help/app-store-connect/test-a-beta-version/testflight-overview/).
7. For a regression, stop expansion and isolate the fault. Pause new admissions for the affected feature, preserve recovery and drain pending work. Verify the account-level impact before using any shared server switch. Ship a compatible corrective build and repeat the failed scenarios. Never direct a tester to reinstall over the only copy of unconfirmed work.
