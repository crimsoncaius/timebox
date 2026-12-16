# Battle Plan sync review and rollout

## Account build candidate, December 16, 2026

**Synthetic review only.** The opt-in account builds for [#368](https://github.com/crimsoncaius/timebox/issues/368) cover active Battle Plan and a rolling Day window. A verified account and a first snapshot are required. Local stores are [encrypted SQLite on Android](../../android/app/src/main/java/com/timebox/android/data/BattlePlanDatabase.kt) and [IndexedDB on web](../../frontend/src/features/battle-plan/plannerSync.ts). The browser requires secure context APIs, IndexedDB, Web Locks and BroadcastChannel. An origin's scripts can read its IndexedDB data. Browser storage erasure or eviction is outside the durability guarantee.

### Coverage and boundaries

- Both clients queue ordinary Task creation and detail edits, Ready to Plan, Subtask creation, rename and checks, Project creation, rename, assignment and ordering, Task ordering, completion, reopen and Undo. The original create and rename format remains replayable. The [server dispatcher](../../backend/app/services/planner_sync.py) locks observed rows and compares the changed fields, including paired deadline and blocking fields. It invokes the same services used by online clients. Completion carries the captured instant and observed running Actual identity. Undo refers to the original operation and resolves its token under the same account.
- The window spans yesterday, Today and six following dates in the Reporting Time Zone. The server loads one active Task graph, selects recurring representatives for each date and includes crossing exact intervals. An unchanged revision omits the window. The client projects ordinary Planned Block creation, movement, resize and deletion. A Plan session inside the window has one command, one transaction and one receipt containing every new Block ID. The server checks the zone, readiness, conflicts and overlap again before commit.
- Uncached dates, Archive, Trash, destructive Project actions, recurrence administration, imports, exact interval editing and Task Type administration retain online paths. Keep Activity Tracking on its journal. A projected completion does not rewrite local Actual history. Server-confirmed effects appear on reconciliation. Offline access still depends on account admission. The web build does not cache the app shell for a cold offline launch.
- Day edits share the same negative ID allocator and dependency ordering as Tasks. An upload awaiting retry blocks writes sharing its references or date. Unrelated work can continue. Review rejected edits in Battle Plan before discarding. Discarding does not undo any acknowledged server work.

### Protocol and writers

- [Account routes](../../backend/app/api/routes/battle_plan_sync.py) require an interactive account. The legacy single-user host has no sync routes. Dev retains the original snapshot and command aliases. Each accepted operation commits the domain mutation, history, receipt and owner revision together. The receipt stores an intent digest, ID mappings and applicable completion results for the lifetime of the account. Account purge cascades to these tables. Never prune receipts while a client could replay them.
- [Postgres triggers](../../backend/scripts/install_battle_plan_sync.py) cover web, Android, Assistant, MCP, imports, jobs, bulk SQL and cascades through Tasks (including Subtasks), Projects, Task Types, recurrence definitions and realizations, reporting zone, Days and Planned Blocks, including linked calendar occurrence metadata. Activity-only clock changes do not invalidate the list. A repeatable-read snapshot also runs recurrence, Trash and reporting clock maintenance. Updates to the same account revision serialize at commit.
- Each API worker uses one dedicated PostgreSQL LISTEN connection. Use a session-capable connection, not transaction pooling. Foreground clients wait up to 12 seconds on GET /sync/battle-plan/changes. A hint, timeout or resume prompts checkpoint repair. Registering a waiter before checking the current revision closes the subscription race. The wait holds no planner transaction. Notifications contain only an account ID and never authorize reads. Mutation acknowledgements never advance the snapshot checkpoint.
- Clients persist before publishing, overlay pending edits and retain rejected text for review. Both cap new admissions at 4,096 outstanding records. Android migrates the Keystore-encrypted v1 file in a transaction and removes the file after commit. The SQLite snapshot and queue have separate authenticated ciphertext. IndexedDB v2 separates the snapshot and queue in one transaction. Browser tabs share a per-account upload lock and re-read committed state on broadcast.
- Activity Tracking keeps its own journal. The Ready to Plan coordinator stays in place. Android keeps the Assistant journal barrier. Web conservatively requires a drained queue before legacy Task, Subtask or Project writes and Assistant Task confirmation or Undo. Pending Assistant Task pointers block local admission. This can block unrelated online edits. Other local title chains can drain past a rejected Task.
- Voluntary sign-out offers a choice to stay for sync or discard. Forced revocation erases local planner state on detection. Disconnected devices cannot observe revocation until they reconnect. This candidate offers no recovery after mandatory erasure. Review the policy with [#352](https://github.com/crimsoncaius/timebox/issues/352) and [#353](https://github.com/crimsoncaius/timebox/issues/353) before any real account writes.

### Reproduce the shared review

Use the disposable Postgres server on 18055 in [Run the proof](#run-the-proof). To avoid another review on 18054, start the proxy with `TIMEBOX_PROXY_PORT=18154` and pass `-PdevApiPort=18154` to every Dev Gradle invocation. Use the same proxy on web. From the repository root run the following in a separate terminal.

```sh
cd frontend
VITE_API_PROXY_TARGET=http://127.0.0.1:18154 VITE_BATTLE_PLAN_SYNC=1 VITE_BATTLE_PLAN_WRITES=1 \
  VITE_SUPABASE_URL=http://127.0.0.1:15179/api VITE_SUPABASE_PUBLISHABLE_KEY=sb_publishable_dev_accounts \
  npm run dev -- --host 127.0.0.1 --port 15179 --mode multi-user
```

Open http://127.0.0.1:15179/dev-sync.html and choose Alice. Use a separate browser profile for Bob. The helper only runs on the loopback Vite dev server. Run `node scripts/verify-planner-sync.mjs` from the repository root with the proxy healthy. The test uses fresh Chromium contexts, intentionally revokes synthetic Bob's sessions, and writes screenshots, accessibility output and API evidence under `artifacts/sync369/web`. Use `bench migrateEncryptedQueue` with the Android harness below. To test both directions, rename the same ordinary Task on web, observe it on Android, rename it there and check the web row and `client list`.

Run `node scripts/verify-planner-window.mjs` with a healthy proxy. It creates a synthetic Project, pauses sync traffic in Chromium, edits a Task, places it from Ready to Plan, resizes through the store, reloads and drops the create reply. It verifies the final interval through the Day API, completes the Task in the UI and checks that Undo restores the block. It uses the Vite module URL and requires a Dev server.

For Android, use the harness below on Alice with a fresh fixture and unique titles. Run `client paused`, then `bench planning -e title Summit`. Restore `client healthy` and run `bench planning -e title Summit -e verify true -e settle true` in a new process. Repeat with `bench multiDay -e title Alpine` and its verification invocation. Use `-e minute 885` on both invocations to choose a different empty slot. Always restore the proxy to healthy. The harness exercises repository and store methods on the device. Check the rendered Day and Task Detail separately.

### Evidence and release gates

- The expanded Postgres suite checks duplicate delivery, stale edits and ordering, disjoint edits, wrong zone, isolation, invalid overlapping sessions, atomic two-day placement and completion Undo. On a synthetic account with 43 active Tasks and 40 Subtasks, the eight-day response was 64,328 bytes and 45 SQL statements. The earlier Task-only response was 59,999 bytes and 28 statements. An unchanged checkpoint returned 485 bytes and 18 statements. This is the initial window choice pending larger accounts and usage measurements.
- Chromium verified offline Task details, checked Subtask, Project assignment, Ready to Plan placement, reload, dropped reply, completion and Undo. Pixel 9 API 37 verified a dependent chain with a resized block and a two-date session with completion and Undo through separate app processes. The web-created block appeared on the Android Day timeline. These checks use synthetic accounts.
- The following latency figures are historical measurements on the title-only build. Remeasure after expanding the projection.
- Passed on disposable Postgres and Pixel 9 API 37. A create and two renames survived restart before send and after a lost create reply. The delayed chain reconciled once. With three-second replies the two rename saves took 88.6 and 68.1 ms and creation took 176.5 ms. A queued chain drained under an APK with admissions disabled and a new edit was refused. The migration check recovered a queued record with 2.5 MB of snapshot data, updated the queue, reopened and erased it. Alice → Bob → Alice stayed isolated.
- Fifty ordinary API edits to an open Android client measured 83.7 ms median and 99.7 ms p95 from before PATCH to a usable title. This is a loopback propagation measurement. The small delayed sample is not a percentile series. Historical interaction figures below describe earlier builds.
- Chromium passed two-tab create and rename, reload with three queued edits through a v1-to-v2 upgrade, failed local storage with draft retained, lost reply, independent API edit, stale rename with explicit discard, isolation and forced revocation. An Android-created Task was renamed on web and then Android, with the other foreground client updating both times. No production or real identity data was used.

### Rollout order and rollback

1. **Hold production.** [Account initiative #343](https://github.com/crimsoncaius/timebox/issues/343) still has open migration, independent security, two real staging accounts, cutover and owner-trial gates (#363–367). Coordinate with the account integration branch. Require explicit master merge and separate release authorization. No invitations or production migration during this review.
2. On a backed-up, converted staging copy only, use the migration role with `TIMEBOX_SYNC_MIGRATION_URL` and run `python -m scripts.install_battle_plan_sync` once from backend. This is an additive account-only migration after ownership conversion. For an existing title-only pilot use `python -m scripts.install_battle_plan_sync --upgrade-title-sync` instead, with a migration role able to assume the planner role. This adds the calendar trigger, updates invalidation and advances checkpoints without replacing receipts. Repeating the upgrade leaves an upgraded schema unchanged. Verify forced RLS, triggers and account purge. Rehearse restore with queues quarantined. A database restore that loses receipts must block replay until affected devices are reconciled.
3. Enable `TIMEBOX_BATTLE_PLAN_SYNC=1` on the account API first. Keep `TIMEBOX_BATTLE_PLAN_WRITES=0`. Hosted startup validates policies and triggers. Enable `VITE_BATTLE_PLAN_SYNC=1` on a multi-user web build or `-PaccountBattlePlanSync=true` on a configured account APK. Exercise reads and existing clients with synthetic data before admitting writes. Drain mode refuses new covered edits. It is unsuitable for a general release.
4. After approval, qualify one client at a time in an owner-only deployment. Local writes require the server setting `TIMEBOX_BATTLE_PLAN_WRITES=1` plus `VITE_BATTLE_PLAN_WRITES=1` or `-PbattlePlanWrites=true`. Monitor latency, receipt growth, queue age, conflicts, retry rates, database load, background activity and battery without logging planner content. Stop admissions on isolation, duplicate effects, data loss or latency regressions.
5. **Rollback rehearsal.** Turn off server write admissions first and deploy drain-only clients. An offline client learns the switch on its next snapshot. Keep sync routes, migration, triggers, mappings and receipts intact. Check every participating device for pending and rejected changes. Resolve uncertainty by receipt or identical replay. Never downgrade a queued client to a file-only or online-only build. Return to legacy clients only after all participating stores drain and server state is verified.
6. **Still open.** Agree erasure and recovery policy, test real OAuth, cross-worker failover, backup restore, long-offline clients, large accounts, mapping retention, storage exhaustion and physical-device budgets. Qualify all Assistant, MCP and tracking overlaps. Exercise both directions on long-lived clients, all readiness and completion race cases, daylight-saving transitions, midnight while offline, large overlapping plans and upgrade rollback with active queues. History and the other #368 surfaces remain outside the local working set. Rerun the full performance matrix and release tests before widening scope.

---

## Historical Dev proof (#369)

Can someone create a Task, rename it twice and keep editing it without waiting for a server reply? This proof covers active Battle Plan and Task Detail, title-only creation of ordinary Tasks and title-only renames. Other changes use their existing online routes. See [ADR 0032](../adr/0032-local-first-planner-sync.md) and [the budgets in #368](https://github.com/crimsoncaius/timebox/issues/368).

## Decision, December 13, 2026

**Keep this in Dev.** The latest title survived restart, a lost reply and both reply orders. A successful server response is no longer required to save or reopen a title after bootstrap. In the first sync build, even with sync paused, p95 was 263 ms to open Task Detail and 204 ms to save a rename. The rendering and persistence pass below compares against that sync implementation, not the original online app.

The client polls while foregrounded, roughly once per second. Resume, a reporting date change or a snapshot age of one minute forces a full read. The encrypted account file rewrites the whole projection and queue. Before rollout, bound polling and storage costs, define receipt and ID mapping retention, test schema upgrades with queued edits, and resolve erasure versus recovery with #352 and #353. Explicit sign-out requires resolving or discarding outstanding work. Revocation clears the store. This proof does not promise recovery across sign-out or launch without authentication.

### Rendering and persistence

**A saved title became actionable 92 ms sooner at p95.** Task Detail opened 173 ms sooner at p95. Both improved in all five paired runs. This comparison uses two sync-enabled Dev builds on the same Pixel 9 API 37 emulator with Alice's three sample Tasks. The proxy, data, test APK and account stayed fixed. Each pair ran the previous build first, then the optimized one. Each install started a fresh instrumented process and ran ten iterations. The numbers include the first interaction in each process.

| Interaction | p95 goal | Previous sync | Optimized sync |
| --- | ---: | ---: | ---: |
| Day to Battle Plan | <100 | 73.4 / 102.2 | 70.1 / 106.6 |
| Open Task Detail | <100 | 217.7 / 301.3 | 72.9 / 128.5 |
| Title input | <50 | 29.6 / 76.0 | 35.3 / 58.7 |
| Save rename | <100 | 137.5 / 182.6 | 48.3 / 90.6 |
| Warm resume | <200 | 23.4 / 50.7 | 20.0 / 36.7 |
| Filter | <100 | 46.7 / 78.4 | 47.2 / 70.5 |

Each cell reports nearest-rank p50 / p95 in milliseconds from 100 inputs and saves and 50 samples for each other action per build. The runner checks Compose controls on frame callbacks. It does not measure touch-to-pixel latency, keyboard appearance or when a fade reaches full opacity. It stops timing a save when the editor is gone and the new title is actionable. Five process starts per build are too few to reassess cold restore.

The first Task Detail open took 104 to 141 ms in the optimized runs. The other 45 opens had a p95 of 97.6 ms. Return navigation p95 rose 4.4 ms and median input rose 5.7 ms. Neither change establishes a speedup. These results don't cover large accounts or physical devices.

The optimized build also ran one 50-iteration session per fault profile. With three-second replies, open and save p95 were 83.8 and 92.8 ms. **That run measured local queuing under cancellation.** Each iteration backgrounded the app, often before a reply arrived. The proxy saw 36 POSTs for the operation at revision 809. With sync paused, open and save p95 were 81.9 and 86.8 ms. These runs had only one first open each, so don't compare them directly to the five-process runs. All 100 edits per profile reconciled after restoring healthy sync and restarting. Server revision advanced from 808 to 908 to 1008. The paused file went from 19,239 bytes to 1,125 after drain. Raw samples are in `artifacts/sync369/perf/{prior,optimized,delay,paused}.log` locally.

The first trace put the local Task lookup at 0–1 ms. The editor opened four Android windows including the activity. Task Detail now loads the local row on tap. The navigation dialog hosts the expanded sheet and its text editor, so only two windows are needed. The editor keeps its own focus and Back handling. A hidden sheet cannot receive a swipe while the text editor is open. Ordinary builds still use the modal sheet and separate editor dialog.

A clean rename writes the encrypted sync record once before delivery. The editor waits for that write. If the write fails, the attempted title stays available and the client tries to retain a recovery draft. A pre-existing draft or an uncertain read still takes the recovery path. The client also skips saving an unchanged composer draft again on Add.

The stored operation already fixes the operation ID, title, observed title and local identity. The only missing value for a dependent rename is the server ID. Delivery waits for the persisted mapping, which cannot change, and builds the request without another write. Older records with a frozen command use it verbatim. A full snapshot that did not ask about a newly queued create must wait for a correlated read. Receipt and snapshot writes still happen separately from acceptance.

The optimized build passed 581 Dev and 580 Debug unit tests, including 14 sync cases per variant. On the emulator, a create and two renames survived a restart before delivery. With admissions disabled, Task 13 drained to `Swift final`. A rejected rename kept the typed title until explicit discard. After a dropped create reply, retry returned the same Task 14 and revision 1013. Both renames reached `Quick final` by 1015. With delayed replies Task 15 stayed editable and reached `Rapid final` at 1019. Those three local creates took 174, 144 and 201 ms respectively. These are individual checks, not a create benchmark.

### Follow-up checks

**The review build met the rename target, but not the first-open or input targets.** Five fresh processes ran ten healthy iterations each without reinstalling. All 100 commands had distinct operation IDs and advanced the revision from 1096 to 1196. All 842 logged requests in this interval returned 200. This is a budget check on a three-Task account, not another paired comparison.

| Interaction | Samples | Pooled p50 / p95 (ms) | Range of run p95s (ms) |
| --- | ---: | ---: | ---: |
| Day to Battle Plan | 50 | 74.6 / 98.7 | 84.1 to 130.3 |
| Open Task Detail | 50 | 71.9 / 121.4 | 118.6 to 136.4 |
| Title input | 100 | 33.8 / 59.4 | 45.4 to 60.1 |
| Save rename | 100 | 50.3 / 89.1 | 79.9 to 103.8 |
| Warm resume | 50 | 20.2 / 43.1 | 32.1 to 75.0 |
| Filter | 50 | 48.6 / 77.7 | 62.2 to 82.0 |

Only the first detail open in each process exceeded 100 ms. The other 45 opens had a p95 of 86.3 ms. Of 100 saves, 98 finished under 100 ms. The release decision still needs physical-device and large-account measurements. See `artifacts/sync369/perf/{check,check-audit}.log` and `artifacts/sync369/network.jsonl` lines 16457 to 17298.

The paired runs predate the following corrections. The app uses its normal navigation fade again. Skipping it did not show a repeatable improvement. Android now sizes the Dev route dialog to the whole window, including the system bars. The editor no longer exposes the microphone button behind it. On the Pixel, Back returned to detail and a downward swipe on the handle returned to Battle Plan. See `artifacts/sync369/perf/{confirmed-editor.png,confirmed-board.png,confirmed-swipe.log}`.

Pausing stops polling and blocks new commands, but lets a command in flight finish. Leaving the account still cancels the worker. Resume forces a full snapshot. With the proxy delaying replies by three seconds, two ten-iteration tests each saved 20 edits. The uninterrupted run received a snapshot covering revision 1027 between two command replies. The pause/resume run sent five different commands under delay without repeating one in that process. Restarting to drain replayed revision 1051 once. Both queues drained, ending at revision 1066. These are fault checks, not paired speed comparisons.

The proxy sent the covering snapshot first for Task 16 and command replies first for Task 17. After a dropped reply, Task 18 kept the same ID and revision 1075 on replay. Trashing it during another rename preserved the attempted text for review while Task 19 synced. Replaying each command twice produced one Task 20. Switching to Bob and back with delayed snapshots showed only the active account's rows. See `artifacts/sync369/network.jsonl` from line 15802 and `artifacts/sync369/perf/{foreground-delay,bounce-delay,echo-new,ack-new,restart-new,conflict-new,replay-new,accounts-new}.log`.

In a separate diagnostic run, the first detail click handler, including local lookup and navigation, took 1.5 ms. The first frame callback arrived about 107 ms after the click and scanning its controls took 4.7 ms. The slowest of ten title inputs took 85 ms, with 0.2 ms in the handler and about 81 ms until the next observed frame. Two profiled creates spent at most 1.1 ms in the Add handler and took 127 and 164 ms to show an actionable row. These traces narrow the gaps to the interval after dispatch. They don't separate scheduling, composition, drawing or asynchronous storage, or explain the input median increase. See `artifacts/sync369/perf/{complete-profile-frames,recovery-frames}.log`.

The final unit reports show 582 Dev and 581 Debug passes, including 15 sync cases in each. With delivery paused, a new Task and two renames survived process restart. The server still showed only the sample rows until delivery resumed, then showed one Task 21 with the final title. See `artifacts/sync369/perf/{counts-followup,paused-chain-new,paused-restart-new,paused-check-drain}.log`.

### Original interaction timings

Timebox Dev 0.1.0 on the same Pixel 9 API 37 emulator, original `01dc7c75` versus `-PbattlePlanSync=true`. Alice had three active Tasks, no Projects, one Task Type and one Planned Block. All times are nearest-rank p50 / p95 in milliseconds. The delay profile held covered replies for three seconds. Paused returned 503 for covered requests after initial admission and bootstrap. Authentication remained available.

| Interaction | p95 target | Original healthy | Sync healthy | Sync delayed | Sync paused |
| --- | ---: | ---: | ---: | ---: | ---: |
| Day to Battle Plan | <100 | 73.6 / 101.8 | 71.0 / 115.4 | 68.1 / 100.6 | 68.3 / 115.5 |
| Open Task Detail | <100 | 761.7 / 831.8 | 217.7 / 272.1 | 223.5 / 412.2 | 205.2 / 262.8 |
| Title input | <50 | 12.1 / 89.0 | 36.3 / 74.6 | 22.3 / 77.2 | 18.9 / 72.1 |
| Save rename | <100 | 625.4 / 711.2 | 136.1 / 197.1 | 135.7 / 320.6 | 126.4 / 204.2 |
| Warm resume | <200 | 23.3 / 51.9 | 25.3 / 43.8 | 22.4 / 62.3 | 22.2 / 51.0 |
| Filter | <100 | 49.3 / 77.5 | 47.4 / 79.6 | 50.2 / 82.2 | 44.8 / 56.7 |
| Cold restore after admission | <500 | 328.3 / 546.4 | 243.8 / 541.3 | 219.5 / 242.2 | 332.6 / 555.9 |
| Launch including authentication | n/a | 1381.0 / 1464.5 | 1316.8 / 1428.7 | 1292.8 / 1381.5 | 1394.3 / 1546.4 |

Filtering and resume met their targets in every profile. Return navigation got slightly slower on healthy networking. Cold restore missed on healthy and paused runs. The faster delayed run is not evidence that latency improves startup. Healthy foreground propagation met the 2 s target at 1050.3 / 1082.8 ms over 50 independent edits. The device measured from **before** the second client's ordinary PATCH to the visible title on the same monotonic clock, an upper bound on commit-to-display time. Two edits made while the activity was stopped appeared on resume without manual refresh.

The runner repeated Day, Battle Plan, detail, two renames, close and background/resume 50 times, then applied and cleared High priority 50 times. Input and save each have 100 samples per profile. Other table rows have 50 each. Create was checked in fault scenarios, not as a separate percentile series. The test invokes Compose semantics actions and checks for loaded text and usable controls on frame callbacks, not physical touch or display pixels. Save ends once the editor closes and the new title is actionable. Each cold run starts a fresh instrumented process. Launch starts at `startActivitySync`, excluding OS process and instrumentation startup. Restore starts when the verified account planner is available. Both end on populated Battle Plan after tab navigation.

The original UI and API measurements used the original server directly. Cold baseline used the original APK through the healthy proxy against the legacy routes. Candidate interaction measurements preceded a fix for clearing an ordinary edit draft after a local create. The final build passed the delayed create and rename journey again. No interaction failed in the completed series. Two harness failures are excluded. A stale control interrupted a paused run after 18 iterations. All 36 edits drained on restart (revision 154 to 190). The original APK could not load the combined runner. Separating the timing and recovery classes fixed discovery before collecting the cold baseline.

### Cost and redacted evidence

The independent loopback client made 50 measurements per read with no failures. Three parallel legacy reads took 26.92 / 29.68 ms and 3,394 bytes combined. A full snapshot took 21.03 / 24.59 ms and 3,272 bytes. An unchanged poll took 11.66 / 14.92 ms and 186 bytes. In the PostgreSQL fixture with 43 Tasks, 40 Subtasks and one requested receipt, full and unchanged reads used 27 and 17 SQL statements and 59,933 and 419 bytes respectively.

- **Idle foreground, 20 seconds:** 19 unchanged snapshots, 3,572 response bytes, no other requests. This short window excludes the periodic full refresh.
- **Healthy active, 120 seconds:** 736 requests and 909,841 uncompressed response bytes across the app. Of these, 166 snapshots used 506,128 bytes and 100 commands used 8,200 bytes. Other surfaces still request Tasks and Task Types.
- **Paused active, 111 seconds:** the proxy blocked 105 snapshots, 54 command attempts, 52 Task reads and 155 Task Type reads. No covered request succeeded. The encrypted file reached 19,241 bytes for 100 edits and fell to 979 bytes after restart and drain. Server revision advanced from 190 to 290.

The following traces pair device checks with proxy events and independent server reads. IDs and revisions are from the disposable fixture, not required values on a fresh run.

| Fault | Device and server result |
| --- | --- |
| Three-second replies | Create took 168 ms and renames took 132 and 154 ms. One editable `Slow final` mapped to Task 5 at revisions 491 to 493. The final build repeated the journey in 212, 157 and 139 ms with one `Check final` (Task 12). |
| Echo first | The snapshot carried Task 6's create receipt at revision 495 about 2.69 s before the command reply. Both renames converged at 497 without a second row. |
| Reply first | Task 7 replies at 499, 500 and 501 preceded a stale 498 snapshot. The latest title stayed editable until snapshot 501 covered all three receipts. |
| Restart and disable admissions | `Unsent final` reopened from 1,688 bytes before the server had a row. With writes disabled, revisions 505 to 507 drained to one Task 8. `Must not send` was refused. |
| Lost reply | Create `4dafb41e…` committed Task 9 at 509. The proxy returned 504 and blocked snapshots. Restart replay returned the same ID and revision. Revisions 510 and 511 left one `Lost final`. |
| Remote Trash | Trash at 512 won over a held rename of Task 9. The 409 preserved `Attempted rename` in Review until explicit discard. No recreation. Task 10 reached `Unrelated final` at 515. |
| Duplicate delivery | Repeating all three commands on Task 11 returned identical receipts at 516 to 518. Reusing each ID for changed intent failed. PostgreSQL tests also check exactly three history effects. |
| Delayed account switch | Alice, Bob and Alice saw their own rows at revisions 504, 2 and 504 respectively. Retired projections were empty. |

Android unit suites passed (578 Dev, 577 Debug), including 11 sync cases. These cover failed storage before dispatch and after commit, interrupted reconciliation, expired checkpoints, reporting midnight, retired accounts and overlapping writes. Seven disposable PostgreSQL tests and 136 focused backend regression tests passed. The full backend suite stalled and was stopped. It is not counted as passing.

## Run the proof

Use the [Dev prerequisites](../../android/README.md#local-accounts-without-google-353) and the [assigned T3 device](t3-devices.md). Use synthetic accounts only. Check that both loopback ports are free. Never stop another review's server. Start these processes in separate terminals from the repository root. Leave both running across restarts. Stopping the first destroys its PostgreSQL database and sessions.

```sh
cd backend
TIMEBOX_BATTLE_PLAN_SYNC=1 .venv/bin/python -c 'from scripts import dev_accounts as dev; dev.API_PORT=18055; dev.main()'
```

```sh
mkdir -p artifacts/sync369
backend/.venv/bin/python scripts/review-battle-plan.py healthy
backend/.venv/bin/python scripts/review-battle-plan.py proxy > artifacts/sync369/network.jsonl
```

The emulator uses port 18054. The independent client goes directly to 18055. The proxy logs status, timing, uncompressed response bytes, revision, receipt count, Task ID and abbreviated operation ID, not credentials or titles. It substitutes HTTP 503 when paused and 504 for a lost reply. Authentication stays online.

```sh
(cd android && ./gradlew -PbattlePlanSync=true -PbattlePlanBenchmark=true :app:assembleDev :app:assembleDevAndroidTest)
```

Install `android/app/build/outputs/apk/dev/app-dev.apk` with the bound `agent-device` command, open `com.timebox.android.issue353.dev`, sign in as Alice and wait for the three sample Tasks in Battle Plan. Never distribute this APK. Set `SERIAL` to the assigned emulator serial. Run from the repository root:

```sh
adb -s "$SERIAL" install -r android/app/build/outputs/apk/androidTest/dev/app-dev-androidTest.apk
client() { backend/.venv/bin/python scripts/review-battle-plan.py "$@"; }
bench() {
  local spec=$1
  local suite=BattlePlanRecovery
  case "$spec" in cold|propagation|admittedPlanner) suite=BattlePlanBenchmark ;; esac
  shift
  adb -s "$SERIAL" shell am instrument -w -e class "com.timebox.android.$suite#$spec" "$@" \
    com.timebox.android.issue353.dev.test/androidx.test.runner.AndroidJUnitRunner
}
client candidate
for profile in healthy delay paused; do
  client "$profile"
  bench admittedPlanner | tee "artifacts/sync369/$profile-ui.log"
  client healthy
  bench drain
  client "$profile"
  for count in {1..50}; do bench cold; done > "artifacts/sync369/$profile-cold.log"
done
client healthy
bench propagation | tee artifacts/sync369/healthy-propagation.log
bench propagation -e background true -e samples 2
client ack
bench switchAccounts
client healthy
client summarize artifacts/sync369/*-ui.log artifacts/sync369/*-cold.log artifacts/sync369/healthy-propagation.log
```

Each invocation starts a new instrumented process. Check `OK (1 test)` in the output, not just the shell status. The fixture expects Alice's original titles, no filters and the sample rows in view. For the baseline install the original Dev APK with the same test APK and run `client baseline`, `bench admittedPlanner` and `bench cold` on healthy networking. The original does not have a sync store or support `drain`.

For the rendering comparison use two **sync-enabled** Dev builds. Keep the test APK, server, account and emulator fixed. With `client healthy`, alternate the pre-optimization and optimized builds for five pairs. For each install use the assigned T3 command, then `bench admittedPlanner -e samples 10`. Save each run in its own log. Check `client list` for the original three rows after each run. Pool the raw samples for each build, not the per-run percentiles:

```sh
for build in prior optimized; do
  cat artifacts/sync369/perf/"$build"-[1-5].log > "artifacts/sync369/perf/$build.log"
  client summarize "artifacts/sync369/perf/$build.log"
done
```

For diagnosis only, add `-e profile true` and inspect `adb -s "$SERIAL" logcat -d -s PlannerFrames:I -v raw`. It records action dispatch time, frame callbacks, window and Compose heights, and semantics scan cost without recording entered text. Leave profiling off for comparisons.

To isolate delayed delivery from lifecycle changes, run `client delay` and `bench admittedPlanner -e samples 10 -e foregroundOnly true`. This skips the background/resume step and its timing. Run `client healthy`, `bench drain` and `client list`. Repeat without `-e foregroundOnly true`. Compare operation IDs within each process separately from retries during drain. Check the proxy's `sent` timestamps for interleaved snapshots with receipts.

### Faults and rollback

Use a fresh one-word prefix per chain. Check `client list` after each case. Move just the new synthetic row to Trash with `client trash --task ID` before the next case so the viewport stays comparable. Never remove the sample rows.

- **Three seconds of latency:** `client delay`, then `bench chain -e title Slow -e settle true`. Require one editable `Slow final`, both before and after reconciliation. Repeat with `client echo` (delay command replies) and `client ack` (delay snapshots). Inspect `sent` in the trace, not request start order.
- **Before send:** `client paused`, `bench chain -e title Unsent`, then `bench chain -e title Unsent -e verify true`. The client shows `Unsent final` after restart while the server still has only the sample Tasks.
- **Drain:** while paused, rebuild with `-PbattlePlanSync=true -PbattlePlanWrites=false :app:assembleDev` and install over the existing APK without clearing data. Run `client healthy`, `bench drain` and `bench rejectedRename`. The accepted work drains, but a new rename stays open with an error. The test checks Keep editing and explicit discard. Run `bench drain -e disabled true` to check admission of a new Task. Expect one `Unsent final` and no `Must not send`. Discard the unsent test draft and reinstall the enabled build. Do not disable sync itself until queued work and conflicts are resolved.
- **After commit:** `client drop`, then `bench chain -e title Lost`. The server shows `Lost`, not the two later edits. Run `client healthy` and `bench chain -e title Lost -e verify true -e settle true`. Require the same ID with `Lost final`. Leave it for the next case.
- **Concurrent Trash:** `client hold`, then `bench queueRename -e title "'Lost final'"`. Trash that server ID independently. Run `bench chain -e title Unrelated`, `client healthy`, `bench drain -e conflict true`. The test opens Review, checks `Attempted rename` and explicitly discards it. Only `Unrelated final` should remain beyond the original rows.
- **Duplicate commands:** `client replay` posts each command twice, checks receipt equality and rejects changed intent. `client list --profile bob` should show only Bob's reading list.

For a manual check, use `client rename --task 1 --title 'Remote change'` while looking at Battle Plan, then restore `Draft weekly plan`. No pull-to-refresh is needed. Always finish with `client healthy`.

## Automated checks

```sh
(cd android && ./gradlew -PbattlePlanSync=true :app:testDevUnitTest :app:testDebugUnitTest)
(cd backend && TIMEBOX_BATTLE_PLAN_POSTGRES=1 .venv/bin/python -m pytest -q tests/test_dev_battle_plan_sync.py -rP)
(cd backend && .venv/bin/python -m pytest -q tests/test_dev_accounts.py tests/test_battle_plan_api.py tests/test_recurrence.py tests/test_task_types_api.py)
```
