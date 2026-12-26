package com.timebox.android.data

import android.content.Context
import android.os.SystemClock
import com.timebox.android.data.remote.*
import java.time.Instant
import java.util.UUID
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.serialization.Serializable
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.contentOrNull

@Serializable data class CheckInPreferences(val enabled: Boolean = true, val thresholdMinutes: Int = 60)
data class CheckInSubmission(val saved: Boolean, val operationId: String? = null, val deviceId: String? = null, val acknowledged: Boolean = false)

internal class CurrentNoteChanged : IllegalStateException("The Current Activity changed. Reopen its notes to edit.")

internal fun ActualBlockDto.matchesNotesTarget(original: ActualBlockDto): Boolean =
    id == original.id && original.endAt == null && endAt == null && startAt == original.startAt && taskId == original.taskId &&
        (taskId != null || (updatedAt == original.updatedAt && taskTypeId == original.taskTypeId &&
            name == original.name && note == original.note && plannedBlockId == original.plannedBlockId))

interface ActivityTransport {
    suspend fun planNow(body: PlanNowRequestDto): ActivitySnapshotDto = error("Update the server to plan from now.")
    suspend fun undoPlanNow(id: String): ActivitySnapshotDto = error("Update the server to undo this plan.")
    suspend fun read(): ActivitySnapshotDto
    suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto
    suspend fun endpoint(): String = "test"
}
class RepositoryActivityTransport(private val repository: TimeboxRepository) : ActivityTransport {
    override suspend fun planNow(body: PlanNowRequestDto) = repository.planNow(body)
    override suspend fun undoPlanNow(id: String) = repository.undoPlanNow(id)
    override suspend fun read() = repository.getActivity()
    override suspend fun execute(command: ActivityCommandDto) = repository.activityCommand(command)
    override suspend fun endpoint() = repository.activityEndpoint()
}
interface ActivityStorage { fun load(): String?; fun save(value: String) }
class AndroidActivityStorage(context: Context) : ActivityStorage {
    private val preferences = context.getSharedPreferences("activity-online-v1", Context.MODE_PRIVATE)
    override fun load() = preferences.getString("journal", null)
    override fun save(value: String) {
        check(preferences.edit().putString("journal", value).commit()) { "Activity storage failed. Change was not saved on this device." }
    }
}
@Serializable private data class ActivityJournal(
    val quickReviews: Map<String, QuickInterpretation> = emptyMap(),
    val planNow: PlanNowRequestDto? = null,
    val planUndoPending: String? = null,
    val undoRestorations: Map<String, SwitchRestore> = emptyMap(),
    val device: String = UUID.randomUUID().toString(), val sequence: Int = 0,
    val checkInPreferences: CheckInPreferences = CheckInPreferences(),
    val dismissedQuestions: Set<String> = emptySet(),
    val lastAction: Long = 0, val endpoint: String? = null,
    val pending: ActivityCommandDto? = null, val snapshot: ActivitySnapshotDto? = null,
    val rejected: ActivityCommandDto? = null,
    val outbox: List<ActivityCommandDto> = emptyList(),
    val rejectedOutbox: List<ActivityCommandDto> = emptyList(),
    val supersededIds: Set<String> = emptySet(),
    val retiredJournal: String? = null,
    val rejectedRecoveryReviewed: Boolean = false,
    val calibration: ActivityCalibrationDto? = null,
)
@Serializable private data class SwitchRestore(val start: String, val records: List<ActualBlockDto>, val provenance: Map<String, String>, val end: String? = null)

// A bounded Quick Tracking Undo still names the synced running block. Never
// detach a Stop from a live transition, running edit or open-ended Undo.
private fun ActivityJournal.independentStop(latest: ActivitySnapshotDto?): ActivityCommandDto? {
    val index = outbox.indexOfFirst { it.kind == ActivityKind.Stop }
    if (index <= 0) return null
    val stop = outbox[index]
    val at = stop.effective.at?.let(::parseActivityInstant) ?: return null
    if (stop.deviceId != device || stop.effective.mode != "instant") return null
    val before = outbox.subList(0, index)
    val undo = before.lastOrNull { it.kind == ActivityKind.UndoSwitch }
    if (stop.predecessorId != undo?.operationId || (undo != null && stop.targetId != null)) return null
    val target = (undo ?: stop).targetId ?: return null
    if (target <= 0 || (latest != null && latest.current?.id != target)) return null
    // A linked Task title or Task Type usage count can change independently.
    val observed = snapshot?.current
    if (observed != null && latest?.current?.copy(task = observed.task, taskType = observed.taskType) != observed) return null
    for (command in before) {
        if (command.deviceId != stop.deviceId || command.sequence >= stop.sequence) return null
        // Automatic check-ins can land between two offline user actions.
        if (command.kind == ActivityKind.CheckIn && command !== before.first()) continue
        val end = when (command.kind) {
            ActivityKind.UndoSwitch -> {
                if (command.targetId != target || command.baseCursor != stop.baseCursor) return null
                undoRestorations[command.operationId]?.end
            }
            ActivityKind.Add, ActivityKind.Edit, ActivityKind.Delete -> {
                if (command.targetId == target || command.effective.mode != "range") return null
                command.effective.end
            }
            else -> return null
        }
        if (end == null || parseActivityInstant(end) > at) return null
    }
    return stop.copy(targetId = target, predecessorId = null, stopIfUnchanged = true)
}

data class ActivitySwitchUndo(val operationId: String, val name: String, val at: String, val kind: ActivityKind = ActivityKind.Switch, val planChange: Boolean = false)
private data class SwitchOpportunity(val offer: ActivitySwitchUndo, val restore: SwitchRestore, val fingerprint: List<List<String?>>)
private const val UnresolvedTaskType = 0
private const val ScopeTypeIndex = 3
private fun switchScope(snapshot: ActivitySnapshotDto, start: String, end: String? = null): List<List<String?>> = snapshot.records
    .filter { (it.endAt == null || parseActivityInstant(it.endAt) > parseActivityInstant(start)) &&
        (end == null || parseActivityInstant(it.startAt) < parseActivityInstant(end)) }
    .map { row -> listOf(snapshot.provenance[row.id.toString()] ?: "baseline:${row.id}",
        parseActivityInstant(row.startAt).toString(), row.endAt?.let { parseActivityInstant(it).toString() }, row.taskTypeId.toString(),
        row.taskId?.toString(), row.plannedBlockId?.toString(), row.name, row.note) }
// A Block Name or new path has no Task Type ID until the server saves it. Take
// the resolved ID only while that same operation still owns the time, so a
// later correction keeps failing the exact comparison.
private fun SwitchOpportunity.withResolvedTypes(confirmed: ActivitySnapshotDto?): SwitchOpportunity {
    if (confirmed == null || fingerprint.none { it[ScopeTypeIndex] == UnresolvedTaskType.toString() }) return this
    return copy(fingerprint = fingerprint.map { row ->
        val source = row.first()
        val saved = if (row[ScopeTypeIndex] != UnresolvedTaskType.toString()) null
            else confirmed.records.find { confirmed.provenance[it.id.toString()] == source }
        val owner = saved?.let { confirmed.coverage.find { piece -> piece.recordId == it.id }?.order?.getOrNull(3)?.content }
        if (saved == null || owner != source) row
        else row.toMutableList().also { it[ScopeTypeIndex] = saved.taskTypeId.toString() }
    })
}
data class ActivityUiState(
    val snapshot: ActivitySnapshotDto? = null, val pending: Boolean = false,
    val busy: Boolean = false, val error: String? = null, val offline: Boolean = false,
    val feedback: String? = null,
    val checkInPreferences: CheckInPreferences = CheckInPreferences(),
    val legacyRecovery: String? = null,
    val rejectedRecovery: String? = null,
    val quickReviews: List<QuickLocalReview> = emptyList(),
    val refreshing: Boolean = false,
    val syncNoticeId: String? = null,
)
/** Confirmed history plus durable local intent. Acknowledgements never restamp intent. */
class ActivityRepository(private val transport: ActivityTransport, private val storage: ActivityStorage,
                         private val wallTime: () -> Long = System::currentTimeMillis,
                         // Keep server time advancing through deep sleep between syncs.
                         private val monotonicTime: () -> Long = SystemClock::elapsedRealtimeNanos,
                         private val retainSnapshot: Boolean = true) {
    var taskRecoveryBlocked: suspend () -> Boolean = { false }
    private var taskReservation: String? = null
    private suspend fun checkTaskRecovery() {
        check(taskReservation == null && !taskRecoveryBlocked()) { "Task changes need checking in Assistant before changing Activity Tracking." }
    }
    suspend fun reserveForTask(submissionId: String) = mutex.withLock {
        checkTaskRecovery()
        taskReservation = submissionId
        try { synchronizeForTask() } catch (error: Throwable) { taskReservation = null; throw error }
    }
    suspend fun releaseForTask(submissionId: String) = mutex.withLock {
        if (taskReservation == submissionId) taskReservation = null
    }
    /** A successful result guarantees confirmed activity and no unresolved journal recovery. */
    suspend fun reconcileTask() = mutex.withLock { synchronizeForTask() }
    private suspend fun synchronizeForTask() {
        checkEndpoint()
        drain()
        check(journal.outbox.isEmpty() && journal.planNow == null && journal.planUndoPending == null &&
            journal.rejected == null && (journal.rejectedOutbox.isEmpty() || journal.rejectedRecoveryReviewed) &&
            journal.retiredJournal == null && legacyRecovery == null) { "Resolve Activity Tracking recovery before confirming Task changes." }
        val snapshot = transport.read()
        check(snapshot.offlineReady) { "Activity Tracking is not ready. Reconnect before confirming." }
        if (newer(snapshot)) {
            val server = parseActivityInstant(snapshot.serverAt).toEpochMilli()
            save(journal.copy(snapshot = snapshot, calibration = ActivityCalibrationDto(snapshot.serverAt, server - wallTime())))
            serverAnchor = server; monotonicAnchor = monotonicTime()
        }
        offline = false
        bootstrappedThisRun = true
        publish()
    }
    private var switchOpportunity: SwitchOpportunity? = null
    private val switchOffers = MutableSharedFlow<ActivitySwitchUndo>(extraBufferCapacity = 1)
    val switchUndoOffers = switchOffers.asSharedFlow()
    private val undone = MutableSharedFlow<String>(extraBufferCapacity = 4)
    /** Operations whose Undo was saved; the change is treated as never having happened. */
    val undoneOperations = undone.asSharedFlow()
    var bootstrappedThisRun = false
        private set
    private var legacyRecovery: String? = null
    suspend fun setLegacyRecovery(value: String?) = mutex.withLock {
        if (legacyRecovery != value) { legacyRecovery = value; publish() }
    }
    suspend fun showLegacyRecoveryNotice() = mutex.withLock {
        feedback = "Work Mode was upgraded. Old local state is retained on this device. Use Day add/edit to correct unsaved time; it will not replay automatically."
        publish()
    }
    private val mutex = Mutex()
    private var journal = ActivityJournal()
    private val mutableState = MutableStateFlow(ActivityUiState())
    val state = mutableState.asStateFlow()
    private var serverAnchor: Long? = null
    private var monotonicAnchor = 0L
    private var storageError: String? = null
    private var offline = false
    private fun errorDetail(error: Exception): String? {
        if (error !is retrofit2.HttpException) return error.message
        return runCatching {
            error.response()?.errorBody()?.string()?.let {
                ApiFactory.json.parseToJsonElement(it).jsonObject["detail"]?.jsonPrimitive?.contentOrNull
            }
        }.getOrNull()?.takeIf { it.isNotBlank() } ?: "Server request failed (HTTP ${error.code()})"
    }
    private var syncNoticeId: String? = null
    private var feedback: String? = null
    init {
        try {
            storage.load()?.let { raw ->
                val fields = ApiFactory.json.parseToJsonElement(raw).jsonObject
                fun retired(value: kotlinx.serialization.json.JsonElement?) =
                    (value as? JsonObject)?.get("kind")?.jsonPrimitive?.contentOrNull == "describe"
                val queueFields = listOf("outbox", "rejectedOutbox")
                if (retired(fields["pending"]) || retired(fields["rejected"]) ||
                    queueFields.any { key -> (fields[key] as? JsonArray)?.any { retired(it) } == true }) {
                    // Keep original bytes, including dependent commands, available for recovery.
                    val cleaned = JsonObject(fields + mapOf("pending" to JsonNull, "rejected" to JsonNull,
                        "outbox" to JsonArray(emptyList()), "rejectedOutbox" to JsonArray(emptyList())))
                    val migrated = ApiFactory.json.decodeFromString<ActivityJournal>(cleaned.toString()).copy(retiredJournal = raw, rejectedRecoveryReviewed = false)
                    save(migrated)
                    feedback = "An obsolete activity change was rejected. Saved changes are available for recovery."
                } else journal = ApiFactory.json.decodeFromString<ActivityJournal>(raw)
            }
            if (!retainSnapshot) journal = journal.copy(snapshot = null)
            journal.pending?.let { journal = journal.copy(outbox = journal.outbox + it, pending = null) }
            publish()
        } catch (error: Exception) { storageError = "Activity storage unavailable: ${error.message}"; publish(storageError) }
    }
    private fun project(): ActivitySnapshotDto? {
        var snapshot = journal.snapshot ?: return null
        journal.outbox.forEach { command ->
            var checkIn = snapshot.checkIn ?: return@forEach
            val event = command.checkIn
            if (event?.action == "observe" && event.observed == "active" && event.generation == checkIn.generation && event.capability in listOf("supported", "approximate") && event.permission == "granted" && event.coverageStart != null && event.coverageEnd != null && parseActivityInstant(event.coverageStart) <= parseActivityInstant(event.coverageEnd) && parseActivityInstant(event.coverageEnd) <= now().plusSeconds(5)) {
                checkIn = checkIn.copy(activeAt = maxOf(parseActivityInstant(event.coverageEnd), checkIn.activeAt?.let(::parseActivityInstant) ?: Instant.MIN).toString())
                snapshot = snapshot.copy(checkIn = checkIn)
            }
            if (event?.action == "candidate" && event.generation == checkIn.generation && event.rearm == checkIn.rearm && checkIn.question == null && event.enabled != false && event.capability in listOf("supported", "approximate") && event.permission == "granted" && event.observed in listOf("idle", "locked") && event.coverageStart != null && event.coverageEnd != null && parseActivityInstant(event.coverageEnd) <= now().plusSeconds(5) && checkIn.armedAt != null) {
                val start = maxOf(parseActivityInstant(event.coverageStart), parseActivityInstant(checkIn.armedAt), checkIn.activeAt?.let(::parseActivityInstant) ?: Instant.MIN)
                if (java.time.Duration.between(start, parseActivityInstant(event.coverageEnd)).toMinutes() >= (event.thresholdMinutes ?: 60))
                    snapshot = snapshot.copy(checkIn = checkIn.copy(question = CheckInQuestionDto("${checkIn.generation}:${checkIn.rearm}", command.actionAt, journal.device, command.operationId)))
            }
            if (event?.action == "confirm" && event.questionId == checkIn.question?.id)
                snapshot = snapshot.copy(checkIn = checkIn.copy(question = null, rearm = checkIn.rearm + 1, armedAt = command.actionAt))
            if (command.kind in listOf(ActivityKind.Start, ActivityKind.Switch, ActivityKind.Stop, ActivityKind.UndoSwitch)) snapshot = snapshot.copy(checkIn = checkIn.copy(question = null, generation = "pending:${command.operationId}", rearm = 0, armedAt = command.actionAt))
        }
        return if (journal.outbox.isNotEmpty()) projectRanges(snapshot.copy(serverAt = now().toString())) else snapshot
    }
    private data class Order(val at: Instant, val device: String, val sequence: Int, val id: String) : Comparable<Order> {
        override fun compareTo(other: Order) = compareValuesBy(this, other, { it.at }, { it.device }, { it.sequence }, { it.id })
    }
    private data class Piece(val start: Instant, val end: Instant, val row: ActualBlockDto?, val order: Order)
    private fun projectRanges(snapshot: ActivitySnapshotDto): ActivitySnapshotDto {
        val provenance = snapshot.provenance.toMutableMap()
        val coverage = snapshot.coverage.ifEmpty { snapshot.records.map { ActivityCoverageDto(it.startAt, it.endAt, it.id, listOf(kotlinx.serialization.json.JsonPrimitive(""), kotlinx.serialization.json.JsonPrimitive(""), kotlinx.serialization.json.JsonPrimitive(0), kotlinx.serialization.json.JsonPrimitive("baseline"))) } }
        var pieces = coverage.map { p -> Piece(parseActivityInstant(p.start), p.end?.let(::parseActivityInstant) ?: Instant.MAX,
            snapshot.records.find { it.id == p.recordId }, Order(p.order[0].content.takeIf { it.isNotEmpty() }?.let(::parseActivityInstant) ?: Instant.MIN,
                p.order[1].content, p.order[2].content.toInt(), p.order[3].content)) }
        journal.outbox.forEach { command ->
            if (command.kind == ActivityKind.CheckIn || command.effective.mode == "server_now") return@forEach
            val at = checkNotNull(command.effective.at)
            val start = parseActivityInstant(at)
            val end = command.effective.end?.let(::parseActivityInstant) ?: Instant.MAX
            val target = pieces.find { p -> p.row != null && command.targetSource != null && (provenance[p.row.id.toString()] ?: "baseline:${p.row.id}") == command.targetSource && p.start == command.targetStartAt?.let(::parseActivityInstant) }?.row
                ?: pieces.find { it.row?.id == command.targetId }?.row
            val order = Order(parseActivityInstant(command.actionAt), command.deviceId, command.sequence, command.operationId)
            if (command.kind == ActivityKind.UndoSwitch) {
                val restore = journal.undoRestorations[command.operationId] ?: return@forEach
                val from = parseActivityInstant(restore.start)
                val until = restore.end?.let(::parseActivityInstant) ?: Instant.MAX
                val boundaries = (pieces.flatMap { listOf(it.start, it.end) } + from + until + restore.records.flatMap { listOf(parseActivityInstant(it.startAt), it.endAt?.let(::parseActivityInstant) ?: Instant.MAX) }).distinct().sorted()
                pieces = boundaries.zipWithNext().mapNotNull { (a, b) ->
                    val previous = pieces.find { it.start <= a && it.end > a }
                    if (a >= from && a < until && (previous == null || order > previous.order)) Piece(a, b,
                        restore.records.find { parseActivityInstant(it.startAt) <= a && (it.endAt == null || parseActivityInstant(it.endAt) > a) }, order)
                    else previous?.copy(start = a, end = b)
                }
                provenance.putAll(restore.provenance)
                return@forEach
            }
            val type = snapshot.taskTypes.find { it.id == command.taskTypeId } ?: TaskTypeDto(command.taskTypeId ?: UnresolvedTaskType, "unspecified")
            val quick = journal.quickReviews[command.operationId]
            val linkedTask = if (quick == null) target?.task else target?.task?.takeIf { it.id == command.taskId } ?: quick.task
            val row = if (command.kind == ActivityKind.Stop || command.kind == ActivityKind.Delete) null else ActualBlockDto(
                if (command.kind == ActivityKind.Edit) target?.id ?: command.targetId!! else -command.sequence, type.id, type,
                startAt = at, endAt = command.effective.end, createdAt = target?.createdAt ?: at, updatedAt = command.actionAt,
                name = command.name, taskId = command.taskId, task = linkedTask, note = command.note,
                plannedBlockId = if (command.kind == ActivityKind.Edit && command.plannedBlockId == null && target?.taskTypeId == command.taskTypeId && target?.taskId == command.taskId) target?.plannedBlockId else command.plannedBlockId)
            if (row != null) provenance[row.id.toString()] = if (command.kind == ActivityKind.Edit) command.targetSource!! else command.operationId
            val oldStart = target?.startAt?.let(::parseActivityInstant) ?: start
            val oldEnd = target?.endAt?.let(::parseActivityInstant) ?: end
            val boundaries = (pieces.flatMap { listOf(it.start, it.end) } + start + end + Instant.MAX).distinct().sorted()
            pieces = boundaries.zipWithNext().mapNotNull { (a, b) ->
                val previous = pieces.find { it.start <= a && it.end > a }
                val inRange = a >= start && a < end
                val removed = command.kind == ActivityKind.Edit && a >= oldStart && a < oldEnd
                if ((inRange || removed) && (previous == null || order > previous.order)) Piece(a, b, if (inRange) row else null, order)
                else previous?.copy(start = a, end = b)
            }
        }
        val merged = mutableListOf<Piece>()
        pieces.forEach { piece ->
            val previous = merged.lastOrNull()
            if (previous != null && previous.end == piece.start && previous.row?.id == piece.row?.id && previous.order == piece.order)
                merged[merged.lastIndex] = previous.copy(end = piece.end)
            else merged += piece
        }
        val records = merged.mapNotNull { p -> p.row?.copy(startAt = p.start.toString(), endAt = if (p.end == Instant.MAX) null else p.end.toString()) }
        return snapshot.copy(records = records, current = records.find { it.endAt == null }, provenance = provenance)
    }
    private fun publish(error: String? = null, busy: Boolean = false) {
        switchOpportunity = switchOpportunity?.withResolvedTypes(journal.snapshot)
        mutableState.value = ActivityUiState(project(), journal.outbox.isNotEmpty() || journal.planNow != null || journal.planUndoPending != null, busy, error, offline, feedback, journal.checkInPreferences, legacyRecovery,
            if (journal.rejectedRecoveryReviewed) null
            else if (journal.retiredJournal != null) ApiFactory.json.encodeToString(journal)
            else journal.rejectedOutbox.takeIf { it.isNotEmpty() }?.let { ApiFactory.json.encodeToString(it) },
            journal.quickReviews.values.mapNotNull { result ->
                when {
                    journal.outbox.any { it.operationId == result.requestId } -> QuickLocalReview(result, false)
                    journal.rejectedOutbox.any { it.operationId == result.requestId } -> QuickLocalReview(result, true)
                    else -> null
                }
            }, syncNoticeId = syncNoticeId)
    }
    private fun ActivityJournal.localConflicts(): Set<String> =
        snapshot?.operationOutcomes?.filterValues {
            it.deviceId == device && it.outcome == ActivityOutcome.Superseded && it.supersededBy != "assistant"
        }?.keys ?: supersededIds

    private fun save(value: ActivityJournal) {
        // Account storage drops the timeline. Preserve the comparison across process restarts.
        val changed = value.snapshot !== journal.snapshot && value.snapshot != null
        val conflicts = if (changed) value.localConflicts() else value.supersededIds
        val previous = if (changed && retainSnapshot) journal.localConflicts() else journal.supersededIds
        val retained = if (retainSnapshot) value else value.copy(snapshot = null, supersededIds = conflicts)
        try { storage.save(ApiFactory.json.encodeToString(retained)) }
        catch (error: Exception) { throw IllegalStateException("Activity storage failed. Change was not saved on this device.", error) }
        if (changed) conflicts.firstOrNull { it !in previous }?.let { syncNoticeId = it }
        journal = if (retainSnapshot) value else value.copy(supersededIds = conflicts)
    }
    private suspend fun checkEndpoint() {
        check(storageError == null) { storageError!! }
        val endpoint = transport.endpoint()
        // A failed first connection can pin the default URL before Settings is saved.
        // Only an unused journal can move; confirmed or recoverable data stays bound.
        val unused = journal.snapshot == null && journal.sequence == 0 && journal.pending == null &&
            journal.outbox.isEmpty() && journal.rejected == null && journal.rejectedOutbox.isEmpty() &&
            journal.retiredJournal == null
        check(journal.endpoint == null || journal.endpoint == endpoint || unused) { "Return to the original activity server to recover this device's recording." }
        if (journal.endpoint != endpoint) save(journal.copy(endpoint = endpoint))
    }
    private fun newer(snapshot: ActivitySnapshotDto): Boolean {
        check(snapshot.protocol == "activity-online-v1") { "Incompatible activity server" }
        val previous = journal.snapshot ?: return true
        return snapshot.cursor > previous.cursor || (snapshot.cursor == previous.cursor && parseActivityInstant(snapshot.serverAt) >= parseActivityInstant(previous.serverAt))
    }
    suspend fun dismissFeedback() = mutex.withLock { feedback = null; publish(state.value.error) }
    suspend fun dismissRejectedRecovery(): Boolean = mutex.withLock {
        try {
            // Acknowledge the notice without deleting recovery data or replaying commands.
            save(journal.copy(rejectedRecoveryReviewed = true))
            publish(state.value.error)
            true
        } catch (error: Exception) {
            publish(errorDetail(error))
            false
        }
    }
    suspend fun dismissSyncNotice(id: String) = mutex.withLock {
        if (syncNoticeId == id) {
            syncNoticeId = null
            publish(state.value.error)
        }
    }
    private fun rejectPending(snapshot: ActivitySnapshotDto? = journal.snapshot): Boolean {
        val stop = journal.independentStop(snapshot)
        save(journal.copy(snapshot = snapshot, undoRestorations = emptyMap(), outbox = listOfNotNull(stop),
            rejectedOutbox = journal.rejectedOutbox + journal.outbox.filterNot { it.operationId == stop?.operationId },
            rejectedRecoveryReviewed = false))
        return stop != null
    }
    private suspend fun drain() {
        drainPlan()
        while (journal.outbox.isNotEmpty()) {
            val command = journal.outbox.first()
            val response = try { transport.execute(command) }
            catch (cancelled: CancellationException) { throw cancelled }
            catch (error: Exception) {
                if (error is retrofit2.HttpException && error.code() == 422) {
                    offline = false
                    if (rejectPending() || command.stopIfUnchanged) continue
                }
                offline = error is java.io.IOException
                throw error
            }
            val ack = checkNotNull(response.acknowledgement) { "Activity acknowledgement missing" }
            check(ack.operationId == command.operationId) { "Activity acknowledgement does not match" }
            val snapshot = if (newer(response)) response else journal.snapshot
            offline = false
            if (ack.outcome == ActivityOutcome.Conflict) {
                if (rejectPending(snapshot)) continue
                error("Activity changed on another device. Pending changes were retained for review.")
            }
            save(journal.copy(snapshot = snapshot, undoRestorations = journal.undoRestorations - command.operationId,
                outbox = journal.outbox.drop(1)))
        }
    }
    private suspend fun drainPlan() {
        val body = journal.planNow
        val undo = journal.planUndoPending
        if (body == null && undo == null) return
        val response = try {
            if (undo != null) transport.undoPlanNow(undo) else transport.planNow(body!!)
        } catch (cancelled: CancellationException) { throw cancelled }
        catch (error: Exception) {
            if (error is retrofit2.HttpException && error.code() in listOf(409, 422)) {
                save(journal.copy(planNow = null, planUndoPending = null))
                runCatching { transport.read() }.getOrNull()?.let { if (newer(it)) save(journal.copy(snapshot = it)) }
            }
            offline = error is java.io.IOException
            throw error
        }
        save(journal.copy(planNow = null, planUndoPending = null, snapshot = if (newer(response)) response else journal.snapshot))
        offline = false
        switchOpportunity = null
        if (body != null && response.planNowUndo != null) {
            val title = body.name?.takeIf { it.isNotBlank() } ?: response.taskTypes.find { it.id == body.taskTypeId }?.name ?: "activity"
            switchOffers.tryEmit(ActivitySwitchUndo("plan:" + body.operationId, title, body.effectiveAt, planChange = true))
        }
    }
    suspend fun planNow(body: PlanNowRequestDto): Boolean = mutex.withLock {
        try {
            checkEndpoint()
            checkTaskRecovery()
            check(!offline && journal.outbox.isEmpty() && journal.planNow == null && journal.planUndoPending == null) { "Connect and sync before changing the plan. Ordinary tracking remains available offline." }
            save(journal.copy(planNow = body))
            publish(busy = true)
            drainPlan()
            publish()
            true
        } catch (cancelled: CancellationException) { publish(); throw cancelled }
        catch (error: Exception) {
            publish(errorDetail(error) ?: "Could not confirm the plan. Retry to check whether it saved.")
            // An unknown result is durable and reconciles using this same Save ID.
            journal.planNow?.operationId == body.operationId
        }
    }
    fun checkInPreferences() = journal.checkInPreferences
    suspend fun setCheckInPreferences(preferences: CheckInPreferences) = mutex.withLock {
        try {
            require(preferences.thresholdMinutes in 15..480) { "Choose 15 to 480 minutes." }
            save(journal.copy(checkInPreferences = preferences)); publish()
        } catch (error: Exception) { publish(errorDetail(error)) }
    }
    fun checkInDismissed(id: String) = id in journal.dismissedQuestions
    suspend fun dismissCheckIn(id: String) = mutex.withLock {
        try { save(journal.copy(dismissedQuestions = journal.dismissedQuestions + id)); publish() }
        catch (error: Exception) { publish(errorDetail(error)) }
    }
    suspend fun checkIn(event: CheckInEventDto): Boolean = submitCheckIn(event).saved
    suspend fun submitCheckIn(event: CheckInEventDto): CheckInSubmission = mutex.withLock {
        var saved = false
        var operationId: String? = null
        var acknowledged = false
        try {
            checkEndpoint()
            checkTaskRecovery()
            val snapshot = checkNotNull(project())
            val prompt = checkNotNull(snapshot.checkIn)
            val calibration = checkNotNull(journal.calibration)
            val millis = maxOf(now().toEpochMilli(), journal.lastAction + 1)
            val at = Instant.ofEpochMilli(millis).toString()
            val command = ActivityCommandDto(UUID.randomUUID().toString(), journal.device, journal.sequence + 1,
                at, calibration, snapshot.cursor, ActivityEffectiveDto("instant", at), snapshot.current?.id,
                ActivityKind.CheckIn, checkIn = event.copy(enabled = if (event.action == "candidate") journal.checkInPreferences.enabled else event.enabled, thresholdMinutes = if (event.action == "candidate") journal.checkInPreferences.thresholdMinutes else event.thresholdMinutes, generation = event.generation ?: prompt.generation, rearm = if (event.generation == null) prompt.rearm else event.rearm))
            save(journal.copy(sequence = command.sequence, lastAction = millis, outbox = journal.outbox + command))
            operationId = command.operationId
            saved = true; publish(); drain(); publish()
            acknowledged = !offline && journal.outbox.none { it.operationId == operationId }
        } catch (cancelled: CancellationException) { publish(); throw cancelled }
        catch (error: Exception) { publish(errorDetail(error)) }
        CheckInSubmission(saved, operationId, journal.device, acknowledged)
    }
    suspend fun reopenCheckIn(id: String) = mutex.withLock {
        if (project()?.checkIn?.question?.id == id) {
            save(journal.copy(dismissedQuestions = journal.dismissedQuestions - id)); publish()
        }
    }
    suspend fun refresh() = mutex.withLock {
        val previous = mutableState.value
        if (previous.snapshot == null || previous.offline || previous.error != null || previous.pending) {
            mutableState.value = previous.copy(refreshing = true)
        }
        try {
            checkEndpoint()
            drain()
            val snapshot = try { transport.read() }
            catch (cancelled: CancellationException) { throw cancelled }
            catch (error: Exception) { offline = error is java.io.IOException; throw error }
            offline = false
            if (newer(snapshot)) {
                val server = parseActivityInstant(snapshot.serverAt).toEpochMilli()
                save(journal.copy(snapshot = snapshot, calibration = ActivityCalibrationDto(snapshot.serverAt, server - wallTime())))
                serverAnchor = server
                monotonicAnchor = monotonicTime()
            }
            bootstrappedThisRun = true
            publish()
        } catch (cancelled: CancellationException) { publish(); throw cancelled }
        catch (error: Exception) { publish(errorDetail(error) ?: "Could not refresh activity") }
    }
    fun now(): Instant = serverAnchor?.let { Instant.ofEpochMilli(it + (monotonicTime() - monotonicAnchor) / 1_000_000) }
        ?: Instant.ofEpochMilli(wallTime() + (journal.calibration?.offsetMs ?: 0))

    // Only a new submission may acquire a reference. Retries keep the saved one.
    suspend fun freshQuickReference(): Instant {
        if (serverAnchor != null) return now()
        val started = monotonicTime()
        refresh()
        val server = checkNotNull(serverAnchor) { "Connect to sync the time, then send the command again." }
        return Instant.ofEpochMilli(server).minusNanos(monotonicAnchor - started)
    }

    fun quickFingerprint(): String = project()?.let { snapshot ->
        snapshot.reportingTimezone + ApiFactory.json.encodeToString(snapshot.records)
    }.orEmpty()

    fun hasQuickOperation(id: String): Boolean = journal.quickReviews.containsKey(id)

    /** Interpretation, local projection and its review metadata share one durable save. */
    suspend fun applyQuick(result: QuickInterpretation, expected: String): String {
        val message = mutex.withLock {
            checkEndpoint()
            checkTaskRecovery()
            if (hasQuickOperation(result.requestId)) return@withLock "Already saved. Check Change History."
            check(expected == quickFingerprint()) { "Activity changed while listening. Retry your command." }
            check(journal.planNow == null && journal.planUndoPending == null) { "Sync the plan change before quick tracking." }
            val snapshot = checkNotNull(project()) { "Connect once to initialize Activity Tracking." }
            check(snapshot.offlineReady && journal.calibration != null) { "Connect once to initialize Activity Tracking." }
            val kind = quickTrackingKind(result, snapshot, now())
                ?: return@withLock if (result.action == "stop") "Nothing was being tracked at that time." else "Already tracking this activity."
            val historical = kind == ActivityKind.Add
            val target = snapshot.current.takeUnless { historical }
            val action = maxOf(now().toEpochMilli(), Instant.parse(result.receivedAt).toEpochMilli(), journal.lastAction + 1)
            val at = Instant.ofEpochMilli(action).toString()
            val edit = kind == ActivityKind.Edit
            val predecessor = journal.outbox.lastOrNull { it.kind in listOf(ActivityKind.Start, ActivityKind.Switch, ActivityKind.Stop, ActivityKind.UndoSwitch) }
            val source = target?.let { snapshot.provenance[it.id.toString()] ?: "baseline:${it.id}" }
            val command = ActivityCommandDto(result.requestId, journal.device, journal.sequence + 1, at,
                journal.calibration!!, journal.snapshot!!.cursor,
                ActivityEffectiveDto(if (edit || historical) "range" else "instant", result.effectiveAt, result.effectiveEnd),
                if (edit || predecessor == null) target?.id else null, kind, result.taskTypeId,
                name = result.blockName, note = if (edit) target?.note else null,
                taskId = result.taskId, plannedBlockId = if (edit) target?.plannedBlockId else null,
                selectionSnapshot = true, predecessorId = if (edit || historical) null else predecessor?.operationId,
                targetSource = if (edit) source else null, targetStartAt = if (edit) target?.startAt else null,
                quickTrackingId = result.requestId)
            save(journal.copy(sequence = command.sequence, lastAction = action, outbox = journal.outbox + command,
                quickReviews = journal.quickReviews + (result.requestId to result)))
            val effective = parseActivityInstant(checkNotNull(result.effectiveAt))
            val from = if (edit) minOf(effective, parseActivityInstant(checkNotNull(target).startAt)) else effective
            val end = result.effectiveEnd?.let(::parseActivityInstant)
            val affected = snapshot.records.filter { (it.endAt == null || parseActivityInstant(it.endAt) > from) &&
                (end == null || parseActivityInstant(it.startAt) < end) }
            val restoreStart = minOf(from, affected.minOfOrNull { parseActivityInstant(it.startAt) } ?: from).toString()
            val restore = SwitchRestore(restoreStart, affected, snapshot.provenance, result.effectiveEnd)
            val typeName = snapshot.taskTypes.find { it.id == result.taskTypeId }?.name
            val label = activityPrimaryIdentity(result.blockName, result.task?.title, typeName)
            val offer = ActivitySwitchUndo(command.operationId, label, checkNotNull(result.effectiveAt), kind)
            switchOpportunity = SwitchOpportunity(offer, restore, switchScope(checkNotNull(project()), restore.start, restore.end))
            publish()
            when (kind) {
                ActivityKind.Stop -> "Stopped tracking"
                ActivityKind.Edit -> "Corrected activity start"
                ActivityKind.Add -> "Recorded $label"
                else -> "Tracking $label"
            }
        }
        refresh()
        check(journal.rejectedOutbox.none { it.operationId == result.requestId }) { "This change could not sync. Check Change History." }
        if (journal.snapshot?.operationOutcomes?.get(result.requestId)?.outcome == ActivityOutcome.Superseded)
            return "Newer activity changed this time. Check Change History."
        return message
    }

    /** Whether the running recording from this Quick request has the submitted type on the server. */
    fun quickTypeSaved(id: String, taskTypeId: Int): Boolean {
        val snapshot = journal.snapshot ?: return false
        val current = snapshot.current ?: return false
        return snapshot.provenance[current.id.toString()] == id && current.taskTypeId == taskTypeId
    }
    fun canUndoQuick(id: String): Boolean {
        val opportunity = switchOpportunity?.withResolvedTypes(journal.snapshot) ?: return false
        val snapshot = project() ?: return false
        return opportunity.offer.operationId == id &&
            journal.rejectedOutbox.none { it.operationId == id } &&
            snapshot.operationOutcomes[id]?.outcome != ActivityOutcome.Superseded &&
            switchScope(snapshot, opportunity.restore.start, opportunity.restore.end) == opportunity.fingerprint
    }
    suspend fun command(kind: ActivityKind, taskTypeId: Int? = null, name: String? = null, retryOnly: Boolean = false, taskId: Int? = null, plan: ActivityPlanDto? = null, effectiveAt: Instant? = null, observedTargetId: Int? = null, assistantProposalId: String? = null, onPersisted: () -> Unit = {}, onOperation: (String) -> Unit = {}, taskTypePath: String? = null): Boolean {
        if (retryOnly) { refresh(); return !state.value.pending && state.value.error == null }
        val requestedAt = now().toEpochMilli()
        val selectedPlan = plan ?: if (kind == ActivityKind.Start && taskId == null && taskTypeId == null && taskTypePath == null && name == null) currentPlan() else null
        val selectedType = selectedPlan?.taskTypeId ?: taskTypeId
        val selectedName = selectedPlan?.name ?: name
        val observed = journal
        val observedCurrent = project()?.current
        val saved = mutex.withLock {
            try {
                checkEndpoint()
            checkTaskRecovery()
                check(journal.planNow == null && journal.planUndoPending == null) { "Reconnect to confirm the plan change before recording another change." }
                val snapshot = checkNotNull(journal.snapshot) { "Connect once to initialize Activity Tracking before recording offline." }
                check(snapshot.offlineReady) { "Connect once to an updated server to initialize Activity Tracking before recording offline." }
                val calibration = checkNotNull(journal.calibration) { "Connect once to initialize Activity Tracking before recording offline." }
                check(journal.outbox.none { it.effective.mode == "server_now" }) { "Reconnect to confirm the previous online change first." }
                val current = project()?.current
                check((kind == ActivityKind.Start) != (current != null)) { "Activity changed. Review the current activity." }
                check(kind != ActivityKind.Switch || selectedType != null || taskTypePath != null || taskId != null || !name.isNullOrBlank()) { "Task Type is required" }
                val latest = project()?.records?.maxOfOrNull { parseActivityInstant(it.endAt ?: it.startAt).toEpochMilli() } ?: 0L
                val action = maxOf(journal.lastAction + 1, latest + 1, requestedAt)
                val at = Instant.ofEpochMilli(action).toString()
                // An earlier Start replaces time from that instant onward, exactly as a switch does.
                if (kind == ActivityKind.Start && effectiveAt != null) check(snapshot.startHistoryReady && effectiveAt.toEpochMilli() <= requestedAt) {
                    if (snapshot.startHistoryReady) "Choose a time no later than now." else "Update the server to start from an earlier time."
                }
                if (observedTargetId != null) check(current != null && observedTargetId == current.id && (effectiveAt == null || (((kind == ActivityKind.Switch && snapshot.switchHistoryReady) || effectiveAt >= parseActivityInstant(current.startAt)) && effectiveAt.toEpochMilli() <= requestedAt))) { "Choose a valid time no later than now. Review the current activity if it changed." }
                val predecessor = journal.outbox.lastOrNull { it.kind in listOf(ActivityKind.Start, ActivityKind.Switch, ActivityKind.Stop, ActivityKind.UndoSwitch) } ?: observed.outbox.lastOrNull { it.kind in listOf(ActivityKind.Start, ActivityKind.Switch, ActivityKind.Stop, ActivityKind.UndoSwitch) }
                val command = ActivityCommandDto(UUID.randomUUID().toString(), journal.device, journal.sequence + 1,
                    at, observed.calibration ?: calibration, observed.snapshot?.cursor ?: snapshot.cursor,
                    ActivityEffectiveDto("instant", effectiveAt?.toString() ?: at), if (predecessor == null) observedCurrent?.id else null,
                    kind, selectedType, selectedName?.trim()?.ifEmpty { null },
                    taskId = selectedPlan?.taskId ?: taskId, plannedBlockId = selectedPlan?.id,
                    note = selectedPlan?.note, selectionSnapshot = true, predecessorId = predecessor?.operationId,
                    assistantProposalId = assistantProposalId, taskTypePath = taskTypePath)
                val before = checkNotNull(project())
                save(journal.copy(sequence = command.sequence, lastAction = action, outbox = journal.outbox + command))
                switchOpportunity = null
                onOperation(command.operationId)
                if ((kind == ActivityKind.Switch && before.switchHistoryReady) || (kind == ActivityKind.Start && effectiveAt != null && before.startHistoryReady)) {
                    val from = parseActivityInstant(command.effective.at!!)
                    val start = minOf(from, before.records.filter { it.endAt == null || parseActivityInstant(it.endAt) > from }.minOfOrNull { parseActivityInstant(it.startAt) } ?: from).toString()
                    val restore = SwitchRestore(start, before.records.filter { it.endAt == null || parseActivityInstant(it.endAt) > parseActivityInstant(start) }, before.provenance)
                    val offer = ActivitySwitchUndo(command.operationId, command.name ?: before.taskTypes.find { it.id == command.taskTypeId }?.name ?: "activity", command.effective.at, kind)
                    switchOpportunity = SwitchOpportunity(offer, restore, switchScope(checkNotNull(project()), start))
                    switchOffers.tryEmit(offer)
                }
                publish()
                true
            } catch (error: Exception) { publish(errorDetail(error) ?: "Could not save activity"); false }
        }
        // The durable projection is already observable while transport is pending.
        if (saved) { onPersisted(); refresh() }
        return saved
    }
    suspend fun undoSwitch(operationId: String, onPersisted: (String) -> Unit = {}): Result<Unit> {
        if (operationId.startsWith("plan:")) return mutex.withLock {
            runCatching {
                checkEndpoint()
            checkTaskRecovery()
                check(!offline && journal.outbox.isEmpty() && journal.planNow == null && journal.planUndoPending == null) { "Connect and sync to undo the plan change." }
                save(journal.copy(planUndoPending = operationId.removePrefix("plan:")))
                drainPlan()
                publish()
            }.onFailure { publish(if (it is Exception) errorDetail(it) else it.message) }
        }
        val result = runCatching {
            mutex.withLock {
                checkEndpoint()
            checkTaskRecovery()
                val opportunity = switchOpportunity?.withResolvedTypes(journal.snapshot)
                val snapshot = project()
                if (opportunity == null || opportunity.offer.operationId != operationId || snapshot == null ||
                    switchScope(snapshot, opportunity.restore.start, opportunity.restore.end) != opportunity.fingerprint ||
                    snapshot.operationOutcomes[operationId]?.outcome == ActivityOutcome.Superseded ||
                    journal.rejectedOutbox.any { it.operationId == operationId }) {
                    throw apiErrorException(409, "{\"detail\":\"The affected activity changed. Undo is no longer available.\"}")
                }
                val action = maxOf(now().toEpochMilli(), journal.lastAction + 1)
                val at = Instant.ofEpochMilli(action).toString()
                val command = ActivityCommandDto(UUID.randomUUID().toString(), journal.device, journal.sequence + 1,
                    at, checkNotNull(journal.calibration), checkNotNull(journal.snapshot).cursor, ActivityEffectiveDto("instant", at), snapshot.current?.id,
                    ActivityKind.UndoSwitch, undoOperationId = operationId)
                save(journal.copy(sequence = command.sequence, lastAction = action, outbox = journal.outbox + command,
                    undoRestorations = journal.undoRestorations + (command.operationId to opportunity.restore)))
                onPersisted(command.operationId)
                switchOpportunity = null
                undone.tryEmit(operationId)
                publish()
            }
        }
        return result
    }
    suspend fun correct(kind: ActivityKind, targetId: Int? = null, startAt: String? = null, endAt: String? = null,
                        taskTypeId: Int? = null, name: String? = null, note: String? = null, taskId: Int? = null,
                        clearName: Boolean = false, clearNote: Boolean = false, runningOnly: Boolean = false,
                        countToward: ActivityPlanDto? = null,
                        /** Add only: the Planned Block the new Actual Block records, as a linked planned/actual pair. */
                        plannedBlockId: Int? = null, assistantProposalId: String? = null, taskTypePath: String? = null): Boolean {
        val saved = mutex.withLock {
            try {
                checkEndpoint()
            checkTaskRecovery()
                check(journal.planNow == null && journal.planUndoPending == null) { "Reconnect to confirm the plan change before recording another change." }
                val snapshot = checkNotNull(project()) { "Connect once to initialize Activity Tracking." }
                check(snapshot.offlineReady && journal.calibration != null) { "Connect once to initialize Activity Tracking." }
                check(kind in listOf(ActivityKind.Add, ActivityKind.Edit, ActivityKind.Delete))
                val target = snapshot.records.find { it.id == targetId }
                val runningEdit = runningOnly && kind == ActivityKind.Edit && target != null && target.endAt == null && snapshot.current?.id == targetId && endAt == null
                check(!runningOnly || runningEdit) { "The activity has changed. Close this sheet and review the current activity." }
                check(countToward == null || (runningEdit && target!!.matchesPlan(countToward))) { "Activity changed. Review the current activity." }
                check(plannedBlockId == null || kind == ActivityKind.Add) { "Only a new Actual Block can record a Planned Block." }
                check(runningEdit || kind == ActivityKind.Add || target?.endAt != null) { "Select an ended Actual Block. Use Switch or Stop for the Current Activity." }
                val start = checkNotNull(if (kind == ActivityKind.Delete) target?.startAt else startAt ?: target?.startAt)
                val end = if (runningEdit) null else checkNotNull(if (kind == ActivityKind.Delete) target?.endAt else endAt ?: target?.endAt)
                val a = parseActivityInstant(start); val b = end?.let(::parseActivityInstant) ?: Instant.MAX
                check(if (runningEdit) a <= now() else a < b && b <= now()) { "Choose a time no later than now and a positive time range." }
                check(kind == ActivityKind.Delete || snapshot.records.none { it.id != targetId && a < (it.endAt?.let(::parseActivityInstant) ?: Instant.MAX) && parseActivityInstant(it.startAt) < b }) { "Activity overlaps recorded time. Adjust the other record first." }
                val action = maxOf(now().toEpochMilli(), journal.lastAction + 1)
                val source = journal.outbox.lastOrNull { it.kind == ActivityKind.Edit && it.targetId == targetId }?.targetSource
                    ?: journal.outbox.find { -it.sequence == targetId }?.operationId ?: snapshot.provenance[targetId.toString()] ?: "baseline:$targetId"
                val command = ActivityCommandDto(UUID.randomUUID().toString(), journal.device, journal.sequence + 1,
                    Instant.ofEpochMilli(action).toString(), journal.calibration!!, journal.snapshot!!.cursor,
                    ActivityEffectiveDto("range", start, end), targetId, kind, taskTypeId ?: target?.taskTypeId,
                    if (clearName) null else name ?: target?.name, taskId = taskId ?: target?.taskId,
                    note = if (clearNote) null else note ?: target?.note, targetSource = if (target != null) source else null,
                    targetStartAt = target?.startAt, plannedBlockId = countToward?.id ?: plannedBlockId,
                    clear_fields = listOfNotNull(if (clearName) "name" else null, if (clearNote) "note" else null),
                    assistantProposalId = assistantProposalId, taskTypePath = taskTypePath)
                save(journal.copy(sequence = command.sequence, lastAction = action, outbox = journal.outbox + command)); publish(); true
            } catch (error: Exception) { publish(errorDetail(error) ?: "Could not save correction"); false }
        }
        if (saved) refresh()
        return saved
    }
    suspend fun moveBoundaryOnline(targetId: Int, at: String, proposalId: String, cursor: Int): Boolean =
        onlineCorrection(ActivityKind.MoveBoundary, targetId, ActivityEffectiveDto("instant", at)) { snapshot, command ->
            check(snapshot.cursor == cursor &&
                snapshot.records.any { it.id == targetId && it.endAt != null }) { "Refresh Day before moving this boundary." }
            command.copy(assistantProposalId = proposalId)
        }.isSuccess

    suspend fun updateCurrentNoteOnline(target: ActualBlockDto, note: String): Result<Unit> =
        onlineCorrection(ActivityKind.Edit, target.id, ActivityEffectiveDto("range", target.startAt)) { snapshot, command ->
            if (target.id <= 0 || target.taskId != null || snapshot.current?.matchesNotesTarget(target) != true)
                throw CurrentNoteChanged()
            command.copy(
                currentNoteOnly = true,
                note = note.takeUnless(String::isBlank),
                targetSource = snapshot.provenance[target.id.toString()] ?: "baseline:${target.id}",
                targetStartAt = target.startAt,
                clear_fields = if (note.isBlank()) listOf("note") else emptyList(),
            )
        }

    private suspend fun onlineCorrection(kind: ActivityKind, targetId: Int, effective: ActivityEffectiveDto,
        build: (ActivitySnapshotDto, ActivityCommandDto) -> ActivityCommandDto): Result<Unit> = mutex.withLock {
        try {
            checkEndpoint()
            checkTaskRecovery()
            check(journal.outbox.isEmpty() && journal.planNow == null && journal.planUndoPending == null) {
                "Reconnect to confirm pending Activity Tracking changes first."
            }
            val snapshot = checkNotNull(journal.snapshot) { "Connect before editing activity." }
            val calibration = checkNotNull(journal.calibration) { "Connect before editing activity." }
            val action = maxOf(now().toEpochMilli(), journal.lastAction + 1)
            val command = build(snapshot, ActivityCommandDto(
                operationId = UUID.randomUUID().toString(),
                deviceId = journal.device,
                sequence = journal.sequence + 1,
                actionAt = Instant.ofEpochMilli(action).toString(),
                calibration = calibration,
                baseCursor = snapshot.cursor,
                effective = effective, targetId = targetId, kind = kind,
            ))
            // A lost reply may still have committed. Never reuse that sequence.
            save(journal.copy(sequence = command.sequence, lastAction = action))
            val response = try {
                transport.execute(command)
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (error: Exception) {
                offline = error is java.io.IOException
                throw error
            }
            val acknowledgement = checkNotNull(response.acknowledgement) { "Activity acknowledgement missing" }
            check(acknowledgement.operationId == command.operationId) { "Activity acknowledgement does not match" }
            val server = parseActivityInstant(response.serverAt).toEpochMilli()
            save(
                journal.copy(
                    snapshot = if (newer(response)) response else snapshot,
                    calibration = ActivityCalibrationDto(response.serverAt, server - wallTime()),
                )
            )
            serverAnchor = server
            monotonicAnchor = monotonicTime()
            offline = false
            val current = journal.snapshot?.current
            if (command.currentNoteOnly && (acknowledgement.outcome != ActivityOutcome.Applied ||
                    current == null || current.id != targetId || current.endAt != null || current.taskId != null ||
                    current.startAt != command.targetStartAt || current.note != command.note)) throw CurrentNoteChanged()
            check(acknowledgement.outcome == ActivityOutcome.Applied) { "Activity changed on another device. Review the current activity." }
            publish()
            Result.success(Unit)
        } catch (cancelled: CancellationException) {
            publish()
            throw cancelled
        } catch (error: Exception) {
            publish(errorDetail(error) ?: "Could not save activity. Reconnect and check Day.")
            Result.failure(error)
        }
    }
    /** Links the matching Current Activity to [plan] without switching, so it stays one continuous Actual Block. */
    suspend fun countTowardPlan(plan: ActivityPlanDto, assistantProposalId: String? = null): Boolean {
        val current = state.value.snapshot?.current ?: return false
        return correct(ActivityKind.Edit, current.id, current.startAt, runningOnly = true, countToward = plan, assistantProposalId = assistantProposalId)
    }
    fun currentPlan(): ActivityPlanDto? = state.value.snapshot?.plans?.find { parseActivityInstant(it.startAt) <= now() && now() < parseActivityInstant(it.endAt) }
    suspend fun trackTask(task: BattleTask): Boolean {
        if (task.id < 0 || task.recurrenceKind == "quota_parent" || task.status == TaskStatus.Completed) return false
        if (state.value.snapshot == null) refresh()
        val type = task.taskTypeId ?: state.value.snapshot?.taskTypes?.find { it.name == "unspecified" }?.id
        val saved = command(if (state.value.snapshot?.current == null) ActivityKind.Start else ActivityKind.Switch, type, task.title, taskId = task.id)
        if (saved) { feedback = "Tracking ${task.title}"; publish(state.value.error) }
        return saved
    }
    suspend fun retry() = refresh()
}

/** A Current Activity that already matches its Planned Block can count toward it without switching. */
fun ActualBlockDto.matchesPlan(plan: ActivityPlanDto): Boolean = taskTypeId == plan.taskTypeId && taskId == plan.taskId
