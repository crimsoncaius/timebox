# Android parity ledger

P01 · Original Android reference `1d8dad83e5e4` · [Mobile changes through `e749b2d9`](evidence.md#android-catch-up) · [Owners by work package](work.md) · [Test scenarios](verification.md#scenario-matrix)

Each row describes an Android outcome to verify independently on iPhone. **A** means the configured account build. **D** means Dev with synthetic accounts. **S** means single-user debug. Rows without a variant use A. The [build configuration](../../android/app/build.gradle.kts) and [account manifest](../../android/app/src/accountReview/AndroidManifest.xml) determine availability.

**Evidence** links to the [verification record](evidence.md) for build, fixture, device, observed results and remaining checks. A match applies to the identified local action. An unverified row can have passing component tests while still needing independent confirmation. Hosted accounts, signed hardware, external integrations and distribution remain open. Refresh the Android diff before P37.

**Local status** · 36 of 40 actions matched in the environments above. Hosted sign-in (11), locked activation (17), live speech (35) and a personal provider connection (40) still need [external or hardware checks](platform.md#deferred-checks). The [simulator results](evidence.md#integrated-checks) for these actions cover only the parts that can run locally. This count excludes release qualification.

## First journey

Follow the [fault sequence](verification.md#first-journey) with one disposable server. Use the [Android commands and receipts](../../android/app/src/main/java/com/timebox/android/data/remote/BattlePlanSyncDto.kt), [store](../../android/app/src/main/java/com/timebox/android/data/BattlePlanSync.kt), [API](../../backend/app/api/routes/battle_plan_sync.py) and [replay and isolation tests](../../backend/tests/test_dev_battle_plan_sync.py).

| ID | Action | Expected result | Work · check | Evidence |
| --- | --- | --- | --- | --- |
| 01 | D · Select Alice | [Dev token](../../backend/scripts/dev_accounts.py) then authenticated [account admission](../../backend/app/multi_user.py) returns the verified account ID and zone. A fresh Alice has three Tasks. | P04 P07 · Q01 Q02 | [Matched](evidence.md#shared-account) |
| 02 | A/D · Bootstrap | Request `/sync/battle-plan/snapshot?incremental=true` with `window: true`, null revision and no prior operations. Commit the returned window and revision together. Admit new local edits only with writes enabled. | P04 P08 · Q03 | [Matched](evidence.md#shared-account) |
| 03 | A/D · Disconnect and create a Task | Persist the operation UUID and negative local ID before displaying success. A failed local commit retains input and sends nothing. Independent reads still see the previous state. | P08 P09 · Q03 Q06 | [Matched](evidence.md#shared-account) |
| 04 | A/D · Rename before upload | A distinct operation references the same provisional Task and observed title. Show one Task with the latest title. | P08 P09 · Q03 | [Matched](evidence.md#shared-account) |
| 05 | A/D · Restart while planner requests return 503 | Re-admit online, restore the encrypted queue and show the renamed Task. Distinguish Server Problem from Offline. Without verified admission, keep the planner closed. | P06 P07 P08 · Q02 Q03 | [Matched](evidence.md#shared-account) |
| 06 | A/D · Drop the create reply after commit, then restart | Reuse the same operation ID and payload or reconcile its receipt. Map the server ID before sending the dependent edit. Do not advance the snapshot checkpoint on acknowledgement. | P06 P08 · Q03 | [Matched](evidence.md#shared-account) |
| 07 | A/D · Reconnect, rename on Android and resume iPhone | One server Task, one effect per operation, no pending edit. Both clients show the same ID and latest title after catch-up. | P09 P14 · Q03 Q21 | [Matched](evidence.md#shared-account) |
| 08 | A/D · Edit the same field concurrently | A stale edit remains reviewable. Preserve unrelated changes. Pausing new writes still allows queued operations to drain. | P14 · Q03 | [Matched](evidence.md#shared-account) |
| 09 | A/D · Sign out with unresolved planner edits | Offer to stay for sync or explicitly discard. Forced revocation erases planner state when detected. Drop late replies from the old account. | P07 P13 · Q02 | [Matched](evidence.md#shared-account) |
| 10 | D · Switch to Bob, then New User | Bob has only his seeded reading Task. New User starts empty. Neither receives Alice's drafts, receipts, search results or reminders. | P07 P09 · Q02 | [Matched](evidence.md#shared-account) |

## Account and device differences

Check [account lifetime](../../android/app/src/main/java/com/timebox/android/AccountPlanner.kt), [preferences](../../android/app/src/main/java/com/timebox/android/data/AppPreferences.kt), [Settings](../../android/app/src/main/java/com/timebox/android/ui/settings/SettingsScreen.kt), [account controls](../../android/app/src/main/java/com/timebox/android/ui/settings/AccountSettings.kt) and [entry points](../../android/app/src/main/java/com/timebox/android/MainActivity.kt).

| ID | Action | Expected result | Work · check | Evidence |
| --- | --- | --- | --- | --- |
| 11 | A · Sign in, cancel, expire or reuse a callback | Only an invited identity with a matching browser attempt and successful PKCE exchange reaches its account. D uses local profiles. S uses manual connection settings. | P10 · Q02 | [Unverified](evidence.md#account-and-device) |
| 12 | Export, sign out everywhere or request deletion | Require recent authentication where applicable. Resolve pending planner work before global sign-out or deletion. Recover deletion within 30 days using the same identity. | P13 · Q02 | [Matched](evidence.md#account-and-device) |
| 13 | Pause, resume or revoke an external assistant | Online. Preserve read-only grants. Verify individual and grouped access after reload. Sign-out alone leaves grants intact. | P13 · Q15 | [Matched](evidence.md#account-and-device) |
| 14 | Customize More, reorder, hide and replace pins | Save exactly three ordered pins locally. Unpin promotes the first More row. Repair older layouts on load. Cancel keeps the previous choice. Settings stays reachable. Restore contextual Back and preserve current-session state. | P05 · Q05 | [Matched](evidence.md#android-catch-up) |
| 15 | Relaunch after changing appearance, Day visibility and destination | Theme, shortcuts and Day visibility persist on this device. A uses session storage for last destination, S uses persistent storage. Verify this difference against the [navigation decision](../adr/0020-full-page-mobile-navigation.md) before adopting cross-launch restoration. | P05 P18 · Q05 | [Matched](evidence.md#account-and-device) |
| 16 | Set a Task Reminder or dismiss an Inactivity Prompt | A hides the [Reminder editor](../../android/app/src/main/java/com/timebox/android/ui/battleplan/TaskFieldsSheet.kt) and disables delivery and check-ins. Preserve existing reminder data on unrelated edits. S offers Task, Daily and Planned Block Reminders and check-ins. Dismissing leaves tracking running. | P16 P28 · Q14 | [Matched](evidence.md#account-and-device) |
| 17 | Invoke Quick Tracking while locked | [Account capture](../../android/app/src/main/java/com/timebox/android/quicktracking/QuickTrackingActivity.kt) requires unlock. S can capture while locked. Verify iPhone control opens only an authorized session. | P12 P32 · Q18 | [Unverified](evidence.md#account-and-device) |

## Shared planning and recorded time

The [repository](../../android/app/src/main/java/com/timebox/android/data/TimeboxRepository.kt) selects the write path. **Queue** means eligible planner edits after admission and bootstrap under the [sync contract](../agents/battle-plan-sync.md#coverage-and-boundaries). **Journal** means [Activity Tracking](../../android/app/src/main/java/com/timebox/android/data/ActivityRepository.kt). S has no planner queue.

| ID | Action | Expected result | Work · check | Evidence |
| --- | --- | --- | --- | --- |
| 18 | Organize Projects, Tasks and Subtasks | Restore an interrupted new Task draft on this installation. Queue on Save. Preserve hidden ordering and unrelated fields on moves. Filters follow saved assignments. Project deletion requires online confirmation and removes its Tasks. | P14 P16 · Q06 | [Matched](evidence.md#battle-plan) |
| 19 | Mark Active, block or search To Do | Queue changes. Ready to Plan excludes blocked or completed work. Pending additions cannot be scheduled. | P16 P19 · Q06 Q08 | [Matched](evidence.md#battle-plan) |
| 20 | Trash, Undo, archive and restore | Queue supported removals, Undo and Archive Completed. Browse collections, restore manually or permanently delete online. Guard Undo against a later deletion. | P14 P16 · Q06 | [Matched](evidence.md#battle-plan) |
| 21 | Select, clear, rename or merge a Task Type | Preview creates nothing. Distinguish omission, explicit null, ID and path. Queue path creation and branch rename. Fetch usage, preview merge, merge or delete online. | P04 P17 · Q07 | [Matched](evidence.md#battle-plan) |
| 22 | Change the Reporting Time Zone | Online. Regroup dates on all devices without changing elapsed time. Weeks start Monday. Recompute Today, Now Line and the planner window. | P04 P14 · Q04 | [Matched](evidence.md#battle-plan) |
| 23 | Browse, pinch, move and resize on Day | Queue grid edits from yesterday through Today + 6. Keep exact offsets through five-minute moves. Save a Plan session atomically. An overlap leaves no partial result. | P11 P18 P19 · Q08 | [Matched](evidence.md#day-and-recording) |
| 24 | Drag across midnight or edit an exact interval | Online. Both dates project one saved interval. Repeated-hour labels and skipped times preserve elapsed duration. Uncached dates and imported edits also need connectivity. | P18 P19 · Q04 Q08 | [Matched](evidence.md#day-and-recording) |
| 25 | Start, adopt, switch, stop and undo | Journal. Reconcile one continuous record across retries and app suspension. Verify no unintended gaps or duplicate Actual Blocks. | P15 P20 · Q09 | [Matched](evidence.md#day-and-recording) |
| 26 | Backdate, split, correct, remove or fill a gap | Journal. Validate boundaries and reject stale edits. Offer eligible Untracked Gaps from 15 minutes. Recording does not complete a Task. | P15 P20 · Q09 | [Matched](evidence.md#day-and-recording) |
| 27 | Plan Now or Record as planned | Online. Confirm replacement of later plans and recheck affected intervals before saving. Verify exact instants and guarded Undo against both lanes. | P20 · Q09 | [Matched](evidence.md#day-and-recording) |
| 28 | Complete, reopen, Undo and exit Focus | Follow links to a Task and plan. Keep Task Description edits separate from recording notes. Focus exit keeps tracking active. Queue eligible completion after tracking clears. Confirm future plans and reminder effects. Subtask checks leave completion explicit. | P21 P22 · Q10 | [Matched](evidence.md#day-and-recording) |
| 29 | Preview, edit, pause, resume or end a recurring series | Online. Cancel a Repeat edit independently. Verify pre-planning conflicts, Checklist Items, occurrences and quota sessions without carryover. Editing an ended series must keep it ended. | P23 · Q11 | [Matched](evidence.md#routines-and-reports) |
| 30 | Track, tick, backdate or stop a Habit | Online. Verify weekly outcomes and per-item opt-outs. Stopping preserves the recurring series. | P24 · Q11 | [Matched](evidence.md#routines-and-reports) |
| 31 | Open Chronicle, Trends and Time Goals | Online. Compare the Trends heading and Share column. Select dates independently in expanded goals and split overnight credit at reporting midnight. Calendar links open the correct Day. Corrections change range totals and goal progress. Retargeting preserves history. | P25 P26 · Q12 | [Matched](evidence.md#routines-and-reports) |
| 32 | Connect Calendar, select, import, exclude, move and disconnect | Separate online authorization. Preserve started plans and Timebox-owned fields. Failed moves preserve the original. Use mocked events. | P27 · Q13 | [Matched](evidence.md#routines-and-reports) |

## Assistant and recovery

Use [Assistant transport](../../android/app/src/main/java/com/timebox/android/ui/assistant/AssistantTransport.kt), [Day policy](../adr/0034-day-ambient-actions.md), [Quick Tracking](../quick-tracking.md) and [phone connection](../assistant.md#use-a-chatgpt-plan-on-an-android-account).

| ID | Action | Expected result | Work · check | Evidence |
| --- | --- | --- | --- | --- |
| 33 | Ask, interrupt, answer a question and resume | Online. Reset superseded text, preserve historical cards and resume the existing conversation without duplicate execution. | P30 · Q16 | [Matched](evidence.md#assistant-and-recovery) |
| 34 | Review, cancel, confirm twice or lose a reply | Reconcile local edits first. Recover server proposals by identity. Apply tracking through the journal. Verify inferred types only after authorized saves. | P31 · Q07 Q17 | [Matched](evidence.md#assistant-and-recovery) |
| 35 | Type, speak, cancel or deny microphone access | Text remains available. Typing cancels capture. Cloud and hints use separate opt-ins that reset with the account session. Never queue audio for upload. | P32 · Q18 | [Unverified](evidence.md#assistant-and-recovery) |
| 36 | Record, inspect failure and retry | Interpretation needs connectivity. Reconcile the journal before explicit retry on the originating installation and server. No automatic resubmission. | P33 · Q18 | [Matched](evidence.md#assistant-and-recovery) |
| 37 | Use the dock, answer inline and change screens | Retain questions and review context. For a single Day block snapshot, [jump to a Planned or Actual Block](../../ios/Timebox/Day/DayAnswerDock.swift), return to the answer or dismiss on the destination date. Always confirm changes overrides automatic execution. | P34 · Q16 Q17 | [Matched](evidence.md#assistant-and-recovery) |
| 38 | Adjust a Day draft, cancel, schedule and Undo | Preview leaves the plan unchanged. Limit reversible saves to authorized Day actions. Recover a lost result by run ID. | P35 · Q19 | [Matched](evidence.md#assistant-and-recovery) |
| 39 | Review external changes individually or together | Online. Filter and inspect Task history. Acknowledgement leaves the record in All changes. Check corrections on Day. | P29 · Q15 | [Matched](evidence.md#assistant-and-recovery) |
| 40 | Select a personal ChatGPT model, reconnect and disconnect | A keeps the connection per phone and account. S uses the computer connection. Verify authenticated device turns for Assistant and Quick Tracking. | P36 · Q20 | [Unverified](evidence.md#assistant-and-recovery) |

P37 rechecks all applicable rows on one candidate. P38–P40 add physical-device, performance and distribution evidence under Q21 and Q22. Keep disabled single-user differences visible when recording exclusions.
