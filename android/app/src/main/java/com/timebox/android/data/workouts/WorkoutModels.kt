package com.timebox.android.data.workouts

import com.timebox.android.data.parseActivityInstant
import java.math.BigDecimal
import java.time.Duration
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json

internal val workoutJson = Json { ignoreUnknownKeys = true; encodeDefaults = true }

@Serializable
internal data class WorkoutSnapshot(
    val revision: Int,
    val enabled: Boolean = false,
    val settings: WorkoutSettings = WorkoutSettings(),
    val types: List<WorkoutChoice> = emptyList(),
    val habits: List<WorkoutChoice> = emptyList(),
    val plans: List<WorkoutPlan> = emptyList(),
    val timezone: String = "UTC",
    val current: Int? = null,
    val library: Map<String, ExerciseDefinition> = emptyMap(),
    val workouts: Map<String, Workout> = emptyMap(),
) {
    val active get() = workouts.values.firstOrNull { it.status == "active" }
    val history get() = workouts.values.filter { it.status != "active" }.sortedByDescending { it.startedAt }
    val zone get() = ZoneId.of(timezone)
    fun day(workout: Workout): LocalDate = workout.startedAt.atZone(zone).toLocalDate()
    fun linked(blockId: Int): Workout? = workouts.values.firstOrNull {
        it.activity == blockId || it.intervals.any { interval -> interval.id == blockId }
    }
    fun exerciseHistory(exercise: String): List<Pair<Workout, WorkoutExercise>> =
        history.mapNotNull { workout ->
            workout.loggedExercises.firstOrNull { it.id == exercise }?.let { workout to it }
        }

    fun previous(workout: Workout, exercise: String): WorkoutExercise? =
        history.asSequence().filter { it.id != workout.id && it.startedAt < workout.startedAt }
            .firstNotNullOfOrNull { session ->
                session.exercises.firstOrNull { it.id == exercise && it.sets.any(WorkoutSet::isCompletedWork) }
            }
}

@Serializable
internal data class WorkoutSettings(
    @SerialName("task_type_ids") val taskTypeIds: List<Int> = emptyList(),
    val unit: String = "kg",
    val names: List<String> = listOf("Push", "Pull", "Legs"),
    @SerialName("rest_seconds") val restSeconds: Int = 90,
    @SerialName("auto_rest") val autoRest: Boolean = false,
    @SerialName("rest_overrides") val restOverrides: Map<String, Int> = emptyMap(),
    val increment: Double = 2.5,
    @SerialName("habit_id") val habitId: Int? = null,
    @SerialName("habit_minutes") val habitMinutes: Int = 20,
    @SerialName("habit_time_only") val habitTimeOnly: Boolean = true,
)

@Serializable
internal data class WorkoutChoice(val id: Int, val name: String)

@Serializable
internal data class WorkoutPlan(val id: Int, val name: String, @SerialName("task_type_id") val taskTypeId: Int, val start: String, val end: String)

@Serializable
internal data class ExerciseDefinition(
    val name: String, val equipment: String, val muscle: String = "", val mode: String, val aliases: List<String> = emptyList(),
)

@Serializable
internal data class Workout(
    val id: String,
    val name: String,
    val notes: String = "",
    val partial: Boolean = false,
    val status: String,
    val start: String,
    val end: String? = null,
    val activity: Int? = null,
    @SerialName("activity_name") val activityName: String? = null,
    @SerialName("task_type_id") val taskTypeId: Int? = null,
    val intervals: List<WorkoutInterval> = emptyList(),
    @SerialName("duration_seconds") val durationSeconds: Long = 0,
    val resumable: Boolean = false,
    val exercises: List<WorkoutExercise> = emptyList(),
) {
    val startedAt get() = parseActivityInstant(start)
    val loggedExercises get() = exercises.filter { it.metrics.count > 0 }
    val canRepeat get() = status != "active" && loggedExercises.isNotEmpty()
    val completedSets get() = exercises.sumOf { it.sets.count(WorkoutSet::done) }

    fun elapsed(now: Instant): Long = if (intervals.isEmpty()) durationSeconds else intervals.sumOf {
        Duration.between(parseActivityInstant(it.start), it.end?.let(::parseActivityInstant) ?: now).seconds.coerceAtLeast(0)
    }
}

@Serializable
internal data class WorkoutInterval(val id: Int, val start: String, val end: String? = null)

@Serializable
internal data class WorkoutExercise(
    val id: String, val notes: String = "", val sets: List<WorkoutSet> = emptyList(),
    val metrics: WorkoutMetrics = WorkoutMetrics(), val records: List<String> = emptyList(),
)

@Serializable
internal data class WorkoutSet(
    val id: String = "",
    val weight: String? = null,
    val unit: String = "kg",
    val reps: Int? = null,
    val seconds: Int? = null,
    val kind: String = "working",
    val notes: String = "",
    val done: Boolean = true,
    val completed: String? = null,
    @SerialName("left_reps") val leftReps: Int? = null,
    @SerialName("right_reps") val rightReps: Int? = null,
)

@Serializable
internal data class WorkoutMetrics(
    val count: Int = 0, val reps: Int = 0, val seconds: Int = 0, val max: Double? = null,
    val volume: Double? = null, val best: Map<String, Int> = emptyMap(), @SerialName("one_rm") val oneRM: Double? = null,
)

internal val WorkoutSet.isCompletedWork get() = done && kind != "warm-up"

internal fun WorkoutExercise.suggest(previous: WorkoutExercise?, unit: String): WorkoutSet? {
    val source = sets.lastOrNull { it.done && it.kind == "working" }
        ?: previous?.sets?.firstOrNull { it.done && it.kind == "working" }
        ?: return null
    return source.copy(id = "", completed = null, unit = if (source.weight == null) unit else source.unit, notes = "")
}

internal fun List<WorkoutSet>.measure(mode: String, unit: String): WorkoutMetrics {
    val sets = filter(WorkoutSet::isCompletedWork)
    val best = mutableMapOf<String, Int>()
    var oneRM: Double? = null
    var maxWeight: Double? = null
    var volume: Double? = null
    var reps = 0
    for (set in sets) {
        val split = set.leftReps != null || set.rightReps != null
        val enteredReps = set.reps ?: 0
        val performed = when {
            mode != "unilateral" -> enteredReps
            split -> (set.leftReps ?: 0) + (set.rightReps ?: 0)
            else -> enteredReps * 2
        }
        reps += performed
        val performance = if (mode == "unilateral" && split) maxOf(set.leftReps ?: 0, set.rightReps ?: 0) else enteredReps
        val weight = set.weight?.toDoubleOrNull()?.let { value ->
            if (set.unit == unit) value else if (unit == "kg") value * 0.45359237 else value / 0.45359237
        } ?: continue
        if (performance == 0) continue
        val comparableWeight = BigDecimal.valueOf(weight).setScale(3, java.math.RoundingMode.HALF_EVEN).stripTrailingZeros().toPlainString()
        best[comparableWeight] = maxOf(best[comparableWeight] ?: 0, performance)
        if (mode == "assisted") continue
        maxWeight = maxOf(maxWeight ?: weight, weight)
        if (mode in listOf("total", "per hand", "unilateral")) {
            volume = (volume ?: 0.0) + weight * performed * if (mode == "per hand") 2 else 1
            if (performance in 1..10) {
                val estimate = if (performance == 1) weight else weight * (1 + performance / 30.0)
                oneRM = maxOf(oneRM ?: estimate, estimate)
            }
        }
    }
    if (mode == "bodyweight") best["bodyweight"] = sets.maxOfOrNull { it.reps ?: 0 } ?: 0
    fun rounded(value: Double?) = value?.let {
        BigDecimal.valueOf(it).setScale(3, java.math.RoundingMode.HALF_EVEN).toDouble()
    }
    return WorkoutMetrics(sets.size, reps, sets.sumOf { it.seconds ?: 0 }, rounded(maxWeight), rounded(volume), best, rounded(oneRM))
}
