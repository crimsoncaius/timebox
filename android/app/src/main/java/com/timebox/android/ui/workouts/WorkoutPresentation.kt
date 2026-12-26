package com.timebox.android.ui.workouts

import com.timebox.android.data.workouts.Workout
import com.timebox.android.data.workouts.WorkoutExercise
import com.timebox.android.data.workouts.WorkoutSet
import com.timebox.android.data.workouts.WorkoutSnapshot
import com.timebox.android.data.workouts.isCompletedWork
import java.math.BigDecimal
import java.math.RoundingMode
import java.util.Locale
import kotlin.math.abs

internal fun WorkoutSnapshot.quickRepeats(): List<Workout> {
    if (active != null) return emptyList()
    return history.asSequence().filter(Workout::canRepeat)
        .distinctBy { it.name.trim().lowercase(Locale.ROOT) }.take(3).toList()
}

internal fun WorkoutSnapshot.exercisePreview(workout: Workout): String = buildList {
    addAll(workout.exercises.take(2).map { library[it.id]?.name ?: it.id })
    if (workout.exercises.size > 2) add("+${workout.exercises.size - 2}")
}.joinToString(" · ")

internal val Workout.workingVolume: Double?
    get() = exercises.mapNotNull { it.metrics.volume }.takeIf { it.isNotEmpty() }?.sum()

internal data class HistoryExercise(val name: String, val count: Int, val topSet: String)

internal data class HistoryTraining(
    val exercises: List<HistoryExercise>,
    val additionalExercises: Int,
    val sets: Int,
    val volume: Double?,
    val records: Int,
)

internal fun WorkoutSnapshot.historyTraining(workout: Workout): HistoryTraining {
    val entries = workout.exercises.mapNotNull { exercise ->
        val sets = exercise.sets.filter(WorkoutSet::isCompletedWork)
        if (sets.isEmpty()) return@mapNotNull null
        val definition = library[exercise.id]
        val mode = definition?.mode ?: "total"
        HistoryExercise(definition?.name ?: exercise.id, sets.size,
            topWorkingSet(sets, mode)?.compactMeasurement(mode) ?: "—")
    }
    return HistoryTraining(entries.take(3), (entries.size - 3).coerceAtLeast(0), entries.sumOf { it.count },
        workout.workingVolume, workout.exercises.sumOf { it.records.size })
}

private val kgPerPound = BigDecimal("0.45359237")

private fun topWorkingSet(sets: List<WorkoutSet>, mode: String): WorkoutSet? = when (mode) {
    "seconds" -> sets.maxByOrNull { it.seconds ?: 0 }
    "bodyweight" -> sets.maxByOrNull { it.reps ?: 0 }
    else -> sets.maxWithOrNull(compareBy<WorkoutSet> { set ->
        set.weight?.toBigDecimalOrNull()?.let { weight ->
            val normalized = if (set.unit == "lb") weight * kgPerPound else weight
            if (mode == "assisted") normalized.negate() else normalized
        }
    }.thenBy { set ->
        if (mode == "unilateral") {
            if (set.leftReps == null && set.rightReps == null) (set.reps ?: 0) * 2
            else (set.leftReps ?: 0) + (set.rightReps ?: 0)
        } else set.reps ?: 0
    })
}

internal fun workoutDuration(seconds: Long): String {
    val safe = seconds.coerceAtLeast(0)
    return if (safe >= 3600) "%d:%02d:%02d".format(Locale.ROOT, safe / 3600, safe / 60 % 60, safe % 60)
        else "%d:%02d".format(Locale.ROOT, safe / 60, safe % 60)
}

internal fun WorkoutSet.compactMeasurement(mode: String): String {
    if (mode == "seconds") return seconds?.let { "$it s" } ?: "—"
    val repetitions = if (mode == "unilateral") {
        listOfNotNull(leftReps?.let { "L$it" }, rightReps?.let { "R$it" }).joinToString("/")
            .ifEmpty { reps?.let { "$it/side" }.orEmpty() }
    } else reps?.toString().orEmpty()
    val load = weight?.let {
        val value = it.toBigDecimalOrNull()?.stripTrailingZeros()?.toPlainString() ?: it
        when (mode) {
            "added" -> "+$value $unit"
            "assisted" -> "$value $unit assist"
            "per hand" -> "$value $unit/hand"
            else -> "$value $unit"
        }
    }
    return when {
        load != null && repetitions.isNotEmpty() -> "$load × $repetitions"
        load != null -> load
        reps != null && mode != "unilateral" -> "${reps} reps"
        repetitions.isNotEmpty() -> repetitions
        else -> "—"
    }
}

internal data class PreviousSetMatches(val recorded: List<WorkoutSet?>, val next: WorkoutSet?)

internal fun WorkoutExercise.matchPreviousSets(previous: WorkoutExercise?): PreviousSetMatches {
    val past = previous?.sets.orEmpty().filter(WorkoutSet::isCompletedWork)
    var ordinal = 0
    val matches = sets.map { set -> if (set.isCompletedWork) past.getOrNull(ordinal++) else null }
    return PreviousSetMatches(matches, past.getOrNull(ordinal))
}

internal fun WorkoutSet.copyForNewSet() = copy(id = "", kind = "working", notes = "", done = true, completed = null)

internal fun workoutChartChange(value: Double, previous: Double?, unit: (Double) -> String): String? {
    if (previous == null) return null
    val difference = value - previous
    val amount = BigDecimal.valueOf(abs(difference)).setScale(3, RoundingMode.HALF_UP).stripTrailingZeros()
    if (amount.signum() == 0) return "No change"
    return "${if (difference > 0) "+" else "−"}${amount.toPlainString()} ${unit(amount.toDouble())} vs previous"
}
