package com.timebox.android.data

import com.timebox.android.data.remote.BattleTaskDto
import com.timebox.android.data.remote.ActualBlockDto
import com.timebox.android.data.remote.ApiFactory
import com.timebox.android.data.remote.CurrentDescriptionPatchDto
import com.timebox.android.data.remote.BattleTaskListDto
import com.timebox.android.data.remote.DueReminderDto
import com.timebox.android.data.remote.DayDto
import com.timebox.android.data.remote.DayMetaDto
import com.timebox.android.data.remote.PatchField
import com.timebox.android.data.remote.ProjectDto
import com.timebox.android.data.remote.PlanningCommitResponseDto
import com.timebox.android.data.remote.RecurrencePreviewDto
import com.timebox.android.data.remote.ReminderClaimDto
import com.timebox.android.data.remote.RecurringTemplateDto
import com.timebox.android.data.remote.RecurringTemplateCreateDto
import com.timebox.android.data.remote.TimeboxApi
import com.timebox.android.data.remote.TaskCompletionResponseDto
import com.timebox.android.data.remote.SubtaskDto
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.lang.reflect.Proxy
import java.time.LocalDate
import java.time.Instant
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject

class BattlePlanRepositoryTest {
    private val calls = mutableListOf<String>()
    private var recurringCreateBody: RecurringTemplateCreateDto? = null
    private var recurringPatchBody: JsonObject? = null
    private val repository = TimeboxRepository(fakeApi(), dayElapsedRealtime = { 0L })
    private var descriptionBody: CurrentDescriptionPatchDto? = null

    @Test fun currentDescriptionSendsOriginalTextAndRunningIdentityOnlyToGuardedEndpoint() = runBlocking {
        val actual = actualDto().copy(endAt = null)
        val snapshot = com.timebox.android.data.remote.ActivitySnapshotDto(
            cursor = 1, serverAt = actual.startAt, reportingTimezone = "UTC", current = actual, records = listOf(actual),
        )
        repository.trackingState = { ActivityUiState(snapshot) }
        repository.updateCurrentDescription(actual, "Original", "Draft").getOrThrow()
        assertEquals(listOf("patchCurrentDescription"), calls)
        assertEquals(CurrentDescriptionPatchDto(actual.id, actual.startAt, "Original", "Draft"), descriptionBody)
        for (next in listOf(null, actual.copy(id = 45), actual.copy(taskId = 11))) {
            repository.trackingState = { ActivityUiState(snapshot.copy(current = next)) }
            assertTrue(repository.updateCurrentDescription(actual, "Original", "Draft").isFailure)
        }
        assertEquals(listOf("patchCurrentDescription"), calls)
    }

    @Test fun `recovered parent barrier blocks child edits and lifecycle before HTTP`() = runBlocking {
        val journal = AssistantTaskJournal(object : TaskJournalStorage {
            override fun read(): String? = null
            override fun write(value: String) {}
        })
        repository.assistantTaskJournal = journal
        repository.listBattleTasks().getOrThrow()
        val identity = AppSettings("http://localhost/", "", null).assistantIdentity()
        journal.persist(TaskSubmission(identity, "conversation", "proposal", "operation", "submission",
            affectedTaskIds = listOf(10), affectedFields = listOf("status"), affectsTracking = false, submittedAt = "now"))
        calls.clear()
        assertTrue(repository.checkSubtask(11).isFailure)
        assertTrue(repository.patchBattleTask(11, BattleTaskPatch(title = PatchField.of("New"))).isFailure)
        assertTrue(repository.completeBattleTask(10).isFailure)
        assertTrue(calls.isEmpty())
        assertTrue(repository.patchBattleTask(12, BattleTaskPatch(title = PatchField.of("Unrelated"))).isSuccess)
        assertEquals(listOf("patchBattleTask"), calls)
    }

    @Test
    fun `every Battle Plan and recurring endpoint is callable through repository`() = runBlocking {
        repository.listProjects().getOrThrow()
        repository.createProject(ProjectCreate("New")).getOrThrow()
        repository.patchProject(1, ProjectPatch(name = PatchField.of("Changed"))).getOrThrow()
        repository.deleteProject(1).getOrThrow()

        repository.listBattleTasks(TaskCollection.Active).getOrThrow()
        repository.createBattleTask(BattleTaskCreate("Task")).getOrThrow()
        repository.patchBattleTask(10, BattleTaskPatch(projectId = PatchField.clear())).getOrThrow()
        repository.completeBattleTask(10).getOrThrow()
        repository.checkSubtask(11).getOrThrow()
        repository.uncheckSubtask(11).getOrThrow()
        repository.reopenBattleTask(10).getOrThrow()
        repository.undoBattleTaskCompletion(10, "undo-token").getOrThrow()
        repository.reorderBattleTasks(listOf(TaskPlacement(10, TaskStatus.Open, 0))).getOrThrow()
        repository.archiveCompletedBattleTasks(listOf(10)).getOrThrow()
        repository.unarchiveBattleTask(10).getOrThrow()
        repository.trashBattleTask(10).getOrThrow()
        repository.restoreBattleTask(10).getOrThrow()
        repository.permanentlyDeleteBattleTask(10).getOrThrow()
        repository.commitPlan(
            listOf(PlanningCommitPlacement(LocalDate.parse("2026-08-20"), 10, 540, 570))
        ).getOrThrow()
        repository.startActualBlock(taskId = 10, plannedBlockId = 31).getOrThrow()
        repository.createActualBlock(
            startAt = Instant.parse("2026-08-20T01:00:00Z"),
            endAt = Instant.parse("2026-08-20T02:00:00Z"),
            taskTypeId = 3,
            taskId = 10,
        ).getOrThrow()
        repository.getActualBlock(44).getOrThrow()
        repository.getActiveActualBlock().getOrThrow()
        repository.patchActualBlock(44, startAt = Instant.parse("2026-08-20T01:01:00Z")).getOrThrow()
        repository.finishActualBlock(44).getOrThrow()
        repository.deleteActualBlock(44).getOrThrow()

        repository.listDueReminders().getOrThrow()
        val reminderAt = Instant.parse("2026-08-17T01:00:00Z")
        val claim = repository.claimReminder(10, reminderAt).getOrThrow()
        repository.acknowledgeReminder(10, reminderAt, claim).getOrThrow()
        repository.releaseReminder(10, reminderAt, claim).getOrThrow()

        val rule = RecurrenceRule(
            RecurrenceMode.Scheduled,
            RecurrenceFrequency.Daily,
            startDate = LocalDate.parse("2026-08-17"),
        )
        repository.previewRecurrence(rule).getOrThrow()
        repository.listRecurringTemplates(RecurrenceStatus.Active).getOrThrow()
        repository.createRecurringTemplate(RecurringTemplateCreate("Daily", rule = rule)).getOrThrow()
        repository.getRecurringTemplate(5).getOrThrow()
        repository.patchRecurringTemplate(5, RecurringTemplatePatch(title = PatchField.of("Updated"))).getOrThrow()
        repository.pauseRecurringTemplate(5).getOrThrow()
        repository.resumeRecurringTemplate(5).getOrThrow()
        repository.endRecurringTemplate(5).getOrThrow()
        repository.deleteRecurringTemplate(5).getOrThrow()

        assertEquals(
            setOf(
                "listProjects", "createProject", "patchProject", "deleteProject",
                "listBattleTasks", "createBattleTask", "patchBattleTask", "reorderBattleTasks",
                "completeBattleTask", "reopenBattleTask", "undoBattleTaskCompletion",
                "checkSubtask", "uncheckSubtask",
                "archiveCompletedBattleTasks", "unarchiveBattleTask", "trashBattleTask",
                "restoreBattleTask", "permanentlyDeleteBattleTask", "listDueReminders",
                "commitPlan",
                "startActualBlock", "createActualBlock", "getActualBlock", "getActiveActualBlock",
                "patchActualBlock", "finishActualBlock", "deleteActualBlock",
                "claimReminder", "acknowledgeReminder", "releaseReminder",
                "previewRecurrence", "listRecurringTemplates",
                "createRecurringTemplate", "getRecurringTemplate", "patchRecurringTemplate",
                "pauseRecurringTemplate", "resumeRecurringTemplate", "endRecurringTemplate",
                "deleteRecurringTemplate",
            ),
            calls.toSet(),
        )
        assertEquals(39, calls.size)
    }

    @Test
    fun `repository maps wire values to domain values`() = runBlocking {
        val task = repository.listBattleTasks().getOrThrow().items.single()
        assertEquals(TaskStatus.Open, task.status)
        assertEquals("Project", task.project?.name)
        val reminder = repository.listDueReminders().getOrThrow().single()
        assertTrue(reminder.reminderAt.toString().startsWith("2026-08-17T"))
        val template = repository.getRecurringTemplate(5).getOrThrow()
        assertEquals(RecurrenceFrequency.Daily, template.frequency)
        assertEquals(listOf("morning", "afternoon"), template.preplanningSchedule?.slots?.map { it.key })
    }

    @Test
    fun `repository creates multiple pre-planning slots without read-only wire fields`() = runBlocking {
        repository.createRecurringTemplate(RecurringTemplateCreate(
            title = "Morning review",
            rule = RecurrenceRule(
                RecurrenceMode.Scheduled,
                RecurrenceFrequency.Daily,
                startDate = LocalDate.parse("2026-08-17"),
            ),
            preplanningSchedule = RecurringPreplanningSchedule(listOf(
                RecurringPreplanningSlot(
                    id = 31,
                    key = "ignored-on-create",
                    position = 0,
                    startMinute = 510,
                    endMinute = 555,
                ),
                RecurringPreplanningSlot(
                    id = 32,
                    key = "also-ignored-on-create",
                    position = 1,
                    startMinute = 900,
                    endMinute = 960,
                ),
            )),
        )).getOrThrow()

        val body = checkNotNull(recurringCreateBody)
        val scheduleJson = ApiFactory.json.encodeToJsonElement(
            RecurringTemplateCreateDto.serializer(),
            body,
        ).jsonObject["preplanning_schedule"]
        assertEquals(
            """{"slots":[{"start_minute":510,"end_minute":555},{"start_minute":900,"end_minute":960}]}""",
            scheduleJson.toString(),
        )
    }

    @Test
    fun `repository patches multiple keyed Recurring Pre-planning Schedule slots`() = runBlocking {
        repository.patchRecurringTemplate(
            5,
            RecurringTemplatePatch(
                preplanningSchedule = PatchField.of(RecurringPreplanningSchedule(listOf(
                    RecurringPreplanningSlot(
                        key = "morning",
                        startMinute = 510,
                        endMinute = 555,
                    ),
                    RecurringPreplanningSlot(
                        key = "afternoon",
                        startMinute = 900,
                        endMinute = 960,
                    ),
                ))),
            ),
        ).getOrThrow()

        assertEquals(
            """{"slots":[{"key":"morning","weekday":null,"start_minute":510,"end_minute":555},{"key":"afternoon","weekday":null,"start_minute":900,"end_minute":960}]}""",
            recurringPatchBody?.get("preplanning_schedule")?.toString(),
        )
    }

    @Test
    fun `repository clears a Recurring Pre-planning Schedule with explicit null`() = runBlocking {
        repository.patchRecurringTemplate(
            5,
            RecurringTemplatePatch(preplanningSchedule = PatchField.clear()),
        ).getOrThrow()

        assertEquals("null", recurringPatchBody?.get("preplanning_schedule")?.toString())
    }

    @Test
    fun `retry transmits the same series creation id`() = runBlocking {
        val rule = RecurrenceRule(RecurrenceMode.Scheduled, RecurrenceFrequency.Daily, startDate = LocalDate.parse("2026-08-17"))
        val draft = RecurringTemplateCreate("Daily", creationId = java.util.UUID.randomUUID().toString(), rule = rule)
        repeat(2) {
            repository.createRecurringTemplate(draft).getOrThrow()
            assertEquals(draft.creationId, recurringCreateBody?.creationId)
        }
    }

    private fun fakeApi(): TimeboxApi {
        val project = projectDto()
        val task = taskDto(project)
        val template = templateDto()
        val actual = actualDto()
        val subtask = SubtaskDto(11, 10, "Check contract", false, false, 0, "2026-08-17T00:00:00Z", "2026-08-17T00:00:00Z")
        val handler = java.lang.reflect.InvocationHandler { _, method, arguments ->
            calls += method.name
            if (method.name == "createRecurringTemplate") {
                recurringCreateBody = arguments?.first() as RecurringTemplateCreateDto
            }
            if (method.name == "patchRecurringTemplate") {
                recurringPatchBody = arguments?.get(1) as JsonObject
            }
            when (method.name) {
                "patchCurrentDescription" -> {
                    descriptionBody = arguments?.get(1) as CurrentDescriptionPatchDto
                    task.copy(description = descriptionBody!!.description)
                }
                "listProjects" -> listOf(project)
                "createProject", "patchProject" -> project
                "listBattleTasks" -> BattleTaskListDto(
                    listOf(task.copy(subtasks = listOf(subtask))), "Asia/Singapore", "2026-08-17T12:00:00+08:00",
                )
                "createBattleTask", "patchBattleTask", "trashBattleTask", "reopenBattleTask",
                "undoBattleTaskCompletion" -> task
                "completeBattleTask" -> TaskCompletionResponseDto(task, "undo-token", emptyList())
                "checkSubtask", "uncheckSubtask" -> subtask
                "startActualBlock", "createActualBlock", "getActualBlock", "getActiveActualBlock",
                "patchActualBlock", "finishActualBlock" -> actual
                "commitPlan" -> PlanningCommitResponseDto(
                    listOf(
                        DayDto(
                            id = 1,
                            date = "2026-08-20",
                            timeBlocks = emptyList(),
                            meta = DayMetaDto(
                                timezone = "Asia/Singapore",
                                today = "2026-08-20",
                                serverNowIso = "2026-08-20T09:00:00+08:00",
                            ),
                        )
                    )
                )
                "listDueReminders" -> listOf(
                    DueReminderDto(10, "Task", null, "2026-08-18T10:00:00+08:00", "2026-08-17T09:00:00+08:00")
                )
                "claimReminder" -> ReminderClaimDto("token")
                "previewRecurrence" -> RecurrencePreviewDto(emptyList(), 0, 0)
                "listRecurringTemplates" -> listOf(template)
                "createRecurringTemplate", "getRecurringTemplate", "patchRecurringTemplate",
                "pauseRecurringTemplate", "resumeRecurringTemplate", "endRecurringTemplate" -> template
                else -> Unit
            }
        }
        return Proxy.newProxyInstance(
            TimeboxApi::class.java.classLoader,
            arrayOf(TimeboxApi::class.java),
            handler,
        ) as TimeboxApi
    }

    private fun projectDto() = ProjectDto(
        1, "Project", "2026-08-01T00:00:00Z", "2026-08-01T00:00:00Z",
    )

    private fun taskDto(project: ProjectDto) = BattleTaskDto(
        id = 10,
        projectId = project.id,
        project = project,
        title = "Task",
        description = "",
        readyToPlan = false,
        status = "open",
        position = 0,
        createdAt = "2026-08-17T00:00:00Z",
        updatedAt = "2026-08-17T00:00:00Z",
    )

    private fun templateDto() = RecurringTemplateDto(
        id = 5,
        title = "Daily",
        description = "",
        mode = "scheduled",
        status = "active",
        frequency = "daily",
        interval = 1,
        startDate = "2026-08-17",
        createdAt = "2026-08-17T00:00:00Z",
        updatedAt = "2026-08-17T00:00:00Z",
        cadence = "Daily",
        preplanningSchedule = com.timebox.android.data.remote.RecurringPreplanningScheduleDto(listOf(
            com.timebox.android.data.remote.RecurringPreplanningSlotDto(
                id = 31, key = "morning", position = 0, startMinute = 480, endMinute = 540,
            ),
            com.timebox.android.data.remote.RecurringPreplanningSlotDto(
                id = 32, key = "afternoon", position = 1, startMinute = 900, endMinute = 960,
            ),
        )),
    )

    private fun actualDto() = ActualBlockDto(
        id = 44,
        taskTypeId = 3,
        taskType = com.timebox.android.data.remote.TaskTypeDto(3, "coding"),
        taskId = 10,
        startAt = "2026-08-20T01:00:00Z",
        endAt = "2026-08-20T02:00:00Z",
        createdAt = "2026-08-20T01:00:00Z",
        updatedAt = "2026-08-20T02:00:00Z",
    )
}
