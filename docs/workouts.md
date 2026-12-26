# Track strength workouts in Timebox

## Enable Workouts

1. Open **Settings → Plugins → Workouts**. On mobile, open **More → Settings** and choose **Plugins → Workouts** under **Planner**.
2. Choose **Create exercise/gym** or select an existing Task Type. Choose kilograms or pounds and enable Workouts.
3. Open **Workouts** below Habits in the web sidebar or under **More** on mobile. Use **Edit shortcuts** to change its position.
4. In Workout settings, link more Task Types if needed. The first type is the default. Tracking any linked type or one of its children creates a workout, even if you record no sets. Rename the type in **Task Types**. The link follows its ID through renames and merges.

The plugin starts off for each account. Enabling it includes existing matching activities. Disabling it hides the feature and leaves the exercise history, Task Types and recorded time in place. Re-enable it to see the history again.

## Record a session

Choose **Start workout**. Select a name, start empty or repeat a previous workout that has at least one completed working set. Repeating copies the exercises and leaves the new set list empty. Choose a matching planned block to keep the plan intact and measure time against it.

**Quick repeat** on Overview offers the latest eligible session for each of your three most recent workout names. Review the exercises and confirm the start. These shortcuts appear when no workout is running.

Add one or more exercises. Use a custom exercise for a machine or variation you want to track separately. A suggested set uses the last working set in this workout or the first working set of the previous comparable session. Tap a **Previous** value to copy its measurements into a new set. Adjust the weight or reps with the minus and plus controls, then confirm. The workout totals change only after confirmation. Open a saved set to correct it.

The comparison pairs the first completed working set with the first from the last session containing working sets for that exercise, and so on. Warm-ups and unfinished rows do not shift those pairs. The live summary shows duration, volume and the number of completed sets, including warm-ups.

Start **Rest** manually or turn on automatic rest in Workout settings. The timer and alert preferences belong to the device. Sound and vibration are separate choices, shared by every tab of one browser. Default and per-exercise rest accept 0 to 86,400 seconds. Background alerts depend on notification permissions and operating system scheduling. A suspended browser tab can delay a web alert.

**Finish** stops tracking. Use the summary to change the name, add notes or mark the workout partial. If another activity interrupts training, continue within two hours or merge the sessions later. Only linked training intervals count toward duration. Explicitly finishing closes the session.

- If you change an activity to an unrelated type, its saved exercises remain available. Restore the linked type, link another time entry or keep the records detached. Reconnecting to a single time entry without exercises combines notes and keeps any Habit credit.
- Discarding keeps the time by default. Choose deletion of recorded time only if you also want to remove the linked intervals. If a linked Actual Block changes after the Assistant prepares a deletion review, the workout and its time stay in place. Ask the Assistant again to review the current recordings.
- Habit credit is optional. Choose a Habit, a minimum duration (20 minutes by default) and whether time-only sessions qualify. Credit uses the existing Habit rules and can complete associated Tasks. Editing history does not award credit.
- After an initial sync, queued changes retain their original times and identifiers across app restarts. Reconnect the same account to sync them. If another device merged the selected Task Type, the workout follows the surviving type as long as it is linked to Workouts or falls under a linked type. Review conflicting edits before retrying. The review compares every field of a conflicting set and every setting in a settings change. An open settings form keeps your edits while another device saves. If both changed the same setting, the save is held for review. Changes to different settings are combined. For a deletion it lists the work that will be lost, marks what arrived since you confirmed and states whether recorded time is also deleted. Retry applies only to the version on screen. Later changes need another review. Opening the hosted site from a cold browser still requires access to the app and account.

## Read progress

**Overview** shows the current week, recent workouts and records. The set total includes completed warm-ups. Choose a day to see every finished session for that date in the reporting time zone.

**History** previews up to three exercises from each finished or disconnected workout. Each preview shows the working-set count and a **Top set**. This is the heaviest load, or the least assistance for assisted movements. Reps break ties. Bodyweight exercises use the most reps and timed exercises use the longest duration. The preview preserves the original unit even when the workout mixes kilograms and pounds.

Choose **Show all** to clear the day filter. To add a missing session, select a past date and choose **Log past workout**. Review the suggested 09:00–10:00 interval before saving.

**Exercises** supports names and aliases. Choose **Recent** or **Frequent** to narrow the library to exercises with recorded working sets in past sessions. Use **Filters** for equipment and muscle group. Repeating a list of exercises only affects frequency once you log working sets and finish the session.

Choose an exercise, then choose a period and a measure above its chart. Select a point to inspect the workout and its change from the preceding point in that period. **Frequency** groups workouts by week starting Monday and opens the latest workout that week. On web, use the arrow keys to move between points. Compare the same exercise ID for like-for-like results. The [progress service](../backend/app/services/workout_progress.py) converts loads to the reporting unit.

Completed non-warm-up sets contribute to working totals. Missing measurements do not create strength records. Volume is load times reps for total load, twice that for paired per-hand loads, and load times the sum of both sides for unilateral work. Bodyweight, assistance, added load and time are kept separate from total lifted volume. Estimated one-rep maximum uses the recorded single or the Epley estimate for 2–10 reps on compatible lifts.

Export a CSV from Workout settings. The account export also includes saved workouts, custom definitions, intervals and settings when the plugin is disabled. Account deletion includes the workout data.

## API and tools

[Migration 056](../backend/alembic/versions/056_workouts.py) adds an optional JSON document to each owner's Activity State. The [service](../backend/app/services/workouts.py) stores settings, revision, operation receipts, custom exercises and workouts keyed by UUID. Each workout stores ordered exercises, ordered sets and the sources of its [Actual Blocks](../backend/app/services/workout_activity.py). The existing activity journal controls the clock. Its lock covers both writes. A matching block without exercise details appears as a time-only workout.

The [built-in exercise library](../backend/app/services/exercise_library.py) uses original definitions. It has no third-party dataset or attribution requirement.

The [schema](../backend/app/schemas/workouts.py) defines command fields. `GET /activity/workouts` returns settings, linked type choices, matching plans, the exercise library and workout history. `POST /activity/workouts` accepts one command and returns the updated snapshot. `GET /activity/workouts/export.csv` returns the CSV. The Assistant and MCP connector use the same service. Only the interactive app can configure the plugin.

Read with `read_workouts` before submitting `record_workout`. Use the latest `revision` and a new UUID `operation_id` for each intent. For transport retries, resend the original body unchanged. For a new, identical set, use a new ID. If two clients edit the same set, reload and review the new values before retrying. Independent set additions can arrive after the workout stops without restarting it.

| Action | Fields |
| --- | --- |
| configure | App only. Supply a partial `settings` object. First activation accepts `enabled` with `create_type` or `task_type_ids`. |
| start | Optional `name`, `task_type_id`, `planned_block_id`, `repeat` or `resume`. Use an offset-aware `at` for an earlier start. To switch, confirm the current activity and include its ID in `expected_current`. |
| historical | Include offset-aware `start` and `end` in a free interval. Include `exercise` and `sets` to record a batch with the workout. |
| finish, discard | Supply `workout`. Discard keeps time unless `delete_time` is true. |
| merge, relink | Merge `workout` with `other`. Relink a detached workout with `restore_type` or an `attach` block ID. |
| create | Supply `custom` with name, equipment, mode and optional muscle and aliases. |
| add, move, remove | Supply `workout` and `exercise`. Add accepts `exercises` for a batch. Move uses a zero-based `position`. |
| log | Supply `workout`, `exercise` and ordered `sets`. Set `add_if_missing` to add a library exercise with its first sets. A set can contain weight, unit, reps, left_reps, right_reps, seconds, kind, notes and done. |
| edit, delete | Supply the exercise and workout IDs, `set_id` and the observed `expected_set`. Edit takes a single full replacement in `sets`. Omit the server's `completed` field from the replacement. |
| update | Supply `workout` and any of `name`, `notes` or `partial`. Include `exercise` for exercise notes. Omit `notes` to preserve them. Empty or whitespace-only text clears them. |

While the plugin is enabled, Assistant tracing omits model payloads and response text to keep workout history out of telemetry. The Assistant presents a confirmation card for changes. With review-later enabled, logging or correcting sets in the active workout can save immediately with Undo. An external connector needs a write grant and must confirm destructive actions with the user.

The Assistant checks each action before offering a review or logging sets immediately. Use `exercise` for a single exercise and `exercises` only to add a batch. A past workout can include one exercise with its sets. Conflicting selectors and fields that the action would ignore require a new request.

For a live start, the Assistant accepts `start` as an alias for `at`. If both are present they must identify the same instant. The review and receipt show that time for both starting and switching. Without an explicit time, tracking starts on confirmation. A review that clears notes names the workout or exercise affected. If an older pending review leaves out an effect, ask for a fresh review.

## Verify a workout

Use a disposable planner with Activity Tracking enabled. Never point the tests at a personal planner. Follow the [local setup](../README.md#run-locally) and [mobile verification steps](../AGENTS.md#verification).

1. Enable Workouts in a new planner and start Push. Log bench at 70 kg for 10, 9 and 8 reps. Log dumbbell shoulder press at 20 kg per hand for 10 and 9 reps.
2. Disconnect during logging, reopen and reconnect. Check that each set appears once. Finish and check the duration in Day.
3. Use **Quick repeat** for Push on a later day. Confirm bench shows the earlier values. Copy a previous set, adjust the reps and check that the totals only change on confirmation. Log 70 kg for 10, 10 and 9 reps. Compare the two sessions. Bench increases by 2 reps and 140 kg.
4. On a local synthetic single-user API at port 18371, run `uv run --frozen --project plugins/timebox python tests/mcp/workout_review.py` from the root. For the synthetic Alice Dev account at port 18054, set `WORKOUT_REVIEW_DEV=1`. This changes the second bench set of the earlier session to 10 and repeats the same command. Check for three sets, 1,960 kg, and a difference of 1 rep and 70 kg on both clients.
5. From Overview, choose a recorded date. Check the top set, open a workout and return to History. Check the selected date and clear it with **Show all**. In Exercises, check **Frequent** and open the bench volume chart. Check that the latest value shows a 70 kg increase, select the earlier point and return to the filtered list.
6. Switch accounts and check that the second planner has its own plugin setting and history.
7. In a fresh planner, create the Task Types Gym and Strength. Enable Workouts with Gym linked. Open Workouts, go offline, start a workout and log two sets. On another device, merge Gym into Strength. Reconnect and check that one workout appears under Strength with the original start time and both sets in order. For a start already held for review, choose **Review pending change → Retry change**.
8. Open a workout on two clients. Repeat this step with web, Android and iPhone as the first client. Leave **Remove exercise** or **Discard workout** open in the first while the second adds a set note. Wait for a refresh, then confirm. Check that the note is still saved and appears under **Review pending change**. Repeat with an open set edit while the second client clears **Completed**. The review should show both values. Discard a workout offline, then change only its recorded time in Day on the second client. Reconnect and check that the discard is held. The [web](../frontend/src/features/workouts/WorkoutConflicts.test.tsx), [Android](../android/app/src/test/java/com/timebox/android/data/workouts/WorkoutReviewTest.kt) and [iPhone](../ios/TimeboxTests/WorkoutStoreTests.swift) tests cover the stale confirmation and set conflict.
9. Open Workout settings on two clients. Repeat with web, Android and iPhone as the first client. Change **Rest** in the first and leave the form open. Save a different rest time and weight unit on the second, wait for a refresh, then save the first. Check that the newer rest time is still saved, that **Review pending change** shows both values and that the unit survives Retry. On iPhone, change the unit and an exercise rest time, go back and save. Both should persist. Set the Habit minimum to 360 minutes and rest to 3,615 seconds on web, then check that each iPhone stepper moves from those values. In two browser tabs, enable **Sound** in one and **Vibration** in the other. Both should stay on after a reload.

Run the following from the repository root. The browser test needs an empty synthetic planner on the specified web origin. It performs its own correction.

```sh
(cd backend && DATABASE_URL=sqlite:///:memory: uv run --locked --extra dev --extra eval --extra hosted python -m pytest tests/test_workouts.py tests/test_workout_plugin.py tests/test_workout_type_merge.py)
(cd frontend && WORKOUTS_REVIEW_URL=http://localhost:15371 npm run e2e -- --config workouts-local.config.mjs)
uv run --isolated --frozen --project plugins/timebox python -m unittest discover -s tests/mcp
```
