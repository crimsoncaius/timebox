package com.timebox.android.ui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.createSavedStateHandle
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import com.timebox.android.AccountPlanner
import com.timebox.android.TimeboxApplication
import com.timebox.android.data.AccountStorage
import com.timebox.android.data.AppPreferences
import com.timebox.android.data.TimeboxRepository
import com.timebox.android.ui.chronicle.ChronicleViewModel
import com.timebox.android.ui.battleplan.BattlePlanViewModel
import com.timebox.android.ui.battleplan.RecurringEditorViewModel
import com.timebox.android.ui.battleplan.RecurringViewModel
import com.timebox.android.ui.battleplan.TaskDetailViewModel
import com.timebox.android.ui.day.DayViewModel
import com.timebox.android.ui.planning.PlanningSession
import com.timebox.android.ui.planning.RepositoryPlanningSessionTransport
import com.timebox.android.ui.readiness.ReadyToPlanCoordinator
import com.timebox.android.ui.settings.SettingsViewModel
import com.timebox.android.ui.taskcompletion.TaskCompletion
import com.timebox.android.ui.undo.UndoLifecycle
import com.timebox.android.ui.types.TypesViewModel

internal val LocalAccountPlanner = staticCompositionLocalOf<AccountPlanner?> { null }

@Composable
fun rememberRepository(): TimeboxRepository {
    val context = LocalContext.current
    return LocalAccountPlanner.current?.repository ?: (context.applicationContext as TimeboxApplication).repository
}

@Composable
fun rememberTaskCompletion(): TaskCompletion {
    val context = LocalContext.current
    return LocalAccountPlanner.current?.taskCompletion ?: (context.applicationContext as TimeboxApplication).taskCompletion
}

@Composable
internal fun rememberPlannerPreferences(): AppPreferences {
    val context = LocalContext.current.applicationContext
    return LocalAccountPlanner.current?.preferences ?: remember(context) { AppPreferences(context) }
}

@Composable
internal fun plannerActivityRepository(): com.timebox.android.data.ActivityRepository =
    LocalAccountPlanner.current?.activityRepository ?: (LocalContext.current.applicationContext as TimeboxApplication).activityRepository

@Composable
internal fun plannerFocusController(): com.timebox.android.ui.focus.FocusController =
    LocalAccountPlanner.current?.focusController ?: (LocalContext.current.applicationContext as TimeboxApplication).focusController

@Composable
internal fun plannerUndoLifecycle(): UndoLifecycle =
    LocalAccountPlanner.current?.undoLifecycle ?: (LocalContext.current.applicationContext as TimeboxApplication).undoLifecycle

@Composable
internal fun plannerTrackingHandoff(): com.timebox.android.ui.day.TrackingHandoff? =
    LocalAccountPlanner.current?.trackingHandoff ?: (LocalContext.current.applicationContext as? TimeboxApplication)?.trackingHandoff

/** One factory for every screen; each initializer only fires for its own class. */
fun timeboxViewModelFactory(
    repository: TimeboxRepository,
    taskCompletion: TaskCompletion,
    readinessCoordinator: ReadyToPlanCoordinator,
    activityRepository: com.timebox.android.data.ActivityRepository? = null,
    undoLifecycle: UndoLifecycle? = null,
): ViewModelProvider.Factory = timeboxViewModelFactory(
    repository, taskCompletion, readinessCoordinator, activityRepository, undoLifecycle, null,
)

internal fun timeboxViewModelFactory(
    repository: TimeboxRepository,
    taskCompletion: TaskCompletion,
    readinessCoordinator: ReadyToPlanCoordinator,
    activityRepository: com.timebox.android.data.ActivityRepository?,
    undoLifecycle: UndoLifecycle?,
    accountStorage: AccountStorage?,
): ViewModelProvider.Factory =
    viewModelFactory {
        initializer {
            DayViewModel(
                repository,
                taskCompletion = taskCompletion,
                planningSession = PlanningSession(
                    RepositoryPlanningSessionTransport(repository, readinessCoordinator),
                ),
                readinessCoordinator = readinessCoordinator,
                activityRepository = activityRepository,
                injectedUndoLifecycle = undoLifecycle,
            )
        }
        initializer { ChronicleViewModel(repository) }
        initializer { TypesViewModel(repository) }
        initializer { SettingsViewModel(repository) }
        initializer {
            BattlePlanViewModel(
                repository,
                taskCompletion,
                if (accountStorage == null) createSavedStateHandle() else SavedStateHandle(),
                readinessCoordinator = readinessCoordinator,
                injectedUndoLifecycle = undoLifecycle,
                draftStorage = accountStorage?.composerDraft,
            )
        }
        initializer {
            TaskDetailViewModel(
                repository,
                taskCompletion,
                if (accountStorage == null) createSavedStateHandle() else SavedStateHandle(),
                readinessCoordinator,
                draftStorage = accountStorage?.taskDetailDraft,
            )
        }
        initializer { RecurringViewModel(repository) }
        initializer { RecurringEditorViewModel(repository, readinessCoordinator) }
    }
