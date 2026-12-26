package com.timebox.android.data

import com.timebox.android.data.remote.PatchField
import com.timebox.android.data.remote.patchBody
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonPrimitive

internal fun ProjectPatch.toJson(): JsonObject = patchBody {
    string("name", name)
}

internal fun BattleTaskPatch.toJson(): JsonObject = patchBody {
    string("title", title)
    string("description", description)
    boolean("ready_to_plan", readyToPlan)
    string("status", status.map { it.wire })
    int("project_id", projectId)
    int("task_type_id", taskTypeId)
    string("urgency", urgency.map { it.wire })
    string("importance", importance.map { it.wire })
    string("deadline_date", deadlineDate.map(LocalDateEncoder))
    string("deadline_at", deadlineAt.map(InstantEncoder))
    string("reminder_at", reminderAt.map(InstantEncoder))
    boolean("is_blocked", isBlocked)
    string("blocking_reason", blockingReason)
}

internal fun RecurringTemplatePatch.toJson(): JsonObject = patchBody {
    string("title", title)
    string("description", description)
    int("task_type_id", taskTypeId)
    string("urgency", urgency.map { it.wire })
    string("importance", importance.map { it.wire })
    string("frequency", frequency.map { it.wire })
    int("interval", interval)
    ints("weekdays", weekdays)
    int("month_day", monthDay)
    int("quota_count", quotaCount)
    string("start_date", startDate.map(LocalDateEncoder))
    string("end_date", endDate.map(LocalDateEncoder))
    int("cycle_limit", cycleLimit)
    strings("checklist_titles", checklistTitles)
    boolean("confirm_backfill", confirmBackfill)
    boolean("keep_unfinished_overdue", keepUnfinishedOverdue)
    boolean("track_as_habit", trackAsHabit)
    ints("habit_checklist_item_ids", habitChecklistItemIds)
    if (checklistTitles is PatchField.Value && habitChecklistItemIds is PatchField.Value) {
        boolean("inherit_new_item_tracking", PatchField.of(true))
    }
    int("track_checklist_item_id", trackChecklistItemId)
    string("preplanning_mode", preplanningMode)
    json("preplanning_schedule", preplanningSchedule.map { it.toPatchJson() })
}

private fun RecurringPreplanningSchedule.toPatchJson(): JsonElement = JsonObject(mapOf(
    "slots" to JsonArray(slots.map { slot ->
        JsonObject(buildMap {
            slot.key?.let { put("key", JsonPrimitive(it)) }
            put("weekday", slot.weekday?.let(::JsonPrimitive) ?: JsonNull)
            put("start_minute", JsonPrimitive(slot.startMinute))
            put("end_minute", JsonPrimitive(slot.endMinute))
        })
    }),
))

internal fun timeBlockPatchBody(
    taskTypeId: Int?,
    taskId: PatchField<Int>,
    name: String?,
    note: String?,
    startMinute: Int?,
    endMinute: Int?,
): JsonObject = patchBody {
    if (taskTypeId != null) int("task_type_id", PatchField.of(taskTypeId))
    int("task_id", taskId)
    if (name != null) string("name", PatchField.of(name))
    if (note != null) string("note", PatchField.of(note))
    if (startMinute != null) int("start_minute", PatchField.of(startMinute))
    if (endMinute != null) int("end_minute", PatchField.of(endMinute))
}

/** A Planned Block's one exact interval, which may cross midnight. */
internal fun timeBlockIntervalBody(startAt: java.time.Instant, endAt: java.time.Instant): JsonObject = patchBody {
    string("start_at", PatchField.of(InstantEncoder(startAt)))
    string("end_at", PatchField.of(InstantEncoder(endAt)))
}

private val LocalDateEncoder: (java.time.LocalDate) -> String = { it.toString() }
private val InstantEncoder: (java.time.Instant) -> String = { it.toString() }

private fun <T, R> PatchField<T>.map(transform: (T) -> R): PatchField<R> = when (this) {
    PatchField.Absent -> PatchField.Absent
    PatchField.Null -> PatchField.Null
    is PatchField.Value -> PatchField.Value(transform(value))
}
