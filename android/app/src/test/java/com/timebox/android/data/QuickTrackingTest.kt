package com.timebox.android.data

import android.os.SystemClock
import com.timebox.android.data.remote.*
import com.timebox.android.quicktracking.VoiceAssistantRequest
import com.timebox.android.quicktracking.needsQuickConfirmation
import com.timebox.android.quicktracking.quickTrackingTime
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.jsonObject
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.Assert.*
import org.junit.Test
import java.time.Instant
import java.util.UUID

class QuickTrackingTest {
    @Test fun trackingPreferencesAreIndependentUnlessConfirmationIsRequired() {
        val defaults = AppSettings("", "", null)
        assertTrue(defaults.allowAmbientTracking)
        assertFalse(defaults.allowInternalTracking)
        val reversed = defaults.copy(ambientReviewLater = false, internalReviewLater = true)
        assertFalse(reversed.allowAmbientTracking)
        assertTrue(reversed.allowInternalTracking)
        val locked = defaults.copy(internalReviewLater = true, alwaysConfirmChanges = true)
        assertFalse(locked.allowAmbientTracking)
        assertFalse(locked.allowInternalTracking)
    }

    private val now = Instant.parse("2026-10-24T10:00:00Z")
    private val type = TaskTypeDto(1, "Work")
    private val row = ActualBlockDto(1, 1, type, startAt = "2026-10-24T09:00:00Z", createdAt = "2026-10-24T09:00:00Z", updatedAt = "2026-10-24T09:00:00Z")
    private val snapshot = ActivitySnapshotDto(cursor = 0, serverAt = now.toString(), reportingTimezone = "UTC", current = row, records = listOf(row), taskTypes = listOf(type), offlineReady = true)
    private fun result(action: String = "track", at: String = "2026-10-24T09:30:00Z", timing: String = "extract") = QuickInterpretation(UUID.randomUUID().toString(), "working", "tile", action, if (action == "stop") null else 1, at, now.toString(), "UTC", timing, "No change")

    @Test fun firstQuickCommandUsesServerTimeAndExcludesSyncDelay() = runTest {
        var elapsed = 0L
        var reads = 0
        var durable: String? = null
        val transport = object : ActivityTransport {
            override suspend fun read(): ActivitySnapshotDto {
                if (reads++ == 0) throw java.io.IOException("Offline")
                elapsed += 2_000_000_000L
                return snapshot
            }
            override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto = error("Unexpected write")
        }
        val storage = object : ActivityStorage { override fun load() = durable; override fun save(value: String) { durable = value } }
        val repository = ActivityRepository(transport, storage, { now.plusSeconds(30).toEpochMilli() }, { elapsed })
        val failure = runCatching { repository.freshQuickReference() }.exceptionOrNull()
        assertEquals("Connect to sync the time, then send the command again.", failure?.message)
        assertEquals(now.minusSeconds(2), repository.freshQuickReference())
        elapsed += 1_000_000_000L
        assertEquals(now.plusSeconds(1), repository.freshQuickReference())
        assertEquals(2, reads)
    }

    @Test fun continuationAndExplicitCorrectionHaveDifferentSemantics() {
        assertNull(quickTrackingKind(result(timing = "now"), snapshot, now))
        assertEquals(ActivityKind.Edit, quickTrackingKind(result(), snapshot, now))
        val earlier = result(at = "2026-10-24T08:30:00Z")
        assertEquals(ActivityKind.Edit, quickTrackingKind(earlier, snapshot, now))
        val prior = row.copy(id = 2, startAt = "2026-10-24T08:00:00Z", endAt = row.startAt)
        assertEquals(ActivityKind.Switch, quickTrackingKind(earlier, snapshot.copy(records = listOf(prior, row)), now))
        assertEquals(ActivityKind.Stop, quickTrackingKind(result("stop", "2026-10-24T08:30:00Z"), snapshot, now))
        assertTrue(runCatching { quickTrackingKind(result(at = "2026-10-23T23:59:00Z"), snapshot, now) }.isFailure)
        assertTrue(runCatching { quickTrackingKind(result(at = "2026-10-24T10:01:00Z"), snapshot, now) }.isFailure)
    }

    @Test fun onlyLiveReversibleTrackingChangesCanSkipConfirmation() {
        val live = result(at = now.toString(), timing = "now")
        assertFalse(needsQuickConfirmation(live, snapshot, ActivityKind.Switch, alwaysConfirm = false))
        assertTrue(needsQuickConfirmation(live, snapshot, ActivityKind.Switch, alwaysConfirm = true))
        assertTrue(needsQuickConfirmation(live.copy(taskId = 35), snapshot, ActivityKind.Switch, alwaysConfirm = false))
        assertTrue(needsQuickConfirmation(result(), snapshot, ActivityKind.Switch, alwaysConfirm = false))
        assertTrue(needsQuickConfirmation(live, snapshot, ActivityKind.Edit, alwaysConfirm = false))
        assertFalse(needsQuickConfirmation(live, snapshot, null, alwaysConfirm = true))
        val later = row.copy(endAt = now.plusSeconds(60).toString())
        val history = snapshot.copy(current = null, records = listOf(later))
        assertTrue(needsQuickConfirmation(live, history, ActivityKind.Start, alwaysConfirm = false))
    }

    @Test fun handoffUsesItsOwnStableIdentityWhileExplicitRequestsAreNew() {
        val quickId = UUID.randomUUID().toString()
        val handoff = VoiceAssistantRequest.handoff("What is on my plan?", "test", quickId)
        assertEquals(quickId, handoff.quickRequestId)
        assertFalse(handoff.directInternal)
        assertNotEquals(quickId, handoff.handoffRunId)
        assertEquals(handoff, VoiceAssistantRequest.handoff(handoff.text, handoff.endpoint, quickId))
        val direct = VoiceAssistantRequest(handoff.text, handoff.endpoint)
        assertTrue(direct.directInternal)
        assertNull(direct.quickRequestId)
        assertNotEquals(direct.handoffRunId, VoiceAssistantRequest(direct.text, direct.endpoint).handoffRunId)
    }

    @Test fun explicitNameLinkAndEarlierRangeReachTheJournalReducer() {
        val named = result().copy(blockName = "First pass", taskId = 7)
        assertEquals(ActivityKind.Switch, quickTrackingKind(named, snapshot, now))
        val linked = snapshot.current!!.copy(name = "First pass", taskId = 7)
        assertEquals(ActivityKind.Edit, quickTrackingKind(named, snapshot.copy(current = linked), now))
        val earlier = named.copy(effectiveAt = "2026-10-23T07:00:00Z", effectiveEnd = "2026-10-23T08:00:00Z")
        assertEquals(ActivityKind.Add, quickTrackingKind(earlier, snapshot, now))
        assertTrue(runCatching { quickTrackingKind(earlier.copy(effectiveEnd = now.toString()), snapshot, now) }.isFailure)
        val configured = earlier.copy(retryWindowSeconds = 3600)
        assertEquals(ActivityKind.Add, quickTrackingKind(configured, snapshot, now.plusSeconds(1800)))
        assertTrue(runCatching { quickTrackingKind(earlier, snapshot, now.plusSeconds(1800)) }.isFailure)
    }

    @Test fun retryPreviewUsesReportingDayAndClock() {
        val command = result(at = "2026-10-23T15:30:00Z").copy(timezone = "Asia/Singapore",
            effectiveEnd = "2026-10-23T16:30:00Z")
        assertEquals("23 Oct · 23:30–24 Oct · 00:30", quickTrackingTime(command))
        assertEquals("23 Oct · 23:30", quickTrackingTime(command.copy(effectiveEnd = null)))
    }

    @Test fun quickSwitchAfterDeepSleepUsesWakeTimeForBothBlocks() = runTest {
        val transport = object : ActivityTransport {
            override suspend fun read() = snapshot
            override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto = throw java.io.IOException("Offline")
        }
        val storage = object : ActivityStorage {
            override fun load(): String? = null
            override fun save(value: String) = Unit
        }
        val repository = ActivityRepository(transport, storage)
        val elapsed = SystemClock.simulatedElapsedNanos
        try {
            elapsed.set(60_000_000_000L)
            repository.refresh()
            // Only the sleep-inclusive clock advances while the phone is asleep.
            elapsed.set(14 * 60_000_000_000L)
            val reference = repository.freshQuickReference().toString()
            val expected = now.plusSeconds(13 * 60L).toString()
            assertEquals(expected, reference)
            val command = result(at = reference, timing = "now").copy(receivedAt = reference, blockName = "Timebox")
            repository.applyQuick(command, repository.quickFingerprint())
            val saved = repository.state.value.snapshot!!
            assertEquals(expected, saved.records.single { it.id == row.id }.endAt)
            assertEquals(expected, saved.current!!.startAt)
        } finally {
            elapsed.remove()
        }
    }

    @Test fun offlineSaveAndReceiptSurviveRestartWithoutRepeatingOperation() = runTest {
        var durable: String? = null
        var online = true
        val transport = object : ActivityTransport {
            override suspend fun read(): ActivitySnapshotDto { if (!online) throw java.io.IOException("Offline"); return snapshot }
            override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto = throw java.io.IOException("Offline")
        }
        val storage = object : ActivityStorage { override fun load() = durable; override fun save(value: String) { durable = value } }
        val repository = ActivityRepository(transport, storage, { now.toEpochMilli() }, { 0L })
        repository.refresh(); online = false
        val command = result()
        repository.applyQuick(command, repository.quickFingerprint())
        assertTrue(repository.state.value.pending)
        assertEquals(command.effectiveAt, repository.state.value.snapshot!!.current!!.startAt)
        val restored = ActivityRepository(transport, storage, { now.toEpochMilli() }, { 0L })
        assertTrue(restored.hasQuickOperation(command.requestId))
        assertEquals(1, restored.state.value.quickReviews.size)
        restored.applyQuick(command, "stale fingerprint")
        assertEquals(1, restored.state.value.quickReviews.size)
        assertTrue(runCatching { restored.applyQuick(result(), "stale fingerprint") }.isFailure)
    }

    @Test fun delayedQuickConflictKeepsTheOtherDevicesRecordingAcrossRestart() = runTest {
        for (stop in listOf(false, true)) for (laterStop in listOf(false, true)) {
            var durable: String? = null
            val storage = object : ActivityStorage {
                override fun load() = durable
                override fun save(value: String) { durable = value }
            }
            val boundary = now.plusSeconds(2).toString()
            val later = if (laterStop) null else row.copy(id = 2, startAt = boundary, name = "Later")
            val records = listOfNotNull(row.copy(endAt = boundary), later)
            val transport = object : ActivityTransport {
                override suspend fun read() = snapshot
                override suspend fun execute(command: ActivityCommandDto) = snapshot.copy(
                    cursor = 2, records = records, current = later,
                    acknowledgement = ActivityAcknowledgementDto(command.operationId, ActivityOutcome.Conflict))
            }
            fun open() = ActivityRepository(transport, storage, { now.toEpochMilli() }, { 0L })
            val repo = open()
            repo.refresh()
            val quick = result(if (stop) "stop" else "track", now.toString(), "now")
                .copy(blockName = if (stop) null else "Early")
            assertTrue(runCatching { repo.applyQuick(quick, repo.quickFingerprint()) }.isFailure)
            assertFalse(repo.canUndoQuick(quick.requestId))
            val restored = open().state.value
            assertEquals(records, restored.snapshot!!.records)
            assertEquals(later, restored.snapshot!!.current)
            assertEquals(listOf(QuickLocalReview(quick, true)), restored.quickReviews)
            assertFalse(restored.pending)
        }
    }

    @Test fun earlierStartAndUndoPreserveOneRunningBlockOffline() = runTest {
        var durable: String? = null
        val transport = object : ActivityTransport {
            override suspend fun read() = snapshot
            override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto = throw java.io.IOException("Offline")
        }
        val storage = object : ActivityStorage { override fun load() = durable; override fun save(value: String) { durable = value } }
        val repository = ActivityRepository(transport, storage, { now.toEpochMilli() }, { 0L })
        repository.refresh()
        val command = result(at = "2026-10-24T08:30:00Z")
        repository.applyQuick(command, repository.quickFingerprint())
        val corrected = repository.state.value.snapshot!!.records.single()
        assertEquals(row.id, corrected.id)
        assertEquals(command.effectiveAt, corrected.startAt)
        assertTrue(repository.undoSwitch(command.requestId).isSuccess)
        assertEquals(listOf(row), repository.state.value.snapshot!!.records)
    }

    @Test fun aSavedTypeChangeIsFoundAfterItsReplyIsLostAndInvalidatesUndo() = runTest {
        var durable: String? = null
        val meals = TaskTypeDto(99, "Meals")
        var server = snapshot.copy(current = null, records = emptyList())
        val commands = mutableListOf<ActivityKind>()
        val transport = object : ActivityTransport {
            override suspend fun read() = server
            override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto {
                commands += command.kind
                val current = row.copy(id = 30, name = command.name, taskId = command.taskId, plannedBlockId = null, note = null,
                    startAt = checkNotNull(command.effective.at), endAt = null)
                server = server.copy(cursor = server.cursor + 1, current = current, records = listOf(current),
                    provenance = mapOf("30" to command.operationId))
                return server.copy(acknowledgement = ActivityAcknowledgementDto(command.operationId, ActivityOutcome.Applied))
            }
        }
        val storage = object : ActivityStorage { override fun load() = durable; override fun save(value: String) { durable = value } }
        val repository = ActivityRepository(transport, storage, { now.toEpochMilli() }, { 0L })
        repository.refresh()
        val command = result()
        repository.applyQuick(command, repository.quickFingerprint())
        repository.refresh()
        assertTrue(repository.canUndoQuick(command.requestId))
        assertFalse(repository.quickTypeSaved(command.requestId, meals.id))
        val changed = server.current!!.copy(taskTypeId = meals.id, taskType = meals)
        server = server.copy(cursor = server.cursor + 1, current = changed, records = listOf(changed))
        repository.refresh()
        assertTrue(repository.quickTypeSaved(command.requestId, meals.id))
        assertFalse(repository.quickTypeSaved("another request", meals.id))
        assertFalse(repository.canUndoQuick(command.requestId))
        assertTrue(repository.undoSwitch(command.requestId).isFailure)
        assertEquals(listOf(ActivityKind.Start), commands)
    }

    @Test fun undoAQuickHistoricalRangeLeavesCurrentActivityUnchanged() = runTest {
        var durable: String? = null
        val transport = object : ActivityTransport {
            override suspend fun read() = snapshot
            override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto = throw java.io.IOException("Offline")
        }
        val storage = object : ActivityStorage { override fun load() = durable; override fun save(value: String) { durable = value } }
        val repository = ActivityRepository(transport, storage, { now.toEpochMilli() }, { 0L })
        repository.refresh()
        val command = result(at = "2026-10-23T13:00:00Z").copy(
            effectiveEnd = "2026-10-23T14:00:00Z", blockName = "First pass", taskId = 7,
            task = LinkedTaskDto(7, "Draft release notes", "open"))
        repository.applyQuick(command, repository.quickFingerprint())
        assertEquals("First pass", repository.state.value.snapshot!!.records.first().name)
        assertEquals(7, repository.state.value.snapshot!!.records.first().taskId)
        assertEquals("Draft release notes", repository.state.value.snapshot!!.records.first().task?.title)
        assertEquals(row, repository.state.value.snapshot!!.current)
        assertTrue(repository.canUndoQuick(command.requestId))
        assertTrue(repository.undoSwitch(command.requestId).isSuccess)
        assertEquals(listOf(row), repository.state.value.snapshot!!.records)
        assertFalse(repository.canUndoQuick(command.requestId))
        assertTrue(repository.hasQuickOperation(command.requestId))
    }

    @Test fun rejectedHistoryKeepsOnlyTheIndependentStopPendingAcrossAccountRestarts() = runTest {
        for (undo in listOf(false, true)) for (http in listOf(false, true)) {
            val past = row.copy(id = 2, startAt = "2026-10-23T13:00:00Z", endAt = "2026-10-23T14:00:00Z")
            val end = Instant.parse("2026-10-24T09:45:00.123456Z")
            val sent = mutableListOf<ActivityCommandDto>()
            var server = if (undo) snapshot else snapshot.copy(records = listOf(past, row),
                checkIn = CheckInStateDto(generation = "active", rearm = 0))
            var online = true
            var durable: String? = null
            val storage = object : ActivityStorage {
                override fun load() = durable
                override fun save(value: String) { durable = value }
            }
            val transport = object : ActivityTransport {
                override suspend fun read() = server
                override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto {
                    if (!online) throw java.io.IOException("Offline")
                    if (command.kind == ActivityKind.Add) {
                        server = snapshot.copy(cursor = 1, records = listOf(past, row),
                            provenance = mapOf(past.id.toString() to command.operationId))
                    } else {
                        sent += command
                        if (command.kind != ActivityKind.Stop) {
                            if (http) throw retrofit2.HttpException(
                                retrofit2.Response.error<ActivitySnapshotDto>(422, "Rejected".toResponseBody()))
                            return server.copy(acknowledgement = ActivityAcknowledgementDto(command.operationId, ActivityOutcome.Conflict))
                        }
                        if (server.current != null) {
                            server = server.copy(cursor = server.cursor + 1, current = null,
                                records = server.records.dropLast(1) + row.copy(endAt = command.effective.at))
                            throw java.io.IOException("Lost Stop acknowledgement")
                        }
                    }
                    return server.copy(acknowledgement = ActivityAcknowledgementDto(command.operationId, ActivityOutcome.Applied))
                }
            }
            fun open() = ActivityRepository(transport, storage, { now.toEpochMilli() }, { 0L }, retainSnapshot = false)
            val repository = open()
            repository.refresh()
            if (undo) {
                val quick = result(at = past.startAt).copy(effectiveEnd = past.endAt)
                repository.applyQuick(quick, repository.quickFingerprint())
                online = false
                repository.undoSwitch(quick.requestId).getOrThrow()
                server = server.copy(cursor = 2, records = listOf(past.copy(name = "Renamed"), row))
            } else {
                online = false
                assertTrue(repository.correct(ActivityKind.Edit, past.id, note = "Review my note"))
                if (!http) assertTrue(repository.checkIn(CheckInEventDto("observe")))
            }
            assertTrue(repository.command(ActivityKind.Stop, effectiveAt = end, observedTargetId = row.id))
            val encoded = ApiFactory.json.parseToJsonElement(durable!!).jsonObject.getValue("outbox")
            val queued = ApiFactory.json.decodeFromString<List<ActivityCommandDto>>(encoded.toString())
            val failed = queued.first()
            val stop = queued.last()
            if (undo) {
                assertEquals(failed.operationId, stop.predecessorId)
                assertNull(stop.targetId)
            }
            online = true
            val retry = open()
            assertNull(retry.state.value.snapshot)
            retry.retry()
            val guarded = stop.copy(predecessorId = null, targetId = row.id, stopIfUnchanged = true)
            assertEquals(listOf(failed, guarded), sent)
            assertTrue(retry.state.value.pending)
            val restored = open()
            restored.retry()
            restored.refresh()
            assertEquals(listOf(failed, guarded, guarded), sent)
            assertFalse(restored.state.value.pending)
            assertNull(restored.state.value.snapshot!!.current)
            assertEquals(row.copy(endAt = end.toString()), restored.state.value.snapshot!!.records.last())
            assertEquals(queued.dropLast(1), ApiFactory.json.decodeFromString<List<ActivityCommandDto>>(
                open().state.value.rejectedRecovery!!))
        }
    }

    @Test fun rejectedHistoryCannotDetachAStopFromASwitchOrANewerStart() = runTest {
        val past = row.copy(id = 2, startAt = "2026-10-23T13:00:00Z", endAt = "2026-10-23T14:00:00Z")
        for (switched in listOf(true, false)) {
            var server = snapshot.copy(records = listOf(past, row))
            var offline = true
            val sent = mutableListOf<ActivityKind>()
            val transport = object : ActivityTransport {
                override suspend fun read() = server
                override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto {
                    if (offline) throw java.io.IOException("Offline")
                    sent += command.kind
                    return server.copy(acknowledgement = ActivityAcknowledgementDto(command.operationId, ActivityOutcome.Conflict))
                }
            }
            val storage = object : ActivityStorage {
                override fun load(): String? = null
                override fun save(value: String) = Unit
            }
            val repo = ActivityRepository(transport, storage, { now.toEpochMilli() }, { 0L })
            repo.refresh()
            assertTrue(repo.correct(ActivityKind.Edit, past.id, note = "Review my note"))
            if (switched) assertTrue(repo.command(ActivityKind.Switch, 1, "Lunch"))
            assertTrue(repo.command(ActivityKind.Stop))
            if (!switched) {
                val changed = row.copy(startAt = "2026-10-24T08:30:00Z")
                server = server.copy(cursor = 1, current = changed, records = listOf(past, changed))
            }
            offline = false
            repo.retry()
            assertEquals(listOf(ActivityKind.Edit), sent)
            assertEquals(server.current, repo.state.value.snapshot?.current)
            val rejected = ApiFactory.json.decodeFromString<List<ActivityCommandDto>>(repo.state.value.rejectedRecovery!!)
            assertEquals(ActivityKind.Stop, rejected.last().kind)
            assertFalse(repo.state.value.pending)
        }
    }

    @Test fun quickHabitResultDecodesSavedTickAndNoop() {
        val saved = ApiFactory.json.decodeFromString<QuickInterpretation>(
            """
            {
              "request_id": "11111111-1111-1111-1111-111111111111",
              "question": "I meditated",
              "source": "tile",
              "action": "habit_tick",
              "received_at": "2026-12-21T10:00:00Z",
              "timezone": "UTC",
              "message": "Ticked Meditation for today.",
              "habit_result": {
                "status": "recorded",
                "proposal_id": "22222222-2222-2222-2222-222222222222",
                "label": "Meditation",
                "date": "2026-12-21",
                "action": "tick",
                "summary": "Meditation · Mon 21 Dec: Open → Met",
                "undo_available": true
              }
            }
            """.trimIndent(),
        )
        assertEquals("habit_tick", saved.action)
        assertEquals("recorded", saved.habitResult?.status)
        assertEquals(true, saved.habitResult?.undoAvailable)
        assertEquals("Meditation", saved.habitResult?.label)

        val noop = ApiFactory.json.decodeFromString<QuickInterpretation>(
            """
            {
              "request_id": "33333333-3333-3333-3333-333333333333",
              "question": "I did reading",
              "source": "tile",
              "action": null,
              "received_at": "2026-12-21T10:00:00Z",
              "timezone": "UTC",
              "message": "Reading is already Met on Mon 21 Dec.",
              "habit_result": {
                "status": "noop",
                "label": "Reading",
                "date": "2026-12-21",
                "action": "tick",
                "undo_available": false
              }
            }
            """.trimIndent(),
        )
        assertNull(noop.action)
        assertEquals("noop", noop.habitResult?.status)
        assertEquals(false, noop.habitResult?.undoAvailable)
    }
}
