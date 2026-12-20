package com.timebox.android.ui.battleplan

import androidx.compose.runtime.*
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import com.timebox.android.data.Project
import com.timebox.android.data.remote.BattleTaskDto
import com.timebox.android.data.toModel
import com.timebox.android.ui.theme.TimeboxTheme
import org.junit.Rule
import org.junit.Test
import java.time.Instant

class MoveProjectMenuItemTest {
    @get:Rule val compose = createComposeRule()
    private val task = BattleTaskDto(id = 1, projectId = 3, title = "Review concepts", description = "Keep notes",
        readyToPlan = true, status = "open", position = 0, createdAt = "2026-09-07T00:00:00Z", updatedAt = "2026-09-07T00:00:00Z").toModel()
    private val projects = listOf(Project(3, "Website", Instant.EPOCH, Instant.EPOCH), Project(4, "Studio", Instant.EPOCH, Instant.EPOCH))

    private val moves = mutableListOf<Int?>()

    private fun openMenu(available: () -> List<Project> = { projects }) {
        compose.setContent {
            TimeboxTheme {
                BattlePlanScreen(
                    state = BattlePlanUiState(loading = false, tasks = listOf(task), projects = available()),
                    onRetry = {},
                    projectActions = BattlePlanProjectActions(moveTaskTo = { _, id -> moves.add(id) }),
                )
            }
        }
        compose.onNodeWithContentDescription("Actions for Review concepts").performClick()
        compose.onNodeWithText("Move to project").performClick()
        compose.waitForIdle()
    }

    @Test fun projectListReplacesActionsAndBackMakesNoChange() {
        openMenu()
        compose.onNodeWithTag("battle-plan-task-actions-menu").assertExists()
        compose.onNodeWithText("Current").assertExists()
        compose.onNodeWithText("Block task").assertDoesNotExist()
        compose.onNodeWithText("Move").assertDoesNotExist()
        compose.onNodeWithText("Move to project").performClick()
        compose.onNodeWithText("Block task").assertExists()
        compose.onNodeWithText("Studio").assertDoesNotExist()
        compose.runOnIdle { check(moves.isEmpty()) }
    }

    @Test fun tappingDestinationImmediatelyMovesOnceAndClosesMenu() {
        openMenu()
        compose.onNodeWithText("Studio").performClick()
        compose.onNodeWithTag("battle-plan-task-actions-menu").assertDoesNotExist()
        compose.runOnIdle { check(moves == listOf(4)) }
    }

    @Test fun removedDestinationDisappearsAndAdminRemainsAvailable() {
        var available by mutableStateOf(projects)
        openMenu { available }
        compose.runOnIdle { available = projects.take(1) }
        compose.onNodeWithText("Studio").assertDoesNotExist()
        compose.onNodeWithText("Admin").performClick()
        compose.runOnIdle { check(moves == listOf<Int?>(null)) }
    }

    @Test fun searchFiltersLongListsInPlace() {
        openMenu { projects + (5..12).map { Project(it, "Other $it", Instant.EPOCH, Instant.EPOCH) } }
        compose.onNode(hasSetTextAction()).performTextInput("studio")
        compose.onNodeWithText("Admin").assertDoesNotExist()
        compose.onNodeWithText("Studio").performClick()
        compose.runOnIdle { check(moves == listOf(4)) }
    }
}
