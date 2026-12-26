package com.timebox.android.data

import com.timebox.android.data.remote.*
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonPrimitive
import org.junit.Assert.*
import org.junit.Test
import java.time.Instant

class ActivitySwitchUndoTest {
    @Test fun historicalSwitchAndUndoRestoreFullHistoryOfflineAcrossRestart() = runTest {
        val type = TaskTypeDto(1, "Work")
        val a = ActualBlockDto(1, 1, type, startAt = "2026-09-10T08:00:00Z", endAt = "2026-09-10T10:00:00Z", name = "A", note = "Keep this", createdAt = "", updatedAt = "")
        val b = a.copy(id = 2, name = "B", startAt = "2026-09-10T11:00:00Z", endAt = null)
        val initial = ActivitySnapshotDto(cursor = 1, serverAt = "2026-09-10T14:00:00Z", reportingTimezone = "UTC", current = b, records = listOf(a, b), taskTypes = listOf(type), offlineReady = true, switchHistoryReady = true)
        var durable: String? = null
        var failStorage = false
        val store = object : ActivityStorage {
            override fun load() = durable
            override fun save(value: String) { check(!failStorage) { "Disk full" }; durable = value }
        }
        val commands = mutableListOf<ActivityCommandDto>()
        val transport = object : ActivityTransport {
            override suspend fun read() = initial
            override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto { commands += command; throw java.io.IOException("Offline") }
        }
        val repository = ActivityRepository(transport, store)
        repository.refresh()
        assertFalse(repository.command(ActivityKind.Stop, effectiveAt = Instant.parse("2026-09-10T09:30:00Z"), observedTargetId = 2))
        assertTrue(repository.command(ActivityKind.Switch, 1, "C", effectiveAt = Instant.parse("2026-09-10T09:30:00Z"), observedTargetId = 2))
        assertEquals("2026-09-10T09:30:00Z", repository.state.value.snapshot!!.records.first().endAt)
        val operation = commands.last().operationId
        failStorage = true
        assertTrue(repository.undoSwitch(operation).isFailure)
        assertEquals("C", repository.state.value.snapshot!!.current!!.name)
        failStorage = false
        assertTrue(repository.undoSwitch(operation).isSuccess)
        assertEquals(initial.records, repository.state.value.snapshot!!.records)
        val restarted = ActivityRepository(transport, store)
        assertEquals(initial.records, restarted.state.value.snapshot!!.records)
        assertTrue(restarted.state.value.pending)
    }

    /** One server that saves the first switch, resolving its type, once it is online. */
    private class ResolvingServer(path: String?, private val later: String? = null) : ActivityTransport {
        val work = TaskTypeDto(1, "Work")
        val meals = TaskTypeDto(5, "Meals")
        val resolved = if (path == null) TaskTypeDto(1, "unspecified") else TaskTypeDto(9, path)
        val a = ActualBlockDto(1, 1, work, startAt = "2026-09-10T08:00:00Z", endAt = "2026-09-10T10:00:00Z", name = "A", createdAt = "", updatedAt = "")
        val b = a.copy(id = 2, name = "B", startAt = "2026-09-10T11:00:00Z", endAt = null)
        val initial = ActivitySnapshotDto(cursor = 1, serverAt = "2026-09-10T14:00:00Z", reportingTimezone = "UTC", current = b,
            records = listOf(a, b), taskTypes = listOf(work, meals), offlineReady = true, switchHistoryReady = true,
            provenance = mapOf("1" to "baseline:1", "2" to "baseline:2"))
        var snapshot = initial
        var online = false
        val commands = mutableListOf<ActivityCommandDto>()
        override suspend fun read() = snapshot
        override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto {
            if (!online) throw java.io.IOException("Offline")
            commands += command
            if (command.kind == ActivityKind.UndoSwitch) snapshot = initial.copy(cursor = 9)
            else {
                val at = checkNotNull(command.effective.at)
                val type = if (later == "type") meals else resolved
                val current = b.copy(id = 30, startAt = at, taskTypeId = type.id, taskType = type,
                    name = if (later == "name") "Renamed elsewhere" else command.name)
                fun order(source: String) = listOf(JsonPrimitive(command.actionAt), JsonPrimitive(command.deviceId),
                    JsonPrimitive(command.sequence), JsonPrimitive(source))
                snapshot = initial.copy(cursor = 4, current = current, records = listOf(a, b.copy(endAt = at), current),
                    provenance = initial.provenance + ("30" to command.operationId),
                    coverage = listOf(ActivityCoverageDto(b.startAt, at, 2, order("baseline:2")),
                        ActivityCoverageDto(at, null, 30, order(if (later == null) command.operationId else "later-edit"))))
            }
            return snapshot.copy(acknowledgement = ActivityAcknowledgementDto(command.operationId, ActivityOutcome.Applied))
        }
        fun correctType() {
            val current = checkNotNull(snapshot.current).copy(taskTypeId = 5, taskType = meals)
            snapshot = snapshot.copy(cursor = 6, current = current, records = snapshot.records.dropLast(1) + current)
        }
    }

    private fun repository(server: ResolvingServer): ActivityRepository {
        var durable: String? = null
        return ActivityRepository(server, object : ActivityStorage {
            override fun load() = durable
            override fun save(value: String) { durable = value }
        })
    }

    /** Records the switch offline, so its first projection has no Task Type ID, then saves it. */
    private suspend fun ActivityRepository.switchThenConnect(server: ResolvingServer, path: String?): String {
        var operation = ""
        refresh()
        assertTrue(command(ActivityKind.Switch, name = "Write checklist", taskTypePath = path, onOperation = { operation = it }))
        assertEquals(0, state.value.snapshot!!.current!!.taskTypeId)
        server.online = true
        refresh()
        assertFalse(state.value.pending)
        return operation
    }

    @Test fun undoesASwitchAfterTheServerResolvesItsTaskType() = runTest {
        for (path in listOf(null, "Admin/Checklists")) {
            val server = ResolvingServer(path)
            val repository = repository(server)
            val operation = repository.switchThenConnect(server, path)
            assertEquals(server.resolved.id, repository.state.value.snapshot!!.current!!.taskTypeId)
            assertTrue("$path", repository.undoSwitch(operation).isSuccess)
            repository.refresh()
            assertEquals(listOf(ActivityKind.Switch, ActivityKind.UndoSwitch), server.commands.map { it.kind })
            assertEquals(operation, server.commands.last().undoOperationId)
            assertEquals(server.b, repository.state.value.snapshot!!.current)
        }
    }

    @Test fun refusesUndoWhenALaterCorrectionArrivesWithTheResolvedType() = runTest {
        for (later in listOf("type", "name")) {
            val server = ResolvingServer(null, later)
            val repository = repository(server)
            val operation = repository.switchThenConnect(server, null)
            assertTrue(later, repository.undoSwitch(operation).isFailure)
            assertEquals(listOf(ActivityKind.Switch), server.commands.map { it.kind })
        }
    }

    @Test fun refusesUndoWhenTheResolvedTypeChangesAfterwards() = runTest {
        val server = ResolvingServer("Admin/Checklists")
        val repository = repository(server)
        val operation = repository.switchThenConnect(server, "Admin/Checklists")
        server.correctType()
        repository.refresh()
        assertTrue(repository.undoSwitch(operation).isFailure)
        assertEquals(5, repository.state.value.snapshot!!.current!!.taskTypeId)
    }
}
