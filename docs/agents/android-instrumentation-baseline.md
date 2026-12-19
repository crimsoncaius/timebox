# Android instrumentation baseline

## Apple Silicon helper verification — 2026-12-18

The focused `ActivityInstantPlatformTest` passed on the managed Android 36.1
Google Play ARM64 image. This verifies the [macOS instrumentation workflow](android-emulators.md#acquire-and-use)
only. The full-suite results below describe earlier x86_64 runs. Reproduce
uncertain failures on the base revision with the same image and test filter
before classifying them as pre-existing.

## Audit fixes follow-up — 2026-11-06

The focused `SettingsNotificationTest` and `RoutineScreenTest` run passed all
11 cases on managed `timebox-agent-15` (Android 36). The stale denied-permission
copy assertion listed below was corrected to the existing production wording.
New cases cover named switches, API key masking, and visible routine exits during
loading and failure. This removes that Settings assertion from the current known
failures; the other full-suite failures and flakes below were not re-evaluated.
Evidence: [focused device results](../reports/audit-2026-11-06/android/fixed-device-tests.xml).

## Assistant follow-up — 2026-10-24

On managed `timebox-agent-07` (Android 36), six Assistant cases also fail with
the unchanged production screens from `434fe6bd`. These reproduced with the same
assertions before and after the conversation-reset fix:

- `AssistantScreenTest#sentQuestionStaysAtSameHorizontalPositionBeforeReply`: `Thinking…` is not displayed.
- `AssistantScreenTest#historicalResponseRendersTextAndSupportedCardsWithoutRetiredPlan`: saved-response text is not found by `performScrollTo`.
- `AssistantReviewTest#startCorrectsCategoryAndNameWithoutSendingEndAndMarksReviewed`: `Change` is not found after opening correction.
- `AssistantReviewTest#lostReplyRetriesExactOperationAndDoesNotEnableAnotherEdit` and `#rejectedSaveKeepsDraftEditableAndNextEditGetsNewIdentity`: `Save correction` is not found.
- `AssistantReviewTest#stopOffersOnlyStoppedTimeAndPreservesOtherFields`: `Correct stop` is not displayed.

This establishes the failures, not their causes. The three conversation reset,
draft reset, and saved-task-result navigation cases passed in the initial fixed
run. A repeat passed the fresh-conversation and saved-result cases again, but
`multilineDraftSurvivesStopAndResetClearsIt` timed out waiting for its fixture
card after five seconds; that case was intermittent in these runs.

First recorded execution of `android/app/src/androidTest`: 208 cases across 39 files,
on the managed pool's `timebox-agent-04` (stock Android 36 Google Play x86_64,
1080x2424 at density 420). Before this, the suite had only ever been compiled.

19 cases fail. None is a regression: every one of the 14 reproducible failures was
run against `master` at `53c4d99` and fails there identically. The other 5 are flaky.

Re-establish the baseline with `scripts/android-emulator.py`, per
`docs/agents/android-emulators.md`. Do not run the backend or frontend suites at the
same time; see "Load" below.

## Already broken (14)

Confirmed failing on `master`. Each asserts something the application does not
present, so none of them can ever have passed.

| Case | Asserts |
| --- | --- |
| `BlockSheetTest` x3 (`taskBackedActualName…`, `standaloneActualName…`, `standaloneActualDraftNames…`) | A `block-name-input` on the Actual lane. `BlockSheet` returns into `ActivityActualEditor` for that lane, which has no such field. |
| `DayTimelineGestureTest` x6 (`cancelledDaySwipe…`, `nextDaySwipe…`, `previousDaySwipe…`, `actualBlockMoves…`, `actualBlockResize…`, `scrollingKeepsBlocksLockedToHourGutter`) | Header text and block geometry. The date title is in the semantics tree but not displayed, so this is device geometry rather than logic. |
| `DayCalendarHeaderTest#titleLedHeaderSeparatesDateNavigationPlanningAndCalendarMode` | `"Fri, August 28"` displayed (line 322). Same not-displayed signature. |
| `ActivityCorrectionTest#earlierDayEditorRejectsGapAndRequiresOccurrenceBeforeSavingOffline` | A `Start` field carrying `2025-11-01T23:30`. |
| `PlanModeScreenTest#draftPlannedBlockResizeGroovesStartImmediatelyAndExpandDuration` | A resize-groove result; fails an inline `check` at line 740. |
| `SettingsNotificationTest#deniedPermissionExplainsBothReminderStoresAndOffersBothRecoveryPaths` | `"cannot display either until notifications are enabled"`. `SettingsScreen.kt:224` says `"cannot display any reminders until notifications are enabled"`, so the copy moved and the test did not. |
| `DarkThemeScreenshotTest#recurringEditorUsesGroupedSectionsAndQuietSelections` | Scrolls to `"Server preview"`, a string that appears nowhere outside this test. |

Whether the test or the application is wrong is a product question in each case,
particularly for the geometry group: it depends on whether the date title is meant
to stay visible at this display size. The emulator profile is a stock Android
baseline, not the physical phone these were likely written against.

## Flaky (5)

| Case | Symptom |
| --- | --- |
| `ActivityTrackingTest#pendingQuestionDismissesToWaitingAndReopensOnlyExplicitlyInFocus` | `RootViewWithoutFocusException` |
| `ActivityTrackingTest#explicitUnspecifiedStartTypeFirstSwitchAndStop` | `ComposeTimeoutException` after 5000 ms |
| `ElapsedDurationDisplayTest#focusShowsHoursAndSeconds` | `Activity never becomes … "[DESTROYED]"` |
| `LogTimeFormTest#overnightDurationIsValidButReversedRangeCannotSave` | — |
| `TaskComposerDismissTest#keepEditingAfterSystemBackLeavesDraftVisibleAndUsable` | `RootViewWithoutFocusException` |

The first four failed only while the backend and frontend suites were running
concurrently and passed on a quiet machine. The fifth fails on a quiet machine too,
three times in six observations, and passes on `master`; it presses system back, so
it contends for window focus on its own.

## Load

The first full run aborted partway with
`INSTRUMENTATION_ABORTED: System has crashed`, leaving 42 cases unrun, while six
backend pytest runs and a vitest run were executing beside it. Re-running those 42
alone completed cleanly. Give the emulator the machine.

## Reproducing a subset

```powershell
python scripts/android-emulator.py gradle TOKEN connectedDebugAndroidTest `
  "-Pandroid.testInstrumentationRunnerArguments.class=com.timebox.android.ui.day.BlockSheetTest"
```

Comma-separate several, and use `Class#method` for one case. Results land in
`android/app/build/outputs/androidTest-results/connected/debug/*.xml`, which carries
the stack traces; the console output does not always include them.


## Follow-up review

The `DayCalendarHeaderTest#titleLedHeaderSeparatesDateNavigationPlanningAndCalendarMode`
assertion was reproduced again during completion of the refactor. `assertIsDisplayed`
alone does not establish a geometry defect: it also fails when no matching node exists.
`DayScreen` requests the compact date, whose visible text is `Fri, Aug 28`; the test
still expected `Fri, August 28`. The corrected test also asserts the full accessibility
description, `Selected date, Friday, August 28, 2026`. The original baseline above is
historical; do not use its geometry diagnosis for this particular case.


The refactor's completion review also exposed a timing dependency in
`TimeboxAppReadyToPlanTest#serverLifecycleRejectionIsAuthoritativeAcrossAppNavigation`.
It clicked `Completed  1` immediately after resuming a failed request. Its preceding
"Add action absent" assertion was already true while the request was pending, so it
did not wait for reconciliation. The test now waits for the completed count before
clicking; it continues to assert the task's lifecycle and absence from Day planning.
This case failed with the extracted graph and passed with the pre-extraction graph;
the explicit wait then passed with the extracted graph without a production behavior
change. Treat the previous pass as timing-dependent, not proof that reconciliation
had completed synchronously.


Final focused verification after these corrections: all 55 cases in
`DayCalendarHeaderTest`, `TimeboxAppReadyToPlanTest`, and `BattlePlanScreenTest`
passed on `timebox-agent-13` (`emulator-5604`). This includes a new regression for
Plan remaining disabled before the first successful day load. The other historical
baseline failures were not reclassified or retested by this focused run.

The Ponytail cleanup replaced tests of the retired recurring screens with six
`RoutineScreenTest` cases and retargeted the stale recurring screenshot to
`DarkThemeScreenshotTest#routineCreationUsesFocusedFields`. Five Trash undo tests
in `BattlePlanScreenTest` also needed retargeting to `UndoNoticeHost`: their old
classes no longer existed, preventing instrumentation compilation. All 12 focused
cases passed on `timebox-agent-02` (`emulator-5582`). The first attempt ended with
an instrumentation process crash during fresh emulator startup; the rerun passed.
The historical recurring screenshot failure above no longer applies.

The Settings reorganization aligned `SettingsNotificationTest` with the current
notification copy and grouped layout; it now passes. The historical failure above
no longer applies.

## Essential-test cleanup — 2026-10-09

The three legacy Actual-lane `BlockSheetTest` cases, screenshot generator, and
duplicate first-frame swipe and Actual move/resize cases were removed. The retained
cancelled-swipe test now expects the compact date. `scrollingKeepsBlocksLockedToHourGutter`
now measures unclipped bounds rather than coordinates that collapse to zero off screen.
The short-Actual resize test now zooms to expose its handles and places the completed
block before the fixture's current time. Both corrected geometry tests pass on
`timebox-agent-04`; the gutter failure above no longer applies.

Validation covered 71 cases in the seven edited instrumentation classes: 69 passed
in the first run, and the two corrected geometry cases passed on focused rerun.
The remaining historical failures outside those classes were not retested.
