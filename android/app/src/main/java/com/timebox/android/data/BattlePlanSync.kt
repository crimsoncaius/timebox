package com.timebox.android.data

import com.timebox.android.data.remote.BattlePlanCommand
import com.timebox.android.data.remote.BattlePlanReceiptDto
import com.timebox.android.data.remote.BattlePlanSnapshotDto
import com.timebox.android.data.remote.BattleTaskDto
import com.timebox.android.data.remote.BattleTaskListDto
import com.timebox.android.data.remote.ProjectDto
import com.timebox.android.data.remote.TaskTypeDto
import com.timebox.android.data.remote.TimeboxApi
import com.timebox.android.data.remote.battlePlanSnapshotRequest
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.async
import kotlinx.coroutines.selects.select
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.Serializable
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import retrofit2.HttpException
import java.time.Duration
import java.time.Instant
import java.time.ZoneId
import java.util.UUID
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.random.Random

@Serializable
private data class BattlePlanRecord(
    val operationId: String,
    val localId: Int,
    val title: String,
    val expectedTitle: String?,
    val acceptedAt: String,
    val command: BattlePlanCommand? = null,
    val receipt: BattlePlanReceiptDto? = null,
    val rejected: Boolean = false,
) {
    val pending get() = !rejected
}

@Serializable
internal data class BattlePlanCreateAcceptance(val operationId: String, val localId: Int)

@Serializable
private data class BattlePlanDiskState(
    val revision: Long? = null,
    val tasks: BattleTaskListDto? = null,
    val projects: List<ProjectDto> = emptyList(),
    val taskTypes: List<TaskTypeDto> = emptyList(),
    val capturedAt: String? = null,
    val localIds: Map<Int, Int> = emptyMap(),
    val operations: List<BattlePlanRecord> = emptyList(),
    val nextLocalId: Int = -1,
    val acceptedCreate: BattlePlanCreateAcceptance? = null,
    val acceptedRename: String? = null,
    val admissions: Boolean = false,
) {
    fun serverId(localId: Int): Int? = if (localId > 0) localId else localIds[localId]

    fun mergeReceipts(receipts: List<BattlePlanReceiptDto>): BattlePlanDiskState {
        var mappings = localIds
        val remaining = operations.mapNotNull { operation ->
            val receipt = receipts.firstOrNull { it.operationId == operation.operationId }
                ?: operation.receipt
                ?: return@mapNotNull operation
            check(operation.pending && receipt.taskId > 0 && receipt.revision >= 0)
            check(operation.receipt == null || operation.receipt == receipt)
            if (operation.expectedTitle == null) {
                check(mappings[operation.localId]?.let { it == receipt.taskId } ?: (receipt.taskId !in mappings.values))
                mappings = mappings + (operation.localId to receipt.taskId)
            } else {
                check(serverId(operation.localId) == receipt.taskId)
            }
            if (revision != null && receipt.revision <= revision) null else operation.copy(receipt = receipt)
        }
        return copy(localIds = mappings, operations = remaining)
    }

    fun reject(operationId: String): BattlePlanDiskState {
        val blocked = operations.firstOrNull { it.operationId == operationId && it.receipt == null && it.pending }
            ?: return this
        return copy(operations = operations.map {
            if (it.localId == blocked.localId && it.receipt == null && it.pending) it.copy(rejected = true) else it
        })
    }

    fun project(now: Instant): BattlePlanSyncView {
        val confirmed = tasks?.toModel()
        val pending = operations.filter(BattlePlanRecord::pending)
        val projected = confirmed?.let { list ->
            val localByServer = localIds.entries.associate { (local, server) -> server to local }
            val latest = pending.associateBy { it.localId }
            fun overlay(task: BattleTask): BattleTask {
                val local = localByServer[task.id]
                return task.copy(
                    title = (latest[local] ?: latest[task.id])?.title ?: task.title,
                    localId = local,
                    sessionTasks = task.sessionTasks.map(::overlay),
                )
            }
            val canonicalIds = list.items.flattenBattleTasks().mapTo(hashSetOf()) { it.id }
            val drafts = pending.filter { it.expectedTitle == null && serverId(it.localId) !in canonicalIds }
                .map { create ->
                    BattleTaskDto(
                        id = create.localId,
                        title = latest.getValue(create.localId).title,
                        description = "",
                        readyToPlan = false,
                        status = TaskStatus.Open.wire,
                        position = 0,
                        createdAt = create.acceptedAt,
                        updatedAt = create.acceptedAt,
                    ).toModel()
                }
            list.copy(items = list.items.map(::overlay) + drafts, serverNow = serverNow(now))
        }
        val conflicts = operations.filter(BattlePlanRecord::rejected).groupBy { it.localId }.values.map { records ->
            val latest = records.last()
            BattlePlanConflict(latest.operationId, latest.title)
        }
        return BattlePlanSyncView(confirmed?.items.orEmpty(), projected, projects.map { it.toModel() },
            taskTypes.map { it.toModel() }, pending.size, conflicts, acceptedCreate, acceptedRename,
            pending.mapNotNullTo(mutableSetOf()) { serverId(it.localId) })
    }

    fun serverNow(now: Instant): Instant {
        val server = tasks?.let { parseInstant(it.serverNowIso) } ?: return now
        return server.plus(Duration.between(Instant.parse(capturedAt), now))
    }
}

internal data class BattlePlanConflict(val operationId: String, val title: String)

internal data class BattlePlanSyncView(
    val confirmed: List<BattleTask> = emptyList(),
    val tasks: BattleTaskList? = null,
    val projects: List<Project> = emptyList(),
    val taskTypes: List<TaskType> = emptyList(),
    val pending: Int = 0,
    val conflicts: List<BattlePlanConflict> = emptyList(),
    val acceptedCreate: BattlePlanCreateAcceptance? = null,
    val acceptedRename: String? = null,
    val pendingTaskIds: Set<Int> = emptySet(),
) {
    val hasUnresolvedWork get() = pending > 0 || conflicts.isNotEmpty()
}

internal data class BattlePlanSyncHealth(
    val readError: Boolean = false,
    val sendError: Boolean = false,
    val storageError: Boolean = false,
) {
    val message: String? get() = when {
        storageError -> "Could not access Battle Plan storage on this device."
        sendError -> "Task changes are saved on this device. Sync will retry."
        readError -> "Battle Plan could not sync. Check your connection."
        else -> null
    }
}

internal const val BattlePlanPendingMessage = "Wait for this Task to sync before making this change."

internal class BattlePlanSync(
    private val storage: DraftStorage,
    private val api: TimeboxApi,
    private val journal: AssistantTaskJournal,
    private val identity: String,
    private val leaseActive: () -> Boolean,
    val writesEnabled: Boolean,
    private val io: CoroutineDispatcher = Dispatchers.IO,
    private val now: () -> Instant = Instant::now,
    private val pollMillis: Long = 1_000,
) {
    private val lock = Any()
    @Volatile private var disk: BattlePlanDiskState? = null
    private var closed = false
    private val _view = MutableStateFlow(BattlePlanSyncView())
    val view = _view.asStateFlow()
    private val _health = MutableStateFlow(BattlePlanSyncHealth())
    val health = _health.asStateFlow()
    private val refresh = Channel<Unit>(Channel.CONFLATED)
    private val deliver = Channel<Unit>(Channel.CONFLATED)
    private val retryDelivery = AtomicBoolean()

    fun blocksLegacy(ids: Collection<Int>): Boolean {
        if (ids.any { it < 0 }) return true
        val current = disk ?: return ids.isNotEmpty()
        return current.operations.any { it.pending && current.serverId(it.localId) in ids }
    }

    fun requestSnapshot() { refresh.trySend(Unit) }

    fun retry() {
        retryDelivery.set(true)
        refresh.trySend(Unit)
        deliver.trySend(Unit)
    }

    suspend fun enqueueCreate(title: String, operationId: String = newOperationId()): Result<Int> = attempt {
        journal.admitLocal(identity, emptyList()) {
            transaction {
                val current = load()
                current.acceptedCreate?.takeIf { it.operationId == operationId }?.let { return@transaction it.localId }
                checkWritable(current)
                val id = current.nextLocalId
                val operation = BattlePlanRecord(operationId, id, title, null, now().toString())
                commit(current.copy(nextLocalId = id - 1, operations = current.operations + operation,
                    acceptedCreate = BattlePlanCreateAcceptance(operationId, id)))
                id
            }
        }.also { deliver.trySend(Unit) }
    }

    suspend fun enqueueRename(
        task: BattleTask,
        observedTitle: String,
        title: String,
        operationId: String = newOperationId(),
    ): Result<Unit> = attempt {
        val serverId = disk?.serverId(task.navigationId) ?: task.id
        journal.admitLocal(identity, listOf(serverId)) {
            transaction {
                val current = load()
                if (current.acceptedRename == operationId) return@transaction
                checkWritable(current)
                check(task.recurringTemplateId == null && task.parentId == null)
                val id = task.navigationId
                val operation = BattlePlanRecord(operationId, id, title, observedTitle, now().toString())
                commit(current.copy(operations = current.operations + operation, acceptedRename = operationId))
            }
        }.also { deliver.trySend(Unit) }
    }

    suspend fun discardConflict(operationId: String): Result<Unit> = attempt {
        transaction {
            val current = checkNotNull(disk)
            val conflict = current.operations.firstOrNull { it.operationId == operationId && it.rejected }
                ?: return@transaction
            commit(current.copy(operations = current.operations.filterNot { it.localId == conflict.localId && it.rejected }))
        }
    }

    suspend fun foreground(resumed: StateFlow<Boolean> = MutableStateFlow(true)): Unit = coroutineScope {
        launch(io) { resumed.collectLatest { if (it) pollSnapshots() } }
        launch(io) { deliverCommands(resumed) }
    }

    private suspend fun pollSnapshots() {
        var forceFull = true
        var failures = 0
        while (currentCoroutineContext().isActive) {
            val result = attempt { syncSnapshot(forceFull) }
            _health.update { it.copy(readError = result.isFailure) }
            forceFull = forceFull && result.isFailure
            failures = if (result.isSuccess) 0 else failures + 1
            if (failures == 0) {
                val waiting = attempt { awaitChanges() }
                if (waiting.isFailure) failures++
            }
            if (failures > 0) withTimeoutOrNull(backoff(failures)) { refresh.receive() }
        }
    }

    private suspend fun awaitChanges() = coroutineScope {
        val revision = checkNotNull(disk?.revision)
        val wake = async { api.battlePlanChanges(revision) }
        try {
            select<Unit> {
                refresh.onReceive { }
                wake.onAwait { }
            }
        } finally {
            wake.cancel()
        }
    }

    suspend fun eraseForSignOut(discard: Boolean): Result<Unit> = attempt {
        transaction {
            if (!discard) {
                load()
                check(!_view.value.hasUnresolvedWork) { "Battle Plan changes still need to sync or be discarded." }
            }
            erase()
        }
    }

    fun eraseRevokedAccount() = synchronized(lock) { erase() }

    private fun erase() {
        accessStorage { storage.clear() }
        closed = true
        disk = null
        _view.value = BattlePlanSyncView()
    }

    private suspend fun syncSnapshot(forceFull: Boolean) {
        val current = transaction { load() }
        val clientNow = now()
        val age = current.capturedAt?.let { Duration.between(Instant.parse(it), clientNow) }
        val crossedDate = current.tasks?.let {
            val zone = ZoneId.of(it.timezone)
            current.serverNow(clientNow).atZone(zone).toLocalDate() != current.serverNow(Instant.parse(current.capturedAt)).atZone(zone).toLocalDate()
        } ?: true
        val checkpoint = current.revision.takeUnless {
            forceFull || crossedDate || age == null || age.isNegative || age.seconds >= 60
        }
        val ids = current.operations.filter { it.pending && it.receipt == null }.map(BattlePlanRecord::operationId)
        val reply = try {
            api.battlePlanSnapshot(battlePlanSnapshotRequest(checkpoint, ids))
        } catch (error: HttpException) {
            if (checkpoint == null || error.code() !in setOf(409, 410)) throw error
            api.battlePlanSnapshot(battlePlanSnapshotRequest(null, ids))
        }
        currentCoroutineContext().ensureActive()
        transaction {
            val before = checkNotNull(disk)
            if (before.revision != null && reply.revision < before.revision) return@transaction
            if (reply.tasks != null && before.operations.any {
                    it.pending && it.expectedTitle == null && it.receipt == null && it.operationId !in ids
                }) {
                requestSnapshot()
                return@transaction
            }
            commitSnapshot(before, reply)
        }
        deliver.trySend(Unit)
    }

    private fun commitSnapshot(before: BattlePlanDiskState, reply: BattlePlanSnapshotDto) {
        check(reply.revision >= 0 && (reply.tasks != null || reply.revision == before.revision))
        check(reply.receipts.all { it.revision <= reply.revision })
        val next = before.copy(
            revision = reply.revision,
            admissions = reply.writesEnabled,
            tasks = reply.tasks ?: before.tasks,
            projects = reply.projects,
            taskTypes = reply.taskTypes,
            capturedAt = if (reply.tasks != null) now().toString() else before.capturedAt,
        ).mergeReceipts(reply.receipts)
        commit(next)
    }

    private suspend fun deliverCommands(resumed: StateFlow<Boolean>) {
        val failures = mutableMapOf<String, Pair<Int, Instant>>()
        while (currentCoroutineContext().isActive) {
            if (!resumed.value) resumed.first { it }
            if (retryDelivery.getAndSet(false)) failures.clear()
            val result = attempt {
                transaction {
                    val current = load()
                    val next = current.operations.filter { it.pending && it.receipt == null }
                        .distinctBy { it.localId }
                        .firstOrNull {
                            (it.expectedTitle == null || current.serverId(it.localId) != null) &&
                                failures[it.operationId]?.second?.isAfter(now()) != true
                        } ?: return@transaction null
                    next.command ?: BattlePlanCommand(next.operationId, next.title,
                        next.expectedTitle?.let { checkNotNull(current.serverId(next.localId)) }, next.expectedTitle)
                }
            }
            val command = result.getOrNull()
            if (command == null) {
                _health.update { it.copy(sendError = failures.isNotEmpty()) }
                if (failures.isEmpty() && result.isSuccess) deliver.receive()
                else withTimeoutOrNull(pollMillis) { deliver.receive() }
                val live = disk?.operations.orEmpty().filter { it.pending && it.receipt == null }
                failures.keys.retainAll(live.mapTo(hashSetOf(), BattlePlanRecord::operationId))
                continue
            }
            if (!resumed.value) continue
            val sent = attempt {
                val receipt = try {
                    api.battlePlanCommand(command.toRequest())
                } catch (error: HttpException) {
                    if (error.code() !in setOf(409, 422)) throw error
                    currentCoroutineContext().ensureActive()
                    transaction { commit(checkNotNull(disk).reject(command.operationId)) }
                    null
                }
                if (receipt != null) {
                    check(receipt.operationId == command.operationId)
                    currentCoroutineContext().ensureActive()
                    transaction { commit(checkNotNull(disk).mergeReceipts(listOf(receipt))) }
                }
            }
            if (sent.isFailure) {
                val count = (failures[command.operationId]?.first ?: 0) + 1
                failures[command.operationId] = count to now().plusMillis(backoff(count))
            } else {
                failures.remove(command.operationId)
            }
            _health.update { it.copy(sendError = failures.isNotEmpty()) }
            requestSnapshot()
        }
    }

    private fun checkWritable(current: BattlePlanDiskState) {
        check(writesEnabled && current.admissions) { "Local Battle Plan edits are paused while saved changes sync." }
        check(current.operations.size < 4096) { "Sync or review saved changes before adding more." }
        check(current.tasks != null) { "Sync Battle Plan before editing." }
    }

    private fun load(): BattlePlanDiskState = disk ?: accessStorage {
        val saved = storage.load()?.let { Json.decodeFromString<BattlePlanDiskState>(it) } ?: BattlePlanDiskState()
        val projection = saved.project(now())
        disk = saved
        _view.value = projection
        saved
    }

    private fun commit(next: BattlePlanDiskState) {
        if (next == disk) return
        val projection = next.project(now())
        accessStorage {
            if (storage is BattlePlanDatabase) {
                val confirmed = if (disk?.tasks !== next.tasks || disk?.projects != next.projects ||
                    disk?.taskTypes != next.taskTypes || disk?.capturedAt != next.capturedAt) {
                    Json.encodeToString(BattlePlanDiskState(next.revision, next.tasks, next.projects, next.taskTypes, next.capturedAt))
                } else null
                storage.commit(confirmed, Json.encodeToString(next.copy(
                    tasks = null, projects = emptyList(), taskTypes = emptyList(), capturedAt = null)))
            } else storage.save(Json.encodeToString(next))
        }
        disk = next
        _view.value = projection
    }

    private fun <T> accessStorage(block: () -> T): T = try {
        block().also { _health.update { it.copy(storageError = false) } }
    } catch (error: Exception) {
        _health.update { it.copy(storageError = true) }
        throw IllegalStateException("Could not save or read Battle Plan changes on this device.", error)
    }

    private inline fun <T> transaction(block: () -> T): T = synchronized(lock) {
        check(!closed && leaseActive()) { "This Timebox account is no longer active." }
        block()
    }

    private suspend fun <T> attempt(block: suspend () -> T): Result<T> = withContext(io) {
        try {
            currentCoroutineContext().ensureActive()
            Result.success(block())
        } catch (error: CancellationException) {
            throw error
        } catch (error: Exception) {
            Result.failure(error)
        }
    }

    private fun backoff(failures: Int): Long =
        (pollMillis * (1L shl failures.coerceAtMost(5))).coerceAtMost(30_000) + Random.nextLong(250)

    private fun newOperationId() = UUID.randomUUID().toString()
}
