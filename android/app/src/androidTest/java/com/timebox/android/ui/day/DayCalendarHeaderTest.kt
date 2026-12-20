package com.timebox.android.ui.day

import androidx.compose.runtime.setValue
import androidx.compose.runtime.getValue
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.assertHasNoClickAction
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.assertIsSelected
import androidx.compose.ui.test.hasContentDescription
import androidx.compose.ui.test.hasStateDescription
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.test.swipeLeft
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import com.timebox.android.ui.planning.PlanningSessionState
import com.timebox.android.ui.theme.TimeboxTheme
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import java.time.LocalDate

class DayCalendarHeaderTest {
    @get:Rule val compose = createComposeRule()

    @Test
    fun abbreviatedDateTitleRemainsOneLineWithoutMovingHeader() {
        compose.setContent {
            TimeboxTheme(darkTheme = false) {
                var selectedDate by remember { mutableStateOf(LocalDate.of(2026, 8, 31)) }
                DayCalendarHeader(
                    selectedDate = selectedDate,
                    today = LocalDate.of(2026, 9, 2),
                    isPlanningMode = false,
                    onSetPlanningMode = {},
                    onSelectDate = { selectedDate = it },
                    onNavigateToday = { selectedDate = it },
                )
            }
        }

        val shortDateTitleHeight = compose.onNodeWithText("31 August")
            .fetchSemanticsNode().boundsInRoot.height
        val shortDateHeaderBottom = compose.onNodeWithTag("day-header")
            .fetchSemanticsNode().boundsInRoot.bottom

        compose.onNodeWithContentDescription("Wednesday, September 2, 2026").performClick()
        compose.waitForIdle()

        val longDateTitleHeight = compose.onNodeWithText("2 September")
            .fetchSemanticsNode().boundsInRoot.height
        val longDateHeaderBottom = compose.onNodeWithTag("day-header")
            .fetchSemanticsNode().boundsInRoot.bottom
        assertEquals(shortDateTitleHeight, longDateTitleHeight, 0.5f)
        assertEquals(shortDateHeaderBottom, longDateHeaderBottom, 0.5f)
    }

    @Test
    fun loadingDayShowsOneFullWidthIndicatorAtCalendarEdge() {
        showDay(DayUiState(date = LocalDate.of(2026, 8, 28)))
        val header = compose.onNodeWithTag("day-header").fetchSemanticsNode().boundsInRoot
        val progress = compose.onAllNodes(SemanticsMatcher.keyIsDefined(SemanticsProperties.ProgressBarRangeInfo))
            .fetchSemanticsNodes().map { it.boundsInRoot }.single { it.width == header.width }
        assertEquals(header.bottom, progress.center.y, 1f)
    }

    @Test
    fun weekSwipePreviewsTheIncomingWeekBeforeNavigationSettles() {
        val selected = LocalDate.of(2026, 8, 28)
        val navigated = mutableListOf<LocalDate>()
        compose.mainClock.autoAdvance = false

        showDay(
            state = DayUiState(date = selected, today = selected),
            onDateSettled = navigated::add,
        )

        compose.onNodeWithContentDescription("Week dates").performTouchInput { swipeLeft() }

        compose.onNodeWithContentDescription("Friday, September 4, 2026").assertIsDisplayed()
        compose.runOnIdle { assertTrue(navigated.isEmpty()) }

        compose.mainClock.advanceTimeBy(1_000)
        compose.runOnIdle { assertEquals(listOf(LocalDate.of(2026, 9, 4)), navigated) }
    }

    @Test
    fun weekShowsSevenDatesAndSupportsDateTodayAndWeekNavigation() {
        val selected = LocalDate.of(2026, 8, 28)
        val today = LocalDate.of(2026, 8, 30)
        val navigated = mutableListOf<LocalDate>()
        var todayNavigation: LocalDate? = null

        showDay(
            state = DayUiState(date = selected, today = today),
            onDateSettled = navigated::add,
            onNavigateToday = { todayNavigation = it },
        )

        listOf(
            "Monday, August 24, 2026",
            "Tuesday, August 25, 2026",
            "Wednesday, August 26, 2026",
            "Thursday, August 27, 2026",
            "Friday, August 28, 2026",
            "Saturday, August 29, 2026",
            "Sunday, August 30, 2026",
        ).forEach { compose.onNodeWithContentDescription(it).fetchSemanticsNode() }
        compose.onNodeWithContentDescription("Friday, August 28, 2026").assertIsSelected()

        compose.onNodeWithContentDescription("Wednesday, August 26, 2026").performClick()
        compose.onNodeWithContentDescription("Week dates").performTouchInput { swipeLeft() }
        compose.onNodeWithContentDescription("Go to today")
            .assertIsDisplayed()
            .assertIsEnabled()
            .performClick()

        compose.runOnIdle {
            assertEquals(listOf(LocalDate.of(2026, 8, 26), LocalDate.of(2026, 9, 4)), navigated)
            assertEquals(today, todayNavigation)
        }
    }

    @Test
    fun todayRemainsActionableOnTodayToReturnToNow() {
        val selected = LocalDate.of(2026, 8, 28)
        var requested: LocalDate? = null
        showDay(
            state = DayUiState(date = selected, today = selected),
            onNavigateToday = { requested = it },
        )
        compose.onNodeWithText("Day").assertIsDisplayed()
        compose.onNodeWithContentDescription("Viewing today").assertIsDisplayed().assertIsEnabled().performClick()
        compose.runOnIdle { assertEquals(selected, requested) }
    }

    @Test
    fun todayIsDisabledUntilBackendDateIsResolved() {
        showDay(state = DayUiState(date = LocalDate.of(2026, 8, 28), today = null))
        compose.onNodeWithContentDescription("Today unavailable").assertIsDisplayed().assertIsNotEnabled()
    }

    @Test
    fun titleRowHoldsDatePlanningAndViewOptionsWithoutAMonthMode() {
        var planning = false

        showDay(
            state = DayUiState(
                date = LocalDate.of(2026, 8, 28),
                today = LocalDate.of(2026, 8, 30),
                hasLoadedDay = true,
            ),
            onSetPlanningMode = { planning = it },
        )

        compose.onNodeWithText("28 August").assertIsDisplayed()
        compose.onNodeWithContentDescription("Selected date, Friday, August 28, 2026").assertHasNoClickAction()
        compose.onNodeWithText("Go to today").assertIsDisplayed()
        compose.onNodeWithContentDescription("Display settings").assertIsDisplayed()
        compose.onNodeWithText("Month").assertDoesNotExist()
        compose.onNodeWithTag("planning-mode-action").assertIsDisplayed()
        compose.onNodeWithText("Plan").performClick()

        compose.runOnIdle { assertTrue(planning) }
    }

    @Test
    fun planningWaitsForFirstLoadedDay() {
        showDay(state = DayUiState())
        compose.onNodeWithTag("planning-mode-action").assertIsNotEnabled()
    }

    @Test
    fun planningModeUsesDoneAction() {
        var committed = false

        showDay(
            state = DayUiState(
                date = LocalDate.of(2026, 8, 28),
                today = LocalDate.of(2026, 8, 28),
                planning = PlanningSessionState(active = true),
            ),
            onCommitPlanningMode = { committed = true },
        )

        compose.onNodeWithText("Done").performClick()
        compose.runOnIdle { assertTrue(committed) }
    }

    private fun showDay(
        state: DayUiState,
        onDateSettled: (LocalDate) -> Unit = {},
        onNavigateToday: (LocalDate) -> Unit = {},
        onSetPlanningMode: (Boolean) -> Unit = {},
        onCommitPlanningMode: () -> Unit = {},
    ) {
        compose.setContent {
            TimeboxTheme(darkTheme = false) {
                DayScreen(
                    state = state,
                    onNavigateToday = onNavigateToday,
                    onDateSettled = onDateSettled,
                    onRetry = {}, onTapSlot = { _, _, _ -> }, onSelectBlock = {},
                    onCommitMove = { _, _ -> }, onDismissSheet = {}, onChooseType = {},
                    onTypeQueryChange = {}, onCreateType = {}, onNoteChange = {},
                    onDeleteSelected = {},
                    onConfirmSelectedTaskCompletion = {},
                    onReopenSelectedTask = {}, onOpenLinkedTask = {},
                    onSetPlanningMode = onSetPlanningMode, onPlanTask = { _, _ -> },
                    onCommitPlanningMode = onCommitPlanningMode,
                    onArmAccessibleTask = {}, onRetryReadyTasks = {},
                )
            }
        }
    }
}
