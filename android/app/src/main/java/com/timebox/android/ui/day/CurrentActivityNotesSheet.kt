package com.timebox.android.ui.day

import com.timebox.android.data.primaryIdentity
import com.timebox.android.data.secondaryIdentity
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import com.timebox.android.ui.rememberRepository
import com.timebox.android.data.ActivityRepository
import com.timebox.android.data.ApiErrorException
import com.timebox.android.data.BattleTask
import com.timebox.android.data.CurrentNoteChanged
import com.timebox.android.data.Lane
import com.timebox.android.data.TaskCollection
import com.timebox.android.data.TaskStatus
import com.timebox.android.data.TimeboxRepository
import com.timebox.android.data.flattenBattleTasks
import com.timebox.android.data.matchesNotesTarget
import com.timebox.android.data.parseActivityInstant
import com.timebox.android.data.remote.ActualBlockDto
import com.timebox.android.ui.components.DialogTone
import com.timebox.android.ui.components.SheetField
import com.timebox.android.ui.components.SheetHelp
import com.timebox.android.ui.components.SheetPrimary
import com.timebox.android.ui.components.SheetTextField
import com.timebox.android.ui.components.TimeboxDialog
import com.timebox.android.ui.components.TimeboxSheet
import com.timebox.android.ui.elapsedDuration
import com.timebox.android.ui.theme.TimeboxTheme
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.time.Duration
import retrofit2.HttpException

private enum class NotesConflict(val label: String, val message: String) {
    Ended("Activity ended", "This activity ended. You can still copy your text."),
    Changed("Activity changed", "The Current Activity changed. You can still copy your text."),
    Description("Description changed", "The Task Description changed. You can still copy your text."),
}

@Composable
internal fun CurrentActivityNotesSheet(
    actual: ActualBlockDto,
    activityRepository: ActivityRepository,
    repository: TimeboxRepository = rememberRepository(),
    onDismiss: () -> Unit,
) {
    val activityState by activityRepository.state.collectAsState()
    val current = activityState.snapshot?.current
    val synced = repository.battlePlanSync?.view?.collectAsState()?.value
    val latest = synced?.tasks?.items?.firstOrNull { it.id == actual.taskId }
    val linked = actual.taskId != null
    val fieldName = if (linked) "Task Description" else "Supporting Note"
    val fieldLabel = if (linked) "Task description" else "Supporting note"
    val title = actual.primaryIdentity()
    var task by remember(actual.id) { mutableStateOf<BattleTask?>(null) }
    var loading by remember(actual.id) { mutableStateOf(linked) }
    val baseline = if (linked) task?.description.orEmpty() else actual.note.orEmpty()
    var edit by remember(actual.id) { mutableStateOf<String?>(null) }
    val draft = edit ?: baseline
    val changed = draft != baseline
    var discard by remember(actual.id) { mutableStateOf(false) }
    var rejected by remember(actual.id) { mutableStateOf<NotesConflict?>(null) }
    var saving by remember(actual.id) { mutableStateOf(false) }
    var error by remember(actual.id) { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()
    val colors = TimeboxTheme.colors
    val online = !activityState.offline && !activityState.pending && actual.id > 0
    val readOnly = when {
        task?.deletedAt != null || actual.task?.deletedAt != null -> "in Trash"
        task?.archivedAt != null || actual.task?.archivedAt != null -> "archived"
        task?.status == TaskStatus.Completed || actual.task?.status == "completed" -> "completed"
        else -> null
    }
    val conflict = when {
        current == null || current.id != actual.id || current.endAt != null -> NotesConflict.Ended
        !current.matchesNotesTarget(actual) -> NotesConflict.Changed
        linked && task != null && readOnly == null && (
            latest != null && (latest.description != baseline || latest.archivedAt != null ||
                latest.deletedAt != null || latest.status == TaskStatus.Completed) ||
            current.task?.archivedAt != null || current.task?.deletedAt != null || current.task?.status == "completed"
        ) -> NotesConflict.Description
        else -> rejected
    }

    LaunchedEffect(actual.id, actual.taskId) {
        if (!linked) return@LaunchedEffect
        val collection = when {
            actual.task?.deletedAt != null -> TaskCollection.Trash
            actual.task?.archivedAt != null -> TaskCollection.Archived
            else -> TaskCollection.Active
        }
        val cached = actual.taskId?.let(repository::syncedTask)
        if (cached != null) {
            task = cached
            loading = false
            return@LaunchedEffect
        }
        repository.listBattleTasks(collection).fold(
            onSuccess = { result ->
                task = result.items.flattenBattleTasks().find { it.id == actual.taskId }
                if (task == null) error = "Could not load this Task Description."
            },
            onFailure = { error = "Could not load this Task Description. Check your connection and try again." },
        )
        loading = false
    }

    val now by produceState(activityRepository.now()) {
        while (true) { delay(30_000); value = activityRepository.now() }
    }
    val running = elapsedDuration(Duration.between(parseActivityInstant(actual.startAt), now).toMinutes().coerceAtLeast(0))
    val save: () -> Unit = {
        saving = true
        error = null
        scope.launch {
            val result = if (linked) {
                repository.updateCurrentDescription(actual, baseline, draft)
            } else {
                activityRepository.updateCurrentNoteOnline(actual, draft)
            }
            result.onSuccess {
                onDismiss()
            }.onFailure { failure ->
                val status = (failure as? ApiErrorException)?.error?.statusCode ?: (failure as? HttpException)?.code()
                if (failure is CurrentNoteChanged || status == 409 || status == 422) {
                    rejected = if (linked) NotesConflict.Description else NotesConflict.Changed
                    activityRepository.refresh()
                } else {
                    error = "Couldn’t confirm the save. Your text is still here. Reconnect and check Day."
                }
            }
            saving = false
        }
    }
    TimeboxSheet(
        lane = Lane.Actual,
        kicker = if (conflict == null) "Current activity" else "Activity notes",
        title = title,
        subtitle = if (conflict == null) listOfNotNull(actual.secondaryIdentity(), "running $running").joinToString(" · ") else null,
        onDismiss = { if (changed) discard = true else onDismiss() },
        dismissAllowed = !changed,
        busy = saving,
        primary = when {
            saving -> SheetPrimary.Disabled("Saving…")
            conflict != null -> SheetPrimary.Disabled(conflict.label)
            loading -> SheetPrimary.Disabled("Loading…")
            linked && task == null -> SheetPrimary.Disabled("Unavailable")
            readOnly != null -> SheetPrimary.Disabled("Read-only")
            !online -> SheetPrimary.Disabled("Connect to save")
            draft == baseline -> SheetPrimary.Disabled("No changes")
            else -> SheetPrimary.Action(if (linked) "Save description" else "Save note", save)
        },
    ) {
        when {
            loading -> SheetField(fieldLabel) { Text("Loading…", style = TimeboxTheme.type.body, color = colors.onVariant) }
            linked && task == null -> Unit
            readOnly != null -> SheetField(fieldLabel) {
                Text(draft.ifBlank { "No Task Description." }, style = TimeboxTheme.type.body, color = colors.onVariant)
                SheetHelp("This linked Task is $readOnly, so its Task Description is read-only.")
            }
            else -> {
                SheetTextField(
                    value = draft,
                    onValueChange = { edit = it; error = null },
                    label = fieldLabel,
                    placeholder = if (linked) "Add context for this task" else "What are you working on?",
                    enabled = !saving,
                    singleLine = false,
                    minLines = 5,
                )
                if (conflict == null) {
                    SheetHelp(if (linked) "Replaces this task's whole description." else "Replaces the running block's whole note.")
                    if (!online) SheetHelp("Connect to save notes.", color = colors.error)
                }
            }
        }
        (conflict?.message ?: error)?.let { SheetHelp(it, color = colors.error) }
    }
    if (discard) TimeboxDialog(
        title = "Discard $fieldName changes?",
        body = null,
        onDismiss = { discard = false },
        primary = SheetPrimary.Action("Discard changes", onDismiss),
        lane = Lane.Actual,
        tone = DialogTone.Neutral,
        dismissLabel = "Keep editing",
    )
}
