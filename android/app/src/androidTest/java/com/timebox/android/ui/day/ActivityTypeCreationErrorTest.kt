package com.timebox.android.ui.day

import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import com.timebox.android.data.*
import com.timebox.android.data.remote.*
import com.timebox.android.ui.theme.TimeboxTheme
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test

class ActivityTypeCreationErrorTest {
    @get:Rule val compose = createComposeRule()
    @Test fun startCreationFailurePreservesPathAndRetryClearsError() = verifyCreation(false)
    @Test fun switchCreationFailurePreservesPathAndRetryClearsError() = verifyCreation(true)

    private fun verifyCreation(switching: Boolean) {
        val at = "2026-09-11T10:00:00Z"
        val current = if (switching) ActualBlockDto(7, 1, TaskTypeDto(1, "Reading"), startAt = at, createdAt = at, updatedAt = at) else null
        val snapshot = ActivitySnapshotDto(offlineReady = true, cursor = 1, serverAt = at, reportingTimezone = "UTC",
            current = current, records = listOfNotNull(current), taskTypes = listOf(TaskTypeDto(1, "Reading")))
        var journal: String? = null
        // Creation is deferred to the tracking command. Fail the first local save of that command.
        var failNextSave = false
        val commands = java.util.concurrent.CopyOnWriteArrayList<ActivityCommandDto>()
        val repository = ActivityRepository(object : ActivityTransport {
            override suspend fun read() = snapshot
            override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto {
                commands += command
                error("Offline")
            }
        }, object : ActivityStorage {
            override fun load() = journal
            override fun save(value: String) {
                if (failNextSave && value.contains("work/deep")) {
                    failNextSave = false
                    error("Creation unavailable")
                }
                journal = value
            }
        })
        compose.setContent { TimeboxTheme(darkTheme = false) {
            ActivityTracking(emptyList(), {}, repository)
        } }
        compose.waitUntil(5000) { repository.state.value.snapshot != null }
        if (switching) {
            compose.onNodeWithText("Switch").performClick()
        } else compose.onNodeWithContentDescription("Start tracking").performClick()
        compose.onNode(hasText("Task type") and hasClickAction()).performScrollTo().performClick()
        compose.onAllNodes(hasSetTextAction()).onLast().performScrollTo().performTextInput("work/deep")
        compose.onNodeWithText("Create work/deep").performScrollTo().performClick()
        val action = hasText(if (switching) "Switch now" else "Start now") and hasClickAction()
        compose.onNode(hasText("Task type") and hasText("work/deep")).assertExists()
        assertTrue(commands.isEmpty())
        failNextSave = true
        compose.onNode(action).performClick()
        compose.waitUntil(5000) { repository.state.value.error != null }
        compose.onNode(hasText("Task type") and hasText("work/deep")).assertExists()
        compose.onNode(action).assertIsEnabled().performClick()
        compose.waitUntil(5000) { commands.isNotEmpty() }
        assertEquals("work/deep", commands.first().taskTypePath)
        compose.onNodeWithTag("activity-name-input").assertDoesNotExist()
    }
}
