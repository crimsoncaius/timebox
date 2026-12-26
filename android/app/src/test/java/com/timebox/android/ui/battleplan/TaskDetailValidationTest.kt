package com.timebox.android.ui.battleplan

import androidx.lifecycle.SavedStateHandle
import com.timebox.android.data.PriorityLevel
import com.timebox.android.data.TaskStatus
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.Instant
import java.time.LocalDate
import java.time.LocalTime
import java.time.ZoneId

class TaskDetailValidationTest {
    @Test
    fun unchangedDeadlineKeepsItsOccurrenceAndPrecisionOnAnImportanceEdit() {
        val day = LocalDate.parse("2027-11-07")
        val zone = ZoneId.of("America/New_York")
        for (stamp in listOf("2027-11-07T05:30:00Z", "2027-11-07T06:30:27.250001Z")) {
            val saved = Instant.parse(stamp)
            val original = task(1).copy(deadlineAt = saved)
            val state = TaskDetailUiState(task = original, timezone = zone.id)
            val opened = original.toTaskDetailDraft(zone)
            val confirmed = withScheduleDate(opened, false, day, saved.atZone(zone))
            assertEquals(opened, confirmed)
            val draft = withScheduleTime(confirmed, false, LocalTime.of(1, 30)).copy(importance = PriorityLevel.High)
            val valid = validateTaskDraft(state.withDraft(draft)) as TaskDraftValidation.Valid
            assertEquals(saved, valid.deadlineAt)
            assertNull(valid.deadlineDate)
        }
    }

    @Test
    fun movingIntoASkippedTimeRequiresAValidReplacement() {
        val saved = Instant.parse("2027-03-13T07:30:00Z")
        val zone = ZoneId.of("America/New_York")
        val original = task(1).copy(deadlineAt = saved)
        val state = TaskDetailUiState(task = original, timezone = zone.id)
        val moved = withScheduleDate(original.toTaskDetailDraft(zone), false, LocalDate.parse("2027-03-14"), saved.atZone(zone))
        assertEquals("02:30", moved.deadlineTime)
        val problem = validateTaskDraft(state.withDraft(moved)) as TaskDraftValidation.Invalid
        assertEquals(TaskDraftField.DeadlineTime, problem.field)
        assertEquals("That time doesn’t exist on this date. Choose another time.", problem.message)
        val corrected = withScheduleTime(moved, false, LocalTime.of(3, 15))
        assertEquals(Instant.parse("2027-03-14T07:15:00Z"),
            (validateTaskDraft(state.withDraft(corrected)) as TaskDraftValidation.Valid).deadlineAt)
        assertEquals(Instant.parse("2027-03-15T06:30:00Z"),
            (validateTaskDraft(state.withDraft(moved.copy(deadlineDate = "2027-03-15"))) as TaskDraftValidation.Valid).deadlineAt)
    }

    @Test
    fun dateOnlyDeadlineStaysOnItsDayAfterAZoneChangeAndRename() {
        val date = LocalDate.parse("2027-01-05")
        val original = task(1, deadlineDate = date)
        val opened = original.toTaskDetailDraft(ZoneId.of("America/New_York"))
        val latest = original.toTaskDetailDraft(ZoneId.of("America/Los_Angeles"))
        val changed = mergeTaskField(TaskSheetField.Title, latest, opened.copy(title = "Renamed"))
        val state = TaskDetailUiState(task = original, timezone = "America/Los_Angeles")
        val valid = validateTaskDraft(state.withDraft(changed)) as TaskDraftValidation.Valid
        assertEquals(opened, latest)
        assertEquals(date, valid.deadlineDate)
        assertNull(valid.deadlineAt)
    }

    @Test
    fun independentReminderValidatesOnlyNewChoicesAndPreservesSavedPrecision() {
        val now = Instant.parse("2026-09-19T12:00:00Z")
        val draft = TaskDetailUiState(title = "Task", timezone = "UTC", reminderEnabled = true,
            reminderDate = "2026-09-19", reminderTime = "11:00")
        assertEquals("Reminder must be in the future.", (validateTaskDraft(draft, now) as TaskDraftValidation.Invalid).message)
        val saved = Instant.parse("2026-09-19T11:00:42Z")
        assertEquals(saved, (validateTaskDraft(draft, now, saved) as TaskDraftValidation.Valid).reminderAt)
        assertTrue(validateTaskDraft(draft.copy(reminderTime = "13:00"), now) is TaskDraftValidation.Valid)
    }

    @Test
    fun dateOnlyDeadlineDoesNotConstrainReminder() {
        val valid = validateTaskDraft(
            TaskDetailUiState(
                title = "Task", timezone = "Asia/Singapore", deadlineMode = TaskDeadlineMode.DateOnly,
                deadlineDate = "2099-08-17", reminderEnabled = true,
                reminderDate = "2099-08-17", reminderTime = "23:59",
            )
        ) as TaskDraftValidation.Valid

        assertEquals(LocalDate.parse("2099-08-17"), valid.deadlineDate)
        assertEquals(Instant.parse("2099-08-17T15:59:00Z"), valid.reminderAt)
    }

    @Test
    fun reminderAtDeadlineIsAccepted() {
        val result = validateTaskDraft(
            TaskDetailUiState(
                title = "Task", timezone = "Asia/Singapore", deadlineMode = TaskDeadlineMode.DateTime,
                deadlineDate = "2099-08-17", deadlineTime = "10:00", reminderEnabled = true,
                reminderDate = "2099-08-17", reminderTime = "10:00",
            )
        )
        assertTrue(result is TaskDraftValidation.Valid)
    }

    @Test
    fun clearingDeadlineProducesExplicitlyEmptyDomainValues() {
        val valid = validateTaskDraft(TaskDetailUiState(title = "Task", deadlineMode = TaskDeadlineMode.None)) as TaskDraftValidation.Valid
        assertEquals(null, valid.deadlineDate)
        assertEquals(null, valid.deadlineAt)
        assertEquals(null, valid.reminderAt)
    }

    @Test
    fun validationIdentifiesTheFieldThatNeedsCorrection() {
        val invalid = validateTaskDraft(
            TaskDetailUiState(
                title = "Task",
                deadlineMode = TaskDeadlineMode.DateOnly,
                deadlineDate = "not-a-date",
            )
        ) as TaskDraftValidation.Invalid

        assertEquals(TaskDraftField.DeadlineDate, invalid.field)
        assertEquals("Enter a deadline date as YYYY-MM-DD.", invalid.message)
    }

    @Test
    fun recoveredDraftRoundTripsWithItsBaselineVersionAndNullableSelections() {
        val handle = SavedStateHandle()
        val draft = TaskDetailDraft(
            title = "Recovered title",
            description = "Recovered description",
            status = TaskStatus.InProgress,
            projectId = null,
            taskTypeId = 9,
            urgency = PriorityLevel.High,
            importance = null,
            deadlineMode = TaskDeadlineMode.DateTime,
            deadlineDate = "2026-09-04",
            deadlineTime = "14:30",
            reminderEnabled = true,
            reminderDate = "2026-09-04",
            reminderTime = "13:30",
            readyToPlan = true,
        )

        persistTaskDetailDraft(handle, taskId = 54, baselineVersion = 7, draft = draft)

        assertEquals(PersistedTaskDetailDraft(draft, 7), restoreTaskDetailDraft(handle, 54))
        assertNull(restoreTaskDetailDraft(handle, 55))
        clearTaskDetailDraft(handle)
        assertNull(restoreTaskDetailDraft(handle, 54))
    }

    @Test
    fun normalizationTreatsWhitespaceOnlyTitleAndDescriptionChangesAsClean() {
        val baseline = TaskDetailDraft(
            title = "Task",
            description = "Notes",
            status = TaskStatus.Open,
            projectId = null,
            taskTypeId = null,
            urgency = null,
            importance = null,
            deadlineMode = TaskDeadlineMode.None,
            deadlineDate = "",
            deadlineTime = "",
            reminderEnabled = false,
            reminderDate = "",
            reminderTime = "",
            readyToPlan = false,
        )

        assertEquals(baseline.normalized(), baseline.copy(title = " Task ", description = "Notes ").normalized())
    }
}
