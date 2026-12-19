package com.timebox.android.ui.battleplan

import com.timebox.android.ui.components.ContextualHelp

import androidx.compose.foundation.clickable
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.*
import androidx.compose.material.icons.automirrored.outlined.Label
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.timebox.android.data.*
import com.timebox.android.ui.components.*
import com.timebox.android.ui.day.TaskTypePicker
import com.timebox.android.ui.theme.TimeboxTheme

/** Shared creation and routine details. Focused edits use the existing recurrence repository. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun RoutineScreen(
    state: RecurringEditorUiState,
    viewModel: RecurringEditorViewModel,
    onBack: () -> Unit,
    fromHabits: Boolean = false,
    onTrackExisting: (() -> Unit)? = null,
    onOpenTask: (Int) -> Unit = {},
    lifecycle: RecurringUiState? = null,
    lifecycleViewModel: RecurringViewModel? = null,
    onOpenDay: (java.time.LocalDate) -> Unit = {},
) {
    val newHabit = state.templateId == null && state.trackAsHabit && fromHabits
    val heading = if (newHabit) "New habit" else if (fromHabits) "Edit habit" else "Recurring routine"
    val closeLabel = if (fromHabits) "Close habit" else "Close routine"
    if (state.loading || state.error != null) {
        ModalBottomSheet(onDismissRequest = onBack, containerColor = TimeboxTheme.colors.sheet) {
            Column(Modifier.fillMaxWidth().padding(20.dp)) {
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Text(heading, Modifier.weight(1f), style = TimeboxTheme.type.sectionTitle)
                    TextButton(onClick = onBack) { Text(closeLabel) }
                }
                if (state.loading) CircularProgressIndicator(Modifier.padding(24.dp))
                else ErrorState(state.error!!, onRetry = { viewModel.open(state.templateId, newHabit = newHabit) })
            }
        }
        return
    }
    LaunchedEffect(lifecycle?.selectedTemplate) { lifecycle?.selectedTemplate?.let(viewModel::acceptTemplate) }
    val creating = state.templateId == null
    val colors = TimeboxTheme.colors
    var editor by rememberSaveable(state.templateId) { mutableStateOf<String?>(null) }
    var draft by rememberSaveable(state.templateId, stateSaver = routineDraftSaver(state)) { mutableStateOf(state) }
    var afterDiscard by remember { mutableStateOf<(() -> Unit)?>(null) }
    var confirmEnd by remember { mutableStateOf(false) }
    var discardField by remember { mutableStateOf(false) }
    val busy = state.saving || lifecycle?.actionInProgress == true
    val editable = !busy && !(state.dirty && !creating)
    val recommendationName = if (editor == "Title") draft.title else state.title
    fun close() { if (!busy) { if (state.dirty) afterDiscard = onBack else onBack() } }
    fun open(field: String) { if (editable) { draft = state; editor = field } }
    fun commit(next: RecurringEditorUiState) {
        viewModel.applyDraft(next)
        editor = null
        if (!creating) viewModel.save()
    }
    fun closeField() { if (draft != state) discardField = true else editor = null }
    val template = state.template
    // The sheet state is remembered against its confirm callback, so that callback must stay
    // the same instance across saves; otherwise every save re-creates and re-animates the sheet.
    val latestBusy by rememberUpdatedState(busy)
    val latestDirty by rememberUpdatedState(state.dirty)
    val confirmSheetChange = remember {
        { value: SheetValue ->
            if (value == SheetValue.Hidden && (latestBusy || latestDirty)) { if (!latestBusy) afterDiscard = onBack; false } else true
        }
    }
    ModalBottomSheet(onDismissRequest = ::close,
        properties = ModalBottomSheetProperties(shouldDismissOnBackPress = false),
        sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true, confirmValueChange = confirmSheetChange),
        containerColor = colors.sheet.copy(alpha = 1f)) {
        TaskSheetBackHandler(busy, ::close)
        Column(Modifier.fillMaxWidth().then(if (fromHabits) Modifier else Modifier.fillMaxHeight(0.94f)).imePadding()) {
            Row(Modifier.fillMaxWidth().padding(horizontal = 20.dp), verticalAlignment = Alignment.CenterVertically) {
                if (newHabit) {
                    Text(heading, Modifier.weight(1f), style = TimeboxTheme.type.screenTitle, color = colors.on)
                } else {
                    Icon(Icons.Outlined.Repeat, null, tint = colors.onVariant)
                    Text(heading, Modifier.weight(1f).padding(start = 12.dp), color = colors.onVariant)
                }
                IconButton(::close, enabled = !busy) { Icon(Icons.Outlined.Close, closeLabel) }
            }
            if (busy) LinearProgressIndicator(Modifier.fillMaxWidth())
            Column(Modifier.weight(1f, fill = !fromHabits).verticalScroll(rememberScrollState()).padding(horizontal = 20.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                if (template != null) Text((lifecycle?.selectedTemplate?.status ?: template.status).name, style = TimeboxTheme.type.kicker, color = colors.onVariant)
                if (newHabit) {
                    SheetTextField(
                        state.title, viewModel::setTitle, label = "Habit name", modifier = Modifier.padding(top = 8.dp), placeholder = "e.g. Read before bed",
                        enabled = editable, fieldModifier = Modifier.semantics { contentDescription = "Habit name" },
                    )
                    SheetField("Repeat", Modifier.padding(top = 8.dp)) {
                        SheetRowLink(routineRuleSummary(state), { open("Repeat") },
                            detail = habitDateRange(state), enabled = editable)
                    }
                } else {
                    Text(state.title.ifBlank { "What repeats?" }, fontSize = 25.sp, color = colors.on,
                        modifier = Modifier.fillMaxWidth().clickable(enabled = editable) { open("Title") }.padding(vertical = 12.dp))
                    if (!fromHabits) Text(state.description.ifBlank { "Add description" }, color = colors.onVariant,
                        modifier = Modifier.fillMaxWidth().clickable(enabled = editable) { open("Description") }.padding(bottom = 8.dp))
                    HorizontalDivider(color = colors.hairline)
                    TaskSheetRow(Icons.Outlined.Repeat, routineRuleSummary(state), "Repeat", editable) { open("Repeat") }
                    Text("From ${state.startDate}" + when (state.endMode) {
                        RecurrenceEndMode.Never -> " · no end date"
                        RecurrenceEndMode.EndDate -> " · through ${state.endDate}"
                        RecurrenceEndMode.CycleLimit -> " · ${state.cycleLimit} cycles"
                    }, style = TimeboxTheme.type.bodySmall, color = colors.onVariant)
                }
                if (!fromHabits) {
                    if (state.mode == RecurrenceMode.Scheduled) TaskSheetRow(Icons.Outlined.EventAvailable,
                        if (state.queuePreplanning) "Ready to Plan" else if (state.preplanningSlots.isEmpty()) "No pre-planning" else "Planned time · ${state.preplanningSlots.size} slots", "Pre-planning", editable) { open("Pre-planning") }
                    template?.preplanningSchedule?.unavailableSlots?.forEach { slot ->
                        Column(Modifier.fillMaxWidth().padding(vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            Text("Planned time needs attention", style = TimeboxTheme.type.label, color = colors.on)
                            Text("${slot.taskTitle ?: state.title} · ${slot.date} · ${com.timebox.android.ui.formatMinuteLabel24(slot.startMinute)}–${com.timebox.android.ui.formatMinuteLabel24(slot.endMinute)}", style = TimeboxTheme.type.bodySmall)
                            Text("Another Planned Block occupies this time. No Planned Block was created for this occurrence.", style = TimeboxTheme.type.bodySmall, color = colors.onVariant)
                            TextButton(enabled = !busy, onClick = { onOpenDay(slot.date) }) { Text("View day") }
                            slot.taskId?.takeIf { slot.canAddToReady }?.let { taskId ->
                                TextButton(enabled = !busy, onClick = { viewModel.addUnavailableToReady(taskId) }) { Text("Add to Ready to Plan") }
                            }
                        }
                    }
                }
                if (!newHabit) {
                    Row(Modifier.fillMaxWidth().padding(vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                        Icon(Icons.Outlined.TaskAlt, null, tint = colors.onVariant)
                        Column(Modifier.weight(1f).padding(start = 16.dp)) {
                            Text("Track as habit", color = colors.on)
                            Text(when {
                                !fromHabits -> "Show in Habits"
                                template?.checklistItems.isNullOrEmpty() -> "Turning this off keeps the recurring task and its history."
                                else -> "Turning this off keeps the task and its history, and stops tracking all checklist items."
                            }, style = TimeboxTheme.type.bodySmall, color = colors.onVariant)
                        }
                        Switch(state.trackAsHabit, { commit(state.copy(trackAsHabit = it)) }, enabled = editable,
                            modifier = Modifier.semantics { contentDescription = "Track as habit" })
                    }
                    val savedItems = template?.checklistItems?.sortedBy { it.position }.orEmpty()
                    if (state.mode == RecurrenceMode.Scheduled && savedItems.isNotEmpty()) {
                        ChecklistHabitSwitches(savedItems, state.trackedChecklistItemIds, editable) { ids ->
                            commit(state.copy(trackedChecklistItemIds = ids))
                        }
                    }
                }
                if (!fromHabits) {
                    HorizontalDivider(color = colors.hairline)
                    Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        TaskFieldChip(Icons.Outlined.Flag, "Importance: ${state.importance?.label ?: "Not set"}", editable) { open("Importance") }
                        TaskFieldChip(Icons.Outlined.Schedule, "Urgency: ${state.urgency?.label ?: "Not set"}", editable) { open("Urgency") }
                        if (!creating) TaskFieldChip(Icons.AutoMirrored.Outlined.Label, "Task: ${state.pendingTypePath ?: state.taskTypes.find { it.id == state.taskTypeId }?.name ?: "Unset"}", editable) { open("Task Type") }
                    }
                    if (creating && editable) {
                        com.timebox.android.ui.day.DraftTaskType(
                            recommendationName, state.taskTypes, state.taskTypeId, state.pendingTypePath, state.typeCleared,
                            choose = { commit(state.copy(title = recommendationName, taskTypeId = it.id)) },
                            clear = { commit(state.copy(title = recommendationName, taskTypeId = null, pendingTypePath = null, typeCleared = true)) },
                            change = { open("Task Type") },
                        )
                    }
                    val names = state.checklistText.lineSequence().filter { it.isNotBlank() }.toList()
                    TaskSubtasks(emptyList(), editable, busy, state.saveError, {}, {}, { commit(state.copy(checklistText = (names + it).joinToString("\n"))) },
                        draftNames = names, onRemoveDraft = { index -> commit(state.copy(checklistText = names.filterIndexed { i, _ -> i != index }.joinToString("\n"))) })
                    ContextualHelp("Checklist inheritance", "Each ${if (state.mode == RecurrenceMode.Quota) "Session Task" else "Task Occurrence"} receives these Checklist Items as Subtasks.")
                    if (creating) PreviewCard(state, viewModel::refreshPreview)
                    if (template != null) {
                        HorizontalDivider(Modifier.padding(top = 16.dp), color = colors.hairline)
                        Text("Current work", style = TimeboxTheme.type.sectionTitle)
                        if (template.currentTasks.isEmpty()) Text("No current tasks", color = colors.onVariant)
                        template.currentTasks.forEach { task ->
                            TextButton({ onOpenTask(task.id) }, enabled = !busy && !state.dirty) { Text(task.title + if (task.overdue) " · Overdue" else "") }
                        }
                        RoutineCalendarSection(template, viewModel::calendar)
                        val status = lifecycle?.selectedTemplate?.status ?: template.status
                        Row(Modifier.horizontalScroll(rememberScrollState())) {
                            if (status == RecurrenceStatus.Active) TextButton({ lifecycleViewModel?.pause() }, enabled = !busy && !state.dirty) { Text("Pause") }
                            if (status == RecurrenceStatus.Paused) TextButton({ lifecycleViewModel?.resume() }, enabled = !busy && !state.dirty) { Text("Resume") }
                            if (status != RecurrenceStatus.Ended) TextButton({ confirmEnd = true }, enabled = !busy && !state.dirty) { Text("End", color = colors.error) }
                            else TextButton({ lifecycleViewModel?.requestDelete() }, enabled = !busy && !state.dirty) { Text("Delete", color = colors.error) }
                        }
                    }
                }
                if (fromHabits) Text(
                    if (newHabit) "Also shown in Recurring Tasks." else "Name and schedule changes also apply to the recurring task.",
                    style = TimeboxTheme.type.bodySmall, color = colors.onVariant,
                )
                Spacer(Modifier.height(20.dp))
            }
            lifecycle?.message?.let { Text(it, modifier = Modifier.padding(horizontal = 20.dp)) }
            state.saveError?.let { Text(it, color = colors.error, modifier = Modifier.padding(horizontal = 20.dp)) }
            if (!creating && state.dirty && !busy) Row(Modifier.padding(horizontal = 20.dp)) {
                TextButton({ viewModel.save() }) { Text("Retry save") }
                TextButton(viewModel::discardDraft) { Text("Discard edit") }
            }
            if (newHabit) {
                Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp).padding(bottom = 8.dp),
                    horizontalAlignment = Alignment.CenterHorizontally) {
                    PrimaryButton("Create habit", { viewModel.save() }, modifier = Modifier.fillMaxWidth(),
                        enabled = !busy && validateRecurrenceDraft(state, true) == null)
                    if (onTrackExisting != null) TextButton({
                        if (state.dirty) afterDiscard = onTrackExisting else onTrackExisting()
                    }, enabled = !busy) { Text("Track an existing recurring task") }
                }
            } else if (creating) Button({ viewModel.save() }, enabled = !busy && validateRecurrenceDraft(state, true) == null, modifier = Modifier.fillMaxWidth().padding(20.dp)) { Text("Create routine") }
        }
    }
    if (editor == "Repeat") RoutineRepeatEditor(state, creating, { editor = null }, ::commit)
    editor?.takeUnless { it == "Repeat" }?.let { field ->
        ModalBottomSheet(onDismissRequest = ::closeField,
            properties = ModalBottomSheetProperties(shouldDismissOnBackPress = false),
            sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true, confirmValueChange = { value -> if (value == SheetValue.Hidden && draft != state) { discardField = true; false } else true }), containerColor = colors.sheet.copy(alpha = 1f)) {
            TaskSheetBackHandler(false, ::closeField)
            Column(Modifier.fillMaxWidth().imePadding().verticalScroll(rememberScrollState()).padding(20.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                if (field == "Pre-planning") {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(field, Modifier.weight(1f), style = TimeboxTheme.type.screenTitle)
                        IconButton(::closeField) { Icon(Icons.Outlined.Close, "Close pre-planning") }
                    }
                    Text("${state.title} \u00b7 ${routineRuleSummary(state)}", style = TimeboxTheme.type.bodySmall, color = colors.onVariant)
                    Spacer(Modifier.height(10.dp))
                } else Text(field, style = TimeboxTheme.type.sectionTitle)
                when (field) {
                    "Title" -> OutlinedTextField(draft.title, { draft = draft.copy(title = it) }, label = { Text("Title") }, modifier = Modifier.fillMaxWidth())
                    "Description" -> OutlinedTextField(draft.description, { draft = draft.copy(description = it) }, label = { Text("Description") }, modifier = Modifier.fillMaxWidth())
                    "Importance", "Urgency" -> (listOf<PriorityLevel?>(null) + PriorityLevel.entries).forEach { value ->
                        val selected = if (field == "Importance") draft.importance else draft.urgency
                        TimeboxChip(value?.label ?: "Not set", selected == value, { draft = if (field == "Importance") draft.copy(importance = value) else draft.copy(urgency = value) })
                    }
                    "Task Type" -> {
                        var query by remember { mutableStateOf("") }
                        TaskTypePicker(recommendationName = if (creating) null else recommendationName, recommendationEnabled = !busy, taskTypes = state.taskTypes, query = query, onQueryChange = { query = it }, selectedTypeId = draft.taskTypeId,
                            onChoose = { draft = draft.copy(taskTypeId = it.id, pendingTypePath = null) }, onCreate = { path -> if (creating) draft = draft.copy(taskTypeId = null, typeCleared = false, pendingTypePath = path) else viewModel.createRoutineTaskType(path) { id -> draft = draft.copy(taskTypeId = id) } }, allowUnset = true, onUnset = { draft = draft.copy(taskTypeId = null, typeCleared = creating, pendingTypePath = null) })
                    }
                    "Pre-planning" -> RoutinePreplanningFields(draft) { draft = it }
                }
                if (field == "Task Type") state.saveError?.let { Text(it, color = colors.error) }
                val error = if (field == "Pre-planning") validateRecurrenceDraft(draft, false) else null
                if (error != null) Text(error, color = colors.error)
                if (field == "Pre-planning") {
                    Row(Modifier.fillMaxWidth().padding(top = 12.dp), horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
                        TextButton(::closeField, Modifier.weight(1f)) { Text("Cancel") }
                        Button({ commit(draft) }, enabled = error == null, modifier = Modifier.weight(2f).height(48.dp)) { Text("Save") }
                    }
                } else {
                    Button({ commit(draft) }, enabled = error == null && (field != "Title" || draft.title.isNotBlank()), modifier = Modifier.fillMaxWidth()) { Text("Save") }
                    TextButton(::closeField) { Text("Cancel") }
                }
            }
        }
    }
    if (discardField) AlertDialog(onDismissRequest = { discardField = false }, title = { Text("Discard this edit?") }, confirmButton = { TextButton({ discardField = false; editor = null }) { Text("Discard") } }, dismissButton = { TextButton({ discardField = false }) { Text("Keep editing") } })
    afterDiscard?.let { proceed ->
        fun keepEditing() { afterDiscard = null }
        AlertDialog(onDismissRequest = ::keepEditing, title = { Text("Discard unsaved changes?") },
            confirmButton = { TextButton({
                viewModel.discardDraft()
                proceed()
            }) { Text("Discard") } },
            dismissButton = { TextButton(::keepEditing) { Text("Keep editing") } })
    }
    state.pendingBackfill?.let { detail -> AlertDialog(onDismissRequest = viewModel::dismissBackfill, title = { Text("Create past occurrences?") }, text = { Text("This change creates ${detail.pastTasks} tasks across ${detail.pastCycles} past cycles.") }, confirmButton = { TextButton({ viewModel.save(confirmBackfill = true) }) { Text("Backfill and save") } }, dismissButton = { TextButton(viewModel::dismissBackfill) { Text("Cancel") } }) }
    if (confirmEnd) AlertDialog(onDismissRequest = { confirmEnd = false }, title = { Text("End this routine?") }, text = { Text("Today's and future pristine tasks may be removed. Customized and completed tasks are preserved.") }, confirmButton = { TextButton({ confirmEnd = false; lifecycleViewModel?.end() }) { Text("End routine") } }, dismissButton = { TextButton({ confirmEnd = false }) { Text("Cancel") } })
    lifecycle?.pendingDelete?.let { templateToDelete -> RecurringDeleteDialog(templateToDelete, { lifecycleViewModel?.dismissDelete() }, { lifecycleViewModel?.confirmDelete(onBack) }) }
}


private fun habitDateRange(state: RecurringEditorUiState): String {
    val format = DateTimeFormatter.ofPattern("d MMM yyyy")
    val start = LocalDate.parse(state.startDate).format(format)
    return when (state.endMode) {
        RecurrenceEndMode.Never -> "From $start · No end date"
        RecurrenceEndMode.EndDate -> "$start – ${LocalDate.parse(state.endDate).format(format)}"
        RecurrenceEndMode.CycleLimit -> "From $start · ${state.cycleLimit} cycles"
    }
}

/** Which Checklist Items are Habits, kept apart from editing the checklist itself (ADR 0016). */
@Composable
private fun ChecklistHabitSwitches(
    items: List<RecurringChecklistItem>,
    tracked: Set<Int>,
    enabled: Boolean,
    onChange: (Set<Int>) -> Unit,
) {
    val colors = TimeboxTheme.colors
    var open by rememberSaveable { mutableStateOf(false) }
    val count = items.count { it.id in tracked }
    Column(Modifier.fillMaxWidth().padding(start = 40.dp)) {
        Row(
            Modifier.fillMaxWidth().clickable { open = !open }.padding(vertical = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text("$count of ${items.size} checklist items tracked", Modifier.weight(1f),
                style = TimeboxTheme.type.bodySmall, color = colors.onVariant)
            Icon(if (open) Icons.Outlined.KeyboardArrowUp else Icons.Outlined.KeyboardArrowDown,
                if (open) "Hide checklist habits" else "Choose checklist habits", tint = colors.onVariant)
        }
        if (open) items.forEach { item ->
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Text(item.title, Modifier.weight(1f), color = colors.on)
                Switch(item.id in tracked, { on -> onChange(if (on) tracked + item.id else tracked - item.id) },
                    enabled = enabled, modifier = Modifier.semantics { contentDescription = "Track ${item.title} as a habit" })
            }
        }
    }
}
