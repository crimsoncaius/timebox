package com.timebox.android.data.workouts

import com.timebox.android.data.ActivityStorage
import com.timebox.android.ui.workouts.compareMetrics
import com.timebox.android.ui.workouts.weeklyFrequency
import java.io.IOException
import java.time.Instant
import java.util.UUID
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.*
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.Assert.*
import org.junit.Test
import retrofit2.HttpException
import retrofit2.Response

internal val firstDay = Instant.parse("2026-12-10T10:00:00Z")
private val bench = ExerciseDefinition("Barbell bench press", "Barbell", "Chest", "total")
private val press = ExerciseDefinition("Dumbbell shoulder press", "Dumbbell", "Shoulders", "per hand")
internal val initial = WorkoutSnapshot(2, enabled = true, settings = WorkoutSettings(listOf(12)),
    library = mapOf("bench" to bench, "press" to press))

internal class JournalStorage : ActivityStorage {
    var saved: String? = null
    override fun load() = saved
    override fun save(value: String) { saved = value }
}

internal class WorkoutService {
    var snapshot = initial
    var online = true
    var loseNextReply = false
    var offsetCompletions = false
    var requests = mutableListOf<JsonObject>()
    val receipts = mutableMapOf<String, JsonObject>()
    fun read(): JsonObject {
        if (!online) throw IOException("Offline")
        return encode(snapshot)
    }
    fun post(body: JsonObject): JsonObject {
        if (!online) throw IOException("Offline")
        val id = checkNotNull(body.text("operation_id"))
        requests.add(body)
        if (id in receipts) {
            assertEquals(receipts[id], body)
            return encode(snapshot)
        }
        if (body.number("revision") != snapshot.revision) conflict()
        val expected = body["expected_set"]
        if (expected != null && workoutJson.decodeFromJsonElement(WorkoutSet.serializer(), expected) != snapshot.previousSet(body)) conflict()
        snapshot = snapshot.project(body).copy(revision = snapshot.revision + 1)
        if (offsetCompletions) {
            snapshot = snapshot.copy(workouts = snapshot.workouts.mapValues { (_, workout) ->
                workout.copy(exercises = workout.exercises.map { exercise ->
                    exercise.copy(sets = exercise.sets.map { set ->
                        set.copy(completed = set.completed?.replace("Z", "+00:00"))
                    })
                })
            })
        }
        snapshot.active?.let {
            val id = 100 + snapshot.revision
            if (it.activity == null) snapshot = snapshot.copy(current = id, workouts = snapshot.workouts + (it.id to it.copy(activity = id)))
        }
        receipts[id] = body
        if (loseNextReply) {
            loseNextReply = false
            throw IOException("Response lost")
        }
        return encode(snapshot)
    }
    private fun conflict(): Nothing =
        throw HttpException(Response.error<JsonObject>(409, """{"detail":"Workout changed"}""".toResponseBody()))

    private fun encode(snapshot: WorkoutSnapshot) = workoutJson.encodeToJsonElement(WorkoutSnapshot.serializer(), snapshot).jsonObject
}

class WorkoutStoreTest {
    @Test fun offlinePushSurvivesRestartAndPreservesFirstCompletionTimes() = runTest {
        val service = WorkoutService()
        val storage = JournalStorage()
        var time = firstDay
        fun open() = WorkoutStore(service::read, service::post, storage, now = { time })
        val store = open()
        store.refresh()
        service.online = false

        val workout = store.enqueue("start", buildJsonObject { put("name", "Push"); put("expected_current", JsonNull) })!!
        store.enqueue("add", buildJsonObject { put("workout", workout); putJsonArray("exercises") { add("bench"); add("press") } })
        time = firstDay.plusSeconds(120)
        store.enqueue("log", sets(workout, "bench", "70", 10, 9, 8))
        store.enqueue("log", sets(workout, "press", "20", 10, 9))
        time = firstDay.plusSeconds(600)
        store.enqueue("finish", buildJsonObject { put("workout", workout) })

        val reopened = open()
        assertTrue(reopened.hasPendingChanges())
        reopened.refresh()
        val offline = reopened.state.value
        assertEquals(5, offline.pending)
        assertTrue(offline.offline)
        assertEquals("finished", offline.snapshot!!.workouts.getValue(workout).status)
        assertEquals(600L, offline.snapshot.workouts.getValue(workout).elapsed(time))

        service.online = true
        reopened.refresh()
        assertFalse(reopened.hasPendingChanges())
        val original = service.snapshot.workouts.getValue(workout)
        assertEquals(listOf(10, 9, 8), original.exercises.first().sets.map { it.reps })
        assertEquals(firstDay.plusSeconds(120).toString(), original.exercises.first().sets.first().completed)
        assertEquals(760.0, original.exercises[1].metrics.volume!!, 0.001)

        time = firstDay.plusSeconds(3600 * 24)
        val repeated = reopened.enqueue("start", buildJsonObject {
            put("name", "Push"); put("repeat", workout); put("expected_current", JsonNull)
        })!!
        val projected = reopened.state.value.snapshot!!
        val next = projected.workouts.getValue(repeated)
        assertTrue(next.exercises.all { it.sets.isEmpty() })
        val previous = projected.previous(next, "bench")
        assertEquals(10, next.exercises.first().suggest(previous, "kg")?.reps)
        reopened.enqueue("log", sets(repeated, "bench", "70", 10, 10, 9))
        reopened.refresh()
        val current = service.snapshot.workouts.getValue(repeated).exercises.first().metrics
        assertTrue(compareMetrics(current, original.exercises.first().metrics, "kg").contains("+2 reps"))
        assertTrue(compareMetrics(current, original.exercises.first().metrics, "kg").contains("+140 kg volume"))

        val earlier = original.exercises.first().sets[1]
        service.post(buildJsonObject {
            put("operation_id", UUID.randomUUID().toString()); put("revision", service.snapshot.revision)
            put("action", "edit"); put("at", time.toString()); put("workout", workout); put("exercise", "bench")
            put("set_id", earlier.id); put("sets", JsonArray(listOf(earlier.copy(reps = 10).payload())))
        })
        reopened.refresh()
        val correction = reopened.state.value.snapshot!!.workouts.getValue(workout)
        assertEquals(listOf(10, 10, 8), correction.exercises.first().sets.map { it.reps })
        assertTrue(compareMetrics(current, correction.exercises.first().metrics, "kg").contains("+1 reps"))
        assertTrue(compareMetrics(current, correction.exercises.first().metrics, "kg").contains("+70 kg volume"))
    }

    @Test fun anAmbiguousReplyReplaysTheExactOperationAfterReopen() = runTest {
        val service = WorkoutService()
        val storage = JournalStorage()
        val first = WorkoutStore(service::read, service::post, storage, now = { firstDay })
        first.refresh()
        val id = first.enqueue("start", buildJsonObject { put("name", "Push"); put("expected_current", JsonNull) })!!
        service.loseNextReply = true
        first.refresh()
        assertEquals(1, first.state.value.pending)
        assertEquals(id, service.snapshot.active!!.id)

        val reopened = WorkoutStore(service::read, service::post, storage, now = { firstDay.plusSeconds(60) })
        reopened.refresh()
        assertEquals(0, reopened.state.value.pending)
        assertEquals(2, service.requests.size)
        assertEquals(service.requests[0], service.requests[1])
        assertEquals(listOf(id), service.snapshot.workouts.keys.toList())
    }

    @Test fun unrelatedConflictRebasesAndSameSetConflictKeepsLocalEditForReview() = runTest {
        val service = WorkoutService()
        val store = WorkoutStore(service::read, service::post, JournalStorage(), now = { firstDay })
        store.refresh()
        val id = store.enqueue("start", buildJsonObject { put("name", "Push"); put("expected_current", JsonNull) })!!
        store.enqueue("add", buildJsonObject { put("workout", id); put("exercise", "bench") })
        store.enqueue("log", sets(id, "bench", "70", 9))
        service.snapshot = service.snapshot.copy(revision = service.snapshot.revision + 1)
        store.refresh()
        assertEquals(0, store.state.value.pending)
        val earlier = service.snapshot.workouts.getValue(id).exercises.single().sets.single()
        val local = edit(id, earlier, 10)
        store.enqueue("edit", local)

        service.post(JsonObject(edit(id, earlier, 12) + buildJsonObject {
            put("operation_id", UUID.randomUUID().toString()); put("revision", service.snapshot.revision)
            put("action", "edit"); put("at", firstDay.toString())
        }))
        store.refresh()
        val review = store.state.value
        assertEquals(1, review.pending)
        assertNotNull(review.issue)
        val held = review.review!!
        assertEquals(12, held.seen.previousSet(held.command)?.reps)
        store.resolve(held, retry = true)
        assertEquals(0, store.state.value.pending)
        assertEquals(10, service.snapshot.workouts.getValue(id).exercises.single().sets.single().reps)
    }

    @Test fun offlineLogThenDiscardMergeOrRelinkAcceptsEquivalentCompletionOffsets() = runTest {
        for (action in listOf("discard", "merge", "relink")) {
            val service = WorkoutService().apply { offsetCompletions = true }
            val target = Workout("target", "Push", status = if (action == "relink") "detached" else "finished",
                start = firstDay.minusSeconds(600).toString(), exercises = listOf(WorkoutExercise("bench")))
            val other = Workout("other", "Strength", status = if (action == "merge") "active" else "finished",
                start = firstDay.toString(), activity = 22, intervals = listOf(WorkoutInterval(22, firstDay.toString())))
            service.snapshot = initial.copy(workouts = listOf(target, other).associateBy(Workout::id))
            val storage = JournalStorage()
            fun open() = WorkoutStore(service::read, service::post, storage, now = { firstDay })
            val store = open()
            store.refresh()
            service.online = false
            store.enqueue("log", sets(target.id, "bench", "70", 9))
            store.enqueue(action, buildJsonObject {
                put("workout", target.id)
                if (action == "merge") put("other", other.id)
                if (action == "relink") put("attach", 22)
            })
            val reopened = open()
            reopened.refresh()
            assertEquals(action, 2, reopened.state.value.pending)

            service.online = true
            reopened.refresh()
            assertNull(action, reopened.state.value.issue)
            assertEquals(action, 0, reopened.state.value.pending)
            if (action == "discard") {
                assertNull(service.snapshot.workouts[target.id])
            } else {
                assertNull(service.snapshot.workouts[other.id])
                assertEquals(9, service.snapshot.workouts[target.id]?.exercises?.single()?.sets?.single()?.reps)
            }
        }
    }

    @Test fun discardAfterAnExternalCompletionChangeRemainsPendingForReview() = runTest {
        val service = WorkoutService()
        val set = WorkoutSet(id = UUID.randomUUID().toString(), weight = "70", reps = 9, completed = firstDay.toString())
        val target = Workout("target", "Push", status = "finished", start = firstDay.minusSeconds(60).toString(),
            exercises = listOf(WorkoutExercise("bench", sets = listOf(set))))
        service.snapshot = initial.copy(workouts = mapOf(target.id to target))
        val store = WorkoutStore(service::read, service::post, JournalStorage(), now = { firstDay })
        store.refresh()
        store.enqueue("discard", buildJsonObject { put("workout", target.id) })

        val externallyChanged = target.copy(exercises = listOf(WorkoutExercise("bench",
            sets = listOf(set.copy(completed = firstDay.plusSeconds(1).toString())))))
        service.snapshot = service.snapshot.copy(revision = service.snapshot.revision + 1, workouts = mapOf(target.id to externallyChanged))
        store.refresh()

        assertEquals(1, store.state.value.pending)
        assertNotNull(store.state.value.issue)
        assertEquals(externallyChanged, service.snapshot.workouts[target.id])
    }

    @Test fun autoRestRetainsOriginalDeadlineAcrossRestartAndCanBeAdjustedOrSkipped() = runTest {
        val service = WorkoutService()
        service.snapshot = initial.copy(settings = initial.settings.copy(autoRest = true, restOverrides = mapOf("bench" to 75)))
        val storage = JournalStorage()
        var time = firstDay
        fun open() = WorkoutStore(service::read, service::post, storage, now = { time })
        val first = open()
        first.refresh()
        val workout = first.enqueue("start", buildJsonObject { put("name", "Push"); put("expected_current", JsonNull) })!!
        first.enqueue("add", buildJsonObject { put("workout", workout); put("exercise", "bench") })
        first.enqueue("log", sets(workout, "bench", "70", 10), autoRest = "bench")
        assertEquals(firstDay.plusSeconds(75).epochSecond, first.state.value.rest?.deadline)

        service.online = false
        time = firstDay.plusSeconds(10)
        val reopened = open()
        reopened.refresh()
        assertEquals(firstDay.plusSeconds(75).epochSecond, reopened.state.value.rest?.deadline)
        reopened.rest("bench", 15)
        assertEquals(firstDay.plusSeconds(90).epochSecond, reopened.state.value.rest?.deadline)
        reopened.clearRest()
        assertNull(reopened.state.value.rest)
        assertEquals(3, reopened.state.value.pending)
    }

    @Test fun enablingCanUnblockAQueueWithoutDiscardingItsDraft() = runTest {
        val service = WorkoutService()
        service.snapshot = initial.copy(enabled = false, workouts = emptyMap(), library = emptyMap())
        val storage = JournalStorage()
        val legacy = JournalStorage()
        legacy.save(buildJsonObject {
            put("operation_id", UUID.randomUUID().toString()); put("revision", 1); put("action", "update"); put("workout", "previous"); put("notes", "Keep these notes")
        }.toString())
        val store = WorkoutStore(service::read, service::post, storage, legacy, now = { firstDay })
        store.refresh()
        assertNotNull(store.state.value.issue)
        assertEquals(1, store.state.value.pending)
        store.enqueue("configure", buildJsonObject { putJsonObject("settings") { put("enabled", true) } })
        store.refresh()
        assertTrue(store.state.value.snapshot!!.enabled)
        assertEquals(1, store.state.value.pending)
        assertEquals("update", store.state.value.review?.action)
        assertNotNull(store.state.value.issue)
    }

    @Test fun overviewCountsCompletedSetsIncludingWarmupsAcrossAllExercises() {
        val workout = Workout("id", "Push", status = "finished", start = firstDay.toString(), exercises = listOf(
            WorkoutExercise("bench", sets = listOf(WorkoutSet(kind = "warm-up", reps = 6), WorkoutSet(reps = 8))),
            WorkoutExercise("press", sets = listOf(WorkoutSet(reps = 8), WorkoutSet(reps = 8, done = false))),
        ))
        assertEquals(3, workout.completedSets)
        assertEquals(0, workout.copy(exercises = emptyList()).completedSets)
    }

    @Test fun frequencyUsesMondayWeeksInTheReportingZone() {
        val snapshot = initial.copy(timezone = "Asia/Singapore")
        val sunday = Workout("sun", "Push", status = "finished", start = "2026-12-13T23:00:00+08:00")
        val monday = Workout("mon", "Push", status = "finished", start = "2026-12-14T00:00:00+08:00")
        val wednesday = Workout("wed", "Push", status = "finished", start = "2026-12-16T16:00:00Z")

        val weeks = snapshot.weeklyFrequency(listOf(monday, sunday, wednesday))

        assertEquals(listOf("2026-12-14", "2026-12-07"), weeks.map { it.start.toString() })
        assertEquals(listOf(2, 1), weeks.map { it.count })
        assertEquals(listOf("wed", "sun"), weeks.map { it.latest.id })
    }

    @Test fun recordsRetainOriginalUnitsAndCountSidesInReportingUnit() {
        val recorded = listOf(
            WorkoutSet(weight = "100", unit = "lb", leftReps = 8, rightReps = 7),
            WorkoutSet(weight = "30", unit = "kg", reps = 6),
            WorkoutSet(weight = "60", unit = "kg", reps = 8, kind = "warm-up"),
            WorkoutSet(weight = "60", unit = "kg", reps = 8, done = false),
        )
        val measured = recorded.measure("unilateral", "kg")
        assertEquals("lb", recorded.first().unit)
        assertEquals(2, measured.count)
        assertEquals(27, measured.reps)
        assertEquals(1040.389, measured.volume!!, 0.001)
        assertEquals(8, measured.best["45.359"])
        assertNull(recorded.take(1).measure("assisted", "kg").volume)
    }

    private fun sets(id: String, exercise: String, weight: String, vararg reps: Int) = buildJsonObject {
        put("workout", id); put("exercise", exercise)
        put("sets", JsonArray(reps.map { WorkoutSet(id = UUID.randomUUID().toString(), weight = weight, reps = it).payload() }))
    }

    private fun edit(id: String, previous: WorkoutSet, reps: Int) = buildJsonObject {
        put("workout", id); put("exercise", "bench"); put("set_id", previous.id)
        put("sets", JsonArray(listOf(previous.copy(reps = reps).payload())))
        put("expected_set", workoutJson.encodeToJsonElement(WorkoutSet.serializer(), previous))
    }
}
