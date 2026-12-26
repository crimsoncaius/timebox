package com.timebox.android.ui.battleplan

import com.timebox.android.ui.components.ContextualHelp

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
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
    val newHabit = state.creatingHabit
    val heading = if (newHabit) "New habit" else if (fromHabits) "Edit habit" else if (state.templateId == null) "New recurring task" else "Recurring task"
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
        Column(Modifier.fillMaxWidth().editorHeight().imePadding()) {
            Text(heading, Modifier.padding(horizontal = 20.dp, vertical = 6.dp), style = TimeboxTheme.type.screenTitle, color = colors.on)
            if (busy) LinearProgressIndicator(Modifier.fillMaxWidth())
            Column(Modifier.weight(1f, fill = false).verticalScroll(rememberScrollState()).padding(horizontal = 20.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                if (template != null) Text((lifecycle?.selectedTemplate?.status ?: template.status).name, style = TimeboxTheme.type.kicker, color = colors.onVariant)
                if (creating) {
                    val label = if (newHabit) "Habit name" else "What repeats?"
                    SheetTextField(
                        state.title, viewModel::setTitle, label,
                        placeholder = if (newHabit) "e.g. Read before bed" else "e.g. Weekly review",
                        enabled = editable, fieldModifier = Modifier.semantics { contentDescription = label },
                    )
                } else {
                    SheetRowLink(if (fromHabits) "Habit name" else "Name", { open("Title") }, detail = state.title, enabled = editable)
                }
                if (fromHabits) {
                    SheetField("Repeat") {
                        SheetRowLink(routineRuleSummary(state), { open("Repeat") },
                            detail = routineDateRange(state), enabled = editable)
                    }
                } else {
                    Column {
                        Text("SCHEDULE", style = TimeboxTheme.type.laneLabel, color = colors.onVariant)
                        SheetProperty("Repeat", routineRuleSummary(state), routineDateRange(state), editable) { open("Repeat") }
                        if (state.mode == RecurrenceMode.Scheduled) {
                            val planning = when {
                                state.queuePreplanning -> "Ready to Plan"
                                state.preplanningSlots.isEmpty() -> "No pre-planning"
                                else -> "Planned time · ${state.preplanningSlots.size} slots"
                            }
                            SheetProperty("Pre-planning", planning, enabled = editable) { open("Pre-planning") }
                        }
                    }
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
                        Column(Modifier.weight(1f)) {
                            Text("Track as habit", color = colors.on)
                            Text(when {
                                !fromHabits -> "Show in Habits"
                                template?.scheduledChecklistItems.isNullOrEmpty() -> "Turning this off keeps the recurring task and its history."
                                else -> "Turning this off keeps the task and its history, and stops tracking all checklist items."
                            }, style = TimeboxTheme.type.bodySmall, color = colors.onVariant)
                        }
                        Switch(state.trackAsHabit, { commit(state.copy(trackAsHabit = it)) }, enabled = editable,
                            modifier = Modifier.semantics { contentDescription = "Track as habit" })
                    }
                    val savedItems = template?.scheduledChecklistItems?.sortedBy { it.position }.orEmpty()
                    if (savedItems.isNotEmpty()) {
                        ChecklistHabitSwitches(savedItems, state.trackedChecklistItemIds, editable) { ids ->
                            commit(state.copy(trackedChecklistItemIds = ids))
                        }
                    }
                }
                if (!fromHabits) {
                    var details by rememberSaveable { mutableStateOf(!creating) }
                    Column {
                        Text("TASK DEFAULTS", style = TimeboxTheme.type.laneLabel, color = colors.onVariant)
                        if (creating && editable) {
                            com.timebox.android.ui.day.DraftTaskType(
                                recommendationName, state.taskTypes, state.taskTypeId, state.pendingTypePath, state.typeCleared, aligned = true,
                                choose = { commit(state.copy(title = recommendationName, taskTypeId = it.id)) },
                                clear = { commit(state.copy(title = recommendationName, taskTypeId = null, pendingTypePath = null, typeCleared = true)) },
                                change = { open("Task Type") },
                            )
                        } else {
                            val taskType = state.pendingTypePath ?: state.taskTypes.find { it.id == state.taskTypeId }?.name?.takeUnless { it == "unspecified" }
                            SheetProperty("Task Type", taskType ?: "Unset", enabled = editable) { open("Task Type") }
                        }
                        if (details) {
                            SheetProperty("Importance", state.importance?.label ?: "Not set", enabled = editable) { open("Importance") }
                            SheetProperty("Urgency", state.urgency?.label ?: "Not set", enabled = editable) { open("Urgency") }
                        }
                    }
                    val scheduled = state.mode == RecurrenceMode.Scheduled
                    if (!details) {
                        SheetRowLink("More details", { details = true }, detail = if (scheduled)
                            "Description · Priorities · Subtasks · Upcoming" else "Description · Priorities · Upcoming")
                    } else {
                        SheetRowLink("Description", { open("Description") }, detail = state.description.ifBlank { null }, enabled = editable)
                        if (scheduled) {
                            val names = state.checklistText.lineSequence().filter { it.isNotBlank() }.toList()
                            TaskSubtasks(emptyList(), editable, busy, state.saveError, {}, {}, { commit(state.copy(checklistText = (names + it).joinToString("\n"))) },
                                draftNames = names, onRemoveDraft = { index -> commit(state.copy(checklistText = names.filterIndexed { i, _ -> i != index }.joinToString("\n"))) },
                                headingHelp = { ContextualHelp("Checklist inheritance", "Each Task Occurrence receives these Checklist Items as Subtasks.") },
                            )
                        }
                        if (creating) PreviewCard(state, viewModel::refreshPreview)
                    }
                    if (template != null) {
                        HorizontalDivider(Modifier.padding(top = 16.dp), color = colors.hairline)
                        Text("Current work", style = TimeboxTheme.type.sectionTitle)
                        if (template.currentTasks.isEmpty()) Text("No current tasks", color = colors.onVariant)
                        template.currentTasks.forEach { task ->
                            TextButton({ onOpenTask(task.id) }, enabled = !busy && !state.dirty) { Text(task.title + if (task.overdue) " · Overdue" else "") }
                        }
                        RoutineCalendarSection(template, viewModel::calendar)
                        val status = lifecycle?.selectedTemplate?.status ?: template.status
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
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
                if (newHabit && onTrackExisting != null) TextButton({
                    if (state.dirty) afterDiscard = onTrackExisting else onTrackExisting()
                }, Modifier.fillMaxWidth(), enabled = !busy) { Text("Track an existing recurring task") }
                Spacer(Modifier.height(4.dp))
            }
            lifecycle?.message?.let { Text(it, modifier = Modifier.padding(horizontal = 20.dp)) }
            state.saveError?.let { Text(it, color = colors.error, modifier = Modifier.padding(horizontal = 20.dp)) }
            if (!creating && state.dirty && !busy) Row(Modifier.padding(horizontal = 20.dp)) {
                TextButton({ viewModel.save() }) { Text("Retry save") }
                TextButton(viewModel::discardDraft) { Text("Discard edit") }
            }
            EditorFooter(::close, busy, when {
                !creating -> null
                newHabit -> "Create habit"
                else -> "Create recurring task"
            }, enabled = validateRecurrenceDraft(state, true) == null) { viewModel.save() }
        }
    }
    if (editor == "Repeat") RoutineRepeatEditor(state, creating, { editor = null }, ::commit)
    if (editor == "Task Type") {
        var query by remember { mutableStateOf("") }
        TaskTypePicker(
            recommendationName = if (creating) null else recommendationName, recommendationEnabled = !busy,
            taskTypes = state.taskTypes, query = query, onQueryChange = { query = it },
            selectedTypeId = draft.taskTypeId, pendingPath = draft.pendingTypePath,
            onChoose = { draft = draft.copy(taskTypeId = it.id, pendingTypePath = null) },
            onCreate = { path ->
                if (creating) draft = draft.copy(taskTypeId = null, typeCleared = false, pendingTypePath = path)
                else viewModel.createRoutineTaskType(path) { id -> draft = draft.copy(taskTypeId = id) }
            },
            allowUnset = true,
            onUnset = { draft = draft.copy(taskTypeId = null, typeCleared = creating, pendingTypePath = null) },
            busy = busy, onDismiss = ::closeField, onDone = { commit(draft) },
            extra = { state.saveError?.let { Text(it, color = colors.error) } },
        )
    }
    editor?.takeUnless { it == "Repeat" || it == "Task Type" }?.let { field ->
        ModalBottomSheet(onDismissRequest = ::closeField,
            properties = ModalBottomSheetProperties(shouldDismissOnBackPress = false),
            sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true, confirmValueChange = { value -> if (value == SheetValue.Hidden && draft != state) { discardField = true; false } else true }), containerColor = colors.sheet.copy(alpha = 1f)) {
            TaskSheetBackHandler(false, ::closeField)
            val error = if (field == "Pre-planning") validateRecurrenceDraft(draft, false) else null
            Column(Modifier.fillMaxWidth().editorHeight().imePadding()) {
                Text(field, Modifier.padding(horizontal = 20.dp, vertical = 6.dp), style = TimeboxTheme.type.screenTitle)
                Column(Modifier.weight(1f, fill = false).verticalScroll(rememberScrollState()).padding(20.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    if (field == "Pre-planning") {
                        Text("${state.title} · ${routineRuleSummary(state)}", style = TimeboxTheme.type.bodySmall, color = colors.onVariant)
                    }
                    when (field) {
                        "Title" -> OutlinedTextField(draft.title, { draft = draft.copy(title = it) }, label = { Text("Title") }, modifier = Modifier.fillMaxWidth())
                        "Description" -> OutlinedTextField(draft.description, { draft = draft.copy(description = it) }, label = { Text("Description") }, modifier = Modifier.fillMaxWidth())
                        "Importance", "Urgency" -> (listOf<PriorityLevel?>(null) + PriorityLevel.entries).forEach { value ->
                            val selected = if (field == "Importance") draft.importance else draft.urgency
                            TimeboxChip(value?.label ?: "Not set", selected == value, { draft = if (field == "Importance") draft.copy(importance = value) else draft.copy(urgency = value) })
                        }
                        "Pre-planning" -> RoutinePreplanningFields(draft) { draft = it }
                    }
                    if (error != null) Text(error, color = colors.error)
                }
                EditorFooter(::closeField, busy, "Save", error == null && (field != "Title" || draft.title.isNotBlank())) {
                    commit(draft)
                }
            }
        }
    }
    if (discardField) TimeboxDialog(title = "Discard this edit?", body = "Other saved changes are kept.", onDismiss = { discardField = false },
        kicker = "Routine", tone = DialogTone.Neutral, dismissLabel = "Keep editing",
        primary = SheetPrimary.Action("Discard edit") { discardField = false; editor = null })
    afterDiscard?.let { proceed ->
        fun keepEditing() { afterDiscard = null }
        TimeboxDialog(title = "Discard unsaved changes?", body = "The saved routine is kept.", onDismiss = ::keepEditing,
            kicker = "Routine", tone = DialogTone.Neutral, dismissLabel = "Keep editing",
            primary = SheetPrimary.Action("Discard changes") {
                viewModel.discardDraft()
                proceed()
            })
    }
    state.pendingBackfill?.let { detail ->
        TimeboxDialog(title = "Create past occurrences?", body = "This change creates ${detail.pastTasks} tasks across ${detail.pastCycles} past cycles.",
            onDismiss = viewModel::dismissBackfill, kicker = "Routine",
            primary = SheetPrimary.Action("Backfill and save") { viewModel.save(confirmBackfill = true) })
    }
    if (confirmEnd) TimeboxDialog(title = "End this routine?", body = "Today's and future pristine tasks may be removed.", onDismiss = { confirmEnd = false },
        kicker = "Routine", tone = DialogTone.Destructive, note = "Customized and completed tasks are preserved.",
        primary = SheetPrimary.Action("End routine") { confirmEnd = false; lifecycleViewModel?.end() })
    lifecycle?.pendingDelete?.let { templateToDelete -> RecurringDeleteDialog(templateToDelete, { lifecycleViewModel?.dismissDelete() }, { lifecycleViewModel?.confirmDelete(onBack) }) }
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
