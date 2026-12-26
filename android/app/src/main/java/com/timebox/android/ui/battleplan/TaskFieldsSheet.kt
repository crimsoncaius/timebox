package com.timebox.android.ui.battleplan

import com.timebox.android.ui.components.TimeboxDialog
import com.timebox.android.ui.day.ShownTaskType
import com.timebox.android.ui.components.DialogTone
import com.timebox.android.ui.components.SheetPrimary
import com.timebox.android.ui.components.EditorFooter
import com.timebox.android.ui.components.SheetRowLink
import com.timebox.android.ui.components.SheetTextField
import com.timebox.android.ui.components.HelperText
import com.timebox.android.ui.components.TimeChip
import com.timebox.android.ui.components.TimeboxTimePicker
import androidx.compose.ui.platform.LocalConfiguration
import android.os.Build
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.WindowManager.LayoutParams.FLAG_DRAWS_SYSTEM_BAR_BACKGROUNDS
import android.view.WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_ALWAYS
import com.timebox.android.ui.components.TimeboxDatePickerSheet
import androidx.activity.compose.BackHandler
import androidx.activity.compose.LocalOnBackPressedDispatcherOwner
import androidx.activity.findViewTreeOnBackPressedDispatcherOwner
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.clickable
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.input.TextFieldState
import androidx.compose.foundation.text.input.rememberTextFieldState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.automirrored.outlined.ArrowBack
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.Notes
import androidx.compose.material.icons.outlined.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.compose.ui.window.DialogWindowProvider
import androidx.core.view.WindowCompat
import androidx.compose.ui.platform.LocalWindowInfo
import kotlinx.coroutines.flow.first
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.timebox.android.BuildConfig
import com.timebox.android.data.*
import com.timebox.android.ui.theme.TimeboxTheme
import java.time.LocalDate
import java.time.LocalTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter

internal enum class TaskSheetField(val label: String) {
    Title("Title"), Description("Description"), Project("Project"), TaskType("Task Type"),
    Importance("Importance"), Urgency("Urgency"), Deadline("Deadline"), Reminder("Reminder"), Status("Status"),
}

@Composable
internal fun Modifier.editorHeight() = heightIn(max = (LocalConfiguration.current.screenHeightDp * 0.94f).dp)

/** Only the open field can change; other values may have advanced while it was open. */
internal fun mergeTaskField(field: TaskSheetField, current: TaskDetailDraft, edited: TaskDetailDraft): TaskDetailDraft = when (field) {
    // The text panel edits the title and description together.
    TaskSheetField.Title, TaskSheetField.Description -> current.copy(title = edited.title, description = edited.description)
    TaskSheetField.Project -> current.copy(projectId = edited.projectId)
    TaskSheetField.TaskType -> current.copy(taskTypeId = edited.taskTypeId, typeCleared = edited.typeCleared, pendingTypePath = edited.pendingTypePath)
    TaskSheetField.Importance -> current.copy(importance = edited.importance)
    TaskSheetField.Urgency -> current.copy(urgency = edited.urgency)
    TaskSheetField.Status -> current.copy(status = edited.status)
    TaskSheetField.Deadline -> current.copy(deadlineMode = edited.deadlineMode, deadlineDate = edited.deadlineDate,
        deadlineTime = edited.deadlineTime)
    TaskSheetField.Reminder -> current.copy(reminderEnabled = edited.reminderEnabled, reminderDate = edited.reminderDate, reminderTime = edited.reminderTime)
}

@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
internal fun TaskFieldsSheet(
    draft: TaskDetailDraft,
    projects: List<Project>,
    taskTypes: List<TaskType>,
    timezone: String,
    today: LocalDate,
    creating: Boolean,
    saving: Boolean,
    dirty: Boolean,
    error: String?,
    notificationsAllowed: Boolean,
    onRequestNotificationPermission: () -> Unit,
    onChange: (TaskDetailDraft) -> Unit,
    onDismiss: () -> Unit,
    onDiscard: () -> Unit,
    onRetrySave: () -> Unit,
    onCreate: (ShownTaskType?) -> Unit = {},
    onCreateTaskType: (String) -> Unit = {},
    onComplete: () -> Unit = {},
    savedReminder: java.time.Instant? = null,
    reminderDelivered: Boolean = false,
    reminderMissed: Boolean = false,
    fieldsLocked: Boolean = false,
    projectLocked: Boolean = false,
    contextLabel: String? = null,
    choicesLoaded: Boolean = false,
    completable: Boolean = true,
    onRename: ((String, String) -> Unit)? = null,
    feedback: @Composable () -> Unit = {},
    content: @Composable ColumnScope.() -> Unit = {},
) {
    val colors = TimeboxTheme.colors
    val focus = LocalFocusManager.current
    var field by rememberSaveable { mutableStateOf<TaskSheetField?>(null) }
    var edited by rememberSaveable { mutableStateOf(draft) }
    var fieldBaseline by rememberSaveable { mutableStateOf(draft) }
    var confirmFieldDiscard by rememberSaveable { mutableStateOf(false) }
    var confirmDiscard by rememberSaveable { mutableStateOf(false) }
    var submitted by rememberSaveable { mutableStateOf(false) }
    var descriptionExpanded by rememberSaveable { mutableStateOf(false) }
    var createTitle by rememberSaveable { mutableStateOf(draft.title) }
    val completed = draft.status == TaskStatus.Completed
    val editable = !fieldsLocked && !saving && !completed && (creating || !dirty)
    val sheetDirty = dirty || (creating && createTitle.isNotBlank())
    val sheetDirtyLatest by rememberUpdatedState(sheetDirty)
    val savingLatest by rememberUpdatedState(saving)
    val confirmSheetHide = remember {
        { value: SheetValue ->
            if (value == SheetValue.Hidden && (savingLatest || sheetDirtyLatest)) {
                if (!savingLatest) confirmDiscard = true
                false
            } else true
        }
    }
    fun publish(next: TaskDetailDraft) {
        onChange(if (creating) next.copy(title = createTitle) else next)
    }
    var shownType by remember { mutableStateOf<ShownTaskType?>(null) }
    fun create() {
        focus.clearFocus()
        publish(draft.copy(title = createTitle))
        onCreate(shownType)
    }
    fun open(next: TaskSheetField) {
        val opened = if (creating) draft.copy(title = createTitle) else draft
        focus.clearFocus(); edited = opened; fieldBaseline = opened; field = next
    }
    fun dismiss() {
        if (saving) return
        focus.clearFocus()
        if (sheetDirty) confirmDiscard = true else onDismiss()
    }
    // The IME owns selection and composition. Read both fields synchronously
    // on Save or Back, including a keystroke delivered in the same frame.
    val textOpen = field == TaskSheetField.Title || field == TaskSheetField.Description
    val titleInput = if (textOpen) rememberTextFieldState(edited.title) else null
    val descriptionInput = if (textOpen) rememberTextFieldState(edited.description) else null
    fun currentEdit() = if (titleInput != null && descriptionInput != null)
        edited.copy(title = titleInput.text.toString(), description = descriptionInput.text.toString())
    else edited
    fun dismissField() {
        if (saving) return
        val active = field ?: return
        if (mergeTaskField(active, fieldBaseline, currentEdit()).normalized() != fieldBaseline.normalized() || (!creating && dirty)) confirmFieldDiscard = true
        else { field = null; focus.clearFocus() }
    }
    val inRouteDialog = BuildConfig.BATTLE_PLAN_SYNC && !creating
    val saved = submitted && !saving && !dirty && error == null &&
        (!inRouteDialog || edited.title == fieldBaseline.title || draft.title.trim() == edited.title.trim())
    LaunchedEffect(saved) {
        if (saved) {
            field = null; submitted = false; focus.clearFocus()
        }
    }
    val activeField = field?.takeUnless { inRouteDialog && saved }
    val editingText = activeField == TaskSheetField.Title || activeField == TaskSheetField.Description
    TaskSheetHost(inRouteDialog, editingText, confirmSheetHide, ::dismiss) {
        if (!inRouteDialog || !editingText) TaskSheetBackHandler(saving, ::dismiss)
        Column(Modifier.fillMaxWidth().then(if (inRouteDialog && editingText) Modifier else Modifier.imePadding()).editorHeight()) {
            Text(if (creating) "New task" else "Task details", Modifier.padding(horizontal = 20.dp, vertical = 6.dp),
                style = TimeboxTheme.type.screenTitle, color = colors.on)
            if (saving && !(inRouteDialog && editingText)) LinearProgressIndicator(Modifier.fillMaxWidth())
            Column(Modifier.weight(1f, fill = false).verticalScroll(rememberScrollState()).padding(horizontal = 20.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    if (!creating && completable) IconButton(onClick = onComplete, enabled = !saving && !dirty) {
                        Icon(if (completed) Icons.Outlined.CheckCircle else Icons.Outlined.RadioButtonUnchecked,
                            if (completed) "Reopen task" else "Complete task", Modifier.size(28.dp), tint = if (completed) colors.done else colors.onVariant)
                    }
                    if (creating) SheetTextField(createTitle, { title ->
                        createTitle = title
                        if (BuildConfig.MULTI_USER) onChange(draft.copy(title = title))
                    }, label = "Task name", placeholder = "What needs doing?", enabled = !saving && !fieldsLocked,
                        fieldModifier = Modifier.semantics { contentDescription = "Task title" })
                    else SheetRowLink(draft.title, { open(TaskSheetField.Title) }, enabled = editable)
                }
                if (completed) Text("Completed tasks are frozen. Reopen to edit.", color = colors.onVariant)
                if (draft.description.isNotEmpty()) {
                    Text(draft.description, color = colors.onVariant, fontSize = 15.sp, lineHeight = 22.sp,
                        maxLines = if (descriptionExpanded || draft.description.length < 220) Int.MAX_VALUE else 3, overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.fillMaxWidth().clickable(enabled = editable) { open(TaskSheetField.Description) }.padding(bottom = 8.dp))
                    if (draft.description.length >= 220) TextButton(onClick = { descriptionExpanded = !descriptionExpanded }) { Text(if (descriptionExpanded) "Show less" else "Read full description") }
                }
                SheetRowLink(if (contextLabel == null) "Project" else "Recurring task", { open(TaskSheetField.Project) },
                    value = contextLabel ?: projects.firstOrNull { it.id == draft.projectId }?.name
                        ?: if (choicesLoaded && draft.projectId != null) UnavailableChoice else "Admin", enabled = editable && !projectLocked)
                SheetRowLink("Deadline", { open(TaskSheetField.Deadline) }, value = deadlineText(draft), enabled = editable)
                SheetRowLink("Status", { open(TaskSheetField.Status) }, value = draft.status.label, enabled = editable && completable)
                if (!creating || !editable) SheetRowLink("Task Type", { open(TaskSheetField.TaskType) }, enabled = editable,
                    value = draft.pendingTypePath ?: taskTypes.firstOrNull { it.id == draft.taskTypeId }?.name?.takeUnless { it == "unspecified" }
                        ?: if (choicesLoaded && draft.taskTypeId != null && taskTypes.none { it.id == draft.taskTypeId }) UnavailableChoice else "Unset")
                if (creating && editable) {
                    com.timebox.android.ui.day.DraftTaskType(
                        createTitle, taskTypes, draft.taskTypeId, draft.pendingTypePath, draft.typeCleared,
                        missing = if (choicesLoaded) UnavailableChoice else "Unset",
                        onShown = { shownType = it },
                        choose = { onChange(draft.copy(title = createTitle, taskTypeId = it.id)) },
                        clear = { onChange(draft.copy(title = createTitle, taskTypeId = null, pendingTypePath = null, typeCleared = true)) },
                        change = { open(TaskSheetField.TaskType) },
                    )
                }
                var details by rememberSaveable { mutableStateOf(!creating) }
                if (!details && !fieldsLocked) {
                    SheetRowLink("More details", { details = true }, detail = "Description · Priorities · Reminder · Subtasks")
                } else {
                    if (draft.description.isEmpty()) SheetRowLink("Description", { open(TaskSheetField.Description) }, enabled = editable)
                    SheetRowLink("Importance", { open(TaskSheetField.Importance) }, value = draft.importance?.name ?: "Not set", enabled = editable)
                    SheetRowLink("Urgency", { open(TaskSheetField.Urgency) }, value = draft.urgency?.name ?: "Not set", enabled = editable)
                    if (completable && !completed) {
                        val status = when {
                            reminderDelivered && draft.reminderEnabled -> "Delivered"
                            reminderMissed -> "Missed"
                            draft.reminderEnabled -> "Pending"
                            else -> "Off"
                        }
                        SheetRowLink("Reminder", { open(TaskSheetField.Reminder) },
                            value = if (draft.reminderEnabled) "${editorDate(draft.reminderDate)} · ${draft.reminderTime}" else status,
                            detail = if (draft.reminderEnabled) status else null, enabled = editable)
                    }
                    content()
                }
                Spacer(Modifier.height(4.dp))
            }
            feedback()
            if (error != null) Text(error, color = colors.error, modifier = Modifier.padding(horizontal = 20.dp))
            if (!creating && dirty && field == null) Row(Modifier.padding(horizontal = 20.dp)) {
                TextButton(onClick = onDiscard, enabled = !saving) { Text("Discard field edit") }
                TextButton(onClick = onRetrySave, enabled = !saving) { Text("Retry save") }
            }
            EditorFooter(::dismiss, saving, when {
                !creating -> null
                saving -> "Adding…"
                fieldsLocked -> "Retry remaining subtasks"
                else -> "Add task"
            }, enabled = createTitle.isNotBlank()) {
                create()
            }
        }
    }
    @Composable
    fun FieldEditor(active: TaskSheetField) {
        var search by rememberSaveable(active) { mutableStateOf("") }
        // A text edit changes only the title length constraint. Avoid building
        // a TaskDetailUiState and parsing dates on every keystroke. Save still
        // validates the complete draft, including time-sensitive reminders.
        val titleError by remember(titleInput) {
            derivedStateOf { titleLengthError(titleInput?.text?.length ?: 0) }
        }
        val validationMessage = titleError ?: remember(active, draft, edited, timezone, savedReminder, titleInput) {
            val merged = mergeTaskField(active, draft, edited)
            val validation = validateTaskDraft(
                TaskDetailUiState(timezone = timezone).withDraft(
                    merged.copy(title = if (titleInput != null) "New task" else merged.title.ifBlank { "New task" }),
                ),
                savedReminder = savedReminder,
            )
            (validation as? TaskDraftValidation.Invalid)?.message
        }
        fun commit(value: TaskDetailDraft, close: Boolean = true) {
            if (onRename != null && active in setOf(TaskSheetField.Title, TaskSheetField.Description) &&
                value.description == fieldBaseline.description && value.title != fieldBaseline.title
            ) {
                edited = value
                onRename(value.title, fieldBaseline.title)
                submitted = true
                return
            }
            val next = mergeTaskField(active, draft, value)
            edited = value
            if (creating && (active == TaskSheetField.Title || active == TaskSheetField.Description)) createTitle = value.title
            if (!dirty && next.normalized() == draft.normalized()) { field = null; return }
            publish(next)
            if (creating) { if (close) field = null; fieldBaseline = value }
            else submitted = true
        }
        if (active == TaskSheetField.Title || active == TaskSheetField.Description) TaskTextPanel(
            inRouteDialog = inRouteDialog,
            title = checkNotNull(titleInput), description = checkNotNull(descriptionInput),
            focusDescription = active == TaskSheetField.Description,
            saving = saving, error = validationMessage ?: error,
            onSave = { commit(currentEdit()) }, onBack = ::dismissField,
        ) else if (active == TaskSheetField.TaskType) {
            com.timebox.android.ui.day.TaskTypePicker(
                recommendationName = if (creating) null else draft.title, recommendationEnabled = !saving && !fieldsLocked && !completed,
                taskTypes = taskTypes, onDismiss = ::dismissField, busy = saving,
                extra = {
                    if (error != null) {
                        Text(error, color = colors.error)
                        TextButton(onClick = if (creating) ::create else onRetrySave, enabled = !saving) { Text("Retry save") }
                    }
                },
                query = search,
                onQueryChange = { search = it },
                selectedTypeId = draft.taskTypeId.takeUnless { id -> taskTypes.find { it.id == id }?.name == "unspecified" },
                onChoose = { commit(edited.copy(taskTypeId = it.id, typeCleared = false, pendingTypePath = null)) },
                onCreate = { if (creating) commit(edited.copy(taskTypeId = null, typeCleared = false, pendingTypePath = it)) else onCreateTaskType(it) },
                allowUnset = true,
                onUnset = { commit(edited.copy(taskTypeId = null, typeCleared = true, pendingTypePath = null)) },
            )
        } else ModalBottomSheet(onDismissRequest = ::dismissField,
            properties = ModalBottomSheetProperties(shouldDismissOnBackPress = false),
            sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true, confirmValueChange = {
                if (it == SheetValue.Hidden) { dismissField(); false } else true
            }), containerColor = colors.sheet.copy(alpha = 1f), contentColor = colors.on) {
            TaskSheetBackHandler(saving, ::dismissField)
            val scheduled = active == TaskSheetField.Deadline || active == TaskSheetField.Reminder
            Column(Modifier.fillMaxWidth().editorHeight().imePadding()) {
                Text(if (active == TaskSheetField.Project) "Move to project" else active.label,
                    Modifier.padding(horizontal = 20.dp, vertical = 6.dp), style = TimeboxTheme.type.screenTitle)
                Column(Modifier.weight(1f, fill = false).verticalScroll(rememberScrollState()).padding(20.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    when (active) {
                        TaskSheetField.Title, TaskSheetField.Description -> Unit
                        TaskSheetField.Importance, TaskSheetField.Urgency -> {
                            val selected = if (active == TaskSheetField.Importance) draft.importance else draft.urgency
                            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                                listOf(PriorityLevel.High, PriorityLevel.Medium, PriorityLevel.Low, null).forEach { level ->
                                    Surface(selected = selected == level, onClick = { commit(if (active == TaskSheetField.Importance) edited.copy(importance = level) else edited.copy(urgency = level)) },
                                        enabled = !saving, shape = RoundedCornerShape(14.dp), color = if (selected == level) colors.selected else colors.low,
                                        border = BorderStroke(1.dp, if (selected == level) colors.on else colors.outlineVariant), modifier = Modifier.widthIn(min = 76.dp)) {
                                        Column(Modifier.padding(14.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                                            Icon(if (selected == level) Icons.Outlined.CheckCircle else Icons.Outlined.Flag, null)
                                            Text(level?.name ?: "Not set")
                                        }
                                    }
                                }
                            }
                        }
                        TaskSheetField.Project -> {
                            OutlinedTextField(search, { search = it }, singleLine = true, placeholder = { Text("Search") }, leadingIcon = { Icon(Icons.Outlined.Search, null) }, modifier = Modifier.fillMaxWidth(), shape = RoundedCornerShape(28.dp))
                            val choices = listOf("Admin" to null) + projects.map { it.name to it.id }
                            val matches = choices.filter { it.first.contains(search.trim(), true) }
                            Column(Modifier.heightIn(max = 360.dp).verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                                if (matches.isEmpty()) HelperText("No matches. Try another search.", Modifier.padding(horizontal = 16.dp, vertical = 12.dp))
                                matches.forEach { (label, id) ->
                                    val selected = id == draft.projectId
                                    Surface(selected = selected, onClick = { commit(edited.copy(projectId = id)) }, enabled = !saving,
                                        shape = RoundedCornerShape(12.dp), color = if (selected) colors.selected else colors.low, modifier = Modifier.fillMaxWidth()) {
                                        Row(Modifier.padding(16.dp).heightIn(min = 24.dp), verticalAlignment = Alignment.CenterVertically) {
                                            Text(label, Modifier.weight(1f)); if (selected) Icon(Icons.Outlined.Check, "Selected")
                                        }
                                    }
                                }
                            }
                        }
                        TaskSheetField.TaskType -> Unit // Presented separately above.
                        TaskSheetField.Status -> listOf(TaskStatus.Open, TaskStatus.InProgress).forEach { status ->
                            TextButton(onClick = { commit(edited.copy(status = status)) }, enabled = !saving) { Text(status.label) }
                        }
                        TaskSheetField.Deadline, TaskSheetField.Reminder -> TaskScheduleEditor(edited, active == TaskSheetField.Reminder, timezone, today, !saving,
                            notificationsAllowed, onRequestNotificationPermission, { edited = it })
                    }
                    if (scheduled) validationMessage?.let { Text(it, color = colors.error) }
                    if (error != null) {
                        Text(error, color = colors.error)
                        if (!scheduled) TextButton(onClick = onRetrySave, enabled = !saving) { Text("Retry save") }
                    }
                }
                EditorFooter(::dismissField, saving, when {
                    !scheduled -> null
                    saving -> "Saving…"
                    creating -> "Apply to draft"
                    else -> "Save ${active.label.lowercase()}"
                }, validationMessage == null) { commit(edited) }
            }
        }
    }
    if (activeField != null) FieldEditor(activeField)
    if (confirmFieldDiscard) TimeboxDialog(title = "Discard this field edit?", body = "Other saved changes are kept.", onDismiss = { confirmFieldDiscard = false },
        kicker = if (creating) "New task" else "Task", tone = DialogTone.Neutral, dismissLabel = "Keep editing",
        primary = SheetPrimary.Action("Discard field edit") { confirmFieldDiscard = false; submitted = false; field = null; focus.clearFocus(); if (!creating && dirty) onDiscard() })
    if (confirmDiscard) TimeboxDialog(
        title = if (creating && fieldsLocked) "Discard remaining subtasks?" else if (creating) "Discard new task?" else "Discard this field edit?",
        body = if (creating && fieldsLocked) "Remaining subtasks will be discarded." else if (creating) "This task has not been created." else "Other saved changes are kept.",
        onDismiss = { confirmDiscard = false },
        kicker = if (creating) "New task" else "Task",
        tone = DialogTone.Neutral,
        dismissLabel = "Keep editing",
        note = if (creating && fieldsLocked) "The task and saved subtasks are kept." else null,
        primary = SheetPrimary.Action(if (creating && fieldsLocked) "Discard subtasks" else if (creating) "Discard task" else "Discard field edit") {
            confirmDiscard = false; onDiscard(); onDismiss()
        },
    )
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun TaskSheetHost(
    inRouteDialog: Boolean,
    editingText: Boolean,
    confirmChange: (SheetValue) -> Boolean,
    dismiss: () -> Unit,
    content: @Composable ColumnScope.() -> Unit,
) {
    val colors = TimeboxTheme.colors
    if (!inRouteDialog) {
        ModalBottomSheet(
            onDismissRequest = dismiss,
            properties = ModalBottomSheetProperties(shouldDismissOnBackPress = false),
            sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true, confirmValueChange = confirmChange),
            containerColor = colors.sheet.copy(alpha = 1f), contentColor = colors.on, content = content,
        )
        return
    }
    val window = (LocalView.current.parent as? DialogWindowProvider)?.window
    LaunchedEffect(window) {
        if (window == null) return@LaunchedEffect
        window.attributes = window.attributes.apply {
            width = MATCH_PARENT
            height = MATCH_PARENT
            if (Build.VERSION.SDK_INT >= 30) {
                layoutInDisplayCutoutMode = LAYOUT_IN_DISPLAY_CUTOUT_MODE_ALWAYS
                setFitInsetsTypes(0)
            }
        }
        window.addFlags(FLAG_DRAWS_SYSTEM_BAR_BACKGROUNDS)
        window.statusBarColor = android.graphics.Color.TRANSPARENT
        window.navigationBarColor = android.graphics.Color.TRANSPARENT
    }
    LaunchedEffect(window, editingText, colors.isDark) {
        if (window != null) {
            val bars = WindowCompat.getInsetsController(window, window.decorView)
            bars.isAppearanceLightStatusBars = editingText && !colors.isDark
            bars.isAppearanceLightNavigationBars = !colors.isDark
        }
    }
    val density = LocalDensity.current
    val sheet = remember(density) {
        SheetState(skipPartiallyExpanded = true, density = density, initialValue = SheetValue.Expanded,
            confirmValueChange = confirmChange)
    }
    LaunchedEffect(sheet.currentValue) { if (sheet.currentValue == SheetValue.Hidden) dismiss() }
    BottomSheetScaffold(
        // Keep the sheet state while the opaque editor covers it. Avoid
        // drawing the covered list during keyboard and cursor updates.
        modifier = if (editingText) Modifier.clearAndSetSemantics { }.drawWithContent { } else Modifier,
        scaffoldState = rememberBottomSheetScaffoldState(bottomSheetState = sheet),
        sheetPeekHeight = 0.dp, sheetSwipeEnabled = !editingText,
        containerColor = Color.Transparent, sheetContainerColor = colors.sheet.copy(alpha = 1f),
        sheetContentColor = colors.on, sheetContent = { Column(Modifier.navigationBarsPadding(), content = content) },
    ) {
        Box(Modifier.fillMaxSize().clickable(enabled = !editingText, onClickLabel = "Close task", onClick = dismiss))
    }
}

@Composable
private fun TaskTextHost(inRouteDialog: Boolean, saving: Boolean, onBack: () -> Unit, content: @Composable () -> Unit) {
    if (inRouteDialog) {
        TaskSheetBackHandler(saving, onBack)
        content()
    } else Dialog(onDismissRequest = onBack, properties = DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false, dismissOnClickOutside = false)) {
        val window = (LocalView.current.parent as? DialogWindowProvider)?.window
        SideEffect { window?.setDimAmount(0f) }
        content()
    }
}

/** Full-screen editor for the title and description, opened from either one on the task sheet. */
@Composable
private fun TaskTextPanel(inRouteDialog: Boolean, title: TextFieldState, description: TextFieldState, focusDescription: Boolean, saving: Boolean, error: String?,
    onSave: () -> Unit, onBack: () -> Unit) {
    val colors = TimeboxTheme.colors
    val hasTitle by remember(title) { derivedStateOf { title.text.isNotBlank() } }
    TaskTextHost(inRouteDialog, saving, onBack) {
        // Don't relayout the toolbar for a short local transaction. Disable
        // actions immediately and show the saving state if storage is slow.
        var showProgress by remember(saving, inRouteDialog) { mutableStateOf(saving && !inRouteDialog) }
        if (saving && inRouteDialog) LaunchedEffect(Unit) {
            kotlinx.coroutines.delay(150)
            showProgress = true
        }
        val panelColor = colors.low.copy(alpha = 1f)
        Surface(Modifier.fillMaxSize(), color = panelColor, contentColor = colors.on) {
            Column(Modifier.fillMaxSize().systemBarsPadding().imePadding()) {
                Row(Modifier.fillMaxWidth().padding(start = 4.dp, end = 12.dp, top = 8.dp, bottom = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                    IconButton(onClick = onBack, enabled = !saving) { Icon(Icons.AutoMirrored.Outlined.ArrowBack, "Back to task") }
                    Text("Edit task", Modifier.weight(1f).padding(start = 12.dp), fontSize = 20.sp, fontWeight = FontWeight.Medium)
                    TextButton(onClick = onSave, enabled = !saving && error == null && hasTitle) {
                        Text(if (showProgress) "Saving…" else "Save", fontWeight = FontWeight.Medium)
                    }
                }
                if (showProgress) LinearProgressIndicator(Modifier.fillMaxWidth())
                Column(Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(horizontal = 12.dp, vertical = 4.dp)) {
                    val titleFocus = remember { FocusRequester() }
                    val descriptionFocus = remember { FocusRequester() }
                    TaskTextCard(RoundedCornerShape(topStart = 20.dp, topEnd = 20.dp, bottomStart = 4.dp, bottomEnd = 4.dp), {
                        Icon(Icons.Outlined.RadioButtonUnchecked, null, Modifier.size(28.dp), tint = colors.onVariant)
                    }) {
                        TaskTextField(title, "Task name", "Task title", !saving,
                            TextStyle(color = colors.on, fontSize = 22.sp, lineHeight = 28.sp, fontWeight = FontWeight.Medium),
                            Modifier.focusRequester(titleFocus), ImeAction.Next) { descriptionFocus.requestFocus() }
                    }
                    Spacer(Modifier.height(3.dp))
                    TaskTextCard(RoundedCornerShape(topStart = 4.dp, topEnd = 4.dp, bottomStart = 20.dp, bottomEnd = 20.dp), {
                        Icon(Icons.AutoMirrored.Outlined.Notes, null, Modifier.size(24.dp), tint = colors.onVariant)
                    }) {
                        TaskTextField(description, "Description", "Task description", !saving,
                            TextStyle(color = colors.on, fontSize = 16.sp, lineHeight = 24.sp), Modifier.focusRequester(descriptionFocus))
                    }
                    if (error != null) Text(error, color = colors.error, modifier = Modifier.padding(12.dp))
                    val windowInfo = LocalWindowInfo.current
                    val keyboard = LocalSoftwareKeyboardController.current
                    // Focus once the dialog window has it, so the keyboard opens with the panel.
                    LaunchedEffect(Unit) {
                        snapshotFlow { windowInfo.isWindowFocused }.first { it }
                        (if (focusDescription) descriptionFocus else titleFocus).requestFocus()
                        keyboard?.show()
                    }
                }
            }
        }
    }
}

@Composable
private fun TaskTextCard(shape: androidx.compose.ui.graphics.Shape, leading: @Composable () -> Unit, content: @Composable () -> Unit) {
    Surface(color = TimeboxTheme.colors.surf, shape = shape, modifier = Modifier.fillMaxWidth()) {
        Row(Modifier.padding(start = 4.dp, end = 16.dp).heightIn(min = 64.dp), verticalAlignment = Alignment.CenterVertically) {
            Box(Modifier.size(48.dp), contentAlignment = Alignment.Center) { leading() }
            Box(Modifier.weight(1f).padding(start = 8.dp, top = 16.dp, bottom = 16.dp)) { content() }
        }
    }
}

/** Opens with the cursor after the existing text, ready to continue typing. */
@Composable
private fun TaskTextField(field: TextFieldState, placeholder: String, description: String, enabled: Boolean, style: TextStyle,
    modifier: Modifier = Modifier, imeAction: ImeAction = ImeAction.Default, onNext: () -> Unit = {}) {
    val empty by remember(field) { derivedStateOf { field.text.isEmpty() } }
    BasicTextField(state = field, enabled = enabled, textStyle = style,
        cursorBrush = SolidColor(TimeboxTheme.colors.on),
        keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.Sentences, imeAction = imeAction),
        onKeyboardAction = if (imeAction == ImeAction.Next) { _ -> onNext() } else null,
        modifier = modifier.fillMaxWidth().semantics { contentDescription = description },
        decorator = { inner -> if (empty) Text(placeholder, style = style.copy(color = TimeboxTheme.colors.onVariant, fontWeight = FontWeight.Normal)); inner() })
}

/** Use the sheet window's normal Back dispatcher; Material's overlay callback hides it before draft confirmation. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun TaskSheetBackHandler(saving: Boolean, onBack: () -> Unit) {
    val keyboard = LocalSoftwareKeyboardController.current
    val imeVisible = WindowInsets.isImeVisible
    CompositionLocalProvider(LocalOnBackPressedDispatcherOwner provides checkNotNull(LocalView.current.findViewTreeOnBackPressedDispatcherOwner())) {
        BackHandler { if (!saving) { if (imeVisible) keyboard?.hide() else onBack() } }
    }
}


internal fun deadlineText(draft: TaskDetailDraft): String = when (draft.deadlineMode) {
    TaskDeadlineMode.None -> "Add deadline"
    TaskDeadlineMode.DateOnly -> editorDate(draft.deadlineDate)
    TaskDeadlineMode.DateTime -> "${editorDate(draft.deadlineDate)} · ${draft.deadlineTime}"
}

@Composable
internal fun TaskSheetRow(icon: ImageVector, value: String, label: String, enabled: Boolean = true, onClick: () -> Unit) {
    Row(Modifier.fillMaxWidth().clickable(enabled = enabled, onClick = onClick).heightIn(min = 54.dp), verticalAlignment = Alignment.CenterVertically) {
        Icon(icon, null, Modifier.size(21.dp), tint = TimeboxTheme.colors.onVariant)
        Text(value, Modifier.weight(1f).padding(start = 16.dp), color = TimeboxTheme.colors.on)
        Text(label, color = TimeboxTheme.colors.onVariant, fontSize = 12.sp)
    }
}

private val scheduleTimeFormat = DateTimeFormatter.ofPattern("HH:mm")
private val TaskTimeChips = listOf(9, 12, 17).map { TimeChip("%02d:00".format(it), LocalTime.of(it, 0)) }
private val scheduleDateFormat = DateTimeFormatter.ofPattern("EEE d MMM", java.util.Locale.ENGLISH)

/** The picked date, or null while the deadline or reminder is unset. */
internal fun scheduleDate(draft: TaskDetailDraft, reminder: Boolean): LocalDate? = when {
    reminder && !draft.reminderEnabled -> null
    !reminder && draft.deadlineMode == TaskDeadlineMode.None -> null
    else -> runCatching { LocalDate.parse(if (reminder) draft.reminderDate else draft.deadlineDate) }.getOrNull()
}

/** The picked time, or null when unset; a date-only deadline has no time. */
internal fun scheduleTime(draft: TaskDetailDraft, reminder: Boolean): LocalTime? = when {
    scheduleDate(draft, reminder) == null -> null
    reminder -> runCatching { LocalTime.parse(draft.reminderTime) }.getOrNull()
    draft.deadlineMode == TaskDeadlineMode.DateTime -> runCatching { LocalTime.parse(draft.deadlineTime) }.getOrNull()
    else -> null
}

/**
 * Picking a date is what sets a deadline or reminder. A deadline keeps any time already chosen;
 * a new reminder starts at the suggested time on the suggested day, otherwise 09:00.
 */
internal fun withScheduleDate(draft: TaskDetailDraft, reminder: Boolean, date: LocalDate, suggestedReminder: java.time.ZonedDateTime): TaskDetailDraft {
    val time = scheduleTime(draft, reminder)
    return if (reminder) draft.copy(reminderEnabled = true, reminderDate = date.toString(), reminderTime = (time
        ?: if (date == suggestedReminder.toLocalDate()) suggestedReminder.toLocalTime() else LocalTime.of(9, 0)).format(scheduleTimeFormat))
    else draft.copy(deadlineMode = if (time == null) TaskDeadlineMode.DateOnly else TaskDeadlineMode.DateTime, deadlineDate = date.toString())
}

/** Choosing a time needs a date first; without one the draft is unchanged. */
internal fun withScheduleTime(draft: TaskDetailDraft, reminder: Boolean, time: LocalTime): TaskDetailDraft = when {
    scheduleDate(draft, reminder) == null -> draft
    reminder -> draft.copy(reminderTime = time.format(scheduleTimeFormat))
    else -> draft.copy(deadlineMode = TaskDeadlineMode.DateTime, deadlineTime = time.format(scheduleTimeFormat))
}

internal fun withoutDeadlineTime(draft: TaskDetailDraft): TaskDetailDraft =
    if (draft.deadlineMode == TaskDeadlineMode.DateTime) draft.copy(deadlineMode = TaskDeadlineMode.DateOnly) else draft

internal fun withoutSchedule(draft: TaskDetailDraft, reminder: Boolean): TaskDetailDraft =
    if (reminder) draft.copy(reminderEnabled = false) else draft.copy(deadlineMode = TaskDeadlineMode.None)

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun TaskScheduleEditor(draft: TaskDetailDraft, reminder: Boolean, timezone: String, today: LocalDate, enabled: Boolean,
    notificationsAllowed: Boolean, requestPermission: () -> Unit, onChange: (TaskDetailDraft) -> Unit) {
    val context = LocalContext.current
    val date = scheduleDate(draft, reminder)
    val time = scheduleTime(draft, reminder)
    fun setDate(value: LocalDate) {
        if (reminder && date == null && !notificationsAllowed && !BuildConfig.MULTI_USER) requestPermission()
        onChange(withScheduleDate(draft, reminder, value, suggestedReminderStart(java.time.Instant.now(), ZoneId.of(timezone))))
    }
    var pickingTime by remember { mutableStateOf(false) }
    fun pickTime() { pickingTime = true }
    if (pickingTime) TimeboxTimePicker(
        kicker = if (reminder) "Reminder time" else "Deadline time",
        initial = time ?: LocalTime.of(if (reminder) 9 else 17, 0),
        subtitle = date?.format(scheduleDateFormat),
        chips = TaskTimeChips,
        problem = { picked ->
            if (!reminder && date != null && deadlineInstant(date.atTime(picked), ZoneId.of(timezone)) == null)
                "Time unavailable" else null
        },
        onConfirm = { picked -> pickingTime = false; onChange(withScheduleTime(draft, reminder, picked)) },
        onDismiss = { pickingTime = false },
    )
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        listOf("Today" to today, "Tomorrow" to today.plusDays(1), "Next week" to today.plusWeeks(1)).forEach { (label, day) ->
            FilterChip(selected = date == day, onClick = { setDate(day) }, enabled = enabled, label = { Text(label) })
        }
    }
    var choosingDate by rememberSaveable { mutableStateOf(false) }
    TaskSheetRow(Icons.Outlined.CalendarToday, date?.format(scheduleDateFormat) ?: "Choose date", "Choose date", enabled) { choosingDate = true }
    if (choosingDate) TimeboxDatePickerSheet(
        kicker = if (reminder) "Reminder" else "Deadline", initial = date ?: today, today = today,
        onConfirm = { selected -> choosingDate = false; setDate(selected) }, onDismiss = { choosingDate = false },
    )
    // The time row stays visible but muted until a date is picked.
    if (!reminder && time != null) Row(verticalAlignment = Alignment.CenterVertically) {
        Box(Modifier.weight(1f)) { TaskSheetRow(Icons.Outlined.Schedule, time.format(scheduleTimeFormat), "Change time", enabled, ::pickTime) }
        IconButton(onClick = { onChange(withoutDeadlineTime(draft)) }, enabled = enabled) { Icon(Icons.Outlined.Close, "Remove time") }
    } else Box(Modifier.alpha(if (date == null) 0.38f else 1f)) {
        TaskSheetRow(Icons.Outlined.Schedule, time?.format(scheduleTimeFormat) ?: "Add time",
            if (date == null) "Pick a date first" else if (reminder) "Choose time" else "Optional", enabled && date != null, ::pickTime)
    }
    if (date != null) TextButton(onClick = { onChange(withoutSchedule(draft, reminder)) }, enabled = enabled) {
        Icon(Icons.Outlined.Delete, null, Modifier.size(18.dp)); Spacer(Modifier.width(6.dp)); Text(if (reminder) "Clear reminder" else "Clear deadline")
    }
    Text(timezone, color = TimeboxTheme.colors.onVariant, fontSize = 12.sp)
    if (reminder && !notificationsAllowed) Text(if (BuildConfig.MULTI_USER) "System alerts are off. In-app reminders are available in Notifications." else "Reminders are saved, but notifications are disabled on this device.", color = TimeboxTheme.colors.error)
}
