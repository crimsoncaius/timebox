package com.timebox.android.ui.readiness

import com.timebox.android.data.BattleTask
import com.timebox.android.data.BattleTaskPatch
import com.timebox.android.data.TaskStatus
import com.timebox.android.data.TimeboxRepository
import com.timebox.android.data.flattenBattleTasks
import com.timebox.android.data.remote.PatchField
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

/** Transport boundary for the app-scoped Ready to Plan coordinator. */
internal interface ReadyToPlanTransport {
    suspend fun setReady(taskId: Int, ready: Boolean): Result<BattleTask>
    suspend fun reconcile(taskId: Int): Result<BattleTask?> =
        Result.failure(UnsupportedOperationException("Readiness reconciliation is unavailable"))
}

internal class RepositoryReadyToPlanTransport(
    private val repository: TimeboxRepository,
) : ReadyToPlanTransport {
    override suspend fun setReady(taskId: Int, ready: Boolean): Result<BattleTask> =
        repository.patchBattleTask(
            taskId,
            BattleTaskPatch(readyToPlan = PatchField.of(ready)),
        )

    override suspend fun reconcile(taskId: Int): Result<BattleTask?> =
        repository.listBattleTasks().map { tasks ->
            tasks.items.flattenBattleTasks().firstOrNull { it.id == taskId }
        }
}

private data class ReadinessFailure(val desired: Boolean, val message: String)

private data class ReadinessEntry(
    val task: BattleTask,
    val confirmed: Boolean,
    val desired: Boolean,
    val writing: Boolean = false,
    val failure: ReadinessFailure? = null,
    val removed: Boolean = false,
    val intentVersion: Long = 0,
) {
    fun projection(): BattleTask {
        val pending = writing || desired != confirmed
        if (task.readyToPlan == desired && task.readinessPending == pending &&
            task.readinessFailureMessage == failure?.message) return task
        return task.copy(readyToPlan = desired, readinessPending = pending, readinessFailureMessage = failure?.message)
    }
}

private fun readinessEntry(task: BattleTask, intentVersion: Long = 0): ReadinessEntry =
    ReadinessEntry(
        task = task,
        confirmed = task.readyToPlan,
        desired = task.readyToPlan,
        intentVersion = intentVersion,
    ).normalizedForLifecycle()

private fun ReadinessEntry.normalizedForLifecycle(): ReadinessEntry =
    if (task.status == TaskStatus.Completed) {
        copy(
            task = task.copy(readyToPlan = false),
            confirmed = false,
            desired = false,
            writing = false,
            failure = null,
        )
    } else {
        this
    }

/**
 * Owns the latest readiness choice for every Battle Plan Task in this app process.
 * Screens consume projected Tasks; only this coordinator writes readiness.
 */
class ReadyToPlanCoordinator internal constructor(
    private val transport: ReadyToPlanTransport,
    private val scope: CoroutineScope,
) {
    private val reservations = mutableSetOf<Int>()
    var taskRecoveryBlocked: (Int) -> Boolean = { false }
    internal var battlePlanWriteBlocked: (Int) -> Boolean = { false }
    suspend fun reserveForTask(taskIds: List<Int>) {
        synchronized(this) {
            check(taskIds.none { it in reservations || taskRecoveryBlocked(it) }) { "Task changes need checking in Assistant." }
            reservations.addAll(taskIds.sorted())
            publish()
        }
        try {
            kotlinx.coroutines.withTimeout(30_000) {
                while (synchronized(this@ReadyToPlanCoordinator) { taskIds.any { entries[it]?.writing == true } }) kotlinx.coroutines.delay(25)
                synchronized(this@ReadyToPlanCoordinator) {
                    check(taskIds.none { entries[it]?.failure != null || entries[it]?.let { e -> e.desired != e.confirmed } == true }) {
                        "Retry the failed Ready to Plan choice before confirming Task changes."
                    }
                }
            }
        } catch (error: Throwable) { releaseForTask(taskIds); throw error }
    }
    @Synchronized fun releaseForTask(taskIds: List<Int>) { reservations.removeAll(taskIds.toSet()); publish() }
    private val entries = mutableMapOf<Int, ReadinessEntry>()
    private val _projections = MutableStateFlow<List<BattleTask>>(emptyList())
    val projections: StateFlow<List<BattleTask>> = _projections.asStateFlow()

    @Synchronized
    fun mergeServerTasks(tasks: List<BattleTask>) {
        tasks.flattenBattleTasks().forEach { incoming ->
            val current = entries[incoming.id]
            if (current == null) {
                store(incoming.id, readinessEntry(incoming))
            } else if (incoming === current.task && !current.removed && current.failure == null) {
                // An immutable row already merged by another planner surface.
                return@forEach
            } else if (incoming.version >= current.task.version) {
                val merged = if (current.writing || current.desired != current.confirmed) {
                    current.copy(
                        task = incoming,
                        confirmed = incoming.readyToPlan,
                        removed = false,
                    )
                } else {
                    current.copy(
                        task = incoming,
                        confirmed = incoming.readyToPlan,
                        desired = incoming.readyToPlan,
                        failure = current.failure?.let { failure ->
                            failure.takeUnless { failure.desired == incoming.readyToPlan }
                        },
                        removed = false,
                    )
                }
                store(incoming.id, merged)
            }
        }
        publish()
    }

    @Synchronized
    fun projectTasks(tasks: List<BattleTask>): List<BattleTask> = tasks
        .filterNot { entries[it.id]?.removed == true }
        .map(::projectTree)

    @Synchronized
    fun projectedTask(taskId: Int): BattleTask? = entries[taskId]?.let(::projectEntry)

    @Synchronized
    fun intentVersion(taskId: Int): Long = entries[taskId]?.intentVersion ?: 0

    fun setReady(task: BattleTask, ready: Boolean) {
        submitIntent(task, ready)
    }

    /**
     * Submits the readiness field of a saved multi-field draft at its captured ordering boundary.
     * A choice made after that draft started saving wins and makes this submission a no-op.
     */
    fun setReadyFromDraft(task: BattleTask, ready: Boolean, observedIntentVersion: Long): Boolean {
        return submitIntent(task, ready, observedIntentVersion)
    }

    private fun submitIntent(
        task: BattleTask,
        ready: Boolean,
        expectedIntentVersion: Long? = null,
    ): Boolean {
        var startWorker = false
        synchronized(this) {
            val current = entries[task.id] ?: readinessEntry(task)
            if (task.id in reservations || taskRecoveryBlocked(task.id) || battlePlanWriteBlocked(task.id)) {
                publish()
                return false
            }
            if (
                current.task.status == TaskStatus.Completed ||
                expectedIntentVersion != null && current.intentVersion != expectedIntentVersion
            ) {
                return false
            }
            val updated = current.copy(
                desired = ready,
                failure = null,
                intentVersion = current.intentVersion + 1,
            )
            startWorker = !updated.writing && updated.desired != updated.confirmed
            store(task.id, updated.copy(writing = updated.writing || startWorker))
            publish()
        }
        if (startWorker) scope.launch { persist(task.id) }
        return true
    }

    fun retry(taskId: Int) {
        var startWorker = false
        synchronized(this) {
            val current = entries[taskId] ?: return
            if (taskId in reservations || taskRecoveryBlocked(taskId) || battlePlanWriteBlocked(taskId)) return
            if (current.task.status == TaskStatus.Completed) return
            val failed = current.failure ?: return
            val updated = current.copy(
                desired = failed.desired,
                failure = null,
                intentVersion = current.intentVersion + 1,
            )
            startWorker = !updated.writing && updated.desired != updated.confirmed
            store(taskId, updated.copy(writing = updated.writing || startWorker))
            publish()
        }
        if (startWorker) scope.launch { persist(taskId) }
    }

    private suspend fun persist(taskId: Int) {
        while (true) {
            val target = synchronized(this) { entries[taskId]?.desired } ?: return
            val result = transport.setReady(taskId, target)
            if (result.isFailure) {
                val reconciliation = transport.reconcile(taskId)
                val continueWriting = synchronized(this) {
                    val current = entries[taskId] ?: return@synchronized false
                    if (current.task.status == TaskStatus.Completed) {
                        store(taskId, current)
                        publish()
                        return@synchronized false
                    }
                    val reconciled = reconciliation.getOrNull()
                    var merged = current
                    if (reconciliation.isSuccess) {
                        merged = if (reconciled == null) {
                            current.copy(confirmed = false, removed = true)
                        } else if (reconciled.version >= current.task.version) {
                            current.copy(
                                task = reconciled,
                                confirmed = reconciled.readyToPlan,
                                removed = false,
                            )
                        } else {
                            current
                        }
                    }
                    val latestIntent = merged.desired == target
                    if (merged.task.status == TaskStatus.Completed) {
                        store(taskId, merged)
                        publish()
                        false
                    } else if (!latestIntent) {
                        val keepWriting = merged.desired != merged.confirmed
                        store(taskId, merged.copy(writing = keepWriting))
                        publish()
                        keepWriting
                    } else if (reconciliation.isSuccess && merged.confirmed == target && !merged.removed) {
                        store(
                            taskId,
                            merged.copy(
                                desired = target,
                                writing = false,
                                failure = null,
                            ),
                        )
                        publish()
                        false
                    } else {
                        store(
                            taskId,
                            merged.copy(
                                desired = merged.confirmed,
                                writing = false,
                                failure = ReadinessFailure(
                                    desired = target,
                                    message = if (reconciliation.isSuccess) {
                                        "Ready to Plan was not saved. Retry your latest choice."
                                    } else {
                                        "Ready to Plan could not be confirmed. Retry your latest choice."
                                    },
                                ),
                            ),
                        )
                        publish()
                        false
                    }
                }
                if (!continueWriting) return
                continue
            }
            val continueWriting = synchronized(this) {
                val current = entries[taskId] ?: return@synchronized false
                val saved = result.getOrThrow()
                if (current.task.status == TaskStatus.Completed) {
                    store(taskId, current)
                    publish()
                    return@synchronized false
                }
                if (saved.version < current.task.version) {
                    val latestIntent = current.desired == target
                    val keepWriting = !latestIntent && current.desired != current.confirmed
                    val settled = when {
                        !latestIntent -> current.copy(writing = keepWriting)
                        current.confirmed == target -> current.copy(
                            desired = target,
                            writing = false,
                            failure = null,
                        )
                        else -> current.copy(
                            desired = current.confirmed,
                            writing = false,
                            failure = ReadinessFailure(
                                desired = target,
                                message = "Ready to Plan was not saved. Retry your latest choice.",
                            ),
                        )
                    }
                    store(taskId, settled)
                    publish()
                    return@synchronized keepWriting
                }
                val newestTask = current.task.copy(
                    readyToPlan = saved.readyToPlan,
                    status = saved.status,
                    completedAt = saved.completedAt,
                    completionPrecision = saved.completionPrecision, completionLocalDate = saved.completionLocalDate, completionTimezone = saved.completionTimezone,
                    version = saved.version,
                    archivedAt = saved.archivedAt,
                    deletedAt = saved.deletedAt,
                    updatedAt = saved.updatedAt,
                )
                val lifecycleChanged = saved.status != current.task.status ||
                    saved.completedAt != current.task.completedAt ||
                    saved.archivedAt != current.task.archivedAt ||
                    saved.deletedAt != current.task.deletedAt
                val lifecycleRejected = lifecycleChanged || saved.readyToPlan != target
                if (lifecycleRejected) {
                    store(taskId, readinessEntry(newestTask, current.intentVersion))
                    publish()
                    false
                } else {
                    val confirmed = target
                    val keepWriting = current.desired != confirmed
                    store(
                        taskId,
                        current.copy(
                            task = newestTask,
                            confirmed = confirmed,
                            writing = keepWriting,
                            failure = null,
                        ),
                    )
                    publish()
                    keepWriting
                }
            }
            if (!continueWriting) return
        }
    }

    private fun projectTree(task: BattleTask): BattleTask {
        val entry = entries[task.id]
        val source = if (entry != null && entry.task.version > task.version) entry.task else task
        val readiness = entry?.let(::projectEntry)
        val projection = if (readiness == null || (source.readyToPlan == readiness.readyToPlan &&
            source.readinessPending == readiness.readinessPending &&
            source.readinessFailureMessage == readiness.readinessFailureMessage)) {
            source
        } else {
            source.copy(
                readyToPlan = readiness.readyToPlan,
                readinessPending = readiness.readinessPending,
                readinessFailureMessage = readiness.readinessFailureMessage,
            )
        }
        if (source.sessionTasks.isEmpty()) return projection
        return projection.copy(
            sessionTasks = source.sessionTasks
                .filterNot { entries[it.id]?.removed == true }
                .map(::projectTree),
        )
    }

    private fun projectEntry(entry: ReadinessEntry): BattleTask = entry.projection().let { projection ->
        if (entry.task.id in reservations || taskRecoveryBlocked(entry.task.id)) projection.copy(
            readinessFailureMessage = "Task changes need checking in Assistant before changing Ready to Plan.",
            readinessPending = true,
        ) else projection
    }
    private fun publish() {
        _projections.value = entries.values.map(::projectEntry)
    }

    private fun store(taskId: Int, entry: ReadinessEntry) {
        entries[taskId] = entry.normalizedForLifecycle()
    }
}

internal fun createReadyToPlanCoordinator(
    repository: TimeboxRepository,
    scope: CoroutineScope,
): ReadyToPlanCoordinator = ReadyToPlanCoordinator(
    RepositoryReadyToPlanTransport(repository),
    scope,
)
