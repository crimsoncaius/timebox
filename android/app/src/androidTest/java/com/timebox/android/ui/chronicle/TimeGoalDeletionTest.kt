package com.timebox.android.ui.chronicle

import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import com.timebox.android.data.TimeboxRepository
import com.timebox.android.data.remote.*
import com.timebox.android.ui.theme.TimeboxTheme
import java.lang.reflect.Proxy
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test

class TimeGoalDeletionTest {
    @get:Rule val compose = createComposeRule()
    @Volatile private var deleted = false

    private fun showGoals(includeReading: Boolean = false) {
        val exercise = TimeGoalDto(1, 2, "exercise", "week", 1, "2026-09-14",
            targetMinutes = 120, nextTargetDate = "2026-09-28",
            period = GoalPeriodDto("2026-09-21", "2026-09-27", 120, 0.0, "in_progress", emptyList()), days = emptyMap())
        val reading = exercise.copy(id = 2, taskTypeId = 3, taskType = "reading")
        val api = Proxy.newProxyInstance(TimeboxApi::class.java.classLoader, arrayOf(TimeboxApi::class.java)) { _, method, _ ->
            when (method.name) {
                "timeGoals" -> TimeGoalsWeekDto("2026-09-27", "2026-09-21", "2026-09-14", "Asia/Singapore", "2026-09-27T12:00:00Z",
                    listOfNotNull(exercise.takeUnless { deleted }, reading.takeIf { includeReading }))
                "deleteTimeGoal" -> { deleted = true; Unit }
                else -> error(method.name)
            }
        } as TimeboxApi
        val vm = TimeGoalsViewModel(TimeboxRepository(api))
        compose.setContent {
            val state by vm.state.collectAsState()
            TimeboxTheme { TimeGoalsScreen(vm, state) }
        }
        compose.waitUntil(10_000) { compose.onAllNodesWithText("exercise").fetchSemanticsNodes().isNotEmpty() }
    }

    @Test fun expandingCollapsingAndDeletingOneGoalKeepsTheOtherOpen() {
        showGoals(includeReading = true)
        compose.onNodeWithText("exercise").performClick()
        compose.onNodeWithText("reading").performScrollTo().performClick()
        compose.onAllNodesWithContentDescription("Collapse goal").assertCountEquals(2)
        compose.onAllNodesWithContentDescription("Edit goal").assertCountEquals(2)
        compose.onNodeWithText("exercise").performScrollTo().performClick()
        compose.onNode(hasText("reading") and hasContentDescription("Collapse goal")).assertExists()
        compose.onAllNodesWithContentDescription("Delete goal").assertCountEquals(1)
        compose.onNodeWithText("exercise").performClick()
        compose.onAllNodesWithContentDescription("Delete goal")[0].performScrollTo().performClick()
        compose.onNodeWithText("Delete goal").performClick()
        compose.waitUntil(10_000) { compose.onAllNodesWithText("exercise").fetchSemanticsNodes().isEmpty() }
        compose.onNode(hasText("reading") and hasContentDescription("Collapse goal")).assertExists()
        compose.onNodeWithContentDescription("Edit goal").assertIsEnabled()
    }

    @Test fun goalsOfferDeletionWithoutArchiveAndRequireConfirmation() {
        showGoals()
        compose.onNodeWithText("Archive").assertDoesNotExist()
        compose.onNodeWithText("exercise").performClick()
        compose.onNodeWithText("View period & blocks").assertDoesNotExist()
        compose.onNodeWithContentDescription("Edit goal").assertIsEnabled()
        compose.onNodeWithText("Archive goal").assertDoesNotExist()
        compose.onNodeWithContentDescription("Delete goal").performScrollTo().performClick()
        compose.onNodeWithText("Delete this goal?").assertIsDisplayed()
        compose.onNodeWithText("Cancel").performClick()
        compose.runOnIdle { assertFalse(deleted) }
        compose.onNodeWithContentDescription("Delete goal").performClick()
        compose.onNode(hasText("Delete goal") and hasAnyAncestor(
            isDialog() and hasAnyDescendant(hasText("Delete this goal?")))).performClick()
        compose.waitUntil(10_000) { compose.onAllNodesWithText("No time goals for this week").fetchSemanticsNodes().isNotEmpty() }
        compose.runOnIdle { assertTrue(deleted) }
    }
}
