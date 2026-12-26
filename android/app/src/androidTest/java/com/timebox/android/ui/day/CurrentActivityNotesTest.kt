package com.timebox.android.ui.day

import androidx.compose.runtime.collectAsState
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import com.timebox.android.data.*
import com.timebox.android.data.remote.*
import com.timebox.android.ui.focus.FocusMode
import com.timebox.android.ui.theme.TimeboxTheme
import kotlinx.coroutines.runBlocking
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import java.lang.reflect.Proxy
import java.util.concurrent.atomic.AtomicReference

class CurrentActivityNotesTest {
    @get:Rule val compose = createComposeRule()

    @Test fun focusNotesSurviveRemoteStopUntilExplicitDiscard() = verifyStaleFocusNotes(saveBeforeRefresh = false)
    @Test fun focusNotesSurviveRejectedSaveAndSwitch() = verifyStaleFocusNotes(saveBeforeRefresh = true)

    private fun verifyStaleFocusNotes(saveBeforeRefresh: Boolean) {
        val at = "2026-09-11T10:00:00Z"
        val a = ActualBlockDto(1, 1, TaskTypeDto(1, "Design"), name = "A", note = "Original",
            startAt = at, createdAt = at, updatedAt = at)
        val initial = ActivitySnapshotDto(cursor = 1, serverAt = "2026-09-11T14:00:00Z", reportingTimezone = "UTC",
            offlineReady = true, current = a, records = listOf(a))
        val b = if (saveBeforeRefresh) a.copy(id = 2, name = "B", note = "Keep B", startAt = initial.serverAt) else null
        val changed = initial.copy(cursor = 2, current = b, records = listOfNotNull(a.copy(endAt = initial.serverAt), b))
        val server = AtomicReference(initial)
        val writes = mutableListOf<ActivityCommandDto>()
        val repository = ActivityRepository(object : ActivityTransport {
            override suspend fun read() = server.get()
            override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto {
                writes += command
                server.set(changed)
                throw retrofit2.HttpException(retrofit2.Response.error<Unit>(422, "{}".toResponseBody()))
            }
        }, object : ActivityStorage {
            override fun load(): String? = null
            override fun save(value: String) {}
        })
        runBlocking { repository.refresh() }
        compose.setContent {
            TimeboxTheme(darkTheme = false) {
                FocusMode(repository.state.collectAsState().value.snapshot?.current != null, repository)
            }
        }
        compose.onNodeWithText("Notes").performClick()
        compose.onNode(hasSetTextAction()).performTextReplacement("Copy this draft")
        if (saveBeforeRefresh) {
            compose.onNodeWithText("Save note").performClick()
        } else {
            server.set(changed)
            runBlocking { repository.refresh() }
        }
        compose.waitUntil(5000) { repository.state.value.snapshot?.cursor == 2 }
        compose.onNodeWithText("This activity ended. You can still copy your text.").assertExists()
        compose.onNodeWithText("Copy this draft").assertExists()
        compose.onNodeWithText("Save note").assertDoesNotExist()
        compose.onNodeWithText("Cancel").performClick()
        compose.onNodeWithText("Keep editing").performClick()
        compose.onNodeWithText("Copy this draft").assertExists()
        compose.onNodeWithText("Cancel").performClick()
        compose.onNodeWithText("Discard changes").performClick()
        compose.onNodeWithText("Copy this draft").assertDoesNotExist()
        assertEquals(b, repository.state.value.snapshot?.current)
        assertEquals(if (saveBeforeRefresh) 1 else 0, writes.size)
        writes.forEach { assertTrue(it.currentNoteOnly && it.targetId == a.id) }
    }

    @Test fun linkedDescriptionSurvivesRejectedSaveAndRelinkWithoutBecomingAnotherTasksDraft() {
        val at = "2026-09-11T10:00:00Z"
        val original = ActualBlockDto(1, 1, TaskTypeDto(1, "Design"), taskId = 7, task = LinkedTaskDto(7, "A", "open"),
            startAt = at, note = "Supporting note", createdAt = at, updatedAt = at)
        val initial = ActivitySnapshotDto(cursor = 1, serverAt = at, reportingTimezone = "UTC",
            offlineReady = true, current = original, records = listOf(original))
        val relinked = original.copy(taskId = 8, task = LinkedTaskDto(8, "B", "open"))
        val server = AtomicReference(initial)
        val tracking = ActivityRepository(object : ActivityTransport {
            override suspend fun read() = server.get()
            override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto = error("Unexpected timeline edit")
        }, object : ActivityStorage {
            override fun load(): String? = null
            override fun save(value: String) {}
        })
        runBlocking { tracking.refresh() }
        val task = BattleTaskDto(id = 7, title = "A", description = "Task context", readyToPlan = false,
            status = "open", position = 0, createdAt = at, updatedAt = at)
        val writes = mutableListOf<Pair<Int, CurrentDescriptionPatchDto>>()
        val api = Proxy.newProxyInstance(TimeboxApi::class.java.classLoader, arrayOf(TimeboxApi::class.java)) { _, method, args ->
            when (method.name) {
                "listBattleTasks" -> BattleTaskListDto(listOf(task), "UTC", at)
                "patchCurrentDescription" -> {
                    writes += (args!![0] as Int) to (args[1] as CurrentDescriptionPatchDto)
                    server.set(initial.copy(cursor = 2, current = relinked, records = listOf(relinked)))
                    throw retrofit2.HttpException(retrofit2.Response.error<Unit>(409, "{}".toResponseBody()))
                }
                else -> error("Unexpected Task change")
            }
        } as TimeboxApi
        val tasks = TimeboxRepository(api)
        compose.setContent {
            TimeboxTheme(darkTheme = false) {
                CurrentActivityNotesSheet(original, tracking, tasks) { fail("Unexpected dismissal") }
            }
        }
        compose.waitUntil(5000) { compose.onAllNodesWithText("Task context").fetchSemanticsNodes().isNotEmpty() }
        compose.onNode(hasSetTextAction()).performTextReplacement("Keep my draft")
        compose.onNodeWithText("Save description").performClick()
        compose.waitUntil(5000) { tracking.state.value.snapshot?.current?.taskId == 8 }
        compose.onNodeWithText("The Current Activity changed. You can still copy your text.").assertExists()
        compose.onNodeWithText("Keep my draft").assertExists()
        compose.onNodeWithText("Save description").assertDoesNotExist()
        assertEquals(listOf(7 to CurrentDescriptionPatchDto(original.id, at, "Task context", "Keep my draft")), writes)
    }
}
