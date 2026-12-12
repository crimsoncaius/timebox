package com.timebox.android

import android.content.Context
import androidx.compose.runtime.saveable.SaveableStateRegistry
import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.emptyPreferences
import androidx.lifecycle.ViewModelStore
import androidx.lifecycle.ViewModelStoreOwner
import com.timebox.android.auth.AccountLease
import com.timebox.android.data.AccountStorage
import com.timebox.android.data.ActivityRepository
import com.timebox.android.data.AppPreferences
import com.timebox.android.data.RepositoryActivityTransport
import com.timebox.android.data.TimeboxRepository
import com.timebox.android.ui.day.TrackingHandoff
import com.timebox.android.ui.focus.FocusController
import com.timebox.android.ui.focus.FocusStorage
import com.timebox.android.ui.readiness.createReadyToPlanCoordinator
import com.timebox.android.ui.taskcompletion.RepositoryTaskCompletionTransport
import com.timebox.android.ui.taskcompletion.TaskCompletion
import com.timebox.android.ui.undo.UndoLifecycle
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

internal class AccountPlanner(context: Context, val lease: AccountLease) : ViewModelStoreOwner, AutoCloseable {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    override val viewModelStore = ViewModelStore()
    private var savedUi: Map<String, List<Any?>>? = null

    fun restoreUi() = SaveableStateRegistry(savedUi) { true }.also { savedUi = null }

    fun saveUi(registry: SaveableStateRegistry) {
        savedUi = registry.performSave()
    }

    val storage = AccountStorage(context, "${BuildConfig.SUPABASE_PROJECT}:${BuildConfig.DEFAULT_BASE_URL}", lease.accountId)
    val preferences = AppPreferences(context, SessionPreferences())
    val repository = TimeboxRepository(preferences, lease.client)
    val activityRepository = ActivityRepository(RepositoryActivityTransport(repository), storage.activity, retainSnapshot = false)
    val taskCompletion = TaskCompletion(RepositoryTaskCompletionTransport(repository))
    val readinessCoordinator = createReadyToPlanCoordinator(repository, scope)
    val undoLifecycle = UndoLifecycle(scope)
    val trackingHandoff = TrackingHandoff()
    val focusController = FocusController(object : FocusStorage {
        override fun active() = false
        override fun wake() = true
        override fun save(active: Boolean, wake: Boolean) = Unit
    })

    override fun close() {
        savedUi = null
        scope.cancel()
        viewModelStore.clear()
        storage.close()
    }
}

private class SessionPreferences : DataStore<Preferences> {
    private val values = MutableStateFlow(emptyPreferences())
    private val writer = Mutex()
    override val data = values.asStateFlow()

    override suspend fun updateData(transform: suspend (Preferences) -> Preferences): Preferences = writer.withLock {
        transform(values.value).also { values.value = it.toPreferences() }
    }
}
