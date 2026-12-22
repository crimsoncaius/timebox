# Day, Recurring Tasks and Habits verification

Run these commands from the repository root on a Mac with Xcode 16 or later.

## Fast checks

The Day tests in TimeboxCore run without a simulator, backend or model provider.

~~~sh
swift test --package-path ios/TimeboxCore --filter '(DayPlanning|DayViewport)'
~~~

They cover the reporting clock and Monday boundary, skipped and repeated hours, the instant under a pinch, day swipes, short and overnight cards, per-session list and scroll restoration, staged placements, stale edits, exact intervals, Task Type defaults, Assistant answers and the next available slot.

## Disposable API journeys

The [account verification runner](verify_account.py) runs these journeys through the Swift package with `TIMEBOX_DAY_FIXTURE=1`. To run them without a simulator, follow the prerequisites in [the iPhone fixture guide](README.md) and start a fresh disposable fixture. The tests share New User and run serially. The proxy needs port 18268 and the API needs 18269.

~~~sh
backend/.venv/bin/python ios/Testing/fixture.py serve --port 18268
~~~

After the server reports it is ready, run the following command in a second terminal.

~~~sh
TIMEBOX_DAY_FIXTURE=1 swift test --package-path ios/TimeboxCore --filter DayFixtureTests
~~~

The [Day test](../TimeboxCore/Tests/TimeboxCoreTests/DayFixtureTests.swift) commits a one-minute placement and a second date together. A fresh reader verifies both dates, saves a Supporting Note and attempts a stale deletion. The test moves the saved interval across midnight and signs in again to verify its projections. A conflicting second placement must leave the first date untouched. The final checks cover deletion on both dates and an explicit Task Type override.

The [routine tests](../TimeboxCore/Tests/TimeboxCoreTests/DayRoutineFixtureTests.swift) use the app’s [request builders](../TimeboxCore/Sources/TimeboxCore/RecurringDraft.swift). They read the reporting date from the server and cover these journeys alongside [per-item exceptions](../TimeboxCore/Tests/TimeboxCoreTests/RecurringHabitTests.swift).

1. Preview a daily series that starts yesterday, require backfill confirmation and verify today’s preplanned block. Check a single item yesterday, rename it and read the original tick from a fresh session. Tick the whole Habit today, verify the calendar, undo the tick, stop tracking the Habit and check pause, resume, end and deletion.
2. Occupy a slot before creating a recurring series. Add the unscheduled occurrence to Ready to Plan and verify its eligibility through a fresh planner snapshot.
3. Record three sessions for a daily quota of two and remove the extra session. Complete and undo a weekly Session Task, then change the series to monthly.
4. Save a series-wide Habit switch and different per-item choices in a single change. Check both the weekly Habit view and the recurring template from a second session.

Press **Ctrl+C** in the fixture terminal to discard the temporary database. For parallel checks, choose another free port pair, pass the lower port to the fixture and set TIMEBOX_DAY_FIXTURE_PORT to that same port for the test. The test connects only to loopback.

## iPhone interaction checks

[DayPlanningStoreTests](../TimeboxTests/DayPlanningStoreTests.swift) cover the account-backed view model. The [layout test](../TimeboxUITests/DayLayoutUITests.swift) checks 44-point header controls, separate timeline and task columns, placing a Task and discarding the draft, the disabled action on an unchanged block, and a five-minute adjustment. **Keep editing** retains the new range. **Discard changes** restores the original. For hands-on checks, [populate a synthetic Day](../README.md#review-a-populated-day).

1. Scroll to a late block, pinch to zoom, hide tracking and switch to Tasks. Returning to Day should retain the date, scroll position and zoom. The tracking status button restores the controls. Visibility survives an app relaunch. The account's visited dates and scroll positions expire with its session.
2. Tap the sliders on Day and check that **Week strip**, **Activity Tracking**, **Untracked time**, **Reset zoom** and **Done** are visible. Tap **More options (…)** and enable **Show blocks as a list**. Select a short planned block, open **Move or resize** and choose **Block**, **Start** or **End** to adjust the interval by one or five minutes. Check the same path with VoiceOver. A repeated time should announce the second occurrence.
3. Turn on a larger accessibility text size and Reduce Motion. Check date navigation, the Plan Task picker, a Supporting Note, time controls and Cancel. The list appears automatically.
4. Choose **Plan**, select an Active Task and tap **Set time**. The editor’s **Done** returns to the plan with a dashed preview. **Cancel → Discard placements** restores the original timeline. Repeat with a drag onto an empty slot and save with the header’s **Done**. Compare the saved interval with Android using the same account.
5. On **Habits**, tap **Add habit** and check the full date. A December start should show a localized month name. **Repeat** expands the sheet. Cancel without changing anything. **Create habit** should stay disabled while the name is empty.
6. On a Day with a current plan, **Start** begins tracking it. Open **Focus → Notes**, check whether the field is the Task Description or a Supporting Note, then cancel. **Exit Focus** should leave tracking active. In **Switch**, choose **Custom** and compare the preview with later plans. Cancel and choose **Stop**. Tap an earlier point in the timeline, verify the proposed interval and choose **Now** to reset it. Stop from just one device and check the other catches up.
7. In a scripted Assistant session, use a time-range question. Find the next slot. Turn the Start wheel and check the draft moves with the same duration, then turn End and check the duration pill follows. Dismiss. No planner command should be queued. Repeat with Schedule, inspect the saved block, then use the server-provided Undo action. See [Q19](../../docs/ios/verification.md) for recovery checks.
