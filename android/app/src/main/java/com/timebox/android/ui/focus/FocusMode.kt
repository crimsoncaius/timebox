package com.timebox.android.ui.focus

import com.timebox.android.ui.components.ContextualHelp
import com.timebox.android.data.primaryIdentity
import kotlinx.coroutines.launch
import com.timebox.android.data.BattleTask
import com.timebox.android.data.TaskStatus
import com.timebox.android.data.flattenBattleTasks
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.BorderStroke
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.Alignment
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import com.timebox.android.ui.day.ActivityTracking
import com.timebox.android.ui.day.CurrentActivityNotesSheet
import com.timebox.android.data.ActivityRepository
import com.timebox.android.data.remote.ActualBlockDto
import com.timebox.android.ui.plannerFocusController
import com.timebox.android.ui.plannerUndoLifecycle
import com.timebox.android.ui.rememberRepository
import com.timebox.android.ui.rememberTaskCompletion
import com.timebox.android.ui.theme.TimeboxTheme

/** The Focus row for the Settings "Focus & check-ins" group. */
@Composable fun FocusWakeSettingRow() {
    val controller = plannerFocusController()
    val state by controller.state.collectAsState()
    com.timebox.android.ui.components.SettingRow(
        title = "Keep display awake in Focus",
    ) {
        ContextualHelp("Keep display awake in Focus", "Battery policy applies; manual locking still works.")
        com.timebox.android.ui.components.TimeboxSwitch(checked = state.wake, onCheckedChange = controller::setWake, label = "Keep display awake in Focus")
    }
}

@Composable fun FocusMode(active: Boolean, repository: ActivityRepository, onTaskChanged: () -> Unit = {}) {
    // A remote Stop exits Focus. Keep the original editor alive until the
    // user saves or deliberately discards the draft.
    var notes by remember(repository) { mutableStateOf<ActualBlockDto?>(null) }
    if (active) RunningFocus(repository, onTaskChanged) { notes = it }
    notes?.let { actual -> CurrentActivityNotesSheet(actual, repository) { notes = null } }
}

@Composable private fun RunningFocus(repository: ActivityRepository, onTaskChanged: () -> Unit, onNotes: (ActualBlockDto) -> Unit) {
    val controller = plannerFocusController()
    val state by controller.state.collectAsState()
    val owner = LocalLifecycleOwner.current
    val view = LocalView.current
    var wakeMessage by remember { mutableStateOf<String?>(null) }
    DisposableEffect(view, owner, state.wake) {
        fun update() {
            try { view.keepScreenOn = state.wake && owner.lifecycle.currentState.isAtLeast(Lifecycle.State.RESUMED); wakeMessage = null }
            catch (_: Exception) { wakeMessage = "The display may sleep. Focus and recording continue." }
        }
        val observer = LifecycleEventObserver { _, _ -> update() }
        owner.lifecycle.addObserver(observer); update()
        onDispose { owner.lifecycle.removeObserver(observer); view.keepScreenOn = false }
    }
    BackHandler { controller.exit() }
    Surface(Modifier.fillMaxSize(), color = TimeboxTheme.colors.bg) {
        Column(Modifier.fillMaxSize().safeDrawingPadding().imePadding().padding(horizontal = 24.dp)) {
            Row(Modifier.fillMaxWidth().padding(vertical = 12.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.SpaceBetween) {
                Text("FOCUS", style = TimeboxTheme.type.kicker, color = TimeboxTheme.colors.actual)
                OutlinedButton(onClick = controller::exit, border = BorderStroke(1.dp, TimeboxTheme.colors.hairline), modifier = Modifier.heightIn(min = 48.dp)) {
                    Text("Exit Focus", style = TimeboxTheme.type.button, color = TimeboxTheme.colors.on)
                }
            }
            wakeMessage?.let { Text(it, style = TimeboxTheme.type.bodySmall, color = TimeboxTheme.colors.onVariant) }
            state.error?.let { Text(it, color = TimeboxTheme.colors.error) }
            ActivityTracking(taskTypes = emptyList(), onChanged = {}, repository = repository, focus = true,
                onFocusNotes = onNotes, focusTask = { elapsed -> FocusTask(repository, onTaskChanged, elapsed) })
        }
    }
}

@Composable private fun FocusTask(activityRepository: ActivityRepository, onTaskChanged: () -> Unit, elapsed: @Composable () -> Unit) {
    val activity by activityRepository.state.collectAsState()
    val repository = rememberRepository()
    val taskCompletion = rememberTaskCompletion()
    val undoLifecycle = plannerUndoLifecycle()
    val taskId = activity.snapshot?.current?.taskId
    val notice by undoLifecycle.notice.collectAsState()
    var task by remember(taskId) { mutableStateOf<BattleTask?>(null) }
    var error by remember(taskId) { mutableStateOf<String?>(null) }
    var busy by remember(taskId) { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    LaunchedEffect(taskId, notice?.id) { if (taskId != null) repository.listBattleTasks().onSuccess { task = it.items.flattenBattleTasks().find { it.id == taskId } } }
    if (task == null || task?.id != taskId) elapsed()
    task?.takeIf { it.id == taskId }?.let { current ->
        val colors = TimeboxTheme.colors
        val activityTitle = activity.snapshot?.current?.let { it.primaryIdentity() }
        if (current.title != activityTitle) Text(current.title, style = TimeboxTheme.type.sectionTitle, color = colors.onVariant)
        elapsed()
        Spacer(Modifier.height(24.dp))
        if (current.subtasks.isNotEmpty()) Text("SUBTASKS · ${current.subtasks.count { it.checked }} / ${current.subtasks.size}", style = TimeboxTheme.type.kicker, color = colors.actual)
        current.subtasks.forEach { subtask -> Row(Modifier.fillMaxWidth().heightIn(min = 52.dp), verticalAlignment = Alignment.CenterVertically) {
            Checkbox(checked = subtask.checked, enabled = !busy && current.status != TaskStatus.Completed, onCheckedChange = { checked ->
                busy = true; scope.launch {
                    (if (checked) repository.checkSubtask(subtask.id) else repository.uncheckSubtask(subtask.id)).onSuccess { next ->
                        if (task?.id == current.id) task = task?.copy(subtasks = task!!.subtasks.map { if (it.id == next.id) next else it })
                    }.onFailure { error = "Could not update Subtask." }; busy = false
                }
            }, colors = CheckboxDefaults.colors(checkedColor = colors.actual))
            Text(subtask.title, style = TimeboxTheme.type.body, color = if (subtask.checked) colors.onVariant else colors.on,
                textDecoration = if (subtask.checked) TextDecoration.LineThrough else TextDecoration.None)
        }
            HorizontalDivider(color = colors.hairline)
        }
        if (current.status != TaskStatus.Completed) OutlinedButton(modifier = Modifier.fillMaxWidth().padding(top = 16.dp).heightIn(min = 48.dp), border = BorderStroke(1.dp, colors.hairline), enabled = !busy, onClick = {
            busy = true; scope.launch {
                taskCompletion.transition(current.id, current.status, TaskStatus.Completed).onSuccess { if (task?.id == current.id) task = it; onTaskChanged() }.onFailure { error = "Could not complete Task." }; busy = false
            }
        }) { Text("Complete Task") }
        notice?.let { saved ->
            com.timebox.android.ui.undo.UndoNoticeHost(
                notice = saved,
                onUndo = { undoLifecycle.undo(saved.id) },
                onDismiss = { undoLifecycle.dismiss(saved.id) },
                onExpiryFinished = { undoLifecycle.finishExpiry(saved.id) },
            )
        }
        error?.let { Text(it) }
    }
}
