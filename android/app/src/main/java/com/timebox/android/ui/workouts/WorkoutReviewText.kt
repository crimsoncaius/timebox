package com.timebox.android.ui.workouts

import com.timebox.android.data.parseActivityInstant
import com.timebox.android.data.workouts.*
import java.time.Instant
import java.time.format.DateTimeFormatter
import java.util.Locale
import kotlinx.serialization.json.*

internal data class WorkoutReviewRow(val label: String, val latest: String, val pending: String)

/** One group of work that a deletion removes, ready to show or compare. */
internal data class WorkoutContents(val title: String, val lines: List<String>)

private val WorkoutReview.workout get() = seen.workouts[command.text("workout")]
private val WorkoutReview.exercise get() = workout?.exercises?.find { it.id == command.text("exercise") }
private val WorkoutReview.sets get() = (command["sets"] as? JsonArray).orEmpty()
    .map { workoutJson.decodeFromJsonElement(WorkoutSet.serializer(), it) }

internal val WorkoutReview.target: String? get() {
    val known = workout ?: before ?: return null
    return listOfNotNull(command.text("exercise")?.let(seen::exerciseName), known.name, seen.recordDate(known.start)).joinToString(" · ")
}

internal val WorkoutReview.notice: String? get() = when {
    !canRetry -> "Enable Workouts to see the latest saved version."
    command.text("workout") != null && workout == null -> "This workout is no longer available."
    else -> null
}

internal val WorkoutReview.overwritten: String? get() {
    if (rows.isEmpty()) return null
    val labels = rows.filter { it.latest != it.pending }.map { it.label }
    return if (labels.isEmpty()) "Both versions match." else "Retry will overwrite: ${labels.joinToString()}."
}

internal val WorkoutReview.contents: List<WorkoutContents> get() = when (action) {
    "discard" -> workout?.let { seen.contents(it, before) }.orEmpty()
    "remove" -> exercise?.let { row ->
        // Removals queued by an older version have no confirmed copy to compare with.
        listOf(seen.contents(row, before?.exercises?.find { it.id == row.id }, compared = before != null))
    }.orEmpty()
    else -> emptyList()
}

internal val WorkoutReview.effect: String get() {
    val name = command.text("name") ?: "Workout"
    return when (action) {
        "discard" -> if (command.flag("delete_time") == true)
            "Discard and delete time. Retrying will delete this workout and permanently delete its recorded time."
            else "Discard and keep time. Retrying will delete this workout. Its recorded time will stay in Day."
        "remove" -> "Retrying will remove ${seen.exerciseName(command.text("exercise"))} with all its sets and notes from this workout."
        "delete" -> "Retrying will delete this set."
        "start" -> (if (seen.current == null) "Retrying will start " else "Retrying will switch the Current Activity to ") + "$name."
        "historical" -> "Retrying will log $name, ${seen.recordDate(command.text("start"))} – ${seen.recordDate(command.text("end"))}."
        "finish" -> "Retrying will finish this workout."
        "log" -> "Retrying will add ${sets.joinToString("; ") { it.reviewDetails(seen.mode(command.text("exercise"))) }}."
        "add" -> {
            val ids = (command["exercises"] as? JsonArray)?.map { it.jsonPrimitive.content }.orEmpty()
                .ifEmpty { listOfNotNull(command.text("exercise")) }
            "Retrying will add ${ids.joinToString(transform = seen::exerciseName)}."
        }
        "create" -> "Retrying will create the exercise ${(command["custom"] as? JsonObject)?.text("name").orEmpty()}."
        "merge" -> "Retrying will merge this workout with " +
            (seen.workouts[command.text("other")]?.let { "${it.name}, ${seen.recordDate(it.start)}" } ?: "another workout") + "."
        "relink" -> if (command.flag("restore_type") == true) "Retrying will restore the linked Task Type."
            else "Retrying will attach the chosen recorded time to this workout."
        else -> "Retrying will replace the latest saved values with your change."
    }
}

/** Every field the change replaces beside the latest saved value. */
internal val WorkoutReview.rows: List<WorkoutReviewRow> get() {
    // A disabled snapshot omits workouts, so it cannot show whether an entry still exists.
    if (!canRetry) return emptyList()
    return when (action) {
        "edit", "delete" -> {
            val mode = seen.mode(command.text("exercise"))
            val saved = exercise?.sets?.find { it.id == command.text("set_id") }
            val pending = sets.firstOrNull().takeIf { action == "edit" }
            fun row(label: String, value: (WorkoutSet) -> String) =
                WorkoutReviewRow(label, saved?.let(value) ?: "Set removed", pending?.let(value) ?: "Delete set")
            listOf(
                row("Set") { it.reviewMeasurement(mode) },
                row("Set type") { it.kind },
                row("Completed") { yesNo(it.done) },
                row("Set notes") { it.notes.orNone() },
            )
        }
        "update" -> {
            val session = workout ?: return emptyList()
            val editsExercise = command.text("exercise") != null
            if (editsExercise && exercise == null) return emptyList()
            listOfNotNull(
                command.text("name")?.let { WorkoutReviewRow("Workout name", session.name, it) },
                command.text("notes")?.let {
                    WorkoutReviewRow(if (editsExercise) "Exercise notes" else "Workout notes",
                        (if (editsExercise) exercise?.notes.orEmpty() else session.notes).orNone(), it.orNone())
                },
                command.flag("partial")?.let { WorkoutReviewRow("Partial workout", yesNo(session.partial), yesNo(it)) },
            )
        }
        "move" -> {
            val index = workout?.exercises?.indexOfFirst { it.id == command.text("exercise") }?.takeIf { it >= 0 } ?: return emptyList()
            val position = command.number("position") ?: return emptyList()
            listOf(WorkoutReviewRow("Position", "${index + 1}", "${position + 1}"))
        }
        "configure" -> {
            val patch = command["settings"] as? JsonObject ?: return emptyList()
            val saved = workoutJson.encodeToJsonElement(WorkoutSettings.serializer(), seen.settings).jsonObject
            listOfNotNull(
                patch.flag("enabled")?.let { WorkoutReviewRow("Workouts enabled", yesNo(seen.enabled), yesNo(it)) },
                patch.text("create_type")?.let { WorkoutReviewRow("Task Type", seen.setting("task_type_ids", saved), it) },
            ) + settingLabels.filterKeys(patch::containsKey).map { (key, label) ->
                WorkoutReviewRow(label, seen.setting(key, saved), seen.setting(key, patch))
            }
        }
        else -> emptyList()
    }
}

private val settingLabels = mapOf(
    "task_type_ids" to "Linked Task Types", "unit" to "Weight unit", "names" to "Workout shortcuts",
    "rest_seconds" to "Rest (seconds)", "auto_rest" to "Start rest after a set", "rest_overrides" to "Exercise rest overrides",
    "increment" to "Weight increment", "habit_id" to "Habit", "habit_minutes" to "Minimum workout minutes",
    "habit_time_only" to "Count workouts without sets",
)

private fun WorkoutSnapshot.setting(key: String, settings: JsonObject): String {
    fun List<WorkoutChoice>.named(id: Int?) = find { it.id == id }?.name ?: "#$id"
    return when (val value = settings[key]) {
        is JsonArray -> value.joinToString {
            if (key == "task_type_ids") types.named(it.jsonPrimitive.intOrNull) else it.jsonPrimitive.content
        }.ifEmpty { "None" }
        is JsonObject -> value.toSortedMap().entries
            .joinToString { (id, seconds) -> "${exerciseName(id)} ${seconds.jsonPrimitive.content} s" }.ifEmpty { "None" }
        is JsonPrimitive -> when {
            key == "habit_id" -> value.intOrNull?.let { habits.named(it) } ?: "No Habit"
            value.booleanOrNull != null -> yesNo(value.boolean)
            !value.isString && value.doubleOrNull != null -> value.content.toBigDecimal().stripTrailingZeros().toPlainString()
            else -> value.contentOrNull ?: "None"
        }
        null -> if (key == "habit_id") "No Habit" else "None"
    }
}

private fun yesNo(value: Boolean) = if (value) "Yes" else "No"
private fun String.orNone() = trim().ifEmpty { "None" }
private fun WorkoutSnapshot.exerciseName(id: String?) = library[id]?.name ?: id.orEmpty()
private fun WorkoutSnapshot.mode(exercise: String?) = library[exercise]?.mode ?: "total"

private val recordDate = DateTimeFormatter.ofPattern("d MMM yyyy, HH:mm", Locale.ENGLISH)
internal fun WorkoutSnapshot.recordDate(value: String?) =
    value?.let { parseActivityInstant(it).atZone(zone).format(recordDate) } ?: "now"

/** Repetitions are always named, so a value reads on its own away from the set list. */
internal fun WorkoutSet.reviewMeasurement(mode: String): String {
    val text = compactMeasurement(mode)
    return if (weight != null && reps != null && mode !in setOf("seconds", "unilateral")) "$text reps" else text
}

internal fun WorkoutSet.reviewDetails(mode: String): String = listOfNotNull(
    reviewMeasurement(mode), kind, if (done) "Completed" else "Not completed",
    notes.trim().ifEmpty { null }?.let { "Notes: $it" },
).joinToString(" · ")

/** [compared] flags work that is new or changed since [before], the version originally confirmed. */
internal fun WorkoutSnapshot.contents(
    exercise: WorkoutExercise, before: WorkoutExercise? = null, compared: Boolean = false,
): WorkoutContents {
    val mode = mode(exercise.id)
    val previous = before?.sets.orEmpty()
    val notes = exercise.notes.trim()
    val notesChanged = compared && notes != before?.notes.orEmpty().trim()
    return WorkoutContents((if (compared && before == null) "New · " else "") + exerciseName(exercise.id), buildList {
        if (notes.isNotEmpty() || notesChanged) add((if (notesChanged) "Changed · " else "") + "Notes: ${notes.orNone()}")
        if (exercise.sets.isEmpty()) add("No sets")
        exercise.sets.forEachIndexed { index, set ->
            val earlier = previous.find { it.id == set.id }
            val flag = when {
                !compared -> ""
                earlier == null -> "New · "
                set.comparable() != earlier.comparable() -> "Changed · "
                else -> ""
            }
            add("${index + 1}. $flag${set.reviewDetails(mode)}")
        }
        previous.filter { old -> exercise.sets.none { it.id == old.id } }.forEach { add("Already removed · ${it.reviewDetails(mode)}") }
    })
}

internal fun WorkoutSnapshot.contents(workout: Workout, before: Workout? = null, now: Instant = Instant.now()): List<WorkoutContents> {
    fun flag(same: (Workout) -> Boolean) = if (before == null || same(before)) "" else "Changed · "
    val status = when (workout.status) { "active" -> "Active"; "detached" -> "Disconnected"; else -> "Finished" }
    val notes = workout.notes.trim()
    val summary = WorkoutContents(flag { it.name == workout.name } + workout.name, buildList {
        add(flag { it.status == workout.status && it.partial == workout.partial } + status + if (workout.partial) " · Partial" else "")
        add(flag { it.timeScope() == workout.timeScope() } + "Recorded time: ${workoutDuration(workout.elapsed(now))}")
        workout.intervals.forEach { add("${recordDate(it.start)} – ${recordDate(it.end)}") }
        if (notes.isNotEmpty() || !before?.notes?.trim().isNullOrEmpty())
            add(flag { it.notes.trim() == notes } + "Notes: ${notes.orNone()}")
        if (workout.exercises.isEmpty()) add("No exercises")
        before?.exercises.orEmpty().filter { old -> workout.exercises.none { it.id == old.id } }
            .forEach { add("Already removed · ${exerciseName(it.id)}") }
    })
    return listOf(summary) + workout.exercises.map { row ->
        contents(row, before?.exercises?.find { it.id == row.id }, compared = before != null)
    }
}
