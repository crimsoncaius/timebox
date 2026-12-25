package com.timebox.android.ui

import androidx.compose.animation.*
import androidx.compose.animation.core.*
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.foundation.background
import androidx.navigation.NamedNavArgument
import androidx.navigation.NavDeepLink
import com.timebox.android.BuildConfig
import androidx.navigation.NavBackStackEntry
import com.timebox.android.ui.components.HideNavigate
import com.timebox.android.ui.components.TimeboxTopBar
import com.timebox.android.ui.theme.TimeboxTheme
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.ListItem
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.State
import androidx.compose.runtime.remember
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.flowWithLifecycle
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.dismiss
import androidx.compose.ui.semantics.paneTitle
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.navigation.NavGraphBuilder
import androidx.navigation.NavHostController
import androidx.navigation.NavType
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.dialog
import androidx.navigation.navArgument
import androidx.navigation.navDeepLink
import com.timebox.android.data.ActivityRepository
import com.timebox.android.TimeboxApplication
import com.timebox.android.ui.assistant.AssistantReviewScreen
import com.timebox.android.data.Lane
import com.timebox.android.data.TaskCollection
import com.timebox.android.data.TaskStatus
import com.timebox.android.ui.assistant.AssistantScreen
import com.timebox.android.ui.battleplan.BattlePlanComposerActions
import com.timebox.android.ui.battleplan.BattlePlanFilterActions
import com.timebox.android.ui.battleplan.BattlePlanProjectActions
import com.timebox.android.ui.battleplan.BattlePlanRemovalActions
import com.timebox.android.ui.battleplan.BattlePlanScreen
import com.timebox.android.ui.battleplan.BattlePlanTaskActions
import com.timebox.android.ui.undo.UndoLifecycle
import com.timebox.android.ui.undo.UndoNoticeHost
import com.timebox.android.ui.battleplan.BattlePlanViewModel
import com.timebox.android.ui.battleplan.RecurringEditorViewModel
import com.timebox.android.ui.battleplan.RecurringScreen
import com.timebox.android.ui.battleplan.RecurringViewModel
import com.timebox.android.ui.battleplan.RoutineScreen
import com.timebox.android.ui.battleplan.TaskDetailScreen
import com.timebox.android.ui.battleplan.TaskDetailViewModel
import com.timebox.android.ui.chronicle.ChronicleView
import com.timebox.android.ui.chronicle.ChronicleScreen
import com.timebox.android.ui.chronicle.ChronicleViewModel
import com.timebox.android.ui.chronicle.TrendsScreen
import com.timebox.android.ui.chronicle.AppActivityScreen
import com.timebox.android.ui.chronicle.HabitsScreen
import com.timebox.android.ui.chronicle.TimeGoalsViewModel
import com.timebox.android.ui.chronicle.TimeGoalsScreen
import com.timebox.android.ui.chronicle.HabitsViewModel
import com.timebox.android.ui.components.TransientFeedback
import com.timebox.android.ui.day.DayScreen
import com.timebox.android.ui.day.DayViewModel
import com.timebox.android.ui.settings.SettingsScreen
import com.timebox.android.ui.settings.SettingsViewModel
import com.timebox.android.ui.theme.ThemePreviewScreen
import com.timebox.android.ui.types.TypesScreen
import com.timebox.android.ui.types.TypesViewModel
import com.timebox.android.ui.workouts.LocalWorkoutStore
import com.timebox.android.ui.workouts.LocalWorkouts
import com.timebox.android.ui.workouts.WorkoutScreen
import com.timebox.android.ui.workouts.WorkoutSettingsPane
import java.time.LocalDate
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch

/** App-owned models retain their scope across destination changes. */
internal class TimeboxScreenModels(
    val dayViewModel: DayViewModel,
    val chronicleViewModel: ChronicleViewModel,
    val typesViewModel: TypesViewModel,
    val settingsViewModel: SettingsViewModel,
    val battlePlanViewModel: BattlePlanViewModel,
    val taskDetailViewModel: TaskDetailViewModel,
    val recurringViewModel: RecurringViewModel,
    val recurringEditorViewModel: RecurringEditorViewModel,
    val habitsViewModel: HabitsViewModel,
    val goalsViewModel: TimeGoalsViewModel,
)

// Entry IDs distinguish a single automatic push from Back, a later visit, or a new date on Day.
internal data class AgentTransition(val from: String, val to: String) {
    fun matches(source: String, target: String) = from == source && to == target
}

internal fun agentTransitionFor(automatic: Boolean, from: String?, to: String?): AgentTransition? =
    if (automatic && from != null && to != null && from != to) AgentTransition(from, to) else null

internal data class TimeboxNavigationOptions(
    val isDark: Boolean,
    val onToggleDark: () -> Unit,
    val notificationsAllowed: Boolean,
    val onRequestNotificationPermission: () -> Unit,
    val onOpenNotificationSettings: () -> Unit,
    val exactAlarmsAllowed: Boolean,
    val onRequestExactAlarms: () -> Unit,
    val reducedMotion: Boolean,
    val shortcutSlide: ShortcutSlide? = null,
    val onSignOut: (() -> Unit)? = null,
    val agentTransition: AgentTransition? = null,
    val onCustomize: () -> Unit = {},
)

/** Mutable collaborators, deliberately without an Immutable/Stable promise.
 * Options use Compose State so retained destination lambdas see permission/theme updates.
 * Screen states are collected inside destinations, never captured as graph-build snapshots.
 */
internal class TimeboxNavigationDependencies(
    val models: TimeboxScreenModels,
    val navController: NavHostController,
    val snackbarHostState: SnackbarHostState,
    val trackingScope: CoroutineScope,
    val activityRepository: ActivityRepository,
    val onEnterFocus: () -> Unit,
    val options: State<TimeboxNavigationOptions>,
    val undoLifecycle: UndoLifecycle,
)

@Composable
internal fun TimeboxNavHost(dependencies: TimeboxNavigationDependencies, startDestination: String) {
    val agentLift = with(LocalDensity.current) { 14.dp.roundToPx() }
    val agentDuration = 240
    NavHost(dependencies.navController, startDestination = startDestination,
        modifier = Modifier.clipToBounds(),
        enterTransition = {
            val options = dependencies.options.value
            val slide = options.shortcutSlide?.takeIf { it.from == initialState.destination.route && it.to == targetState.destination.route }
            when {
                options.reducedMotion -> EnterTransition.None
                options.agentTransition?.matches(initialState.id, targetState.id) == true ->
                    fadeIn(tween(agentDuration)) + slideInVertically(tween(agentDuration)) { agentLift }
                slide != null -> slideInHorizontally(tween(250, easing = FastOutSlowInEasing)) { slide.direction * it }
                else -> fadeIn(tween(220))
            }
        },
        exitTransition = {
            val options = dependencies.options.value
            val slide = options.shortcutSlide?.takeIf { it.from == initialState.destination.route && it.to == targetState.destination.route }
            when {
                options.reducedMotion -> ExitTransition.None
                options.agentTransition?.matches(initialState.id, targetState.id) == true -> fadeOut(tween(agentDuration))
                slide != null -> slideOutHorizontally(tween(250, easing = FastOutSlowInEasing)) { -slide.direction * it }
                else -> fadeOut(tween(220))
            }
        },
    ) {
        dayRoute(dependencies)
        chronicleRoute(dependencies)
        screen(dependencies, AppRoutes.AppActivity) {
            val day = dependencies.models.dayViewModel
            AppActivityScreen(
                onOpenDay = { date, minute, reviewGap ->
                    day.openAppActivity(date, minute, reviewGap)
                    dependencies.navController.navigate(AppRoutes.day(date))
                },
                onCustomize = dependencies.options.value.onCustomize,
            )
        }
        battlePlanRoute(dependencies)
        taskDetailRoute(dependencies)
        recurringRoute(dependencies)
        newRecurringRoute(dependencies)
        recurringDetailRoute(dependencies)
        editRecurringRoute(dependencies)
        typesRoute(dependencies)
        assistantRoute(dependencies)
        reviewRoute(dependencies, AppRoutes.Review)
        reviewRoute(dependencies, AppRoutes.TaskChangeHistoryPattern,
            listOf(navArgument(AppRoutes.TaskIdArg) { type = NavType.IntType }))
        settingsRoute(dependencies)
        workoutsRoutes(dependencies)
        if (!BuildConfig.MULTI_USER) themePreviewRoute(dependencies)
    }
}

private fun NavGraphBuilder.reviewRoute(dependencies: TimeboxNavigationDependencies, route: String,
    arguments: List<NamedNavArgument> = emptyList()) {
    screen(dependencies, route, arguments) { entry ->
        val application = LocalContext.current.applicationContext as TimeboxApplication
        val openQueue by entry.savedStateHandle.getStateFlow(AppRoutes.OpenReviewQueue, false).collectAsState()
        AssistantReviewScreen(
            controller = LocalAccountPlanner.current?.assistant ?: application.assistant,
            onOpenDay = { dependencies.navController.navigate(AppRoutes.day(it)) },
            modifier = Modifier.fillMaxSize(),
            taskId = entry.arguments?.getInt(AppRoutes.TaskIdArg)?.takeIf { it > 0 },
            onQueueOpened = if (openQueue) ({ entry.savedStateHandle[AppRoutes.OpenReviewQueue] = false }) else null,
        )
    }
}

private fun NavGraphBuilder.dayRoute(dependencies: TimeboxNavigationDependencies) {
    with(dependencies) {
        with(models) {
            screen(dependencies,
                AppRoutes.DayPattern,
                deepLinks = if (BuildConfig.MULTI_USER) emptyList() else listOf(navDeepLink { uriPattern = AppRoutes.DayDeepLinkPattern }),
                arguments = listOf(navArgument(AppRoutes.DateArg) {
                    type = NavType.StringType
                    defaultValue = LocalDate.now().toString()
                }, navArgument(AppRoutes.BlockIdArg) {
                    type = NavType.IntType
                    defaultValue = -1
                }),
            ) {
                val dayState by dayViewModel.state.collectAsState()
                DayScreen(
                    state = dayState,
                    // Date changes are state within the mounted Day destination. Replacing
                    // the route here recreated the header and also re-ran Day initialization,
                    // including a duplicate day load and unrelated task refreshes.
                    onNavigateToday = { dayViewModel.goToDate(it, scrollToNow = true) },
                    onDateSettled = { date ->
                        dayViewModel.goToDate(date, scrollToNow = date == dayState.today)
                    },
                    onReadingDateChange = dayViewModel::showDate,
                    onRetry = dayViewModel::retryPage,
                    onTapSlot = dayViewModel::startDraft,
                    onLogGap = dayViewModel::startActualDraft,
                    onAppActivityOpened = dayViewModel::consumeAppActivityRequest,
                    onSelectBlock = dayViewModel::selectBlock,
                    onCommitMove = dayViewModel::moveBlock,
                    onDismissSheet = dayViewModel::closeSheet,
                    onChooseType = dayViewModel::chooseTaskType,
                    onTypeQueryChange = dayViewModel::onTypeQueryChange,
                    onCreateType = dayViewModel::createTaskTypeAndChoose,
                    onNameChange = dayViewModel::onNameChange,
                    onNoteChange = dayViewModel::onNoteChange,
                    onCreateDraft = dayViewModel::createTasklessPlannedDraft,
                    onPlannedTimesInput = dayViewModel::onTimesInput,
                    onSavePlanned = dayViewModel::saveSelected,
                    onGoogleMoveChanged = dayViewModel::googleMoveChanged,
                    onOpenGoogleSettings = {
                        dayViewModel.closeSheet()
                        navController.navigate(AppRoutes.Settings)
                    },
                    onDeleteSelected = dayViewModel::deleteSelected,
                    onRecordPlanned = dayViewModel::recordPlanned,
                    onCancelRecording = dayViewModel::cancelRecordingPreview,
                    onUndoRecording = dayViewModel::undoRecording,
                    onConfirmSelectedTaskCompletion = dayViewModel::completeSelectedTask,
                    onReopenSelectedTask = dayViewModel::reopenSelectedTask,
                    onOpenLinkedTask = { taskId ->
                        dayViewModel.closeSheet()
                        navController.navigate(AppRoutes.taskDetail(taskId))
                    },
                    onSetPlanningMode = dayViewModel::setPlanningMode,
                    onCommitPlanningMode = dayViewModel::commitPlanningSession,
                    onCancelPlanningMode = dayViewModel::cancelPlanningSession,
                    onPlanTask = dayViewModel::planTaskAt,
                    onDropPlanningTask = dayViewModel::dropPlanningTask,
                    onUpdatePlanningDraft = dayViewModel::updatePlanningDraft,
                    onReturnPlanningDraft = dayViewModel::returnPlanningDraft,
                    onArmAccessibleTask = dayViewModel::armAccessiblePlanningTask,
                    onRetryReadyTasks = dayViewModel::refreshReadyToPlan,
                    onEnterFocus = onEnterFocus,
                )
            }
        }
    }
}

private fun NavGraphBuilder.chronicleRoute(dependencies: TimeboxNavigationDependencies) {
    with(dependencies) {
        with(models) {
            mapOf(AppRoutes.Chronicle to ChronicleView.Calendar, AppRoutes.Trends to ChronicleView.Trends,
                AppRoutes.Habits to ChronicleView.Habits, AppRoutes.TimeGoals to ChronicleView.TimeGoals).forEach { (route, view) ->
                screen(dependencies, route) {
                    val chronicleState by chronicleViewModel.state.collectAsState()
                    ChronicleScreen(
                        state = chronicleState.copy(view = view),
                        onPrevMonth = { chronicleViewModel.shiftMonth(-1) },
                        onNextMonth = { chronicleViewModel.shiftMonth(1) },
                        onThisMonth = chronicleViewModel::goToThisMonth,
                        onSelectView = {
                            if (it == ChronicleView.Trends) {
                                if (navController.previousBackStackEntry?.destination?.route == AppRoutes.Trends) navController.popBackStack()
                                else navController.navigate(AppRoutes.Trends)
                            }
                        },
                        onClearHighlights = chronicleViewModel::clearHighlights,
                        trendsContent = {
                            TrendsScreen(
                                chronicleState, chronicleViewModel,
                                onOpenAppActivity = { navController.navigate(AppRoutes.AppActivity) },
                                onOpenDay = { navController.navigate(AppRoutes.day(chronicleState.today)) },
                                onOpenCalendar = { navController.navigate(AppRoutes.Chronicle) },
                            )
                        },
                        timeGoalsContent = {
                            val goalsState by goalsViewModel.state.collectAsState()
                            TimeGoalsScreen(goalsViewModel, goalsState)
                        },
                        habitsContent = {
                            val habitsState by habitsViewModel.state.collectAsState()
                            HabitsScreen(
                                habitsViewModel, habitsState,
                                onCreateRoutine = { recurringEditorViewModel.open(null, newHabit = true) },
                                onOpenRoutine = { navController.navigate(AppRoutes.recurringDetail(it)) },
                            )
                            val editor by recurringEditorViewModel.state.collectAsState()
                            if (editor.creatingHabit) {
                                HideNavigate()
                                RoutineScreen(
                                    editor, recurringEditorViewModel, recurringEditorViewModel::dismissNewHabit,
                                    fromHabits = true,
                                    onTrackExisting = {
                                        recurringEditorViewModel.dismissNewHabit()
                                        habitsViewModel.loadCandidates()
                                    },
                                )
                            }
                        },
                        onOpenDay = { navController.navigate(AppRoutes.day(it)) },
                        onRetry = chronicleViewModel::load,
                    )
                }
            }
        }
    }
}

private fun NavGraphBuilder.battlePlanRoute(dependencies: TimeboxNavigationDependencies) {
    with(dependencies) {
        with(models) {
            screen(dependencies, AppRoutes.BattlePlan) { entry ->
                // The dialog owns Task Detail. Keep receiving sync in the ViewModel,
                // but don't recompose the covered board for each local edit and echo.
                val board = battlePlanViewModel.state
                val sync = LocalAccountPlanner.current?.battlePlanSync
                val visibleBoard = remember(board, entry, sync) {
                    if (sync == null) board else board.flowWithLifecycle(entry.lifecycle, Lifecycle.State.RESUMED)
                }
                val battlePlanState by visibleBoard.collectAsState(initial = board.value)
                val currentOptions by options
                val notificationsAllowed = currentOptions.notificationsAllowed
                val onRequestNotificationPermission = currentOptions.onRequestNotificationPermission
                BattlePlanScreen(
                    state = battlePlanState,
                    onRetry = { battlePlanViewModel.load() },
                    filterActions = BattlePlanFilterActions(
                        selectCollection = battlePlanViewModel::selectCollection,
                        selectScope = battlePlanViewModel::selectScope,
                        selectStatus = battlePlanViewModel::selectStatus,
                        toggleUrgency = battlePlanViewModel::toggleUrgency,
                        toggleImportance = battlePlanViewModel::toggleImportance,
                        toggleTaskType = battlePlanViewModel::toggleTaskType,
                        clearFilters = battlePlanViewModel::clearFilters,
                        setDisplay = battlePlanViewModel::setDisplay,
                    ),
                    taskActions = BattlePlanTaskActions(
                        open = { taskId ->
                            if (sync != null) taskDetailViewModel.load(taskId)
                            navController.navigate(AppRoutes.taskDetail(taskId))
                        },
                        move = battlePlanViewModel::moveTask,
                        drop = battlePlanViewModel::dropTask,
                        setBlocked = battlePlanViewModel::setBlocked,
                        archiveCompleted = battlePlanViewModel::archiveCompleted,
                    ),
                    projectActions = BattlePlanProjectActions(
                        reorder = battlePlanViewModel::reorderProjects,
                        moveTaskTo = battlePlanViewModel::moveProject,
                        create = battlePlanViewModel::startProjectCreation,
                        edit = battlePlanViewModel::editProject,
                        changeName = battlePlanViewModel::setProjectName,
                        save = battlePlanViewModel::saveProject,
                        cancelEditor = battlePlanViewModel::cancelProjectEditor,
                        dismissEditor = battlePlanViewModel::dismissProjectEditor,
                        prepareDelete = battlePlanViewModel::prepareProjectDelete,
                        dismissDelete = battlePlanViewModel::dismissProjectDelete,
                        confirmDelete = battlePlanViewModel::confirmProjectDelete,
                    ),
                    composerActions = BattlePlanComposerActions(
                        show = battlePlanViewModel::setComposerVisible,
                        create = { _, _, _ -> battlePlanViewModel.createTask() },
                        changeDraft = battlePlanViewModel::updateComposerDraft,
                        changeReminderEnabled = battlePlanViewModel::setComposerReminderEnabled,
                        createTaskType = battlePlanViewModel::createComposerTaskType,
                        notificationsAllowed = notificationsAllowed,
                        requestNotificationPermission = onRequestNotificationPermission,
                    ),
                    removalActions = BattlePlanRemovalActions(
                        requestTrash = battlePlanViewModel::requestTrash,
                        dismissTrash = battlePlanViewModel::dismissTrash,
                        confirmTrash = battlePlanViewModel::confirmTrash,
                        restoreArchived = battlePlanViewModel::restoreArchived,
                        restoreTrashed = battlePlanViewModel::restoreTrashed,
                        requestPermanentDelete = battlePlanViewModel::requestPermanentDelete,
                        dismissPermanentDelete = battlePlanViewModel::dismissPermanentDelete,
                        confirmPermanentDelete = battlePlanViewModel::confirmPermanentDelete,
                    ),
                    onOpenRecurring = { navController.navigate(AppRoutes.Recurring) },
                    syncNotice = { com.timebox.android.ui.battleplan.BattlePlanSyncNotice() },
                )
            }
        }
    }
}

private fun NavGraphBuilder.taskDetailRoute(dependencies: TimeboxNavigationDependencies) {
    with(dependencies) {
        with(models) {
            dialog(
                AppRoutes.TaskDetailPattern,
                dialogProperties = androidx.compose.ui.window.DialogProperties(
                    usePlatformDefaultWidth = BuildConfig.BATTLE_PLAN_SYNC, dismissOnBackPress = false, dismissOnClickOutside = false,
                    decorFitsSystemWindows = !BuildConfig.BATTLE_PLAN_SYNC,
                ),
                arguments = listOf(navArgument(AppRoutes.TaskIdArg) { type = NavType.IntType }),
                deepLinks = if (BuildConfig.MULTI_USER) emptyList() else listOf(navDeepLink { uriPattern = AppRoutes.TaskDeepLinkPattern }),
            ) {
                val taskDetailState by taskDetailViewModel.state.collectAsState()
                val currentOptions by options
                val notificationsAllowed = currentOptions.notificationsAllowed
                val onRequestNotificationPermission = currentOptions.onRequestNotificationPermission
                val reducedMotion = currentOptions.reducedMotion
                val taskId = it.arguments?.getInt(AppRoutes.TaskIdArg) ?: return@dialog
                val planner = LocalAccountPlanner.current
                TaskDetailScreen(
                    state = taskDetailState,
                    onTrackTask = if (!taskDetailState.legacyActionsBlocked && taskDetailState.task?.let { it.status != TaskStatus.Completed && it.recurrenceKind != "quota_parent" && (it.parentId == null || it.recurrenceKind == "quota_session") } == true) ({
                        trackingScope.launch {
                            val activity = activityRepository
                            val task = taskDetailViewModel.state.value.task ?: return@launch
                            if (taskDetailViewModel.state.value.legacyActionsBlocked) return@launch
                            val tracked = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
                                planner?.trackBattlePlanTask(task) ?: Result.success(activity.trackTask(task))
                            }
                            val saved = tracked.getOrDefault(false)
                            if (saved) navController.navigate(AppRoutes.today(activity.now(), activity.state.value.snapshot!!.reportingTimezone))
                            else snackbarHostState.showSnackbar(tracked.exceptionOrNull()?.message ?: activity.state.value.error ?: "Could not start tracking")
                        }
                    }) else null,
                    onBack = { navController.popBackStack() },
                    onRetry = { taskDetailViewModel.load(taskId) },
                    onOpenTask = { navController.navigate(AppRoutes.taskDetail(it)) },
                    onTitleChange = taskDetailViewModel::setTitle,
                    onOpenChangeHistory = taskDetailState.task?.id?.takeIf { id ->
                        id > 0 && !taskDetailState.legacyActionsBlocked
                    }?.let { id -> { navController.navigate(AppRoutes.taskChangeHistory(id)) } },
                    onDescriptionChange = taskDetailViewModel::setDescription,
                    onStatusChange = taskDetailViewModel::setStatus,
                    onProjectChange = taskDetailViewModel::setProject,
                    onTaskTypeChange = taskDetailViewModel::setTaskType,
                    onUrgencyChange = taskDetailViewModel::setUrgency,
                    onImportanceChange = taskDetailViewModel::setImportance,
                    onDeadlineModeChange = taskDetailViewModel::setDeadlineMode,
                    onDeadlineDateChange = taskDetailViewModel::setDeadlineDate,
                    onDeadlineTimeChange = taskDetailViewModel::setDeadlineTime,
                    onReminderEnabledChange = { enabled ->
                        if (enabled && !notificationsAllowed) onRequestNotificationPermission()
                        taskDetailViewModel.setReminderEnabled(enabled)
                    },
                    notificationsAllowed = notificationsAllowed,
                    onReminderDateChange = taskDetailViewModel::setReminderDate,
                    onReminderTimeChange = taskDetailViewModel::setReminderTime,
                    onOpenDay = { date, blockId -> navController.navigate(AppRoutes.day(date, blockId)) },
                    onAddSubtask = taskDetailViewModel::addSubtask,
                    onToggleSubtask = taskDetailViewModel::toggleSubtask,
                    onTrashSubtask = taskDetailViewModel::requestSubtaskTrash,
                    onStartSubtaskRename = taskDetailViewModel::startSubtaskRename,
                    onRenameSubtask = taskDetailViewModel::renameSubtask,
                    onDismissSubtaskRename = taskDetailViewModel::dismissSubtaskRename,
                    onDismissSubtaskTrash = taskDetailViewModel::dismissSubtaskTrash,
                    onConfirmSubtaskTrash = taskDetailViewModel::confirmSubtaskTrash,
                    onUndoSubtaskTrash = {},
                    onRequestTrash = taskDetailViewModel::requestTrash,
                    onDismissTrash = taskDetailViewModel::dismissTrash,
                    onConfirmTrash = taskDetailViewModel::confirmTrash,
                    onTrashed = {},
                    onStartEditing = taskDetailViewModel::startEditing,
                    onDiscardChanges = taskDetailViewModel::discardChanges,
                    onUseLatestTask = taskDetailViewModel::useLatestTask,
                    onRestoreRecoveredDraft = taskDetailViewModel::restoreRecoveredDraft,
                    onComplete = taskDetailViewModel::completeTask,
                    onReopen = taskDetailViewModel::reopenTask,
                    onSave = taskDetailViewModel::save,
                    onSaveField = taskDetailViewModel::saveField,
                    onRename = taskDetailViewModel::saveTitle.takeIf { planner?.battlePlanSync != null },
                    onCreateTaskType = taskDetailViewModel::createTaskTypeAndChoose,
                    onRequestNotificationPermission = onRequestNotificationPermission,
                    feedback = {
                        val notice = dependencies.undoLifecycle.notice.collectAsState().value
                        Column {
                            com.timebox.android.ui.battleplan.BattlePlanSyncNotice()
                            SnackbarHost(snackbarHostState, Modifier.padding(horizontal = 16.dp)) { data ->
                                TransientFeedback(data)
                            }
                            notice?.let {
                                UndoNoticeHost(
                                    notice = it,
                                    onUndo = { dependencies.undoLifecycle.undo(it.id) },
                                    onDismiss = { dependencies.undoLifecycle.dismiss(it.id) },
                                    onExpiryFinished = { dependencies.undoLifecycle.finishExpiry(it.id) },
                                    reducedMotion = reducedMotion,
                                    modifier = Modifier.padding(horizontal = 16.dp),
                                )
                            }
                        }
                    },
                )
            }
        }
    }
}

private fun NavGraphBuilder.recurringRoute(dependencies: TimeboxNavigationDependencies) {
    with(dependencies) {
        with(models) {
            screen(dependencies, AppRoutes.Recurring) {
                val recurringState by recurringViewModel.state.collectAsState()
                RecurringScreen(
                    state = recurringState,
                    onRetry = { recurringViewModel.load() },
                    onSelectStatus = recurringViewModel::selectStatus,
                    onNew = { navController.navigate(AppRoutes.RecurringNew) },
                    onOpen = { navController.navigate(AppRoutes.recurringDetail(it)) },
                    onRequestDelete = { recurringViewModel.requestDelete(it) },
                    onDismissDelete = recurringViewModel::dismissDelete,
                    onConfirmDelete = { recurringViewModel.confirmDelete() },
                )
            }
        }
    }
}

private fun NavGraphBuilder.newRecurringRoute(dependencies: TimeboxNavigationDependencies) {
    with(dependencies) {
        with(models) {
            screen(dependencies, AppRoutes.RecurringNew) {
                val recurringEditorState by recurringEditorViewModel.state.collectAsState()
                RoutineScreen(recurringEditorState, recurringEditorViewModel, { navController.popBackStack() })
            }
        }
    }
}

private fun NavGraphBuilder.recurringDetailRoute(dependencies: TimeboxNavigationDependencies) {
    with(dependencies) {
        with(models) {
            screen(dependencies,
                AppRoutes.RecurringDetailPattern,
                arguments = listOf(navArgument(AppRoutes.TemplateIdArg) { type = NavType.IntType }),
            ) { entry ->
                val recurringState by recurringViewModel.state.collectAsState()
                val recurringEditorState by recurringEditorViewModel.state.collectAsState()
                val templateId = entry.arguments?.getInt(AppRoutes.TemplateIdArg) ?: return@screen
                RoutineScreen(
                    recurringEditorState, recurringEditorViewModel, { navController.popBackStack() },
                    fromHabits = navController.previousBackStackEntry?.destination?.route == AppRoutes.Habits,
                    onOpenTask = { navController.navigate(AppRoutes.taskDetail(it)) },
                    lifecycle = recurringState, lifecycleViewModel = recurringViewModel,
                    onOpenDay = { navController.navigate(AppRoutes.day(it)) },
                )
            }
        }
    }
}

private fun NavGraphBuilder.editRecurringRoute(dependencies: TimeboxNavigationDependencies) {
    with(dependencies) {
        with(models) {
            screen(dependencies,
                AppRoutes.RecurringEditPattern,
                arguments = listOf(navArgument(AppRoutes.TemplateIdArg) { type = NavType.IntType }),
            ) { entry ->
                val recurringEditorState by recurringEditorViewModel.state.collectAsState()
                val templateId = entry.arguments?.getInt(AppRoutes.TemplateIdArg) ?: return@screen
                RoutineScreen(recurringEditorState, recurringEditorViewModel, { navController.popBackStack() },
                    onOpenDay = { navController.navigate(AppRoutes.day(it)) })
            }
        }
    }
}

private fun NavGraphBuilder.typesRoute(dependencies: TimeboxNavigationDependencies) {
    with(dependencies) {
        with(models) {
            screen(dependencies, AppRoutes.Types) {
                val typesState by typesViewModel.state.collectAsState()
                TypesScreen(
                    state = typesState,
                    onInputChange = typesViewModel::onInputChange,
                    onAdd = typesViewModel::addType,
                    onToggleBranch = typesViewModel::toggleBranch,
                    onDelete = typesViewModel::deleteType,
                    onConfirmCascade = typesViewModel::confirmCascadeDelete,
                    onMigrateTarget = typesViewModel::setMigrateBlocksTo,
                    onConfirmMigrate = typesViewModel::confirmMigrateDelete,
                    onDismissCascade = typesViewModel::dismissCascadePrompt,
                    onRetry = typesViewModel::load,
                    onRename = typesViewModel::beginRename,
                    onRenameChange = typesViewModel::changeRename,
                    onSaveRename = typesViewModel::saveRename,
                    onConfirmMerge = typesViewModel::confirmMerge,
                    onBackFromMerge = typesViewModel::backFromMerge,
                    onCancelRename = typesViewModel::cancelRename,
                )
            }
        }
    }
}

private fun NavGraphBuilder.assistantRoute(dependencies: TimeboxNavigationDependencies) {
    with(dependencies) {
        with(models) {
            screen(dependencies, AppRoutes.Assistant) {
                AssistantScreen(onOpenTask = { navController.navigate(AppRoutes.taskDetail(it)) }, onOpenDay = { navController.navigate(AppRoutes.day(it)) },
                    onOpenTrends = { start, end ->
                        models.chronicleViewModel.openRange(start, end)
                        navController.navigate(AppRoutes.Trends)
                    })
            }
        }
    }
}

private fun NavGraphBuilder.settingsRoute(dependencies: TimeboxNavigationDependencies) {
    with(dependencies) {
        with(models) {
            screen(dependencies, AppRoutes.Settings) {
                val dayState by dayViewModel.state.collectAsState()
                val settingsState by settingsViewModel.state.collectAsState()
                val currentOptions by options
                val isDark = currentOptions.isDark
                val onToggleDark = currentOptions.onToggleDark
                val notificationsAllowed = currentOptions.notificationsAllowed
                val onRequestNotificationPermission = currentOptions.onRequestNotificationPermission
                val onOpenNotificationSettings = currentOptions.onOpenNotificationSettings
                val exactAlarmsAllowed = currentOptions.exactAlarmsAllowed
                val onRequestExactAlarms = currentOptions.onRequestExactAlarms
                SettingsScreen(
                    state = settingsState,
                    isDark = isDark,
                    onToggleDark = onToggleDark,
                    onDailyReminderChange = settingsViewModel::updateDailyReminder,
                    onPlannedBlockRemindersChange = { next ->
                        if (next.enabled && !settingsState.plannedBlockReminders.enabled && !exactAlarmsAllowed) onRequestExactAlarms()
                        settingsViewModel.updatePlannedBlockReminders(next)
                    },
                    exactAlarmsAllowed = exactAlarmsAllowed,
                    onRequestExactAlarms = onRequestExactAlarms,
                    onBaseUrlChange = settingsViewModel::onBaseUrlChange,
                    onApiKeyChange = settingsViewModel::onApiKeyChange,
                    onReportingZoneChange = settingsViewModel::changeReportingZone,
                    onSaveReportingZone = { settingsViewModel.saveReportingZone { dayViewModel.load(showSpinner = true) } },
                    onSaveConnection = {
                        settingsViewModel.saveConnection { dayViewModel.load(showSpinner = true) }
                    },
                    onTestConnection = settingsViewModel::testConnection,
                    onChatGPTModel = settingsViewModel::selectChatGPTModel,
                    notificationsAllowed = notificationsAllowed,
                    onRequestNotificationPermission = onRequestNotificationPermission,
                    onOpenNotificationSettings = onOpenNotificationSettings,
                    onOpenThemePreview = { navController.navigate(AppRoutes.ThemePreview) },
                    onSignOut = currentOptions.onSignOut,
                    onCustomize = currentOptions.onCustomize,
                    onOpenWorkoutPlugins = LocalWorkoutStore.current?.let {
                        { navController.navigate(AppRoutes.WorkoutPlugins) }
                    },
                )
            }
        }
    }
}

private fun NavGraphBuilder.workoutsRoutes(dependencies: TimeboxNavigationDependencies) {
    val nav = dependencies.navController
    screen(dependencies, AppRoutes.Workouts,
        arguments = listOf(navArgument(AppRoutes.WorkoutIdArg) { type = NavType.StringType; nullable = true; defaultValue = null })) { entry ->
        val store = LocalWorkoutStore.current ?: return@screen
        WorkoutScreen(store, LocalWorkouts.current, entry.arguments?.getString(AppRoutes.WorkoutIdArg),
            onOpenDay = { day, block -> nav.navigate(AppRoutes.day(day, block)) },
            onOpenTypes = { nav.navigate(AppRoutes.Types) },
            onOpenSettings = { nav.navigate(AppRoutes.WorkoutPlugins) },
            onBackToSource = { if (!nav.popBackStack()) nav.navigate(AppRoutes.day(dependencies.models.dayViewModel.state.value.date)) })
    }
    screen(dependencies, AppRoutes.WorkoutPlugins) {
        val store = LocalWorkoutStore.current ?: return@screen
        val state = LocalWorkouts.current
        var open by rememberSaveable { mutableStateOf(false) }
        Column(Modifier.padding(horizontal = 12.dp)) {
            ListItem(
                headlineContent = { Text("Workouts") },
                supportingContent = { Text(if (state.snapshot?.enabled == true) "Enabled" else "Optional plugin") },
                trailingContent = {
                    TextButton(onClick = { open = true }) {
                        Text(if (state.snapshot?.enabled == true) "Manage" else "Set up")
                    }
                },
            )
        }
        if (open) WorkoutSettingsPane(store, state, { open = false }, { nav.navigate(AppRoutes.Types) })
    }
}

private fun NavGraphBuilder.themePreviewRoute(dependencies: TimeboxNavigationDependencies) {
    with(dependencies) {
        with(models) {
            screen(dependencies, AppRoutes.ThemePreview) {
                ThemePreviewScreen(onBack = { navController.popBackStack() })
            }
        }
    }
}

/** Keep shared chrome inside its destination so its heading moves with the page. */
private fun NavGraphBuilder.screen(
    dependencies: TimeboxNavigationDependencies,
    route: String,
    arguments: List<NamedNavArgument> = emptyList(),
    deepLinks: List<NavDeepLink> = emptyList(),
    content: @Composable AnimatedContentScope.(NavBackStackEntry) -> Unit,
) {
    composable(route, arguments = arguments, deepLinks = deepLinks) { entry ->
        Column(Modifier.fillMaxSize().background(TimeboxTheme.colors.bg)) {
            if (route !in listOf(AppRoutes.DayPattern, AppRoutes.Assistant, AppRoutes.RecurringNew,
                    AppRoutes.RecurringEditPattern, AppRoutes.RecurringDetailPattern, AppRoutes.Workouts,
                    AppRoutes.AppActivity)) {
                val chronicle by dependencies.models.chronicleViewModel.state.collectAsState()
                TimeboxTopBar(routeTitle(route, "", formatMonthTitle(chronicle.monthStart)))
                if (route in listOf(AppRoutes.BattlePlan, AppRoutes.Recurring, AppRoutes.TimeGoals)) {
                    com.timebox.android.ui.components.Hairline()
                }
            }
            Box(Modifier.weight(1f)) { content(entry) }
        }
    }
}
