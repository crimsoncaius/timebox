package com.timebox.android.ui.battleplan

import com.timebox.android.data.*
import com.timebox.android.data.remote.PatchField
import org.junit.Assert.*
import org.junit.Test

class RoutinePatchTest {
    private val baseline = RecurringEditorUiState(templateId = 1, title = "Review", startDate = "2026-09-21", frequency = RecurrenceFrequency.Weekly, weekdays = setOf(0), description = "Original")

    @Test fun `renaming does not send recurrence or checklist fields`() {
        val patch = recurringDraftPatch(baseline, baseline.copy(title = "New name"), false)
        assertEquals(PatchField.of("New name"), patch.title)
        assertEquals(PatchField.Absent, patch.frequency)
        assertEquals(PatchField.Absent, patch.startDate)
        assertEquals(PatchField.Absent, patch.weekdays)
        assertEquals(PatchField.Absent, patch.checklistTitles)
        assertEquals(PatchField.Absent, patch.preplanningSchedule)
    }
    @Test fun `choosing checklist habits sends the tracked set only when it changes`() {
        val before = baseline.copy(trackAsHabit = true, trackedChecklistItemIds = setOf(3, 1))
        assertEquals(PatchField.Absent, recurringDraftPatch(before, before.copy(title = "Renamed"), false).habitChecklistItemIds)
        val patch = recurringDraftPatch(before, before.copy(trackedChecklistItemIds = setOf(3)), false)
        assertEquals(PatchField.of(listOf(3)), patch.habitChecklistItemIds)
        assertEquals(PatchField.Absent, patch.trackAsHabit)
        assertTrue(patch.toJson().toString().contains("\"habit_checklist_item_ids\":[3]"))
    }
    @Test fun `new lines follow series tracking when another item is opted out`() {
        val before = baseline.copy(trackAsHabit = true, checklistText = "Tea\nRead", trackedChecklistItemIds = setOf(3, 1))
        val after = before.copy(checklistText = "Tea\nRead\nStretch", trackedChecklistItemIds = setOf(3))
        val patch = recurringDraftPatch(before, after, false).toJson()
        assertEquals("true", patch["inherit_new_item_tracking"].toString())
        assertEquals("[3]", patch["habit_checklist_item_ids"].toString())
    }
    @Test fun `clearing optional fields sends null and leaves others absent`() {
        val before = baseline.copy(importance = PriorityLevel.High, taskTypeId = 4)
        val patch = recurringDraftPatch(before, before.copy(importance = null, taskTypeId = null), false)
        assertEquals(PatchField.Null, patch.importance)
        assertEquals(PatchField.Null, patch.taskTypeId)
        assertEquals(PatchField.Absent, patch.urgency)
        assertEquals(PatchField.Absent, patch.description)
    }
    @Test fun `changing monthly to weekly clears the monthly day`() {
        val before = baseline.copy(frequency = RecurrenceFrequency.Monthly, monthDay = "31", weekdays = emptySet())
        val patch = recurringDraftPatch(before, before.copy(frequency = RecurrenceFrequency.Weekly, weekdays = setOf(0, 3)), true)
        assertEquals(PatchField.Null, patch.monthDay)
        assertEquals(PatchField.of(listOf(0, 3)), patch.weekdays)
        assertEquals(PatchField.of(true), patch.confirmBackfill)
    }
    @Test fun `replacing dated ending with cycle limit clears end date`() {
        val before = baseline.copy(endMode = RecurrenceEndMode.EndDate, endDate = "2026-12-21")
        val patch = recurringDraftPatch(before, before.copy(endMode = RecurrenceEndMode.CycleLimit, cycleLimit = "5"), false)
        assertEquals(PatchField.Null, patch.endDate)
        assertEquals(PatchField.of(5), patch.cycleLimit)
    }
    @Test fun `removing preplanning sends explicit null`() {
        val before = baseline.copy(preplanningSlots = listOf(RecurringPreplanningSlotDraft(weekday = 0)))
        assertEquals(PatchField.Null, recurringDraftPatch(before, baseline, false).preplanningSchedule)
    }
    @Test fun `switching timed planning to queue clears slots and serializes the destination`() {
        val before = baseline.copy(preplanningSlots = listOf(RecurringPreplanningSlotDraft(weekday = 0)))
        val after = before.copy(queuePreplanning = true, preplanningSlots = emptyList())
        val patch = recurringDraftPatch(before, after, false)
        assertEquals(PatchField.of("ready_to_plan"), patch.preplanningMode)
        assertEquals(PatchField.Null, patch.preplanningSchedule)
        assertTrue(patch.toJson().toString().contains("\"preplanning_mode\":\"ready_to_plan\""))
        assertEquals(PatchField.of("none"), recurringDraftPatch(after, baseline, false).preplanningMode)
    }

    @Test fun `queue choice survives draft restoration and has no timed schedule`() {
        val draft = baseline.copy(queuePreplanning = true)
        val saver = routineDraftSaver(baseline)
        val saved = with(saver) { androidx.compose.runtime.saveable.SaverScope { true }.save(draft) }!!
        val restored = saver.restore(saved)!!
        assertTrue(restored.queuePreplanning)
        assertEquals("ready_to_plan", restored.preplanningDestination())
        assertNull(restored.toPreplanningSchedule())
        assertEquals("none", restored.copy(mode = RecurrenceMode.Quota).preplanningDestination())
    }
    @Test fun `quota summaries retain their period and scheduled summaries their selected days`() {
        val quota = baseline.copy(mode = RecurrenceMode.Quota, quotaCount = "3", frequency = RecurrenceFrequency.Monthly)
        assertEquals("3 times per month", routineRuleSummary(quota))
        assertEquals("Every 2 weeks · Mon, Thu", routineRuleSummary(baseline.copy(interval = "2", weekdays = setOf(3, 0))))
    }
}
