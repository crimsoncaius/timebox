# Battle Plan sync review and rollout

## Production status, December 21, 2026

**Planner sync is live in owner-only production.** The [account cutover](https://github.com/crimsoncaius/timebox/issues/366) completed December 13. The [owner trial](https://github.com/crimsoncaius/timebox/issues/367) remains open. Invitations require separate approval.

Railway recorded 11 HTTP 200 responses to `POST /sync/battle-plan/commands` on December 20 (Singapore time). A retry can return a saved receipt, so request counts do not measure distinct edits. The production web build loads planner sync, and snapshot and change requests returned 200 on December 21.

When checking traffic, query each Railway API deployment that served the interval. A time filter alone only searches the selected deployment. Snapshots and change checks can run without edits. Activity Tracking uses `/activity/commands` and MCP uses `/mcp`.

## Account build coverage, December 18, 2026

**Account builds default to sync.** The account builds for [#368](https://github.com/crimsoncaius/timebox/issues/368) cover active Battle Plan and a rolling Day window. A verified account and a first snapshot are required. Local stores are [encrypted SQLite on Android](../../android/app/src/main/java/com/timebox/android/data/BattlePlanDatabase.kt) and [IndexedDB on web](../../frontend/src/features/battle-plan/plannerSync.ts). The browser requires secure context APIs, IndexedDB, Web Locks and BroadcastChannel. An origin's scripts can read its IndexedDB data. Browser storage erasure or eviction is outside the durability guarantee.

### Defaults and emergency controls

Dev, Google Review and configured account builds on Android, multi-user web and the account API default to sync with local admissions enabled. Single-user clients and the legacy API stay on their existing contract. Account startup requires the converted database and [sync installation](#rollout-order-and-rollback). A missing schema blocks startup. Never deploy a new default-on client against an unprepared API.

| Scope | Pause new local saves and keep delivering | Disable after all stores drain |
| --- | --- | --- |
| Account or Dev API | `TIMEBOX_BATTLE_PLAN_WRITES=0` | `TIMEBOX_BATTLE_PLAN_SYNC=0` |
| Multi-user web build | `VITE_BATTLE_PLAN_WRITES=0` | `VITE_BATTLE_PLAN_SYNC=0` |
| Android accounts and Review | `-PbattlePlanWrites=false` | `-PaccountBattlePlanSync=false` |
| Android Dev | `-PbattlePlanWrites=false` | `-PbattlePlanSync=false` |

Release operators must explicitly pause admissions for a read-only rehearsal. Build settings require a rebuild. An API pause reaches disconnected clients on their next successful snapshot. A pause preserves replay and does not revoke existing clients.

### Coverage and boundaries

- Both clients queue ordinary Task creation and detail edits, Ready to Plan, Subtask creation, rename and checks, Project creation, rename, assignment and ordering, Task ordering, completion, reopen and Undo. The original create and rename format remains replayable. The [server dispatcher](../../backend/app/services/planner_sync.py) locks observed rows and compares the changed fields, including paired deadline and blocking fields. It invokes the same services used by online clients. Completion carries the captured instant and observed running Actual identity. Undo refers to the original operation and resolves its token under the same account.
- The window spans yesterday, Today and six following dates in the Reporting Time Zone. The server loads one active Task graph, selects recurring representatives for each date and includes crossing exact intervals. An unchanged revision omits the window. The client projects ordinary Planned Block creation, movement, resize and deletion. A Plan session inside the window has one command, one transaction and one receipt containing every new Block ID. The server checks the zone, readiness, conflicts and overlap again before commit.
- Task Type path creation and branch rename use the same queue. Each new ancestor gets a provisional ID. Rename verifies the observed descendant set before applying the branch change. Usage counts, merge previews, merges and cascading deletes require the server.
- Archive Completed checks the whole selection under lock. Moving active Tasks and Subtasks to Trash is replayable. Undo references the original deletion receipt and rejects a subsequent deletion. Pending pairs cancel in the local view. Once removal is confirmed, restoration waits for the refreshed row. Focus uses planner commands for ordinary Task completion and Subtask checks. A Focus check may include the title the person saw in `expected.title`. A rename before delivery then sends the check to review. Requests with only `expected.checked` keep working. Deploy the server before clients that send the title, because older servers reject the extra field.
- Browsing Archive or Trash, manual recovery from these collections, permanent deletion, destructive Project actions, recurrence administration, habits, goals, imports, uncached dates and exact interval editing retain online paths. Connected changes that can affect the planner wait for outstanding work to clear or ask the user to resolve it first. Keep Activity Tracking on its journal. A projected completion does not rewrite local Actual history. Server-confirmed effects appear on reconciliation. Offline access still depends on account admission. The web build does not cache the app shell for a cold offline launch.
- Day edits share the same negative ID allocator and dependency ordering as Tasks. An upload awaiting retry blocks writes sharing its references or date. Unrelated work can continue. Review rejected edits in Battle Plan before discarding. Discarding does not undo any acknowledged server work.

### Queued completion after Reopen or Undo

Web, Android and iOS save the Task's `completion_generation` with the observed status and completion instant. Leaving Done advances this counter even when Undo restores the previous fields. A title or description edit leaves it unchanged. The server checks the original expectation under the Task lock before changing any plans, reminders or tracking. A retry of an accepted operation still returns its receipt.

Apply [migration 057](../../backend/alembic/versions/057_completion_generation.py) and deploy the API before releasing clients. Preserve the expectations in existing queues. An older command without a generation can still apply on a first cycle. Evidence of an intervening cycle sends it to review, including a Reopen or Completion Undo recorded before migration.

To check [#479](https://github.com/crimsoncaius/timebox/issues/479), pause planner sync on one client and complete a Task. On a connected client, complete it, reopen it and save a new Planned Block with a note and a reminder. Restart the first client and reconnect. Check the attempted change in review, then reload both clients and read the Task and Day through the API. The Task should stay open with the saved block, note and reminder. Repeat with Undo in place of Reopen. The [Postgres tests](../../backend/tests/test_dev_battle_plan_sync.py) cover both paths with a device clock 50 seconds ahead.

### Pending Undo and rejected changes

A completion Undo carries `restored`: the blocked state and reason, Ready to Plan and the reminder from before completion. Web, Android and iOS show these while the Undo waits, so the next edit expects the values the server will restore. The server ignores `restored` and restores its own record. An Undo queued by an older client has no `restored` and still shows an unblocked Task until it syncs. Future Planned Blocks removed by a saved completion reappear after the Undo syncs.

Reopening a Task withdraws its completion Undo. Each client also refuses to queue an Undo when the Task is no longer completed.

Review names the Task, the requested change and its current state for completion, Reopen, Undo, Subtask checks and Trash. The wording is shared by [web](../../frontend/src/features/battle-plan/plannerReview.ts), [Android](../../android/app/src/main/java/com/timebox/android/data/PlannerReview.kt) and [iOS](../../ios/TimeboxCore/Sources/TimeboxCore/PlannerReview.swift). Change them together.

To check [#480](https://github.com/crimsoncaius/timebox/issues/480) and [#508](https://github.com/crimsoncaius/timebox/issues/508):

1. Pause sync on one client and add the first deadline to a Task. Save a different deadline on another client, then reconnect. The server returns 409, the first client asks for review and the saved deadline stays.
2. Complete a blocked Task with a reason and let it sync. Pause sync, choose Undo and check that the Task is still blocked with its reason. Edit the reason, reconnect and check that both changes save.

### Follow-ups to new records and edits beside a conflict

A client guesses the position of a new Task and the Task Type a new Task or Planned Block will inherit. The receipt for a create or plan returns the saved values in `result.created`, in the same order as the new IDs. Android and iOS put them into the expected fields of the next queued edit, up to the first edit that sets the field itself. They never copy these values from a snapshot, which could hide another device's change. An older API omits `result.created` and leaves the original expectation, so deploy the API before the apps. Web does not use these values yet.

When the server rejects an edit, Android and iOS also send to review any later edit of the same record, a Subtask added to it, and work that needs a record the rejected edit would have created. A shared Project, Task Type, linked Task or date is not enough. Task order is separate from Task details, so a stale move leaves a rename in the queue. The server still checks the expected fields of everything that stays queued.

Check these with planner sync paused on one phone, then reconnect and read the result from a second client.

- [#477](https://github.com/crimsoncaius/timebox/issues/477): move a Task to a Project and create another Task there. Move only the first Task elsewhere from the second client. Only that move should need review.
- [#481](https://github.com/crimsoncaius/timebox/issues/481): sync the last To Do Task into Trash first. Create a Task, move it to Active or to the top and rename a different Task. All three changes should save.
- [#482](https://github.com/crimsoncaius/timebox/issues/482): create a Planned Block with a new Task Type, reopen it and check that the type is shown, then add a note. Repeat and delete the block instead. The note should save and the deleted block should stay gone.

The [Android](../../android/app/src/test/java/com/timebox/android/data/PlannerReplayTest.kt) and [iOS](../../ios/TimeboxCore/Tests/TimeboxCoreTests/PlannerJournalTests.swift) journal tests use the same cases. The [live iOS test](../../ios/TimeboxCore/Tests/TimeboxCoreTests/PlannerFixtureTests.swift) replays all three against a disposable server.

### Protocol and writers

- [Account routes](../../backend/app/api/routes/battle_plan_sync.py) require an interactive account. The legacy single-user host has no sync routes. Dev retains the original snapshot and command aliases. Each accepted operation commits the domain mutation, history, receipt and owner revision together. The receipt stores an intent digest, ID mappings, server-chosen values of new records and applicable completion results for the lifetime of the account. Account purge cascades to these tables. Never prune receipts while a client could replay them.
- [Postgres triggers](../../backend/scripts/install_battle_plan_sync.py) cover web, Android, Assistant, MCP, imports, jobs, bulk SQL and cascades through Tasks (including Subtasks), Projects, Task Types, recurrence definitions and realizations, reporting zone, Days and Planned Blocks, including linked calendar occurrence metadata. Activity-only clock changes do not invalidate the list. A repeatable-read snapshot also runs recurrence, Trash and reporting clock maintenance. Updates to the same account revision serialize at commit.
- Each API worker uses one dedicated PostgreSQL LISTEN connection. Use a session-capable connection, not transaction pooling. Foreground clients wait up to 12 seconds on GET /sync/battle-plan/changes. A hint, timeout or resume prompts checkpoint repair. Registering a waiter before checking the current revision closes the subscription race. The wait holds no planner transaction. Notifications contain only an account ID and never authorize reads. Mutation acknowledgements never advance the snapshot checkpoint.
- Clients persist before publishing, overlay pending edits and retain rejected text for review. Both cap new admissions at 4,096 outstanding records. Android migrates the Keystore-encrypted v1 file in a transaction and removes the file after commit. The SQLite snapshot and queue have separate authenticated ciphertext. IndexedDB v2 separates the snapshot and queue in one transaction. Browser tabs share a per-account upload lock and re-read committed state on broadcast.
- Activity Tracking keeps its own journal. The Ready to Plan coordinator stays in place. Android keeps the Assistant journal barrier. Web conservatively requires a drained queue before legacy Task, Subtask or Project writes and Assistant Task confirmation or Undo. Pending Assistant Task pointers block local admission. This can block unrelated online edits. Other local title chains can drain past a rejected Task.
- Voluntary sign-out offers a choice to stay for sync or discard. Forced revocation erases local planner state on detection. Disconnected devices cannot observe revocation until they reconnect. This candidate offers no recovery after mandatory erasure. Review the policy with [#352](https://github.com/crimsoncaius/timebox/issues/352) and [#353](https://github.com/crimsoncaius/timebox/issues/353) before any real account writes.

### Reproduce the shared review

Use the disposable Postgres server on 18055 in [Run the proof](#run-the-proof). To avoid another review on 18054, start the proxy with `TIMEBOX_PROXY_PORT=18154` and pass `-PdevApiPort=18154` to every Dev Gradle invocation. Use the same proxy on web. From the repository root run the following in a separate terminal.

```sh
cd frontend
VITE_API_PROXY_TARGET=http://127.0.0.1:18154 \
  VITE_SUPABASE_URL=http://127.0.0.1:15179/api VITE_SUPABASE_PUBLISHABLE_KEY=sb_publishable_dev_accounts \
  npm run dev -- --host 127.0.0.1 --port 15179 --mode multi-user
```

Open http://127.0.0.1:15179/dev-sync.html and choose Alice. Use a separate browser profile for Bob. The helper only runs on the loopback Vite dev server. Run `node scripts/verify-planner-sync.mjs` from the repository root with the proxy healthy. The test uses fresh Chromium contexts, intentionally revokes synthetic Bob's sessions, and writes screenshots, accessibility output and API evidence under `artifacts/sync369/web`. Use `bench migrateEncryptedQueue` with the Android harness below. To test both directions, rename the same ordinary Task on web, observe it on Android, rename it there and check the web row and `client list`.

Run `node scripts/verify-planner-window.mjs` with a healthy proxy. It creates a synthetic Project, pauses sync traffic in Chromium, edits a Task, places it from Ready to Plan, resizes through the store, reloads and drops the create reply. It verifies the final interval through the Day API, completes the Task in the UI and checks that Undo restores the block. It uses the Vite module URL and requires a Dev server.

With a fresh disposable fixture, also run `node scripts/verify-planner-types.mjs` and `node scripts/verify-planner-lifecycle.mjs`. The second script uses Bob with an empty Completed column. It exercises Trash, Undo, completion, archive, reload, a lost reply and an API check. Set `TIMEBOX_DEV_WEB_PORT` to override 15179 for these and the window, concurrency and sync scripts. On Android run `bench typePaths -e title desk -e settle true`, repeat with `-e verify true` after process restart, then run `bench taskLifecycle -e title Filing`. Choose new names for each run.

For Android, use the harness below on Alice with a fresh fixture and unique titles. Run `client paused`, then `bench planning -e title Summit`. Restore `client healthy` and run `bench planning -e title Summit -e verify true -e settle true` in a new process. Repeat with `bench multiDay -e title Alpine` and its verification invocation. Use `-e minute 885` on both invocations to choose a different empty slot. Always restore the proxy to healthy. The harness exercises repository and store methods on the device. Check the rendered Day and Task Detail separately.

### Latency budgets, December 19, 2026

Synthetic accounts only. **Recommendation at the time of measurement was to hold rollout.** The comparison build is `c944ecd0`. The candidate adds `4db1dbef` on web and `c89deb74` on Android. Targets are p95 per client: input under 50 ms; Task Detail, navigation, filtering and Day swipe under 100 ms; save to a durable, editable result under 100 ms; warm resume under 200 ms; cold local restore under 500 ms; remote commit visible within 2 s.

**Causes found.** Profiling came before any change. Android used Perfetto app sections, scheduler and frame tracks on the emulator. Chromium used CDP CPU profiles aligned to the measured interactions.

- Android title saves waited on the store lock. A changed confirmed window encoded about 825 KB of JSON and made about 23 Keystore encryption calls under that lock, holding it for 40–100 ms. A rename arriving during that write queued behind it. The rename commit itself took 5–50 ms, mostly Keystore binder calls and journal fsyncs.
- The first save in each Android pair started while the frames that follow input were still running. These include synchronous inset frames with 30–38 ms `postAndWait` and RenderThread buffer waits. Compose recomposition of the page was not the cost. With a 600 ms pause before saving, both builds saved in about 21 ms at the median.
- Android return navigation and Task Detail are dominated by debug-build board composition and lazy subcomposition, 11–75 ms per frame. Cold start is dominated by debug Day composition and class verification. SQLite loading stays off the main thread.
- On web each local save or server delta re-rendered all 500 cards. The card was not memoized, its handlers were recreated on every render, and a delta moves `server_now_iso`. Readiness projection also copied every row. React development rendering made this 8–22 ms per card group. IndexedDB was not among the top costs.

**What changed.**

- Android encodes and encrypts a changed confirmed window before taking the store lock. Under the lock it writes the prepared ciphertext together with the queue in one SQLite transaction. The prepared record is used only if it is exactly the confirmed state being committed. Otherwise the write is encoded under the lock as before. Success is still shown only after the local commit.
- Android SQLite uses WAL with `synchronous=FULL`. Each commit syncs one file and an acknowledged save survives power loss. Opening fails if either setting is missing. Older APKs open a WAL database normally, and `deleteDatabase` removes the `-wal` and `-shm` files, so account erasure and rollback are unchanged.
- Web cards are memoized and receive stable handlers. Cards get a clock that changes only with the calendar day in the account time zone, and readiness projection returns unchanged rows as they are. Deadline and planned-date labels depend only on that day.
- The Android harness matches the renamed empty To Do state. `admittedPlanner` accepts `-e settleKeyboard true` to pause 600 ms before each save. `verify-planner-sync.mjs` matches the renamed To Do column.

**Method.** Pixel 9 API 37 emulator `emulator-5566`, Dev debug builds with the benchmark source set, Alice with 500 Tasks and 1,000 Subtasks. Other agents' emulators and builds kept the host load average between 15 and 35. To control for load, each comparison alternated builds: five rounds of 10 `admittedPlanner` loops per build, and 10 blocks of five cold starts per build. Raw samples are pooled. Each loop has two title inputs and saves. "First" and "second" split each pair. Chromium 147 ran headless at 1440 × 900 against Vite development servers on the disposable API. The baseline was a detached `c944ecd0` worktree on 15180 and the candidate was 15181. There were two interleaved runs of 25 loops per build for Bob with 18 Tasks. Values are nearest-rank p50 / p95 in milliseconds. Bold marks a p95 that misses its target.

| Android interaction | Target | Baseline | Candidate |
| --- | ---: | ---: | ---: |
| Input, both | 50 | 41.0 / **112.3** | 36.2 / **98.1** |
| Input, second of pair | 50 | 39.2 / **103.2** | 25.2 / **68.6** |
| Save, both | 100 | 70.8 / **197.9** | 37.9 / **143.4** |
| Save, first of pair | 100 | 88.8 / **232.0** | 67.7 / **171.7** |
| Save, second of pair | 100 | 46.8 / **155.6** | 33.4 / 81.6 |
| Save after 600 ms pause | 100 | 21.4 / 73.7 | 20.9 / 47.6 |
| Task Detail | 100 | 126.9 / **284.6** | 100.3 / **197.2** |
| Return to Battle Plan | 100 | 122.8 / **277.5** | 105.2 / **184.8** |
| Filter | 100 | 91.2 / **200.3** | 82.6 / **171.6** |
| Warm resume | 200 | 36.2 / **222.0** | 33.2 / 95.3 |
| Cold restore after admission | 500 | 398.0 / **503.4** | 263.4 / 491.2 |
| Cold including auth | — | 1655.9 / 1946.7 | 1670.3 / 1776.0 |
| Swipe to settled Day | 100 | 83.1 / 98.7 | 82.5 / 99.3 |
| Change date | 100 | 32.1 / 65.1 | 29.8 / 67.3 |
| Foreground propagation | 2,000 | 116.0 / 138.6 | 100.2 / 123.4 |

Baseline filter has 42 samples because one baseline run timed out in the filter phase under load. In the settled series, which had lower host load, the candidate's Task Detail, return and filter p95 were 274.4, 180.8 and 143.0 ms. Swipe, date change and propagation are separate 50-sample runs: the baseline before any change and the candidate on the final APK. They were not interleaved.

| Chromium interaction | Target | Baseline | Candidate |
| --- | ---: | ---: | ---: |
| Input | 50 | 11.4 / 15.7 | 14.8 / 16.3 |
| Save to editable title | 100 | 41.4 / 90.2 | 23.8 / 58.6 |
| Task Detail | 100 | 20.6 / 34.6 | 15.5 / 32.6 |
| Filter | 100 | 21.4 / 26.5 | 16.4 / 51.5 |
| Return to Battle Plan | 100 | 28.7 / 72.5 | 28.0 / 82.6 |
| Open Day | 100 | 19.0 / 43.9 | 18.0 / 38.4 |
| Change date | 100 | 14.7 / 24.7 | 14.3 / 25.0 |
| Resume | 200 | 2.1 / 12.8 | 2.4 / 10.5 |
| Reload after session | 500 | 475.1 / 484.9 | 425.6 / 429.6 |
| Foreground propagation | 2,000 | — | 125.9 / 166.4 |

The baseline save maximum was 142.9 ms and the candidate maximum 65.6 ms. Baseline reload has 25 samples because a run stopped before its startup phase. The harness measures propagation only on the candidate.

**What still misses and why.**

- Android input and the first save in each pair still miss. Both overlap the frames that follow a text change and the IME or inset work on the emulator. Without those frames a save takes about 21 ms. The keyboard did not appear in this instrumentation session (`mInputShown=false`), so the remaining cost is window and RenderThread work rather than storage. Measure this on a physical device with a real keyboard before changing the editor.
- Android Task Detail, return navigation and filtering miss on debug builds. The cost is board composition. Next, measure release builds with baseline profiles, then reduce what the board composes on return.
- Remaining Android rename commits still show fsync and Keystore spikes up to about 150 ms under host load. The next storage step would be envelope encryption: one Keystore-wrapped data key held in memory for the account. That changes the storage format, downgrade and the security design, so it needs its own review. It was not done here.
- The Chromium filter p95 and return p95 moved within the run-to-run variance seen before. These runs use React's development build. Use a production build before acting on either.
- In three of six baseline web runs, including two smoke runs, the final API read returned `Update reading list revised`. The benchmark waited for the local queue only in candidate mode. Holding the reverting command before it reached the API reproduced the mismatch on `c944ecd0` after the board showed the original title. Releasing the command let it commit and restored the original API title. The benchmark now waits for the queue on both builds. The historical runs did not establish that any edit was lost.

**Reproduction.** Use the [shared review ports](#reproduce-the-shared-review) and [device helpers](#run-the-proof). Install the same benchmark APK for both builds. For each round, install a build, run `bench drain -e large true`, then `bench admittedPlanner -e samples 10`, and again with `-e settleKeyboard true`. Alternate builds every round. For cold restore, alternate blocks of five `bench cold` runs. On web, start a baseline Vite instance from a detached worktree on 15180 and the candidate on 15181, both pointing directly to 18055. Alternate `TIMEBOX_DELTA_BENCH=1 node scripts/benchmark-planner-sync.mjs <build> healthy 25` and copy each JSON result before the next run. `verify-planner-sync.mjs` adds a Task to Alice. Move it to Trash before the next `-e large true` drain, which expects exactly 500 Tasks.

**Checks.** In android, `./gradlew testDevUnitTest assembleDev` passed 619 unit tests. On the device, `bench migrateEncryptedQueue` and `bench drain -e large true` passed, and the WAL files were present. In frontend, `npm test` passed 658 tests, `npm run build` succeeded and `npm run lint` reported only two existing warnings in `GoogleCalendar.tsx`. `verify-planner-large.mjs` and `verify-planner-sync.mjs` passed against the candidate.

### Title save and first input

December 17, 2026. On web, an all-rename queue now shares unchanged rows with the confirmed window and updates linked Day blocks. Any create or general action still uses full replay. Each IndexedDB transaction checks the account's stored window and queue. Only the same token and revision can reuse the existing immutable window. A read under the upload lock or a receipt that changes no visible operations, rejected flags, IDs, errors or confirmed data no longer redraws the board. Remapped IDs, remote updates and conflicts still publish. No database format or durability change is involved.

**Method.** Use the [same synthetic setup and commands](#bounded-edit-history-and-android-saves) on commit `cb9ae409` and the updated clients against the same API. Use separate healthy runs with 500 Tasks and 1,000 Subtasks, 50 loops per client, two saves in each loop. Times below are nearest-rank p50 / p95 milliseconds. Android's first input measures a Compose text replacement immediately after opening the field. Its first save is the rename in each pair. The second save restores the original title. These tests exercise a Pixel 9 API 37 emulator and local Chromium. They do not measure physical keyboard touch latency or production networks.

**Chromium.** Both updated runs completed without page or API errors. The control and repeats received 99, 104 and 96 active deltas and no full windows during the interaction loop. Each run verified the restored title and Day cleanup through the API. A separate 30-save diagnostic using a DOM observer measured a median of 18.7 ms to update the heading and 31.8 ms to remove the editor. These events precede the benchmark's frame check.

| Chromium action | Control | Updated | Repeat |
| --- | ---: | ---: | ---: |
| Save | 63.0 / 137.9 | 42.4 / 87.2 | 42.1 / 89.2 |
| Input | 16.0 / 30.4 | 13.5 / 24.9 | 12.9 / 21.4 |
| Open Task Detail | 22.6 / 82.9 | 20.9 / 60.5 | 20.5 / 59.5 |
| Filter | 21.8 / 50.0 | 21.3 / 26.3 | 19.8 / 26.4 |
| Return to Battle Plan | 27.9 / 67.5 | 27.6 / 82.1 | 28.1 / 69.7 |
| Remote edit | 75.0 / 118.6 | 69.1 / 104.3 | 73.5 / 116.5 |
| Restore after admission | 472.2 / 476.4 | 473.1 / 480.8 | 473.4 / 480.4 |

Run `node scripts/verify-planner-large.mjs` on seeded Bob to exercise two open editors on an existing Task. The first tab saves offline. The stale tab must retain its draft, and a reload must show the queued title while the API still returns the old one. Reconnecting must deliver it before the script restores the fixture. Keep the large-board keyboard and scroll checks in the same run.

**Android.** Task Detail observes title length separately. Normal typing avoids reconstructing validation state and parsing dates. Save still validates the whole draft and immediately disables actions. The editor waits 150 ms before changing the button label and showing progress during a local commit. This keeps the toolbar stable on short saves. Two experiments with keyboard insets measured 120.4 and 135.6 ms p95 on the first save and were removed.

| Android action | Control | Updated | Repeat |
| --- | ---: | ---: | ---: |
| Save, both edits | 42.7 / 114.5 | 42.4 / 101.2 | 41.4 / 101.6 |
| First save | 76.4 / 117.6 | 71.5 / 103.7 | 84.9 / 109.7 |
| Second save | 25.6 / 43.6 | 25.7 / 55.0 | 24.2 / 42.8 |
| Input, both edits | 33.2 / 57.2 | 34.0 / 64.4 | 34.6 / 53.9 |
| First input in pair | 42.1 / 62.8 | 38.4 / 70.6 | 36.4 / 56.8 |
| Second input in pair | 27.4 / 48.8 | 30.6 / 48.1 | 34.4 / 53.9 |
| Open Task Detail | 69.7 / 97.6 | 71.0 / 99.9 | 65.8 / 96.9 |
| Return to Battle Plan | 68.6 / 124.1 | 70.8 / 116.0 | 68.7 / 97.5 |

First-save p95 improved in both runs and remained above 100 ms. Median first input improved in both runs, but the tail moved in both directions and missed 50 ms. Sustained editing measured 16.2 / 31.6 ms for 100 changes in an open editor. The proxy counted 100 operations and 100 distinct revisions per healthy run through drain, plus ten offline saves delivered on reconnect. The editor test verified the 501-character error, correction, title and description retention, discard and reopen. Browser checks also covered concurrent independent writes, conflicts, account isolation, forced erasure and completion with Undo. The window test scrolls to the saved card before using deferred controls. The repeat used the same active counts after the browser checks' six added Tasks were moved to Trash.

### Bounded edit history and Android saves

**Postgres.** The existing deferred revision trigger records up to 32 consecutive single-root changes in the account's revision row. The array contains the latest revision followed by one Task ID per revision, newest first. Zero denotes a change to an unlinked planned block. A stable Task or Subtask update names its root. A second different root in the same transaction, an order or membership change, a related object write or another unsupported source clears the chain. Multiple writes in the same transaction still advance the account revision once.

A client must supply an exact worker-local base for the same account and revision. The server checks that the hints reach back to that base within the same repeatable-read transaction. It fingerprints just the affected root IDs and their children and planned dates, preserving order. An unlinked resize requires no Task fingerprints. Dynamic groups still run the recurrence and deadline rules. Missing history, an old schema, a clock-only revision, unknown IDs and expired bases fall back to the full comparison. The hints carry no titles, receipts or authority. Changed windows still build the eight Days and return complete ordered Task membership.

**Upgrade and rollback.** Fresh sync installations and upgrades from the title-only pilot install the column and trigger together. For an existing window pilot use the migration role on a backed-up converted staging copy. From backend run `uv run python -m scripts.install_battle_plan_sync --upgrade-change-hints` with `TIMEBOX_SYNC_MIGRATION_URL` configured. Installation is transactional with a five-second lock timeout. It preserves the receipt ledger, client checkpoints and queued operations. Retry during a quieter period if the lock times out. Old servers ignore the additional column. Roll back the application first and leave the additive schema intact. The new API also runs without the column against the previous trigger. Never drop the column while the new trigger references it.

**Android.** The title path updates the selected row over the current projection, keeping other pending edits in place. A missing target falls back to full replay. Publication still follows a durable encrypted SQLite transaction. Task Detail merges the selected tree. The navigation host suspends board rendering while the dialog covers it, while the ViewModel continues to consume sync. The host observes navigation and notice fields separately. The editor disables Save immediately and shows progress after 150 ms for a pending dialog save. A diagnostic sample of 24 title saves measured 9 ms median for local commit and about 52 ms median from commit to the measured UI frame.

**Postgres measurements.** December 17, 2026. On a disposable account with 500 Tasks and 1,000 Subtasks, each case used 50 reads. The two one-title cases read the same edit from the same checkpoint with history enabled and then suppressed. The response size stayed constant. Times include the API request and response in the test harness.

| Read | Bytes | p50 / p95 ms |
| --- | ---: | ---: |
| One title, full fingerprint scan | 4,395 | 38.4 / 42.9 |
| One title, bounded fingerprint query | 4,395 | 28.8 / 33.0 |
| Legacy full window | 825,134 | 91.4 / 191.3 |
| Incremental bootstrap | 825,190 | 87.7 / 185.4 |
| Unchanged probe | 252 | 15.1 / 17.4 |

**Android measurements.** Pixel 9 API 37 emulator, healthy local proxy, 50 loops with 100 saves and first edits. The control used the previous APK and API earlier in the same session. The updated run includes both server and client changes. Day and propagation controls come from the previous [selective read run](#selective-task-reads-and-large-boards). Times are nearest-rank p50 / p95 milliseconds.

| Action | Prior | Updated |
| --- | ---: | ---: |
| Save title | 53.4 / 109.7 | 48.8 / 97.0 |
| First save in each pair | 83.7 / 121.6 | 77.5 / 104.3 |
| Second save in each pair | 41.9 / 86.1 | 35.0 / 63.6 |
| First input | 36.4 / 55.4 | 34.6 / 56.8 |
| Open Task Detail | 68.9 / 100.7 | 69.3 / 87.2 |
| Return to Battle Plan | 78.7 / 111.8 | 67.2 / 98.0 |
| Filter | 45.7 / 72.5 | 46.6 / 83.2 |
| Day resize | 35.2 / 52.1 | 34.4 / 51.5 |
| Remote edit | 116.6 / 137.0 | 109.7 / 134.5 |

Through drain, the proxy observed 100 title operations and 100 distinct committed revisions. The 50 resizes plus setup and removal produced 52 revisions. The aggregate Save p95 cleared 100 ms in this run. The first save in each pair still exceeded it, first input missed 50 ms and filter p95 increased. An intermediate APK on the prior server measured 47.4 / 101.6 ms for Save. Timing varies between runs. This exercise does not establish a physical device or release build budget.

**Chromium.** Two healthy 50-loop repeats with unchanged frontend code measured Save at 60.3 / 149.6 and 61.4 / 140.9 ms, compared with 60.5 / 100.2 ms previously. The higher tail repeated. Its cause remains open. Remote edits measured 70.4 / 107.7 and 73.7 / 115.8 ms. Filter p95 varied from 27.0 to 69.2 ms. Both runs completed without browser or API errors, with 98 and 100 active deltas respectively.

**Recovery.** The same emulator passed draft recovery, five paused loops with ten title saves, five paused resizes, queue drains and encrypted queue migration. After a committed rename lost its reply, restart sent the same operation again. Both successful requests had the same operation prefix and revision. The API confirmed the edited title and then the restored fixture. Browser checks covered two-tab conflicts and delivery, reload, account isolation, forced erasure and large-board keyboard and scroll behavior.

**Reproduction.** Follow the [incremental setup](#incremental-planner-sync) for the two synthetic accounts. In backend run `TIMEBOX_BATTLE_PLAN_POSTGRES=1 TIMEBOX_PLANNER_PERF=1 uv run --extra dev --extra eval python -m pytest -q -s tests/test_dev_battle_plan_sync.py`. Run the healthy Chromium candidate at 50 loops with `TIMEBOX_DELTA_BENCH=1`. Run Android instrumentation methods `propagation`, `dayResize` and `admittedPlanner` separately with `-e samples 50`. Drain before comparing server state. Run one benchmark at a time.

### Selective Task reads and large boards

December 17, 2026. These measurements follow the incremental transfer comparison below. The reference is commit `5ce49a85`, with the incremental protocol enabled on both sides.

**Server.** Within the existing account-scoped repeatable-read transaction, [the snapshot route](../../backend/app/api/routes/battle_plan_sync.py) asks Postgres for ordered IDs and SHA-256 fingerprints of ordinary active Tasks. The inputs include the parent row, visible Subtask rows, Project, Task Type and planned dates. Computing the child and date aggregates once avoids repeated aggregation for each parent. This works for direct SQL, legacy writers and command delivery without relying on timestamps or ORM version increments. Compare the inputs with the exact account, revision and token used for the request. Only hydrate changed ordinary Tasks and all deadline-sensitive or recurring groups. Re-evaluate their domain rules and the eight Days on every changed window. A cache miss loads the full graph. An unchanged checkpoint skips the manifest. The cache holds fingerprints and keys only. In-flight reads retain their comparison base across eviction.

This earlier version scanned account data on every changed revision. The [bounded history upgrade](#bounded-edit-history-and-android-saves) avoids that scan on eligible edits. The cost depends on account size and the fraction of deadline-sensitive and recurring Tasks. Bootstrap also pays for generating fingerprints. No schema, command, receipt, cursor or client store change is required. A worker rollback costs a full refresh, leaving queues intact.

**Web.** [Battle Plan cards](../../frontend/src/features/battle-plan/BattlePlanCard.tsx) keep every title searchable and every article in keyboard order. The first 24 per group mount immediately. Others register drag handling and controls within 640 CSS pixels of the viewport or on focus. Cards that have mounted stay mounted so a draft survives scrolling. Without IntersectionObserver every card mounts immediately. Scrolling through all 500 eventually incurs the full cost. A tab receiving a delta after another read has advanced IndexedDB retries with the committed token. A broken patch against the original base still triggers full repair.

**Postgres.** With 500 Tasks and 1,000 Subtasks, 50 reads per case produced the following p50 / p95 milliseconds. The previous single-title delta took 89.4 / 165.9 ms. The updated query hydrates one ordinary Task for that edit. Full initial reads remain expensive. SQL plans and concurrent machine load matter. One development run that overlapped other suites reached 151.8 ms p95 on the delta. The focused repeat was 44.9 ms and the final suite measured 48.6 ms.

| Server read | Bytes | p50 / p95 ms |
| --- | ---: | ---: |
| Legacy full window | 825,134 | 94.2 / 199.1 |
| Incremental bootstrap | 825,190 | 88.6 / 190.2 |
| One title delta | 4,395 | 38.9 / 48.6 |
| Unchanged probe | 252 | 15.5 / 20.1 |

**Timings.** Nearest-rank p50 / p95 in milliseconds. Each Chromium run used 50 loops on 500 active Tasks and 1,000 Subtasks, including 100 saves and 100 filter changes. The prior web run was repeated on this machine before updating the Dev server. It overlapped focused backend checks. The Android comparison uses the earlier incremental run on the same Pixel 9 API 37 emulator and a new isolated run with the same APK. These measurements used local Dev builds.

| Interaction | Prior incremental | Updated |
| --- | ---: | ---: |
| Chromium filter | 185.6 / 685.2 | 21.2 / 26.5 |
| Chromium open Task Detail | 156.1 / 190.7 | 22.8 / 83.7 |
| Chromium input | 13.7 / 84.3 | 15.0 / 29.9 |
| Chromium save | 336.0 / 468.6 | 60.5 / 100.2 |
| Chromium open Day | 112.1 / 261.3 | 23.4 / 85.4 |
| Chromium change date | 16.0 / 87.8 | 14.9 / 26.6 |
| Chromium return to Battle Plan | 492.1 / 657.4 | 28.1 / 34.4 |
| Chromium resize | 162.7 / 278.7 | 41.5 / 79.6 |
| Chromium remote edit | 191.7 / 334.8 | 82.8 / 119.8 |
| Chromium reload | 1115.1 / 1820.8 | 551.4 / 651.5 |
| Chromium after admission | 1005.4 / 1161.1 | 472.2 / 480.0 |
| Android input | 34.6 / 51.9 | 35.5 / 61.3 |
| Android save | 56.1 / 102.5 | 55.6 / 130.2 |
| Android return to Battle Plan | 69.0 / 112.9 | 71.7 / 120.7 |
| Android resize | 34.1 / 51.7 | 35.2 / 52.1 |
| Android remote edit | 177.4 / 247.4 | 116.6 / 137.0 |

**Traffic and limits.** Chromium recorded no page or API errors. During the final active loop it received 503,190 API bytes and 92 deltas across 100 saves, with zero full windows. All 50 reloads returned unchanged probes. The harness checked the final title and Day cleanup through the API. Android recorded 1,108,218 bytes during active editing with one full window and 49 deltas. Through the healthy drains the proxy counted 100 unique title operations and revisions, plus 52 unique Day operations and revisions including setup and cleanup. Android save, input and return p95 worsened in the isolated repeat. Web save also narrowly missed 100 ms. Retain the production hold. Physical devices, multi-worker load and larger recurring-heavy accounts remain unqualified.

**Reproduction.** Use the same synthetic setup as [incremental planner sync](#incremental-planner-sync). Run the healthy candidate command on each revision with the incremental protocol enabled. On the updated build run `node scripts/verify-planner-large.mjs` against the seeded Bob account on 15181. This checks overlapping tab reads, the initial control count, List and Board, the last Task, an open Subtask draft, focus, keyboard drag cancellation and opening Task Detail. Run the Postgres command below for the 50-read series. With the same Dev APK and a seeded Alice account, run `runperf propagation -e samples 50`, `runperf dayResize -e samples 50`, `bench drain`, `runperf admittedPlanner -e samples 50` and `bench drain` sequentially. Confirm the final title and unique revisions. Local results are under `artifacts/projection/`.

### Incremental planner sync

December 17, 2026. Opt-in web and Android account builds use the same authenticated snapshot endpoint. Clients add `incremental=true` to the query for the eight-day window. The server returns an opaque token with the full response. Subsequent requests send that token as `base` alongside the existing body checkpoint and outstanding operation IDs. Old servers ignore the query and old clients still receive complete windows on changes. No database migration or receipt format change is required for this transfer optimization.

- In this earlier comparison the API builds the full repeatable-read projection under the interactive account. After releasing the connection, it hashes each top-level Task including nested data. It also hashes each Day with its recurring representatives, excluding the continuously advancing server clock. This includes changes made through legacy routes and time-based membership changes. The cost of reading and projecting the account remains.
- Each worker retains only account IDs, revisions, tokens, row keys and SHA-256 fingerprints. A lock bounds the cache to 256 windows and 100,000 top-level Task fingerprints per worker. A window above 20,000 top-level Tasks bypasses comparison. Tokens are scoped to the exact account and revision and never authorize reads. A worker switch, eviction, restart or unknown token can cost one full transfer. There is no dependency on session affinity.
- A delta includes changed Task rows, the complete ordered ID list, changed Days with their recurring rows and a clock for every current date. The ordered list and date keys remove rows that left the window. Smaller Project, Task Type and online-only block lists are replaced in full. The client validates the base, order and membership against confirmed data, then reconciles receipts and overlays outstanding edits. A mismatched base or missing row forces a full repair. Neither the receipt nor the token advances the checkpoint by itself.
- IndexedDB stores the token with the confirmed window. Web can reuse a recent window after reload. Android keeps the token in the admitted sync instance, preserving the encrypted SQLite format. The first changed window after process restart can be full. A brief pause stops long polling but lets the in-flight snapshot finish. If a structured command arrived during a read, Android can reuse the returned data in memory for the next transfer. The UI and durable checkpoint wait for a probe covering the new operation IDs. Missing or stale windows retain the full repair path. For rollback, first serve the previous API or omit the incremental query. Leave stored queues and receipt tables intact. The separate [rollout gates](#rollout-order-and-rollback) still apply.

**Postgres.** On 500 Tasks and 1,000 Subtasks, 50 reads per case produced 825,134 bytes for a full window, 4,395 bytes for one updated title and 252 bytes unchanged. Nearest-rank p50 / p95 in milliseconds were 100.4 / 172.3, 89.4 / 165.9 and 17.8 / 21.0 respectively. The changed-read series used the same previous revision for every request. It measures transfer and server response time, excluding client rendering. The [Postgres tests](../../backend/tests/test_dev_battle_plan_sync.py) cover cache loss, foreign tokens, nested edits, removal from scope, receipts and a Day-only change.

**Client traffic.** Matched large accounts on local Postgres. Each cell shows uncompressed API response bytes and counts of full windows / deltas. Unchanged replies contribute bytes only. The active loops include navigation. Resize phases measure local projection and exclude the separate queue drain, so server acknowledgements can straddle phases.

| Exercise | Full protocol | Incremental |
| --- | ---: | ---: |
| Chromium 100 saves | 82,809,074 (100 / 0) | 537,564 (0 / 100) |
| Chromium 50 resizes | 10,760,928 (13 / 0) | 63,830 (0 / 15) |
| Chromium 50 remote edits | 41,327,538 (50 / 0) | 189,388 (0 / 50) |
| Chromium 50 reloads | 41,335,976 (50 / 0) | 20,756 (0 / 0) |
| Android 100 saves | 45,966,362 (55 / 0) | 1,133,500 (1 / 49) |
| Android 50 resizes | 8,357,763 (10 / 0) | 897,682 (1 / 12) |
| Android 50 remote edits | 41,719,611 (50 / 0) | 1,120,823 (1 / 49) |

**Latency.** Nearest-rank p50 / p95 in milliseconds on Chromium and the Pixel 9 API 37 emulator. The 50 interaction loops include 100 title saves. These are local Dev timings. The server still reads the full projection on changes and both clients still persist a complete confirmed window.

| Interaction | Full protocol | Incremental |
| --- | ---: | ---: |
| Chromium input | 12.8 / 79.9 | 13.2 / 77.9 |
| Chromium save | 325.2 / 547.3 | 273.4 / 385.6 |
| Chromium resize | 160.0 / 263.1 | 153.8 / 236.1 |
| Chromium remote edit | 253.0 / 476.3 | 219.1 / 317.5 |
| Chromium reload | 1058.2 / 1303.6 | 1037.0 / 1092.7 |
| Chromium filter | 202.8 / 707.6 | 176.9 / 645.1 |
| Chromium return to Battle Plan | 539.3 / 741.7 | 462.8 / 627.3 |
| Android first input | 34.8 / 53.8 | 34.6 / 51.9 |
| Android save | 54.8 / 110.4 | 56.1 / 102.5 |
| Android resize | 36.4 / 56.7 | 34.1 / 51.7 |
| Android remote edit | 226.7 / 299.9 | 177.4 / 247.4 |
| Android return to Battle Plan | 71.3 / 118.5 | 69.0 / 112.9 |

**Recovery and resume.** With three seconds of injected delay, repeatedly pausing the first incremental APK cancelled snapshots and produced 50 full responses (41,809,060 bytes). Letting the outstanding snapshot finish reduced that to one full response and 27 deltas (1,055,321 bytes). First input was 39.0 / 62.0 ms and save was 52.9 / 114.2 ms. These bytes cover the interaction loop only. After the separate healthy drain, 101 successful command responses mapped to 100 unique operations and 100 revisions. Rapid healthy Day edits fell from ten full windows to one after retaining a temporary transfer base, with 52 distinct revisions including setup and cleanup. The prior incremental build also passed 503 recovery, draft restart, encrypted queue migration and a dropped reply followed by process restart. Two requests for that edit produced one revision. Unit tests exercise the final pause and admission race handling.

**Cold starts.** Across 50 fresh Android processes, launch including auth was 1,722.2 / 1,782.9 ms and restore after admission was 249.0 / 502.4 ms, slightly over the 500 ms p95 target. The proxy recorded 48 unchanged checks and two full refreshes, totaling 1,802,576 bytes across all routes. Chromium returned 50 unchanged checks on 50 reloads.

**Limits.** Filtering and returning to Battle Plan in Chromium still exceed 600 ms at p95. Android save and return still exceed 100 ms at p95. These benchmarks do not qualify production loads, physical devices or multi-worker cache hit rates. These results alone did not qualify the build for production.

**Reproduction.** Run the [shared review](#reproduce-the-shared-review) and use the [device helpers](#run-the-proof). Complete the small-account browser checks before seeding. Run `client seed-large` for Alice. In a synthetic Bob account, run the Chromium harness once with a short sample count to populate Benchmark 17, then `client seed-large --profile bob`. Keep both accounts on the same service. The proxy records window kind, response bytes and receipt counts without logging titles or tokens.

From the root, use the candidate Vite instance on 15181 pointing directly at 18055. Run the two Chromium variants sequentially. The control strips the incremental query. The API microbenchmark uses disposable Postgres.

```sh
TIMEBOX_DELTA_BENCH=1 TIMEBOX_FULL_SNAPSHOTS=1 node scripts/benchmark-planner-sync.mjs candidate healthy 50
TIMEBOX_DELTA_BENCH=1 node scripts/benchmark-planner-sync.mjs candidate healthy 50
(cd backend && TIMEBOX_BATTLE_PLAN_POSTGRES=1 TIMEBOX_PLANNER_PERF=1 uv run --extra dev --extra eval python -m pytest -q -s tests/test_dev_battle_plan_sync.py)
```

For Android install the previous Dev build at `0da10332` and then the updated Dev build with sync enabled, without clearing data. Use the same test APK and the [large-account steps](#android-input-and-large-accounts). Check each drain and final title through the API. Raw local evidence is under `artifacts/android-delta/` and `artifacts/sync369/network.jsonl`.

### Android input and large accounts

December 16, 2026. Matched Dev builds on the Pixel 9 API 37 emulator, both with account sync enabled. The baseline is `75f9db84`. The disposable Postgres account held 500 active Tasks and 1,000 Subtasks, with two Planned Blocks in the eight-day window. Android checked both Task counts against its confirmed snapshot. Each newly seeded top-level Task had a 280-character description. Data stayed in the same account and SQLite database across installs.

**What changed.** The title and description editor uses Compose text field state. Save and Back read the current fields directly. The covered sheet skips drawing during editing. The underlying planner keeps its height while the dialog handles keyboard insets. Android decodes the SQLite snapshot and queue directly, reuses unchanged confirmed rows, then applies local edits and resolves current Project and Task Type references. Each Battle Plan screen state computes its filtered list once. Ready to Plan avoids copying unchanged rows and waits for an in-progress local restore before falling back to the dated Task API.

**Timing.** Nearest-rank p50 / p95 in milliseconds. Each build ran 50 interaction loops with two title inputs and saves per loop. Sustained input alternated adding and removing a character 100 times in an open editor. Both input tests use the Compose SetText action and check editable text on a frame callback. They exclude physical keyboard and touchscreen latency. Cold runs used 50 fresh processes per build with a populated cache. Day gestures, local resize publication and foreground propagation each have 50 samples. Faults apply only to planner requests. A dash means unmeasured.

| Interaction | Previous healthy | Updated healthy | Updated 3 s delay | Updated 503 |
| --- | ---: | ---: | ---: | ---: |
| First input after opening | 35.5 / 54.4 | 33.1 / 55.1 | 36.1 / 55.1 | 35.6 / 52.3 |
| Sustained input | 16.2 / 35.4 | 16.2 / 33.2 | 17.0 / 32.1 | 16.7 / 34.1 |
| Save to editable title | 90.1 / 136.1 | 56.0 / 116.3 | 49.7 / 97.8 | 57.8 / 108.6 |
| Task Detail | 67.4 / 92.7 | 64.4 / 85.8 | 62.4 / 94.5 | 66.4 / 88.6 |
| Return to Battle Plan | 75.0 / 108.6 | 71.1 / 118.1 | 69.6 / 102.1 | 62.7 / 114.8 |
| Filter | 44.0 / 59.2 | 45.9 / 63.9 | 45.2 / 69.6 | 44.8 / 69.5 |
| Resume | 39.2 / 62.8 | 36.8 / 53.1 | 39.4 / 54.7 | 37.4 / 56.1 |
| Change date | 29.7 / 41.8 | 30.8 / 49.0 | — | — |
| Swipe to settled Day | 81.9 / 95.2 | 82.5 / 98.3 | — | — |
| Resize to local projection | 62.9 / 78.9 | 39.2 / 56.7 | 33.3 / 46.8 | 33.0 / 38.2 |
| Foreground propagation | 229.8 / 299.9 | 216.7 / 289.3 | — | — |
| Cold including auth | 1780.0 / 1914.7 | 1723.2 / 1795.8 | — | — |
| After admission | 467.3 / 584.9 | 254.3 / 501.4 | — | — |

**Traffic.** The healthy title loops include the initial read and 50 resumes. The proxy counts uncompressed response bodies across all routes. The separate drain is outside the loop. Cold figures span the 50 fresh processes, including auth.

| Measurement | Previous | Updated |
| --- | ---: | ---: |
| Title commands | 100 | 100 |
| Title loop snapshots | 58 | 53 |
| Title loop response bytes | 48,951,480 | 43,160,448 |
| Cold response bytes | 72,729,950 | 1,785,162 |

**What to take from the results.** Across 50 cold starts the previous build requested 85 full legacy Task lists while SQLite was loading. The updated build requested none. Both made 50 snapshot probes, including three full windows before and two after. The median time from admission to a usable planner fell from 467.3 to 254.3 ms. The updated p95 still missed 500 ms by 1.4 ms. Authentication remained online throughout.

Sustained input met 50 ms. The first edit still exceeded it and showed no repeatable improvement at scale. Before adjusting the covered page's keyboard insets, a separate updated run measured first input at 37.2 / 56.2 ms and save at 52.8 / 99.1 ms. Save and return navigation still need work to reliably meet 100 ms. The healthy title loop still transfers many full windows of about 828 KB each. Test incremental transfer and release builds on physical devices before rollout.

**Recovery and validation.** Both fault profiles drained after process restart. Each produced 100 distinct title revisions and 52 distinct Day revisions including creation and cleanup. Delayed service produced one extra successful response per loop from retries. With a deliberately dropped rename reply, the retry returned the same operation and revision. The API confirmed the saved title and its restoration. The encrypted migration and draft validation, Keep editing, discard and reopen checks passed. During a separate 15-second idle window the proxy logged three requests and 402 response bytes.

**Small fixture diagnostic.** On the 20-Task account the previous build and an intermediate editor build measured first-input p95 of 68.9 and 55.3 ms, and sustained input p95 of 31.8 and 32.2 ms. Frame logging was on during the interaction loops. A Gradle build overlapped part of the baseline. The large comparison ran with frame logging off and no concurrent builds. The updated Day and propagation samples preceded the last adjustment to keyboard insets behind Task Detail. The updated title, cold and fault loops include that adjustment.

**Reproduction.** Use the [shared review ports](#reproduce-the-shared-review) and [device helper functions](#run-the-proof). Keep the fixture disposable. With Alice signed in, run `client healthy`, `bench drain`, then `client seed-large` once. This adds rows to the current Dev account without clearing it. Use the same benchmark APK on both builds. Check every instrumentation result for `OK (1 test)`.

```sh
bench drain -e large true
bench typing -e samples 100
bench admittedPlanner -e samples 50
client healthy
bench drain -e large true
bench dayResize -e samples 50
bench drain -e large true
bench propagation -e samples 50
bench swipe -e samples 50
bench daySwitch -e samples 50
for i in {1..50}; do bench cold; done
```

Keep separate logs and use `client summarize` on the results. For delayed and paused runs, set `client delay` or `client paused` before typing and again before resizing. Restore healthy service and drain between loops and before changing builds. Use `bench editDraft` to check overlength validation, Keep editing, discard and reopening.

### Android performance and sync traffic

December 16, 2026. The Pixel 9 API 37 emulator ran sync-enabled Dev builds against synthetic Alice with 16 active Tasks, one Project and two Planned Blocks. The comparison build was `ee69042c`. The same instrumentation checked for usable controls on frame callbacks. Numbers are nearest-rank p50 / p95 in milliseconds. Each column has 50 samples per interaction and 100 each for title input and save. Cold runs used 50 separate processes per profile. These are debug timings on a shared host.

On account admission Android starts reading the encrypted SQLite records while Compose initializes. A recent window can resume from its checkpoint. A missing window on startup, a clock reversal, a change of reporting date or an age of 60 seconds forces a full read. A burst of title edits can share a snapshot after a fixed 400 ms wait. Uploads still start immediately. The wait applies only when all pending edits are title changes. Day reuses the snapshot's Task Types and skips rebuilding unchanged pages.

**Matched healthy repeat.** Install each build in turn without clearing Alice, drain, run `bench admittedPlanner -e samples 50`, restore healthy service and drain again. Each loop opens Battle Plan and Task Detail, changes the title twice and resumes the app. Filtering follows the 50 loops. Use the proxy's `at` timestamps between starting and finishing instrumentation, excluding the separate drains. Count all logged requests and sum uncompressed response sizes, excluding headers. Both runs delivered 100 distinct operation IDs with successful responses. Separate Task Type requests fell from 52 to zero.

| Measurement | Previous | Updated |
| --- | ---: | ---: |
| Input | 38.9 / 64.5 | 36.6 / 64.0 |
| Task Detail | 66.4 / 89.3 | 67.5 / 85.9 |
| Save to editable title | 61.2 / 107.5 | 60.3 / 100.8 |
| Return to Battle Plan | 63.9 / 104.5 | 61.8 / 98.7 |
| Filter | 47.0 / 66.4 | 46.6 / 67.4 |
| Resume | 37.0 / 54.3 | 42.4 / 59.0 |
| Commands | 100 | 100 |
| Snapshot responses | 250 | 54 |
| All requests | 678 | 364 |
| Response bytes | 3,360,828 | 1,197,993 |

**Network profiles.** The healthy column below is a separate run of the updated build. Repeat with three-second replies and with the proxy returning 503 for planner requests. Account checks remain available. Restore healthy service and drain after both the title loop and the resize test in each profile. The [device commands](#run-the-proof) and [shared review ports](#reproduce-the-shared-review) apply. Use `client summarize` on the instrumentation logs.

| Interaction | Healthy | Delayed | Paused |
| --- | ---: | ---: | ---: |
| Input | 36.4 / 72.4 | 35.3 / 64.8 | 31.5 / 65.3 |
| Task Detail | 72.0 / 132.0 | 63.9 / 93.7 | 62.8 / 84.5 |
| Save to editable title | 59.7 / 117.0 | 56.8 / 99.5 | 48.2 / 92.9 |
| Return to Battle Plan | 67.5 / 116.7 | 67.5 / 131.4 | 64.8 / 111.3 |
| Filter | 43.9 / 65.5 | 44.9 / 64.4 | 44.8 / 70.6 |
| Resume | 40.1 / 61.0 | 43.1 / 59.2 | 39.5 / 56.1 |
| Change date | 29.6 / 51.6 | 29.9 / 73.1 | 30.2 / 52.2 |
| Swipe to settled Day | 82.5 / 103.2 | 82.3 / 95.6 | 81.3 / 97.3 |
| Resize to local projection | 33.6 / 49.6 | 33.1 / 43.0 | 33.3 / 43.5 |
| Cold including auth | 1660.7 / 1767.5 | 1671.6 / 1743.8 | 1639.9 / 1732.6 |
| After admission | 246.5 / 482.8 | 247.9 / 495.0 | 242.1 / 482.3 |

The previous swipe took 631.0 / 645.2 ms on this fixture. Both Android variants now settle over the remaining drag distance in 16–65 ms. The benchmark still waits for the loaded destination page. The gain comes largely from shortening the animation. Resize ends at repository publication and excludes dragging and painting.

The separate healthy loop recorded 367 requests, 58 snapshots, 100 successful commands and 1,238,376 response bytes. During 15 seconds idle the proxy logged three requests, one snapshot and 401 response bytes. Fifty independent API edits reached the foreground app in 99.7 / 116.5 ms including the write round trip. All six title and resize queues drained after restoring healthy service.

**Recovery repeat.** The encrypted migration test reopened a queued record with a 2.5 MB snapshot. Two initial recovery attempts timed out because the newly created Task was below the composed rows. Each create drained successfully. The recovery harness now scrolls the vertical Open lane for offscreen Tasks. With fresh titles, both the paused and dropped-reply cases preserved a create and two dependent renames across process restart. The independent API listed exactly one final Task per case and the queue drained. These checks ran after the timing series.

**Remaining work.** Post-admission restore met the 500 ms target in all three profiles. Rapid restarts can still waste bandwidth when the cache is stale. The proxy fetched a full 21,113-byte window on all 50 delayed starts, compared with two healthy starts. A process can exit before receiving the delayed refresh. Keep the freshness guard for reporting dates and test this pattern on a physical device with larger accounts.

Input missed 50 ms at p95 throughout. Healthy swipe narrowly missed 100 ms. Save, return navigation and Task Detail varied between healthy runs, and resume p95 rose 4.7 ms in the matched pair. Profile rendering on release builds before rollout. The traffic reduction was more consistent than the interaction timings.

### Expanded planner measurements

December 16, 2026, synthetic accounts only. **Recommendation at the time of measurement was to hold rollout.** Chromium met the local targets in these runs. These measurements predate the Android optimizations. See [Android input and large accounts](#android-input-and-large-accounts) and the [earlier traffic comparison](#android-performance-and-sync-traffic).

Each cell shows nearest-rank p50 / p95 in milliseconds. A dash means unmeasured. Each measured cell has 50 samples except Android input and save and Chromium filtering, detail, input, save and date changes, which have 100. Each device used the same account across its builds. These are individual local runs with concurrent development workloads on the host. Timing differences between profiles are descriptive. Client timings used the expanded planner server before the Day lock changes were reloaded. The race tests used the updated server code. The final review reran the three browser journeys against the relaunched API and confirmed the two concurrent Tasks on Android. Use release builds on physical devices before treating these as production estimates.

**Chromium 147.0.7727.15**, headless at 1440 × 900, Vite multi-user builds, 18 active Tasks. The online build used both planner flags off. The candidate used both on. The Dev account signed in before fault injection. The test delays sync replies by three seconds or returns 503 for sync. Auth and other services stay available. A date counts only when the loaded planner date matches the route and the timeline is present. Frame checks follow dispatched DOM events, with a second animation frame for rendering. Resume measures CDP unfreeze to a retained heading. Reload uses a new document in the same browser, measured both from navigation and from the session response.

| Interaction | Online healthy | Sync healthy | Sync delayed | Sync paused |
| --- | ---: | ---: | ---: | ---: |
| Input | 15.7 / 16.5 | 15.2 / 16.3 | 15.5 / 16.4 | 14.9 / 16.4 |
| Task Detail | 16.3 / 35.0 | 15.9 / 36.1 | 15.6 / 31.7 | 15.7 / 35.4 |
| Save to editable title | 108.3 / 165.3 | 24.0 / 66.4 | 23.9 / 65.1 | 24.3 / 76.5 |
| Filter | 14.1 / 27.6 | 13.6 / 19.0 | 13.5 / 26.6 | 13.3 / 27.9 |
| Open Day | 124.5 / 179.5 | 17.2 / 25.4 | 16.7 / 38.6 | 17.1 / 23.1 |
| Change date | 198.1 / 286.6 | 14.3 / 21.9 | 14.7 / 27.3 | 14.1 / 18.1 |
| Return to Battle Plan | 218.5 / 321.7 | 16.9 / 20.4 | 16.7 / 34.6 | 16.9 / 24.5 |
| Resize to local projection | — | 6.2 / 7.3 | 6.0 / 19.7 | 11.7 / 13.3 |
| Resume | 5.6 / 8.2 | 2.0 / 10.8 | 1.6 / 5.8 | 1.9 / 8.8 |
| Reload including auth | 535.7 / 595.9 | 480.7 / 584.4 | 475.0 / 562.8 | 459.3 / 553.3 |
| After admission | 463.8 / 536.9 | 378.1 / 384.3 | 376.8 / 381.2 | 373.8 / 378.8 |
| Foreground propagation | — | 146.1 / 195.6 | — | — |

Before the Day link fix, opening Day in the healthy candidate took 17.3 / 375.2 ms. A remounted navigation rail sometimes linked to the home redirect until health replied. The rail now reads the synchronized reporting zone immediately. In an exploratory online run, a remote title did not appear within 16 seconds. The online column omits propagation. Completed web runs had no script or page errors. The paused profile deliberately returned errors and the final API and queue checks passed.

**Pixel 9 API 37 emulator**, Dev debug builds with the benchmark source set, 16 active Tasks on Alice for the interaction loops. The online build used `battlePlanSync=false`. The candidate used `battlePlanSync=true`. The proxy faults planner snapshots, commands, Tasks, Projects and Task Types. Backgrounding can cancel a delayed reply before it arrives. The harness checks Compose semantics on frame callbacks. Cold samples start fresh instrumentation processes, then open Battle Plan after account admission. Resume uses the existing task. Date selection measures a selected date and available Day controls. The separate Android swipe check sends a touchscreen drag through instrumentation. It measures release to the active loaded destination page, including the settling animation. The title alone can change before input is available. The first experimental gesture dispatch timed out without moving the page. The final harness used touchscreen events within the measured pager bounds. Resize measures publication from the repository or store, excluding drag gestures and painting. Propagation starts before an independent API PATCH and includes its round trip.

| Interaction | Online healthy | Sync healthy | Sync delayed | Sync paused |
| --- | ---: | ---: | ---: | ---: |
| Input | 17.9 / 86.0 | 38.8 / 70.4 | 38.1 / 71.7 | 37.1 / 87.1 |
| Task Detail | 505.2 / 693.6 | 72.0 / 110.4 | 70.8 / 99.8 | 87.0 / 118.0 |
| Save to editable title | 323.0 / 647.4 | 61.1 / 113.0 | 66.5 / 125.3 | 75.3 / 167.1 |
| Filter | 61.6 / 98.3 | 46.6 / 77.2 | 59.4 / 103.8 | 51.0 / 84.8 |
| Return to Battle Plan | 112.5 / 162.9 | 66.1 / 114.0 | 68.5 / 100.3 | 96.6 / 139.8 |
| Change date | 24.4 / 46.4 | 31.2 / 49.4 | 32.2 / 62.1 | 34.0 / 60.5 |
| Swipe to settled Day | 627.3 / 659.9 | 631.2 / 652.8 | 632.2 / 651.2 | 631.9 / 660.4 |
| Resize to local projection | — | 38.4 / 65.9 | 33.5 / 49.7 | 50.5 / 78.4 |
| Resume | 56.7 / 86.9 | 43.4 / 68.1 | 37.2 / 67.8 | 52.1 / 102.9 |
| Cold including auth | 1648.6 / 1928.5 | 2042.2 / 2514.4 | 1708.9 / 2062.6 | 1739.8 / 1952.0 |
| After admission | 414.5 / 522.3 | 265.0 / 613.7 | 259.1 / 549.2 | 249.1 / 503.7 |
| Foreground propagation | — | 127.6 / 165.3 | — | — |

In this earlier build the pager waited for a spring to finish before committing navigation and missed the 100 ms Day target even with sync paused. The proposed input, save, return navigation and cold restore budgets also failed on Android in all three profiles. Task Detail missed in healthy and paused runs. Filter missed with delayed replies. Resume and healthy propagation met their targets.

**Traffic.** Counts include other application API traffic. Browser figures count observed responses and readable response body bytes. Proxy figures count logged requests and response payload bytes, excluding headers and transport overhead. The active window covers the 50 interaction loops and excludes subsequent drain, separate resize and propagation runs. The candidate can defer work until after this window. Idle was 15 seconds. Long polls can straddle the measurement boundaries.

| Client | Idle count / bytes | Active count / bytes |
| --- | ---: | ---: |
| Chromium online | 1 / 808 | 2,503 / 7,760,024 |
| Chromium sync | 3 / 1,062 | 511 / 221,740 |
| Android online | 0 / 0 | 748 / 2,345,150 |
| Android sync | 3 / 1,215 | 670 / 5,251,406 |

The Android healthy loop logged 251 snapshot responses for 100 saves plus 50 resumes. Only one snapshot appeared during idle. The delay trace had 144 responses held at least three seconds. The paused loop logged 225 blocked requests. The Android queue drained under healthy service after each fault. A separate API run on an 18-Task, 11-block fixture measured 114.2 / 202.3 ms for a 34,716-byte window and 32.9 / 98.7 ms for a 1,205-byte unchanged response. Both had 50 successful requests. With 500 Tasks and 1,000 Subtasks on disposable Postgres, 50 in-process API requests per case measured 122.8 / 216.1 ms for 825,134 bytes and 19.3 / 49.1 ms for 252 bytes unchanged. Larger accounts still need client rendering and storage tests.

**Concurrency.** The new Postgres races reproduced a first-insert unique violation and simultaneous successful overlapping moves. Five full repetitions passed after fixing the lock order and refreshing loaded intervals. The suite checks a stale delete against resize, simultaneous ready-task placement, opposite-order sessions, legacy writes, duplicate receipts and field conflicts. In-flight revocation tests cover both sides of admission. Two independent ASGI lifespans verified receipt replay, interrupted LISTEN, missed revision repair and a new wake after reconnect. A command already admitted committed exactly once before revocation, while a command paused before admission left no effect or receipt. The worker test only exercises listener loss on one database. Database failover, restore and a real multi-host rollout remain open.

**Reproduction.** Run `node scripts/verify-planner-concurrency.mjs` against the healthy review on 15179. It checks navigation with health unavailable, simultaneous tab writes, stale rejection and independent progress past a retried create. From backend use `TIMEBOX_PLANNER_PERF=1 TIMEBOX_BATTLE_PLAN_POSTGRES=1 uv run --extra dev --extra eval python -m pytest -q -s tests/test_dev_battle_plan_sync.py`. The listener test disconnects only its own disposable worker.

For web, start two additional Vite instances as above pointing directly to the disposable API on 18055. Set the Vite and Supabase origin ports to 15180 with both flags zero and 15181 with both flags one. Use a fresh synthetic Bob account. From the root run these commands sequentially.

```sh
node scripts/benchmark-planner-sync.mjs baseline healthy
node scripts/benchmark-planner-sync.mjs candidate healthy
node scripts/benchmark-planner-sync.mjs candidate delay
node scripts/benchmark-planner-sync.mjs candidate paused
```

The harness seeds Bob to 18 Tasks and saves raw samples under `artifacts/planner-perf/`. Use the device commands below for Android. Also run `client window`, `bench idle`, `bench daySwitch`, `bench swipe` and, on the candidate, `bench dayResize`. Use the idle timestamps against the proxy trace. Restore healthy and drain before switching builds. Retain only synthetic evidence.

### Evidence and release gates

- The expanded Postgres suite checks duplicate delivery, stale edits and ordering, disjoint edits, wrong zone, isolation, invalid overlapping sessions, atomic two-day placement and completion Undo. On a synthetic account with 43 active Tasks and 40 Subtasks, the eight-day response was 64,328 bytes and 45 SQL statements. The earlier Task-only response was 59,999 bytes and 28 statements. An unchanged checkpoint returned 485 bytes and 18 statements. This is the initial window choice pending larger accounts and usage measurements.
- Chromium verified offline Task details, checked Subtask, Project assignment, Ready to Plan placement, reload, dropped reply, completion and Undo. Pixel 9 API 37 verified a dependent chain with a resized block and a two-date session with completion and Undo through separate app processes. The web-created block appeared on the Android Day timeline. These checks use synthetic accounts.
- The following latency figures are historical measurements on the title-only build. See the Android repeat and expanded planner measurements above for account builds.
- Passed on disposable Postgres and Pixel 9 API 37. A create and two renames survived restart before send and after a lost create reply. The delayed chain reconciled once. With three-second replies the two rename saves took 88.6 and 68.1 ms and creation took 176.5 ms. A queued chain drained under an APK with admissions disabled and a new edit was refused. The migration check recovered a queued record with 2.5 MB of snapshot data, updated the queue, reopened and erased it. Alice → Bob → Alice stayed isolated.
- Fifty ordinary API edits to an open Android client measured 83.7 ms median and 99.7 ms p95 from before PATCH to a usable title. This is a loopback propagation measurement. The small delayed sample is not a percentile series. Historical interaction figures below describe earlier builds.
- Chromium passed two-tab create and rename, reload with three queued edits through a v1-to-v2 upgrade, failed local storage with draft retained, lost reply, independent API edit, stale rename with explicit discard, isolation and forced revocation. An Android-created Task was renamed on web and then Android, with the other foreground client updating both times. No production or real identity data was used.

### Rollout order and rollback

1. **For a new rollout**, review the [account initiative](https://github.com/crimsoncaius/timebox/issues/343) and require separate release authorization. The steps below describe staging and initial deployment. Do not repeat the completed owner cutover.
2. On a backed-up, converted staging copy only, use the migration role with `TIMEBOX_SYNC_MIGRATION_URL` and run `python -m scripts.install_battle_plan_sync` once from backend. This is an additive account-only migration after ownership conversion. For an existing title-only pilot use `python -m scripts.install_battle_plan_sync --upgrade-title-sync` instead, with a migration role able to assume the planner role. This adds the calendar trigger, updates invalidation and advances checkpoints without replacing receipts. Repeating the upgrade leaves an upgraded schema unchanged. For any existing window pilot, including one already using hints, reapply the [change history upgrade](#bounded-edit-history-and-android-saves) with `--upgrade-change-hints`. This also installs the deferred trigger fix for account purge. Verify forced RLS, triggers and account purge. Rehearse restore with queues quarantined. A database restore that loses receipts must block replay until affected devices are reconciled.
3. Deploy the prepared account API first with `TIMEBOX_BATTLE_PLAN_WRITES=0`. Hosted startup validates policies and triggers. Use the drain settings above for both new clients. Exercise reads and existing clients with synthetic data before admitting writes. Drain mode refuses new covered edits. It is unsuitable for a general release.
4. After approval, qualify one client at a time in an owner-only deployment. Remove the explicit pause on the API and on the qualified client only. Monitor latency, receipt growth, queue age, conflicts, retry rates, database load, background activity and battery without logging planner content. Stop admissions on isolation, duplicate effects, data loss or latency regressions.
5. **Rollback rehearsal.** Turn off server write admissions first and deploy drain-only clients. An offline client learns the switch on its next snapshot. Keep sync routes, migration, triggers, mappings and receipts intact. Check every participating device for pending and rejected changes. Resolve uncertainty by receipt or identical replay. Never downgrade a queued client to a file-only or online-only build. Return to legacy clients only after all participating stores drain and server state is verified.
6. **Still open.** Agree erasure and recovery policy, test real OAuth, multi-host failover, reconciliation of offline device queues after backup restore, long-offline clients, accounts larger than the synthetic 500-Task fixture on both clients, mapping retention, storage exhaustion and physical-device budgets. Qualify all Assistant, MCP and tracking overlaps. Exercise both directions on long-lived clients, all readiness and completion race cases, daylight-saving transitions, midnight while offline, large overlapping plans and upgrade rollback with active queues. History and the other #368 surfaces remain outside the local working set. Rerun the full performance matrix and release tests before widening scope.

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

## Measure Day startup without sync

Use the [ordinary Dev server](../../android/README.md#local-accounts-without-google-353) and build with `./gradlew -PbattlePlanSync=false -PbattlePlanBenchmark=true testDevUnitTest assembleDev assembleDevAndroidTest` from `android/`. Skip the proxy and second client. Follow the APK installation and `bench` function below, then run `bench coldDay` with Alice signed in.

Each run starts a fresh instrumented process. The timer starts just before launching MainActivity and stops on the first observed frame with an enabled Plan button, which requires a loaded Day. It excludes process initialization. `signIn=true` means the observer saw the full sign-in heading before Day was ready. Check for `OK (1 test)` on every run.

## Run the proof

Use the [Dev prerequisites](../../android/README.md#local-accounts-without-google-353) and the [assigned T3 device](t3-devices.md). Use synthetic accounts only. Check that both loopback ports are free. Never stop another review's server. Start these processes in separate terminals from the repository root. Leave both running across restarts. Stopping the first destroys its PostgreSQL database and sessions.

```sh
cd backend
.venv/bin/python -c 'from scripts import dev_accounts as dev; dev.API_PORT=18055; dev.main()'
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
  case "$spec" in cold|coldDay|propagation|admittedPlanner|daySwitch|dayResize|idle|swipe|typing|editDraft) suite=BattlePlanBenchmark ;; esac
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

With an [isolated iPhone fixture](../../ios/Testing/README.md), run `TIMEBOX_TRACKING_FIXTURE=1 TIMEBOX_TRACKING_FIXTURE_PORT=18266 swift test --package-path ios/TimeboxCore --filter offlineFollowUps`. Match the port to the fixture. This checks queued moves and edits after a create, then verifies that an unrelated conflict leaves them intact.

```sh
(cd android && ./gradlew -PbattlePlanSync=true :app:testDevUnitTest :app:testDebugUnitTest)
(cd backend && TIMEBOX_BATTLE_PLAN_POSTGRES=1 .venv/bin/python -m pytest -q tests/test_dev_battle_plan_sync.py -rP)
(cd backend && .venv/bin/python -m pytest -q tests/test_dev_accounts.py tests/test_battle_plan_api.py tests/test_recurrence.py tests/test_task_types_api.py)
```
