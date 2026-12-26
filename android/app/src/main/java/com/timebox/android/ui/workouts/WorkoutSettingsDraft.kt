package com.timebox.android.ui.workouts

import com.timebox.android.data.workouts.WorkoutSettings
import com.timebox.android.data.workouts.WorkoutSnapshot
import kotlinx.serialization.json.*

internal val workoutRestRange = 0..86400
internal val workoutHabitRange = 0..1440

/**
 * An open settings form. [seen] holds the saved value each field was edited from.
 * Submitting against it keeps a newer choice from another device for review.
 */
internal data class WorkoutSettingsDraft(
    val seen: WorkoutSettings,
    val create: Boolean = seen.taskTypeIds.isEmpty(),
    val typeIds: List<Int> = seen.taskTypeIds,
    val unit: String = seen.unit,
    val names: String = seen.names.joinToString(", "),
    val rest: String = seen.restSeconds.toString(),
    val autoRest: Boolean = seen.autoRest,
    val increment: String = seen.increment.toBigDecimal().stripTrailingZeros().toPlainString(),
    val overrides: Map<String, Int> = seen.restOverrides,
    val habit: Int? = seen.habitId,
    val habitMinutes: String = seen.habitMinutes.toString(),
    val habitTimeOnly: Boolean = seen.habitTimeOnly,
) {
    private val shortcuts get() = names.split(',').map { it.trim() }.filter { it.isNotBlank() }
    private val restSeconds get() = rest.toIntOrNull()?.takeIf { it in workoutRestRange }
    private val minimum get() = habitMinutes.toIntOrNull()?.takeIf { it in workoutHabitRange }
    private val weightIncrement get() = increment.toDoubleOrNull()?.takeIf { it.isFinite() && it > 0 && it <= 10000 }

    /** Shows newer saved values in untouched fields. Edited fields keep both the draft and the value it started from. */
    fun following(latest: WorkoutSettings): WorkoutSettingsDraft {
        if (latest == seen) return this
        val opened = WorkoutSettingsDraft(seen)
        val next = WorkoutSettingsDraft(latest)
        var draft = this
        fun follow(field: (WorkoutSettingsDraft) -> Any?, update: WorkoutSettingsDraft.() -> WorkoutSettingsDraft) {
            if (field(this) == field(opened)) draft = draft.update()
        }
        follow({ it.create }) { copy(create = next.create) }
        follow({ it.typeIds }) { copy(typeIds = next.typeIds, seen = seen.copy(taskTypeIds = latest.taskTypeIds)) }
        follow({ it.unit }) { copy(unit = next.unit, seen = seen.copy(unit = latest.unit)) }
        follow({ it.names }) { copy(names = next.names, seen = seen.copy(names = latest.names)) }
        follow({ it.rest }) { copy(rest = next.rest, seen = seen.copy(restSeconds = latest.restSeconds)) }
        follow({ it.autoRest }) { copy(autoRest = next.autoRest, seen = seen.copy(autoRest = latest.autoRest)) }
        follow({ it.increment }) { copy(increment = next.increment, seen = seen.copy(increment = latest.increment)) }
        follow({ it.overrides }) { copy(overrides = next.overrides, seen = seen.copy(restOverrides = latest.restOverrides)) }
        follow({ it.habit }) { copy(habit = next.habit, seen = seen.copy(habitId = latest.habitId)) }
        follow({ it.habitMinutes }) { copy(habitMinutes = next.habitMinutes, seen = seen.copy(habitMinutes = latest.habitMinutes)) }
        follow({ it.habitTimeOnly }) { copy(habitTimeOnly = next.habitTimeOnly, seen = seen.copy(habitTimeOnly = latest.habitTimeOnly)) }
        return draft
    }

    fun valid(enabled: Boolean): Boolean = (create && !enabled || typeIds.isNotEmpty()) &&
        (!enabled || (restSeconds != null && weightIncrement != null && (habit == null || minimum != null) &&
            shortcuts.size <= 50 && shortcuts.all { it.length <= 100 }))

    fun changes(enabled: Boolean): JsonObject = buildJsonObject {
        if (!enabled) put("enabled", true)
        if (!enabled && create) put("create_type", "exercise/gym")
        else if (typeIds != seen.taskTypeIds || !enabled) put("task_type_ids", JsonArray(typeIds.map(::JsonPrimitive)))
        if (unit != seen.unit || !enabled) put("unit", unit)
        if (!enabled) return@buildJsonObject
        if (names != WorkoutSettingsDraft(seen).names && shortcuts != seen.names) put("names", JsonArray(shortcuts.map(::JsonPrimitive)))
        restSeconds?.takeIf { it != seen.restSeconds }?.let { put("rest_seconds", it) }
        if (autoRest != seen.autoRest) put("auto_rest", autoRest)
        weightIncrement?.takeIf { it != seen.increment }?.let { put("increment", it) }
        if (overrides != seen.restOverrides) put("rest_overrides", JsonObject(overrides.mapValues { JsonPrimitive(it.value) }))
        if (habit != seen.habitId) put("habit_id", habit?.let(::JsonPrimitive) ?: JsonNull)
        minimum?.takeIf { it != seen.habitMinutes }?.let { put("habit_minutes", it) }
        if (habitTimeOnly != seen.habitTimeOnly) put("habit_time_only", habitTimeOnly)
    }

    fun baseline(snapshot: WorkoutSnapshot) = snapshot.copy(settings = seen)
}
