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
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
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
import kotlinx.serialization.json.*
import com.timebox.android.data.remote.DayDto
import retrofit2.HttpException
import java.time.Duration
import java.time.Instant
import java.time.ZoneId
import java.util.UUID
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.random.Random

@Serializable
internal data class BattlePlanRecord(
    val operationId: String,
    val localId: Int,
    val title: String,
    val expectedTitle: String?,
    val acceptedAt: String,
    val command: BattlePlanCommand? = null,
    val receipt: BattlePlanReceiptDto? = null,
    val rejected: Boolean = false,
    val action: JsonObject? = null,
    val createdIds: List<Int> = emptyList(),
) {
    val pending get() = !rejected
    val scope get() = action?.text("kind").orEmpty().let { kind ->
        when {
            kind.startsWith("type_") -> "type"
            kind.startsWith("project_") -> "project"
            kind.startsWith("block_") || kind == "plan" -> "block"
            else -> "task"
        }
    }
    // Title-only creates predate createdIds.
    fun createdKeys() = if (action == null && expectedTitle == null) listOf(localId) else createdIds
}

/** Values the server chose for a new record. Older servers omit them. */
internal fun BattlePlanReceiptDto.created(index: Int): JsonObject? =
    result?.get("created")?.jsonArray?.getOrNull(index)?.jsonObject

/** A new record's position and inherited Task Type are guesses until its receipt
 * arrives. Replace the guess where a queued edit expects it, up to the first edit
 * that sets the field itself. Never read these from a snapshot, which could hide
 * another device's change. */
private fun List<BattlePlanRecord>.expecting(assigned: Map<Int, JsonObject>): List<BattlePlanRecord> {
    if (assigned.isEmpty()) return this
    val rows = toMutableList()
    fun expected(index: Int) = rows[index].action?.get("expected") as? JsonObject
    fun replace(index: Int, fields: JsonObject) {
        rows[index] = rows[index].copy(action = JsonObject(rows[index].action!! + ("expected" to fields)))
    }
    fun placements(index: Int) = expected(index)?.get("placements")?.jsonArray.orEmpty().map { it.jsonObject }
    for ((id, values) in assigned) {
        values["position"]?.let { position ->
            val index = rows.indices.firstOrNull { i -> rows[i].pending && rows[i].action?.text("kind") == "order" &&
                placements(i).any { it.number("task_id") == id } } ?: return@let
            replace(index, JsonObject(expected(index)!! + ("placements" to JsonArray(placements(index).map {
                if (it.number("task_id") == id) JsonObject(it + ("position" to position)) else it
            }))))
        }
        val type = values["task_type_id"] ?: continue
        for (index in rows.indices) {
            val action = rows[index].action?.takeIf { rows[index].pending && it.number("target") == id } ?: continue
            expected(index)?.takeIf { "task_type_id" in it }?.let { replace(index, JsonObject(it + ("task_type_id" to type))) }
            if ("task_type_id" in action.getValue("values").jsonObject) break
        }
    }
    return rows
}

@Serializable
internal data class BattlePlanCreateAcceptance(val operationId: String, val localId: Int)

@Serializable
internal data class BattlePlanDiskState(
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
    val days: List<DayDto> = emptyList(),
    val recurring: Map<String,List<BattleTaskDto>> = emptyMap(),
    val onlineBlocks: List<Int> = emptyList(),
    val otherIds: Set<Int> = emptySet(),
) {
    fun serverId(localId: Int): Int? = if (localId > 0) localId else localIds[localId]

    fun mergeReceipts(receipts: List<BattlePlanReceiptDto>): BattlePlanDiskState {
        var mappings = localIds
        val assigned = mutableMapOf<Int, JsonObject>()
        val remaining = operations.mapNotNull { operation ->
            val receipt = receipts.firstOrNull { it.operationId == operation.operationId }
                ?: operation.receipt
                ?: return@mapNotNull operation
            check(operation.pending && receipt.taskId > 0 && receipt.revision >= 0)
            check(operation.receipt == null || operation.receipt == receipt)
            // Projection uses these for edits queued after the receipt.
            if (operation.receipt == null) operation.createdKeys().forEachIndexed { index, id ->
                receipt.created(index)?.let { assigned[id] = it }
            }
            if (operation.action != null) {
                val ids = receipt.result?.get("ids")?.jsonArray?.map { it.jsonPrimitive.int } ?: listOf(receipt.taskId)
                if (operation.createdIds.isNotEmpty()) {
                    check(ids.size == operation.createdIds.size && ids.all { it > 0 })
                    mappings = mappings + operation.createdIds.zip(ids)
                }
            } else if (operation.expectedTitle == null) {
                check(mappings[operation.localId]?.let { it == receipt.taskId } ?: (receipt.taskId !in mappings.filterKeys { it !in otherIds }.values))
                mappings = mappings + (operation.localId to receipt.taskId)
            } else {
                check(serverId(operation.localId) == receipt.taskId)
            }
            if (revision != null && receipt.revision <= revision) null else operation.copy(receipt = receipt)
        }
        return copy(localIds = mappings, operations = remaining.expecting(assigned))
    }

    /** Records the edit would change. Merely assigning an existing Project or
     * Task Type doesn't change it. Ordering owns positions, not the Tasks. */
    private fun changes(record: BattlePlanRecord): Set<String> {
        val action = record.action?.resolveIds(localIds)
        fun placed(scope: String) = action?.get("values")?.jsonObject?.get("placements")?.jsonArray.orEmpty()
            .mapNotNullTo(mutableSetOf()) { row -> row.jsonObject.number("task_id")?.let { "$scope:$it" } }
        return when (action?.text("kind")) {
            "order" -> placed("position")
            "project_order" -> setOf("position:projects")
            "archive" -> placed("task")
            else -> (record.createdKeys() + record.localId).mapTo(mutableSetOf()) { "${record.scope}:${serverId(it) ?: it}" }
        }
    }

    /** What must hold for a later edit to make sense. The server checks its
     * expected fields, so other references to existing records can still sync. */
    private fun requirements(record: BattlePlanRecord): Set<String> {
        val parent = record.action?.get("values")?.jsonObject?.number("parent_id")
        return changes(record) + resources(record).filter { ":-" in it } +
            listOfNotNull(parent?.let { "task:${serverId(it) ?: it}" })
    }

    fun resources(record: BattlePlanRecord): Set<String> = buildSet {
        val action = record.action?.resolveIds(localIds)
        val type = record.scope
        fun ref(scope: String, id: Int?) { if (id != null) add("$scope:${serverId(id) ?: id}") }
        ref(type,record.localId)
        record.createdIds.forEach { ref(type,it) }
        action?.text("date")?.let { add("day:$it") }
        for (key in listOf("values","expected")) {
            val data = action?.get(key)?.jsonObject ?: continue
            ref("task",data.number("parent_id"))
            ref("task",data.number("task_id"))
            ref("project",data.number("project_id"))
            ref("type", data.number("task_type_id"))
            data["children"]?.jsonArray?.forEach { ref("type", it.jsonObject.number("task_type_id")) }
            data["ids"]?.jsonArray?.forEach { ref("project",it.jsonPrimitive.int) }
            data["placements"]?.jsonArray?.forEach {
                ref("task",it.jsonObject.number("task_id"))
                ref("type", it.jsonObject.number("task_type_id"))
                it.jsonObject.text("date")?.let { date -> add("day:$date") }
            }
        }
    }

    fun reject(operationId: String): BattlePlanDiskState {
        val index = operations.indexOfFirst { it.operationId == operationId && it.receipt == null && it.pending }
        if (index < 0) return this
        // Beyond this edit's own changes, only records that a rejected edit
        // would have created spread the rejection to later work.
        val failed = changes(operations[index]).toMutableSet()
        return copy(operations = operations.mapIndexed { i, op ->
            if (i == index || i > index && op.pending && op.receipt == null && requirements(op).any { it in failed }) {
                op.createdKeys().mapTo(failed) { "${op.scope}:${serverId(it) ?: it}" }
                op.copy(rejected = true)
            } else op
        })
    }

    fun project(now: Instant, previous: BattlePlanDiskState? = null, view: BattlePlanSyncView? = null): BattlePlanSyncView {
        // Confirmed rows are immutable. Reuse only an equal server row, never
        // a pending overlay. Insertion or reorder simply misses the index.
        val source = tasks?.items.orEmpty()
        val confirmed = if (view != null && tasks === previous?.tasks) view.confirmed else
            source.mapIndexed { index, row ->
                if (view != null && previous?.tasks?.items?.getOrNull(index) == row) view.confirmed[index]
                else row.toModel()
            }
        val pending = operations.filter(BattlePlanRecord::pending)
        val projection = PlannerProjection(this)
        val projected = tasks?.let { list ->
            val items = projection.rows.values.mapIndexed { index, row ->
                val original = confirmed.getOrNull(index)?.takeIf { source[index] === row }
                projection.task(row, original)
            }
            BattleTaskList(items, list.timezone, serverNow(now))
        }
        val conflicts = operations.filter(BattlePlanRecord::rejected).groupBy { it.localId }.values.map { records ->
            val latest = records.last()
            BattlePlanConflict(latest.operationId, records.joinToString("\n") {
                val target = it.action?.number("target") ?: it.localId
                if (it.action == null) it.title else it.review(serverId(target) ?: target, projection.rows.values)
                    ?: "${it.title} — ${it.action.text("kind")} ${it.action["values"]}"
            }, records.any { it.action?.text("kind") == "check" && "title" in it.action["expected"]?.jsonObject.orEmpty() }
                .let { checked -> if (checked) serverId(latest.localId) ?: latest.localId else null })
        }
        return BattlePlanSyncView(confirmed, projected, projection.projects.map { it.toModel() },
            projection.types.map { it.toModel() }, pending.size, conflicts, acceptedCreate, acceptedRename,
            pending.mapNotNullTo(mutableSetOf()) { serverId(it.localId) },
            projection.days, projection.recurring, onlineBlocks, localIds)
    }

    fun serverNow(now: Instant): Instant {
        val server = tasks?.let { parseInstant(it.serverNowIso) } ?: return now
        return server.plus(Duration.between(Instant.parse(capturedAt), now))
    }
}

// A rename is appended after all existing overlays. Keep their order, IDs,
// Days and pending fields. Only the edited top-level row needs a new model.
internal fun BattlePlanSyncView.withRename(
    next: BattlePlanDiskState, rename: BattlePlanRecord, now: Instant,
): BattlePlanSyncView {
    val list = tasks ?: return next.project(now)
    val serverId = next.serverId(rename.localId)
    val index = list.items.indexOfFirst { it.id == (serverId ?: rename.localId) }
    if (index < 0) return next.project(now)
    val items = list.items.toMutableList()
    items[index] = items[index].copy(title = rename.title)
    return copy(
        tasks = list.copy(items = items, serverNow = next.serverNow(now)),
        acceptedRename = rename.operationId, pending = pending + 1,
        pendingTaskIds = if (serverId == null) pendingTaskIds else pendingTaskIds + serverId,
    )
}

private fun BattlePlanDiskState.withWindow(reply: BattlePlanSnapshotDto, captured: Instant): BattlePlanDiskState {
    check(reply.revision >= 0 && (reply.tasks != null || reply.revision == revision))
    check(reply.receipts.all { it.revision <= reply.revision })
    if (reply.tasks == null) return this
    return copy(revision = reply.revision, tasks = reply.tasks, days = reply.days,
        recurring = reply.recurring, onlineBlocks = reply.onlineBlocks, capturedAt = captured.toString())
}

/** The persisted confirmed record. The queue is stored separately. */
internal fun BattlePlanDiskState.confirmedRecord(projects: List<ProjectDto>, taskTypes: List<TaskTypeDto>) =
    BattlePlanDiskState(revision, tasks, projects, taskTypes, capturedAt, days = days, recurring = recurring, onlineBlocks = onlineBlocks)

internal class PreparedWindow(
    val window: BattlePlanDiskState,
    private val projects: List<ProjectDto>,
    private val taskTypes: List<TaskTypeDto>,
    val record: BattlePlanDatabase.PreparedSnapshot,
) {
    fun matches(next: BattlePlanDiskState) = next.revision == window.revision && next.tasks === window.tasks &&
        next.days === window.days && next.recurring === window.recurring && next.onlineBlocks === window.onlineBlocks &&
        next.capturedAt == window.capturedAt && next.projects === projects && next.taskTypes === taskTypes
}

/** Only confirmed state can be a delta base. The server supplies complete
 * membership and order, including rows that left the active window. */
internal fun BattlePlanSnapshotDto.expand(
    previous: BattlePlanDiskState, requestedBase: String?,
): BattlePlanSnapshotDto {
    val patch = delta ?: return this
    require(patch.base == requestedBase && patch.revision == previous.revision && revision > patch.revision)
    val list = requireNotNull(tasks)
    val rows = requireNotNull(previous.tasks).items.associateByTo(mutableMapOf()) { it.id }
    val ids = patch.taskIds.toSet()
    require(ids.size == patch.taskIds.size && ids.all { it > 0 })
    require(list.items.map { it.id }.toSet().size == list.items.size)
    for (row in list.items) {
        require(row.id in ids)
        rows[row.id] = row
    }
    val dates = patch.dayClocks.keys
    require(dates.size == 8 && days.size == recurring.size && days.map { it.date }.toSet() == recurring.keys)
    require(dates.containsAll(recurring.keys))
    val mergedDays = (previous.days + days).associateBy { it.date }
    val occurrences = previous.recurring + recurring
    return copy(
        tasks = list.copy(items = patch.taskIds.map { requireNotNull(rows[it]) }),
        days = patch.dayClocks.map { (date, clock) ->
            val day = requireNotNull(mergedDays[date])
            day.copy(meta = day.meta.copy(serverNowIso = clock))
        },
        recurring = dates.associateWith { requireNotNull(occurrences[it]) },
        delta = null,
    )
}

internal data class BattlePlanConflict(
    val operationId: String, val title: String,
    /** The Subtask whose Focus check was refused. */
    val checkedSubtask: Int? = null,
)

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
    val days: Map<String,DayDto> = emptyMap(),
    val recurring: Map<String,List<BattleTaskDto>> = emptyMap(),
    val onlineBlocks: List<Int> = emptyList(),
    val ids: Map<Int,Int> = emptyMap(),
) {
    val hasUnresolvedWork get() = pending > 0 || conflicts.isNotEmpty()
}

internal data class BattlePlanSyncHealth(
    val readError: Boolean = false,
    val retryingRead: Boolean = false,
    val sendError: Boolean = false,
    val storageError: Boolean = false,
) {
    val message: String? get() = when {
        storageError -> "Could not access task storage on this device."
        sendError -> "Task changes are saved on this device. Sync will retry."
        readError && !retryingRead -> "Tasks could not sync. Check your connection."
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
    // Transient by design. A process restart can always use a full response.
    private var snapshotToken: String? = null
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
        return current.operations.any { op ->
            op.pending && (current.serverId(op.localId) in ids || op.action?.resolveIds(current.localIds)?.let { action ->
                val data = action.getValue("values").jsonObject
                (0 in ids && action.text("kind") in setOf("complete","undo")) ||
                    data.number("parent_id") in ids || data.number("task_id") in ids ||
                    data["placements"]?.jsonArray?.any { it.jsonObject.number("task_id") in ids } == true
            } == true)
        }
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

    suspend fun changeType(input: String, target: Int? = null, observedName: String? = null): Result<TaskType> = attempt {
        val name = requireNotNull(canonicalizeTaskTypePath(input)) { "Enter a Task Type path." }
        require('\u0000' !in name)
        journal.admitLocal(identity, emptyList()) {
            transaction {
                val state = load()
                checkWritable(state)
                val types = view.value.taskTypes
                val root = target?.let { key ->
                    checkNotNull(types.find { it.id == (state.serverId(key) ?: key) }) { "Reopen this Task Type." }
                }
                check(root == null || observedName == null || root.name == observedName) { "This Task Type changed." }
                if (root?.name == name) return@transaction root
                check(types.none { it.name == name }) { "A Task Type with this name already exists." }
                val paths = taskTypePathPrefixes(name).filter { path ->
                    (root == null || path != name) && types.none { it.name == path }
                }
                val action = buildJsonObject {
                    put("kind", if (root == null) "type_create" else "type_edit")
                    putJsonObject("values") {
                        put("name", name)
                        put("paths", JsonArray(paths.map(::JsonPrimitive)))
                    }
                    if (root != null) {
                        require(root.name != "unspecified" && name != "unspecified" && !name.startsWith(root.name + "/"))
                        val children = types.filter { it.name.startsWith(root.name + "/") }
                        check(children.none { child -> types.any { it.name == name + child.name.removePrefix(root.name)
                            && !it.name.startsWith(root.name + "/") } }) { "A Task Type with this path already exists." }
                        put("target", root.id)
                        putJsonObject("expected") {
                            put("name", root.name)
                            put("children", JsonArray(children.map { child -> buildJsonObject {
                                put("name", child.name)
                                put("task_type_id", child.id)
                            } }))
                        }
                    }
                }
                var next = state.nextLocalId
                val created = paths.map { next-- }
                val id = root?.id ?: created.last()
                val op = BattlePlanRecord(newOperationId(), id, name, null, now().toString(),
                    action = action, createdIds = created)
                commit(state.copy(nextLocalId = next, otherIds = state.otherIds + created, operations = state.operations + op))
                view.value.taskTypes.first { it.id == id }
            }
        }.also { deliver.trySend(Unit) }
    }

    suspend fun action(kind: String, values: JsonObject, target: Int? = null, date: String? = null,
                       operation: String = newOperationId(), composer: List<String>? = null,
                       expectedTitle: String? = null): Result<Int> = attempt {
        val taskIds = listOfNotNull(target, values.number("task_id"), values.number("parent_id")) +
            values["placements"]?.jsonArray.orEmpty().mapNotNull { it.jsonObject.number("task_id") }
        journal.admitLocal(identity, if (kind in setOf("complete","undo")) taskIds + 0 else taskIds) {
            transaction {
                val state = load()
                state.acceptedCreate?.takeIf { it.operationId == operation }?.let { return@transaction it.localId }
                checkWritable(state)
                check(state.days.isNotEmpty()) { "Connect to update the planner before editing." }
                val projection = PlannerProjection(state)
                val resolved = values.resolveIds(state.localIds)
                val id = target?.let { state.serverId(it) ?: it }
                val row = projection.rows[id]
                val child = projection.rows.values.flatMap { it.subtasks }.find { it.id == id }
                val project = projection.projects.find { it.id == id }
                val linked = resolved.number("task_id")?.let { task ->
                    projection.rows[task] ?: projection.recurring[date]?.find { it.id == task }
                }
                // Another surface may have reopened the Task since its Undo was offered.
                if (kind == "undo") check(row?.status == "completed") { "This Task is no longer completed." }
                if (kind == "archive") {
                    for (item in resolved.getValue("placements").jsonArray) {
                        val task = projection.rows[item.jsonObject.number("task_id")]
                        check(task?.status == "completed" && task.title == item.jsonObject.text("title")) {
                            "The completed tasks changed. Review them before archiving."
                        }
                    }
                }
                val expected = when (kind) {
                    "edit" -> {
                        val keys = values.keys.toMutableSet()
                        for (group in listOf(setOf("deadline_at","deadline_date"),setOf("is_blocked","blocking_reason")))
                            if (keys.any { it in group }) keys += group
                        (row?.fields() ?: checkNotNull(child).fields()).previous(keys)
                    }
                    "trash" -> row?.fields()?.previous(setOf("title", "status"))
                        ?: checkNotNull(child).fields().previous(setOf("title", "checked"))
                    "check" -> {
                        val seen = checkNotNull(child)
                        check(expectedTitle == null || seen.title == expectedTitle) { SubtaskChangedMessage }
                        seen.fields().previous(if (expectedTitle == null) setOf("checked") else setOf("checked", "title"))
                    }
                    "project_edit" -> checkNotNull(project).fields().previous(setOf("name"))
                    "project_order" -> buildJsonObject { put("ids", JsonArray(projection.projects.map { JsonPrimitive(it.id) })) }
                    "complete", "reopen" -> buildJsonObject {
                        val task = checkNotNull(row)
                        put("status", task.status)
                        put("completed_at", task.completedAt)
                        task.completionGeneration?.let { put("completion_generation", it) }
                    }
                    "order" -> buildJsonObject {
                        put("placements",JsonArray(resolved.getValue("placements").jsonArray.map { p ->
                            val old = checkNotNull(projection.rows[p.jsonObject.number("task_id")])
                            buildJsonObject {
                                put("task_id",old.id); put("position",old.position)
                                put("status",old.status); put("is_blocked",old.isBlocked)
                            }
                        }))
                    }
                    "block_edit","block_delete" -> checkNotNull(projection.days[date]?.timeBlocks?.find { it.id == id })
                        .fields().previous(setOf("start_minute","end_minute","task_type_id","task_id","name","note"))
                    "block_create" -> linked?.fields()?.previous(setOf("ready_to_plan"))
                    else -> null
                }
                val action = buildJsonObject {
                    put("kind",kind); put("target",target); put("date",date); put("values",values)
                    put("timezone",state.tasks?.timezone)
                    if (expected != null) put("expected",expected)
                }
                var next = state.nextLocalId
                val count = when(kind) {
                    "plan" -> values.getValue("placements").jsonArray.size
                    "create","block_create","project_create" -> 1
                    else -> 0
                }
                val created = List(count) { next-- }
                val local = created.firstOrNull() ?: target ?: next--
                val at = now().toString()
                val title = values.text("title") ?: values.text("name") ?: row?.title ?: child?.title ?: date ?: kind
                val records = mutableListOf(BattlePlanRecord(operation,local,title,null,at,action=action,createdIds=created))
                for (name in composer.orEmpty()) {
                    val childId = next--
                    records.add(BattlePlanRecord(newOperationId(),childId,name,null,at,createdIds=listOf(childId),
                        action=buildJsonObject {
                            put("kind","create")
                            putJsonObject("values") { put("parent_id",local); put("title",name) }
                        }))
                }
                check(records.size + state.operations.size <= 4096)
                val updated = state.copy(nextLocalId=next,operations=state.operations+records,
                    otherIds=if (kind == "create") state.otherIds else state.otherIds + created,
                    acceptedCreate=if (composer != null) BattlePlanCreateAcceptance(operation,local) else state.acceptedCreate)
                if (kind == "plan" || kind == "block_create" || kind == "block_edit") {
                    val result = PlannerProjection(updated)
                    val placements = resolved["placements"]?.jsonArray ?: listOf(resolved)
                    placements.forEachIndexed { i, p ->
                        val key = date ?: p.jsonObject.text("date")
                        val day = checkNotNull(result.days[key])
                        val block = day.timeBlocks.single { it.id == (id ?: created[i]) }
                        check(block.startMinute >= 0 && block.endMinute <= 1440 && block.startMinute < block.endMinute &&
                            day.timeBlocks.none { it.id != block.id && it.lane == "planned" &&
                                it.startMinute < block.endMinute && block.startMinute < it.endMinute }) { "Choose an available time." }
                        if (kind == "plan") {
                            val task = projection.recurring[key]?.find { it.id == block.taskId } ?: projection.rows[block.taskId]
                            check(task != null && task.status != "completed" && !task.isBlocked) { "Task is unavailable to plan." }
                        }
                    }
                }
                commit(updated)
                local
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
                val next = current.copy(operations = current.operations + operation, acceptedRename = operationId)
                commit(next, rename = operation)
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
        // Stop long polls on pause, but let an outstanding snapshot finish.
        // Cancelling it on every brief pause can discard every new delta base.
        launch(io) { resumed.collect { if (!it) requestSnapshot() } }
        launch(io) { deliverCommands(resumed) }
        launch(io) { pollSnapshots(resumed) }
    }

    private suspend fun pollSnapshots(resumed: StateFlow<Boolean>) {
        var staged: TransferWindow? = null
        var firstRead = true
        var failures = 0
        while (currentCoroutineContext().isActive) {
            if (!resumed.value) {
                resumed.first { it }
                firstRead = true
                failures = 0
            }
            // A wake arriving during the previous read is covered by the next
            // checkpoint probe. Keep wakes that arrive after the probe starts.
            refresh.tryReceive()
            _health.update { it.copy(retryingRead = it.readError) }
            val result = try {
                attempt { staged = syncSnapshot(firstRead, staged) }
            } catch (cancelled: CancellationException) {
                _health.update { it.copy(retryingRead = false) }
                throw cancelled
            }
            if (result.isFailure) staged = null
            _health.update { it.copy(readError = result.isFailure, retryingRead = false) }
            firstRead = firstRead && result.isFailure
            failures = if (result.isSuccess) 0 else failures + 1
            if (staged != null || !resumed.value) continue
            if (failures == 0) {
                val waiting = attempt { awaitChanges() }
                if (waiting.isFailure) failures++
                // Group title acknowledgements and their Postgres wakeups.
                // Keep creates and structured commands immediate for dependent IDs.
                // This window never extends when more edits arrive.
                val outstanding = disk?.operations.orEmpty()
                if (waiting.isSuccess && outstanding.any { it.pending } &&
                    outstanding.none { it.pending && it.expectedTitle == null }) {
                    delay(400)
                }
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
                check(!_view.value.hasUnresolvedWork) { "Task changes still need to sync or be discarded." }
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

    // A racing admission needs another receipt probe. Keep its server window
    // only for transport, never for display, queue retirement or persistence.
    private data class TransferWindow(val state: BattlePlanDiskState, val token: String)

    private suspend fun syncSnapshot(firstRead: Boolean, staged: TransferWindow?): TransferWindow? {
        val (saved, token) = transaction { load() to snapshotToken }
        val current = staged?.state ?: saved
        val clientNow = now()
        val age = current.capturedAt?.let { Duration.between(Instant.parse(it), clientNow) }
        val crossedDate = current.tasks?.let {
            val zone = ZoneId.of(it.timezone)
            current.serverNow(clientNow).atZone(zone).toLocalDate() != current.serverNow(Instant.parse(current.capturedAt)).atZone(zone).toLocalDate()
        } ?: true
        val checkpoint = current.revision.takeUnless {
            (firstRead && current.days.isEmpty()) || crossedDate || age == null || age.isNegative || age.seconds >= 60
        }
        val ids = saved.operations.filter { it.pending && it.receipt == null }.map(BattlePlanRecord::operationId)
        val base = (staged?.token ?: token).takeIf { checkpoint != null }
        val reply = try {
            val response = api.battlePlanSnapshot(battlePlanSnapshotRequest(checkpoint, ids), base)
            try {
                response.expand(current, base)
            } catch (_: IllegalArgumentException) {
                // A mismatched or incomplete delta must never retire a queued edit.
                api.battlePlanSnapshot(battlePlanSnapshotRequest(null, ids))
            }
        } catch (error: HttpException) {
            if (checkpoint == null || error.code() !in setOf(409, 410)) throw error
            api.battlePlanSnapshot(battlePlanSnapshotRequest(null, ids))
        }
        currentCoroutineContext().ensureActive()
        // Encode and encrypt a changed window before taking the store lock, so
        // local saves never wait for it. Only the atomic write happens under the lock.
        val prepared = if (reply.tasks != null && reply.delta == null && storage is BattlePlanDatabase) {
            val changed = current.withWindow(reply, now())
            PreparedWindow(changed, reply.projects, reply.taskTypes, storage.prepareSnapshot(
                Json.encodeToString(changed.confirmedRecord(reply.projects, reply.taskTypes))))
        } else null
        currentCoroutineContext().ensureActive()
        val retry = transaction {
            val before = checkNotNull(disk)
            if (before.revision != null && reply.revision < before.revision) return@transaction null
            check(reply.delta == null)
            val window = prepared?.window ?: current.withWindow(reply, now())
            if ((reply.tasks != null || staged != null) && before.operations.any {
                    it.pending && it.expectedTitle == null && it.receipt == null && it.operationId !in ids
                }) {
                val nextToken = if (reply.tasks != null) reply.token else staged?.token
                if (nextToken == null) requestSnapshot()
                return@transaction nextToken?.let { TransferWindow(window, it) }
            }
            commit(before.copy(
                revision = window.revision, tasks = window.tasks, days = window.days,
                recurring = window.recurring, onlineBlocks = window.onlineBlocks, capturedAt = window.capturedAt,
                admissions = reply.writesEnabled, projects = reply.projects, taskTypes = reply.taskTypes,
            ).mergeReceipts(reply.receipts), prepared = prepared)
            if (reply.tasks != null) snapshotToken = reply.token
            else if (staged != null) snapshotToken = staged.token
            null
        }
        deliver.trySend(Unit)
        return retry
    }

    private suspend fun deliverCommands(resumed: StateFlow<Boolean>) {
        val failures = mutableMapOf<String, Pair<Int, Instant>>()
        while (currentCoroutineContext().isActive) {
            if (!resumed.value) resumed.first { it }
            if (retryDelivery.getAndSet(false)) failures.clear()
            val result = attempt {
                transaction {
                    val current = load()
                    val seen = mutableSetOf<String>()
                    val next = current.operations.firstOrNull { record ->
                        if (!record.pending || record.receipt != null) return@firstOrNull false
                        val keys = current.resources(record).toMutableSet()
                        if (record.action?.text("kind")?.startsWith("type_") == true) keys.add("catalog:types")
                        val blocked = keys.any { it in seen }
                        seen += keys
                        !blocked && failures[record.operationId]?.second?.isAfter(now()) != true
                    } ?: return@transaction null
                    next.command ?: BattlePlanCommand(next.operationId, next.title,
                        next.expectedTitle?.let { checkNotNull(current.serverId(next.localId)) }, next.expectedTitle, next.action?.resolveIds(current.localIds))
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
                    transaction {
                        val before = checkNotNull(disk)
                        val next = before.mergeReceipts(listOf(receipt))
                        // An acknowledgement alone leaves the overlay intact.
                        // Remapped IDs and retired operations must be projected.
                        commit(next, reproject = next.localIds != before.localIds ||
                            next.operations.size != before.operations.size)
                    }
                }
            }
            if (sent.isFailure) {
                val count = (failures[command.operationId]?.first ?: 0) + 1
                failures[command.operationId] = count to now().plusMillis(backoff(count))
            } else {
                failures.remove(command.operationId)
            }
            _health.update { it.copy(sendError = failures.isNotEmpty()) }
            // A failed or lost reply still needs receipt recovery. A successful
            // reply may already be incorporated by a concurrent snapshot.
            if (sent.isFailure || disk?.operations?.any { it.operationId == command.operationId } == true) {
                requestSnapshot()
            }
        }
    }

    private var onlineWrites = 0

    // Server-confirmed changes may cascade into multiple planner resources.
    // Reserve admission under the same lock as enqueue, never across network I/O.
    suspend fun <T> withDrainedQueue(block: suspend () -> T): T {
        transaction {
            check(load().operations.isEmpty()) { "Sync or review saved changes first." }
            onlineWrites++
        }
        try {
            return block()
        } finally {
            synchronized(lock) { onlineWrites-- }
            requestSnapshot()
        }
    }

    private fun checkWritable(current: BattlePlanDiskState) {
        check(onlineWrites == 0) { "Wait for the current planner change to finish." }
        check(writesEnabled && current.admissions) { "Local task edits are paused while saved changes sync." }
        check(current.operations.size < 4096) { "Sync or review saved changes before adding more." }
        check(current.tasks != null) { "Sync Tasks before editing." }
    }

    // Begin the local read once the lease is admitted, in parallel with UI
    // construction. Foreground sync retries any storage failure under the same lock.
    suspend fun restore() = attempt { transaction { load(); Unit } }

    private fun load(): BattlePlanDiskState = disk ?: accessStorage {
        val persisted = if (storage is BattlePlanDatabase) storage.loadState()
            else storage.load()?.let { Json.decodeFromString<BattlePlanDiskState>(it) }
        val saved = persisted ?: BattlePlanDiskState()
        val projection = saved.project(now())
        disk = saved
        _view.value = projection
        saved
    }

    private fun commit(next: BattlePlanDiskState, reproject: Boolean = true, rename: BattlePlanRecord? = null, prepared: PreparedWindow? = null) {
        if (next == disk) return
        val previous = _view.value
        val projection = when {
            !reproject -> previous
            rename != null -> previous.withRename(next, rename, now())
            else -> next.project(now(), disk, previous)
        }
        accessStorage {
            if (storage is BattlePlanDatabase) {
                val changed = disk?.tasks !== next.tasks || disk?.projects != next.projects ||
                    disk?.taskTypes != next.taskTypes || disk?.capturedAt != next.capturedAt
                // Use the window encrypted outside the lock only if it is exactly the confirmed state committed here.
                val ready = prepared?.takeIf { changed && it.matches(next) }?.record
                val confirmed = if (changed && ready == null) Json.encodeToString(next.confirmedRecord(next.projects, next.taskTypes)) else null
                storage.commit(confirmed, ready, Json.encodeToString(next.copy(
                    tasks = null, projects = emptyList(), taskTypes = emptyList(), capturedAt = null, days=emptyList(), recurring=emptyMap(), onlineBlocks=emptyList())))
            } else storage.save(Json.encodeToString(next))
        }
        disk = next
        _view.value = projection
    }

    private fun <T> accessStorage(block: () -> T): T = try {
        block().also { _health.update { it.copy(storageError = false) } }
    } catch (error: Exception) {
        _health.update { it.copy(storageError = true) }
        throw IllegalStateException("Could not save or read task changes on this device.", error)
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
