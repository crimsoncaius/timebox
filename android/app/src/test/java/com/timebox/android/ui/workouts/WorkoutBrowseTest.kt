package com.timebox.android.ui.workouts

import com.timebox.android.data.workouts.ExerciseDefinition
import com.timebox.android.data.workouts.Workout
import com.timebox.android.data.workouts.WorkoutExercise
import com.timebox.android.data.workouts.WorkoutMetrics
import com.timebox.android.data.workouts.WorkoutSet
import com.timebox.android.data.workouts.WorkoutSnapshot
import java.time.YearMonth
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class WorkoutBrowseTest {
    @Test fun exerciseUseAndHistoryCountOnlyClosedSessionsWithRecordedMetrics() {
        val bench = WorkoutExercise("bench", sets = listOf(WorkoutSet(weight = "70", reps = 10)),
            metrics = WorkoutMetrics(count = 1, reps = 10))
        val press = WorkoutExercise("press", metrics = WorkoutMetrics(count = 3, reps = 29))
        val warmUp = WorkoutExercise("bench", sets = listOf(WorkoutSet(weight = "20", reps = 10, kind = "warm-up")))
        val firstBench = session("first", 1, bench)
        val secondBench = session("second", 2, bench)
        val latestPress = session("press", 3, press, status = "detached")
        val warmUpOnly = session("warm-up", 4, warmUp)
        val active = session("active", 5, bench, press, status = "active")
        val snapshot = WorkoutSnapshot(1, library = mapOf(
            "bench" to ExerciseDefinition("Barbell bench press", "Barbell", "Chest", "total", aliases = listOf("Flat bench")),
            "press" to ExerciseDefinition("Shoulder press", "Dumbbell", "Shoulders", "per hand"),
        ), workouts = listOf(active, firstBench, latestPress, warmUpOnly, secondBench).associateBy(Workout::id))

        val recent = snapshot.searchExercises(ExerciseFilters(order = ExerciseOrder.Recent))
        assertEquals(listOf("press", "bench"), recent.map { it.id })
        assertEquals(listOf("press", "second"), recent.map { it.latest?.id })

        val frequent = snapshot.searchExercises(ExerciseFilters(order = ExerciseOrder.Frequent))
        assertEquals(listOf("bench", "press"), frequent.map { it.id })
        assertEquals(listOf(2, 1), frequent.map { it.uses })
        assertEquals(listOf("bench"), snapshot.searchExercises(ExerciseFilters(query = "flat bench", equipment = "Barbell")).map { it.id })
        assertTrue(snapshot.searchExercises(ExerciseFilters(query = "flat bench", muscle = "Shoulders")).isEmpty())

        assertEquals(listOf("second", "first"), snapshot.exerciseHistory("bench").map { it.first.id })
        assertEquals("70", snapshot.exerciseHistory("bench").first().second.sets.single().weight)
        assertFalse(warmUpOnly.canRepeat)
        assertFalse(active.canRepeat)
        assertTrue(firstBench.canRepeat)
    }

    @Test fun calendarOnlyShowsTheWeeksNeededByItsMonth() {
        assertEquals(listOf("2027-02-01", "2027-02-08", "2027-02-15", "2027-02-22"),
            workoutMonthWeeks(YearMonth.of(2027, 2)).map { it.toString() })
        assertEquals(listOf("2027-04-26", "2027-05-03", "2027-05-10", "2027-05-17", "2027-05-24", "2027-05-31"),
            workoutMonthWeeks(YearMonth.of(2027, 5)).map { it.toString() })
    }

    @Test fun exerciseModesExposeOnlyMeaningfulMeasures() {
        val cases = mapOf(
            "seconds" to listOf("Duration", "Sets", "Frequency"),
            "bodyweight" to listOf("Reps", "Sets", "Frequency"),
            "assisted" to listOf("Reps at weight", "Reps", "Sets", "Frequency"),
            "added" to listOf("Max load", "Reps at weight", "Reps", "Sets", "Frequency"),
        )
        cases.forEach { (mode, labels) -> assertEquals(labels, ExerciseChart.forMode(mode).map { it.label }) }
        for (mode in listOf("total", "per hand", "unilateral")) {
            assertEquals("Max load", ExerciseChart.forMode(mode).first().label)
        }
    }

    private fun session(id: String, day: Int, vararg exercises: WorkoutExercise, status: String = "finished") =
        Workout(id, "Workout", status = status, start = "2026-12-0${day}T10:00:00Z", exercises = exercises.toList())
}
