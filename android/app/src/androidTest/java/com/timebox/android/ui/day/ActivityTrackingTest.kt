package com.timebox.android.ui.day

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.collectAsState
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import com.timebox.android.data.*
import com.timebox.android.data.remote.*
import com.timebox.android.ui.theme.TimeboxTheme
import org.junit.Rule
import org.junit.Test
import org.junit.Assert.*

class ActivityTrackingTest {
    @Test fun dayUsesLinkedTaskNameInsteadOfUnspecified() = verifyLinkedIdentity(false)
    @Test fun focusUsesLinkedTaskNameInsteadOfUnspecified() = verifyLinkedIdentity(true)

    private fun verifyLinkedIdentity(focus: Boolean) {
        val at = java.time.Instant.now().toString()
        val row = ActualBlockDto(240, 1, TaskTypeDto(1, "unspecified"), taskId = 7,
            task = LinkedTaskDto(7, "Prepare launch", "open"), startAt = at, createdAt = at, updatedAt = at)
        val snapshot = ActivitySnapshotDto(offlineReady = true, cursor = 1, serverAt = at, reportingTimezone = "UTC", current = row, records = listOf(row))
        val repository = ActivityRepository(object : ActivityTransport {
            override suspend fun read() = snapshot
            override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto = error("Unexpected mutation")
        }, object : ActivityStorage {
            override fun load(): String? = null
            override fun save(value: String) {}
        })
        compose.setContent { TimeboxTheme(darkTheme = false) { ActivityTracking(emptyList(), {}, repository, focus = focus) } }
        compose.waitUntil(5000) { repository.state.value.snapshot != null }
        compose.onNodeWithText("Prepare launch").assertIsDisplayed()
        compose.onNodeWithText("unspecified").assertDoesNotExist()
    }

    @Test fun reviewedRejectedChangesCanBeDismissedAcrossRestart() {
        val snapshot = ActivitySnapshotDto(cursor = 0, serverAt = "2026-09-21T10:00:00Z", reportingTimezone = "UTC", current = null, records = emptyList())
        var journal: String? = """{"retiredJournal":"Saved rejected change"}"""
        val store = object : ActivityStorage {
            override fun load() = journal
            override fun save(value: String) { journal = value }
        }
        val transport = object : ActivityTransport {
            override suspend fun read() = snapshot
            override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto = error("Must not replay")
        }
        val repository = ActivityRepository(transport, store)
        compose.setContent { TimeboxTheme(darkTheme = true) { ActivityTracking(emptyList(), {}, repository) } }
        compose.onNodeWithText("Review rejected changes").performClick()
        compose.onNodeWithText("Dismiss reviewed changes").assertIsDisplayed().performClick()
        compose.waitUntil(5000) { repository.state.value.rejectedRecovery == null }
        compose.onNodeWithText("Review rejected changes").assertDoesNotExist()
        val restored = ActivityRepository(transport, store)
        assertNull(restored.state.value.rejectedRecovery)
        assertTrue(journal!!.contains("Saved rejected change"))
    }

    @Test fun pendingQuestionDismissesToWaitingAndReopensOnlyExplicitlyInFocus() {
        val at = "2026-09-11T10:00:00Z"
        val row = ActualBlockDto(1, 1, TaskTypeDto(1, "Reading"), startAt = at, createdAt = at, updatedAt = at)
        val snapshot = ActivitySnapshotDto(offlineReady = true, cursor = 1, serverAt = at, reportingTimezone = "UTC", current = row, records = listOf(row),
            checkIn = CheckInStateDto(generation = "a", rearm = 0, armedAt = at, question = CheckInQuestionDto("a:0", at)))
        var journal: String? = null
        val repository = ActivityRepository(object : ActivityTransport { override suspend fun read() = snapshot; override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto = error("Offline") }, object : ActivityStorage { override fun load() = journal; override fun save(value: String) { journal = value } })
        compose.setContent { TimeboxTheme(darkTheme = false) { ActivityTracking(emptyList(), {}, repository, focus = true) } }
        compose.waitUntil(5000) { repository.state.value.snapshot != null }
        compose.onNodeWithText("Yes, still doing this").assertIsDisplayed()
        compose.onNodeWithText("Stop").assertDoesNotExist()
        androidx.test.espresso.Espresso.pressBack()
        compose.onNodeWithText("Check-in waiting").assertIsDisplayed()
        compose.onNodeWithText("Yes, still doing this").assertDoesNotExist()
        compose.onNodeWithText("Check-in waiting").performClick()
        compose.onNodeWithText("Yes, still doing this").performClick()
        compose.waitUntil(5000) { repository.state.value.snapshot!!.checkIn!!.question == null }
        compose.onNodeWithText("Check-in waiting").assertDoesNotExist()
        assertEquals(row, repository.state.value.snapshot!!.current)
    }

    @Test fun focusOffersSwitchRatherThanANamingPromptForUnnamedUnspecifiedActivity() {
        val at = "2026-09-11T10:00:00Z"
        val type = TaskTypeDto(1, "unspecified")
        val row = ActualBlockDto(7, 1, type, startAt = at, createdAt = at, updatedAt = at)
        val snapshot = ActivitySnapshotDto(offlineReady = true, cursor = 1, serverAt = at, reportingTimezone = "UTC", current = row, records = listOf(row), taskTypes = listOf(type, TaskTypeDto(2, "Reading")))
        var journal: String? = null
        val repository = ActivityRepository(object : ActivityTransport { override suspend fun read() = snapshot; override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto = error("Offline") }, object : ActivityStorage { override fun load() = journal; override fun save(value: String) { journal = value } })
        compose.setContent { TimeboxTheme(darkTheme = false) { ActivityTracking(emptyList(), {}, repository, focus = true) } }
        compose.waitUntil(5000) { repository.state.value.snapshot != null }
        compose.onNodeWithText("Stop").assertDoesNotExist()
        compose.onNodeWithText("What are you doing?").assertDoesNotExist()
        compose.onNodeWithText("Choose activity").assertDoesNotExist()
        compose.onNodeWithText("Switch activity").performClick()
        compose.onNodeWithTag("activity-name-input").assertIsDisplayed()
        androidx.test.espresso.Espresso.pressBack()
        compose.onNodeWithTag("activity-name-input").assertDoesNotExist()
        assertEquals(7, repository.state.value.snapshot!!.current!!.id)
    }

    @Test fun startWithoutCoveringPlanAsksForTaskTypeAndCancelLeavesTrackingStopped() {
        val at = "2026-09-11T10:00:00Z"
        val later = ActivityPlanDto(4, 2, null, "Later", null, "2099-01-01T10:00:00Z", "2099-01-01T11:00:00Z")
        val snapshot = ActivitySnapshotDto(offlineReady = true, cursor = 0, serverAt = at, reportingTimezone = "UTC", current = null, records = emptyList(),
            taskTypes = listOf(TaskTypeDto(1, "unspecified"), TaskTypeDto(2, "Reading")), plans = listOf(later))
        val commands = mutableListOf<ActivityCommandDto>()
        var journal: String? = null
        val repository = ActivityRepository(object : ActivityTransport { override suspend fun read() = snapshot; override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto { commands += command; error("Offline") } }, object : ActivityStorage { override fun load() = journal; override fun save(value: String) { journal = value } })
        compose.setContent { TimeboxTheme(darkTheme = false) { ActivityTracking(emptyList(), {}, repository) } }
        compose.waitUntil(5000) { repository.state.value.snapshot != null }
        compose.onNodeWithContentDescription("Start tracking").performClick()
        compose.onNodeWithText("When did this change happen?").assertDoesNotExist()
        compose.onNode(hasText("Enter a name or choose a type") and hasClickAction()).assertIsNotEnabled()
        compose.onNodeWithText("Cancel").performClick()
        compose.onNodeWithTag("activity-name-input").assertDoesNotExist()
        assertNull(repository.state.value.snapshot!!.current)
        assertTrue(commands.isEmpty())
        compose.onNodeWithContentDescription("Start tracking").performClick()
        chooseTaskType("read", "Reading")
        compose.onNodeWithTag("activity-name-input").performTextInput("Paper")
        compose.onNode(hasText("Start now") and hasClickAction()).performClick()
        compose.waitUntil(5000) { repository.state.value.snapshot?.current != null }
        assertEquals(2, repository.state.value.snapshot!!.current!!.taskTypeId)
        assertEquals("Paper", repository.state.value.snapshot!!.current!!.name)
        assertNull(repository.state.value.snapshot!!.current!!.plannedBlockId)
    }

    @get:Rule val compose = createComposeRule()

    /** Picks a type in the Switch sheet's picker; a partial query keeps the typed text from matching the row. */
    private fun chooseTaskType(query: String, name: String) {
        compose.onNode(hasText("Task type") and hasClickAction()).performScrollTo().performClick()
        compose.onAllNodes(hasSetTextAction()).onLast().performScrollTo().performTextInput(query)
        // The running activity behind the sheet can carry the same type name; the picker row comes last.
        compose.onAllNodesWithText(name, useUnmergedTree = true).onLast().performScrollTo().performClick()
    }

    @Test fun newerRemoteChangeShowsCanonicalActivityAndTransientFeedback() = verifySyncNotice(false)

    @Test fun assistantSwitchShowsCanonicalActivityWithoutDeviceNotice() = verifySyncNotice(true)

    private fun verifySyncNotice(assistant: Boolean) {
        var journal: String? = null
        val storage = object : ActivityStorage {
            override fun load() = journal
            override fun save(value: String) { journal = value }
        }
        var saved = ActivitySnapshotDto(offlineReady = true, cursor = 0, serverAt = "2026-09-11T10:00:00Z",
            reportingTimezone = "UTC", current = null, records = emptyList())
        val transport = object : ActivityTransport {
            override suspend fun read() = saved
            override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto {
                val reading = ActualBlockDto(9, 2, TaskTypeDto(2, "Reading"), startAt = "2026-09-11T12:10:00Z",
                    createdAt = saved.serverAt, updatedAt = saved.serverAt)
                saved = saved.copy(cursor = 2, current = reading, records = listOf(reading),
                    operationOutcomes = mapOf(command.operationId to ActivityOperationOutcomeDto(
                        command.deviceId, ActivityOutcome.Superseded, if (assistant) "assistant" else null)),
                    acknowledgement = ActivityAcknowledgementDto(command.operationId, ActivityOutcome.Superseded))
                return saved
            }
        }
        val repository = ActivityRepository(transport, storage)
        compose.setContent {
            TimeboxTheme(darkTheme = false) {
                Box(Modifier.fillMaxSize()) {
                    ActivityTracking(listOf(TaskType(2, "Reading", 0)), {}, repository)
                    repository.state.collectAsState().value.syncNoticeId?.let {
                        ActivitySyncNotice(repository, it, Modifier.align(Alignment.BottomCenter))
                    }
                }
            }
        }
        compose.waitUntil(5000) { repository.state.value.snapshot != null }
        compose.onNodeWithContentDescription("Start tracking").performClick()
        chooseTaskType("read", "Reading")
        compose.onNode(hasText("Start now") and hasClickAction()).performClick()
        compose.waitUntil(5000) { repository.state.value.snapshot?.cursor == 2 }
        compose.onNodeWithText("Reading").assertIsDisplayed()
        val notice = compose.onNodeWithText("Time updated on another device")
        if (assistant) {
            notice.assertDoesNotExist()
            assertNull(repository.state.value.syncNoticeId)
            return
        }
        notice.assertIsDisplayed()
        val stop = compose.onNodeWithText("Stop")
        val position = stop.getUnclippedBoundsInRoot()
        compose.onNodeWithContentDescription("Dismiss").performClick()
        notice.assertDoesNotExist()
        assertEquals(position, stop.getUnclippedBoundsInRoot())
        compose.onNodeWithText("Synced").assertDoesNotExist()
        compose.onNodeWithText("Stop").assertIsEnabled()
        assertFalse(repository.state.value.pending)
        assertNull(repository.state.value.error)
    }

    @Test fun planStartAndExplicitResumePreserveLinkedActuals() {
        val at = "2026-09-11T10:00:00Z"
        val plan = ActivityPlanDto(4, 2, 7, "Chapter", "Outline", at, "2026-09-11T11:00:00Z")
        var journal: String? = null
        val store = object : ActivityStorage {
            override fun load() = journal
            override fun save(value: String) { journal = value }
        }
        var saved = ActivitySnapshotDto(offlineReady = true, cursor = 0, serverAt = at, reportingTimezone = "UTC",
            current = null, records = emptyList(), taskTypes = listOf(TaskTypeDto(2, "Writing")), plans = listOf(plan))
        val transport = object : ActivityTransport {
            override suspend fun read() = saved
            override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto {
                val current = if (command.kind == ActivityKind.Stop) null else ActualBlockDto(command.sequence, 2, TaskTypeDto(2, "Writing"),
                    startAt = command.actionAt, createdAt = at, updatedAt = at, name = command.name,
                    taskId = command.taskId, plannedBlockId = command.plannedBlockId)
                val records = saved.records.map { if (it.endAt == null) it.copy(endAt = command.actionAt) else it } + listOfNotNull(current)
                saved = saved.copy(cursor = command.sequence, current = current, records = records,
                    acknowledgement = ActivityAcknowledgementDto(command.operationId, ActivityOutcome.Applied))
                return saved
            }
        }
        val repository = ActivityRepository(transport, store)
        compose.setContent { TimeboxTheme(darkTheme = false) { ActivityTracking(emptyList(), {}, repository) } }
        compose.waitUntil(5000) { repository.state.value.snapshot != null }
        compose.onNodeWithContentDescription("Start tracking").performClick()
        compose.waitUntil(5000) { repository.state.value.snapshot?.current?.plannedBlockId == 4 }
        compose.onNodeWithText("Chapter").assertIsDisplayed()
        compose.onNodeWithText("Switch").performClick()
        chooseTaskType("writ", "Writing")
        compose.onNode(hasText("Switch now") and hasClickAction()).performClick()
        compose.waitUntil(5000) { repository.state.value.snapshot?.current?.plannedBlockId == null }
        compose.onNodeWithText("Chapter · Writing planned at", substring = true).assertIsDisplayed().performClick()
        compose.waitUntil(5000) { repository.state.value.snapshot?.records?.count { it.plannedBlockId == 4 } == 2 }
        compose.onNodeWithText("2 sessions ·", substring = true).assertDoesNotExist()
        compose.onNodeWithText("on this plan", substring = true).assertDoesNotExist()
        assertEquals(7, repository.state.value.snapshot?.current?.taskId)
    }

    @Test fun focusOmitsPlanSessionSummary() = verifyPlanSessionSummary(focus = true)
    @Test fun expandedControlOmitsPlanSessionSummary() = verifyPlanSessionSummary(focus = false)

    private fun verifyPlanSessionSummary(focus: Boolean) {
        val at = "2026-09-11T10:00:00Z"
        val earlier = ActualBlockDto(1, 1, TaskTypeDto(2, "Writing"), startAt = at, endAt = "2026-09-11T10:30:00Z", createdAt = at, updatedAt = at, plannedBlockId = 4)
        val row = ActualBlockDto(2, 1, TaskTypeDto(2, "Writing"), startAt = "2026-09-11T10:40:00Z", createdAt = at, updatedAt = at, name = "Chapter", plannedBlockId = 4)
        val snapshot = ActivitySnapshotDto(offlineReady = true, cursor = 2, serverAt = at, reportingTimezone = "UTC", current = row, records = listOf(earlier, row))
        var journal: String? = null
        val repository = ActivityRepository(object : ActivityTransport { override suspend fun read() = snapshot; override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto = error("Offline") }, object : ActivityStorage { override fun load() = journal; override fun save(value: String) { journal = value } })
        compose.setContent { TimeboxTheme(darkTheme = false) { ActivityTracking(emptyList(), {}, repository, focus = focus) } }
        compose.waitUntil(5000) { repository.state.value.snapshot != null }
        if (focus) {
            compose.onNodeWithText("Running Time").assertIsDisplayed()
            compose.onNodeWithText("on this plan", substring = true).assertDoesNotExist()
        } else {
            compose.onNodeWithText("on this plan", substring = true).assertDoesNotExist()
            compose.onNodeWithText("2 sessions ·", substring = true).assertDoesNotExist()
            compose.onNodeWithText("on this plan", substring = true).assertDoesNotExist()
        }
    }

    @Test fun explicitUnspecifiedStartTypeFirstSwitchAndStop() {
        var journal: String? = null
        val storage = object : ActivityStorage {
            override fun load() = journal
            override fun save(value: String) { journal = value }
        }
        var saved = ActivitySnapshotDto(offlineReady = true, cursor = 0, serverAt = "2026-09-11T10:00:00Z", reportingTimezone = "UTC", current = null, records = emptyList())
        val commands = mutableListOf<ActivityCommandDto>()
        val transport = object : ActivityTransport {
            override suspend fun read() = saved
            override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto {
                commands += command
                val current = if (command.kind == ActivityKind.Stop) null else ActualBlockDto(
                    id = commands.size, taskTypeId = command.taskTypeId ?: 1,
                    taskType = TaskTypeDto(command.taskTypeId ?: 1, if (command.kind == ActivityKind.Start) "unspecified" else "reading"),
                    startAt = saved.serverAt, createdAt = saved.serverAt, updatedAt = saved.serverAt,
                )
                saved = saved.copy(cursor = commands.size, current = current,
                    acknowledgement = ActivityAcknowledgementDto(command.operationId, ActivityOutcome.Applied))
                return saved
            }
        }
        val repository = ActivityRepository(transport, storage)
        compose.setContent { TimeboxTheme(darkTheme = false) {
            ActivityTracking(listOf(TaskType(1, "unspecified", 0), TaskType(2, "reading", 0)), {}, repository)
        } }
        compose.waitUntil(5000) { repository.state.value.snapshot != null }
        compose.onNodeWithContentDescription("Start tracking").performClick()
        chooseTaskType("unspec", "unspecified")
        compose.onNode(hasText("Start now") and hasClickAction()).performClick()
        compose.waitUntil(5000) { repository.state.value.snapshot?.current != null }
        compose.onNodeWithText("Unnamed activity").assertIsDisplayed()
        compose.onNodeWithText("Switch").performClick()
        compose.onNode(hasText("Enter a name or choose a type") and hasClickAction()).assertIsNotEnabled()
        chooseTaskType("read", "reading")
        compose.onNode(hasText("Switch now") and hasClickAction()).performClick()
        compose.waitUntil(5000) { repository.state.value.snapshot?.current?.taskTypeId == 2 }
        compose.onNodeWithText("Stop").performClick()
        compose.onNodeWithTag("stop-after-now", useUnmergedTree = true).assertExists()
        compose.onNode(hasText("Stop at", substring = true) and hasClickAction()).assertIsDisplayed().performClick()
        compose.waitUntil(5000) { repository.state.value.snapshot?.current == null }
        compose.onNodeWithContentDescription("Start tracking").assertIsDisplayed()
        assertEquals(listOf(ActivityKind.Start, ActivityKind.Switch, ActivityKind.Stop), commands.map { it.kind })
        assertEquals(1, commands[0].taskTypeId)
        assertNull(commands[1].name)
    }

    @Test fun switchSheetKeepsChosenTypeWhileTheSwitchIsConfirmed() {
        var journal: String? = null
        val storage = object : ActivityStorage {
            override fun load() = journal
            override fun save(value: String) { journal = value }
        }
        val running = ActualBlockDto(id = 1, taskTypeId = 1, taskType = TaskTypeDto(1, "writing"),
            startAt = "2026-09-11T09:00:00Z", createdAt = "2026-09-11T09:00:00Z", updatedAt = "2026-09-11T09:00:00Z")
        var saved = ActivitySnapshotDto(offlineReady = true, cursor = 0, serverAt = "2026-09-11T10:00:00Z", reportingTimezone = "UTC", current = running, records = listOf(running))
        val gate = kotlinx.coroutines.CompletableDeferred<Unit>()
        val transport = object : ActivityTransport {
            override suspend fun read() = saved
            override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto {
                gate.await()
                val next = ActualBlockDto(id = 2, taskTypeId = 2, taskType = TaskTypeDto(2, "reading"),
                    startAt = saved.serverAt, createdAt = saved.serverAt, updatedAt = saved.serverAt)
                saved = saved.copy(cursor = 1, current = next, records = listOf(running.copy(endAt = saved.serverAt), next),
                    acknowledgement = ActivityAcknowledgementDto(command.operationId, ActivityOutcome.Applied))
                return saved
            }
        }
        val repository = ActivityRepository(transport, storage)
        compose.setContent { TimeboxTheme(darkTheme = false) {
            ActivityTracking(listOf(TaskType(1, "writing", 0), TaskType(2, "reading", 0)), {}, repository)
        } }
        compose.waitUntil(5000) { repository.state.value.snapshot != null }
        compose.onNodeWithText("Switch").performClick()
        chooseTaskType("read", "reading")
        compose.onNode(hasText("Switch now") and hasClickAction()).performClick()
        // The local projection moves to the next activity while the server round trip is pending.
        compose.waitUntil(5000) { repository.state.value.snapshot?.current?.taskTypeId == 2 }
        compose.onNodeWithText("Unset").assertDoesNotExist()
        compose.onNodeWithText("The current activity changed", substring = true).assertDoesNotExist()
        assertTrue(compose.onAllNodesWithText("reading", useUnmergedTree = true).fetchSemanticsNodes().isNotEmpty())
        gate.complete(Unit)
        compose.waitUntil(5000) { compose.onAllNodes(hasText("Switching…")).fetchSemanticsNodes().isEmpty() }
        compose.onNodeWithText("Unset").assertDoesNotExist()
    }
}
