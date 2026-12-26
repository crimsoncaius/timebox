package com.timebox.android.ui.battleplan

import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.timebox.android.data.BattlePlanPreferences
import com.timebox.android.data.BattlePlanSort
import com.timebox.android.data.BattleTask
import com.timebox.android.data.toDto
import com.timebox.android.data.BattlePlanSyncView
import com.timebox.android.data.BattleTaskCreate
import com.timebox.android.data.BattleTaskPatch
import com.timebox.android.data.DraftStorage
import com.timebox.android.data.PriorityLevel
import com.timebox.android.data.Project
import com.timebox.android.data.ProjectCreate
import com.timebox.android.data.ProjectPatch
import com.timebox.android.data.TaskCollection
import com.timebox.android.data.TaskPlacement
import com.timebox.android.data.TaskStatus
import com.timebox.android.data.Subtask
import com.timebox.android.data.TaskType
import com.timebox.android.data.TimeboxRepository
import com.timebox.android.data.apiError
import com.timebox.android.data.remote.ApiFactory
import com.timebox.android.data.remote.PatchField
import com.timebox.android.ui.taskcompletion.TaskCompletion
import com.timebox.android.ui.day.ShownTaskType
import com.timebox.android.ui.day.inferenceName
import com.timebox.android.ui.readiness.ReadyToPlanCoordinator
import com.timebox.android.ui.undo.UndoLifecycle
import com.timebox.android.ui.undo.UndoNotice
import java.time.Duration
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
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.Serializable
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.encodeToJsonElement
import kotlinx.serialization.json.jsonObject

enum class BattlePlanScopeKind { All, Admin, Project }

data class BattlePlanScope(val kind: BattlePlanScopeKind, val projectId: Int? = null, val label: String) {
    val preferenceKey: String get() = when (kind) {
        BattlePlanScopeKind.All -> "all"
        BattlePlanScopeKind.Admin -> "admin"
        BattlePlanScopeKind.Project -> "project:$projectId"
    }

    companion object {
        val All = BattlePlanScope(BattlePlanScopeKind.All, label = "All Tasks")
        val Admin = BattlePlanScope(BattlePlanScopeKind.Admin, label = "Admin")
        fun project(project: Project) = BattlePlanScope(BattlePlanScopeKind.Project, project.id, project.name)
    }
}

data class ProjectDeleteSummary(val project: Project, val taskCount: Int)

data class ProjectNameDraft(
    val projectId: Int? = null,
    val name: String = "",
    val saving: Boolean = false,
    val error: String? = null,
)

@Serializable
data class TaskComposerDraft(
    val title: String = "",
    val description: String = "",
    val status: TaskStatus = TaskStatus.Open,
    val projectId: Int? = null,
    val taskTypeId: Int? = null,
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
    val subtasks: List<String> = emptyList(),
    val moreOpen: Boolean = false,
    val dirty: Boolean = false,
)

@Serializable
private data class SavedComposer(
    val visible: Boolean,
    val draft: TaskComposerDraft,
    val initialDraft: TaskComposerDraft,
    val createdTaskId: Int?,
    val nextSubtask: Int,
    val operationId: String? = null,
)

internal fun TaskComposerDraft.hasMeaningfulChangesFrom(initial: TaskComposerDraft): Boolean =
    comparableComposerDraft() != initial.comparableComposerDraft()

private fun TaskComposerDraft.comparableComposerDraft(): TaskComposerDraft = copy(
    title = title.takeUnless(String::isBlank) ?: "",
    description = description.takeUnless(String::isBlank) ?: "",
    moreOpen = false,
    dirty = false,
)

data class CreatedTaskNotice(val taskId: Int, val message: String)

internal interface TrashRestoreTransport {
    suspend fun restore(taskId: Int): Result<Unit>
}

internal class RepositoryTrashRestoreTransport(
    private val repository: TimeboxRepository,
) : TrashRestoreTransport {
    override suspend fun restore(taskId: Int): Result<Unit> = repository.restoreBattleTask(taskId)
}

data class BattlePlanUiState(
    val loading: Boolean = true,
    val refreshing: Boolean = false,
    val saving: Boolean = false,
    val projects: List<Project> = emptyList(),
    val projectOrderSaving: Boolean = false,
    val projectEditor: ProjectNameDraft? = null,
    val taskTypes: List<TaskType> = emptyList(),
    val tasks: List<BattleTask> = emptyList(),
    val collection: TaskCollection = TaskCollection.Active,
    val selectedScope: BattlePlanScope = BattlePlanScope.All,
    val selectedStatus: TaskStatus = TaskStatus.Open,
    val sort: BattlePlanSort = BattlePlanSort.Manual,
    val hideCompleted: Boolean = false,
    val showDetails: Boolean = true,
    val urgencyFilter: Set<String> = emptySet(),
    val importanceFilter: Set<String> = emptySet(),
    val taskTypeFilter: Set<String> = emptySet(),
    val timezone: String = "UTC",
    val serverNow: Instant = Instant.EPOCH,
    val error: String? = null,
    val message: String? = null,
    val showComposer: Boolean = false,
    val composerDraft: TaskComposerDraft = TaskComposerDraft(),
    val composerInitialDraft: TaskComposerDraft = TaskComposerDraft(),
    val composerCreatedTaskId: Int? = null,
    val composerNextSubtask: Int = 0,
    val composerSubmitted: Boolean = false,
    val composerError: String? = null,
    val composerOperationId: String? = null,
    val syncPendingTaskIds: Set<Int> = emptySet(),
    val createdTaskNotice: CreatedTaskNotice? = null,
    val deleteSummaryLoading: Boolean = false,
    val projectDeleteSummary: ProjectDeleteSummary? = null,
    val restoredTrashTaskId: Int? = null,
    val pendingTrashTask: BattleTask? = null,
    val permanentDeleteTask: BattleTask? = null,
) {
    val scopes: List<BattlePlanScope>
        get() = listOf(BattlePlanScope.All, BattlePlanScope.Admin) + projects.map(BattlePlanScope::project)

    val activeFilterCount: Int
        get() = listOf(urgencyFilter, importanceFilter, taskTypeFilter).count { it.isNotEmpty() }

    val visibleStatuses: List<TaskStatus>
        get() = if (hideCompleted) battlePlanStatuses - TaskStatus.Completed else battlePlanStatuses

    // A state copy recalculates the shared rows for headers, cards, drag targets and filters.
    val filteredTasks: List<BattleTask> by lazy {
        val ordering = if (collection == TaskCollection.Active) sort else BattlePlanSort.Manual
        val taskTypeCoverage = taskTypeFilterCoverage(taskTypeFilter, taskTypes)
        tasks.inScope(selectedScope).filter { task ->
            (!hideCompleted || task.status != TaskStatus.Completed) &&
                urgencyFilter.matches(task.urgency?.wire) &&
                importanceFilter.matches(task.importance?.wire) &&
                taskTypeCoverage.matches(task.taskTypeId?.toString())
        }.sortedWith(taskComparator(ordering, ZoneId.of(timezone)))
    }

    val visibleTasks: List<BattleTask>
        get() = if (collection == TaskCollection.Active) filteredTasks.filter { it.status == selectedStatus }
        else filteredTasks

    val completedForArchive: List<BattleTask>
        get() = filteredTasks.filter { it.status == TaskStatus.Completed }

    fun count(status: TaskStatus): Int = filteredTasks.count { it.status == status }
}

internal fun Set<String>.matches(value: String?): Boolean = isEmpty() || (value ?: "unset") in this

internal fun taskComparator(sort: BattlePlanSort, zone: ZoneId = ZoneId.of("UTC")): Comparator<BattleTask> = Comparator<BattleTask> { left, right ->
    when (sort) {
        BattlePlanSort.Manual -> compareValues(left.position, right.position)
        BattlePlanSort.Deadline -> compareValues(deadlineRank(left, zone), deadlineRank(right, zone))
            .takeIf { it != 0 } ?: compareValues(left.position, right.position)
        BattlePlanSort.Urgency -> compareValues(priorityRank(right.urgency), priorityRank(left.urgency))
            .takeIf { it != 0 } ?: compareValues(left.position, right.position)
        BattlePlanSort.Importance -> compareValues(priorityRank(right.importance), priorityRank(left.importance))
            .takeIf { it != 0 } ?: compareValues(left.position, right.position)
    }
}.thenBy { it.id }

private fun deadlineRank(task: BattleTask, zone: ZoneId): Long = task.deadlineAt?.toEpochMilli()
    ?: task.deadlineDate?.plusDays(1)?.atStartOfDay(zone)?.toInstant()?.minusSeconds(1)?.toEpochMilli()
    ?: Long.MAX_VALUE

private fun priorityRank(priority: PriorityLevel?): Int = when (priority) {
    PriorityLevel.High -> 3
    PriorityLevel.Medium -> 2
    PriorityLevel.Low -> 1
    null -> 0
}

internal fun trashRetentionDays(serverNow: Instant, deletedAt: Instant?): Int? {
    deletedAt ?: return null
    val elapsed = Duration.between(deletedAt, serverNow).toDays().coerceAtLeast(0)
    return (30 - elapsed).coerceAtLeast(0).toInt()
}

class BattlePlanViewModel internal constructor(
    private val repository: TimeboxRepository,
    private val taskCompletion: TaskCompletion,
    private val savedStateHandle: SavedStateHandle = SavedStateHandle(),
    private val trashRestoreTransport: TrashRestoreTransport = RepositoryTrashRestoreTransport(repository),
    private val readinessCoordinator: ReadyToPlanCoordinator,
    injectedUndoLifecycle: UndoLifecycle? = null,
    private val draftStorage: DraftStorage? = null,
) : ViewModel() {
    private val _state = MutableStateFlow(initialState())

    private fun initialState(): BattlePlanUiState {
        val storage = draftStorage ?: return BattlePlanUiState(
            showComposer = savedStateHandle[COMPOSER_VISIBLE] ?: false,
            composerDraft = restoreComposerDraft(savedStateHandle),
            composerCreatedTaskId = savedStateHandle["battlePlan.composer.createdTaskId"],
            composerNextSubtask = savedStateHandle["battlePlan.composer.nextSubtask"] ?: 0,
            composerInitialDraft = restoreComposerInitialDraft(savedStateHandle),
        )
        return runCatching {
            val saved = storage.load()?.let { Json.decodeFromString<SavedComposer>(it) }
                ?: return BattlePlanUiState()
            BattlePlanUiState(
                showComposer = saved.visible,
                composerDraft = saved.draft,
                composerInitialDraft = saved.initialDraft,
                composerCreatedTaskId = saved.createdTaskId,
                composerNextSubtask = saved.nextSubtask,
                composerOperationId = saved.operationId,
            )
        }.getOrElse { BattlePlanUiState(message = "Could not read the saved Task draft on this device.") }
    }

    val state: StateFlow<BattlePlanUiState> = _state.asStateFlow()
    private var preferencesLoaded = false
    // Session-only drafts: null is creation; each existing Project owns its edit.
    private val projectDrafts = mutableMapOf<Int?, ProjectNameDraft>()
    private var clockJob: Job? = null
    private var legacyLoadJob: Job? = null
    private val undoLifecycle = injectedUndoLifecycle ?: UndoLifecycle(viewModelScope)
    val undoNotice: StateFlow<UndoNotice?> get() = undoLifecycle.notice

    init {
        viewModelScope.launch {
            readinessCoordinator.projections.collect {
                _state.update { current ->
                    current.copy(
                        tasks = projectReadiness(
                            current.tasks.map { task ->
                                val stored = readinessCoordinator.projectedTask(task.id) ?: return@map task
                                if (stored.subtasks == task.subtasks) task
                                else task.copy(subtasks = stored.subtasks)
                            },
                        ),
                    )
                }
            }
        }
        repository.battlePlanSync?.let { sync ->
            viewModelScope.launch {
                sync.view.collect { if (_state.value.collection == TaskCollection.Active) showSnapshot(it) }
            }
            viewModelScope.launch {
                sync.health.collect { health ->
                    if (_state.value.collection == TaskCollection.Active && sync.view.value.tasks == null && health.message != null) {
                        _state.update { it.copy(loading = false, error = health.message) }
                    }
                }
            }
        }
    }

    fun load(showSpinner: Boolean = _state.value.tasks.isEmpty()) {
        val collection = _state.value.collection
        val sync = repository.battlePlanSync
        if (collection == TaskCollection.Active && sync != null) {
            legacyLoadJob?.cancel()
            if (_state.value.error != null) sync.retry()
            viewModelScope.launch { showSnapshot(sync.view.value) }
            return
        }
        _state.update { it.copy(loading = showSpinner, refreshing = !showSpinner, error = null) }
        legacyLoadJob?.cancel()
        legacyLoadJob = viewModelScope.launch {
            val saved = if (!preferencesLoaded) repository.battlePlanPreferences.first() else null
            val projectsDeferred = async { repository.listProjects() }
            val typesDeferred = async { repository.listTaskTypes() }
            val tasksDeferred = async { repository.listBattleTasks(collection) }
            val projectsResult = projectsDeferred.await()
            val typesResult = typesDeferred.await()
            val tasksResult = tasksDeferred.await()
            if (_state.value.collection != collection) return@launch
            val failure = projectsResult.exceptionOrNull() ?: typesResult.exceptionOrNull() ?: tasksResult.exceptionOrNull()
            if (failure != null) {
                _state.update { it.copy(loading = false, refreshing = false, error = failure.apiError.message) }
                return@launch
            }
            val projects = projectsResult.getOrThrow()
            val taskList = tasksResult.getOrThrow()
            readinessCoordinator.mergeServerTasks(taskList.items)
            preferencesLoaded = true
            _state.update { current ->
                val scope = saved?.resolveScope(projects) ?: current.selectedScope.takeIf { candidate ->
                    candidate.kind != BattlePlanScopeKind.Project || projects.any { it.id == candidate.projectId }
                } ?: BattlePlanScope.All
                current.copy(
                    loading = false, refreshing = false, projects = projects,
                    taskTypes = typesResult.getOrThrow(),
                    tasks = readinessCoordinator.projectTasks(taskList.items),
                    selectedScope = scope,
                    selectedStatus = (saved?.status ?: current.selectedStatus)
                        .takeIf { it in battlePlanStatuses } ?: TaskStatus.Open,
                    sort = saved?.sort ?: current.sort,
                    showDetails = saved?.showDetails ?: current.showDetails,
                    hideCompleted = saved?.hideCompleted ?: current.hideCompleted,
                    urgencyFilter = saved?.urgency ?: current.urgencyFilter,
                    importanceFilter = saved?.importance ?: current.importanceFilter,
                    taskTypeFilter = saved?.taskTypes ?: current.taskTypeFilter,
                    timezone = taskList.timezone, serverNow = taskList.serverNow, error = null,
                )
            }
            anchorClock(taskList.serverNow, taskList.timezone)
        }
    }

    private suspend fun showSnapshot(snapshot: BattlePlanSyncView) {
        val list = snapshot.tasks ?: return
        val saved = if (!preferencesLoaded) repository.battlePlanPreferences.first() else null
        if (_state.value.collection != TaskCollection.Active || repository.battlePlanSync?.view?.value != snapshot) return
        val composer = _state.value
        if (!composer.saving && composer.composerOperationId != null &&
            composer.composerOperationId == snapshot.acceptedCreate?.operationId
        ) {
            finishLocalCreate()
        }
        repository.rememberBattleTaskParents(snapshot.confirmed)
        readinessCoordinator.mergeServerTasks(list.items)
        preferencesLoaded = true
        _state.update { current ->
            val selectedScope = saved?.resolveScope(snapshot.projects) ?: current.selectedScope.takeIf { scope ->
                scope.kind != BattlePlanScopeKind.Project || snapshot.projects.any { it.id == scope.projectId }
            } ?: BattlePlanScope.All
            current.copy(
                loading = false, refreshing = false, error = null,
                projects = snapshot.projects, taskTypes = snapshot.taskTypes, tasks = projectReadiness(list.items),
                composerDraft = current.composerDraft.resolved(snapshot.ids),
                composerInitialDraft = current.composerInitialDraft.resolved(snapshot.ids),
                syncPendingTaskIds = snapshot.pendingTaskIds,
                selectedScope = selectedScope, selectedStatus = saved?.status ?: current.selectedStatus,
                sort = saved?.sort ?: current.sort,
                showDetails = saved?.showDetails ?: current.showDetails,
                hideCompleted = saved?.hideCompleted ?: current.hideCompleted,
                urgencyFilter = saved?.urgency ?: current.urgencyFilter,
                importanceFilter = saved?.importance ?: current.importanceFilter,
                taskTypeFilter = saved?.taskTypes ?: current.taskTypeFilter,
                timezone = list.timezone, serverNow = list.serverNow,
            )
        }
        anchorClock(list.serverNow, list.timezone)
    }

    private fun projectReadiness(tasks: List<BattleTask>): List<BattleTask> {
        val projected = readinessCoordinator.projectTasks(tasks)
        if (repository.battlePlanSync == null) return projected
        val displayed = tasks.associateBy { it.id }
        return projected.map { task ->
            val row = displayed.getValue(task.id)
            if (task.title == row.title && task.localId == row.localId) task
            else task.copy(title = row.title, localId = row.localId)
        }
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

    fun selectCollection(collection: TaskCollection) {
        if (_state.value.collection == collection) return
        _state.update { it.copy(collection = collection, tasks = emptyList(), loading = true) }
        load(true)
    }

    fun reorderProjects(ids: List<Int>) {
        if (_state.value.projectOrderSaving) return
        _state.update { it.copy(projectOrderSaving = true, error = null) }
        viewModelScope.launch {
            repository.reorderProjects(ids).fold(
                onSuccess = { projects ->
                    _state.update { current ->
                        // A Project created after this reorder began must remain appended.
                        val additions = current.projects.filter { project ->
                            project.id !in ids && projects.none { it.id == project.id }
                        }
                        current.copy(projects = projects + additions, projectOrderSaving = false)
                    }
                },
                onFailure = { _state.update { it.copy(projectOrderSaving = false, error = "Could not save project order. Refresh and try again.") } },
            )
        }
    }

    fun startProjectCreation() = openProjectEditor(null)

    fun editProject(project: Project) = openProjectEditor(project)

    private fun openProjectEditor(project: Project?) {
        if (_state.value.projectEditor?.saving == true) return
        dismissProjectEditor()
        val draft = projectDrafts[project?.id] ?: ProjectNameDraft(projectId = project?.id, name = project?.name.orEmpty())
        _state.update { it.copy(projectEditor = draft) }
    }

    fun setProjectName(name: String) {
        _state.update { current ->
            val draft = current.projectEditor
            if (draft == null || draft.saving) current
            else current.copy(projectEditor = draft.copy(name = name, error = null))
        }
    }

    fun dismissProjectEditor() {
        val draft = _state.value.projectEditor ?: return
        if (draft.saving) return
        projectDrafts[draft.projectId] = draft
        _state.update { it.copy(projectEditor = null) }
    }

    fun cancelProjectEditor() {
        val draft = _state.value.projectEditor ?: return
        if (draft.saving) return
        projectDrafts.remove(draft.projectId)
        _state.update { it.copy(projectEditor = null) }
    }

    fun saveProject() {
        val draft = _state.value.projectEditor ?: return
        if (draft.saving) return
        val name = draft.name.trim()
        if (name.isBlank() || name.codePointCount(0, name.length) > 200) {
            _state.update {
                it.copy(projectEditor = draft.copy(error = "Enter a Project name of 1–200 characters."))
            }
            return
        }
        _state.update { it.copy(projectEditor = draft.copy(saving = true, error = null)) }
        viewModelScope.launch {
            val result = if (draft.projectId == null) repository.createProject(ProjectCreate(name = name))
            else repository.patchProject(draft.projectId, ProjectPatch(name = PatchField.of(name)))
            result.fold(
                onSuccess = { project ->
                    projectDrafts.remove(draft.projectId)
                    _state.update {
                        it.copy(
                            projects = if (draft.projectId == null) it.projects.filterNot { row -> row.id == project.id } + project
                                else it.projects.map { row -> if (row.id == project.id) project else row },
                            selectedScope = if (draft.projectId == null || it.selectedScope.projectId == project.id)
                                BattlePlanScope.project(project) else it.selectedScope,
                            projectEditor = null,
                        )
                    }
                    persistView()
                },
                onFailure = { error ->
                    _state.update { it.copy(projectEditor = draft.copy(error = error.apiError.message)) }
                },
            )
        }
    }

    fun selectScope(scope: BattlePlanScope) { _state.update { it.copy(selectedScope = scope) }; persistView() }
    fun selectStatus(status: TaskStatus) { _state.update { it.copy(selectedStatus = status) }; persistView() }
    fun setDisplay(sort: BattlePlanSort, showDetails: Boolean, hideCompleted: Boolean) {
        _state.update {
            it.copy(
                sort = sort, showDetails = showDetails, hideCompleted = hideCompleted,
                selectedStatus = if (hideCompleted && it.selectedStatus == TaskStatus.Completed) TaskStatus.Open else it.selectedStatus,
            )
        }
        persistView()
    }
    fun toggleUrgency(value: String) { _state.update { it.copy(urgencyFilter = it.urgencyFilter.toggle(value)) }; persistView() }
    fun toggleImportance(value: String) { _state.update { it.copy(importanceFilter = it.importanceFilter.toggle(value)) }; persistView() }
    fun toggleTaskType(value: String) { _state.update { it.copy(taskTypeFilter = toggleTaskTypeFilter(it.taskTypeFilter, value, it.taskTypes)) }; persistView() }
    fun clearFilters() { _state.update { it.copy(urgencyFilter = emptySet(), importanceFilter = emptySet(), taskTypeFilter = emptySet()) }; persistView() }
    fun setComposerVisible(visible: Boolean) {
        if (!visible) {
            discardComposer()
            return
        }
        _state.update { current ->
            if (current.showComposer) current else {
                val initialDraft = initialComposerDraft(current.selectedScope, current.selectedStatus)
                current.copy(
                    showComposer = true,
                    composerDraft = initialDraft,
                    composerInitialDraft = initialDraft,
                    composerOperationId = repository.battlePlanSync?.let { java.util.UUID.randomUUID().toString() },
                    composerSubmitted = false,
                    composerError = null,
                )
            }
        }
        persistComposer()
    }

    fun updateComposerDraft(draft: TaskComposerDraft) {
        val current = _state.value
        if (current.saving || current.composerCreatedTaskId != null) return
        val next = draft.copy(dirty = draft.hasMeaningfulChangesFrom(current.composerInitialDraft))
        if (repository.battlePlanSync != null && current.composerError == null && current.composerDraft == next) return
        _state.update { it.copy(composerDraft = next, composerError = null) }
        persistComposer()
    }

    fun createComposerTaskType(path: String) {
        if (_state.value.saving || _state.value.composerCreatedTaskId != null) return
        viewModelScope.launch {
            repository.createTaskType(path).fold(
                onSuccess = { created ->
                    val types = repository.listTaskTypes().getOrElse { _state.value.taskTypes + created }
                    _state.update { current ->
                        val draft = current.composerDraft.copy(taskTypeId = created.id, typeCleared = false, pendingTypePath = null)
                        current.copy(
                            taskTypes = types,
                            composerDraft = draft.copy(dirty = draft.hasMeaningfulChangesFrom(current.composerInitialDraft)),
                            composerError = null,
                        )
                    }
                    persistComposer()
                },
                onFailure = { cause ->
                    _state.update { it.copy(composerError = cause.apiError.message) }
                },
            )
        }
    }

    fun setComposerReminderEnabled(enabled: Boolean) {
        val current = _state.value
        val draft = current.composerDraft
        if (!enabled) {
            updateComposerDraft(draft.copy(reminderEnabled = false))
            return
        }
        val zone = runCatching { ZoneId.of(current.timezone) }.getOrDefault(ZoneId.of("UTC"))
        val suggested = suggestedReminderStart(Instant.now(), zone)
        updateComposerDraft(
            draft.copy(
                reminderEnabled = true,
                reminderDate = suggested.toLocalDate().toString(),
                reminderTime = suggested.toLocalTime().format(TIME_FORMAT),
            ),
        )
    }

    fun discardComposer() {
        if (_state.value.saving) return
        if (!clearSavedComposer()) return
        val partiallyCreated = _state.value.composerCreatedTaskId != null
        _state.update {
            it.copy(
                showComposer = false,
                composerDraft = TaskComposerDraft(),
                composerInitialDraft = TaskComposerDraft(),
                composerSubmitted = false,
                composerCreatedTaskId = null, composerNextSubtask = 0,
                composerOperationId = null,
                composerError = null,
            )
        }
        if (partiallyCreated) load(false)
    }

    fun consumeMessage() = _state.update { it.copy(message = null) }
    fun consumeCreatedTaskNotice() = _state.update { it.copy(createdTaskNotice = null) }

    fun applyRemovedTask(taskId: Int) {
        patchTasks { tasks ->
            tasks.filterNot { it.id == taskId }.map { task ->
                task.copy(subtasks = task.subtasks.filterNot { it.id == taskId })
            }
        }
    }

    private fun patchTasks(transform: (List<BattleTask>) -> List<BattleTask>) {
        _state.update { current ->
            val next = transform(current.tasks)
            if (repository.battlePlanSync == null) readinessCoordinator.mergeServerTasks(next)
            current.copy(saving = false, refreshing = false, tasks = projectReadiness(next))
        }
    }

    fun offerUndo(taskId: Int, title: String, operation: String? = null) {
        undoLifecycle.offer("battle-plan", title, "$title moved to Trash", targetId = taskId, undo = {
            val result = if (operation == null) trashRestoreTransport.restore(taskId) else repository.undoTrash(taskId, operation)
            result.onSuccess {
                _state.update { state -> state.copy(restoredTrashTaskId = taskId) }
            }
        })
    }

    fun invalidateUndo(taskId: Int) {
        if (undoLifecycle.notice.value?.targetId == taskId) undoLifecycle.dismiss()
    }

    fun consumeRestoredTrashTask() = _state.update { it.copy(restoredTrashTaskId = null) }

    fun createTask(shown: ShownTaskType? = null) {
        val current = _state.value
        val draft = current.composerDraft.resolved(repository.battlePlanSync?.view?.value?.ids.orEmpty())
        val unavailable = if (current.loading || current.error != null || current.composerCreatedTaskId != null) null
            else unavailableChoice(draft, current.projects, current.taskTypes)
        val validation = unavailable?.let(TaskComposerValidation::Invalid)
            ?: validateTaskComposer(draft.withShownType(shown), current.timezone)
        if (validation is TaskComposerValidation.Invalid) {
            _state.update { it.copy(composerSubmitted = true, composerError = validation.message) }
            return
        }
        validation as TaskComposerValidation.Valid
        if (current.saving) return
        val sync = repository.battlePlanSync
        if (sync != null && current.composerCreatedTaskId == null
        ) {
            val operationId = current.composerOperationId ?: java.util.UUID.randomUUID().toString()
            if (current.composerOperationId == null) {
                _state.update { it.copy(composerOperationId = operationId) }
                if (!persistComposer()) return
            }
            _state.update { it.copy(saving = true, composerSubmitted = true, composerError = null) }
            viewModelScope.launch {
                val saved = if (validation.request == BattleTaskCreate(validation.request.title) && current.composerDraft.subtasks.isEmpty())
                    sync.enqueueCreate(validation.request.title, operationId)
                else sync.action("create",validation.request.queuedValues(),operation=operationId,composer=current.composerDraft.subtasks)
                saved.fold(
                    onSuccess = { finishLocalCreate() },
                    onFailure = { failure ->
                        _state.update { it.copy(saving = false, composerError = failure.apiError.message) }
                    },
                )
            }
            return
        }
        _state.update { it.copy(saving = true, composerSubmitted = true, composerError = null) }
        viewModelScope.launch {
            val taskId = current.composerCreatedTaskId ?: repository.createBattleTask(validation.request).getOrElse { error ->
                _state.update { it.copy(saving = false, composerError = error.apiError.message) }
                return@launch
            }.id.also { id ->
                _state.update { it.copy(composerCreatedTaskId = id) }
                persistComposer()
            }
            for (index in current.composerNextSubtask until current.composerDraft.subtasks.size) {
                repository.createBattleTask(BattleTaskCreate(current.composerDraft.subtasks[index], parentId = taskId)).getOrElse { error ->
                    _state.update { it.copy(saving = false, composerError = "Task created. ${current.composerDraft.subtasks.size - index} subtasks remain. ${error.apiError.message}") }
                    return@launch
                }
                _state.update { it.copy(composerNextSubtask = index + 1) }
                persistComposer()
            }
            val message = when {
                !clearSavedComposer() -> "Task created. Could not clear the saved draft on this device."
                current.selectedStatus == TaskStatus.Completed -> "Task created in Open"
                else -> "Task created"
            }
            _state.update {
                it.copy(saving = false, showComposer = false, composerDraft = TaskComposerDraft(),
                    composerInitialDraft = TaskComposerDraft(), composerSubmitted = false, composerError = null,
                    composerCreatedTaskId = null, composerNextSubtask = 0, composerOperationId = null,
                    createdTaskNotice = CreatedTaskNotice(taskId, message))
            }
            load(false)
        }
    }

    private fun finishLocalCreate() {
        val cleared = clearSavedComposer()
        _state.update {
            it.copy(saving = false, showComposer = false, composerDraft = TaskComposerDraft(),
                composerInitialDraft = TaskComposerDraft(), composerSubmitted = false, composerError = null,
                composerOperationId = null, message = if (cleared) it.message else "Task saved on this device. Could not clear the draft.")
        }
    }

    fun moveProject(task: BattleTask, projectId: Int?) {
        val current = _state.value
        val source = current.tasks.find { it.id == task.id } ?: return
        if (source.status == TaskStatus.Completed || source.parentId != null || source.recurringTemplateId != null ||
            source.projectId != task.projectId || source.projectId == projectId) return
        val destination = if (projectId == null) "Admin"
            else current.projects.find { it.id == projectId }?.name ?: return

        mutate(successMessage = null, onSuccess = {
            undoLifecycle.offer("battle-plan", source.title, "Moved to $destination", targetId = source.id, undo = {
                val latest = _state.value
                if (latest.saving || latest.tasks.none { it.id == source.id && it.projectId == projectId } ||
                    (source.projectId != null && latest.projects.none { it.id == source.projectId })) {
                    Result.failure(IllegalStateException("The task or project has changed."))
                } else {
                    saveTaskProject(source.id, source.projectId).onSuccess { load(false) }
                }
            })
        }) { saveTaskProject(source.id, projectId) }
    }

    private suspend fun saveTaskProject(taskId: Int, projectId: Int?): Result<Unit> {
        val patch = BattleTaskPatch(projectId = if (projectId == null) PatchField.Null else PatchField.of(projectId))
        return repository.patchBattleTask(taskId, patch).map { saved ->
            _state.update { current -> current.copy(tasks = current.tasks.map { if (it.id == saved.id) saved else it }) }
        }
    }

    fun moveTask(task: BattleTask, target: TaskStatus) {
        if (task.status == target) return
        if (task.status == TaskStatus.Completed && target != TaskStatus.Open) return
        if (target == TaskStatus.Completed || task.status == TaskStatus.Completed) {
            if (target == TaskStatus.Completed) requestCompletion(task) else setCompletion(task, false)
        } else {
            optimisticReorder(statusMovePlacements(_state.value.tasks, task, target), "Moved to ${target.label}")
        }
    }

    fun dropTask(task: BattleTask, target: TaskStatus, targetIndex: Int) {
        if (target !in battlePlanStatuses) return
        if (task.status == TaskStatus.Completed && target != TaskStatus.Open) return
        if (task.status != target && (target == TaskStatus.Completed || task.status == TaskStatus.Completed)) {
            if (target == TaskStatus.Completed) requestCompletion(task) else setCompletion(task, false)
            if (_state.value.selectedStatus != target) {
                _state.update { it.copy(selectedStatus = target) }
                persistView()
            }
            return
        }
        val placements = dropTaskPlacements(
            tasks = _state.value.tasks,
            visible = _state.value.filteredTasks,
            moving = task,
            target = target,
            targetIndex = targetIndex,
        )
        optimisticReorder(placements, "Moved to ${target.label}")
        if (_state.value.selectedStatus != target) {
            _state.update { it.copy(selectedStatus = target) }
            persistView()
        }
    }

    private fun requestCompletion(task: BattleTask) {
        setCompletion(task, true)
    }

    private fun setCompletion(task: BattleTask, completed: Boolean) {
        if (_state.value.saving) return
        _state.update { it.copy(saving = true, message = null) }
        viewModelScope.launch {
            if (completed) {
                taskCompletion.transition(task.id, task.status, TaskStatus.Completed).fold(
                    onSuccess = {
                        _state.update { it.copy(saving = false) }
                        load(showSpinner = false)
                    },
                    onFailure = {
                        _state.update { it.copy(saving = false) }
                        refreshAfterTaskCompletion()
                    },
                )
            } else {
                taskCompletion.transition(task.id, task.status, TaskStatus.Open).fold(
                    onSuccess = {
                        _state.update { state -> state.copy(saving = false) }
                        load(showSpinner = false)
                    },
                    onFailure = {
                        _state.update { it.copy(saving = false) }
                        refreshAfterTaskCompletion()
                    },
                )
            }
        }
    }

    fun refreshAfterTaskCompletion() = load(showSpinner = false)

    fun setBlocked(task: BattleTask, blocked: Boolean, reason: String?) {
        if (task.status == TaskStatus.Completed) return
        mutate(if (blocked) "Task blocked" else "Task unblocked") {
            repository.patchBattleTask(
                task.id,
                BattleTaskPatch(
                    isBlocked = PatchField.of(blocked),
                    blockingReason = if (blocked) PatchField.of(reason?.trim().orEmpty()) else PatchField.Null,
                ),
            )
        }
    }

    fun archiveCompleted() {
        val ids = _state.value.completedForArchive.map { it.id }
        if (ids.isNotEmpty()) mutate("Archived ${ids.size} completed task${if (ids.size == 1) "" else "s"}") { repository.archiveCompletedBattleTasks(ids) }
    }

    fun restoreArchived(task: BattleTask) = mutate("Task restored") { repository.unarchiveBattleTask(task.id) }
    fun restoreTrashed(task: BattleTask) = mutate("Task restored", onSuccess = { invalidateUndo(task.id) }) { repository.restoreBattleTask(task.id) }

    fun requestTrash(task: BattleTask) = _state.update { it.copy(pendingTrashTask = task) }
    fun dismissTrash() = _state.update { it.copy(pendingTrashTask = null) }

    fun confirmTrash() {
        val task = _state.value.pendingTrashTask ?: return
        if (_state.value.saving) return
        _state.update { it.copy(pendingTrashTask = null, message = null) }
        viewModelScope.launch {
            repository.trashBattleTask(task.id).fold(
                onSuccess = {
                    offerUndo(task.id, task.title, it)
                    applyRemovedTask(task.id)
                },
                onFailure = { error -> _state.update { it.copy(message = error.apiError.message) } },
            )
        }
    }

    fun requestPermanentDelete(task: BattleTask) = _state.update { it.copy(permanentDeleteTask = task) }
    fun dismissPermanentDelete() = _state.update { it.copy(permanentDeleteTask = null) }
    fun confirmPermanentDelete() {
        val task = _state.value.permanentDeleteTask ?: return
        _state.update { it.copy(permanentDeleteTask = null) }
        mutate("Task permanently deleted", onSuccess = { invalidateUndo(task.id) }) { repository.permanentlyDeleteBattleTask(task.id) }
    }

    fun prepareProjectDelete(project: Project) {
        _state.update { it.copy(deleteSummaryLoading = true, message = null) }
        viewModelScope.launch {
            val collections = TaskCollection.entries.map { repository.listBattleTasks(it) }
            val error = collections.firstNotNullOfOrNull { it.exceptionOrNull() }
            if (error != null) _state.update { it.copy(deleteSummaryLoading = false, message = error.apiError.message) }
            else _state.update { it.copy(deleteSummaryLoading = false, projectDeleteSummary = ProjectDeleteSummary(project, collections.sumOf { result -> result.getOrThrow().items.countProjectTasks(project.id) })) }
        }
    }

    fun dismissProjectDelete() = _state.update { it.copy(projectDeleteSummary = null) }
    fun confirmProjectDelete() {
        val project = _state.value.projectDeleteSummary?.project ?: return
        _state.update { it.copy(projectDeleteSummary = null) }
        mutate("Project deleted", onSuccess = { projectDrafts.remove(project.id) }) { repository.deleteProject(project.id) }
    }

    private fun optimisticReorder(placements: List<TaskPlacement>, message: String) {
        if (_state.value.saving || placements.isEmpty()) return
        val previous = _state.value.tasks
        val byId = placements.associateBy { it.taskId }
        val next = previous.map { task -> byId[task.id]?.let { task.copy(status = it.status, position = it.position) } ?: task }
        _state.update { it.copy(tasks = next, saving = true, message = null) }
        viewModelScope.launch {
            repository.reorderBattleTasks(placements).fold(
                onSuccess = { _state.update { it.copy(saving = false, message = message) }; load(false) },
                onFailure = { error -> _state.update { it.copy(tasks = previous, saving = false, message = error.apiError.message) } },
            )
        }
    }



    private fun mutate(successMessage: String?, onSuccess: () -> Unit = {}, operation: suspend () -> Result<*>) {
        if (_state.value.saving) return
        _state.update { it.copy(saving = true, message = null) }
        viewModelScope.launch {
            operation().fold(
                onSuccess = { onSuccess(); _state.update { it.copy(saving = false, showComposer = false, message = successMessage) }; load(false) },
                onFailure = { error -> _state.update { it.copy(saving = false, message = error.apiError.message) } },
            )
        }
    }

    private fun persistView() {
        val current = _state.value
        viewModelScope.launch {
            repository.setBattlePlanView(
                BattlePlanPreferences(
                    scope = current.selectedScope.preferenceKey, status = current.selectedStatus,
                    sort = current.sort, hideCompleted = current.hideCompleted, showDetails = current.showDetails,
                    urgency = current.urgencyFilter, importance = current.importanceFilter, taskTypes = current.taskTypeFilter,
                ),
            )
        }
    }

    private fun persistComposer(): Boolean {
        val state = _state.value
        val draft = state.composerDraft
        val initialDraft = state.composerInitialDraft
        val storage = draftStorage
        if (storage != null) {
            val savedResult = runCatching {
                val saved = SavedComposer(
                    state.showComposer, draft, initialDraft, state.composerCreatedTaskId, state.composerNextSubtask,
                    state.composerOperationId,
                )
                storage.save(Json.encodeToString(saved))
            }.onFailure { _state.update { it.copy(composerError = "Could not retain the Task draft on this device.") } }
            return savedResult.isSuccess
        }
        savedStateHandle[COMPOSER_VISIBLE] = state.showComposer
        savedStateHandle["battlePlan.composer.subtasks"] = ArrayList(draft.subtasks)
        savedStateHandle["battlePlan.composer.createdTaskId"] = state.composerCreatedTaskId
        savedStateHandle["battlePlan.composer.nextSubtask"] = state.composerNextSubtask
        savedStateHandle[COMPOSER_TITLE] = draft.title
        savedStateHandle[COMPOSER_DESCRIPTION] = draft.description
        savedStateHandle[COMPOSER_STATUS] = draft.status.name
        savedStateHandle[COMPOSER_PROJECT_ID] = draft.projectId
        savedStateHandle[COMPOSER_TASK_TYPE_ID] = draft.taskTypeId
        savedStateHandle["battlePlan.composer.cleared"] = draft.typeCleared
        savedStateHandle["battlePlan.composer.path"] = draft.pendingTypePath
        savedStateHandle[COMPOSER_URGENCY] = draft.urgency?.name
        savedStateHandle[COMPOSER_IMPORTANCE] = draft.importance?.name
        savedStateHandle[COMPOSER_DEADLINE_MODE] = draft.deadlineMode.name
        savedStateHandle[COMPOSER_DEADLINE_DATE] = draft.deadlineDate
        savedStateHandle[COMPOSER_DEADLINE_TIME] = draft.deadlineTime
        savedStateHandle[COMPOSER_REMINDER_ENABLED] = draft.reminderEnabled
        savedStateHandle[COMPOSER_REMINDER_DATE] = draft.reminderDate
        savedStateHandle[COMPOSER_REMINDER_TIME] = draft.reminderTime
        savedStateHandle[COMPOSER_READY] = draft.readyToPlan
        savedStateHandle[COMPOSER_MORE_OPEN] = draft.moreOpen
        savedStateHandle[COMPOSER_DIRTY] = draft.dirty
        savedStateHandle[COMPOSER_INITIAL_STATUS] = initialDraft.status.name
        savedStateHandle[COMPOSER_INITIAL_PROJECT_ID] = initialDraft.projectId
        return true
    }

    private fun clearSavedComposer(): Boolean {
        val storage = draftStorage
        if (storage != null) return runCatching { storage.clear() }.onFailure {
            _state.update { it.copy(composerError = "Could not clear the saved Task draft on this device.") }
        }.isSuccess
        listOf("battlePlan.composer.subtasks", "battlePlan.composer.createdTaskId", "battlePlan.composer.nextSubtask").forEach { savedStateHandle.remove<Any?>(it) }
        COMPOSER_KEYS.forEach { key -> savedStateHandle.remove<Any?>(key) }
        return true
    }

    companion object {
        private val TIME_FORMAT = DateTimeFormatter.ofPattern("HH:mm")
        private const val COMPOSER_VISIBLE = "battlePlan.composer.visible"
        private const val COMPOSER_TITLE = "battlePlan.composer.title"
        private const val COMPOSER_DESCRIPTION = "battlePlan.composer.description"
        private const val COMPOSER_STATUS = "battlePlan.composer.status"
        private const val COMPOSER_PROJECT_ID = "battlePlan.composer.projectId"
        private const val COMPOSER_TASK_TYPE_ID = "battlePlan.composer.taskTypeId"
        private const val COMPOSER_URGENCY = "battlePlan.composer.urgency"
        private const val COMPOSER_IMPORTANCE = "battlePlan.composer.importance"
        private const val COMPOSER_DEADLINE_MODE = "battlePlan.composer.deadlineMode"
        private const val COMPOSER_DEADLINE_DATE = "battlePlan.composer.deadlineDate"
        private const val COMPOSER_DEADLINE_TIME = "battlePlan.composer.deadlineTime"
        private const val COMPOSER_REMINDER_ENABLED = "battlePlan.composer.reminderEnabled"
        private const val COMPOSER_REMINDER_DATE = "battlePlan.composer.reminderDate"
        private const val COMPOSER_REMINDER_TIME = "battlePlan.composer.reminderTime"
        private const val COMPOSER_READY = "battlePlan.composer.ready"
        private const val COMPOSER_MORE_OPEN = "battlePlan.composer.moreOpen"
        private const val COMPOSER_DIRTY = "battlePlan.composer.dirty"
        private const val COMPOSER_INITIAL_STATUS = "battlePlan.composer.initialStatus"
        private const val COMPOSER_INITIAL_PROJECT_ID = "battlePlan.composer.initialProjectId"
        private val COMPOSER_KEYS = listOf(
            COMPOSER_VISIBLE, COMPOSER_TITLE, COMPOSER_DESCRIPTION, COMPOSER_STATUS,
            COMPOSER_PROJECT_ID, COMPOSER_TASK_TYPE_ID, COMPOSER_URGENCY, COMPOSER_IMPORTANCE,
            COMPOSER_DEADLINE_MODE, COMPOSER_DEADLINE_DATE, COMPOSER_DEADLINE_TIME,
            COMPOSER_REMINDER_ENABLED, COMPOSER_REMINDER_DATE, COMPOSER_REMINDER_TIME,
            COMPOSER_READY, COMPOSER_MORE_OPEN, COMPOSER_DIRTY,
            COMPOSER_INITIAL_STATUS, COMPOSER_INITIAL_PROJECT_ID,
        )
    }
}

internal const val UnavailableChoice = "Unavailable"

/** A draft can outlive the Project or Task Type it chose. Keep it editable until the person picks a replacement. */
internal fun unavailableChoice(draft: TaskComposerDraft, projects: List<Project>, types: List<TaskType>): String? {
    val label = when {
        draft.projectId != null && projects.none { it.id == draft.projectId } -> "Project"
        draft.taskTypeId != null && types.none { it.id == draft.taskTypeId } -> "Task Type"
        else -> return null
    }
    return "This $label is no longer available. Choose another before adding the Task."
}

internal fun TaskComposerDraft.resolved(ids: Map<Int, Int>) =
    copy(projectId = projectId?.let { ids[it] ?: it }, taskTypeId = taskTypeId?.let { ids[it] ?: it })

/** Save the default this draft displays. A default for an earlier title does not apply. */
internal fun TaskComposerDraft.withShownType(shown: ShownTaskType?) =
    if (shown == null || taskTypeId != null || pendingTypePath != null || typeCleared || shown.name != inferenceName(title)) this
    else copy(taskTypeId = shown.typeId, pendingTypePath = shown.path)

/** Omits unanswered fields. An explicit null type would mean Unset and cancel classification. */
internal fun BattleTaskCreate.queuedValues() = ApiFactory.json.encodeToJsonElement(toDto()).jsonObject

sealed interface TaskComposerValidation {
    data class Valid(val request: BattleTaskCreate) : TaskComposerValidation
    data class Invalid(val message: String) : TaskComposerValidation
}

internal fun validateTaskComposer(draft: TaskComposerDraft, timezone: String): TaskComposerValidation {
    if (draft.subtasks.any { it.isBlank() || it.length > 500 }) return TaskComposerValidation.Invalid("Subtask names must contain 1 to 500 characters.")
    if (draft.title.isBlank()) return TaskComposerValidation.Invalid("Task title is required.")
    if (draft.title.length > 500) return TaskComposerValidation.Invalid("Task title must be 500 characters or fewer.")
    val taskValidation = validateTaskDraft(
        TaskDetailUiState(
            title = draft.title,
            timezone = timezone,
            deadlineMode = draft.deadlineMode,
            deadlineDate = draft.deadlineDate,
            deadlineTime = draft.deadlineTime,
            reminderEnabled = draft.reminderEnabled,
            reminderDate = draft.reminderDate,
            reminderTime = draft.reminderTime,
        ),
    )
    if (taskValidation is TaskDraftValidation.Invalid) return TaskComposerValidation.Invalid(taskValidation.message)
    taskValidation as TaskDraftValidation.Valid
    return TaskComposerValidation.Valid(
        BattleTaskCreate(
            title = draft.title.trim(),
            description = draft.description.trim(),
            readyToPlan = draft.readyToPlan,
            status = draft.status.takeIf { it == TaskStatus.Open || it == TaskStatus.InProgress } ?: TaskStatus.Open,
            projectId = draft.projectId,
            taskTypeId = draft.taskTypeId, typeCleared = draft.typeCleared, pendingTypePath = draft.pendingTypePath,
            urgency = draft.urgency,
            importance = draft.importance,
            deadlineDate = taskValidation.deadlineDate,
            deadlineAt = taskValidation.deadlineAt,
            reminderAt = taskValidation.reminderAt,
        ),
    )
}

internal fun initialComposerDraft(scope: BattlePlanScope, selectedStatus: TaskStatus): TaskComposerDraft =
    TaskComposerDraft(
        status = selectedStatus.takeIf { it == TaskStatus.Open || it == TaskStatus.InProgress } ?: TaskStatus.Open,
        projectId = scope.projectId.takeIf { scope.kind == BattlePlanScopeKind.Project },
    )

internal fun restoreComposerDraft(handle: SavedStateHandle): TaskComposerDraft = TaskComposerDraft(
    subtasks = handle.get<ArrayList<String>>("battlePlan.composer.subtasks")?.toList().orEmpty(),
    title = handle["battlePlan.composer.title"] ?: "",
    description = handle["battlePlan.composer.description"] ?: "",
    status = handle.get<String>("battlePlan.composer.status")?.let { runCatching { TaskStatus.valueOf(it) }.getOrNull() }
        ?.takeIf { it == TaskStatus.Open || it == TaskStatus.InProgress } ?: TaskStatus.Open,
    projectId = handle["battlePlan.composer.projectId"],
    taskTypeId = handle["battlePlan.composer.taskTypeId"],
    typeCleared = handle["battlePlan.composer.cleared"] ?: false,
    pendingTypePath = handle["battlePlan.composer.path"],
    urgency = handle.get<String>("battlePlan.composer.urgency")?.let { runCatching { PriorityLevel.valueOf(it) }.getOrNull() },
    importance = handle.get<String>("battlePlan.composer.importance")?.let { runCatching { PriorityLevel.valueOf(it) }.getOrNull() },
    deadlineMode = handle.get<String>("battlePlan.composer.deadlineMode")?.let { runCatching { TaskDeadlineMode.valueOf(it) }.getOrNull() }
        ?: TaskDeadlineMode.None,
    deadlineDate = handle["battlePlan.composer.deadlineDate"] ?: "",
    deadlineTime = handle["battlePlan.composer.deadlineTime"] ?: "",
    reminderEnabled = handle["battlePlan.composer.reminderEnabled"] ?: false,
    reminderDate = handle["battlePlan.composer.reminderDate"] ?: "",
    reminderTime = handle["battlePlan.composer.reminderTime"] ?: "",
    readyToPlan = handle["battlePlan.composer.ready"] ?: false,
    moreOpen = handle["battlePlan.composer.moreOpen"] ?: false,
    dirty = handle["battlePlan.composer.dirty"] ?: false,
)

internal fun restoreComposerInitialDraft(handle: SavedStateHandle): TaskComposerDraft = TaskComposerDraft(
    status = handle.get<String>("battlePlan.composer.initialStatus")?.let { runCatching { TaskStatus.valueOf(it) }.getOrNull() }
        ?.takeIf { it == TaskStatus.Open || it == TaskStatus.InProgress } ?: TaskStatus.Open,
    projectId = handle["battlePlan.composer.initialProjectId"],
)

internal fun statusMovePlacements(tasks: List<BattleTask>, moving: BattleTask, target: TaskStatus): List<TaskPlacement> {
    val targetTasks = tasks.filter { it.id != moving.id && it.status == target }.sortedBy { it.position }
    val sourceTasks = tasks.filter { it.id != moving.id && it.status == moving.status }.sortedBy { it.position }
    return sourceTasks.mapIndexed { index, item -> TaskPlacement(item.id, moving.status, index) } +
        targetTasks.mapIndexed { index, item -> TaskPlacement(item.id, target, index) } +
        TaskPlacement(moving.id, target, targetTasks.size)
}

internal fun dropTaskPlacements(
    tasks: List<BattleTask>,
    visible: List<BattleTask>,
    moving: BattleTask,
    target: TaskStatus,
    targetIndex: Int,
): List<TaskPlacement> {
    val sourceStatus = moving.status
    val source = tasks.filter { it.id != moving.id && it.status == sourceStatus }.sortedBy { it.position }
    val destination = if (sourceStatus == target) source.toMutableList()
    else tasks.filter { it.id != moving.id && it.status == target }.sortedBy { it.position }.toMutableList()
    val visibleDestination = visible.filter { it.id != moving.id && it.status == target }
    val clamped = targetIndex.coerceIn(0, visibleDestination.size)
    val beforeId = visibleDestination.getOrNull(clamped)?.id
    val afterId = visibleDestination.getOrNull(clamped - 1)?.id
    val insertion = when {
        beforeId != null -> destination.indexOfFirst { it.id == beforeId }.takeIf { it >= 0 } ?: destination.size
        afterId != null -> (destination.indexOfFirst { it.id == afterId } + 1).coerceAtLeast(0)
        else -> destination.size
    }
    destination.add(insertion.coerceIn(0, destination.size), moving.copy(status = target))
    val targetPlacements = destination.mapIndexed { position, item -> TaskPlacement(item.id, target, position) }
    if (sourceStatus == target) return targetPlacements
    return source.mapIndexed { position, item -> TaskPlacement(item.id, sourceStatus, position) } + targetPlacements
}

private fun Set<String>.toggle(value: String): Set<String> = if (value in this) this - value else this + value

private fun BattlePlanPreferences.resolveScope(projects: List<Project>): BattlePlanScope = when {
    scope == "admin" -> BattlePlanScope.Admin
    scope.startsWith("project:") -> scope.substringAfter(':').toIntOrNull()?.let { id -> projects.firstOrNull { it.id == id } }?.let(BattlePlanScope::project) ?: BattlePlanScope.All
    else -> BattlePlanScope.All
}

private fun List<BattleTask>.countProjectTasks(projectId: Int): Int = count { it.projectId == projectId }

internal fun List<BattleTask>.inScope(scope: BattlePlanScope): List<BattleTask> = when (scope.kind) {
    BattlePlanScopeKind.All -> this
    BattlePlanScopeKind.Admin -> filter { it.projectId == null }
    BattlePlanScopeKind.Project -> filter { it.projectId == scope.projectId }
}

val TaskStatus.label: String get() = when (this) {
    TaskStatus.Open -> "To Do"
    TaskStatus.InProgress -> "Active"
    TaskStatus.Blocked -> "Blocked"
    TaskStatus.Completed -> "Done"
}

internal val battlePlanStatuses = listOf(
    TaskStatus.Open,
    TaskStatus.InProgress,
    TaskStatus.Completed,
)

val BattlePlanSort.label: String get() = when (this) {
    BattlePlanSort.Manual -> "Manual order"
    BattlePlanSort.Deadline -> "Deadline"
    BattlePlanSort.Urgency -> "Urgency"
    BattlePlanSort.Importance -> "Importance"
}
