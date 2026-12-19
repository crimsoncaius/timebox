package com.timebox.android.ui.day

import com.timebox.android.data.primaryIdentity
import com.timebox.android.data.secondaryIdentity
import com.timebox.android.data.identityText
import com.timebox.android.data.activityIdentityText
import com.timebox.android.ui.runningTime

import com.timebox.android.data.parseActivityInstant

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.repeatOnLifecycle
import com.timebox.android.TimeboxApplication
import com.timebox.android.BuildConfig
import com.timebox.android.ui.plannerActivityRepository
import com.timebox.android.ui.plannerTrackingHandoff
import com.timebox.android.ui.rememberRepository
import com.timebox.android.data.ActivityRepository
import com.timebox.android.data.matchesPlan
import com.timebox.android.data.TaskType
import com.timebox.android.data.remote.ActivityKind
import com.timebox.android.ui.components.DiagnosticText
import com.timebox.android.ui.components.HelperText
import com.timebox.android.ui.components.RelatedCard
import com.timebox.android.ui.components.SheetHelp
import com.timebox.android.ui.components.SheetPrimary
import com.timebox.android.ui.components.SheetSecondary
import com.timebox.android.ui.components.TimeboxSheet
import com.timebox.android.ui.elapsedDuration
import com.timebox.android.data.Lane
import com.timebox.android.ui.theme.TimeboxTheme
import java.time.Duration
import java.time.Instant
import java.time.ZoneId
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ActivityTracking(
    taskTypes: List<TaskType>, onChanged: () -> Unit,
    repository: ActivityRepository = plannerActivityRepository(),
    focus: Boolean = false, focusTask: @Composable (@Composable () -> Unit) -> Unit = { elapsed -> elapsed() }, planning: Boolean = false, onEnterFocus: () -> Unit = {},
    controlsVisible: Boolean = true,
    createTaskType: suspend (String) -> Result<TaskType> = rememberRepository()::createTaskType,
) {
    val state by repository.state.collectAsState()
    val plannerRepository = rememberRepository()
    val owner = LocalLifecycleOwner.current
    val scope = rememberCoroutineScope()
    val changed by rememberUpdatedState(onChanged)
    var switching by remember { mutableStateOf(false) }
    var reviewingLegacy by remember { mutableStateOf(false) }
    var reviewingRejected by remember { mutableStateOf(false) }
    var stopping by remember { mutableStateOf(false) }
    var starting by remember { mutableStateOf(false) }
    var startSaving by remember { mutableStateOf(false) }
    var startError by remember { mutableStateOf<String?>(null) }
    var stopSaving by remember { mutableStateOf(false) }
    var switchSaving by remember { mutableStateOf(false) }
    var notesTargetId by remember { mutableStateOf<Int?>(null) }
    var targetId by remember { mutableStateOf<Int?>(null) }
    var timing by remember { mutableStateOf<ActivityTimeValue?>(null) }
    var typeError by remember { mutableStateOf<String?>(null) }
    var timingError by remember { mutableStateOf<String?>(null) }
    var selectedType by remember { mutableStateOf<TaskType?>(null) }
    var name by remember { mutableStateOf("") }
    var editingCurrent by remember { mutableStateOf(false) }
    var planRevision by remember { mutableStateOf<String?>(null) }
    var planMinutes by remember { mutableStateOf<Int?>(null) }
    var now by remember { mutableStateOf(Instant.now()) }
    LaunchedEffect(repository, owner) {
        owner.lifecycle.repeatOnLifecycle(Lifecycle.State.STARTED) {
            launch {
                while (true) { withContext(Dispatchers.IO) { repository.refresh() }; delay(5000) }
            }
            launch { while (true) { now = repository.now(); delay(1000) } }
        }
    }
    LaunchedEffect(state.snapshot?.cursor) { if (state.snapshot != null) changed() }
    LaunchedEffect(state.feedback) {
        if (state.feedback != null) { delay(6000); repository.dismissFeedback() }
    }
    val current = state.snapshot?.current
    var focusOptions by remember { mutableStateOf(false) }
    val question = if (BuildConfig.MULTI_USER) null else state.snapshot?.checkIn?.question
    var checkInOpen by remember(question?.id) { mutableStateOf(question != null && !repository.checkInDismissed(question.id)) }
    val checkIns = if (BuildConfig.MULTI_USER) null else (LocalContext.current.applicationContext as? TimeboxApplication)?.checkIns
    val detectionAccess = checkIns?.access?.collectAsState()?.value
    val context = LocalContext.current
    var createdTypes by remember { mutableStateOf(emptyList<TaskType>()) }
    var typeQuery by remember { mutableStateOf("") }
    val requestedQuestion = checkIns?.openQuestion?.collectAsState()?.value
    LaunchedEffect(requestedQuestion, question?.id) {
        if (requestedQuestion != null && requestedQuestion == question?.id) { checkInOpen = true; checkIns?.consumeOpen() }
    }
    fun dismissCheckIn() { checkInOpen = false; question?.let { scope.launch { repository.dismissCheckIn(it.id) } } }

    // An open sheet owns its draft: its own commit changes the current activity before it closes.
    LaunchedEffect(current?.id) { if (!starting && !switching) { selectedType = null; typeQuery = ""; typeError = null } }
    LaunchedEffect(starting, switching) { typeError = null }
    val plan = repository.currentPlan()
    // Without a covering Planned Block, starting waits for an explicit Task Type.
    fun start() {
        if (plan != null) scope.launch(Dispatchers.IO) { repository.command(ActivityKind.Start) }
        else { selectedType = null; name = ""; typeQuery = ""; startError = null; timing = null; planMinutes = null; timingError = null; planRevision = state.snapshot?.planNowRevision; editingCurrent = false; starting = true }
    }
    val handoff = plannerTrackingHandoff()
    val sheetRequest = handoff?.sheet?.collectAsState()?.value
    // The proposal a prefilled sheet came from; its card follows whatever the sheet applies.
    var proposalId by remember { mutableStateOf<String?>(null) }
    val zone = runCatching { ZoneId.of(state.snapshot!!.reportingTimezone) }.getOrDefault(ZoneId.of("UTC"))
    LaunchedEffect(sheetRequest, state.snapshot != null, controlsVisible) {
        if (sheetRequest == null || state.snapshot == null || focus || !controlsVisible) return@LaunchedEffect
        val request = handoff.consumeSheet() ?: return@LaunchedEffect
        planRevision = state.snapshot?.planNowRevision
        planMinutes = null
        editingCurrent = false
        selectedType = state.snapshot?.taskTypes?.find { it.id == request.taskTypeId }?.let { TaskType(it.id, it.name, 0) }
        typeQuery = selectedType?.name.orEmpty(); typeError = null; timingError = null; startError = null
        name = request.name.orEmpty()
        timing = request.at?.let { ActivityTimeValue.from(it, zone) }
        proposalId = request.proposalId
        val running = state.snapshot?.current
        if (running == null) starting = true else { targetId = running.id; switching = true }
    }
    fun reportApplied(operationId: String?, at: Instant?) {
        val id = proposalId ?: return
        proposalId = null
        val snapshot = repository.state.value.snapshot ?: return
        val record = operationId?.let { op -> snapshot.records.find { snapshot.provenance[it.id.toString()] == op } }
            ?: snapshot.current ?: return
        handoff?.reportApplied(id, RecordRef.of(record, snapshot).let { ref -> at?.let { ref.copy(start = it) } ?: ref })
    }
    val enabled = !state.busy && state.snapshot != null
    val statusFlags = StatusFlags(
        offline = state.offline, pending = state.pending, busy = state.busy,
        hasSnapshot = state.snapshot != null, error = state.error, refreshing = state.refreshing,
    )
    val availableTypes = ((state.snapshot?.taskTypes?.takeIf { it.isNotEmpty() }?.map { TaskType(it.id, it.name, 0) } ?: taskTypes) + createdTypes).distinctBy { it.id }
    val createType: (String) -> Unit = { path ->
        typeError = null
        scope.launch {
            try {
                val created = createTaskType(path).getOrThrow()
                createdTypes = createdTypes + created
                selectedType = created
                typeQuery = created.name
                withContext(Dispatchers.IO) { repository.refresh() }
            } catch (cancelled: kotlinx.coroutines.CancellationException) {
                throw cancelled
            } catch (cause: Exception) {
                typeError = cause.message ?: "Could not create Task Type."
            }
        }
    }
    val colors = TimeboxTheme.colors
    val planNowAvailable = state.snapshot?.planNowRevision != null
    val linkedPlan = current?.plannedBlockId?.let { id -> state.snapshot?.plans?.find { it.id == id } }
    val linkedPlanEnd = linkedPlan?.let { parseActivityInstant(it.endAt) }
    fun openCurrentEditor() {
        current?.let { item ->
            planRevision = state.snapshot?.planNowRevision
            targetId = item.id; timing = null; timingError = null; planMinutes = null
            selectedType = availableTypes.find { it.id == item.taskTypeId }
            name = item.name.orEmpty(); editingCurrent = true; switching = true
        }
    }
    fun openSwitch(id: Int) {
        planRevision = state.snapshot?.planNowRevision
        targetId = id; timing = null; timingError = null; planMinutes = null
        selectedType = null; name = ""; typeQuery = ""; editingCurrent = false; switching = true
    }
    val keepCurrent = editingCurrent && current != null && current.taskTypeId == selectedType?.id && current.name.orEmpty() == name.trim()
    LaunchedEffect(switching) { if (!switching) { editingCurrent = false; planMinutes = null } }
    val content: @Composable () -> Unit = {
        Column(Modifier.fillMaxWidth().padding(horizontal = if (focus) 0.dp else 20.dp)) {
            if (focus && current != null) {
                Spacer(Modifier.height(36.dp))
                current.secondaryIdentity()?.let { Text(it, style = TimeboxTheme.type.kicker, color = colors.actual) }
                Spacer(Modifier.height(16.dp))
                Text(current.primaryIdentity(),
                    style = TimeboxTheme.type.display, color = colors.on)
                val elapsed: @Composable () -> Unit = {
                    Spacer(Modifier.height(28.dp))
                    HorizontalDivider(color = colors.hairline)
                    Column(Modifier.fillMaxWidth().padding(vertical = 16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        val seconds = Duration.between(parseActivityInstant(current.startAt), now).seconds.coerceAtLeast(0)
                        ActivityTimeMetrics(true, seconds, now, linkedPlanEnd)
                    }
                }
                focusTask(elapsed)
            }
            if (!focus) {
                val timeFormat = java.time.format.DateTimeFormatter.ofPattern("H:mm")
                val hint = if (current != null) plannedNowHint(
                    plan = plan, currentPlannedBlockId = current.plannedBlockId,
                    matchesPlan = plan != null && current.matchesPlan(plan),
                    planName = plan?.let { activityIdentityText(it.name, it.taskTitle, availableTypes.find { type -> type.id == it.taskTypeId }?.name) }.orEmpty(),
                    zone = zone,
                ) else null
                CurrentActivityControl(
                    activity = current?.primaryIdentity().orEmpty(),
                    secondary = current?.secondaryIdentity(),
                    since = current?.let { timeFormat.format(parseActivityInstant(it.startAt).atZone(zone)) },
                    elapsedSeconds = current?.let { Duration.between(parseActivityInstant(it.startAt), now).seconds } ?: 0,
                    running = current != null, enabled = enabled, focusEnabled = enabled && !planning,
                    onStart = ::start,
                    onNotes = { current?.let { notesTargetId = it.id } },
                    onSwitch = { current?.let { openSwitch(it.id) } },
                    onStop = { current?.let { targetId = it.id; timing = null; timingError = null; stopping = true } },
                    onFocus = onEnterFocus,
                    onEdit = if (planNowAvailable) ::openCurrentEditor else null,
                    planHint = hint,
                    onPlanHint = {
                        if (plan != null) scope.launch(Dispatchers.IO) {
                            if (hint is PlanHint.CountToward) repository.countTowardPlan(plan) else repository.command(ActivityKind.Switch, plan = plan)
                        }
                    },
                )
            }
            ActivityTrackingStatusChip(
                flags = statusFlags,
                retryDisabled = statusFlags.busy,
                onRetry = { scope.launch(Dispatchers.IO) { if (state.pending) repository.retry() else repository.refresh() } },
                modifier = Modifier.padding(top = if (focus) 12.dp else 4.dp, bottom = 4.dp),
            )
            if (!state.refreshing) state.error?.let { Text(it, color = colors.onVariant, style = TimeboxTheme.type.bodySmall) }
            if (question != null && !checkInOpen) TextButton(onClick = { checkInOpen = true }) { Text("Check-in waiting") }
            if (focus && current != null && plan != null && current.plannedBlockId != plan.id) {
                val counts = current.matchesPlan(plan)
                PlannedBlockSuggestion(
                    name = activityIdentityText(plan.name, plan.taskTitle, availableTypes.find { it.id == plan.taskTypeId }?.name),
                    timing = plannedSuggestionTiming(plan, now, runCatching { ZoneId.of(state.snapshot!!.reportingTimezone) }.getOrDefault(ZoneId.systemDefault())),
                    enabled = enabled, focus = focus,
                    onSwitch = { scope.launch(Dispatchers.IO) { if (counts) repository.countTowardPlan(plan) else repository.command(ActivityKind.Switch, plan = plan) } },
                    actionLabel = if (counts) "Count toward plan" else "Switch",
                )
            }
            state.feedback?.let { Text(it, color = colors.onVariant) }
            if (!focus && state.rejectedRecovery != null) {
                TextButton(onClick = { reviewingRejected = !reviewingRejected }) { Text("Review rejected changes") }
                if (reviewingRejected) {
                    HelperText("These changes were not replayed. Use Day add/edit to correct the saved timeline.")
                    TextButton(onClick = {
                        scope.launch(Dispatchers.IO) {
                            if (repository.dismissRejectedRecovery()) withContext(Dispatchers.Main) { reviewingRejected = false }
                        }
                    }) { Text("Dismiss reviewed changes") }
                    HelperText("Dismissing hides this notice. Recovery data stays saved on this device.")
                    DiagnosticText(state.rejectedRecovery!!)
                }
            }
            if (!focus && state.legacyRecovery != null) {
                TextButton(onClick = { reviewingLegacy = !reviewingLegacy }) { Text("Review old Work Mode data") }
                if (reviewingLegacy) {
                    HelperText("Saved device observations, not recorded time. Use Day add/edit for corrections.")
                    DiagnosticText(state.legacyRecovery!!)
                }
            }
        }
    }
    if (focus) {
        Column(Modifier.fillMaxSize()) {
            Column(Modifier.weight(1f).verticalScroll(rememberScrollState())) { content() }
            OutlinedButton(
                enabled = enabled && current != null,
                onClick = { current?.let { notesTargetId = it.id } },
                modifier = Modifier.fillMaxWidth().padding(top = 12.dp).heightIn(min = 48.dp),
                border = androidx.compose.foundation.BorderStroke(1.dp, colors.hairline),
            ) { Text("Notes", style = TimeboxTheme.type.button, color = colors.on) }
            FilledTonalButton(
                enabled = enabled && current != null,
                onClick = { current?.let { openSwitch(it.id) } },
                modifier = Modifier.fillMaxWidth().padding(top = 8.dp, bottom = 16.dp).heightIn(min = 48.dp),
                colors = ButtonDefaults.filledTonalButtonColors(containerColor = colors.low, contentColor = colors.on),
            ) { Text("Switch activity", style = TimeboxTheme.type.button) }
            TextButton(onClick = { focusOptions = true }, modifier = Modifier.align(Alignment.CenterHorizontally)) {
                Text("Focus options", style = TimeboxTheme.type.bodySmall, color = colors.onVariant)
            }
        }
    } else if (controlsVisible) content()
    if (focusOptions) ModalBottomSheet(onDismissRequest = { focusOptions = false }) {
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(24.dp), verticalArrangement = Arrangement.spacedBy(16.dp)) {
            Text("Focus options", style = TimeboxTheme.type.screenTitle, color = colors.on)
            com.timebox.android.ui.focus.FocusWakeSettingRow()
            if (state.checkInPreferences.enabled && detectionAccess == com.timebox.android.checkin.DetectionAccess.Denied) {
                HorizontalDivider(color = colors.hairline)
                Text("Screen-off detection", style = TimeboxTheme.type.sectionTitle, color = colors.on)
                Text("Allow usage access for optional inactivity check-ins. Recording works without it.", style = TimeboxTheme.type.body, color = colors.onVariant)
                OutlinedButton(onClick = { context.startActivity(android.content.Intent(android.provider.Settings.ACTION_USAGE_ACCESS_SETTINGS).setData(android.net.Uri.parse("package:${context.packageName}"))) }) { Text("Enable screen-off detection") }
            }
            TextButton(onClick = { focusOptions = false }, modifier = Modifier.align(Alignment.CenterHorizontally)) { Text("Done") }
        }
    }
    if (question != null && current != null && checkInOpen) {
        val since = parseActivityInstant(current.startAt)
        TimeboxSheet(
            lane = Lane.Actual,
            kicker = "Check-in",
            title = "Still doing this?",
            onDismiss = { dismissCheckIn() },
            secondary = SheetSecondary.Action("Switch activity", { dismissCheckIn(); openSwitch(current.id) }),
            primary = SheetPrimary.Action("Yes, still doing this") {
                scope.launch { if (repository.checkIn(com.timebox.android.data.remote.CheckInEventDto("confirm", questionId = question.id))) checkInOpen = false }
            },
        ) {
            RelatedCard(
                lane = Lane.Actual,
                caption = "Recording since ${switchTimeLabel(since, zone)}",
                trailing = elapsedDuration(Duration.between(since, now).toMinutes().coerceAtLeast(0)),
                title = current.primaryIdentity(),
                text = current.secondaryIdentity(),
            )
            SheetHelp("Recording continues while you decide.")
        }
    }
    val notesTarget = state.snapshot?.records?.find { it.id == notesTargetId }
        ?: current?.takeIf { it.id == notesTargetId }
    if (notesTargetId != null && notesTarget != null) CurrentActivityNotesSheet(
        actual = notesTarget,
        activityRepository = repository,
        onDismiss = { notesTargetId = null },
    )
    if (starting && current == null && !planNowAvailable) StartTrackingSheet(
        history = if (state.snapshot?.startHistoryReady == true) StartHistory(
            records = state.snapshot?.records.orEmpty(), plans = state.snapshot?.plans.orEmpty(), now = now, zone = zone,
            timing = timing, onTimingChange = { timing = it; startError = null },
            loadPlanTitles = { date ->
                plannerRepository.getDayPreview(date).getOrNull()
                    ?.blocks?.filter { it.lane == com.timebox.android.data.Lane.Planned }
                    ?.associate { it.id to it.primaryIdentity() }.orEmpty()
            },
        ) else null,
        taskTypes = availableTypes, selectedType = selectedType, onTypeChange = { selectedType = it; typeQuery = it.name; typeError = null },
        name = name, onNameChange = { name = it },
        enabled = enabled, busy = startSaving || state.busy, error = startError,
        onDismiss = { if (!startSaving) { starting = false; proposalId = null } },
        onConfirm = {
            if (!startSaving) {
                startSaving = true
                val typeId = selectedType!!.id
                val at = timing?.resolve(zone)?.takeIf { it < now }
                val assistantProposalId = proposalId
                scope.launch {
                    try {
                        var operation: String? = null
                        if (withContext(Dispatchers.IO) { repository.command(ActivityKind.Start, typeId, name.trim().ifBlank { null }, effectiveAt = at,
                            assistantProposalId = assistantProposalId, onOperation = { operation = it }) }) {
                            reportApplied(operation, at)
                            starting = false; selectedType = null; name = ""; typeQuery = ""; timing = null
                        } else startError = repository.state.value.error ?: "Could not start tracking."
                    } finally { startSaving = false }
                }
            }
        },
        onCreateType = createType, typeError = typeError,
        onTypeQueryChange = { typeError = null },
    )
    val switchTarget = state.snapshot?.records?.find { it.id == targetId } ?: current?.takeIf { it.id == targetId }
    val confirmActivity: (List<Int>) -> Unit = { replacedPlans ->
            if (!switchSaving) {
                val savedAt = repository.now()
                val kind = if (starting) ActivityKind.Start else ActivityKind.Switch
                val expectedCurrent = if (starting) null else targetId
                val assistantProposalId = proposalId
                switchSaving = true
                scope.launch {
                    try {
                        val at = timing?.resolve(java.time.ZoneId.of(state.snapshot?.reportingTimezone ?: "UTC"))
                        var operation: String? = null
                        if (withContext(Dispatchers.IO) {
                            if (planNowAvailable && planMinutes != null) {
                                check(!repository.state.value.offline && !repository.state.value.pending) { "Connect and sync before changing the plan." }
                                repository.planNow(com.timebox.android.data.remote.PlanNowRequestDto(
                                    operationId = java.util.UUID.randomUUID().toString(),
                                    revision = checkNotNull(planRevision) { "Refresh the plan before saving." },
                                    currentId = expectedCurrent, effectiveAt = savedAt.toString(), minutes = planMinutes!!,
                                    taskTypeId = selectedType!!.id, taskId = if (keepCurrent) current?.taskId else null,
                                    name = name.trim().ifBlank { null }, replacePlanIds = replacedPlans,
                                ))
                            } else if (planNowAvailable && keepCurrent) true
                            else repository.command(kind, selectedType!!.id, name, effectiveAt = at, observedTargetId = expectedCurrent,
                                assistantProposalId = assistantProposalId, onOperation = { operation = it })
                        }) {
                            changed()
                            reportApplied(operation, at)
                            switching = false; starting = false; selectedType = null; name = ""; typeQuery = ""
                        } else { timingError = repository.state.value.error; planRevision = repository.state.value.snapshot?.planNowRevision }
                    } catch (cancelled: kotlinx.coroutines.CancellationException) { throw cancelled } catch (error: Exception) { timingError = error.message } finally { switchSaving = false }
                }
            }
        }
    if ((switching || (planNowAvailable && starting)) && !stopping) SwitchActivitySheet(
        planMinutes = planMinutes,
        onPlanMinutes = if (planNowAvailable) { value -> planMinutes = value; if (value != null) timing = null } else null,
        editCurrent = editingCurrent,
        startTracking = starting,
        keepCurrent = keepCurrent,
        currentTaskId = if (keepCurrent) current?.taskId else null,
        currentTaskTitle = if (keepCurrent) current?.task?.title else null,
        currentPlanId = if (keepCurrent) current?.plannedBlockId else null,
        allowHistory = if (starting) state.snapshot?.startHistoryReady == true else state.snapshot?.switchHistoryReady == true,
        currentActivity = switchTarget?.identityText().orEmpty(),
        currentId = targetId ?: 0, start = switchTarget?.startAt?.let(::parseActivityInstant) ?: now,
        loadPlanTitles = { date ->
            plannerRepository.getDayPreview(date).getOrNull()
                ?.blocks?.filter { it.lane == com.timebox.android.data.Lane.Planned }
                ?.associate { it.id to it.primaryIdentity() }.orEmpty()
        },
        records = state.snapshot?.records.orEmpty(), plans = state.snapshot?.plans.orEmpty(),
        taskTypes = availableTypes, selectedType = selectedType, onTypeChange = { selectedType = it; typeQuery = it.name; typeError = null },
        name = name, onNameChange = { name = it }, timing = timing,
        onTimingChange = { timing = it; timingError = null }, now = now,
        zone = java.time.ZoneId.of(state.snapshot?.reportingTimezone ?: "UTC"),
        enabled = enabled && (if (starting) current == null else switchTarget != null && (switchSaving || current?.id == targetId)), busy = state.busy || switchSaving,
        error = if (!switchSaving && (if (starting) current != null else current?.id != targetId)) "The current activity changed. Close this sheet and review it." else timingError,
        onDismiss = { if (!switchSaving) { switching = false; starting = false; proposalId = null } },
        onConfirm = { confirmActivity(emptyList()) },
        onConfirmPlan = confirmActivity,
        planEnabled = !state.offline && !state.pending,
        onCreateType = createType, typeError = typeError,
        onTypeQueryChange = { typeError = null },
    )
    val stopTarget = state.snapshot?.records?.find { it.id == targetId } ?: current?.takeIf { it.id == targetId }
    if (stopping && stopTarget != null) StopTrackingSheet(
        currentId = stopTarget.id, records = state.snapshot?.records.orEmpty(),
        plans = state.snapshot?.plans.orEmpty(), taskTypes = availableTypes,
        loadPlanTitles = { date ->
            plannerRepository.getDayPreview(date).getOrNull()
                ?.blocks?.filter { it.lane == com.timebox.android.data.Lane.Planned }
                ?.associate { it.id to it.primaryIdentity() }.orEmpty()
        },
        activity = stopTarget.identityText(),
        start = parseActivityInstant(stopTarget.startAt), timing = timing,
        onTimingChange = { timing = it; timingError = null }, now = now,
        zone = java.time.ZoneId.of(state.snapshot?.reportingTimezone ?: "UTC"),
        enabled = enabled, busy = stopSaving || state.busy, error = timingError,
        onDismiss = { stopping = false },
        onConfirm = {
            if (!stopSaving) {
                stopSaving = true
                scope.launch {
                    try {
                        val at = timing?.resolve(java.time.ZoneId.of(state.snapshot?.reportingTimezone ?: "UTC"))
                        if (withContext(Dispatchers.IO) { repository.command(ActivityKind.Stop, effectiveAt = at, observedTargetId = targetId) }) {
                            stopping = false
                        } else timingError = repository.state.value.error
                    } catch (error: kotlinx.coroutines.CancellationException) {
                        throw error
                    } catch (error: Exception) {
                        timingError = error.message
                    } finally {
                        stopSaving = false
                    }
                }
            }
        },
    )
}
