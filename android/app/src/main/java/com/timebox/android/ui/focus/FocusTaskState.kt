package com.timebox.android.ui.focus

import androidx.compose.runtime.Stable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import com.timebox.android.data.BattleTask
import com.timebox.android.data.Subtask
import com.timebox.android.data.SubtaskChangedMessage
import com.timebox.android.data.TimeboxRepository
import com.timebox.android.data.apiError
import com.timebox.android.data.flattenBattleTasks

/** The linked Task's instructions in Focus. Call from one thread. */
@Stable
internal class FocusTaskState(private val taskId: Int?, private val repository: TimeboxRepository) {
    var task by mutableStateOf<BattleTask?>(null)
        private set
    var error by mutableStateOf<String?>(null)
        private set
    var busy by mutableStateOf(false)
        private set

    // Reads and writes share one order. A read is used only if nothing newer was applied.
    private var issued = 0
    private var applied = 0

    /** A failed read keeps the last confirmed instructions. */
    suspend fun load() {
        val id = taskId ?: return
        val request = ++issued
        repository.listBattleTasks().onSuccess { list ->
            if (request < applied) return
            applied = request
            task = list.items.flattenBattleTasks().find { it.id == id }
        }
    }

    suspend fun check(subtask: Subtask, checked: Boolean) = write {
        // Send the title on screen, which another client may have replaced.
        (if (checked) repository.checkSubtask(subtask.id, subtask.title)
        else repository.uncheckSubtask(subtask.id, subtask.title)).onSuccess { next ->
            task = task?.let { it.copy(subtasks = it.subtasks.map { row -> if (row.id == next.id) next else row }) }
            error = null
        }.onFailure { cause ->
            val changed = cause.apiError.message == SubtaskChangedMessage
            error = if (changed) SubtaskChangedMessage else "Could not update Subtask."
            if (changed) load()
        }
    }

    suspend fun complete(transition: suspend (BattleTask) -> Result<BattleTask>) = write {
        val current = task ?: return@write
        transition(current).onSuccess { task = it; error = null }.onFailure { error = "Could not complete Task." }
    }

    private suspend fun write(block: suspend () -> Unit) {
        busy = true
        applied = ++issued
        try { block() } finally {
            // A read that overlapped this write may hold either side of it.
            applied = ++issued
            busy = false
        }
    }
}
