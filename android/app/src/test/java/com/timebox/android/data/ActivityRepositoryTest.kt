package com.timebox.android.data

import com.timebox.android.data.remote.*
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.encodeToString
import org.junit.Assert.*
import org.junit.Test
import okhttp3.ResponseBody.Companion.toResponseBody

class ActivityRepositoryTest {
    @Test fun taskReservationRequiresVerifiedOnlineDrainAndBlocksNewActivity() = runTest {
        var failRead = false
        val snapshot = ActivitySnapshotDto(cursor = 0, serverAt = "2026-10-04T00:00:00Z", reportingTimezone = "UTC", offlineReady = true, current = null, records = emptyList(), taskTypes = listOf(TaskTypeDto(2, "Reading")))
        val transport = object : ActivityTransport {
            override suspend fun read(): ActivitySnapshotDto { if (failRead) throw java.io.IOException("Offline"); return snapshot }
            override suspend fun execute(command: ActivityCommandDto) = snapshot.copy(acknowledgement = ActivityAcknowledgementDto(command.operationId, ActivityOutcome.Applied))
        }
        var saved: String? = null
        val repository = ActivityRepository(transport, object : ActivityStorage { override fun load() = saved; override fun save(value: String) { saved = value } })
        repository.refresh(); failRead = true
        assertTrue(runCatching { repository.reserveForTask("submission") }.isFailure)
        failRead = false; repository.reserveForTask("submission")
        assertFalse(repository.command(ActivityKind.Start, 2))
        assertTrue(repository.state.value.error!!.contains("Task changes need checking"))
        repository.releaseForTask("submission")
        assertTrue(repository.command(ActivityKind.Start, 2))
        repository.taskRecoveryBlocked = { true }
        assertFalse(repository.command(ActivityKind.Stop))
    }

    @Test fun failedInitialConnectionCanMoveToConfiguredServerAfterRestart() = runTest {
        var endpoint = "http://10.0.2.2:8001/"
        var durable: String? = null
        val snapshot = ActivitySnapshotDto(cursor = 0, serverAt = "2026-09-21T10:00:00Z",
            reportingTimezone = "UTC", offlineReady = true, current = null, records = emptyList())
        val store = object : ActivityStorage {
            override fun load() = durable
            override fun save(value: String) { durable = value }
        }
        val transport = object : ActivityTransport {
            override suspend fun endpoint() = endpoint
            override suspend fun read(): ActivitySnapshotDto {
                if (endpoint.startsWith("http:")) throw java.io.IOException("Unreachable default server")
                return snapshot
            }
            override suspend fun execute(command: ActivityCommandDto) = snapshot.copy(
                acknowledgement = ActivityAcknowledgementDto(command.operationId, ActivityOutcome.Applied))
        }
        ActivityRepository(transport, store).refresh()
        endpoint = "https://api-production-db7f.up.railway.app"
        val restored = ActivityRepository(transport, store)
        restored.refresh()
        assertNull(restored.state.value.error)
        assertNotNull(restored.state.value.snapshot)
        assertTrue(restored.command(ActivityKind.Start, 15))
        // Once initialized, a genuinely different server must remain protected.
        endpoint = "https://another-server.example"
        restored.refresh()
        assertTrue(restored.state.value.error!!.contains("original activity server"))
    }

    @Test fun reviewedRejectionsStayDismissedUntilANewRejectionAndSurviveStorageFailure() = runTest {
        for (httpRejection in listOf(false, true)) {
            val snapshot = ActivitySnapshotDto(cursor = 0, serverAt = "2026-09-21T10:00:00Z",
                reportingTimezone = "UTC", offlineReady = true, current = null, records = emptyList(),
                taskTypes = listOf(TaskTypeDto(2, "Reading")))
            var durable: String? = null
            var failStorage = false
            var executions = 0
            val store = object : ActivityStorage {
                override fun load() = durable
                override fun save(value: String) { check(!failStorage) { "Disk full" }; durable = value }
            }
            val transport = object : ActivityTransport {
                override suspend fun read() = snapshot
                override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto {
                    executions++
                    if (httpRejection) throw retrofit2.HttpException(retrofit2.Response.error<ActivitySnapshotDto>(422, "Invalid change".toResponseBody()))
                    return snapshot.copy(acknowledgement = ActivityAcknowledgementDto(command.operationId, ActivityOutcome.Conflict))
                }
            }
            val repository = ActivityRepository(transport, store)
            repository.refresh()
            repository.command(ActivityKind.Start, 2, "Rejected reading")
            assertNotNull(repository.state.value.rejectedRecovery)
            failStorage = true
            assertFalse(repository.dismissRejectedRecovery())
            assertNotNull(repository.state.value.rejectedRecovery)
            assertTrue(repository.state.value.error!!.contains("storage failed"))
            failStorage = false
            assertTrue(repository.dismissRejectedRecovery())
            assertNull(repository.state.value.rejectedRecovery)
            assertTrue(durable!!.contains("Rejected reading"))
            val restored = ActivityRepository(transport, store)
            restored.refresh()
            assertNull(restored.state.value.rejectedRecovery)
            assertEquals(1, executions)
            assertFalse(restored.state.value.pending)
            assertEquals(snapshot, restored.state.value.snapshot)
            restored.command(ActivityKind.Start, 2, "New rejected reading")
            assertNotNull(restored.state.value.rejectedRecovery)
            assertEquals(2, executions)
            assertTrue(restored.state.value.rejectedRecovery!!.contains("New rejected reading"))
        }
    }

    @Test fun onlineCurrentNoteWriteIsAcknowledgedWithoutOfflineQueue() = runTest {
        val at = "2026-09-11T10:00:00Z"
        val row = ActualBlockDto(1, 1, TaskTypeDto(1, "Design"), startAt = at, createdAt = at, updatedAt = at)
        val initial = ActivitySnapshotDto(cursor = 1, serverAt = "2026-09-11T14:00:00Z", reportingTimezone = "UTC",
            offlineReady = true, current = row, records = listOf(row))
        var executed: ActivityCommandDto? = null
        var durable: String? = null
        val transport = object : ActivityTransport {
            override suspend fun read() = initial
            override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto {
                executed = command
                val updated = row.copy(note = command.note, updatedAt = command.actionAt)
                return initial.copy(cursor = 2, serverAt = command.actionAt, current = updated, records = listOf(updated),
                    acknowledgement = ActivityAcknowledgementDto(command.operationId, ActivityOutcome.Applied))
            }
        }
        val store = object : ActivityStorage { override fun load() = durable; override fun save(value: String) { durable = value } }
        val repository = ActivityRepository(transport, store)
        repository.refresh()

        repository.updateCurrentNoteOnline(row, "Review this").getOrThrow()
        assertTrue(executed!!.currentNoteOnly)
        assertNull(executed!!.taskTypeId)
        assertNull(executed!!.name)
        assertEquals("baseline:1", executed!!.targetSource)
        assertEquals(at, executed!!.targetStartAt)
        assertEquals("Review this", executed!!.note)
        assertEquals("range", executed!!.effective.mode)
        assertEquals(at, executed!!.effective.at)
        assertEquals("Review this", repository.state.value.snapshot!!.current!!.note)
        assertFalse(repository.state.value.pending)
        assertEquals("Review this", ActivityRepository(transport, store).state.value.snapshot!!.current!!.note)
        repository.updateCurrentNoteOnline(repository.state.value.snapshot!!.current!!, "").getOrThrow()
        assertEquals(listOf("note"), executed!!.clear_fields)
        assertNull(executed!!.note)
        assertNull(repository.state.value.snapshot!!.current!!.note)
    }

    @Test fun failedOnlineCurrentNoteWriteIsNotQueued() = runTest {
        val at = "2026-09-11T10:00:00Z"
        val row = ActualBlockDto(1, 1, TaskTypeDto(1, "Design"), note = "Original", startAt = at, createdAt = at, updatedAt = at)
        val initial = ActivitySnapshotDto(cursor = 1, serverAt = "2026-09-11T14:00:00Z", reportingTimezone = "UTC",
            offlineReady = true, current = row, records = listOf(row))
        val transport = object : ActivityTransport {
            override suspend fun read() = initial
            override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto = throw java.io.IOException("Offline")
        }
        var durable: String? = null
        val store = object : ActivityStorage { override fun load() = durable; override fun save(value: String) { durable = value } }
        val repository = ActivityRepository(transport, store)
        repository.refresh()

        assertTrue(repository.updateCurrentNoteOnline(row, "Unsaved").isFailure)
        assertEquals("Original", repository.state.value.snapshot!!.current!!.note)
        assertFalse(repository.state.value.pending)
        assertTrue(repository.state.value.offline)
        assertEquals("Original", ActivityRepository(transport, store).state.value.snapshot!!.current!!.note)
    }

    @Test fun staleNotesCannotBeRetargetedBeforeOrAfterRefresh() = runTest {
        val at = "2026-09-11T10:00:00Z"
        val row = ActualBlockDto(1, 1, TaskTypeDto(1, "Design"), note = "Original", startAt = at, createdAt = at, updatedAt = at)
        val initial = ActivitySnapshotDto(cursor = 1, serverAt = "2026-09-11T14:00:00Z", reportingTimezone = "UTC",
            offlineReady = true, current = row, records = listOf(row))
        for (next in listOf(null, row.copy(id = 2), row.copy(note = "Correction"), row.copy(taskId = 7))) {
            var snapshot = initial
            var writes = 0
            val transport = object : ActivityTransport {
                override suspend fun read() = snapshot
                override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto {
                    writes++
                    assertTrue(command.currentNoteOnly)
                    assertEquals(1, command.baseCursor)
                    throw retrofit2.HttpException(retrofit2.Response.error<Unit>(422, "{}".toResponseBody()))
                }
            }
            val repository = ActivityRepository(transport, object : ActivityStorage {
                override fun load(): String? = null
                override fun save(value: String) {}
            })
            repository.refresh()
            snapshot = initial.copy(cursor = 2, current = next, records = listOfNotNull(next))
            assertTrue(repository.updateCurrentNoteOnline(row, "Draft").isFailure)
            assertFalse(repository.state.value.pending)
            repository.refresh()
            assertTrue(repository.updateCurrentNoteOnline(row, "Draft").exceptionOrNull() is CurrentNoteChanged)
            assertEquals(next, repository.state.value.snapshot!!.current)
            assertEquals(1, writes)
        }
    }

    @Test fun supersededOrMismatchedNoteIsNotReportedAsSaved() = runTest {
        val at = "2026-09-11T10:00:00Z"
        val row = ActualBlockDto(1, 1, TaskTypeDto(1, "Design"), startAt = at, createdAt = at, updatedAt = at)
        val initial = ActivitySnapshotDto(cursor = 1, serverAt = "2026-09-11T14:00:00Z", reportingTimezone = "UTC",
            offlineReady = true, current = row, records = listOf(row))
        for (outcome in listOf(ActivityOutcome.Superseded, ActivityOutcome.Conflict, ActivityOutcome.Applied)) {
            val other = row.copy(id = 2, note = "Other")
            val repository = ActivityRepository(object : ActivityTransport {
                override suspend fun read() = initial
                override suspend fun execute(command: ActivityCommandDto) =
                    initial.copy(cursor = 2, current = other, records = listOf(other),
                        acknowledgement = ActivityAcknowledgementDto(command.operationId, outcome))
            }, object : ActivityStorage {
                override fun load(): String? = null
                override fun save(value: String) {}
            })
            repository.refresh()
            assertTrue(repository.updateCurrentNoteOnline(row, "Draft").exceptionOrNull() is CurrentNoteChanged)
            assertEquals(other, repository.state.value.snapshot!!.current)
            assertFalse(repository.state.value.pending)
        }
    }

    @Test fun runningCorrectionSurvivesRestartWithoutEndingTracking() = runTest {
        val at = "2026-09-11T10:00:00Z"
        val type = TaskTypeDto(1, "Design")
        val row = ActualBlockDto(1, 1, type, name = "Draft", startAt = at, endAt = null, createdAt = at, updatedAt = at)
        val initial = ActivitySnapshotDto(cursor = 1, serverAt = "2026-09-11T14:00:00Z", reportingTimezone = "UTC", offlineReady = true,
            current = row, records = listOf(row), taskTypes = listOf(type))
        var durable: String? = null
        val store = object : ActivityStorage { override fun load() = durable; override fun save(value: String) { durable = value } }
        val transport = object : ActivityTransport { override suspend fun read() = initial; override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto = error("Offline") }
        val repository = ActivityRepository(transport, store)
        repository.refresh()
        assertFalse(repository.correct(ActivityKind.Edit, 1, startAt = "2026-09-11T15:00:00Z", runningOnly = true))
        assertTrue(repository.correct(ActivityKind.Edit, 1, startAt = "2026-09-11T09:00:00Z", name = "Revised", note = "Note", runningOnly = true))
        val restored = ActivityRepository(transport, store)
        val current = restored.state.value.snapshot!!.current!!
        assertEquals("Revised", current.name)
        assertEquals("Note", current.note)
        assertEquals("2026-09-11T09:00:00Z", current.startAt)
        assertNull(current.endAt)
        assertEquals(1, restored.state.value.snapshot!!.records.size)
    }
    @Test fun countTowardPlanLinksMatchingCurrentActivityWithoutSplitting() = runTest {
        val at = "2026-09-11T10:00:00Z"
        val type = TaskTypeDto(1, "Exercise")
        val row = ActualBlockDto(1, 1, type, name = "Run", startAt = at, endAt = null, createdAt = at, updatedAt = at)
        val plan = ActivityPlanDto(4, taskTypeId = 1, startAt = "2026-09-11T13:30:00Z", endAt = "2026-09-11T15:00:00Z")
        val other = ActivityPlanDto(5, taskTypeId = 2, startAt = "2026-09-11T13:30:00Z", endAt = "2026-09-11T15:00:00Z")
        val initial = ActivitySnapshotDto(cursor = 1, serverAt = "2026-09-11T14:00:00Z", reportingTimezone = "UTC", offlineReady = true,
            current = row, records = listOf(row), taskTypes = listOf(type), plans = listOf(plan, other))
        var durable: String? = null
        val store = object : ActivityStorage { override fun load() = durable; override fun save(value: String) { durable = value } }
        val transport = object : ActivityTransport { override suspend fun read() = initial; override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto = error("Offline") }
        val repository = ActivityRepository(transport, store)
        repository.refresh()
        assertFalse(repository.countTowardPlan(other))
        assertTrue(repository.countTowardPlan(plan))
        val restored = ActivityRepository(transport, store)
        val current = restored.state.value.snapshot!!.current!!
        assertEquals(4, current.plannedBlockId)
        assertEquals("Run", current.name)
        assertEquals(at, current.startAt)
        assertNull(current.endAt)
        assertEquals(1, restored.state.value.snapshot!!.records.size)
        assertTrue(durable!!.contains("\"planned_block_id\":4"))
    }
    @Test fun upgradeResponsePreservesDetailWithoutClaimingOffline() = runTest {
        val transport = object : ActivityTransport {
            override suspend fun read(): ActivitySnapshotDto = throw retrofit2.HttpException(
                retrofit2.Response.error<ActivitySnapshotDto>(404,
                    """{"detail":"Activity Tracking requires database upgrade"}""".toResponseBody()))
            override suspend fun execute(command: ActivityCommandDto) = read()
        }
        val store = object : ActivityStorage {
            override fun load(): String? = null
            override fun save(value: String) {}
        }
        val repository = ActivityRepository(transport, store)
        repository.refresh()
        assertFalse("A reachable server is not offline", repository.state.value.offline)
        assertEquals("Activity Tracking requires database upgrade", repository.state.value.error)
    }

    @Test fun networkFailureThenServerFailureThenRecoveryUpdatesConnectionState() = runTest {
        var failure: Exception? = java.io.IOException("Connection lost")
        val initial = ActivitySnapshotDto(cursor = 0, serverAt = "2026-09-12T05:00:00Z",
            reportingTimezone = "Asia/Singapore", current = null, records = emptyList())
        val transport = object : ActivityTransport {
            override suspend fun read(): ActivitySnapshotDto { failure?.let { throw it }; return initial }
            override suspend fun execute(command: ActivityCommandDto) = read()
        }
        val store = object : ActivityStorage {
            override fun load(): String? = null
            override fun save(value: String) {}
        }
        val repository = ActivityRepository(transport, store)
        repository.refresh()
        assertTrue(repository.state.value.offline)
        failure = retrofit2.HttpException(retrofit2.Response.error<ActivitySnapshotDto>(503, "unavailable".toResponseBody()))
        repository.refresh()
        assertFalse(repository.state.value.offline)
        assertEquals("Server request failed (HTTP 503)", repository.state.value.error)
        failure = null
        repository.refresh()
        assertFalse(repository.state.value.offline)
        assertNull(repository.state.value.error)
        assertEquals(initial, repository.state.value.snapshot)
    }

    @Test fun checkInConfirmationAndDismissalAreDurableOfflineWithoutChangingActivity() = runTest {
        val at = "2026-09-11T10:00:00Z"
        val row = ActualBlockDto(1, 1, TaskTypeDto(1, "Reading"), startAt = at, endAt = null, createdAt = at, updatedAt = at)
        val initial = ActivitySnapshotDto(cursor = 1, serverAt = "2026-09-11T14:00:00Z", reportingTimezone = "UTC", offlineReady = true,
            current = row, records = listOf(row), checkIn = CheckInStateDto(generation = "a", rearm = 0, armedAt = at, question = null))
        var durable: String? = null
        val store = object : ActivityStorage { override fun load() = durable; override fun save(value: String) { durable = value } }
        val transport = object : ActivityTransport { override suspend fun read() = initial; override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto = error("Offline") }
        val repository = ActivityRepository(transport, store)
        repository.refresh()
        assertTrue(repository.checkIn(CheckInEventDto("observe", generation = "a", observed = "active", capability = "supported", permission = "granted", coverageStart = "2026-09-11T11:30:00Z", coverageEnd = "2026-09-11T11:30:00Z")))
        assertTrue(repository.checkIn(CheckInEventDto("candidate", generation = "a", capability = "supported", permission = "granted", observed = "idle", coverageStart = at, coverageEnd = "2026-09-11T12:00:00Z")))
        assertNull(repository.state.value.snapshot!!.checkIn!!.question)
        assertTrue(repository.checkIn(CheckInEventDto("candidate", generation = "a", rearm = 0, capability = "supported", permission = "granted", observed = "idle", coverageStart = at, coverageEnd = "2026-09-11T14:00:00Z")))
        assertEquals("a:0", ActivityRepository(transport, store).state.value.snapshot!!.checkIn!!.question!!.id)
        repository.dismissCheckIn("a:0")
        val dismissed = ActivityRepository(transport, store)
        assertTrue(dismissed.checkInDismissed("a:0"))
        assertEquals("a:0", dismissed.state.value.snapshot!!.checkIn!!.question!!.id)
        assertTrue(dismissed.checkIn(CheckInEventDto("confirm", questionId = "a:0")))
        val restored = ActivityRepository(transport, store)
        assertNull(restored.state.value.snapshot!!.checkIn!!.question)
        assertEquals(row, restored.state.value.snapshot!!.current)
        assertTrue(restored.state.value.pending)
    }

    @Test fun retiredCommandsKeepSnapshotAndRecoveryAcrossRestart() = runTest {
        val at = "2026-09-11T10:00:00Z"
        val row = ActualBlockDto(7, 1, TaskTypeDto(1, "unspecified"), startAt = at, createdAt = at, updatedAt = at)
        val initial = ActivitySnapshotDto(cursor = 1, serverAt = at, reportingTimezone = "UTC", current = row, records = listOf(row))
        for (field in listOf("outbox", "pending", "rejected", "rejectedOutbox")) {
            val obsolete = """{"kind":"describe","name":"Keep my text"}"""
            val value = if (field.endsWith("utbox")) "[$obsolete,{\"kind\":\"stop\",\"predecessor_id\":\"obsolete\"}]" else obsolete
            val original = """{"device":"original","sequence":3,"snapshot":${ApiFactory.json.encodeToString(initial)},"$field":$value}"""
            var durable: String? = original
            val store = object : ActivityStorage { override fun load() = durable; override fun save(value: String) { durable = value } }
            val transport = object : ActivityTransport {
                override suspend fun read() = initial
                override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto = error("Must not replay obsolete commands")
            }
            val repository = ActivityRepository(transport, store)
            assertNull(repository.state.value.error)
            assertFalse(repository.state.value.pending)
            assertEquals(row, repository.state.value.snapshot!!.current)
            assertTrue(repository.state.value.rejectedRecovery!!.contains("Keep my text"))
            val restored = ActivityRepository(transport, store)
            assertEquals(repository.state.value.rejectedRecovery, restored.state.value.rejectedRecovery)
            restored.refresh()
            assertNull(restored.state.value.error)
            assertEquals(row, restored.state.value.snapshot!!.current)
        }
    }

    @Test fun historicalCorrectionsRejectOverlapAndKeepGapsOffline() = runTest {
        val type = TaskTypeDto(1, "work")
        val writing = ActualBlockDto(1, 1, type, name = "Writing", startAt = "2026-09-10T10:00:00Z", endAt = "2026-09-10T12:00:00Z", createdAt = "2026-09-10T10:00:00Z", updatedAt = "2026-09-10T10:00:00Z")
        val current = writing.copy(id = 2, name = "Reading", startAt = "2026-09-11T10:00:00Z", endAt = null)
        val initial = ActivitySnapshotDto(cursor = 2, serverAt = "2026-09-11T13:00:00Z", reportingTimezone = "UTC", offlineReady = true, current = current, records = listOf(writing, current), taskTypes = listOf(type))
        var durable: String? = null
        val store = object : ActivityStorage { override fun load() = durable; override fun save(value: String) { durable = value } }
        val transport = object : ActivityTransport { override suspend fun read() = initial; override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto = error("Offline") }
        val repository = ActivityRepository(transport, store)
        repository.refresh()
        assertFalse(repository.correct(ActivityKind.Add, startAt = "2026-09-10T11:00:00Z", endAt = "2026-09-10T11:30:00Z", name = "Lunch", taskTypeId = 1))
        assertTrue(repository.correct(ActivityKind.Edit, 1, endAt = "2026-09-10T11:00:00Z"))
        assertTrue(repository.correct(ActivityKind.Add, startAt = "2026-09-10T11:00:00Z", endAt = "2026-09-10T11:30:00Z", name = "Lunch", taskTypeId = 1))
        val restored = ActivityRepository(transport, store)
        assertTrue(restored.correct(ActivityKind.Delete, 1))
        assertEquals(listOf("Lunch", "Reading"), restored.state.value.snapshot!!.records.map { it.name }.sortedBy { it })
        assertEquals(current, restored.state.value.snapshot!!.current)
    }

    @Test fun planSnapshotSurvivesRestartAndExplicitSwitchClearsItsLinks() = runTest {
        val at = "2026-09-11T10:00:00Z"
        val plan = ActivityPlanDto(4, 2, 7, "Chapter", "Outline", at, "2026-09-11T11:00:00Z")
        val initial = ActivitySnapshotDto(offlineReady = true, cursor = 0, serverAt = at, reportingTimezone = "UTC",
            current = null, records = emptyList(), taskTypes = listOf(TaskTypeDto(2, "Writing")), plans = listOf(plan))
        var durable: String? = null
        var online = true
        val store = object : ActivityStorage {
            override fun load() = durable
            override fun save(value: String) { durable = value }
        }
        val transport = object : ActivityTransport {
            override suspend fun read(): ActivitySnapshotDto { check(online); return initial }
            override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto = error("Offline")
        }
        var clock = java.time.Instant.parse(at).toEpochMilli()
        val repository = ActivityRepository(transport, store, { clock }, { 0 })
        repository.refresh()
        online = false
        assertTrue(repository.command(ActivityKind.Start))
        val restored = ActivityRepository(transport, store, { clock }, { 0 })
        assertEquals(4, restored.state.value.snapshot?.current?.plannedBlockId)
        assertEquals(7, restored.state.value.snapshot?.current?.taskId)
        assertEquals("Outline", restored.state.value.snapshot?.current?.note)
        clock += 60_000
        assertTrue(restored.command(ActivityKind.Switch, 2, "Break"))
        assertNull(restored.state.value.snapshot?.current?.plannedBlockId)
        assertNull(restored.state.value.snapshot?.current?.taskId)
        assertNotNull(restored.currentPlan())
        clock += 60_000
        assertTrue(restored.command(ActivityKind.Switch, plan = plan))
        assertEquals(2, restored.state.value.snapshot?.records?.count { it.plannedBlockId == 4 })
        clock += 3_600_000
        assertNull(restored.currentPlan())
        assertEquals(4, restored.state.value.snapshot?.current?.plannedBlockId)
    }

    @Test fun lostAcknowledgementSurvivesRestartAndOldReadCannotStopRecording() = runTest {
        val initial = ActivitySnapshotDto(offlineReady = true, cursor = 0, serverAt = "2026-09-11T10:00:00Z", reportingTimezone = "UTC", current = null, records = emptyList())
        val current = ActualBlockDto(1, 1, TaskTypeDto(1, "unspecified"), startAt = initial.serverAt, createdAt = initial.serverAt, updatedAt = initial.serverAt)
        var durable: String? = null
        val store = object : ActivityStorage {
            override fun load() = durable
            override fun save(value: String) { durable = value }
        }
        val commands = mutableListOf<ActivityCommandDto>()
        val transport = object : ActivityTransport {
            override suspend fun read() = initial
            override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto {
                commands += command
                if (commands.size == 1) error("Connection lost")
                return initial.copy(cursor = 1, current = current, records = listOf(current), acknowledgement = ActivityAcknowledgementDto(command.operationId, ActivityOutcome.Applied))
            }
        }
        val repository = ActivityRepository(transport, store)
        repository.refresh()
        repository.command(ActivityKind.Start)
        assertTrue(repository.state.value.pending)
        val restored = ActivityRepository(transport, store)
        restored.retry()
        assertEquals(commands[0], commands[1])
        assertEquals(1, restored.state.value.snapshot?.current?.id)
        restored.refresh()
        assertEquals(1, restored.state.value.snapshot?.current?.id)
        assertFalse(restored.state.value.pending)
    }
    @Test fun offlineSequenceRestoresProjectionAndReplaysOnce() = runTest {
        val at = java.time.Instant.now().toString()
        val initial = ActivitySnapshotDto(offlineReady = true, cursor = 0, serverAt = at, reportingTimezone = "UTC", current = null, records = emptyList(), taskTypes = listOf(TaskTypeDto(2, "reading")))
        var durable: String? = null
        var failStorage = false
        val store = object : ActivityStorage {
            override fun load() = durable
            override fun save(value: String) { check(!failStorage) { "Disk full" }; durable = value }
        }
        var connected = true
        val sent = mutableListOf<ActivityCommandDto>()
        val transport = object : ActivityTransport {
            override suspend fun read(): ActivitySnapshotDto { check(connected) { "Offline" }; return initial.copy(cursor = sent.size) }
            override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto {
                check(connected) { "Offline" }
                sent += command
                return initial.copy(cursor = command.sequence, acknowledgement = ActivityAcknowledgementDto(command.operationId, ActivityOutcome.Applied))
            }
        }
        val repository = ActivityRepository(transport, store)
        repository.refresh()
        connected = false
        assertTrue(repository.command(ActivityKind.Start))
        val assistantProposalId = java.util.UUID.randomUUID().toString()
        assertTrue(repository.command(ActivityKind.Switch, 2, assistantProposalId = assistantProposalId))
        val restored = ActivityRepository(transport, store)
        assertEquals("reading", restored.state.value.snapshot?.current?.taskType?.name)
        assertEquals(2, restored.state.value.snapshot?.records?.size)
        val originalStart = restored.state.value.snapshot!!.records.first().startAt
        assertEquals(restored.state.value.snapshot!!.records.first().endAt, restored.state.value.snapshot!!.current!!.startAt)
        assertTrue(restored.command(ActivityKind.Stop))
        assertNull(restored.state.value.snapshot?.current)
        assertTrue(restored.state.value.pending)
        failStorage = true
        assertFalse(restored.command(ActivityKind.Start))
        assertNull(restored.state.value.snapshot?.current)
        assertTrue(restored.state.value.error!!.contains("storage failed"))
        failStorage = false
        connected = true
        restored.refresh()
        assertEquals(3, sent.size)
        assertEquals(listOf(null, assistantProposalId, null), sent.map { it.assistantProposalId })
        assertTrue(ApiFactory.json.encodeToString(sent[1]).contains("\"assistant_proposal_id\":\"$assistantProposalId\""))
        assertEquals(originalStart, sent.first().effective.at)
        assertEquals(sent[0].operationId, sent[1].predecessorId)
        assertEquals(sent[1].operationId, sent[2].predecessorId)
        assertFalse(restored.state.value.pending)
        restored.refresh()
        assertEquals(3, sent.size)
    }

    @Test fun initialOfflineInstallationCannotGuessActivity() = runTest {
        val storage = object : ActivityStorage {
            override fun load(): String? = null
            override fun save(value: String) {}
        }
        val transport = object : ActivityTransport {
            override suspend fun read(): ActivitySnapshotDto = error("Offline")
            override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto = error("Must not send")
        }
        val repository = ActivityRepository(transport, storage)
        repository.refresh()
        assertFalse(repository.command(ActivityKind.Start))
        assertNull(repository.state.value.snapshot)
        assertTrue(repository.state.value.error!!.contains("Connect once"))
    }

    @Test fun competingOfflineChangesKeepCanonicalRemoteActivityAndDrainTheWholeChain() = runTest {
        val at = "2026-09-11T10:00:00Z"
        val row = ActualBlockDto(1, 1, TaskTypeDto(1, "writing"), startAt = at, createdAt = at, updatedAt = at, name = "Writing")
        val initial = ActivitySnapshotDto(offlineReady = true, cursor = 1, serverAt = at, reportingTimezone = "UTC", current = row, records = listOf(row))
        var saved = initial
        var durable: String? = null
        val store = object : ActivityStorage {
            override fun load() = durable
            override fun save(value: String) { durable = value }
        }
        var connected = true
        var allowStop = false
        var elapsed = 0L
        val sent = mutableListOf<ActivityCommandDto>()
        val transport = object : ActivityTransport {
            override suspend fun read(): ActivitySnapshotDto { check(connected) { "Offline" }; return saved }
            override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto {
                check(connected) { "Offline" }
                sent += command
                check(command.kind != ActivityKind.Stop || allowStop) { "Connection lost" }
                val reading = row.copy(id = 3, name = "Reading", startAt = "2026-09-11T12:10:00Z")
                fun coverage(start: String, end: String?, id: Int, action: String, device: String) = ActivityCoverageDto(
                    start, end, id, listOf(kotlinx.serialization.json.JsonPrimitive(action), kotlinx.serialization.json.JsonPrimitive(device),
                        kotlinx.serialization.json.JsonPrimitive(1), kotlinx.serialization.json.JsonPrimitive("op-$id")))
                saved = initial.copy(cursor = if (command.kind == ActivityKind.Stop) 4 else 3, current = reading,
                    records = listOf(row.copy(endAt = "2026-09-11T12:00:00Z"), row.copy(id = 2, name = "Lunch", startAt = "2026-09-11T12:00:00Z", endAt = reading.startAt), reading),
                    operationOutcomes = mapOf(command.operationId to ActivityOperationOutcomeDto(command.deviceId, ActivityOutcome.Superseded)),
                    coverage = listOf(coverage(at, "2026-09-11T12:00:00Z", 1, "", ""),
                        coverage("2026-09-11T12:00:00Z", reading.startAt, 2, "2026-09-11T12:00:00Z", command.deviceId),
                        coverage(reading.startAt, null, 3, reading.startAt, "remote")),
                    acknowledgement = ActivityAcknowledgementDto(command.operationId, ActivityOutcome.Superseded))
                return saved
            }
        }
        val repository = ActivityRepository(transport, store, monotonicTime = { elapsed })
        repository.refresh()
        connected = false
        elapsed = 2L * 3600 * 1_000_000_000
        assertTrue(repository.command(ActivityKind.Switch, 1, "Lunch"))
        elapsed += 5L * 60 * 1_000_000_000
        assertTrue(repository.command(ActivityKind.Stop))
        connected = true
        val restored = ActivityRepository(transport, store)
        restored.refresh()
        assertTrue(restored.state.value.pending)
        assertEquals("Reading", restored.state.value.snapshot?.current?.name)
        assertEquals("2026-09-11T12:05:00Z", restored.state.value.snapshot?.records?.find { it.name == "Lunch" }?.endAt)
        assertNotNull(restored.state.value.syncNoticeId)
        allowStop = true
        restored.refresh()
        assertFalse(restored.state.value.pending)
        assertNull(restored.state.value.error)
        assertEquals("Reading", restored.state.value.snapshot?.current?.name)
        assertEquals(sent.filter { it.kind == ActivityKind.Stop }.first(), sent.last())
        restored.dismissSyncNotice(checkNotNull(restored.state.value.syncNoticeId))
        assertNull(restored.state.value.syncNoticeId)
    }

    @Test fun accountRestartOnlyReportsNewLocalConflictsWithoutCachingTimeline() = runTest {
        var durable = """{"device":"phone"}"""
        val storage = object : ActivityStorage {
            override fun load() = durable
            override fun save(value: String) { durable = value }
        }
        val conflict = ActivityOperationOutcomeDto("phone", ActivityOutcome.Superseded)
        var snapshot = ActivitySnapshotDto(offlineReady = true, cursor = 1, serverAt = "2026-09-11T10:00:00Z",
            reportingTimezone = "UTC", current = null, records = emptyList(),
            operationOutcomes = mapOf("first" to conflict, "remote" to conflict.copy(deviceId = "web")))
        val transport = object : ActivityTransport {
            override suspend fun read() = snapshot
            override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto = error("Unexpected command")
        }
        fun restart() = ActivityRepository(transport, storage, retainSnapshot = false)
        val phone = restart()
        val remoteUpdate = snapshot
        snapshot = snapshot.copy(operationOutcomes = mapOf("first" to conflict.copy(supersededBy = "assistant")))
        phone.refresh()
        assertNull(phone.state.value.syncNoticeId)
        snapshot = remoteUpdate
        phone.refresh()
        assertEquals("first", phone.state.value.syncNoticeId)
        phone.dismissSyncNotice("first")
        phone.refresh()
        assertNull(phone.state.value.syncNoticeId)
        val reopened = restart()
        assertNull(reopened.state.value.snapshot)
        reopened.refresh()
        assertNull(reopened.state.value.syncNoticeId)
        snapshot = snapshot.copy(cursor = 2, operationOutcomes = snapshot.operationOutcomes + ("second" to conflict))
        val later = restart()
        later.refresh()
        assertEquals("second", later.state.value.syncNoticeId)
        later.dismissSyncNotice("first")
        assertEquals("second", later.state.value.syncNoticeId)
    }

    @Test fun backwardWallClockAndRestartNeverRestampQueuedActions() = runTest {
        var wall = java.time.Instant.parse("2026-09-11T10:00:00Z").toEpochMilli()
        var mono = 0L
        var connected = true
        var durable: String? = null
        val sent = mutableListOf<ActivityCommandDto>()
        val initial = ActivitySnapshotDto(offlineReady = true, cursor = 0, serverAt = "2026-09-11T10:00:00Z", reportingTimezone = "UTC", current = null, records = emptyList())
        val store = object : ActivityStorage {
            override fun load() = durable
            override fun save(value: String) { durable = value }
        }
        val transport = object : ActivityTransport {
            override suspend fun read(): ActivitySnapshotDto { check(connected); return initial.copy(cursor = sent.size) }
            override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto {
                check(connected); sent += command
                return initial.copy(cursor = sent.size, acknowledgement = ActivityAcknowledgementDto(command.operationId, ActivityOutcome.Applied))
            }
        }
        val repository = ActivityRepository(transport, store, { wall }, { mono })
        repository.refresh()
        connected = false
        mono += 60_000_000_000
        wall -= 3_600_000
        repository.command(ActivityKind.Start)
        val start = repository.state.value.snapshot!!.current!!.startAt
        val restored = ActivityRepository(transport, store, { wall }, { mono })
        restored.command(ActivityKind.Stop)
        connected = true
        restored.refresh()
        assertEquals(start, sent[0].actionAt)
        assertTrue(java.time.Instant.parse(sent[1].actionAt) > java.time.Instant.parse(sent[0].actionAt))
        assertEquals(sent[0].calibration, sent[1].calibration)
    }
}
