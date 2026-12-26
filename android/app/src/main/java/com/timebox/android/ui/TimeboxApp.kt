package com.timebox.android.ui

import android.provider.Settings
import android.app.KeyguardManager
import android.content.Intent
import androidx.compose.runtime.saveable.rememberSaveable
import com.timebox.android.ui.components.LocalNavigationBlockers
import com.timebox.android.ui.components.LocalNavigationDockInset
import com.timebox.android.ui.components.LocalNavigationBackdrop
import com.timebox.android.ui.components.navigationSource
import com.timebox.android.ui.components.rememberNavigationBackdrop
import com.timebox.android.ui.components.NavigationDock
import com.timebox.android.ui.components.OpenAssistantButton
import com.timebox.android.ui.components.NavigationShortcutEditor
import com.timebox.android.ui.components.ShortcutChanges
import com.timebox.android.ui.components.NavigationLayout
import com.timebox.android.ui.components.navigationDestinations
import androidx.compose.foundation.background
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.LinearOutSlowInEasing
import androidx.compose.animation.core.tween
import androidx.compose.animation.core.updateTransition
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.isImeVisible
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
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
import androidx.compose.runtime.mutableLongStateOf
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
import com.timebox.android.ui.components.NavigationMenu
import kotlinx.coroutines.flow.first
import androidx.compose.runtime.produceState
import androidx.navigation.compose.currentBackStackEntryAsState
import androidx.navigation.compose.rememberNavController
import com.timebox.android.TimeboxApplication
import com.timebox.android.data.TimeboxRepository
import com.timebox.android.data.assistantIdentity
import com.timebox.android.quicktracking.QuickTrackingActivity
import com.timebox.android.ui.assistant.AmbientAssistantControl
import com.timebox.android.ui.assistant.DictationAction
import com.timebox.android.ui.assistant.DictationButton
import com.timebox.android.ui.assistant.LocalDictationDock
import com.timebox.android.ui.assistant.AmbientNotification
import com.timebox.android.ui.assistant.awaitingAnswer
import com.timebox.android.ui.assistant.AssistantExchange
import com.timebox.android.ui.assistant.AssistantNavigation
import com.timebox.android.ui.assistant.AssistantPage
import com.timebox.android.ui.assistant.AssistantQuickHandoff
import com.timebox.android.ui.assistant.AssistantScreenContext
import com.timebox.android.ui.assistant.AssistantState
import com.timebox.android.ui.assistant.AssistantDockCaptions
import com.timebox.android.ui.assistant.AssistantTextDock
import com.timebox.android.ui.assistant.AssistantReplyDock
import com.timebox.android.ui.assistant.savedPlanIds
import com.timebox.android.ui.day.LocalScheduledBlocks
import com.timebox.android.ui.day.LocalArrivalLayout
import com.timebox.android.ui.day.ArrivalLayout
import com.timebox.android.ui.day.AssistantDraft
import com.timebox.android.ui.assistant.AssistantRange
import com.timebox.android.ui.assistant.RangeQuestion
import com.timebox.android.ui.assistant.rememberAssistantRange
import com.timebox.android.ui.day.AssistantArrival
import com.timebox.android.ui.day.arrivalTargets
import com.timebox.android.ui.day.holdArrival
import com.timebox.android.ui.day.ASSISTANT_FLIGHT_MS
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.layout.boundsInRoot
import com.timebox.android.ui.day.AnswerFlight
import com.timebox.android.ui.day.AnswerVisit
import com.timebox.android.ui.day.DayAnswerDock
import com.timebox.android.ui.day.LocalAnswerVisit
import com.timebox.android.ui.day.dayAnswer
import com.timebox.android.ui.assistant.DockCaption
import com.timebox.android.ui.assistant.DomainProposalStatus
import com.timebox.android.ui.assistant.ProposalStatus
import com.timebox.android.ui.assistant.assistantContext
import com.timebox.android.ui.assistant.calendarContext
import com.timebox.android.ui.assistant.canSendMessage
import com.timebox.android.ui.assistant.canCompose
import com.timebox.android.ui.assistant.CommandActivity
import com.timebox.android.ui.assistant.NotificationInbox
import com.timebox.android.ui.assistant.PlannerNoticeTarget
import com.timebox.android.ui.assistant.LocalInbox
import com.timebox.android.ui.assistant.ObserveNotifications
import com.timebox.android.ui.assistant.NotificationCentre
import com.timebox.android.ui.assistant.field
import com.timebox.android.ui.assistant.dockCaption
import com.timebox.android.canUploadVoice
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
import com.timebox.android.ui.components.TransientSnackbarVisuals
import com.timebox.android.ui.day.DayViewModel
import com.timebox.android.ui.focus.FocusMode
import com.timebox.android.ui.readiness.LocalReadyToPlanRetry
import com.timebox.android.ui.readiness.ReadyToPlanCoordinator
import com.timebox.android.ui.settings.AssistantPermissions
import com.timebox.android.ui.settings.LocalAssistantPermissions
import com.timebox.android.ui.settings.SettingsViewModel
import com.timebox.android.ui.taskcompletion.TaskCompletion
import com.timebox.android.ui.theme.TimeboxTheme
import com.timebox.android.ui.types.TypesViewModel
import com.timebox.android.ui.workouts.LocalOpenWorkout
import com.timebox.android.ui.workouts.LocalWorkoutStore
import com.timebox.android.ui.workouts.LocalWorkouts
import com.timebox.android.ui.workouts.WorkoutAlerts
import com.timebox.android.ui.workouts.WorkoutResumeBar
import com.timebox.android.ui.workouts.rememberWorkoutStore
import com.timebox.android.data.workouts.WorkoutState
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
    snackbarHostState: SnackbarHostState = remember { SnackbarHostState() },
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
    val workoutStore = rememberWorkoutStore(repository)
    val workoutState = workoutStore?.state?.collectAsState()?.value ?: WorkoutState()
    val workoutsEnabled = workoutState.snapshot?.enabled == true
    WorkoutAlerts(workoutStore, workoutState)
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
    LaunchedEffect(route, workoutsEnabled) {
        if (navigationDestinations.any { it.route == route } && (route != AppRoutes.Workouts || workoutsEnabled)) {
            repository.setLastMainDestination(route)
        }
    }
    val startDestination = remember(initialRoute) {
        when (initialRoute) {
            AppRoutes.DayPattern -> AppRoutes.day(dayState.date)
            AppRoutes.Workouts -> AppRoutes.workouts()
            else -> initialRoute
        }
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
    LaunchedEffect(workoutStore, appResumed) {
        if (workoutStore != null && appResumed) {
            while (true) {
                workoutStore.refresh()
                val state = workoutStore.state.value
                delay(if (state.snapshot?.enabled == true || state.pending > 0) 5000 else 30000)
            }
        }
    }
    LaunchedEffect(workoutStore, appResumed, route, currentActivity.snapshot?.cursor) {
        if (appResumed) workoutStore?.refresh()
    }
    val workoutSnapshot = workoutState.snapshot
    val workoutIntervals = workoutSnapshot?.workouts?.values?.associate { it.id to it.intervals }.orEmpty()
    LaunchedEffect(workoutIntervals, workoutSnapshot?.current, workoutState.pending) {
        if (workoutsEnabled && workoutState.pending == 0 && workoutIntervals.isNotEmpty()) {
            activityRepository.refresh()
        }
    }
    LaunchedEffect(appResumed, route, workoutSnapshot?.enabled, workoutState.pending) {
        if (appResumed && route == AppRoutes.Workouts && workoutSnapshot?.enabled == false && workoutState.pending == 0) {
            navController.navigate(AppRoutes.day(dayState.date)) {
                popUpTo(AppRoutes.Workouts) { inclusive = true }
            }
        }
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
            AppRoutes.RecurringNew -> recurringEditorViewModel.open(null)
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
            dayState.selected?.id != routeBlockId
        ) {
            dayViewModel.selectBlock(com.timebox.android.ui.day.BlockRef(dayState.date, routeBlockId))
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
            recurringEditorViewModel.consumeSaved()
            recurringViewModel.load(showSpinner = false)
            if (route == AppRoutes.Habits) {
                habitsViewModel.thisWeek()
            } else if (route == AppRoutes.RecurringNew) {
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
    val commandServer = (accountPlanner?.voiceSettings ?: application.voiceSettings).assistantIdentity()
    if (accountPlanner == null) {
        val queue = remember(commandServer) {
            val store = com.timebox.android.data.AccountStorage(application, commandServer, java.util.UUID(0, 0))
            com.timebox.android.ui.assistant.LocalCommands(store.localCommands) { pcm ->
                val config = application.voiceSettings
                check(config.assistantIdentity() == commandServer && config.cloudTranscription && config.canUploadVoice())
                com.timebox.android.ui.assistant.HttpAssistantTransport(config).transcribe(pcm, emptyList(), retained = true)
            }
        }
        androidx.compose.runtime.SideEffect { assistant.local = queue; ambient.local = queue; application.quickTracking.local = queue }
    }
    val inbox = remember(accountPlanner, commandServer) { NotificationInbox() }
    val permissions = remember(accountPlanner, commandServer) { AssistantPermissions(assistant, commandServer) }
    val showingNotifications = inbox.entry != null && inbox.entry == backStackEntry?.id
    androidx.compose.runtime.SideEffect {
        inbox.showing = showingNotifications
        if (route != AppRoutes.Habits) inbox.habitCell = null
        if (route != AppRoutes.DayPattern || showingNotifications) inbox.block = null
    }
    val inboxList = key(inbox) { androidx.compose.foundation.lazy.rememberLazyListState() }
    val systemDelivery = remember(accountPlanner, commandServer) {
        accountPlanner?.let { com.timebox.android.ui.assistant.AssistantDelivery(context.applicationContext, it.lease, assistant, commandServer) }
    }
    val unlocked = appResumed && !context.getSystemService(KeyguardManager::class.java).isDeviceLocked
    LaunchedEffect(permissions, unlocked) {
        if (unlocked) {
            val old = accountPlanner?.voiceSettings ?: application.voiceSettings
            permissions.refresh(old.alwaysConfirmChanges || !old.ambientReviewLater || old.internalConfirmExplicit)
        }
    }
    key(inbox) {
        ObserveNotifications(inbox, assistant, commandServer, unlocked, inboxList, open = {
            inbox.entry = navController.currentBackStackEntry?.id
        }, onChange = { dayViewModel.refreshAfterTaskCompletion(); battlePlanViewModel.refreshAfterTaskCompletion() })
    }
    if (systemDelivery != null) com.timebox.android.ui.assistant.ObserveDelivery(systemDelivery, inbox, inboxList, unlocked, notificationsAllowed)
    var menuOpen by remember { mutableStateOf(false) }
    var menuName by remember(accountPlanner) { mutableStateOf<String?>(null) }
    LaunchedEffect(menuOpen, accountPlanner) {
        if (menuOpen && accountPlanner != null && menuName == null) {
            try {
                menuName = accountPlanner.repository.accountApi.account().email
                    .substringBefore('@').replaceFirstChar { it.uppercase() }
            } catch (_: java.io.IOException) {
                // Keep the local title offline.
            } catch (_: retrofit2.HttpException) {
                // Account details are optional for navigation.
            }
        }
    }
    var shortcutEditorOpen by rememberSaveable { mutableStateOf(false) }
    val shortcutScope = rememberCoroutineScope()
    var shortcutFailureId by remember { mutableLongStateOf(0L) }
    var shortcutFailure by remember { mutableStateOf<Pair<Long, List<String>>?>(null) }
    val shortcutChanges = remember(repository) {
        ShortcutChanges(shortcutScope, repository::setNavigationShortcuts) { failedOrder ->
            shortcutFailureId += 1
            shortcutFailure = shortcutFailureId to failedOrder
        }
    }
    LaunchedEffect(shortcutFailure?.first) {
        val (id, failedOrder) = shortcutFailure ?: return@LaunchedEffect
        val result = snackbarHostState.showSnackbar(
            TransientSnackbarVisuals(
                message = "Couldn’t update shortcuts.",
                actionLabel = "Retry",
                withDismissAction = true,
                duration = SnackbarDuration.Long,
                isError = true,
            ),
        )
        if (shortcutFailure?.first == id) shortcutFailure = null
        if (result == SnackbarResult.ActionPerformed) shortcutChanges.update(failedOrder)
    }
    val storedShortcutOrder by repository.navigationShortcuts.collectAsState(initial = null)
    val shortcuts = NavigationLayout.decode(shortcutChanges.pending ?: storedShortcutOrder, workoutsEnabled)
    var navigationHeight by remember { mutableStateOf(0.dp) }
    val density = LocalDensity.current
    var shortcutSlide by remember { mutableStateOf<ShortcutSlide?>(null) }
    LaunchedEffect(route) {
        if (shortcutSlide?.to != route) shortcutSlide = null
    }
    fun selectDestination(target: String, fromShortcut: Boolean = false) {
        menuOpen = false
        inbox.entry = null
        shortcutSlide = if (fromShortcut) shortcutSlide(shortcuts.pinned, route, target) else null
        if (target == route) return
        // Discard contextual drill-ins before saving a directory destination. Otherwise
        // restoring its stack would reopen a different destination above it.
        while (navController.previousBackStackEntry != null &&
            navController.currentBackStackEntry?.savedStateHandle?.get<Boolean>("directoryRoot") != true) {
            if (!navController.popBackStack()) break
        }
        val destination = when (target) {
            AppRoutes.DayPattern -> AppRoutes.day(dayState.date)
            AppRoutes.Workouts -> AppRoutes.workouts()
            else -> target
        }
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
    val assistantNotice = undoNotice?.takeIf { it.assistantRunId != null }
    val arrivalLayout = remember(undoLifecycle) { ArrivalLayout() }
    val reducedMotion = Settings.Global.getFloat(
        context.contentResolver, Settings.Global.ANIMATOR_DURATION_SCALE, 1f,
    ) == 0f
    val undoDuration = if (assistantNotice != null) 5_000L else 3_000L
    val recommendedUndoTimeoutMillis = accessibilityManager?.calculateRecommendedTimeoutMillis(
        originalTimeoutMillis = undoDuration,
        containsIcons = false,
        containsText = true,
        containsControls = true,
    ) ?: undoDuration
    val trackingScope = rememberCoroutineScope()
    val withinBattlePlan = isBattlePlanRoute(route)
    val undoContext = when {
        focused -> "focus"
        withinBattlePlan -> "battle-plan"
        route == AppRoutes.DayPattern -> "day:${routeDate ?: dayState.date}"
        // Tracking Proposals are confirmed here; their Undo appears in the same notice.
        route == AppRoutes.Assistant -> "assistant"
        else -> null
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
        onCustomize = { shortcutEditorOpen = true },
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

    val speech = rememberAssistantSpeech(false)
    val page = AssistantPage.entries.firstOrNull { it.route == route }
    LaunchedEffect(page, accountPlanner) {
        if (page != null && accountPlanner?.lease?.analytics == true) {
            runCatching { accountPlanner.repository.accountApi.screenViewed(page.name) }
        }
    }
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
    var appliedAmbientNavigation by rememberSaveable { mutableStateOf<String?>(null) }
    var failedAmbientHandoff by rememberSaveable { mutableStateOf<String?>(null) }
    var navigationVersion by remember { mutableStateOf(0) }
    DisposableEffect(navController) {
        val listener = androidx.navigation.NavController.OnDestinationChangedListener { _, _, _ -> navigationVersion++ }
        navController.addOnDestinationChangedListener(listener)
        onDispose { navController.removeOnDestinationChangedListener(listener) }
    }
    var ambientOrigin by remember { mutableStateOf<AmbientOrigin?>(null) }
    var ambientVoiceNotice by remember { mutableStateOf<String?>(null) }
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
                    quick: AssistantQuickHandoff? = null, selectedRange: AssistantRange? = null, retry: Boolean = false): String? {
        val settings = (accountPlanner?.voiceSettings ?: application.voiceSettings)
        if (quick == null && selectedRange == null && !retry && (ambientState.busy || ambientState.historyRunning || ambient.queueSize.value > 0)) {
            return ambient.submit(text.take(4000), settings.allowAmbientTracking, origin.server, screen, voice)
        }
        val run = ambient.send(text.take(4000), reviewLater = !retry && settings.allowAmbientTracking,
            expectedServer = origin.server, screen = screen, voice = voice, quick = quick, selectedRange = selectedRange) ?: return null
        ambientOrigin = origin
        ambientVoiceNotice = if (voice && quick == null) speech.notice else null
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
    val targets = remember(assistantNotice?.assistantRunId, latestAmbient?.runId, trackingResult) {
        if (assistantNotice != null && assistantNotice.assistantRunId == latestAmbient?.runId)
            trackingResult?.arrivalTargets().orEmpty() else emptyList()
    }
    val flight = if (targets.isEmpty() || reducedMotion) 0L else ASSISTANT_FLIGHT_MS
    val exposure = recommendedUndoTimeoutMillis + flight
    LaunchedEffect(undoContext, appResumed, exposure) {
        undoLifecycle.setExposure(undoContext, appResumed, exposure)
    }
    val trackingStatus = trackingResult?.get("status")?.jsonPrimitive?.contentOrNull
    LaunchedEffect(latestAmbient?.runId, trackingStatus) {
        if (latestAmbient?.isDayChange != true && (trackingStatus == "recorded" || trackingStatus == "undone")) {
            activityRepository.refresh()
            refreshVisibleReport()
        }
    }
    var offeredAmbientUndo by rememberSaveable { mutableStateOf<String?>(null) }
    LaunchedEffect(latestAmbient?.runId, trackingResult, undoContext, appResumed) {
        val exchange = latestAmbient ?: return@LaunchedEffect
        if (!appResumed || route != AppRoutes.DayPattern || undoContext == null ||
            exchange.runId != ambientOriginRun || exchange.runId == offeredAmbientUndo ||
            trackingResult?.get("undo_available")?.jsonPrimitive?.booleanOrNull != true) return@LaunchedEffect
        val message = exchange.dockCaption().reschedule?.let { "${it.title} · ${it.previous} → ${it.current}" }
            ?: exchange.trackingFeedback() ?: "Activity updated"
        val label = if (exchange.isDayChange) "Day change" else "activity change"
        val notice = undoLifecycle.offer(undoContext, label, message, assistantRunId = exchange.runId, undo = {
            ambient.undoTracking(exchange).onSuccess {
                activityRepository.refresh()
                dayViewModel.load(showSpinner = false)
            }
        })
        if (notice >= 0) {
            offeredAmbientUndo = exchange.runId
            dismissedVoiceRun = exchange.runId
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

    val backdrop = rememberNavigationBackdrop()
    CompositionLocalProvider(com.timebox.android.ui.assistant.LocalDelivery provides systemDelivery, LocalAssistantPermissions provides permissions, LocalInbox provides inbox, LocalNavigationBackdrop provides backdrop, LocalReadyToPlanRetry provides readinessCoordinator::retry, LocalNavigationBlockers provides navigationBlockers) {
    Box(modifier = Modifier.fillMaxSize().background(colors.bg)
        .holdArrival(arrivalLayout, undoLifecycle, assistantNotice?.id)) {
        val editing = navigationBlockers.value > 0 || remember(board, route) { derivedStateOf { battlePlanEditing(route, board.value) } }.value ||
            (route == AppRoutes.Types && (typesState.renaming != null || typesState.pendingCascade != null)) ||
            (route == AppRoutes.Recurring && recurringState.pendingDelete != null) ||
            (route == AppRoutes.DayPattern && (dayState.sheetOpen || dayState.isPlanningMode))
        val canLeavePage = !editing && !isImeVisible && !focused && !menuOpen && !shortcutEditorOpen
        val editingSettings = route == AppRoutes.Settings && (settingsState.connectionDirty || settingsState.connectionBusy ||
            settingsState.saving || (settingsState.timezone != null && settingsState.reportingZoneInput != settingsState.timezone))
        val mayAutoNavigate = appResumed && canLeavePage && !editingSettings && latestAmbient?.runId == ambientOriginRun &&
            ambientOrigin?.let { it == origin() } == true
        fun openAmbientDestination(exchange: AssistantExchange, destination: AssistantNavigation, automatic: Boolean = false) {
            if (exchange.expectedServer != (accountPlanner?.voiceSettings ?: application.voiceSettings).assistantIdentity()) return
            openAssistantPage(destination, automatic)
            appliedAmbientNavigation = exchange.runId
        }
        fun openInternalHandoff(exchange: AssistantExchange) {
            val id = exchange.internalConversationId ?: return
            if (exchange.expectedServer != (accountPlanner?.voiceSettings ?: application.voiceSettings).assistantIdentity()) return
            val startingEntry = navController.currentBackStackEntry?.id
            assistant.restoreHandoff(id, exchange.expectedServer, resume = true) { opened ->
                if (!opened) failedAmbientHandoff = id
                else if (navController.currentBackStackEntry?.id == startingEntry) {
                    saveAssistantPosition()
                    dismissedVoiceRun = exchange.runId
                    navigateFromAssistant(AppRoutes.Assistant, automatic = false, singleTop = true)
                }
            }
        }
        LaunchedEffect(latestAmbient?.navigation, latestAmbient?.runId, appResumed) {
            val exchange = latestAmbient ?: return@LaunchedEffect
            val destination = exchange.navigation ?: return@LaunchedEffect
            if (mayAutoNavigate && ambientOrigin == origin() && exchange.runId != appliedAmbientNavigation)
                openAmbientDestination(exchange, destination, automatic = true)
        }
        val showNavigation = !focused && navigationDestinations.any { it.route == route } &&
            shouldShowBottomNavigation(editing, isImeVisible, route == AppRoutes.TaskDetailPattern)
        val showPlanningAssistant = route == AppRoutes.DayPattern && dayState.isPlanningMode &&
            dayState.planningDrafts.isEmpty() && !dayState.sheetOpen && !focused && !shortcutEditorOpen &&
            navigationBlockers.value == 0 && !isImeVisible
        val useText = textMode
        var composing by rememberSaveable(route, ambientDate) { mutableStateOf(false) }
        var expanded by rememberSaveable(latestAmbient?.runId) { mutableStateOf(false) }
        fun sendText(text: String) {
            if (page?.supportsAmbient != true) return
            val screen = captureScreen(page)
            if (sendAmbient(text, screen, false, origin(screen.date)) != null) composing = false
        }
        val assistantAction: (@Composable () -> Unit)? = if (page?.supportsAmbient == true && useText != null) {
            {
                key(backStackEntry?.id, ambientDate) {
                    Box(Modifier.onGloballyPositioned { arrivalLayout.source = it.boundsInRoot().center }) {
                        AmbientAssistantControl(speech, useText, inHeader = showPlanningAssistant,
                            canRecord = ambientState.canCompose && !shortcutEditorOpen,
                            onRecord = {
                                menuOpen = false
                                dismissedVoiceRun = latestAmbient?.runId
                                val screen = captureScreen(page)
                                val capturedOrigin = origin(screen.date)
                                speech.listen(screen) { sendAmbient(it, screen, true, capturedOrigin) }
                            },
                            onOpen = {
                                if (ambientState.canCompose) {
                                    ambient.restoreAmbientConversation()
                                    menuOpen = false
                                    composing = true
                                }
                            },
                            onModeChange = { enabled -> trackingScope.launch { preferences.setAmbientTextMode(enabled) } },
                        )
                    }
                }
            }
        } else null
        val menu = updateTransition(menuOpen, label = "Navigation menu")
        val menuProgress = menu.animateFloat(transitionSpec = {
            tween(if (reducedMotion) 0 else if (targetState) 300 else 220, easing = LinearOutSlowInEasing)
        }, label = "Expansion") { if (it) 1f else 0f }
        val menuVisible = menuOpen || menu.currentState || menu.isRunning
        val dockShortcuts = shortcuts.pinned
        val dockAvailable = showNavigation
        val showDock = dockAvailable && !menuVisible
        val canCapture = (dockAvailable && !menuOpen || showPlanningAssistant) && assistantAction != null && !shortcutEditorOpen
        LaunchedEffect(canCapture) { if (!canCapture) speech.cancel() }
        val capture = speech.status?.takeIf { canCapture }?.let { status ->
            val active = speech.command != null
            if (active && speech.transcript.isEmpty() && speech.notice == null) null
            else DockCaption(speech.transcript, status, capturing = active, error = !active)
        }
        val exchange = latestAmbient?.takeIf {
            !showingNotifications && !ambientState.busy && ambientOrigin == origin() && it.runId == ambientOriginRun && (canLeavePage || showPlanningAssistant) && !menuOpen && !shortcutEditorOpen &&
                speech.status == null && it.runId != dismissedVoiceRun &&
                !(it.runId == appliedAmbientNavigation && it.answer.isBlank() && !it.hasProposal &&
                    it.cards.isEmpty() && it.taskCards.isEmpty() && it.trackingResult == null &&
                    it.status == "Complete")
        }
        val answer = remember(exchange, page, dayState.isPlanningMode) {
            if (page == AssistantPage.day && !dayState.isPlanningMode) exchange?.dayAnswer() else null
        }
        val visit = remember(answer, exchange?.runId) { if (answer != null) AnswerVisit() else null }
        val rangeState = rememberAssistantRange(latestAmbient?.runId, latestAmbient?.askUser?.draft)
        val draft = rangeState?.value?.takeIf {
            page == AssistantPage.day && exchange?.awaitingAnswer == true && ambientState.canSendMessage && !composing
        }
        val draftDay = if (draft == null) null else dayState.day?.takeIf { it.date == draft.date }
            ?: produceState<com.timebox.android.data.Day?>(null, repository, draft.date, exchange?.runId) {
                value = repository.getDayPreview(draft.date).getOrNull()
            }.value
        val planStatus = exchange?.planningProposal?.let { ambientState.planningChanges[it.id]?.status }
        val resolved = planStatus in setOf("applied", "dismissed", "cancelled")
        var inspectingSteps by remember(exchange?.runId) { mutableStateOf(false) }
        LaunchedEffect(exchange?.runId, exchange?.status, voiceFeedbackTimeout, appResumed, appliedAmbientNavigation, expanded, resolved, inspectingSteps, answer) {
            if (answer != null || inspectingSteps || (expanded && !resolved)) return@LaunchedEffect
            if (appResumed && exchange?.status == "Complete" && (!exchange.hasProposal || resolved) && !exchange.awaitingAnswer &&
                exchange.internalConversationId == null && (exchange.navigation == null || exchange.runId == appliedAmbientNavigation)) {
                delay(voiceFeedbackTimeout)
                dismissedVoiceRun = exchange.runId
            }
        }
        val caption = exchange?.dockCaption()?.let {
            when {
                resolved -> it.copy(reply = if (planStatus == "applied") "Change applied." else "Proposal dismissed.", action = null)
                exchange.internalConversationId != null && exchange.status == "Complete" ->
                    it.copy(reply = if (exchange.internalConversationId == failedAmbientHandoff) "Could not open Assistant." else "Ready in Assistant.", action = "Open")
                exchange.navigation != null && exchange.runId != appliedAmbientNavigation -> it.copy(action = "Open")
                exchange.trackingResult != null && !exchange.canRetryResponse -> it.copy(reply = exchange.trackingFeedback() ?: it.reply)
                else -> it
            }
        }
        val dockUndo = assistantNotice?.takeIf {
            showDock && !composing && caption == null && capture == null &&
                it.phase in setOf(UndoPhase.Ready, UndoPhase.Expiring, UndoPhase.Running)
        }
        val scheduled = remember(dockUndo?.id, latestAmbient?.runId, latestAmbient?.trackingResult) {
            latestAmbient?.takeIf { targets.isEmpty() && it.runId == dockUndo?.assistantRunId }?.savedPlanIds().orEmpty()
        }
        val dictation = remember(backStackEntry) { mutableStateOf<DictationAction?>(null) }
        val conversationDock = route == AppRoutes.Assistant && dockAvailable && dockUndo == null
        val dockAction: (@Composable () -> Unit)? = if (conversationDock) {
            { DictationButton(dictation.value, inDock = true) }
        } else if (route == AppRoutes.AppActivity && dockAvailable && dockUndo == null) {
            // Opening Conversation from this private report carries no screen context.
            { OpenAssistantButton { selectDestination(AppRoutes.Assistant) } }
        } else assistantAction
        val feedbackBottom = if (showDock || caption != null || capture != null) navigationHeight + 12.dp else 24.dp
        LaunchedEffect(showNavigation) { if (!showNavigation) menuOpen = false }
        val behindEditor = if (shortcutEditorOpen) Modifier.clearAndSetSemantics {} else Modifier
        val dockInset = if (dockAvailable || caption != null || capture != null) navigationHeight else 0.dp
        if (!focused) CompositionLocalProvider(LocalNavigationDockInset provides dockInset) {
            Box(Modifier.fillMaxSize().navigationSource(backdrop).background(colors.bg).then(if (menuOpen) Modifier.clearAndSetSemantics {} else Modifier)) {
                // Task Detail owns a separate dialog window and applies its own
                // IME insets. Keep the covered planner at its original height.
                val pageInsets = if (route == AppRoutes.TaskDetailPattern) Modifier else Modifier.imePadding()
                Box(Modifier.fillMaxSize().then(pageInsets).then(if (showingNotifications) Modifier.clearAndSetSemantics {} else behindEditor)) {
                    CompositionLocalProvider(
                        LocalWorkoutStore provides workoutStore,
                        LocalWorkouts provides workoutState,
                        LocalOpenWorkout provides { id ->
                            navController.navigate(AppRoutes.workouts(id))
                        },
                        LocalDictationDock provides dictation.takeIf { conversationDock },
                        LocalScheduledBlocks provides scheduled,
                        LocalArrivalLayout provides arrivalLayout,
                        LocalAnswerVisit provides visit,
                        LocalDayPlanningAssistant provides assistantAction.takeIf { showPlanningAssistant },
                        com.timebox.android.ui.components.LocalScreenBack provides if ((showNavigation || route == AppRoutes.TaskChangeHistoryPattern || route == AppRoutes.WorkoutPlugins) && navController.previousBackStackEntry != null) ({
                            navController.popBackStack()
                            Unit
                        }) else null,
                    ) {
                        val activeWorkout = workoutSnapshot?.active?.takeIf {
                            workoutsEnabled && route != AppRoutes.Workouts && route != AppRoutes.WorkoutPlugins && !editing && !isImeVisible
                        }
                        Column(Modifier.fillMaxSize().then(if (activeWorkout != null) Modifier.statusBarsPadding() else Modifier)) {
                            if (activeWorkout != null) {
                                WorkoutResumeBar(activeWorkout) { navController.navigate(AppRoutes.workouts(it)) }
                            }
                            Box(Modifier.weight(1f)) { TimeboxNavHost(navigation, startDestination) }
                        }
                    }
                }
            }
        }
        if (showingNotifications && !focused) {
            fun visit(target: String, date: LocalDate? = null) {
                saveAssistantPosition()
                navigateFromAssistant(target, automatic = false)
                if (date != null) navController.currentBackStackEntry?.savedStateHandle?.set(AmbientBackDate, date.toString())
            }
            NotificationCentre(inbox, inboxList, Modifier.fillMaxSize().background(colors.bg).padding(bottom = dockInset),
                unlocked && !menuOpen && !shortcutEditorOpen && !composing,
                onSettings = { visit(AppRoutes.Settings) }, onVisit = { row, target ->
                    val date = target?.field("date")?.let { LocalDate.parse(it) }
                    val id = target?.field("id")?.toIntOrNull()
                    val thread = row.data.field("conversation_id")
                    when {
                        target?.field("lane") == "task" && id != null -> visit(AppRoutes.taskDetail(id))
                        target?.field("lane") == "habit" -> {
                            val item = target.field("item_id")?.let { "-item-$it" }.orEmpty()
                            visit(AppRoutes.Habits, date)
                            inbox.habitCell = "habit-$id$item-$date"
                        }
                        date != null -> {
                            visit(AppRoutes.day(date), date)
                            val minute = target.field("start_minute")?.toIntOrNull()
                            if (id != null && minute != null) {
                                inbox.block = PlannerNoticeTarget(row.run, id, date, minute, target.field("name") ?: "Assistant")
                            }
                        }
                        thread != null -> assistant.restoreHandoff(thread, commandServer,
                            canSelect = { inbox.entry == navController.currentBackStackEntry?.id }) { opened ->
                            if (opened) {
                                inbox.exchange = row.run
                                visit(AppRoutes.Assistant)
                            } else inbox.error = "This conversation is unavailable."
                        }
                    }
                })
        }
        val displayedDraft = draft ?: exchange?.selectedRange?.takeIf {
            page == AssistantPage.day && ambientState.busy && !composing
        }
        if (!showingNotifications && displayedDraft != null && !dayState.isPlanningMode) {
            key(exchange?.runId) {
                AssistantDraft(arrivalLayout, dayState.date, displayedDraft, displayedDraft.conflict(draftDay) != null,
                    reducedMotion, saving = draft == null, onChange = { rangeState?.value = it },
                    onDate = { dayViewModel.goToDate(it) })
            }
        }
        if (composing && page?.supportsAmbient == true && (!editing || (route == AppRoutes.DayPattern && dayState.isPlanningMode && !dayState.sheetOpen)) && !focused && !menuOpen) {
            Box(Modifier.align(Alignment.BottomCenter)) {
                AssistantTextDock(ambientState.canCompose, onClose = { composing = false },
                    replying = latestAmbient?.awaitingAnswer == true, onSend = ::sendText)
            }
        } else if (dockUndo == null && (showDock || caption != null || capture != null)) {
            Column(Modifier.align(Alignment.BottomCenter).then(behindEditor)
                .onSizeChanged { navigationHeight = with(density) { it.height.toDp() } }
                .then(if (showDock && answer == null) Modifier else Modifier.navigationBarsPadding()),
                horizontalAlignment = Alignment.CenterHorizontally) {
                val openReply: () -> Unit = {
                    if (exchange != null) {
                        val destination = exchange.navigation
                        when {
                            canLeavePage && exchange.internalConversationId != null -> openInternalHandoff(exchange)
                            canLeavePage && destination != null && exchange.runId != appliedAmbientNavigation ->
                                openAmbientDestination(exchange, destination)
                            else -> expanded = true
                        }
                    }
                }
                val dismiss: () -> Unit = {
                    if (capture != null) speech.cancel() else dismissedVoiceRun = exchange?.runId
                }
                val cancelQuestion: () -> Unit = {
                    if (exchange?.askUser != null && ambientState.canSendMessage && page?.supportsAmbient == true) {
                        val screen = captureScreen(page)
                        if (sendAmbient("Cancel request", screen, false, origin(screen.date)) != null) composing = false
                        else dismiss()
                    } else dismiss()
                }
                val stop = if (exchange != null && exchange.status.isEmpty() && ambientState.busy) ambient::stop else null
                val notification = exchange != null && !resolved && (exchange.awaitingAnswer || expanded)
                if (notification && draft != null) {
                    RangeQuestion(draft, draftDay, dayState.today, onChange = { rangeState.value = it },
                        onSchedule = {
                            val screen = captureScreen(AssistantPage.day)
                            sendAmbient(draft.reply(), screen, false, origin(screen.date), selectedRange = draft)
                        }, onDismiss = cancelQuestion, reducedMotion = reducedMotion, modifier = Modifier.onGloballyPositioned {
                            arrivalLayout.draftTop = it.boundsInRoot().top
                        })
                } else if (notification) {
                    key(exchange.runId) {
                        AmbientNotification(
                            ambient, ambientState, exchange,
                            onCollapse = { expanded = false }, onDismiss = dismiss,
                            onReply = { composing = true }, onSend = ::sendText,
                            onOpenTask = { dismiss(); saveAssistantPosition(); navController.navigate(AppRoutes.taskDetail(it)) },
                            onOpenDay = { dismiss(); openAssistantPage(AssistantNavigation(AssistantPage.day, it)) },
                            onOpenTrends = { start, end ->
                                dismiss()
                                saveAssistantPosition()
                                chronicleViewModel.openRange(start, end)
                                navController.navigate(AppRoutes.Trends)
                            },
                        )
                    }
                } else if (answer != null && visit != null && exchange != null) {
                    DayAnswerDock(exchange, answer, visit, arrivalLayout, dayState, reducedMotion,
                        onDate = { dayViewModel.goToDate(it) }, onDismiss = dismiss)
                } else if (exchange != null && caption != null) {
                    key(exchange.runId, caption.streaming, resolved) {
                        if ((caption.steps.isNotEmpty() || caption.error) && !resolved && exchange.selectedRange == null) {
                            val screen = exchange.screen
                            LaunchedEffect(exchange.runId, caption.error) {
                                if (caption.error && exchange.reviewLater && exchange.trackingResult == null)
                                    ambient.checkTracking(exchange.runId)
                            }
                            AssistantDockCaptions(caption.copy(action = if (exchange.hasProposal) "Review" else "Details"),
                                onOpen = openReply, onDismiss = dismiss, onStop = stop,
                                onExpand = { inspectingSteps = it },
                                recovery = {
                                    if (exchange.canRetryResponse && screen != null && exchange.expectedServer == origin().server) {
                                        TextButton(enabled = ambientState.canSendMessage, onClick = {
                                            sendAmbient(exchange.question, screen, exchange.voice, origin(screen.date), retry = true)
                                        }) { Text("Retry") }
                                    } else if (caption.error && exchange.reviewLater &&
                                        (exchange.trackingResult == null || exchange.trackingResult["status"]?.jsonPrimitive?.content == "pending")) {
                                        TextButton(onClick = { ambient.checkTracking(exchange.runId) }) { Text("Check result") }
                                    }
                                })
                        } else AssistantReplyDock(
                            message = when {
                                caption.streaming && (exchange.hasProposal || exchange.selectedRange != null) -> "Working…"
                                !resolved && exchange.planningProposal != null -> exchange.planningProposal.title
                                else -> caption.reply
                            },
                            reducedMotion = reducedMotion,
                            action = when {
                                caption.streaming || resolved -> null
                                exchange.hasProposal -> "Review"
                                exchange.internalConversationId != null || exchange.navigation != null -> "Open"
                                else -> "Details"
                            },
                            onAction = openReply,
                            onDismiss = if (stop == null) dismiss else null,
                            onStop = stop,
                        )
                    }
                } else if (capture != null) AssistantDockCaptions(capture, {}, dismiss)
                val voiceNotice = if (capture != null) speech.notice else if (exchange != null) ambientVoiceNotice else null
                voiceNotice?.let { VoiceNotice(it, Modifier.padding(horizontal = 12.dp)) }
                if (showDock && (exchange == null || notification || exchange.hasProposal && !resolved))
                    NavigationDock(dockShortcuts, route, { selectDestination(it, fromShortcut = true) },
                        onOpenMenu = { menuOpen = true },
                        trailingAction = dockAction)
            }
        }

        visit?.let { AnswerFlight(it) }
        if (route != AppRoutes.TaskDetailPattern) {
            SnackbarHost(snackbarHostState, Modifier.align(Alignment.BottomCenter).padding(horizontal = 16.dp)
                .padding(bottom = if (undoNotice == null) feedbackBottom else feedbackBottom + 80.dp)) { data ->
                TransientFeedback(data)
            }
        }

        if (route != AppRoutes.TaskDetailPattern) {
            undoNotice?.let { notice ->
                if (dockUndo != null && notice.phase == UndoPhase.Ready) {
                    AssistantArrival(notice, undoLifecycle, arrivalLayout, dayState.date, targets,
                        trackingResult?.get("action")?.jsonPrimitive?.contentOrNull in setOf("start", "switch"),
                        flight, exposure, reducedMotion, onDate = { dayViewModel.goToDate(it) })
                } else if (assistantNotice != null && notice.phase == UndoPhase.Expiring) {
                    LaunchedEffect(notice.id) { undoLifecycle.finishExpiry(notice.id) }
                } else UndoNoticeHost(
                    notice = notice,
                    onUndo = { undoLifecycle.undo(notice.id) },
                    onDismiss = { undoLifecycle.dismiss(notice.id) },
                    onExpiryFinished = { undoLifecycle.finishExpiry(notice.id) },
                    reducedMotion = reducedMotion,
                    modifier = Modifier.align(Alignment.BottomCenter).then(
                        if (dockUndo != null) Modifier else Modifier.padding(horizontal = 16.dp, vertical = feedbackBottom)
                    ),
                    compact = dockUndo != null,
                )
            }
        }

        FocusMode(focused, activityRepository) {
            dayViewModel.refreshAfterTaskCompletion()
            battlePlanViewModel.refreshAfterTaskCompletion()
        }
        if (appResumed && (focused || route == AppRoutes.DayPattern) && !menuOpen &&
            !dayState.sheetOpen && undoNotice == null && snackbarHostState.currentSnackbarData == null) {
            currentActivity.syncNoticeId?.let { id ->
                com.timebox.android.ui.day.ActivitySyncNotice(
                    activityRepository, id, Modifier.align(Alignment.BottomCenter)
                        .padding(horizontal = 16.dp).padding(bottom = feedbackBottom)
                )
            }
        }
        if (unlocked) key(commandServer) {
            CommandActivity(assistant, ambient, commandServer, assistantState, ambientState,
                visible = !showingNotifications && !focused && !menuOpen && !shortcutEditorOpen && !composing && !isImeVisible &&
                    !editing && speech.status == null && !dayState.sheetOpen && !dayState.isPlanningMode,
                inlineRun = assistantNotice?.assistantRunId ?: exchange?.runId,
                modifier = Modifier.align(Alignment.BottomEnd).padding(horizontal = 16.dp).padding(bottom = feedbackBottom),
                onRefresh = { dayViewModel.refreshAfterTaskCompletion(); battlePlanViewModel.refreshAfterTaskCompletion() },
                onView = { item ->
                    val date = item.date
                    val thread = item.thread
                    when {
                        date != null || item.quick -> openAssistantPage(AssistantNavigation(AssistantPage.day, date))
                        item.ambient -> {
                            ambient.restoreAmbientConversation()
                            ambientOriginRun = item.id
                            ambientOrigin = origin()
                            dismissedVoiceRun = null
                            expanded = true
                        }
                        thread != null -> assistant.restoreHandoff(thread, commandServer) { opened ->
                            if (opened) navigateFromAssistant(AppRoutes.Assistant, automatic = false, singleTop = true)
                        }
                    }
                })
        }
        if (menuVisible && showNavigation) {
            NavigationMenu(route, menuName ?: "Timebox", shortcuts,
                onClose = { menuOpen = false }, onSelect = { selectDestination(it) },
                onEdit = { menuOpen = false; shortcutEditorOpen = true },
                open = menuOpen, progress = menuProgress, assistant = dockAction)
        }
        if (shortcutEditorOpen && !focused) {
            val pins = shortcuts
            NavigationShortcutEditor(pins, onBack = { shortcutEditorOpen = false },
                onChange = {
                    shortcutFailure = null
                    val layout = if (workoutsEnabled) it else it.retainDisabledWorkout(storedShortcutOrder)
                    shortcutChanges.update(layout.encode())
                    shortcutEditorOpen = false
                })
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
        AppRoutes.AppActivity -> "App Activity"
        AppRoutes.Habits -> "Habits"
        AppRoutes.TimeGoals -> "Time Goals"
        AppRoutes.Review -> "Change History"
        AppRoutes.TaskChangeHistoryPattern -> "Task change history"
        AppRoutes.BattlePlan -> "Tasks"
        AppRoutes.TaskDetailPattern -> "Task details"
        AppRoutes.Recurring -> "Recurring Tasks"
        AppRoutes.RecurringNew -> "New recurrence"
        AppRoutes.RecurringDetailPattern -> "Template details"
        AppRoutes.RecurringEditPattern -> "Edit recurrence"
        AppRoutes.Types -> "Task Types"
        AppRoutes.Assistant -> "Conversations"
        AppRoutes.Settings -> "Settings"
        AppRoutes.WorkoutPlugins -> "Plugins"
        AppRoutes.ThemePreview -> "Theme preview"
        else -> "Timebox"
    }
