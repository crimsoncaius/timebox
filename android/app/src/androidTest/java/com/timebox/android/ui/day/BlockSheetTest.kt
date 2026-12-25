package com.timebox.android.ui.day

import androidx.compose.runtime.setValue
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onFirst
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.test.performSemanticsAction
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTextInput
import androidx.compose.ui.test.performTextReplacement
import androidx.compose.ui.test.assertTextEquals
import com.timebox.android.data.Day
import com.timebox.android.data.Lane
import com.timebox.android.data.LinkedTask
import com.timebox.android.data.TaskStatus
import com.timebox.android.data.TimeBlock
import com.timebox.android.data.remote.GoogleBlockDto
import com.timebox.android.ui.theme.TimeboxTheme
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import java.time.LocalDate

class BlockSheetTest {
    @get:Rule val compose = createComposeRule()

    @Test
    fun tasklessPlannedDraftNamesBeforeTaskTypeAndCreatesWithoutChoosingOne() {
        var createdName: String? = null
        compose.setContent {
            var state by remember {
                mutableStateOf(
                    DayUiState(
                        draft = Draft(java.time.LocalDate.now(), Lane.Planned, 18 * 60, 19 * 60),
                    )
                )
            }
            TimeboxTheme(darkTheme = false) {
                BlockSheet(
                    state = state,
                    onDismiss = {},
                    onChooseType = {},
                    onTypeQueryChange = {},
                    onCreateType = {},
                    onNameChange = { state = state.copy(nameInput = it) },
                    onNoteChange = {},
                    onCreateDraft = { createdName = state.nameInput },
                    onDelete = {},
                    onConfirmTaskCompletion = {},
                    onReopenTask = {},
                    onOpenLinkedTask = {},
                )
            }
        }

        val nameTop = compose.onAllNodesWithText("Name", substring = true).onFirst().fetchSemanticsNode().boundsInRoot.top
        val taskTypeTop = compose.onNodeWithText("Task Type").fetchSemanticsNode().boundsInRoot.top
        assertTrue(nameTop < taskTypeTop)
        compose.onNodeWithTag("block-name-input").performTextInput("Dinner with Alex")
        compose.onNodeWithText("Create block").performClick()
        compose.runOnIdle { assertEquals("Dinner with Alex", createdName) }
    }

    @Test
    fun taskBackedPlannedNameCanBeChangedAndReloadedSeparatelyFromLinkedContext() {
        showTaskBackedNameEditor(Lane.Planned, plannedBlockId = null)

        compose.onNodeWithText("Prepare launch").fetchSemanticsNode()
        val name = compose.onNodeWithTag("block-name-input")
        name.assertTextEquals("Outline session")
        name.performTextReplacement("Review session")
        name.assertTextEquals("Review session")
        compose.onNodeWithText("Keep this note").fetchSemanticsNode()
    }

    private fun showTaskBackedNameEditor(lane: Lane, plannedBlockId: Int?) {
        val date = LocalDate.of(2026, 8, 30)
        val task = LinkedTask(
            id = 42,
            title = "Prepare launch",
            status = TaskStatus.InProgress,
            taskTypeId = 3,
            archivedAt = null,
            deletedAt = null,
        )
        val block = TimeBlock(
            id = if (lane == Lane.Actual) -4 else 4,
            lane = lane,
            taskTypeId = 3,
            taskTypeName = "Deep work",
            taskId = task.id,
            task = task,
            note = "Keep this note",
            plannedBlockId = plannedBlockId,
            actualBlockId = if (lane == Lane.Actual) 4 else null,
            startMinute = 18 * 60,
            endMinute = 19 * 60,
            name = "Outline session",
        )
        showSavedBlock(date, block)
    }

    @Test fun invalidEventLinkLeavesTheSheetOpenWithFeedback() {
        showSavedBlock(LocalDate.now().plusDays(2), TimeBlock(
            id = 8, lane = Lane.Planned, taskTypeId = 3, taskTypeName = "Design",
            taskId = null, task = null, note = "Bring sketches", plannedBlockId = null,
            startMinute = 750, endMinute = 900, name = "Studio session",
            googleCalendar = GoogleBlockDto("fixture", url = "invalid"),
        ))
        compose.onNodeWithContentDescription("Open source event").performSemanticsAction(SemanticsActions.OnClick)
        compose.onNodeWithText("Couldn’t open the event.", substring = true).assertExists()
        compose.onNodeWithText("Bring sketches").assertExists()
    }

    @Test
    fun futureGoogleEventShowsTitleAndSourceWithoutDisabledTimeFieldsOrZeroLengthActual() {
        val date = LocalDate.now().plusDays(2)
        showSavedBlock(date, TimeBlock(
            id = 8, lane = Lane.Planned, taskTypeId = 3, taskTypeName = "Design",
            taskId = null, task = null, note = "Bring sketches", plannedBlockId = null,
            startMinute = 750, endMinute = 900, name = "Studio session",
            googleCalendar = GoogleBlockDto("fixture", url = "https://example.invalid/event"),
        ))

        val range = compose.onNodeWithText("12:30 – 15:00").fetchSemanticsNode()
        val title = compose.onNodeWithText("Studio session").fetchSemanticsNode()
        val source = compose.onNodeWithContentDescription("Open source event").fetchSemanticsNode()
        assertTrue(range.boundsInRoot.top < title.boundsInRoot.top)
        assertTrue(title.boundsInRoot.top < source.boundsInRoot.top)
        compose.onNodeWithContentDescription("Start time").assertDoesNotExist()
        compose.onNodeWithContentDescription("End time").assertDoesNotExist()
        compose.onNodeWithTag("block-name-input").assertDoesNotExist()
        compose.onNodeWithText("12:30 – 12:30").assertDoesNotExist()
        val status = compose.onNodeWithText("Record Actual time after the event starts.").fetchSemanticsNode()
        val local = compose.onNodeWithText("ONLY IN TIMEBOX").fetchSemanticsNode()
        assertTrue(source.boundsInRoot.top < status.boundsInRoot.top)
        assertTrue(status.boundsInRoot.top < local.boundsInRoot.top)
        compose.onNodeWithText("Task Type").assertExists()
        compose.onNodeWithText("Bring sketches").assertExists()
    }

    private fun showSavedBlock(date: LocalDate, block: TimeBlock) {
        compose.setContent {
            var state by remember {
                mutableStateOf(
                    DayUiState(
                        date = date,
                        pages = mapOf(
                            date to DayPageState(
                                day = Day(
                                    date = date,
                                    blocks = listOf(block),
                                    timezone = "Asia/Singapore",
                                    today = date,
                                    serverNowMinute = 9 * 60,
                                ),
                                loading = false,
                                materialized = true,
                            )
                        ),
                        selected = BlockRef(date, block.id),
                        nameInput = block.name.orEmpty(),
                        noteInput = block.note.orEmpty(),
                    )
                )
            }
            TimeboxTheme(darkTheme = false) {
                BlockSheet(
                    state = state,
                    onDismiss = {},
                    onChooseType = {},
                    onTypeQueryChange = {},
                    onCreateType = {},
                    onNameChange = { state = state.copy(nameInput = it) },
                    onNoteChange = { state = state.copy(noteInput = it) },
                    onCreateDraft = {},
                    onDelete = {},
                    onConfirmTaskCompletion = {},
                    onReopenTask = {},
                    onOpenLinkedTask = {},
                )
            }
        }
    }
}
