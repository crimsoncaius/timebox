package com.timebox.android.ui.types

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.timebox.android.data.TaskType
import com.timebox.android.data.TimeboxRepository
import com.timebox.android.data.apiError
import com.timebox.android.data.rankTaskTypes
import com.timebox.android.data.remote.TaskTypeDeletePreview
import com.timebox.android.data.toModel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** One root path and the types beneath it, in the order the design renders them. */
data class TypeGroup(
    val root: String,
    val items: List<TaskType>,
)

data class TypesUiState(
    val groups: List<TypeGroup> = emptyList(),
    val input: String = "",
    val loading: Boolean = true,
    val saving: Boolean = false,
    val error: String? = null,
    val message: String? = null,
    /** The immutable review stays separate from background planner updates. */
    val pendingCascade: TaskTypeDeletePreview? = null,
    val deletionChanged: Boolean = false,
    val migrateBlocksTo: Int? = null,
    val renaming: TaskType? = null,
    val renameInput: String = "",
    val renameError: String? = null,
    val mergePreview: com.timebox.android.data.remote.TaskTypeMergePreview? = null,
    val mergeRevision: Long = 0,
    val collapsedIds: Set<Int> = emptySet(),
) {
    val renamePath: String
        get() = renameInput.split('/').joinToString("/") { it.trim().lowercase(java.util.Locale.ROOT) }

    fun toggleBranch(id: Int): TypesUiState = copy(
        collapsedIds = if (id in collapsedIds) collapsedIds - id else collapsedIds + id,
    )

    /** Search bypasses the outline without changing which branches are closed. */
    val visibleGroups: List<TypeGroup>
        get() {
            if (input.isBlank()) {
                if (collapsedIds.isEmpty()) return groups
                return groups.map { group ->
                    // Descendants are contiguous in outline order. Skip the whole closed subtree.
                    var hiddenPrefix: String? = null
                    group.copy(items = group.items.filter { type ->
                        if (hiddenPrefix?.let { type.name.startsWith(it) } == true) return@filter false
                        hiddenPrefix = if (type.id in collapsedIds) "${type.name}/" else null
                        true
                    })
                }
            }
            val matches = rankTaskTypes(groups.flatMap { it.items }, input).mapTo(mutableSetOf()) { it.id }
            return groups
                .map { group -> group.copy(items = group.items.filter { it.id in matches }) }
                .filter { it.items.isNotEmpty() }
        }
}

class TypesViewModel(private val repository: TimeboxRepository) : ViewModel() {

    private val _state = MutableStateFlow(TypesUiState())
    val state: StateFlow<TypesUiState> = _state.asStateFlow()

    init {
        repository.battlePlanSync?.let { sync ->
            viewModelScope.launch {
                sync.view.collect { window ->
                    if (window.tasks != null) _state.update { current ->
                        val usage = current.groups.flatMap { it.items }.associateBy { it.id }
                        current.copy(loading = false, groups = groupTaskTypes(window.taskTypes.map { type ->
                            usage[type.id]?.copy(name = type.name) ?: type
                        }))
                    }
                }
            }
        }
    }

    fun load() {
        _state.update { it.copy(loading = it.groups.isEmpty(), error = null) }
        viewModelScope.launch {
            repository.taskTypeUsage().fold(
                onSuccess = { types ->
                    val local = repository.battlePlanSync?.view?.value?.takeIf { it.tasks != null }
                    val usage = types.associateBy { it.id }
                    val rows = local?.taskTypes?.map { type -> usage[type.id]?.copy(name = type.name) ?: type } ?: types
                    _state.update { it.copy(groups = groupTaskTypes(rows), loading = false, error = null) }
                },
                onFailure = { e ->
                    _state.update { it.copy(loading = false, error = e.apiError.message) }
                },
            )
        }
    }

    fun toggleBranch(id: Int) = _state.update { it.toggleBranch(id) }

    fun onInputChange(value: String) = _state.update { it.copy(input = value) }

    fun beginRename(type: TaskType) {
        if (type.name == "unspecified" || _state.value.saving) return
        _state.update { it.copy(renaming = type, renameInput = type.name, renameError = null, mergePreview = null) }
    }

    fun changeRename(value: String) = _state.update { it.copy(renameInput = value, renameError = null, mergePreview = null) }

    fun cancelRename() {
        if (!_state.value.saving) _state.update { it.copy(renaming = null, renameError = null, mergePreview = null) }
    }

    fun saveRename() {
        val state = _state.value
        val type = state.renaming ?: return
        if (state.saving) return
        val name = state.renamePath
        if (name == type.name) return
        if (name.split('/').any { it.isEmpty() }) {
            _state.update { it.copy(renameError = "Enter a path with no empty segments.") }
            return
        }
        val target = state.groups.flatMap { it.items }.firstOrNull { it.name == name && it.id != type.id }
        if (target != null) { previewMerge(target.id); return }
        _state.update { it.copy(saving = true, renameError = null) }
        viewModelScope.launch {
            repository.renameTaskType(type.id, name, type.name).fold(
                onSuccess = {
                    _state.update { current -> current.copy(
                        groups = groupTaskTypes(current.groups.flatMap { it.items }.map { item ->
                            if (item.id == type.id || item.name.startsWith("${type.name}/"))
                                item.copy(name = name + item.name.removePrefix(type.name)) else item
                        }),
                        saving = false, renaming = null, message = "Renamed ${type.name} to $name",
                    ) }
                    load()
                },
                onFailure = { e -> _state.update { it.copy(saving = false, renameError = e.apiError.message) } },
            )
        }
    }

    private fun previewMerge(targetId: Int) {
        val type = _state.value.renaming ?: return
        _state.update { it.copy(saving = true, renameError = null) }
        viewModelScope.launch {
            repository.previewTaskTypeMerge(type.id, targetId).fold(
                onSuccess = { preview -> _state.update { it.copy(saving = false, mergePreview = preview) } },
                onFailure = { e -> _state.update { it.copy(saving = false, renameError = e.apiError.message) } },
            )
        }
    }

    fun backFromMerge() {
        if (!_state.value.saving) _state.update { it.copy(mergePreview = null, renameError = null) }
    }

    fun confirmMerge() {
        val preview = _state.value.mergePreview ?: return
        if (_state.value.saving) return
        _state.update { it.copy(saving = true, renameError = null) }
        viewModelScope.launch {
            repository.mergeTaskType(preview).fold(
                onSuccess = {
                    _state.update { it.copy(saving = false, renaming = null, mergePreview = null, mergeRevision = it.mergeRevision + 1, message = "Merged ${preview.sourceName} into ${preview.targetName}") }
                    load()
                },
                onFailure = { e ->
                    if (e.apiError.statusCode == 409) {
                        repository.previewTaskTypeMerge(preview.sourceId, preview.targetId).fold(
                            onSuccess = { refreshed -> _state.update { it.copy(saving = false, mergePreview = refreshed, renameError = "The branches changed. Review the refreshed changes and confirm again.") } },
                            onFailure = { _state.update { it.copy(saving = false, mergePreview = null, renameError = "The branches are no longer available. Close and reopen Task Types to refresh.") } },
                        )
                    } else _state.update { it.copy(saving = false, renameError = e.apiError.message) }
                },
            )
        }
    }

    fun consumeMessage() = _state.update { it.copy(message = null) }

    fun dismissCascadePrompt() {
        if (!_state.value.saving) _state.update { it.copy(pendingCascade = null, migrateBlocksTo = null) }
    }
    fun setMigrateBlocksTo(id: Int?) = _state.update { it.copy(migrateBlocksTo = id) }

    fun addType() {
        val name = _state.value.input.trim()
        if (name.isEmpty()) return
        _state.update { it.copy(saving = true) }
        viewModelScope.launch {
            repository.createTaskType(name).fold(
                onSuccess = { created ->
                    _state.update { state ->
                        val ancestors = state.groups.flatMap { it.items }
                            .filter { created.name.startsWith("${it.name}/") }
                            .map { it.id }
                        state.copy(
                            input = "",
                            saving = false,
                            message = "Added $name",
                            collapsedIds = state.collapsedIds - ancestors.toSet(),
                        )
                    }
                    load()
                },
                onFailure = { e ->
                    _state.update { it.copy(saving = false, message = e.apiError.message) }
                },
            )
        }
    }

    fun deleteType(type: TaskType) {
        if (type.name == "unspecified" || _state.value.saving) return
        val allTypes = _state.value.groups.flatMap { it.items }
        if (allTypes.any { it.id != type.id && it.name.startsWith("${type.name}/") }) {
            _state.update { it.copy(message = "Delete saved subpaths under ${type.name} first.") }
            return
        }
        if (type.id < 0) {
            _state.update { it.copy(message = "Wait for this Task Type to sync.") }
            return
        }
        _state.update { it.copy(saving = true) }
        viewModelScope.launch { reviewDeletion(type) }
    }

    private suspend fun reviewDeletion(type: TaskType, changed: Boolean = false) {
        repository.previewTaskTypeDeletion(type.id).fold(
            onSuccess = { preview ->
                val current = preview.taskType
                if (current.id != type.id || (type.createdAt != null && current.createdAt != type.createdAt)) {
                    finishDeletion("This Task Type was replaced. Choose a Task Type again.")
                    return
                }
                if (preview.previewToken.isBlank() || preview.goalSummaries.size != current.timeGoalUsageCount) {
                    finishDeletion("Could not verify the affected Time Goals. Refresh and try again.")
                    return
                }
                _state.update {
                    it.copy(saving = false, pendingCascade = preview, migrateBlocksTo = null,
                        deletionChanged = changed || current.name != type.name)
                }
                if (changed) load()
            },
            onFailure = { finishDeletion(it.apiError.message) },
        )
    }

    fun confirmDelete(reviewedToken: String, migrateTo: Int?) {
        val state = _state.value
        val preview = state.pendingCascade ?: return
        // A tap from the previous dialog cannot approve its replacement.
        if (state.saving || preview.previewToken != reviewedToken) return
        if (migrateTo != null && (state.migrateBlocksTo != migrateTo ||
                state.groups.none { group -> group.items.any { it.id == migrateTo } })) return
        _state.update { it.copy(saving = true) }
        viewModelScope.launch {
            repository.deleteTaskType(preview, migrateTo).fold(
                onSuccess = { finishDeletion("Deleted ${preview.taskType.name}") },
                onFailure = { error ->
                    if (error.apiError.statusCode == 412) reviewDeletion(preview.taskType.toModel(), changed = true)
                    else finishDeletion(error.apiError.message)
                },
            )
        }
    }

    private fun finishDeletion(message: String) {
        _state.update { it.copy(saving = false, pendingCascade = null, migrateBlocksTo = null, message = message) }
        load()
    }
}

// Sort separators before spaces and punctuation so coding/ai/tools stays with ai, ahead of ai research.
internal fun groupTaskTypes(types: List<TaskType>): List<TypeGroup> =
    types.sortedBy { it.name.lowercase().replace('/', '\u0000') }
        .groupBy { it.root }
        .map { (root, items) -> TypeGroup(root, items) }

val TaskType.hasTaskReferences: Boolean
    get() = taskUsageCount > 0 || recurringTemplateUsageCount > 0

val TaskType.totalUsageCount: Int
    get() = usageCount + taskUsageCount + recurringTemplateUsageCount + timeGoalUsageCount
