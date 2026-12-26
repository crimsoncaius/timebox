package com.timebox.android.ui.battleplan

import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.timebox.android.data.BattleTask
import com.timebox.android.data.BattlePlanPendingMessage
import kotlinx.serialization.json.*
import com.timebox.android.data.BattlePlanSyncView
import com.timebox.android.data.BattleTaskCreate
import com.timebox.android.data.BattleTaskPatch
import com.timebox.android.data.DraftStorage
import com.timebox.android.data.PriorityLevel
import com.timebox.android.data.Project
import com.timebox.android.data.ReportingTime
import com.timebox.android.data.TaskStatus
import com.timebox.android.data.Subtask
import com.timebox.android.data.TaskType
import com.timebox.android.data.TimeboxRepository
import com.timebox.android.data.apiError
import com.timebox.android.data.remote.PatchField
import com.timebox.android.ui.taskcompletion.TaskCompletion
import com.timebox.android.ui.readiness.ReadyToPlanCoordinator
import java.time.Instant
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.LocalTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import kotlinx.coroutines.async
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.ensureActive
import kotlinx.serialization.Serializable
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json

enum class TaskDeadlineMode { None, DateOnly, DateTime }

enum class TaskDetailOperation { SavingChanges, Completing, Reopening }

enum class TaskDraftField { Title, DeadlineDate, DeadlineTime, ReminderDate, ReminderTime }

@Serializable
data class TaskDetailDraft(
    val title: String,
    val description: String,
    val status: TaskStatus,
    val projectId: Int?,
    val taskTypeId: Int?,
    val urgency: PriorityLevel?,
    val importance: PriorityLevel?,
    val deadlineMode: TaskDeadlineMode,
    val deadlineDate: String,
    val deadlineTime: String,
    val reminderEnabled: Boolean,
    val reminderDate: String,
    val reminderTime: String,
    val readyToPlan: Boolean,
    val typeCleared: Boolean = false,
    val pendingTypePath: String? = null,
) : java.io.Serializable

data class TaskDetailRecoveryConflict(
    val draft: TaskDetailDraft,
    val baselineVersion: Int,
    val currentVersion: Int,
)

data class TaskDetailUiState(
    val taskId: Int? = null,
    val loading: Boolean = true,
    val saving: Boolean = false,
    val task: BattleTask? = null,
    val parentTask: BattleTask? = null,
    val projects: List<Project> = emptyList(),
    val taskTypes: List<TaskType> = emptyList(),
    val timezone: String = "UTC",
    val serverNow: Instant = Instant.EPOCH,
    val title: String = "",
    val description: String = "",
    val status: TaskStatus = TaskStatus.Open,
    val projectId: Int? = null,
    val taskTypeId: Int? = null,
    /** The person chose Unset, even if the type was already empty. */
    val typeCleared: Boolean = false,
    val pendingTypePath: String? = null,
    val urgency: PriorityLevel? = null,
    val importance: PriorityLevel? = null,
    val deadlineMode: TaskDeadlineMode = TaskDeadlineMode.None,
    val deadlineDate: String = "",
    val deadlineTime: String = "",
    val reminderEnabled: Boolean = false,
    val reminderDate: String = "",
    val reminderTime: String = "",
    val readyToPlan: Boolean = false,
    val baselineDraft: TaskDetailDraft? = null,
    val editing: Boolean = false,
    val dirty: Boolean = false,
    val operation: TaskDetailOperation? = null,
    val validationError: TaskDraftValidation.Invalid? = null,
    val saveError: String? = null,
    val recoveryConflict: TaskDetailRecoveryConflict? = null,
    val trashed: Boolean = false,
    val confirmTrash: Boolean = false,
    val pendingSubtaskTrash: Subtask? = null,
    val subtaskRename: SubtaskRename? = null,
    val trashUndoTarget: TrashUndoTarget? = null,
    val error: String? = null,
    val message: String? = null,
    val legacyActionsBlocked: Boolean = false,
    val draftOperationId: String? = null,
    val observedTitle: String? = null,
) {
    val isSubtask: Boolean get() = task?.parentId != null
    val subtasks: List<Subtask> get() = task?.subtasks.orEmpty()
}

/** The open Subtask title editor; [saving] and [error] describe its latest save. */
data class SubtaskRename(
    val subtaskId: Int,
    val saving: Boolean = false,
    val error: String? = null,
)

data class TrashUndoTarget(
    val taskId: Int,
    val title: String,
    val leaveTaskDetail: Boolean,
    val operation: String? = null,
)

class TaskDetailViewModel internal constructor(
    private val repository: TimeboxRepository,
    private val taskCompletion: TaskCompletion,
    private val savedStateHandle: SavedStateHandle = SavedStateHandle(),
    private val readinessCoordinator: ReadyToPlanCoordinator? = null,
    private val draftStorage: DraftStorage? = null,
) : ViewModel() {
    private val _state = MutableStateFlow(TaskDetailUiState())
    val state: StateFlow<TaskDetailUiState> = _state.asStateFlow()
    private var clockJob: Job? = null
    private var loadJob: Job? = null
    private var draftAbsentFor: Int? = null

    init {
        repository.battlePlanSync?.let { sync ->
            viewModelScope.launch {
                sync.view.collect { snapshot ->
                    _state.value.taskId?.let { showSnapshot(it, snapshot) }
                }
            }
            viewModelScope.launch {
                sync.health.collect { health ->
                    if (_state.value.taskId != null && sync.view.value.tasks == null && health.message != null) {
                        _state.update { it.copy(loading = false, error = health.message) }
                    }
                }
            }
        }
        readinessCoordinator?.let { coordinator ->
            viewModelScope.launch {
                coordinator.projections.collect {
                    val taskId = _state.value.taskId ?: return@collect
                    val task = _state.value.task ?: return@collect
                    val readiness = coordinator.projectedTask(task.id) ?: return@collect
                    val projected = if (repository.battlePlanSync == null) readiness else task.copy(
                        readyToPlan = readiness.readyToPlan,
                        readinessPending = readiness.readinessPending,
                        readinessFailureMessage = readiness.readinessFailureMessage,
                    )
                    _state.update { current ->
                        if (current.taskId != taskId) return@update current
                        if (current.editing) {
                            current.copy(task = projected)
                        } else {
                            current.copy(
                                task = projected,
                                readyToPlan = projected.readyToPlan,
                                baselineDraft = current.baselineDraft?.copy(
                                    readyToPlan = projected.readyToPlan,
                                ),
                            )
                        }
                    }
                }
            }
        }
    }

    fun load(taskId: Int, showSpinner: Boolean = true) {
        loadJob?.cancel()
        val sync = repository.battlePlanSync
        if (sync != null) {
            val previous = _state.value
            if (previous.taskId != taskId) _state.value = TaskDetailUiState(taskId = taskId)
            if (previous.error != null && sync.view.value.tasks == null) sync.retry()
            showSnapshot(taskId, sync.view.value)
            return
        }
        if (showSpinner || _state.value.taskId != taskId) _state.value = TaskDetailUiState(taskId = taskId)
        loadJob = viewModelScope.launch {
            val tasksDeferred = async { repository.listBattleTasks() }
            val projectsDeferred = async { repository.listProjects() }
            val typesDeferred = async { repository.listTaskTypes() }
            val tasksResult = tasksDeferred.await()
            val projectsResult = projectsDeferred.await()
            val typesResult = typesDeferred.await()
            ensureActive()
            // A refresh cannot discard an edit started while the read was in flight.
            if (_state.value.taskId != taskId || _state.value.dirty) return@launch
            val failure = tasksResult.exceptionOrNull() ?: projectsResult.exceptionOrNull() ?: typesResult.exceptionOrNull()
            val taskList = tasksResult.getOrNull()
            taskList?.let { readinessCoordinator?.mergeServerTasks(it.items) }
            val task = taskList?.items
                ?.let { readinessCoordinator?.projectTasks(it) ?: it }
                ?.findTask(taskId)
            val parent: BattleTask? = null
            if (failure != null || task == null) {
                _state.update {
                    val message = failure?.apiError?.message ?: "Task not found."
                    if (!showSpinner && it.task != null) it.copy(saving = false, saveError = message)
                    else it.copy(loading = false, error = message)
                }
                return@launch
            }
            val resolvedList = tasksResult.getOrThrow()
            val resolvedTask = task
            val zone = runCatching { ZoneId.of(resolvedList.timezone) }.getOrDefault(ZoneId.of("UTC"))
            val baseline = resolvedTask.toTaskDetailDraft(zone)
            val recovery = runCatching { recoverDraft(taskId) }
            val recovered = recovery.getOrNull()
            val matchingRecovery = recovered?.takeIf { it.baselineVersion == resolvedTask.version }
            val recoveryConflict = recovered
                ?.takeIf { it.baselineVersion != resolvedTask.version }
                ?.let { TaskDetailRecoveryConflict(it.draft, it.baselineVersion, resolvedTask.version) }
            val visibleDraft = matchingRecovery?.draft ?: baseline
            _state.value = TaskDetailUiState(
                taskId = taskId,
                loading = false,
                task = resolvedTask,
                parentTask = parent?.takeIf { root -> root.id != resolvedTask.id },
                projects = projectsResult.getOrThrow(),
                taskTypes = typesResult.getOrThrow(),
                timezone = resolvedList.timezone,
                serverNow = resolvedList.serverNow,
                baselineDraft = baseline,
                editing = matchingRecovery != null,
                dirty = visibleDraft.normalized() != baseline.normalized(),
                recoveryConflict = recoveryConflict,
                saveError = "Could not read the saved Task draft on this device.".takeIf { recovery.isFailure },
            ).withDraft(visibleDraft)
            anchorClock(resolvedList.serverNow, resolvedList.timezone)
        }
    }

    private fun showSnapshot(taskId: Int, snapshot: BattlePlanSyncView) {
        val current = _state.value
        if (current.taskId != taskId) return
        val list = snapshot.tasks ?: return
        val task = list.items.findSnapshotTask(taskId)
        if (task == null) {
            _state.value = current.copy(task = null, loading = false, saving = false, error = "Task is no longer in Tasks.")
            return
        }
        // The board and Day reconcile their own lists. Detail needs only the
        // selected Task tree, including its parent for a quota session.
        val root = task.parentId?.let { list.items.findSnapshotTask(it) } ?: task
        repository.rememberBattleTaskParents(listOf(root))
        readinessCoordinator?.mergeServerTasks(listOf(root))
        val readiness = readinessCoordinator?.projectedTask(task.id)
        val projected = readiness?.let {
            task.copy(readyToPlan = it.readyToPlan, readinessPending = it.readinessPending,
                readinessFailureMessage = it.readinessFailureMessage)
        } ?: task
        val zone = ZoneId.of(list.timezone)
        val baseline = projected.toTaskDetailDraft(zone)
        val base = current.copy(
            loading = false, task = projected, projects = snapshot.projects, taskTypes = snapshot.taskTypes,
            timezone = list.timezone, serverNow = list.serverNow, error = null,
            legacyActionsBlocked = repository.battlePlanSync?.blocksLegacy(listOf(task.id)) == true,
        )
        _state.value = when {
            current.editing || current.saving || current.recoveryConflict != null -> base
            current.baselineDraft != null -> base.withDraft(baseline).copy(baselineDraft = baseline)
            else -> {
                val recovery = runCatching { recoverDraft(taskId) }
                val stored = recovery.getOrNull()?.takeUnless { saved ->
                    saved.operationId != null && saved.operationId == snapshot.acceptedRename
                }
                val restored = stored?.takeIf { it.baselineVersion == task.version }?.draft?.withAssignedType(baseline)
                base.withDraft(restored ?: baseline).copy(
                    baselineDraft = baseline, editing = restored != null,
                    draftOperationId = stored?.operationId,
                    observedTitle = stored?.observedTitle,
                    dirty = restored != null && restored.normalized() != baseline.normalized(),
                    recoveryConflict = stored?.takeIf { restored == null }
                        ?.let { TaskDetailRecoveryConflict(it.draft, it.baselineVersion, task.version) },
                    saveError = "Could not read the saved Task draft on this device.".takeIf { recovery.isFailure },
                )
            }
        }
        anchorClock(list.serverNow, list.timezone)
    }

    private fun anchorClock(serverNow: Instant, timezone: String) {
        clockJob?.cancel()
        val anchor = AppClockAnchor(serverNow)
        clockJob = viewModelScope.launch {
            while (true) {
                val current = anchor.current()
                delay(millisUntilNextAppMidnight(current, timezone))
                _state.update { it.copy(serverNow = anchor.current()) }
            }
        }
    }

    fun setTitle(value: String) = edit { copy(title = value) }
    fun setDescription(value: String) = edit { copy(description = value) }
    fun setStatus(value: TaskStatus) {
        if (value == TaskStatus.Completed) return
        edit { copy(status = value) }
    }
    fun setProject(value: Int?) = edit { copy(projectId = value) }
    fun setTaskType(value: Int?) = edit { copy(taskTypeId = value, typeCleared = value == null, pendingTypePath = null) }
    fun createTaskTypeAndChoose(path: String) {
        val current = _state.value
        if (current.saving || current.task?.status == TaskStatus.Completed) return
        viewModelScope.launch {
            repository.createTaskType(path).fold(
                onSuccess = { created ->
                    val types = repository.listTaskTypes().getOrElse { _state.value.taskTypes + created }
                    _state.update { it.copy(taskTypes = types) }
                    saveField(_state.value.toTaskDetailDraft().copy(taskTypeId = created.id, typeCleared = false, pendingTypePath = null))
                },
                onFailure = { cause ->
                    _state.update { it.copy(saveError = cause.apiError.message) }
                },
            )
        }
    }
    fun setUrgency(value: PriorityLevel?) = edit { copy(urgency = value) }
    fun setImportance(value: PriorityLevel?) = edit { copy(importance = value) }
    fun setDeadlineMode(value: TaskDeadlineMode) = edit {
        copy(deadlineMode = value)
    }
    fun setDeadlineDate(value: String) = edit { copy(deadlineDate = value) }
    fun setDeadlineTime(value: String) = edit { copy(deadlineTime = value) }
    fun setReminderEnabled(value: Boolean) = edit { copy(reminderEnabled = value) }
    fun setReminderDate(value: String) = edit { copy(reminderDate = value) }
    fun setReminderTime(value: String) = edit { copy(reminderTime = value) }
    fun setReady(value: Boolean) = edit { copy(readyToPlan = value) }
    fun consumeMessage() = _state.update { it.copy(message = null) }
    fun consumeTrashUndoTarget() = _state.update { it.copy(trashUndoTarget = null) }
    fun requestTrash() = _state.update { it.copy(confirmTrash = true) }
    fun dismissTrash() = _state.update { it.copy(confirmTrash = false) }

    fun startEditing() {
        val current = _state.value
        if (current.task?.status == TaskStatus.Completed || current.saving) return
        _state.update { it.copy(editing = true, validationError = null, saveError = null) }
        persistCurrentDraft()
    }

    fun discardChanges() {
        val current = _state.value
        val baseline = current.baselineDraft ?: return
        if (!clearPersistedDraft(current.taskId)) return
        _state.value = current.withDraft(baseline).copy(
            editing = false,
            dirty = false,
            validationError = null,
            saveError = null,
            recoveryConflict = null,
        )
    }

    fun useLatestTask() {
        val current = _state.value
        val baseline = current.baselineDraft ?: return
        if (!clearPersistedDraft(current.taskId)) return
        _state.value = current.withDraft(baseline).copy(
            editing = false,
            dirty = false,
            recoveryConflict = null,
            validationError = null,
            saveError = null,
        )
    }

    fun restoreRecoveredDraft() {
        val current = _state.value
        val conflict = current.recoveryConflict ?: return
        if (current.task?.status == TaskStatus.Completed) return
        _state.value = current.withDraft(conflict.draft).copy(
            editing = true,
            dirty = conflict.draft.normalized() != current.baselineDraft?.normalized(),
            recoveryConflict = null,
            validationError = null,
            saveError = null,
        )
        persistCurrentDraft()
    }

    fun reopenTask() {
        val current = _state.value
        val task = current.task ?: return
        if (task.status != TaskStatus.Completed || current.saving || current.editing || current.legacyActionsBlocked) return
        _state.update { it.copy(saving = true, operation = TaskDetailOperation.Reopening, message = null) }
        viewModelScope.launch {
            taskCompletion.transition(task.id, task.status, TaskStatus.Open).fold(
                onSuccess = { saved ->
                    acceptSaved(saved)
                    clearPersistedDraft(current.taskId)
                },
                onFailure = {
                    _state.update { it.copy(saving = false, operation = null) }
                    refreshAfterTaskCompletion(task.id)
                },
            )
        }
    }

    fun completeTask() {
        val current = _state.value
        val task = current.task ?: return
        if (task.status == TaskStatus.Completed || current.saving || current.editing || current.legacyActionsBlocked) return
        _state.update { it.copy(saving = true, operation = TaskDetailOperation.Completing, message = null) }
        viewModelScope.launch {
            taskCompletion.transition(task.id, task.status, TaskStatus.Completed).fold(
                onSuccess = { saved ->
                    acceptSaved(saved)
                    clearPersistedDraft(current.taskId)
                },
                onFailure = {
                    _state.update { it.copy(saving = false, operation = null) }
                    refreshAfterTaskCompletion(task.id)
                },
            )
        }
    }

    fun addSubtask(title: String) {
        val parent = _state.value.task?.takeIf { it.parentId == null && it.status != TaskStatus.Completed } ?: return
        if (title.isBlank() || _state.value.saving) return
        _state.update { it.copy(saving = true, saveError = null) }
        viewModelScope.launch {
            repository.battlePlanSync?.let { sync ->
                sync.action("create",buildJsonObject { put("parent_id",parent.id); put("title",title.trim()) })
                    .fold({ _state.update { it.copy(saving=false) } }, { e -> _state.update { it.copy(saving=false,saveError=e.apiError.message) } })
                return@launch
            }
            repository.createBattleTask(BattleTaskCreate(title.trim(), parentId = parent.id)).fold(
                onSuccess = { child ->
                    val current = _state.value.task?.takeIf { it.id == parent.id } ?: return@fold
                    val subtask = Subtask(child.id, parent.id, child.title, false, false, child.position, child.createdAt, child.updatedAt)
                    acceptSaved(current.copy(subtasks = current.subtasks + subtask))
                },
                onFailure = { error -> _state.update { it.copy(saving = false, saveError = error.apiError.message) } },
            )
        }
    }

    fun toggleSubtask(task: Subtask) {
        if (_state.value.saving || _state.value.task?.status == TaskStatus.Completed) return
        val parentTaskId = _state.value.task?.id ?: return
        _state.update { it.copy(message = null, saveError = null) }
        viewModelScope.launch {
            repository.battlePlanSync?.let { sync ->
                sync.action("check",buildJsonObject { put("checked",!task.checked) },task.id)
                    .onFailure { e -> _state.update { it.copy(saveError=e.apiError.message) } }
                return@launch
            }
            val result = if (task.checked) repository.uncheckSubtask(task.id) else repository.checkSubtask(task.id)
            result.fold(
                onSuccess = { saved -> applySubtask(parentTaskId, saved) },
                onFailure = { error -> _state.update { it.copy(saveError = error.apiError.message) } },
            )
        }
    }

    fun startSubtaskRename(subtask: Subtask) {
        val current = _state.value
        if (current.saving || current.dirty || current.task?.status == TaskStatus.Completed) return
        if (current.subtasks.none { it.id == subtask.id }) return
        _state.update { it.copy(subtaskRename = SubtaskRename(subtask.id)) }
    }

    fun dismissSubtaskRename() {
        if (_state.value.subtaskRename?.saving == true) return
        _state.update { it.copy(subtaskRename = null) }
    }

    fun renameSubtask(subtask: Subtask, title: String) {
        val current = _state.value
        val parent = current.task?.takeIf { it.id == subtask.parentTaskId && it.status != TaskStatus.Completed } ?: return
        val trimmed = title.trim()
        if (trimmed.isEmpty() || trimmed.length > SUBTASK_TITLE_MAX_LENGTH || trimmed == subtask.title) return
        if (current.saving || current.dirty || current.subtaskRename?.saving == true) return
        _state.update { it.copy(subtaskRename = SubtaskRename(subtask.id, saving = true), saveError = null, message = null) }
        viewModelScope.launch {
            repository.battlePlanSync?.let { sync ->
                sync.action("edit",buildJsonObject { put("title",trimmed) },subtask.id)
                    .fold({ _state.update { it.copy(subtaskRename=null) } },
                        { e -> _state.update { it.copy(subtaskRename=SubtaskRename(subtask.id,error=e.apiError.message)) } })
                return@launch
            }
            repository.patchBattleTask(subtask.id, BattleTaskPatch(title = PatchField.of(trimmed))).fold(
                onSuccess = { saved ->
                    _state.value.task?.takeIf { it.id == parent.id }?.let { latest ->
                        applySubtasks(latest.copy(subtasks = latest.subtasks.map {
                            if (it.id == saved.id) it.copy(title = saved.title, updatedAt = saved.updatedAt) else it
                        }))
                    }
                    _state.update { it.copy(subtaskRename = null) }
                },
                onFailure = { error ->
                    val rejected = SubtaskRename(subtask.id, error = error.apiError.message)
                    if (error.apiError.statusCode in setOf(404, 422)) refreshAfterRejectedRename(parent.id, rejected)
                    else _state.update { it.copy(subtaskRename = rejected) }
                },
            )
        }
    }

    /** A rejected rename means the Subtask or its Parent Task changed elsewhere, so show their current state. */
    private suspend fun refreshAfterRejectedRename(taskId: Int, rejected: SubtaskRename) {
        val list = repository.listBattleTasks().getOrElse {
            _state.update { it.copy(subtaskRename = rejected) }
            return
        }
        readinessCoordinator?.mergeServerTasks(list.items)
        val task = (readinessCoordinator?.projectTasks(list.items) ?: list.items).findTask(taskId)
        if (task == null) {
            _state.update { it.copy(subtaskRename = null) }
            load(taskId, showSpinner = false)
            return
        }
        acceptSaved(task)
        _state.update { current ->
            if (current.subtasks.any { it.id == rejected.subtaskId }) current.copy(subtaskRename = rejected)
            else current.copy(subtaskRename = null, saveError = rejected.error)
        }
    }

    fun requestSubtaskTrash(task: Subtask) {
        if (_state.value.task?.status == TaskStatus.Completed) return
        _state.update { it.copy(pendingSubtaskTrash = task) }
    }
    fun dismissSubtaskTrash() = _state.update { it.copy(pendingSubtaskTrash = null) }

    fun confirmSubtaskTrash() {
        val task = _state.value.pendingSubtaskTrash ?: return
        val taskId = _state.value.task?.id ?: return
        _state.update { it.copy(pendingSubtaskTrash = null, saveError = null) }
        viewModelScope.launch {
            repository.trashBattleTask(task.id).fold(
                onSuccess = { operation ->
                    val current = _state.value.task?.takeIf { it.id == taskId } ?: return@fold
                    applySubtasks(current.copy(subtasks = current.subtasks.filterNot { it.id == task.id }))
                    _state.update {
                        it.copy(trashUndoTarget = TrashUndoTarget(task.id, task.title, leaveTaskDetail = false, operation = operation))
                    }
                },
                onFailure = { error -> _state.update { it.copy(saveError = error.apiError.message) } },
            )
        }
    }

    fun confirmTrash() {
        val task = _state.value.task ?: return
        if (_state.value.trashed) return
        _state.update { it.copy(confirmTrash = false, saveError = null) }
        viewModelScope.launch {
            repository.trashBattleTask(task.id).fold(
                onSuccess = { operation ->
                    _state.update {
                        it.copy(
                            trashed = true,
                            trashUndoTarget = TrashUndoTarget(task.id, task.title, leaveTaskDetail = true, operation = operation),
                        )
                    }
                },
                onFailure = { error -> _state.update { it.copy(saveError = error.apiError.message) } },
            )
        }
    }

    fun saveField(draft: TaskDetailDraft) = saveField(draft, null)

    fun saveTitle(title: String, observedTitle: String) {
        saveField(_state.value.toTaskDetailDraft().copy(title = title), observedTitle)
    }

    private fun saveField(requested: TaskDetailDraft, observedTitle: String?) {
        val current = _state.value
        // Only a Task's own pending classification can fill an empty type later.
        val draft = if (current.task?.recurrenceKind != null || current.task?.recurringTemplateId != null)
            requested.copy(typeCleared = false) else requested
        if (current.saving || current.task?.status == TaskStatus.Completed || current.recoveryConflict != null) return
        _state.value = current.withDraft(draft).copy(
            editing = true,
            draftOperationId = null,
            observedTitle = observedTitle,
            dirty = draft.normalized() != current.baselineDraft?.normalized(),
            saveError = null,
            validationError = null,
        )
        if (_state.value.dirty) save(persistDraft = true) else discardChanges()
    }

    fun setReadyImmediately(ready: Boolean) {
        val current = _state.value
        val task = current.task ?: return
        if (current.saving || current.dirty || task.status == TaskStatus.Completed) return
        if (repository.battlePlanSync != null && task.recurrenceKind == null) {
            viewModelScope.launch {
                repository.patchBattleTask(task.id,BattleTaskPatch(readyToPlan=PatchField.of(ready)))
                    .onFailure { e -> _state.update { it.copy(saveError=e.apiError.message) } }
            }
            return
        }
        if (repository.battlePlanSync?.blocksLegacy(listOf(task.id)) == true) {
            _state.update { it.copy(saveError = BattlePlanPendingMessage) }
            return
        }
        if (readinessCoordinator != null) readinessCoordinator.setReady(task, ready)
        else saveField(current.toTaskDetailDraft().copy(readyToPlan = ready))
    }

    private fun applySubtask(parentTaskId: Int, saved: Subtask) {
        val current = _state.value.task?.takeIf { it.id == parentTaskId || it.navigationId == parentTaskId } ?: return
        applySubtasks(current.copy(subtasks = current.subtasks.map { if (it.id == saved.id) saved else it }))
    }

    private fun applySubtasks(task: BattleTask) {
        readinessCoordinator?.mergeServerTasks(listOf(task))
        _state.update { current ->
            if (current.taskId != task.id && current.taskId != task.navigationId) current else current.copy(task = task)
        }
    }

    private fun acceptSaved(task: BattleTask) {
        readinessCoordinator?.mergeServerTasks(listOf(task))
        val current = _state.value
        val localId = task.localId ?: current.task?.takeIf { it.id == task.id }?.localId
        if (current.taskId != task.id && current.taskId != localId) return
        val projected = if (repository.battlePlanSync != null) task.copy(localId = localId)
        else readinessCoordinator?.projectedTask(task.id) ?: task
        val zone = runCatching { ZoneId.of(current.timezone) }.getOrDefault(ZoneId.of("UTC"))
        val baseline = projected.toTaskDetailDraft(zone)
        _state.value = current.withDraft(baseline).copy(task = projected, baselineDraft = baseline,
            saving = false, editing = false, dirty = false, operation = null, saveError = null, validationError = null)
    }

    fun save() = save(persistDraft = false)

    private fun save(persistDraft: Boolean) {
        val current = _state.value
        val original = current.task ?: return
        val baseline = current.baselineDraft ?: return
        if (!current.editing || !current.dirty || current.saving) return
        val parsed = validateTaskDraft(current)
        if (parsed is TaskDraftValidation.Invalid) {
            if (persistDraft) persistCurrentDraft()
            _state.update { it.copy(validationError = parsed, saveError = null) }
            return
        }
        parsed as TaskDraftValidation.Valid
        val draft = current.toTaskDetailDraft().normalized()
        val normalizedBaseline = baseline.normalized()
        val sync = repository.battlePlanSync
        if (sync != null && original.recurringTemplateId == null && !current.isSubtask &&
            draft.title != normalizedBaseline.title && draft.copy(title = normalizedBaseline.title) == normalizedBaseline
        ) {
            val operationId = current.draftOperationId ?: java.util.UUID.randomUUID().toString()
            val renameDraft = current.copy(draftOperationId = operationId)
            val mayHaveDraft = current.taskId == null || draftAbsentFor != current.taskId
            _state.value = renameDraft
            if (mayHaveDraft && !persistCurrentDraft()) return
            _state.update { it.copy(saving = true, validationError = null, saveError = null) }
            viewModelScope.launch {
                sync.enqueueRename(original, current.observedTitle ?: baseline.title, draft.title, operationId).fold(
                    onSuccess = {
                        val routeId = current.taskId ?: return@fold
                        if (_state.value.taskId != routeId) return@fold
                        _state.update { it.copy(editing = false, saving = false, dirty = false, draftOperationId = null, observedTitle = null) }
                        showSnapshot(routeId, sync.view.value)
                        if (mayHaveDraft) clearPersistedDraft(routeId)
                    },
                    onFailure = { failure ->
                        if (_state.value.taskId == current.taskId) {
                            _state.update { it.copy(saving = false, saveError = failure.apiError.message) }
                            if (!mayHaveDraft) persistCurrentDraft(renameDraft)
                        }
                    },
                )
            }
            return
        }
        if (persistDraft) persistCurrentDraft()
        if (original.recurrenceKind != null && sync?.blocksLegacy(listOf(original.id)) == true) {
            _state.update { it.copy(saveError = BattlePlanPendingMessage) }
            return
        }
        val local = sync != null && original.recurrenceKind == null && sync.view.value.days.isNotEmpty()
        if (local) {
            val latest = original.toTaskDetailDraft(ZoneId.of(current.timezone)).normalized()
            if (latest != normalizedBaseline) {
                _state.update { it.copy(saveError="Task changed. Reopen it to review the latest fields.") }
                return
            }
        }
        val readinessBoundary = readinessCoordinator?.intentVersion(original.id)
        val nonReadinessChanged = draft.copy(readyToPlan = normalizedBaseline.readyToPlan) != normalizedBaseline
        _state.update {
            it.copy(
                saving = true,
                operation = TaskDetailOperation.SavingChanges,
                validationError = null,
                saveError = null,
                message = null,
            )
        }
        viewModelScope.launch {
            val patch = BattleTaskPatch(
                    title = draft.title.changedFrom(normalizedBaseline.title),
                    description = draft.description.changedFrom(normalizedBaseline.description),
                    status = draft.status.changedFrom(normalizedBaseline.status),
                    projectId = if (current.isSubtask) PatchField.Absent else draft.projectId.changedNullableFrom(normalizedBaseline.projectId),
                    taskTypeId = if (draft.typeCleared && draft.taskTypeId == null) PatchField.Null
                        else draft.taskTypeId.changedNullableFrom(normalizedBaseline.taskTypeId),
                    urgency = draft.urgency.changedNullableFrom(normalizedBaseline.urgency),
                    importance = draft.importance.changedNullableFrom(normalizedBaseline.importance),
                    deadlineDate = parsed.deadlineDate.changedNullableFrom(original.deadlineDate),
                    deadlineAt = parsed.deadlineAt.changedNullableFrom(original.deadlineAt),
                    reminderAt = if (
                        draft.reminderEnabled == normalizedBaseline.reminderEnabled &&
                        draft.reminderDate == normalizedBaseline.reminderDate &&
                        draft.reminderTime == normalizedBaseline.reminderTime
                    ) PatchField.Absent else parsed.reminderAt.changedNullableFrom(original.reminderAt),
                    readyToPlan = if (local || readinessCoordinator == null) {
                        draft.readyToPlan.changedFrom(normalizedBaseline.readyToPlan)
                    } else {
                        PatchField.Absent
                    },
                )
            val saved = if (local || readinessCoordinator == null || nonReadinessChanged) {
                repository.patchBattleTask(original.id, patch).getOrElse { error ->
                    _state.update {
                        it.copy(
                            saving = false,
                            operation = null,
                            saveError = error.apiError.message,
                        )
                    }
                    return@launch
                }
            } else {
                original
            }
            if (!local) readinessCoordinator?.let { coordinator ->
                coordinator.mergeServerTasks(listOf(saved))
                coordinator.setReadyFromDraft(
                    task = saved,
                    ready = draft.readyToPlan,
                    observedIntentVersion = checkNotNull(readinessBoundary),
                )
            }
            acceptSaved(saved)
            clearPersistedDraft(current.taskId)
        }
    }

    fun refreshAfterTaskCompletion(taskId: Int) {
        val current = _state.value
        val route = current.taskId ?: return
        if (route == taskId || current.task?.id == taskId) load(route, showSpinner = false)
    }

    private fun edit(block: TaskDetailUiState.() -> TaskDetailUiState) {
        if (!_state.value.editing || _state.value.saving) return
        _state.update { current ->
            val updated = current.block().copy(validationError = null, saveError = null)
            updated.copy(dirty = updated.toTaskDetailDraft().normalized() != updated.baselineDraft?.normalized())
        }
        persistCurrentDraft()
    }

    private fun persistCurrentDraft(current: TaskDetailUiState = _state.value): Boolean {
        val task = current.task ?: return false
        if (!current.editing) return false
        val draft = current.toTaskDetailDraft()
        val storage = draftStorage
        if (storage == null) {
            persistTaskDetailDraft(savedStateHandle, current.taskId ?: task.navigationId, task.version, draft)
            return true
        }
        draftAbsentFor = null
        return runCatching {
            val saved = SavedTaskDetail(current.taskId ?: task.navigationId,
                PersistedTaskDetailDraft(draft, task.version, current.draftOperationId, current.observedTitle))
            storage.save(Json.encodeToString(saved))
        }.onFailure {
            _state.update { it.copy(saveError = "Could not retain the Task draft on this device.") }
        }.isSuccess
    }

    private fun recoverDraft(taskId: Int): PersistedTaskDetailDraft? {
        if (draftStorage == null) return restoreTaskDetailDraft(savedStateHandle, taskId)
        draftAbsentFor = null
        val draft = draftStorage.load()?.let { Json.decodeFromString<SavedTaskDetail>(it) }
            ?.takeIf { it.taskId == taskId }?.recovery
        if (draft == null) draftAbsentFor = taskId
        return draft
    }

    private fun clearPersistedDraft(taskId: Int?): Boolean {
        val storage = draftStorage
        if (storage == null) {
            clearTaskDetailDraft(savedStateHandle)
            return true
        }
        return runCatching {
            if (taskId != null && recoverDraft(taskId) != null) storage.clear()
            draftAbsentFor = taskId
        }.onFailure {
            _state.update { it.copy(saveError = "Could not clear the saved Task draft on this device.") }
        }.isSuccess
    }

    companion object { private val TIME_FORMAT = DateTimeFormatter.ofPattern("HH:mm") }
}

@Serializable
private data class SavedTaskDetail(val taskId: Int, val recovery: PersistedTaskDetailDraft)

@Serializable
internal data class PersistedTaskDetailDraft(
    val draft: TaskDetailDraft,
    val baselineVersion: Int,
    val operationId: String? = null,
    val observedTitle: String? = null,
)

internal fun BattleTask.toTaskDetailDraft(zone: ZoneId): TaskDetailDraft {
    val deadlineMode = when {
        deadlineAt != null -> TaskDeadlineMode.DateTime
        deadlineDate != null -> TaskDeadlineMode.DateOnly
        else -> TaskDeadlineMode.None
    }
    val deadlineLocal = deadlineAt?.atZone(zone)
    val expiredReminder = reminderAt != null && reminderDeliveredAt == null &&
        (reminderSkippedAt != null || reminderAt.plusSeconds(30 * 60).isBefore(Instant.now()))
    val reminderLocal = if (expiredReminder) null else reminderAt?.atZone(zone)
    return TaskDetailDraft(
        title = title,
        description = description,
        status = status,
        projectId = projectId,
        taskTypeId = taskTypeId,
        pendingTypePath = taskType?.name.takeIf { taskTypeId == null },
        urgency = urgency,
        importance = importance,
        deadlineMode = deadlineMode,
        deadlineDate = deadlineDate?.toString() ?: deadlineLocal?.toLocalDate()?.toString().orEmpty(),
        deadlineTime = deadlineLocal?.toLocalTime()?.format(DateTimeFormatter.ofPattern("HH:mm")).orEmpty(),
        reminderEnabled = reminderLocal != null,
        reminderDate = reminderLocal?.toLocalDate()?.toString().orEmpty(),
        reminderTime = reminderLocal?.toLocalTime()?.format(DateTimeFormatter.ofPattern("HH:mm")).orEmpty(),
        readyToPlan = readyToPlan,
    )
}

internal fun TaskDetailUiState.toTaskDetailDraft() = TaskDetailDraft(
    title = title,
    description = description,
    status = status,
    projectId = projectId,
    taskTypeId = taskTypeId,
    typeCleared = typeCleared,
    pendingTypePath = pendingTypePath,
    urgency = urgency,
    importance = importance,
    deadlineMode = deadlineMode,
    deadlineDate = deadlineDate,
    deadlineTime = deadlineTime,
    reminderEnabled = reminderEnabled,
    reminderDate = reminderDate,
    reminderTime = reminderTime,
    readyToPlan = readyToPlan,
)

internal fun TaskDetailUiState.withDraft(draft: TaskDetailDraft) = copy(
    title = draft.title,
    description = draft.description,
    status = draft.status,
    projectId = draft.projectId,
    taskTypeId = draft.taskTypeId,
    typeCleared = draft.typeCleared,
    pendingTypePath = draft.pendingTypePath,
    urgency = draft.urgency,
    importance = draft.importance,
    deadlineMode = draft.deadlineMode,
    deadlineDate = draft.deadlineDate,
    deadlineTime = draft.deadlineTime,
    reminderEnabled = draft.reminderEnabled,
    reminderDate = draft.reminderDate,
    reminderTime = draft.reminderTime,
    readyToPlan = draft.readyToPlan,
)

/** A draft kept through sync shows the type its queued path became, not an accidental Unset. */
internal fun TaskDetailDraft.withAssignedType(saved: TaskDetailDraft) =
    if (pendingTypePath != null && saved.taskTypeId != null) copy(taskTypeId = saved.taskTypeId, pendingTypePath = null) else this

internal fun TaskDetailDraft.normalized() = copy(title = title.trim(), description = description.trim())

private object TaskDetailDraftKeys {
    const val TaskId = "taskDetail.draft.taskId"
    const val BaselineVersion = "taskDetail.draft.baselineVersion"
    const val Editing = "taskDetail.draft.editing"
    const val Title = "taskDetail.draft.title"
    const val Description = "taskDetail.draft.description"
    const val Status = "taskDetail.draft.status"
    const val ProjectId = "taskDetail.draft.projectId"
    const val HasProject = "taskDetail.draft.hasProject"
    const val TaskTypeId = "taskDetail.draft.taskTypeId"
    const val HasTaskType = "taskDetail.draft.hasTaskType"
    const val TypeCleared = "taskDetail.draft.typeCleared"
    const val TypePath = "taskDetail.draft.typePath"
    const val Urgency = "taskDetail.draft.urgency"
    const val Importance = "taskDetail.draft.importance"
    const val DeadlineMode = "taskDetail.draft.deadlineMode"
    const val DeadlineDate = "taskDetail.draft.deadlineDate"
    const val DeadlineTime = "taskDetail.draft.deadlineTime"
    const val ReminderEnabled = "taskDetail.draft.reminderEnabled"
    const val ReminderDate = "taskDetail.draft.reminderDate"
    const val ReminderTime = "taskDetail.draft.reminderTime"
    const val ReadyToPlan = "taskDetail.draft.readyToPlan"

    val all = listOf(
        TaskId, BaselineVersion, Editing, Title, Description, Status, ProjectId, HasProject,
        TaskTypeId, HasTaskType, TypeCleared, TypePath, Urgency, Importance, DeadlineMode, DeadlineDate, DeadlineTime,
        ReminderEnabled, ReminderDate, ReminderTime, ReadyToPlan,
    )
}

internal fun persistTaskDetailDraft(
    handle: SavedStateHandle,
    taskId: Int,
    baselineVersion: Int,
    draft: TaskDetailDraft,
) {
    handle[TaskDetailDraftKeys.TaskId] = taskId
    handle[TaskDetailDraftKeys.BaselineVersion] = baselineVersion
    handle[TaskDetailDraftKeys.Editing] = true
    handle[TaskDetailDraftKeys.Title] = draft.title
    handle[TaskDetailDraftKeys.Description] = draft.description
    handle[TaskDetailDraftKeys.Status] = draft.status.name
    handle[TaskDetailDraftKeys.HasProject] = draft.projectId != null
    handle[TaskDetailDraftKeys.ProjectId] = draft.projectId
    handle[TaskDetailDraftKeys.HasTaskType] = draft.taskTypeId != null
    handle[TaskDetailDraftKeys.TaskTypeId] = draft.taskTypeId
    handle[TaskDetailDraftKeys.TypeCleared] = draft.typeCleared
    handle[TaskDetailDraftKeys.TypePath] = draft.pendingTypePath
    handle[TaskDetailDraftKeys.Urgency] = draft.urgency?.name
    handle[TaskDetailDraftKeys.Importance] = draft.importance?.name
    handle[TaskDetailDraftKeys.DeadlineMode] = draft.deadlineMode.name
    handle[TaskDetailDraftKeys.DeadlineDate] = draft.deadlineDate
    handle[TaskDetailDraftKeys.DeadlineTime] = draft.deadlineTime
    handle[TaskDetailDraftKeys.ReminderEnabled] = draft.reminderEnabled
    handle[TaskDetailDraftKeys.ReminderDate] = draft.reminderDate
    handle[TaskDetailDraftKeys.ReminderTime] = draft.reminderTime
    handle[TaskDetailDraftKeys.ReadyToPlan] = draft.readyToPlan
}

internal fun restoreTaskDetailDraft(handle: SavedStateHandle, taskId: Int): PersistedTaskDetailDraft? {
    if (handle.get<Boolean>(TaskDetailDraftKeys.Editing) != true) return null
    if (handle.get<Int>(TaskDetailDraftKeys.TaskId) != taskId) return null
    val baselineVersion = handle.get<Int>(TaskDetailDraftKeys.BaselineVersion) ?: return null
    val status = handle.get<String>(TaskDetailDraftKeys.Status)
        ?.let { runCatching { TaskStatus.valueOf(it) }.getOrNull() }
        ?.takeIf { it != TaskStatus.Completed }
        ?: TaskStatus.Open
    val draft = TaskDetailDraft(
        title = handle[TaskDetailDraftKeys.Title] ?: "",
        description = handle[TaskDetailDraftKeys.Description] ?: "",
        status = status,
        projectId = handle.get<Int>(TaskDetailDraftKeys.ProjectId)
            .takeIf { handle.get<Boolean>(TaskDetailDraftKeys.HasProject) == true },
        taskTypeId = handle.get<Int>(TaskDetailDraftKeys.TaskTypeId)
            .takeIf { handle.get<Boolean>(TaskDetailDraftKeys.HasTaskType) == true },
        typeCleared = handle[TaskDetailDraftKeys.TypeCleared] ?: false,
        pendingTypePath = handle[TaskDetailDraftKeys.TypePath],
        urgency = handle.get<String>(TaskDetailDraftKeys.Urgency)?.let { runCatching { PriorityLevel.valueOf(it) }.getOrNull() },
        importance = handle.get<String>(TaskDetailDraftKeys.Importance)?.let { runCatching { PriorityLevel.valueOf(it) }.getOrNull() },
        deadlineMode = handle.get<String>(TaskDetailDraftKeys.DeadlineMode)
            ?.let { runCatching { TaskDeadlineMode.valueOf(it) }.getOrNull() } ?: TaskDeadlineMode.None,
        deadlineDate = handle[TaskDetailDraftKeys.DeadlineDate] ?: "",
        deadlineTime = handle[TaskDetailDraftKeys.DeadlineTime] ?: "",
        reminderEnabled = handle[TaskDetailDraftKeys.ReminderEnabled] ?: false,
        reminderDate = handle[TaskDetailDraftKeys.ReminderDate] ?: "",
        reminderTime = handle[TaskDetailDraftKeys.ReminderTime] ?: "",
        readyToPlan = handle[TaskDetailDraftKeys.ReadyToPlan] ?: false,
    )
    return PersistedTaskDetailDraft(draft, baselineVersion)
}

internal fun clearTaskDetailDraft(handle: SavedStateHandle) {
    TaskDetailDraftKeys.all.forEach { handle.remove<Any>(it) }
}

private fun <T> T.changedFrom(original: T): PatchField<T> =
    if (this == original) PatchField.Absent else PatchField.of(this)

private fun <T : Any> T?.changedNullableFrom(original: T?): PatchField<T> = when {
    this == original -> PatchField.Absent
    this == null -> PatchField.Null
    else -> PatchField.of(this)
}

sealed interface TaskDraftValidation {
    data class Valid(val deadlineDate: LocalDate?, val deadlineAt: Instant?, val reminderAt: Instant?) : TaskDraftValidation
    data class Invalid(val field: TaskDraftField?, val message: String) : TaskDraftValidation
}

internal fun titleLengthError(length: Int): String? =
    if (length > 500) "Task title must be 500 characters or fewer." else null

/** Keep the saved occurrence and sub-minute precision when the visible fields match. */
internal fun deadlineInstant(local: LocalDateTime, zone: ZoneId, saved: Instant? = null): Instant? {
    if (saved != null && saved.atZone(zone).toLocalDateTime().withSecond(0).withNano(0) == local) return saved
    return ReportingTime.candidates(local, zone).firstOrNull()
}

internal fun validateTaskDraft(state: TaskDetailUiState, now: Instant = Instant.now(), savedReminder: Instant? = state.task?.reminderAt): TaskDraftValidation {
    if (state.title.isBlank()) return TaskDraftValidation.Invalid(TaskDraftField.Title, "Task title is required.")
    titleLengthError(state.title.length)?.let { return TaskDraftValidation.Invalid(TaskDraftField.Title, it) }
    val zone = runCatching { ZoneId.of(state.timezone) }
        .getOrElse { return TaskDraftValidation.Invalid(null, "Unknown app timezone.") }
    val date = if (state.deadlineMode != TaskDeadlineMode.None) runCatching { LocalDate.parse(state.deadlineDate) }.getOrNull() else null
    if (state.deadlineMode != TaskDeadlineMode.None && date == null) {
        return TaskDraftValidation.Invalid(TaskDraftField.DeadlineDate, "Enter a deadline date as YYYY-MM-DD.")
    }
    val deadlineAt = if (state.deadlineMode == TaskDeadlineMode.DateTime) {
        val time = runCatching { LocalTime.parse(state.deadlineTime) }.getOrNull()
            ?: return TaskDraftValidation.Invalid(TaskDraftField.DeadlineTime, "Enter a deadline time as HH:MM.")
        deadlineInstant(LocalDateTime.of(date, time), zone, state.task?.deadlineAt)
            ?: return TaskDraftValidation.Invalid(TaskDraftField.DeadlineTime,
                "That time doesn’t exist on this date. Choose another time.")
    } else null
    val deadlineDate = date.takeIf { state.deadlineMode == TaskDeadlineMode.DateOnly }
    val reminderAt = if (state.reminderEnabled) {
        val reminderDate = runCatching { LocalDate.parse(state.reminderDate) }.getOrNull()
            ?: return TaskDraftValidation.Invalid(TaskDraftField.ReminderDate, "Enter a reminder date as YYYY-MM-DD.")
        val reminderTime = runCatching { LocalTime.parse(state.reminderTime) }.getOrNull()
            ?: return TaskDraftValidation.Invalid(TaskDraftField.ReminderTime, "Enter a reminder time as HH:MM.")
        val savedLocal = savedReminder?.atZone(zone)
        if (savedLocal?.toLocalDate() == reminderDate && savedLocal.toLocalTime().withSecond(0).withNano(0) == reminderTime) {
            savedReminder
        } else LocalDateTime.of(reminderDate, reminderTime).atZone(zone).toInstant()
    } else null
    if (reminderAt != null && reminderAt != savedReminder && !reminderAt.isAfter(now)) {
        return TaskDraftValidation.Invalid(TaskDraftField.ReminderTime, "Reminder must be in the future.")
    }
    return TaskDraftValidation.Valid(deadlineDate, deadlineAt, reminderAt)
}

private fun <T> T?.toPatchField(): PatchField<T> = if (this == null) PatchField.Null else PatchField.of(this)

internal const val SUBTASK_TITLE_MAX_LENGTH = 500

internal fun List<BattleTask>.findTask(id: Int): BattleTask? =
    firstNotNullOfOrNull { task -> task.takeIf { it.id == id } ?: task.sessionTasks.findTask(id) }

private fun List<BattleTask>.findSnapshotTask(id: Int): BattleTask? =
    firstNotNullOfOrNull { task ->
        task.takeIf { it.id == id || it.navigationId == id } ?: task.sessionTasks.findSnapshotTask(id)
    }
