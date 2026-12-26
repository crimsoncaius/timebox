package com.timebox.android.ui.assistant

import androidx.lifecycle.compose.currentStateAsState

import com.timebox.android.ui.components.LocalNavigationDockInset
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material3.*
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Add
import androidx.compose.material.icons.outlined.ArrowDownward
import androidx.compose.material.icons.outlined.ArrowUpward
import androidx.compose.material.icons.outlined.Stop
import androidx.compose.material.icons.outlined.AutoAwesome
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.*
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.unit.dp
import com.timebox.android.TimeboxApplication
import com.timebox.android.data.assistantIdentity
import com.timebox.android.ui.LocalAccountPlanner
import com.timebox.android.ui.plannerActivityRepository
import com.timebox.android.ui.theme.TimeboxTheme
import java.time.LocalDate
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.jsonPrimitive

@Composable
fun AssistantScreen(
    controller: AssistantController = LocalAccountPlanner.current?.assistant ?: (LocalContext.current.applicationContext as TimeboxApplication).assistant,
    onOpenTask: (Int) -> Unit = {},
    onOpenDay: (LocalDate) -> Unit = {},
    onOpenTrends: (LocalDate, LocalDate) -> Unit = { _, _ -> },
) {
    val state by controller.state.collectAsState()
    LaunchedEffect(controller) { controller.restoreConversation() }
    val application = LocalContext.current.applicationContext as TimeboxApplication
    val activity = plannerActivityRepository()
    val planner = LocalAccountPlanner.current
    val latestTracking = state.exchanges.lastOrNull()?.trackingResult
    LaunchedEffect(latestTracking) {
        if (latestTracking != null) activity.refresh()
    }
    LaunchedEffect(state.planningChanges.filterValues { it.status == "applied" }.keys) {
        if (state.planningChanges.values.any { it.status == "applied" }) activity.refresh()
    }
    val recovery = controller.taskRecovery
    val recoveryState by (recovery?.state ?: remember { kotlinx.coroutines.flow.MutableStateFlow(TaskRecoveryState()) }).collectAsState()
    val lifecycleOwner = androidx.lifecycle.compose.LocalLifecycleOwner.current
    DisposableEffect(recovery, lifecycleOwner) {
        val observer = androidx.lifecycle.LifecycleEventObserver { _, event ->
            if (event == androidx.lifecycle.Lifecycle.Event.ON_START) recovery?.foreground()
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose { lifecycleOwner.lifecycle.removeObserver(observer) }
    }
    val tracking = rememberProposalTracking(controller, state, onOpenDay)
    val speech = rememberAssistantSpeech(state.ended != null)
    var showTaskResults by rememberSaveable { mutableStateOf(false) }
    var draft by rememberSaveable { mutableStateOf("") }
    var dictated by rememberSaveable { mutableStateOf(false) }
    val list = rememberLazyListState()
    val scope = rememberCoroutineScope()
    val composerFocus = remember { FocusRequester() }
    val colors = TimeboxTheme.colors
    var follow by rememberSaveable { mutableStateOf(true) }
    LaunchedEffect(list) {
        snapshotFlow { list.isScrollInProgress to list.canScrollForward }.collect { (scrolling, more) ->
            if (scrolling) follow = !more
        }
    }
    val slots by controller.slots.collectAsState()
    val displayed = state.exchanges + slots.filterNot { slot -> state.exchanges.any { it.runId == slot.runId } }
    var earlier by remember { mutableStateOf<String?>(null) }
    var waiting by remember { mutableStateOf<Set<String>>(emptySet()) }
    LaunchedEffect(displayed) {
        val first = list.firstVisibleItemIndex
        earlier = displayed.take(first).firstOrNull { it.runId in waiting && it.status == "Complete" }?.runId
            ?: earlier?.takeIf { id -> displayed.any { it.runId == id } }
        waiting = displayed.filter { it.status != "Complete" }.map { it.runId }.toSet()
    }
    val permissions = com.timebox.android.ui.settings.LocalAssistantPermissions.current
    val inbox = LocalInbox.current
    LaunchedEffect(inbox?.exchange, displayed.size, displayed.lastOrNull()?.runId, state.readingPlan) {
        val focus = state.exchanges.indexOfFirst { it.runId == inbox?.exchange }
        if (focus >= 0 && inbox?.exchange != null) {
            follow = false
            list.scrollToItem(focus + if (recoveryState.items.isNotEmpty() || recoveryState.error != null) 1 else 0)
            inbox.exchange = null
            return@LaunchedEffect
        }
        if (state.exchanges.isEmpty()) list.scrollToItem(0)
        else if (follow && list.layoutInfo.totalItemsCount > 0) list.scrollToItem(list.layoutInfo.totalItemsCount - 1)
    }
    // Keep the latest message pinned above the composer when the keyboard resizes the viewport.
    LaunchedEffect(list) {
        snapshotFlow { list.layoutInfo.viewportSize.height }.collect {
            // Viewport changes are published during layout. Schedule the scroll
            // for the next measure instead of forcing reentrant measurement.
            if (follow && state.exchanges.isNotEmpty() && list.layoutInfo.totalItemsCount > 0) list.requestScrollToItem(list.layoutInfo.totalItemsCount - 1)
        }
    }
    val canJump = state.exchanges.isNotEmpty() && list.canScrollForward
    var jumpVisible by remember { mutableStateOf(false) }
    LaunchedEffect(canJump, list.isScrollInProgress, state.exchanges.size) {
        jumpVisible = canJump
        if (canJump && !list.isScrollInProgress) { delay(2500); jumpVisible = false }
    }
    fun reset() { speech.cancel(); showTaskResults = false; controller.newConversation(); draft = ""; dictated = false; follow = true }
    Column(Modifier.fillMaxSize().statusBarsPadding().padding(bottom = LocalNavigationDockInset.current)) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            com.timebox.android.ui.components.ScreenBackButton()
            Column(Modifier.weight(1f)) {
                Text("Conversation", Modifier.semantics { heading() }, style = TimeboxTheme.type.screenTitle, color = colors.on)
            }
            NotificationBell()
            AssistantHistoryButton(controller, enabled = !state.busy && !state.historyLoading) { draft = ""; dictated = false; follow = true }
            OutlinedIconButton(onClick = ::reset, enabled = !state.historyLoading, shape = CircleShape, colors = IconButtonDefaults.outlinedIconButtonColors(containerColor = colors.card), border = BorderStroke(1.dp, colors.hairline)) {
                Icon(Icons.Outlined.Add, contentDescription = "New conversation")
            }
        }
        HorizontalDivider(color = colors.hairline)
        Box(Modifier.weight(1f).fillMaxWidth()) {
        LazyColumn(Modifier.fillMaxSize(), state = list, contentPadding = PaddingValues(20.dp), verticalArrangement = Arrangement.spacedBy(24.dp)) {
            if (recoveryState.items.isNotEmpty() || recoveryState.error != null) item {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    TextButton(onClick = { showTaskResults = !showTaskResults }) {
                        Text(if (showTaskResults) "Hide task results"
                            else if (recoveryState.items.any { !it.record.resolved } || recoveryState.error != null) "Task changes need checking"
                            else "Task results", Modifier.semantics { liveRegion = LiveRegionMode.Polite })
                    }
                    if (showTaskResults) SavedTaskResults(controller, onOpenTask)
                }
            }
            itemsIndexed(displayed, key = { _, exchange -> exchange.runId }) { index, exchange ->
                val visible by remember(exchange.runId) { derivedStateOf { list.layoutInfo.visible(exchange.runId) } }
                val outcome = inbox?.items?.firstOrNull { it.run == exchange.runId && it.complete && it.unread }
                val resumed = androidx.lifecycle.compose.LocalLifecycleOwner.current.lifecycle.currentStateAsState().value ==
                    androidx.lifecycle.Lifecycle.State.RESUMED
                LaunchedEffect(visible, resumed, inbox?.showing, outcome?.version) {
                    if (visible && resumed && inbox?.showing == false && outcome != null) {
                        delay(1000)
                        inbox.read(exchange.runId)
                    }
                }
                Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    Surface(Modifier.padding(start = 36.dp).align(Alignment.End), color = colors.card, shape = RoundedCornerShape(16.dp, 16.dp, 3.dp, 16.dp), border = BorderStroke(1.dp, colors.hairline)) {
                        Text(exchange.question, Modifier.padding(horizontal = 14.dp, vertical = 11.dp).semantics { contentDescription = "You: ${exchange.question}" }, style = TimeboxTheme.type.body)
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(7.dp), verticalAlignment = Alignment.CenterVertically) {
                        Icon(Icons.Outlined.AutoAwesome, null, Modifier.size(16.dp), tint = colors.onVariant)
                        Text("Assistant", style = TimeboxTheme.type.bodySmall, color = colors.onVariant)
                    }
                    if (exchange.savedSteps.isNotEmpty()) {
                        var show by remember { mutableStateOf(false) }
                        TextButton({ show = !show }) { Text(if (show) "Hide steps" else "Steps") }
                        if (show) exchange.savedSteps.forEach { Text(it, style = TimeboxTheme.type.bodySmall) }
                    }
                    if (state.ambientHistory && exchange.status == "Complete") {
                        TextButton({ controller.updateConversation("continue", exchange.runId) }) { Text("Continue in conversation") }
                    }
                    if (exchange.status == "Complete") {
                        key(exchange.runId) {
                            AssistantSteps(exchange.steps, running = false, summary = exchange.steps.summary())
                        }
                    }
                    AssistantExchangeContent(controller, state, exchange, recoveryState, tracking, onOpenTask, onOpenDay, onOpenTrends) { answer ->
                        follow = true
                        val settings = planner?.voiceSettings ?: application.voiceSettings
                        controller.send(answer, expectedServer = settings.assistantIdentity(),
                            screen = AssistantScreenContext(AssistantPage.assistant))
                    }
                    if (exchange.status == "Response in progress") Text(exchange.status, style = TimeboxTheme.type.bodySmall)
                    if (index == state.exchanges.lastIndex && state.busy) Text(
                        exchange.steps.firstOrNull { it.ok == null }?.label ?: when {
                            exchange.answer.isEmpty() && exchange.cards.isEmpty() && exchange.taskCards.isEmpty() -> "Thinking…"
                            else -> "Writing response…"
                        },
                        Modifier.semantics { liveRegion = LiveRegionMode.Polite }, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    if (exchange.status in listOf("Stopped", "Interrupted")) Surface(color = MaterialTheme.colorScheme.surfaceVariant, shape = MaterialTheme.shapes.medium) {
                        Column(Modifier.fillMaxWidth().padding(12.dp)) {
                            Text(exchange.status, style = MaterialTheme.typography.labelLarge)
                            exchange.error?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
                            if (exchange.status == "Interrupted") key(exchange.runId) {
                                AssistantSteps(exchange.steps, running = false)
                            }
                            Text("This attempt won’t be used in later answers.", style = MaterialTheme.typography.bodySmall)
                            if ((!exchange.reviewLater || exchange.canRetryResponse) && index == state.exchanges.lastIndex && !state.busy && !state.historyClosed && !state.historyLoading && state.ended == null) TextButton(onClick = { follow = true; controller.retry() }) { Text("Retry response") }
                        }
                    }

                }
            }
            state.ended?.let { reason -> item { Text(reason, Modifier.semantics { liveRegion = LiveRegionMode.Polite }) } }
            item { Spacer(Modifier.height(1.dp)) }
        }
        androidx.compose.animation.AnimatedVisibility(canJump && jumpVisible, Modifier.align(Alignment.BottomCenter).padding(bottom = 12.dp), enter = fadeIn(), exit = fadeOut(tween(600))) {
            OutlinedIconButton(onClick = { follow = true; scope.launch { list.animateScrollToItem(list.layoutInfo.totalItemsCount - 1) } }, shape = CircleShape,
                colors = IconButtonDefaults.outlinedIconButtonColors(containerColor = colors.card), border = BorderStroke(1.dp, colors.hairline)) {
                Icon(Icons.Outlined.ArrowDownward, contentDescription = "Jump to latest", Modifier.size(18.dp))
            }
        }
        }
        earlier?.let { id ->
            TextButton({ scope.launch {
                val index = displayed.indexOfFirst { it.runId == id }
                if (index >= 0) list.scrollToItem(index)
                earlier = null
            } }) { Text("↑ Earlier response ready") }
        }
        if (state.exchanges.isNotEmpty() && !state.ambientHistory) {
            Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                Text("Ask before making changes", Modifier.weight(1f), style = TimeboxTheme.type.bodySmall)
                com.timebox.android.ui.components.TimeboxSwitch(state.askBefore,
                    { controller.updateConversation(if (it) "ask" else "inherit") }, "Ask before making changes")
            }
        }
        state.historyError?.let { Text(it, Modifier.padding(horizontal = 20.dp), color = MaterialTheme.colorScheme.error) }
        if (state.ended != null) Button(onClick = ::reset, modifier = Modifier.fillMaxWidth().padding(12.dp)) { Text("New conversation") }
        else if (state.historyLoading) Text("Loading conversation…", Modifier.padding(20.dp))
        else if (state.historyClosed || state.historyRestoreFailed) {
            TextButton(onClick = { controller.refreshConversation(resume = state.historyClosed) }, modifier = Modifier.fillMaxWidth()) {
                Text(if (state.historyClosed) "Resume conversation" else "Refresh conversation")
            }
        }
        else if (!state.ambientHistory) AssistantComposer(draft, {
            if (it.length <= 4000) { draft = it; if (it.isBlank()) dictated = false }
        }, { draft = appendAssistantDictation(draft, it); dictated = true }, composerFocus, speech, state.busy,
            when {
                state.pendingQuestion != null -> "Type your answer…"
                state.exchanges.isEmpty() -> "What’s on your mind?"
                else -> "Ask a follow-up…"
            },
            controller::stop, {
                follow = true
                val settings = planner?.voiceSettings ?: application.voiceSettings
                controller.submit(draft, reviewLater = settings.allowInternalTracking || permissions?.automatic == true, expectedServer = settings.assistantIdentity(),
                    screen = AssistantScreenContext(AssistantPage.assistant), voice = dictated)
                draft = ""
                dictated = false
            })
    }
}

@Composable
internal fun AssistantExchangeContent(
    controller: AssistantController, state: AssistantState, exchange: AssistantExchange, recoveryState: TaskRecoveryState,
    tracking: ProposalTracking?, onOpenTask: (Int) -> Unit, onOpenDay: (LocalDate) -> Unit, onOpenTrends: (LocalDate, LocalDate) -> Unit,
    onReply: ((String) -> Unit)? = null,
) {
    val recovery = controller.taskRecovery
    if (exchange.reviewLater && !exchange.canRetryResponse && (exchange.proposal != null || exchange.trackingResult != null || exchange.status == "Interrupted")) {
        val message = exchange.trackingFeedback()
        if (message != null) Text(message, style = TimeboxTheme.type.body)
        val pending = exchange.trackingResult?.get("status")?.jsonPrimitive?.content == "pending"
        if ((message == null || pending) && exchange.status in setOf("Complete", "Interrupted")) {
            TextButton(onClick = { controller.checkTracking(exchange.runId) }) { Text("Check saved result") }
        }
        if (exchange.trackingResult?.get("undo_available")?.jsonPrimitive?.booleanOrNull == true) {
            val scope = rememberCoroutineScope()
            val activity = plannerActivityRepository()
            var busy by remember(exchange.runId) { mutableStateOf(false) }
            var error by remember(exchange.runId) { mutableStateOf<String?>(null) }
            TextButton(enabled = !busy, onClick = {
                busy = true
                scope.launch {
                    controller.undoTracking(exchange).onSuccess { activity.refresh() }
                        .onFailure { error = it.message ?: "Check the saved change before trying again." }
                    busy = false
                }
            }) { Text("Undo") }
            error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
        }
    } else exchange.proposal?.let { proposal ->
        val savedStatus = exchange.historicalTrackingStatus
        if (savedStatus != null) HistoricalTrackingProposal(proposal, savedStatus)
        else if (!controller.ambient || exchange.status == "Complete") tracking?.Card(proposal)
    }
    exchange.planningProposal?.let { proposal ->
        PlanningProposalCard(proposal, state.planningChanges[proposal.id] ?: PlanningProposalState(), exchange.status) {
            controller.planningAction(proposal, it)
        }
    }
    (listOfNotNull(exchange.taskProposal) + state.refreshedTaskProposals.filter { it.runId == exchange.taskProposal?.runId }).forEach { proposal ->
        val saved = recoveryState.items.lastOrNull { it.record.operationId == proposal.operationId }
        val current = state.taskChanges[proposal.operationId] ?: TaskChangeState()
        val localCreation = proposal.creationOnly && saved?.record?.resolved == true && saved.result?.receipt == null && current.status in setOf("pending", "suspended", "replaced", "cancelled")
        val shown = if (saved == null || localCreation) current else current.copy(status = if (!saved.record.resolved) "unknown" else saved.result?.status ?: current.status, result = saved.result ?: current.result)
        if (state.historyClosed || state.historyRunning) HistoricalTaskProposal(proposal, shown, onOpenTask)
        else TaskChangeCard(proposal, shown.copy(busy = shown.busy || recoveryState.busy, status = if (recoveryState.operationId == proposal.operationId) recoveryState.phase ?: shown.status else shown.status), onOpenTask,
            { controller.descriptionReview(proposal) }, { if (saved != null) recovery?.foreground() else controller.checkTask(proposal) },
            { controller.dismissTask(proposal) }, { controller.refreshTask(proposal) },
            onConfirm = if (recovery != null) ({ controller.confirmTask(proposal) }) else null,
            onKeep = if (!state.busy) ({ controller.keepTask(proposal) }) else null,
            confirmationBlocked = if (state.busy && proposal.creationOnly) "Updating your proposal…" else if (!recoveryState.online) "Connect before confirming Task changes. Nothing is queued offline." else null,
            onUndo = if (recovery != null && saved != null && saved.record.resolved && !recoveryState.busy && recoveryState.online && saved.record.kind == "confirm") ({ recovery.undo(saved) }) else null)
    }
    DomainProposalSlot(controller, exchange)
    AssistantReadCards(exchange, onOpenTask, onOpenDay, onOpenTrends)
    if (exchange.answer.isNotEmpty() && !exchange.isDayChange && !(controller.ambient && exchange.hasProposal)) SelectionContainer { AssistantMarkdown(exchange.answer) }
    if (exchange.askUser != null && onReply != null && state.canSendMessage &&
        state.pendingQuestion == exchange) {
        key(exchange.runId) { QuestionControls(exchange.askUser, reply = onReply) }
    }
}

@Composable
private fun AssistantComposer(draft: String, onDraft: (String) -> Unit, onDictation: (String) -> Unit, focus: FocusRequester,
    speech: AssistantSpeech, busy: Boolean, placeholder: String, onStop: () -> Unit, onSend: () -> Unit) {
    val colors = TimeboxTheme.colors
    speech.notice?.let { com.timebox.android.ui.VoiceNotice(it, Modifier.padding(horizontal = 12.dp)) }
    speech.status?.let { message ->
        Text(message, Modifier.padding(horizontal = 20.dp).semantics { liveRegion = LiveRegionMode.Polite },
            style = TimeboxTheme.type.bodySmall, color = colors.onVariant)
    }
    // Starts as a one-line pill; the field grows with the draft while Send stays at the bottom.
    Surface(Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 8.dp), color = colors.field, shape = RoundedCornerShape(24.dp), border = BorderStroke(1.dp, colors.hairline)) {
        Row(Modifier.padding(start = 18.dp, end = 6.dp, top = 6.dp, bottom = 6.dp), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.Bottom) {
            Column(Modifier.weight(1f).heightIn(min = 48.dp), verticalArrangement = Arrangement.Center) {
                BasicTextField(value = draft, onValueChange = onDraft,
                    modifier = Modifier.fillMaxWidth().padding(vertical = 8.dp).focusRequester(focus).semantics { contentDescription = "Message Assistant" },
                    textStyle = TimeboxTheme.type.body.copy(color = colors.on), cursorBrush = SolidColor(colors.on), maxLines = 5,
                    keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.Sentences),
                    decorationBox = { field -> Box { if (draft.isEmpty()) Text(placeholder, style = TimeboxTheme.type.body, color = colors.onVariant, maxLines = 1); field() } })
                if (draft.length >= 3600) Text("${draft.length}/4000", Modifier.padding(bottom = 6.dp), style = TimeboxTheme.type.bodySmall, color = colors.onVariant)
            }
            AssistantMic(speech, enabled = true, onDictation = onDictation)
            if (busy) IconButton(onClick = onStop) {
                Icon(Icons.Outlined.Stop, contentDescription = "Stop", Modifier.size(18.dp))
            }
            FilledIconButton(onClick = { speech.cancel(); onSend() }, enabled = draft.isNotBlank(),
                modifier = Modifier.padding(bottom = 6.dp).size(36.dp), shape = CircleShape,
                colors = IconButtonDefaults.filledIconButtonColors(containerColor = colors.on, contentColor = colors.bg, disabledContainerColor = colors.disabledContainer, disabledContentColor = colors.disabledContent)) {
                Icon(Icons.Outlined.ArrowUpward, contentDescription = "Send", Modifier.size(18.dp))
            }
        }
    }
}

/** Saved task outcomes survive conversation resets and stay in the task Assistant. */
@Composable
private fun SavedTaskResults(controller: AssistantController, onOpenTask: (Int) -> Unit) {
    val recovery = controller.taskRecovery ?: return
    val recoveryState by recovery.state.collectAsState()
    val state by controller.state.collectAsState()
    val scope = rememberCoroutineScope()
    if (recoveryState.items.isEmpty() && recoveryState.error == null) return
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
            Text(if (recoveryState.items.any { !it.record.resolved }) "Task changes need checking" else "Saved task results", Modifier.weight(1f).semantics { heading() })
            com.timebox.android.ui.components.ContextualHelp("Saved task results", "Task results stay here when you start a new conversation.")
        }
        recoveryState.error?.let { Text(it, Modifier.semantics { liveRegion = LiveRegionMode.Polite }) }
        TextButton(onClick = recovery::foreground, enabled = !recoveryState.busy) { Text(if (recoveryState.busy) "Checking…" else "Check result") }
        recoveryState.items.forEach { item ->
            Text("${if (item.record.kind == "undo") "Completion Undo" else "Task changes"} · Submitted ${item.record.submittedAt}", style = TimeboxTheme.type.bodySmall)
            if (!item.record.resolved) Text("Overlapping Task controls are blocked until the saved outcome is reconciled.", Modifier.semantics { liveRegion = LiveRegionMode.Polite })
            var expanded by rememberSaveable(item.record.submissionId) { mutableStateOf(false) }
            var retryReview by remember(item.record.submissionId) { mutableStateOf<TaskChangeProposal?>(null) }
            var reviewError by remember(item.record.submissionId) { mutableStateOf<String?>(null) }
            var dismissalResult by remember(item.record.submissionId) { mutableStateOf<TaskOperationResult?>(null) }
            item.result?.let { result ->
                Text(if (result.receipt == null) taskStatusLabel(result.status, result)
                    else if (item.record.kind == "undo") "Completion undone. Tracking stayed stopped."
                    else if (result.undo?.optionalText("status") == "applied") "Task changes applied; completion subsequently undone."
                    else "Task changes applied.", Modifier.semantics { liveRegion = LiveRegionMode.Polite })
                TextButton(onClick = { expanded = !expanded }) { Text(if (expanded) "Hide saved result" else "View saved result") }
                if (expanded) TaskResultCard(result, onOpenTask, onUndo = if (item.record.resolved && !recoveryState.busy && recoveryState.online && item.record.kind == "confirm") ({ recovery.undo(item) }) else null,
                    proposal = (state.exchanges.mapNotNull { it.taskProposal } + state.refreshedTaskProposals).find { it.id == result.proposalId && it.operationId == result.operationId })
            }
            item.record.parentTaskIds.forEach { id -> TextButton(onClick = { onOpenTask(id) }) { Text("Open Task #$id") } }
            if (item.record.resolved && item.result?.receipt == null && item.record.kind == "confirm") TextButton(onClick = {
                scope.launch { try { retryReview = recovery.reviewRetry(item.record); reviewError = null } catch (_: Exception) { reviewError = "Could not load the review. Try again online." } }
            }, enabled = !recoveryState.busy && recoveryState.online) { Text("Review retry") }
            reviewError?.let { Text(it) }
            dismissalResult?.let { TaskResultCard(it, onOpenTask) }
            retryReview?.let { proposal ->
                TaskChangeCard(proposal, TaskChangeState(proposal.status, proposal.sourceCompleted, busy = recoveryState.busy), onOpenTask,
                    { recovery.descriptionReview(proposal, item.record.serverIdentity) }, recovery::foreground,
                    { scope.launch { try { dismissalResult = recovery.dismissReview(proposal, item.record.serverIdentity); retryReview = null } catch (_: Exception) { reviewError = "Dismissal needs checking. Try again online." } } },
                    { scope.launch { try { retryReview = recovery.refreshReview(proposal, item.record.serverIdentity) } catch (_: Exception) { reviewError = "Could not refresh review. Make a new request." } } },
                    onConfirm = { recovery.confirm(proposal, item.record.serverIdentity); retryReview = null },
                    confirmationBlocked = if (!recoveryState.online) "Connect before confirming Task changes." else null)
            }
            if (!item.record.resolved && item.result?.submission?.optionalText("state") == "not_seen") TextButton(onClick = { recovery.retry(item.record) }, enabled = !recoveryState.busy) { Text("Retry same submission") }
            if (item.record.resolved) TextButton(onClick = { recovery.acknowledge(item.record) }, enabled = !recoveryState.busy) { Text("Dismiss saved result") }
        }
    }
}
