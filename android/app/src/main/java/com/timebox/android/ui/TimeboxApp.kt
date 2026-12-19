package com.timebox.android.ui

import android.provider.Settings
import android.app.KeyguardManager
import android.content.Intent
import androidx.compose.runtime.saveable.rememberSaveable
import com.timebox.android.ui.components.LocalNavigationBlockers
import com.timebox.android.ui.components.LocalNavigationDockInset
import com.timebox.android.ui.components.NavigationDock
import com.timebox.android.ui.components.NavigationShortcutEditor
import com.timebox.android.ui.components.ShortcutChanges
import com.timebox.android.ui.components.navigationShortcutRoutes
import com.timebox.android.ui.components.navigationDestinations
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.isImeVisible
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.SnackbarDuration
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.SnackbarResult
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import kotlinx.coroutines.flow.stateIn
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalAccessibilityManager
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.dismiss
import androidx.compose.ui.semantics.paneTitle
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import com.timebox.android.ui.components.NavigationShelf
import com.timebox.android.ui.components.LocalOpenNavigationShelf
import kotlinx.coroutines.flow.first
import androidx.compose.runtime.produceState
import androidx.navigation.compose.currentBackStackEntryAsState
import androidx.navigation.compose.rememberNavController
import com.timebox.android.TimeboxApplication
import com.timebox.android.data.TimeboxRepository
import com.timebox.android.data.assistantIdentity
import com.timebox.android.quicktracking.QuickTrackingActivity
import com.timebox.android.ui.assistant.AmbientAssistantControl
import com.timebox.android.ui.assistant.AmbientConversation
import com.timebox.android.ui.assistant.AssistantExchange
import com.timebox.android.ui.assistant.AssistantNavigation
import com.timebox.android.ui.assistant.AssistantPage
import com.timebox.android.ui.assistant.AssistantQuickHandoff
import com.timebox.android.ui.assistant.AssistantScreenContext
import com.timebox.android.ui.assistant.AssistantState
import com.timebox.android.ui.assistant.AssistantDockCaptions
import com.timebox.android.ui.assistant.DockCaption
import com.timebox.android.ui.assistant.DomainProposalStatus
import com.timebox.android.ui.assistant.ProposalStatus
import com.timebox.android.ui.assistant.assistantContext
import com.timebox.android.ui.assistant.calendarContext
import com.timebox.android.ui.assistant.canSendMessage
import com.timebox.android.ui.assistant.dockCaption
import com.timebox.android.ui.assistant.rememberAssistantSpeech
import com.timebox.android.ui.assistant.trackingFeedback
import com.timebox.android.ui.assistant.trendStart
import com.timebox.android.ui.assistant.trendsContext
import com.timebox.android.ui.undo.UndoNoticeHost
import com.timebox.android.ui.undo.UndoPhase
import com.timebox.android.ui.battleplan.BattlePlanUiState
import com.timebox.android.ui.battleplan.BattlePlanViewModel
import com.timebox.android.ui.battleplan.RecurringEditorViewModel
import com.timebox.android.ui.battleplan.RecurringViewModel
import com.timebox.android.ui.battleplan.TaskDetailViewModel
import com.timebox.android.ui.chronicle.ChronicleView
import com.timebox.android.ui.chronicle.ChronicleViewModel
import com.timebox.android.ui.chronicle.HabitsViewModel
import com.timebox.android.ui.chronicle.TimeGoalsViewModel
import com.timebox.android.ui.chronicle.TrendSelection
import com.timebox.android.ui.chronicle.trendSelection
import com.timebox.android.ui.components.TransientFeedback
import com.timebox.android.ui.day.DayViewModel
import com.timebox.android.ui.focus.FocusMode
import com.timebox.android.ui.readiness.LocalReadyToPlanRetry
import com.timebox.android.ui.readiness.ReadyToPlanCoordinator
import com.timebox.android.ui.settings.SettingsViewModel
import com.timebox.android.ui.taskcompletion.TaskCompletion
import com.timebox.android.ui.theme.TimeboxTheme
import com.timebox.android.ui.types.TypesViewModel
import java.time.LocalDate
import java.time.ZoneId
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.update
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonPrimitive

private const val AmbientBackDate = "ambientBackDate"
private const val AmbientTrends = "ambientTrends"
private data class AmbientOrigin(val navigationVersion: Int, val date: String?, val server: String)
internal val LocalDayPlanningAssistant = compositionLocalOf<(@Composable () -> Unit)?> { null }

@Composable
@OptIn(ExperimentalLayoutApi::class)
fun TimeboxApp(
    isDark: Boolean,
    onToggleDark: () -> Unit,
    notificationsAllowed: Boolean,
    onRequestNotificationPermission: () -> Unit,
    onOpenNotificationSettings: () -> Unit,
    exactAlarmsAllowed: Boolean = true,
    onRequestExactAlarms: () -> Unit = {},
    repository: TimeboxRepository = rememberRepository(),
    taskCompletion: TaskCompletion = rememberTaskCompletion(),
    readinessCoordinator: ReadyToPlanCoordinator,
    imeVisibleOverride: Boolean? = null,
    onSignOut: (() -> Unit)? = null,
) {
    // Read once before creating the graph; subsequent selections must not change its start.
    val launchRoute by produceState<String?>(null, repository) {
        val saved = repository.lastMainDestination.first()
        value = saved?.takeIf { candidate -> navigationDestinations.any { it.route == candidate } } ?: AppRoutes.DayPattern
    }
    val initialRoute = launchRoute ?: return
    val application = LocalContext.current.applicationContext as TimeboxApplication
    val accountPlanner = LocalAccountPlanner.current
    val activityRepository = plannerActivityRepository()
    val undoLifecycle = plannerUndoLifecycle()
    val factory = remember(repository, taskCompletion, readinessCoordinator, activityRepository, undoLifecycle, accountPlanner) {
        timeboxViewModelFactory(repository, taskCompletion, readinessCoordinator, activityRepository, undoLifecycle, accountPlanner?.storage)
    }
    val navController = rememberNavController()
    val reviewRequests = accountPlanner?.reviewRequested ?: application.reviewRequested
    val reviewRequested by reviewRequests.collectAsState()
    LaunchedEffect(reviewRequested) {
        if (reviewRequested) {
            navController.navigate(AppRoutes.Review) { launchSingleTop = true }
            navController.currentBackStackEntry?.savedStateHandle?.set(AppRoutes.OpenReviewQueue, true)
            reviewRequests.value = false
        }
    }

    val dayViewModel: DayViewModel = viewModel(factory = factory)
    val chronicleViewModel: ChronicleViewModel = viewModel(factory = factory)
    val typesViewModel: TypesViewModel = viewModel(factory = factory)
    val settingsViewModel: SettingsViewModel = viewModel(factory = factory)
    val battlePlanViewModel: BattlePlanViewModel = viewModel(factory = factory)
    val taskDetailViewModel: TaskDetailViewModel = viewModel(factory = factory)
    val recurringViewModel: RecurringViewModel = viewModel(factory = factory)
    val recurringEditorViewModel: RecurringEditorViewModel = viewModel(factory = factory)
    val weekModels = remember(repository) {
        viewModelFactory { initializer { HabitsViewModel(repository) }; initializer { TimeGoalsViewModel(repository) } }
    }
    val habitsViewModel: HabitsViewModel = viewModel(factory = weekModels)
    val goalsViewModel: TimeGoalsViewModel = viewModel(factory = weekModels)
    val habitsState by habitsViewModel.state.collectAsState()
    val goalsState by goalsViewModel.state.collectAsState()
    val dayState by dayViewModel.state.collectAsState()
    val focusController = plannerFocusController()
    val focusState by focusController.state.collectAsState()
    val currentActivity by activityRepository.state.collectAsState()
    val focused = focusState.active && currentActivity.snapshot?.current != null && !dayState.focusPlanningBlocked
    val checkIns = if (accountPlanner == null) application.checkIns else null
    val requestedCheckIn = checkIns?.openQuestion?.collectAsState()?.value
    LaunchedEffect(requestedCheckIn) {
        if (requestedCheckIn != null && !focused) {
            val zone = ZoneId.of(activityRepository.state.value.snapshot?.reportingTimezone ?: "UTC")
            navController.navigate(AppRoutes.day(activityRepository.now().atZone(zone).toLocalDate())) { launchSingleTop = true }
        }
    }
    LaunchedEffect(currentActivity, dayState.focusPlanningBlocked) {
        if (accountPlanner == null) {
            application.recoverLegacyWorkMode(dayViewModel.state.value.focusPlanningBlocked)
        }
        focusController.reconcile(activityRepository, dayViewModel.state.value.focusPlanningBlocked)
    }

    val chronicleState by chronicleViewModel.state.collectAsState()
    val typesState by typesViewModel.state.collectAsState()
    val settingsState by settingsViewModel.state.collectAsState()
    val board = battlePlanViewModel.state.collectAsState()
    val boardMessage by remember(board) { derivedStateOf { board.value.message } }
    val createdNotice by remember(board) { derivedStateOf { board.value.createdTaskNotice } }
    val restoredTaskId by remember(board) { derivedStateOf { board.value.restoredTrashTaskId } }
    val taskDetailState = taskDetailViewModel.state.collectAsState()
    val taskMessage by remember(taskDetailState) { derivedStateOf { taskDetailState.value.message } }
    val taskUndoTarget by remember(taskDetailState) { derivedStateOf { taskDetailState.value.trashUndoTarget } }
    val taskCompletionNotice by taskCompletion.notice.collectAsState()
    val undoNotice by undoLifecycle.notice.collectAsState()
    val recurringState by recurringViewModel.state.collectAsState()
    val recurringEditorState by recurringEditorViewModel.state.collectAsState()
    val backStackEntry by navController.currentBackStackEntryAsState()
    val route = backStackEntry?.destination?.route ?: initialRoute
    LaunchedEffect(route) {
        if (navigationDestinations.any { it.route == route }) repository.setLastMainDestination(route)
    }
    val startDestination = remember(initialRoute) {
        if (initialRoute == AppRoutes.DayPattern) AppRoutes.day(dayState.date) else initialRoute
    }
    val lifecycleOwner = LocalLifecycleOwner.current
    var appResumed by remember(lifecycleOwner) {
        mutableStateOf(lifecycleOwner.lifecycle.currentState.isAtLeast(Lifecycle.State.RESUMED))
    }
    DisposableEffect(lifecycleOwner) {
        val observer = LifecycleEventObserver { _, _ ->
            appResumed = lifecycleOwner.lifecycle.currentState.isAtLeast(Lifecycle.State.RESUMED)
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose { lifecycleOwner.lifecycle.removeObserver(observer) }
    }
    val battlePlanSync = accountPlanner?.battlePlanSync
    LaunchedEffect(battlePlanSync, lifecycleOwner) {
        battlePlanSync?.foreground(snapshotFlow { appResumed }.stateIn(this))
    }
    val voiceRequests = accountPlanner?.assistantVoiceRequests ?: application.assistantVoiceRequests
    val voiceRequest = voiceRequests.collectAsState().value.firstOrNull()
    val assistant = accountPlanner?.assistant ?: application.assistant
    val assistantState by assistant.state.collectAsState()
    val ambient = accountPlanner?.ambientAssistant ?: application.ambientAssistant
    val ambientState by ambient.state.collectAsState()
    val routeDateArgument = backStackEntry?.arguments?.getString(AppRoutes.DateArg)
    val routeDate = routeDateArgument?.let {
        runCatching { LocalDate.parse(it) }.getOrNull()
    }
    val routeTaskId = backStackEntry?.arguments?.getInt(AppRoutes.TaskIdArg)
    val routeBlockId = backStackEntry?.arguments?.getInt(AppRoutes.BlockIdArg)?.takeIf { it >= 0 }
    val routeTemplateId = backStackEntry?.arguments?.getInt(AppRoutes.TemplateIdArg)
    val context = LocalContext.current
    fun displayedDate(route: String?) = when (route) {
        AppRoutes.DayPattern -> dayViewModel.state.value.date
        AppRoutes.Habits -> habitsViewModel.state.value.week?.weekStart
        AppRoutes.TimeGoals -> goalsViewModel.state.value.goals?.weekStart
        AppRoutes.Chronicle -> chronicleViewModel.state.value.monthStart
        else -> null
    }
    fun saveAssistantPosition() {
        val entry = navController.currentBackStackEntry ?: return
        displayedDate(entry.destination.route)?.let { entry.savedStateHandle[AmbientBackDate] = it.toString() }
        if (entry.destination.route == AppRoutes.Trends) {
            entry.savedStateHandle[AmbientTrends] = chronicleViewModel.state.value.trendSelection
        }
    }
    var agentTransition by remember { mutableStateOf<AgentTransition?>(null) }
    fun navigateFromAssistant(target: String, automatic: Boolean, singleTop: Boolean = false) {
        val from = navController.currentBackStackEntry?.id
        navController.navigate(target) { launchSingleTop = singleTop }
        val to = navController.currentBackStackEntry?.id
        agentTransition = agentTransitionFor(automatic, from, to)
    }
    fun openAssistantPage(destination: AssistantNavigation, automatic: Boolean = false) {
        val page = destination.page
        if (page == AssistantPage.quick) {
            context.startActivity(Intent(context, QuickTrackingActivity::class.java).putExtra("source", "app"))
            return
        }
        val date = destination.anchorDate
        if (navController.currentDestination?.route == page.route && (date == null || date == displayedDate(page.route))) return
        saveAssistantPosition()
        val target = if (page == AssistantPage.day) AppRoutes.day(date ?: dayViewModel.state.value.date) else page.route
        navigateFromAssistant(target, automatic)
        if (date != null) navController.currentBackStackEntry?.savedStateHandle?.set(AmbientBackDate, date.toString())
    }
    LaunchedEffect(assistant, appResumed, backStackEntry != null) {
        if (!appResumed || backStackEntry == null) return@LaunchedEffect
        assistant.navigation.collect { destination ->
            if (focusController.state.value.active) focusController.exit()
            val target = if (destination.page == AssistantPage.day && destination.date == null)
                destination.copy(date = dayViewModel.state.value.today) else destination
            openAssistantPage(target, automatic = true)
        }
    }
    val snackbarHostState = remember { SnackbarHostState() }
    val openedDayEntryIds = remember { mutableSetOf<String>() }
    val openedBattlePlanEntryIds = remember { mutableSetOf<String>() }
    val openedSettingsEntryIds = remember { mutableSetOf<String>() }

    LaunchedEffect(route, routeDate, routeTaskId, routeTemplateId, routeBlockId, backStackEntry?.id) {
        val assistantDate = backStackEntry?.savedStateHandle?.remove<String>(AmbientBackDate)?.let(LocalDate::parse)
        when (route) {
            AppRoutes.DayPattern -> {
                val entryId = backStackEntry?.id ?: return@LaunchedEffect
                // A Day entry's argument seeds selection once. Returning from another tab
                // must retain any newer date selected inside the mounted screen.
                val firstOpen = openedDayEntryIds.add(entryId)
                if (assistantDate != null) {
                    if (dayViewModel.state.value.date == assistantDate) dayViewModel.load(assistantDate)
                    else dayViewModel.goToDate(assistantDate)
                } else if (firstOpen && routeDateArgument == AppRoutes.TodayArg) dayViewModel.openToday()
                else {
                    if (firstOpen) {
                        routeDate?.let(dayViewModel::goToDate)
                        if (routeBlockId != null) dayViewModel.noteBlockLanding()
                    }
                    dayViewModel.start()
                }
                // Navigation can reuse the admitted snapshot. Explicit refreshes
                // after a type mutation still read the complete hierarchy.
                if (battlePlanSync?.view?.value?.tasks == null) dayViewModel.refreshTaskTypes()
                dayViewModel.refreshReadyToPlan()
            }
            AppRoutes.Chronicle, AppRoutes.Trends, AppRoutes.Habits, AppRoutes.TimeGoals -> {
                if (route == AppRoutes.Habits && assistantDate != null) habitsViewModel.load(assistantDate)
                if (route == AppRoutes.TimeGoals && assistantDate != null) goalsViewModel.load(assistantDate)
                dayState.day?.today?.let(chronicleViewModel::setToday)
                val selection = backStackEntry?.savedStateHandle?.remove<TrendSelection>(AmbientTrends)
                    ?: assistantDate?.takeIf { route == AppRoutes.Trends }?.let { TrendSelection("day", it, null, null) }
                chronicleViewModel.selectView(when (route) {
                    AppRoutes.Trends -> ChronicleView.Trends
                    AppRoutes.Habits -> ChronicleView.Habits
                    AppRoutes.TimeGoals -> ChronicleView.TimeGoals
                    else -> ChronicleView.Calendar
                }, selection)
                if (route == AppRoutes.Chronicle) chronicleViewModel.open(assistantDate)
            }
            AppRoutes.Types -> typesViewModel.load()
            AppRoutes.Settings -> {
                val entryId = backStackEntry?.id ?: return@LaunchedEffect
                if (openedSettingsEntryIds.add(entryId)) settingsViewModel.load(dayState.day?.timezone)
            }
            AppRoutes.BattlePlan -> {
                val entryId = backStackEntry?.id ?: return@LaunchedEffect
                if (openedBattlePlanEntryIds.add(entryId)) battlePlanViewModel.load()
            }
            AppRoutes.TaskDetailPattern -> routeTaskId?.let { taskId ->
                val detail = taskDetailViewModel.state.value
                if (battlePlanSync == null || detail.taskId != taskId || detail.error != null) {
                    taskDetailViewModel.load(taskId)
                }
            }
            AppRoutes.Recurring -> recurringViewModel.load(showSpinner = recurringState.templates.isEmpty())
            AppRoutes.RecurringNew -> recurringEditorViewModel.open(
                null, newHabit = navController.previousBackStackEntry?.destination?.route == AppRoutes.Habits,
            )
            AppRoutes.RecurringDetailPattern -> routeTemplateId?.let { recurringViewModel.openDetail(it); recurringEditorViewModel.open(it) }
            AppRoutes.RecurringEditPattern -> recurringEditorViewModel.open(routeTemplateId)
        }
    }
    LaunchedEffect(dayState.message) {
        dayState.message?.let { snackbarHostState.showSnackbar(it); dayViewModel.consumeMessage() }
    }
    LaunchedEffect(route, routeDate, routeBlockId, dayState.day) {
        if (
            route == AppRoutes.DayPattern &&
            routeBlockId != null &&
            dayState.day?.date == routeDate &&
            dayState.selectedBlockId != routeBlockId
        ) {
            dayViewModel.selectBlock(routeBlockId)
        }
    }
    LaunchedEffect(typesState.message) {
        typesState.message?.let { snackbarHostState.showSnackbar(it); typesViewModel.consumeMessage() }
    }
    LaunchedEffect(typesState.mergeRevision) {
        if (typesState.mergeRevision > 0) {
            battlePlanViewModel.load(showSpinner = false)
            dayViewModel.load(showSpinner = false)
            dayViewModel.refreshTaskTypes()
        }
    }
    LaunchedEffect(settingsState.message) {
        settingsState.message?.let { snackbarHostState.showSnackbar(it); settingsViewModel.consumeMessage() }
    }
    LaunchedEffect(boardMessage) {
        boardMessage?.let { snackbarHostState.showSnackbar(it); battlePlanViewModel.consumeMessage() }
    }
    LaunchedEffect(createdNotice?.taskId) {
        createdNotice?.let { notice ->
            val result = snackbarHostState.showSnackbar(
                message = notice.message,
                actionLabel = "Open",
                duration = SnackbarDuration.Short,
            )
            battlePlanViewModel.consumeCreatedTaskNotice()
            if (result == SnackbarResult.ActionPerformed) navController.navigate(AppRoutes.taskDetail(notice.taskId))
        }
    }
    LaunchedEffect(taskMessage) {
        taskMessage?.let { snackbarHostState.showSnackbar(it); taskDetailViewModel.consumeMessage() }
    }
    LaunchedEffect(taskUndoTarget) {
        taskUndoTarget?.let { target ->
            taskDetailViewModel.consumeTrashUndoTarget()
            battlePlanViewModel.offerUndo(target.taskId, target.title, target.operation)
            battlePlanViewModel.applyRemovedTask(target.taskId)
            if (target.leaveTaskDetail && route == AppRoutes.TaskDetailPattern) navController.popBackStack()
        }
    }
    LaunchedEffect(restoredTaskId) {
        restoredTaskId?.let {
            battlePlanViewModel.consumeRestoredTrashTask()
            battlePlanViewModel.load(showSpinner = false)
            if (route == AppRoutes.TaskDetailPattern) routeTaskId?.let(taskDetailViewModel::load)
        }
    }
    fun refreshVisibleReport() {
        when (navController.currentDestination?.route) {
            AppRoutes.Chronicle -> chronicleViewModel.load()
            AppRoutes.Trends -> chronicleViewModel.loadTrends()
            AppRoutes.TimeGoals -> goalsViewModel.refresh()
            AppRoutes.Habits -> habitsViewModel.refresh()
            AppRoutes.Recurring -> recurringViewModel.load(showSpinner = false)
            AppRoutes.Types -> typesViewModel.load()
        }
    }
    LaunchedEffect(repository) {
        repository.assistantTasksChanged.collect { ids ->
            if (dayViewModel.state.value.hasLoadedDay) dayViewModel.refreshAfterTaskCompletion()
            if (openedBattlePlanEntryIds.isNotEmpty()) battlePlanViewModel.refreshAfterTaskCompletion()
            ids.forEach { taskDetailViewModel.refreshAfterTaskCompletion(it) }
            refreshVisibleReport()
        }
    }
    LaunchedEffect(taskCompletionNotice?.id) {
        taskCompletionNotice?.let { notice ->
            if (notice.canUndo) {
                val context = if (focused) "focus" else if (isBattlePlanRoute(route)) "battle-plan" else "day:${routeDate ?: dayState.date}"
                val title = notice.taskTitle ?: "Task"
                undoLifecycle.offer(context, title, "$title completed", notice.message, targetId = notice.taskId, undo = {
                    taskCompletion.undo(notice.id).onSuccess { task ->
                        dayViewModel.refreshAfterTaskCompletion()
                        battlePlanViewModel.refreshAfterTaskCompletion()
                        taskDetailViewModel.refreshAfterTaskCompletion(task.id)
                    }.map { Unit }
                }, release = { taskCompletion.dismiss(notice.id) })
            } else {
                if (notice.taskId != null && undoLifecycle.notice.value?.targetId == notice.taskId) undoLifecycle.dismiss()
                snackbarHostState.showSnackbar(notice.message, duration = taskCompletionSnackbarDuration())
                taskCompletion.dismiss(notice.id)
            }
        }
    }
    LaunchedEffect(undoLifecycle) {
        undoLifecycle.lateErrors.collect { snackbarHostState.showSnackbar(it) }
    }

    LaunchedEffect(recurringState.message) {
        recurringState.message?.let { snackbarHostState.showSnackbar(it); recurringViewModel.consumeMessage() }
    }
    LaunchedEffect(recurringEditorState.message) {
        recurringEditorState.message?.let { snackbarHostState.showSnackbar(it); recurringEditorViewModel.consumeMessage() }
    }
    LaunchedEffect(recurringEditorState.savedTemplateId) {
        recurringEditorState.savedTemplateId?.let { templateId ->
            val created = route == AppRoutes.RecurringNew
            recurringEditorViewModel.consumeSaved()
            recurringViewModel.load(showSpinner = false)
            if (created && navController.previousBackStackEntry?.destination?.route == AppRoutes.Habits) {
                habitsViewModel.thisWeek()
                navController.popBackStack()
            } else if (created) {
                navController.popBackStack(AppRoutes.Recurring, inclusive = false)
            } else if (route == AppRoutes.RecurringDetailPattern) {
                recurringViewModel.openDetail(templateId)
            } else {
                navController.navigate(AppRoutes.recurringDetail(templateId)) {
                    popUpTo(AppRoutes.RecurringEditPattern) { inclusive = true }
                }
            }
        }
    }

    val navigationBlockers = remember { mutableStateOf(0) }
    var shelfOpen by remember { mutableStateOf(false) }
    var shortcutEditorOpen by rememberSaveable { mutableStateOf(false) }
    val shortcutScope = rememberCoroutineScope()
    val shortcutChanges = remember(repository) {
        ShortcutChanges(shortcutScope, repository::setNavigationShortcuts) {
            android.widget.Toast.makeText(context, "Couldn't update shortcuts. Try again.", android.widget.Toast.LENGTH_SHORT).show()
        }
    }
    val savedShortcuts by remember(repository) { repository.navigationShortcuts.map(::navigationShortcutRoutes) }.collectAsState(initial = null)
    val shortcuts = shortcutChanges.pending ?: savedShortcuts
    var navigationHeight by remember { mutableStateOf(0.dp) }
    val density = LocalDensity.current
    var shortcutSlide by remember { mutableStateOf<ShortcutSlide?>(null) }
    LaunchedEffect(route) {
        if (shortcutSlide?.to != route) shortcutSlide = null
    }
    fun selectDestination(target: String, fromShortcut: Boolean = false) {
        shelfOpen = false
        shortcutSlide = if (fromShortcut) shortcutSlide(shortcuts.orEmpty(), route, target) else null
        if (target == route) return
        // Discard contextual drill-ins before saving a directory destination. Otherwise
        // restoring its stack would reopen a different destination above it.
        while (navController.previousBackStackEntry != null &&
            navController.currentBackStackEntry?.savedStateHandle?.get<Boolean>("directoryRoot") != true) {
            if (!navController.popBackStack()) break
        }
        val destination = if (target == AppRoutes.DayPattern) AppRoutes.day(dayState.date) else target
        navController.navigate(destination) {
            popUpTo(navController.graph.id) { saveState = true }
            launchSingleTop = true
            restoreState = true
        }
        navController.currentBackStackEntry?.savedStateHandle?.set("directoryRoot", true)
    }
    val colors = TimeboxTheme.colors
    val isImeVisible = imeVisibleOverride ?: WindowInsets.isImeVisible
    val accessibilityManager = LocalAccessibilityManager.current
    val recommendedUndoTimeoutMillis = accessibilityManager?.calculateRecommendedTimeoutMillis(
        originalTimeoutMillis = 3_000L,
        containsIcons = false,
        containsText = true,
        containsControls = true,
    ) ?: 3_000L
    val trackingScope = rememberCoroutineScope()
    val reducedMotion = Settings.Global.getFloat(
        context.contentResolver,
        Settings.Global.ANIMATOR_DURATION_SCALE,
        1f,
    ) == 0f
    val withinBattlePlan = isBattlePlanRoute(route)
    val undoContext = when {
        focused -> "focus"
        withinBattlePlan -> "battle-plan"
        route == AppRoutes.DayPattern -> "day:${routeDate ?: dayState.date}"
        // Tracking Proposals are confirmed here; their Undo appears in the same notice.
        route == AppRoutes.Assistant -> "assistant"
        else -> null
    }
    LaunchedEffect(undoContext, appResumed, recommendedUndoTimeoutMillis) {
        undoLifecycle.setExposure(undoContext, appResumed, recommendedUndoTimeoutMillis)
    }
    LaunchedEffect(activityRepository, undoContext) {
        activityRepository.switchUndoOffers.collect { offer ->
            undoContext?.let { context ->
                val started = offer.kind == com.timebox.android.data.remote.ActivityKind.Start
                undoLifecycle.offer(context, if (offer.planChange) "plan change" else if (started) "activity start" else "activity switch",
                    if (offer.planChange) "Planned ${offer.name}" else if (started) "Started ${offer.name}" else "Switched to ${offer.name}", undo = {
                    activityRepository.undoSwitch(offer.operationId).also { result ->
                        if (result.isSuccess) launch { activityRepository.refresh() }
                    }
                })
            }
        }
    }

    val screenModels = remember(
        dayViewModel, chronicleViewModel, typesViewModel, settingsViewModel,
        battlePlanViewModel, taskDetailViewModel, recurringViewModel, recurringEditorViewModel,
        habitsViewModel, goalsViewModel,
    ) {
        TimeboxScreenModels(
            dayViewModel, chronicleViewModel, typesViewModel, settingsViewModel,
            battlePlanViewModel, taskDetailViewModel, recurringViewModel, recurringEditorViewModel,
            habitsViewModel, goalsViewModel,
        )
    }
    val navigationOptions = rememberUpdatedState(TimeboxNavigationOptions(
        isDark, onToggleDark, notificationsAllowed, onRequestNotificationPermission,
        onOpenNotificationSettings, exactAlarmsAllowed, onRequestExactAlarms, reducedMotion, shortcutSlide, onSignOut,
        agentTransition = agentTransition,
    ))
    val navigation = remember(
        screenModels, navController, snackbarHostState, trackingScope,
        activityRepository, focusController, navigationOptions, undoLifecycle,
    ) {
        TimeboxNavigationDependencies(
            models = screenModels,
            navController = navController,
            snackbarHostState = snackbarHostState,
            trackingScope = trackingScope,
            activityRepository = activityRepository,
            onEnterFocus = {
                trackingScope.launch {
                    focusController.enter(activityRepository) { dayViewModel.state.value.focusPlanningBlocked }
                }
            },
            options = navigationOptions,
            undoLifecycle = undoLifecycle,
        )
    }

    val speech = rememberAssistantSpeech(assistantState.busy || ambientState.busy)
    val page = AssistantPage.entries.firstOrNull { it.route == route }
    val preferences = rememberPlannerPreferences()
    val textMode by key(preferences) { preferences.ambientTextMode.collectAsState(initial = null) }
    val collapsedHabitGroups by preferences.collapsedHabitGroups.collectAsState(initial = emptySet())
    val habitWeek = habitsState.week
    val habitDate = habitWeek?.let { (it.today.takeIf { today -> today >= it.weekStart && today < it.weekStart.plusDays(7) } ?: it.weekStart).toString() }
    fun captureScreen(page: AssistantPage): AssistantScreenContext {
        return when (page) {
            AssistantPage.day -> dayState.assistantContext()
            AssistantPage.habits -> AssistantScreenContext(page, habitDate,
                habits = habitWeek?.habits.orEmpty().flatMap { habit ->
                    buildList {
                        if (habit.tracked) add(AssistantScreenContext.Row(habit.templateId, habit.title))
                        if (habit.templateId !in collapsedHabitGroups) habit.items.forEach { item ->
                            add(AssistantScreenContext.Row("${habit.templateId}:${item.itemId}", item.title))
                        }
                    }
                }).bounded()
            AssistantPage.battle_plan -> board.value.assistantContext()
            AssistantPage.chronicle -> chronicleState.calendarContext()
            AssistantPage.trends -> chronicleState.trendsContext()
            AssistantPage.goals -> goalsState.assistantContext()
            AssistantPage.recurring -> recurringState.assistantContext()
            AssistantPage.task_types -> typesState.assistantContext()
            AssistantPage.settings, AssistantPage.change_history, AssistantPage.assistant, AssistantPage.quick -> AssistantScreenContext(page)
        }
    }
    val latestAmbient = ambientState.exchanges?.lastOrNull()
    var dismissedVoiceRun by rememberSaveable { mutableStateOf<String?>(null) }
    var ambientPanelOpen by rememberSaveable { mutableStateOf(false) }
    var focusAmbientComposer by rememberSaveable { mutableStateOf(false) }
    var appliedAmbientNavigation by rememberSaveable { mutableStateOf<String?>(null) }
    var restoredAmbientHandoff by rememberSaveable { mutableStateOf<String?>(null) }
    var failedAmbientHandoff by rememberSaveable { mutableStateOf<String?>(null) }
    var navigationVersion by remember { mutableStateOf(0) }
    DisposableEffect(navController) {
        val listener = androidx.navigation.NavController.OnDestinationChangedListener { _, _, _ -> navigationVersion++ }
        navController.addOnDestinationChangedListener(listener)
        onDispose { navController.removeOnDestinationChangedListener(listener) }
    }
    var ambientOrigin by remember { mutableStateOf<AmbientOrigin?>(null) }
    var ambientOriginRun by rememberSaveable { mutableStateOf<String?>(null) }
    val ambientDate = when (page) {
        AssistantPage.day -> dayState.date.toString()
        AssistantPage.habits -> habitDate
        AssistantPage.goals -> goalsState.goals?.weekStart?.toString()
        AssistantPage.chronicle -> chronicleState.monthStart.toString()
        AssistantPage.trends -> chronicleState.trendStart
        else -> null
    }
    val selection = when (page) {
        AssistantPage.trends -> chronicleState.trendSelection
        AssistantPage.habits -> collapsedHabitGroups
        AssistantPage.day -> dayState.accessibilityPlanningTaskId
        AssistantPage.recurring -> recurringState.selectedStatus
        AssistantPage.task_types -> typesState.input
        AssistantPage.battle_plan -> remember(board) {
            derivedStateOf {
                with(board.value) {
                    listOf(collection, selectedScope, selectedStatus, sort, urgencyFilter, importanceFilter,
                        taskTypeFilter, hideCompleted)
                }
            }
        }.value
        else -> null
    }
    LaunchedEffect(ambientDate, selection, appResumed) { navigationVersion++ }
    fun origin(date: String? = ambientDate, server: String = (accountPlanner?.voiceSettings ?: application.voiceSettings).assistantIdentity()) =
        AmbientOrigin(navigationVersion, date, server)
    fun sendAmbient(text: String, screen: AssistantScreenContext, voice: Boolean, origin: AmbientOrigin,
                    quick: AssistantQuickHandoff? = null): String? {
        val settings = (accountPlanner?.voiceSettings ?: application.voiceSettings)
        val run = ambient.send(text.take(4000), reviewLater = settings.allowAmbientTracking,
            expectedServer = origin.server, screen = screen, voice = voice, quick = quick) ?: return null
        ambientOrigin = origin
        ambientOriginRun = run
        dismissedVoiceRun = null
        return run
    }
    LaunchedEffect(voiceRequest, appResumed, ambientState.canSendMessage, backStackEntry?.id) {
        if (voiceRequest == null || !appResumed || !ambientState.canSendMessage || backStackEntry == null ||
            context.getSystemService(KeyguardManager::class.java).isDeviceLocked) return@LaunchedEffect
        if (focused && voiceRequest.directInternal) focusController.exit()
        val timezone = ZoneId.of(currentActivity.snapshot?.reportingTimezone ?: "UTC")
        val date = activityRepository.now().atZone(timezone).toLocalDate()
        sendAmbient(voiceRequest.text, AssistantScreenContext(AssistantPage.quick, date.toString()), true,
            origin(server = voiceRequest.endpoint),
            AssistantQuickHandoff(voiceRequest.handoffRunId, voiceRequest.directInternal, voiceRequest.quickRequestId))
        voiceRequests.update { if (it.firstOrNull() == voiceRequest) it.drop(1) else it }
    }
    val trackingResult = latestAmbient?.trackingResult
    val trackingStatus = trackingResult?.get("status")?.jsonPrimitive?.contentOrNull
    LaunchedEffect(latestAmbient?.runId, trackingStatus) {
        if (latestAmbient?.isDayChange != true && (trackingStatus == "recorded" || trackingStatus == "undone")) {
            activityRepository.refresh()
            refreshVisibleReport()
        }
    }
    var ambientNoticeId by remember { mutableStateOf<Long?>(null) }
    var offeredAmbientUndo by rememberSaveable { mutableStateOf<String?>(null) }
    LaunchedEffect(latestAmbient?.runId, trackingResult, undoContext, appResumed) {
        val exchange = latestAmbient ?: return@LaunchedEffect
        if (!appResumed || route != AppRoutes.DayPattern || undoContext == null ||
            exchange.runId != ambientOriginRun || exchange.runId == offeredAmbientUndo ||
            trackingResult?.get("undo_available")?.jsonPrimitive?.booleanOrNull != true) return@LaunchedEffect
        val message = exchange.trackingFeedback() ?: "Activity updated"
        val label = if (exchange.isDayChange) "Day change" else "activity change"
        val notice = undoLifecycle.offer(undoContext, label, message, undo = {
            ambient.undoTracking(exchange).onSuccess {
                activityRepository.refresh()
                dayViewModel.load(showSpinner = false)
            }
        })
        if (notice >= 0) {
            offeredAmbientUndo = exchange.runId
            ambientNoticeId = notice
        }
    }
    LaunchedEffect(ambient, assistant) {
        for (controller in listOf(ambient, assistant)) {
            launch {
                var previous = controller.domainProposals.states.value
                controller.domainProposals.states.collect { states ->
                    val applied = states.filter { (id, state) ->
                        state.status == DomainProposalStatus.Applied && id in previous && previous[id]?.status != DomainProposalStatus.Applied
                    }
                    previous = states
                    if (applied.isEmpty()) return@collect
                    controller.state.value.exchanges.mapNotNull { it.domainProposal }.filter { it.id in applied }.forEach { proposal ->
                        when (proposal.kind) {
                            "habit_ticks" -> habitsViewModel.refresh()
                            "time_goal" -> goalsViewModel.refresh()
                            "setting" -> {
                                settingsViewModel.load(null)
                                if (!proposal.appliesOnDevice) {
                                    activityRepository.refresh()
                                    if (dayViewModel.state.value.hasLoadedDay) dayViewModel.load(showSpinner = false)
                                    refreshVisibleReport()
                                }
                            }
                        }
                    }
                }
            }
            launch {
                var previous = controller.state.value
                controller.state.collect { state ->
                    val planningApplied = state.planningAppliedSince(previous) || state.dayChangedSince(previous)
                    val trackingApplied = state.proposals !== previous.proposals && state.proposals.any { (id, proposal) ->
                        proposal.status == ProposalStatus.Applied && previous.proposals[id]?.status == ProposalStatus.Pending
                    }
                    previous = state
                    if (planningApplied) {
                        if (dayViewModel.state.value.hasLoadedDay) {
                            dayViewModel.load(showSpinner = false)
                            dayViewModel.refreshTaskTypes()
                            dayViewModel.refreshReadyToPlan()
                        }
                        if (openedBattlePlanEntryIds.isNotEmpty()) battlePlanViewModel.load(showSpinner = false)
                        activityRepository.refresh()
                    }
                    if (planningApplied || trackingApplied) refreshVisibleReport()
                }
            }
        }
    }
    val voiceFeedbackTimeout = accessibilityManager?.calculateRecommendedTimeoutMillis(7_000L,
        containsText = true, containsControls = true) ?: 7_000L

    CompositionLocalProvider(LocalReadyToPlanRetry provides readinessCoordinator::retry, LocalNavigationBlockers provides navigationBlockers) {
    Box(modifier = Modifier.fillMaxSize().background(colors.bg)) {
        val editing = navigationBlockers.value > 0 || remember(board, route) { derivedStateOf { battlePlanEditing(route, board.value) } }.value ||
            (route == AppRoutes.Types && (typesState.renaming != null || typesState.pendingCascade != null)) ||
            (route == AppRoutes.Recurring && recurringState.pendingDelete != null) ||
            (route == AppRoutes.DayPattern && (dayState.sheetOpen || dayState.isPlanningMode))
        val canLeavePage = !editing && !isImeVisible && !focused && !shelfOpen && !shortcutEditorOpen
        val editingSettings = route == AppRoutes.Settings && (settingsState.connectionDirty || settingsState.connectionBusy ||
            settingsState.saving || (settingsState.timezone != null && settingsState.reportingZoneInput != settingsState.timezone))
        val mayAutoNavigate = appResumed && canLeavePage && !editingSettings && latestAmbient?.runId == ambientOriginRun &&
            ambientOrigin?.let { it == origin() } == true
        val latestMayAutoNavigate by rememberUpdatedState(mayAutoNavigate)
        fun openAmbientDestination(exchange: AssistantExchange, destination: AssistantNavigation, automatic: Boolean = false) {
            if (exchange.expectedServer != (accountPlanner?.voiceSettings ?: application.voiceSettings).assistantIdentity()) return
            ambientPanelOpen = false
            openAssistantPage(destination, automatic)
            appliedAmbientNavigation = exchange.runId
        }
        fun openInternalHandoff(exchange: AssistantExchange, automatic: Boolean) {
            val id = exchange.internalConversationId ?: return
            if (exchange.expectedServer != (accountPlanner?.voiceSettings ?: application.voiceSettings).assistantIdentity()) return
            val startingEntry = navController.currentBackStackEntry?.id
            fun showInternal() {
                if (navController.currentBackStackEntry?.id != startingEntry || (automatic && !latestMayAutoNavigate)) return
                saveAssistantPosition()
                ambientPanelOpen = false
                dismissedVoiceRun = exchange.runId
                navigateFromAssistant(AppRoutes.Assistant, automatic, singleTop = true)
            }
            if (restoredAmbientHandoff == id && automatic) return
            assistant.restoreHandoff(id, exchange.expectedServer, resume = !automatic,
                canSelect = { !automatic || (latestMayAutoNavigate && navController.currentDestination?.route != AppRoutes.Assistant) }) { opened ->
                if (opened) {
                    restoredAmbientHandoff = id
                    failedAmbientHandoff = null
                    showInternal()
                } else failedAmbientHandoff = id
            }
        }
        LaunchedEffect(latestAmbient?.navigation, latestAmbient?.runId, appResumed) {
            val exchange = latestAmbient ?: return@LaunchedEffect
            val destination = exchange.navigation ?: return@LaunchedEffect
            if (mayAutoNavigate && ambientOrigin == origin() && exchange.runId != appliedAmbientNavigation)
                openAmbientDestination(exchange, destination, automatic = true)
        }
        LaunchedEffect(latestAmbient?.internalConversationId, latestAmbient?.status, appResumed, route,
            assistantState.busy, assistantState.historyLoading) {
            val exchange = latestAmbient ?: return@LaunchedEffect
            val destination = exchange.internalConversationId ?: return@LaunchedEffect
            if (exchange.status == "Complete" && mayAutoNavigate && route != AppRoutes.Assistant && !assistantState.busy &&
                !assistantState.historyLoading && destination != failedAmbientHandoff && destination != restoredAmbientHandoff) {
                openInternalHandoff(exchange, automatic = true)
            }
        }
        val showNavigation = !focused && navigationDestinations.any { it.route == route } &&
            shouldShowBottomNavigation(editing, isImeVisible, route == AppRoutes.TaskDetailPattern)
        val showPlanningAssistant = route == AppRoutes.DayPattern && dayState.isPlanningMode &&
            dayState.planningDrafts.isEmpty() && !dayState.sheetOpen && !focused && !shortcutEditorOpen &&
            navigationBlockers.value == 0 && !isImeVisible
        val useText = textMode
        val assistantAction: (@Composable () -> Unit)? = if (page?.supportsAmbient == true && useText != null) {
            {
                key(backStackEntry?.id, ambientDate) {
                    AmbientAssistantControl(speech, useText, inHeader = showPlanningAssistant,
                        canRecord = ambientState.canSendMessage && !ambientPanelOpen && !shortcutEditorOpen,
                        onRecord = {
                            dismissedVoiceRun = latestAmbient?.runId
                            val screen = captureScreen(page)
                            val capturedOrigin = origin(screen.date)
                            speech.listen(screen) { sendAmbient(it, screen, true, capturedOrigin) }
                        },
                        onOpen = {
                            dismissedVoiceRun = latestAmbient?.runId
                            focusAmbientComposer = true
                            ambientPanelOpen = true
                        },
                        onModeChange = { enabled -> trackingScope.launch { preferences.setAmbientTextMode(enabled) } },
                    )
                }
            }
        } else null
        val dockShortcuts = if (route == AppRoutes.Settings) emptyList() else shortcuts.orEmpty()
        val dockAvailable = showNavigation && (dockShortcuts.isNotEmpty() || assistantAction != null)
        val showDock = dockAvailable && !shelfOpen
        val canCapture = (showDock || showPlanningAssistant) && assistantAction != null && !shortcutEditorOpen && !ambientPanelOpen
        LaunchedEffect(canCapture) { if (!canCapture) speech.cancel() }
        val capture = speech.status?.takeIf { canCapture }?.let { status ->
            val active = speech.command != null
            if (active && speech.transcript.isEmpty()) null
            else DockCaption(speech.transcript, status, capturing = active, error = !active)
        }
        val exchange = latestAmbient?.takeIf {
            it.runId == ambientOriginRun && (canLeavePage || showPlanningAssistant) && !shelfOpen && !shortcutEditorOpen &&
                speech.status == null && !ambientPanelOpen && it.runId != dismissedVoiceRun &&
                !(it.runId == appliedAmbientNavigation && it.answer.isBlank() && !it.hasProposal &&
                    it.cards.isEmpty() && it.taskCards.isEmpty() && it.trackingResult == null &&
                    it.status == "Complete")
        }
        var inspectingSteps by remember(exchange?.runId) { mutableStateOf(false) }
        LaunchedEffect(exchange?.runId, exchange?.status, voiceFeedbackTimeout, appResumed, appliedAmbientNavigation, inspectingSteps) {
            if (inspectingSteps) return@LaunchedEffect
            if (appResumed && exchange?.status == "Complete" && !exchange.hasProposal &&
                exchange.internalConversationId == null && (exchange.navigation == null || exchange.runId == appliedAmbientNavigation)) {
                delay(voiceFeedbackTimeout)
                dismissedVoiceRun = exchange.runId
            }
        }
        val caption = capture ?: exchange?.dockCaption()?.let {
            when {
                exchange.internalConversationId != null && exchange.status == "Complete" ->
                    it.copy(reply = if (exchange.internalConversationId == failedAmbientHandoff) "Could not open the conversation." else "Continued in Assistant.", action = "Open")
                exchange.navigation != null && exchange.runId != appliedAmbientNavigation -> it.copy(action = "Open")
                exchange.trackingResult != null -> it.copy(reply = exchange.trackingFeedback() ?: it.reply)
                else -> it
            }
        }
        val inlineUndo = undoNotice?.takeIf {
            caption?.saved == true && exchange?.runId == offeredAmbientUndo && it.id == ambientNoticeId &&
                it.phase == UndoPhase.Ready
        }
        val feedbackBottom = if (showDock || caption != null) navigationHeight + 12.dp else 24.dp
        LaunchedEffect(showNavigation) { if (!showNavigation) shelfOpen = false }
        val behindEditor = if (shortcutEditorOpen) Modifier.clearAndSetSemantics {} else Modifier
        val dockInset = if (dockAvailable || caption != null) navigationHeight else 0.dp
        if (!focused) CompositionLocalProvider(LocalNavigationDockInset provides dockInset) {
            NavigationShelf(
                open = shelfOpen && !shortcutEditorOpen,
                onClose = { shelfOpen = false },
                currentRoute = route,
                onSelect = { selectDestination(it) },
                onEditShortcuts = { shelfOpen = false; shortcutEditorOpen = true },
                reducedMotion = reducedMotion,
            ) {
                // Task Detail owns a separate dialog window and applies its own
                // IME insets. Keep the covered planner at its original height.
                val pageInsets = if (route == AppRoutes.TaskDetailPattern) Modifier else Modifier.imePadding()
                Box(Modifier.fillMaxSize().then(pageInsets).then(behindEditor)) {
                    CompositionLocalProvider(
                        LocalDayPlanningAssistant provides assistantAction.takeIf { showPlanningAssistant },
                        LocalOpenNavigationShelf provides if (showNavigation) ({ shelfOpen = true }) else null,
                        com.timebox.android.ui.components.LocalScreenBack provides if ((showNavigation || route == AppRoutes.TaskChangeHistoryPattern) && navController.previousBackStackEntry != null) ({
                            navController.popBackStack()
                            Unit
                        }) else null,
                    ) {
                        TimeboxNavHost(navigation, startDestination)
                    }
                }
            }
        }
        if (showDock || caption != null) {
            Column(Modifier.align(Alignment.BottomCenter).then(behindEditor)
                .onSizeChanged { navigationHeight = with(density) { it.height.toDp() } }
                .then(if (showDock) Modifier else Modifier.navigationBarsPadding()),
                horizontalAlignment = Alignment.CenterHorizontally) {
                if (caption != null) key(exchange?.runId) {
                    AssistantDockCaptions(caption,
                        onExpand = { inspectingSteps = it },
                        onUndo = inlineUndo?.let { notice -> { undoLifecycle.undo(notice.id) } },
                        onOpen = {
                            if (exchange != null) {
                                if (canLeavePage && exchange.internalConversationId != null && exchange.status == "Complete") {
                                    openInternalHandoff(exchange, automatic = false)
                                } else {
                                    val destination = exchange.navigation
                                    if (canLeavePage && destination != null && exchange.runId != appliedAmbientNavigation)
                                        openAmbientDestination(exchange, destination)
                                    else {
                                        focusAmbientComposer = false
                                        ambientPanelOpen = true
                                    }
                                }
                            }
                        }, onDismiss = {
                            if (capture != null) speech.cancel() else dismissedVoiceRun = exchange?.runId
                        }, onStop = if (exchange != null && exchange.status.isEmpty() && ambientState.busy)
                            ambient::stop else null)
                }
                if (showDock) NavigationDock(dockShortcuts, route, { selectDestination(it, fromShortcut = true) },
                    resetScroll = shortcutEditorOpen, trailingAction = assistantAction)
            }
        }
        if (ambientPanelOpen) AmbientConversation(
            ambient, onDismiss = { ambientPanelOpen = false }, focusComposer = focusAmbientComposer,
            onSend = if (page?.supportsAmbient == true) { text ->
                val screen = captureScreen(page)
                sendAmbient(text, screen, false, origin(screen.date))?.also {
                    if (focusAmbientComposer) {
                        focusAmbientComposer = false
                        ambientPanelOpen = false
                    }
                }
            } else null,
            onOpenInternal = if (canLeavePage) ({ openInternalHandoff(it, automatic = false) }) else null,
            onOpenDestination = if (canLeavePage) ({ exchange, destination ->
                ambientPanelOpen = false
                openAmbientDestination(exchange, destination)
            }) else null,
            onOpenTask = { ambientPanelOpen = false; saveAssistantPosition(); navController.navigate(AppRoutes.taskDetail(it)) },
            onOpenDay = { ambientPanelOpen = false; openAssistantPage(AssistantNavigation(AssistantPage.day, it)) },
            onOpenTrends = { start, end ->
                ambientPanelOpen = false
                saveAssistantPosition()
                chronicleViewModel.openRange(start, end)
                navController.navigate(AppRoutes.Trends)
            },
        )

        if (route != AppRoutes.TaskDetailPattern) {
            SnackbarHost(snackbarHostState, Modifier.align(Alignment.BottomCenter).padding(horizontal = 16.dp)
                .padding(bottom = if (undoNotice == null) feedbackBottom else feedbackBottom + 80.dp)) { data ->
                TransientFeedback(
                    message = data.visuals.message,
                    modifier = Modifier.semantics {
                        paneTitle = "Feedback"
                        dismiss { data.dismiss(); true }
                    },
                    actionLabel = data.visuals.actionLabel,
                    onAction = data::performAction,
                    onDismiss = if (data.visuals.withDismissAction) data::dismiss else null,
                )
            }
        }

        if (route != AppRoutes.TaskDetailPattern) {
            if (inlineUndo == null) undoNotice?.let { notice ->
                UndoNoticeHost(
                    notice = notice,
                    onUndo = { undoLifecycle.undo(notice.id) },
                    onDismiss = { undoLifecycle.dismiss(notice.id) },
                    onExpiryFinished = { undoLifecycle.finishExpiry(notice.id) },
                    reducedMotion = reducedMotion,
                    modifier = Modifier.align(Alignment.BottomCenter).padding(horizontal = 16.dp, vertical = feedbackBottom),
                )
            }
        }

        if (focused) FocusMode(onTaskChanged = { dayViewModel.refreshAfterTaskCompletion(); battlePlanViewModel.refreshAfterTaskCompletion() })
        if (shortcutEditorOpen && !focused) shortcuts?.let { pins ->
            NavigationShortcutEditor(pins, onBack = { shortcutEditorOpen = false },
                onChange = shortcutChanges::update, reducedMotion = reducedMotion)
        }

    }
    }
}

internal fun AssistantState.dayChangedSince(previous: AssistantState): Boolean {
    if (exchanges === previous.exchanges) return false
    val receipts = previous.exchanges.associate { it.runId to it.trackingResult }
    return exchanges.any { it.isDayChange && receipts[it.runId] != it.trackingResult }
}

internal fun AssistantState.planningAppliedSince(previous: AssistantState): Boolean =
    planningChanges !== previous.planningChanges && previous.exchanges.any { exchange ->
        val id = exchange.planningProposal?.id ?: return@any false
        planningChanges[id]?.status == "applied" && previous.planningChanges[id]?.status != "applied"
    }

internal fun battlePlanEditing(route: String, state: BattlePlanUiState): Boolean =
    route == AppRoutes.BattlePlan && (state.showComposer || state.projectEditor != null ||
        state.projectDeleteSummary != null || state.pendingTrashTask != null || state.permanentDeleteTask != null)

internal fun shouldShowBottomNavigation(
    taskComposerVisible: Boolean,
    isImeVisible: Boolean,
    taskDetailVisible: Boolean = false,
): Boolean = !taskComposerVisible && !taskDetailVisible && !isImeVisible

/** Completion feedback must dismiss even when it offers Undo. */
internal fun taskCompletionSnackbarDuration(): SnackbarDuration = SnackbarDuration.Short

internal fun isBattlePlanRoute(route: String): Boolean = route in setOf(
    AppRoutes.BattlePlan,
    AppRoutes.TaskDetailPattern,
    AppRoutes.Recurring,
    AppRoutes.RecurringNew,
    AppRoutes.RecurringDetailPattern,
    AppRoutes.RecurringEditPattern,
)

internal fun routeTitle(route: String, day: String, chronicle: String): String =
    when (route) {
        AppRoutes.DayPattern -> day
        AppRoutes.Chronicle -> chronicle
        AppRoutes.Trends -> "Trends"
        AppRoutes.Habits -> "Habits"
        AppRoutes.TimeGoals -> "Time Goals"
        AppRoutes.Review -> "Change History"
        AppRoutes.TaskChangeHistoryPattern -> "Task change history"
        AppRoutes.BattlePlan -> "Battle Plan"
        AppRoutes.TaskDetailPattern -> "Task details"
        AppRoutes.Recurring -> "Recurring Tasks"
        AppRoutes.RecurringNew -> "New recurrence"
        AppRoutes.RecurringDetailPattern -> "Template details"
        AppRoutes.RecurringEditPattern -> "Edit recurrence"
        AppRoutes.Types -> "Task Types"
        AppRoutes.Assistant -> "Conversations"
        AppRoutes.Settings -> "Preferences"
        AppRoutes.ThemePreview -> "Theme preview"
        else -> "Timebox"
    }
