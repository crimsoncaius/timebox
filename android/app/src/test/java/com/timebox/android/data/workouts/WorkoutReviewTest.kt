package com.timebox.android.data.workouts

import com.timebox.android.ui.workouts.*
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.*
import org.junit.Assert.*
import org.junit.Test

/** Another client changes a workout while this one confirms, edits or reviews it. */
class WorkoutReviewTest {
    private val service = WorkoutService()
    private val store = WorkoutStore(service::read, service::post, JournalStorage(), now = { firstDay })
    private val first = WorkoutSet("first", "55", reps = 8, completed = "2026-12-10T09:00:00Z")
    private val newer = WorkoutSet("second", "55", reps = 6, notes = "Newer set", completed = "2026-12-10T09:30:00Z")
    private val newerLine = "2. New · 55 kg × 6 reps · working · Completed · Notes: Newer set"
    private val remove = buildJsonObject { put("workout", "push"); put("exercise", "bench") }

    private fun practice(vararg sets: WorkoutSet, notes: String = "", end: String = "2026-12-10T10:00:00Z") = Workout(
        "push", "Bench practice", notes, status = "finished", start = "2026-12-10T09:00:00Z", end = end, activity = 42,
        intervals = listOf(WorkoutInterval(42, "2026-12-10T09:00:00Z", end)),
        exercises = listOf(WorkoutExercise("bench", sets = sets.toList())),
    )

    private fun saveElsewhere(workout: Workout, bumpsRevision: Boolean = true) {
        service.snapshot = service.snapshot.copy(workouts = mapOf(workout.id to workout),
            revision = service.snapshot.revision + if (bumpsRevision) 1 else 0)
    }

    private suspend fun load(workout: Workout): WorkoutSnapshot {
        saveElsewhere(workout)
        store.refresh()
        return store.state.value.snapshot!!
    }

    private fun held(): WorkoutReview {
        assertNotNull(store.state.value.issue)
        return store.state.value.review!!
    }

    private val savedSets get() = service.snapshot.workouts["push"]?.exercises?.singleOrNull()?.sets

    private fun discard(deleteTime: Boolean) = buildJsonObject { put("workout", "push"); put("delete_time", deleteTime) }

    @Test fun deletionKeepsWorkThatArrivedWhileItsConfirmationWasOpen() = runTest {
        for ((action, fields) in listOf("remove" to remove, "discard" to discard(false))) {
            val confirmed = load(practice(first))
            load(practice(first.copy(notes = "Use lighter weights next time"), newer))
            store.enqueue(action, fields, seen = confirmed)
            store.refresh()

            assertTrue(action, service.requests.isEmpty())
            assertEquals(action, 2, savedSets?.size)
            assertEquals(listOf("1. Changed · 55 kg × 8 reps · working · Completed · Notes: Use lighter weights next time", newerLine),
                held().contents.last().lines)
            store.resolve(held(), retry = false)
            assertEquals(action, 0, store.state.value.pending)
            assertEquals(action, 2, savedSets?.size)
        }
    }

    @Test fun deletionAppliesDirectlyAfterAnUnrelatedChange() = runTest {
        for ((action, fields) in listOf("remove" to remove, "discard" to discard(false))) {
            val confirmed = load(practice(first))
            service.snapshot = service.snapshot.copy(revision = service.snapshot.revision + 1,
                settings = service.snapshot.settings.copy(increment = service.snapshot.settings.increment + 1))
            store.refresh()
            store.enqueue(action, fields, seen = confirmed)
            store.refresh()
            assertNull(action, store.state.value.issue)
            assertEquals(action, 0, store.state.value.pending)
            assertNull(action, savedSets)
        }
    }

    @Test fun offlineDiscardReviewNamesTheDateTimeChoiceAndNewerWork() = runTest {
        for (deletesTime in listOf(true, false)) {
            load(practice(first))
            service.online = false
            store.enqueue("discard", discard(deletesTime))
            store.refresh()
            saveElsewhere(practice(first, newer, notes = "Shoulder felt fine"))
            service.online = true
            store.refresh()

            val review = held()
            assertTrue(review.effect.contains(if (deletesTime) "permanently delete its recorded time" else "recorded time will stay in Day"))
            assertEquals("Bench practice · 10 Dec 2026, 09:00", review.target)
            assertEquals(listOf("Finished", "Recorded time: 1:00:00", "10 Dec 2026, 09:00 – 10 Dec 2026, 10:00",
                "Changed · Notes: Shoulder felt fine"), review.contents.first().lines)
            assertEquals(newerLine, review.contents.last().lines.last())

            store.resolve(review, retry = true)
            assertEquals(0, store.state.value.pending)
            assertEquals(deletesTime, service.requests.last().flag("delete_time"))
            assertNull(service.snapshot.workouts["push"])
        }
    }

    @Test fun discardIsHeldWhenOnlyItsRecordedTimeChanged() = runTest {
        load(practice(first))
        // Day edits do not advance the Workouts revision, so the server would accept this discard.
        saveElsewhere(practice(first, end = "2026-12-10T12:00:00Z"), bumpsRevision = false)
        store.enqueue("discard", discard(true))
        store.refresh()
        assertTrue(service.requests.isEmpty())
        assertTrue("Changed · Recorded time: 3:00:00" in held().contents.first().lines)
    }

    @Test fun discardAcceptsTheServersFormatForTimesRecordedOffline() = runTest {
        load(practice(first))
        val start = "2026-12-10T09:00:00.123456"
        val local = practice(first).copy(intervals = listOf(WorkoutInterval(-1, start + "789Z")))
        val server = local.copy(intervals = listOf(WorkoutInterval(42, "$start+00:00")))
        fun scope(workout: Workout) = service.snapshot.copy(workouts = mapOf("push" to workout))
            .conflictScope(JsonObject(discard(false) + ("action" to JsonPrimitive("discard"))))
        assertEquals(scope(local), scope(server))
    }

    @Test fun setConflictComparesEveryFieldAndKeepsTheVersionTheEditorLoaded() = runTest {
        load(practice(first))
        load(practice(first.copy(done = false, completed = null, kind = "drop", notes = "Use lighter weights next time")))
        // The editor opened before that sync, so it still holds the first version.
        store.enqueue("edit", JsonObject(remove + buildJsonObject {
            put("set_id", first.id)
            put("sets", JsonArray(listOf(first.copy(notes = "Long pause between reps").payload())))
            put("expected_set", workoutJson.encodeToJsonElement(WorkoutSet.serializer(), first))
        }))
        store.refresh()

        assertTrue(service.requests.isEmpty())
        assertEquals(listOf(
            WorkoutReviewRow("Set", "55 kg × 8 reps", "55 kg × 8 reps"),
            WorkoutReviewRow("Set type", "drop", "working"),
            WorkoutReviewRow("Completed", "No", "Yes"),
            WorkoutReviewRow("Set notes", "Use lighter weights next time", "Long pause between reps"),
        ), held().rows)
        assertEquals("Retry will overwrite: Set type, Completed, Set notes.", held().overwritten)
        store.resolve(held(), retry = false)
        assertEquals("Use lighter weights next time", savedSets?.single()?.notes)
    }

    @Test fun retryAppliesOnlyToTheReviewedVersion() = runTest {
        val confirmed = load(practice(first))
        val edited = first.copy(notes = "First note")
        load(practice(edited))
        store.enqueue("remove", remove, seen = confirmed)
        store.refresh()
        val review = held()
        assertFalse(review.outdatedBy(held().seen))

        // The newer set syncs behind the open review.
        load(practice(edited, newer))
        assertTrue(review.outdatedBy(held().seen))
        store.resolve(review, retry = true)
        assertTrue(service.requests.isEmpty())
        val second = held()
        assertEquals(newerLine, second.contents.single().lines.last())

        // This set is saved but has not reached the phone when Retry is tapped.
        saveElsewhere(practice(edited, newer, newer.copy(id = "third")))
        store.resolve(second, retry = true)
        assertEquals(3, savedSets?.size)
        store.resolve(held(), retry = true)
        assertEquals(0, store.state.value.pending)
        assertNull(savedSets)
    }

    @Test fun aNotesEditorHoldsTheVersionItLoaded() = runTest {
        val loaded = load(practice(first, notes = "Original"))
        load(practice(first, notes = "Written elsewhere"))
        store.enqueue("update", buildJsonObject { put("workout", "push"); put("notes", "Written here") }, seen = loaded)
        store.refresh()
        assertTrue(service.requests.isEmpty())
        assertEquals(listOf(WorkoutReviewRow("Workout notes", "Written elsewhere", "Written here")), held().rows)
    }

    @Test fun aDisabledPluginDoesNotReportTheSetAsRemoved() {
        val review = WorkoutReview(JsonObject(remove + buildJsonObject {
            put("action", "edit"); put("set_id", first.id); put("sets", JsonArray(listOf(first.payload())))
        }), WorkoutSnapshot(1))
        assertTrue(review.rows.isEmpty())
        assertFalse(review.canRetry)
        assertEquals("Enable Workouts to see the latest saved version.", review.notice)
        assertTrue(review.outdatedBy(initial))
    }
}
