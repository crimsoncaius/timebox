package com.timebox.android.ui.battleplan

import androidx.lifecycle.SavedStateHandle
import com.timebox.android.data.PriorityLevel
import com.timebox.android.data.Project
import com.timebox.android.data.TaskStatus
import com.timebox.android.ui.day.ShownTaskType
import java.time.Instant
import java.time.LocalDate
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class TaskComposerValidationTest {
    @Test fun restoredDeadlineInASkippedHourCannotBeCreatedUntilCorrected() {
        val draft = TaskComposerDraft(title = "Task", deadlineMode = TaskDeadlineMode.DateTime,
            deadlineDate = "2027-03-14", deadlineTime = "02:15")
        val zone = "America/New_York"
        assertEquals(TaskComposerValidation.Invalid("That time doesn’t exist on this date. Choose another time."),
            validateTaskComposer(draft, zone))
        val valid = validateTaskComposer(draft.copy(deadlineTime = "03:15"), zone) as TaskComposerValidation.Valid
        assertEquals(Instant.parse("2027-03-14T07:15:00Z"), valid.request.deadlineAt)
    }

    @Test fun savingKeepsTheInferredTypeTheDraftShowed() {
        val draft = TaskComposerDraft(title = "Write  abstract")
        val shown = ShownTaskType("Write abstract", 4, null)
        assertEquals(4, draft.withShownType(shown).taskTypeId)
        assertEquals("writing", draft.withShownType(ShownTaskType("Write abstract", null, "writing")).pendingTypePath)
        assertEquals(draft.copy(title = "Run"), draft.copy(title = "Run").withShownType(shown))
        for (chosen in listOf(draft.copy(typeCleared = true), draft.copy(taskTypeId = 9), draft.copy(pendingTypePath = "work")))
            assertEquals(chosen, chosen.withShownType(shown))
    }

    @Test fun aDraftKeepsAnUnavailableChoiceForReview() {
        val projects = listOf(Project(42, "Timebox", Instant.EPOCH, Instant.EPOCH))
        val draft = TaskComposerDraft(title = "Task", projectId = -3, taskTypeId = 9)
        assertEquals("This Project is no longer available. Choose another before adding the Task.",
            unavailableChoice(draft, projects, emptyList()))
        assertEquals("This Task Type is no longer available. Choose another before adding the Task.",
            unavailableChoice(draft.resolved(mapOf(-3 to 42)), projects, emptyList()))
        assertEquals(null, unavailableChoice(TaskComposerDraft(title = "Task"), projects, emptyList()))
    }

    @Test fun queuedCreateSendsNullOnlyForAnExplicitUnset() {
        fun values(draft: TaskComposerDraft) =
            (validateTaskComposer(draft, "UTC") as TaskComposerValidation.Valid).request.queuedValues()
        val draft = TaskComposerDraft(title = "Task", description = "Notes")
        assertEquals(setOf("title", "description"), values(draft).keys)
        assertEquals(kotlinx.serialization.json.JsonNull, values(draft.copy(typeCleared = true))["task_type_id"])
        assertEquals(setOf("title", "description", "task_type_path"), values(draft.copy(pendingTypePath = "work")).keys)
    }

    @Test fun reminderWithoutDeadlineIsAccepted() {
        val result = validateTaskComposer(TaskComposerDraft(title = "Task", reminderEnabled = true,
            reminderDate = "2099-09-19", reminderTime = "09:00"), "Asia/Singapore") as TaskComposerValidation.Valid
        assertEquals(null, result.request.deadlineDate)
        assertEquals(Instant.parse("2099-09-19T01:00:00Z"), result.request.reminderAt)
    }

    @Test
    fun meaningfulDraftChangesCompareAgainstOpeningDefaults() {
        val initial = initialComposerDraft(BattlePlanScope.project(Project(42, "Timebox", Instant.EPOCH, Instant.EPOCH)), TaskStatus.InProgress)

        assertFalse(initial.copy(title = "Prepare launch notes").copy(title = "", description = "\n", moreOpen = true).hasMeaningfulChangesFrom(initial))
        assertTrue(initial.copy(title = "Prepare launch notes").hasMeaningfulChangesFrom(initial))
        assertTrue(initial.copy(projectId = null).hasMeaningfulChangesFrom(initial))
        assertTrue(initial.copy(status = TaskStatus.Open).hasMeaningfulChangesFrom(initial))
        assertTrue(initial.copy(taskTypeId = 7).hasMeaningfulChangesFrom(initial))
        assertTrue(initial.copy(urgency = PriorityLevel.High).hasMeaningfulChangesFrom(initial))
        assertTrue(initial.copy(importance = PriorityLevel.High).hasMeaningfulChangesFrom(initial))
        assertTrue(initial.copy(deadlineMode = TaskDeadlineMode.DateTime, deadlineDate = "2026-09-10", deadlineTime = "09:00").hasMeaningfulChangesFrom(initial))
        assertTrue(initial.copy(reminderEnabled = true, reminderDate = "2026-09-10", reminderTime = "08:00").hasMeaningfulChangesFrom(initial))
        assertTrue(initial.copy(readyToPlan = true).hasMeaningfulChangesFrom(initial))
    }

    @Test
    fun titleIsRequired() {
        val result = validateTaskComposer(TaskComposerDraft(title = "   "), "UTC")

        assertEquals(TaskComposerValidation.Invalid("Task title is required."), result)
    }

    @Test
    fun fullDraftMapsToOneCreateRequest() {
        val result = validateTaskComposer(
            TaskComposerDraft(
                title = "  Ship the composer  ",
                description = "  Verify the Android flow.  ",
                status = TaskStatus.InProgress,
                projectId = 3,
                taskTypeId = 7,
                urgency = PriorityLevel.High,
                importance = PriorityLevel.Medium,
                deadlineMode = TaskDeadlineMode.DateTime,
                deadlineDate = "2099-09-05",
                deadlineTime = "14:30",
                reminderEnabled = true,
                reminderDate = "2099-09-05",
                reminderTime = "13:30",
                readyToPlan = true,
            ),
            "Asia/Singapore",
        )

        assertTrue(result is TaskComposerValidation.Valid)
        val request = (result as TaskComposerValidation.Valid).request
        assertEquals("Ship the composer", request.title)
        assertEquals("Verify the Android flow.", request.description)
        assertEquals(TaskStatus.InProgress, request.status)
        assertEquals(3, request.projectId)
        assertEquals(7, request.taskTypeId)
        assertEquals(PriorityLevel.High, request.urgency)
        assertEquals(PriorityLevel.Medium, request.importance)
        assertEquals(true, request.readyToPlan)
        assertEquals(null, request.deadlineDate)
        assertEquals(Instant.parse("2099-09-05T06:30:00Z"), request.deadlineAt)
        assertEquals(Instant.parse("2099-09-05T05:30:00Z"), request.reminderAt)
    }

    @Test
    fun dateOnlyDeadlineRemainsAConfiguredLocalDate() {
        val result = validateTaskComposer(
            TaskComposerDraft(
                title = "Submit paperwork",
                deadlineMode = TaskDeadlineMode.DateOnly,
                deadlineDate = "2026-09-08",
            ),
            "Asia/Singapore",
        ) as TaskComposerValidation.Valid

        assertEquals(LocalDate.parse("2026-09-08"), result.request.deadlineDate)
        assertEquals(null, result.request.deadlineAt)
    }

    @Test
    fun completedIsNeverAValidCreationStatus() {
        val result = validateTaskComposer(
            TaskComposerDraft(title = "Reopened work", status = TaskStatus.Completed),
            "UTC",
        ) as TaskComposerValidation.Valid

        assertEquals(TaskStatus.Open, result.request.status)
    }

    @Test
    fun scopedDefaultsInheritProjectWithoutInheritingCompleted() {
        val draft = initialComposerDraft(
            BattlePlanScope(BattlePlanScopeKind.Project, projectId = 42, label = "Launch"),
            TaskStatus.Completed,
        )

        assertEquals(42, draft.projectId)
        assertEquals(TaskStatus.Open, draft.status)
    }

    @Test
    fun savedDraftRestoresAcrossViewModelRecreation() {
        val draft = restoreComposerDraft(
            SavedStateHandle(
                mapOf(
                    "battlePlan.composer.title" to "Durable draft",
                    "battlePlan.composer.status" to TaskStatus.InProgress.name,
                    "battlePlan.composer.projectId" to 9,
                    "battlePlan.composer.taskTypeId" to 12,
                    "battlePlan.composer.moreOpen" to true,
                    "battlePlan.composer.dirty" to true,
                    "battlePlan.composer.initialStatus" to TaskStatus.Open.name,
                    "battlePlan.composer.initialProjectId" to 4,
                ),
            ),
        )

        assertEquals("Durable draft", draft.title)
        assertEquals(TaskStatus.InProgress, draft.status)
        assertEquals(9, draft.projectId)
        assertEquals(12, draft.taskTypeId)
        assertEquals(true, draft.moreOpen)
        assertEquals(true, draft.dirty)

        val initial = restoreComposerInitialDraft(
            SavedStateHandle(
                mapOf(
                    "battlePlan.composer.initialStatus" to TaskStatus.Open.name,
                    "battlePlan.composer.initialProjectId" to 4,
                ),
            ),
        )
        assertEquals(TaskStatus.Open, initial.status)
        assertEquals(4, initial.projectId)
    }
}
