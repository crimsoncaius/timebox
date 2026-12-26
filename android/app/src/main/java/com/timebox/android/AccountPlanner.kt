package com.timebox.android

import androidx.compose.runtime.saveable.SaveableStateRegistry
import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.emptyPreferences
import androidx.lifecycle.ViewModelStore
import androidx.lifecycle.ViewModelStoreOwner
import com.timebox.android.auth.AccountLease
import com.timebox.android.data.ActivityRepository
import com.timebox.android.data.AppPreferences
import com.timebox.android.data.AssistantTaskJournal
import com.timebox.android.data.BattlePlanSync
import com.timebox.android.data.BattleTask
import com.timebox.android.data.plannerAccountStorage
import com.timebox.android.quicktracking.QuickTrackingController
import com.timebox.android.quicktracking.QuickTrackingSpeech
import com.timebox.android.quicktracking.VoiceAssistantRequest
import com.timebox.android.ui.assistant.AssistantController
import com.timebox.android.ui.assistant.AssistantConversationSelection
import com.timebox.android.ui.assistant.HttpAssistantTransport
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
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

internal class AccountPlanner(context: TimeboxApplication, val lease: AccountLease) : ViewModelStoreOwner, AutoCloseable {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    override val viewModelStore = ViewModelStore()
    private var savedUi: Map<String, List<Any?>>? = null

    fun restoreUi() = SaveableStateRegistry(savedUi) { true }.also { savedUi = null }

    fun saveUi(registry: SaveableStateRegistry) {
        savedUi = registry.performSave()
    }

    val storage = context.plannerAccountStorage(lease.accountId)
    private val sessionPreferences = SessionPreferences()
    val preferences = AppPreferences(context, sessionPreferences, storage.partition)
    val voiceSettings get() = preferences.readSettings(sessionPreferences.data.value)
    val chatGPT = com.timebox.android.auth.ChatGPTConnection(storage.chatGPT) { lease.active }
    val repository = TimeboxRepository(preferences, lease.client)
    val workouts = com.timebox.android.data.workouts.WorkoutStore(
        repository::getWorkouts, repository::changeWorkouts, storage.workouts, storage.legacyWorkoutCommand,
    )
    val activityRepository = ActivityRepository(RepositoryActivityTransport(repository), storage.activity, retainSnapshot = false)
    val taskCompletion = TaskCompletion(RepositoryTaskCompletionTransport(repository))
    val readinessCoordinator = createReadyToPlanCoordinator(repository, scope)
    val undoLifecycle = UndoLifecycle(scope)
    val trackingHandoff = TrackingHandoff()
    private val taskJournal = AssistantTaskJournal(storage.assistantTasks)
    val battlePlanSync = if (BuildConfig.BATTLE_PLAN_SYNC) {
        BattlePlanSync(storage.battlePlan, repository.accountApi, taskJournal, storage.partition,
            { lease.active }, BuildConfig.BATTLE_PLAN_WRITES)
    } else null
    private val recovery = context.createTaskRecovery(scope, taskJournal, repository, activityRepository, readinessCoordinator) {
        HttpAssistantTransport(repository.settings.first(), accountClient = lease.client).also { it.plan = chatGPT }
    }
    val localCommands = com.timebox.android.ui.assistant.LocalCommands(storage.localCommands, { lease.active && runCatching { chatGPT.status().model == null }.getOrDefault(false) }) { pcm ->
        val settings = voiceSettings
        check(lease.active && settings.cloudTranscription && settings.canUploadVoice())
        HttpAssistantTransport(settings, accountClient = lease.client).transcribe(pcm, emptyList(), retained = true)
    }
    private fun assistantController(selection: AssistantConversationSelection? = null, ambient: Boolean = false) =
        AssistantController(scope, recovery, selection, ambient, isCurrentServer = { lease.active && it == storage.partition }) {
            HttpAssistantTransport(repository.settings.first(), accountClient = lease.client).also { it.plan = chatGPT }
        }.also { it.local = localCommands }
    val assistant = assistantController(object : AssistantConversationSelection {
        private var selected: String? = null
        override fun read(server: String) = selected
        override fun write(server: String, conversation: String?) { selected = conversation }
    })
    val ambientAssistant = assistantController(ambient = true)
    val assistantVoiceRequests = MutableStateFlow(emptyList<VoiceAssistantRequest>())
    val reviewRequested = MutableStateFlow(false)
    val quickTracking = QuickTrackingController(context, repository, activityRepository, storage.quickFailures) {
        HttpAssistantTransport(it, accountClient = lease.client).also { transport -> transport.plan = chatGPT }
    }.also { it.local = localCommands }
    val quickSpeech = QuickTrackingSpeech(context, quickTracking, this)
    init {
        repository.assistantTaskJournal = taskJournal
        repository.battlePlanSync = battlePlanSync
        repository.trackingState = { activityRepository.state.value }
        battlePlanSync?.let { sync ->
            taskJournal.localBattlePlanBlocked = sync::blocksLegacy
            scope.launch { sync.restore() }
        }
        activityRepository.taskRecoveryBlocked = { taskJournal.trackingBlocked(storage.partition) }
        readinessCoordinator.taskRecoveryBlocked = { taskJournal.blocked(storage.partition, listOf(it)) }
        battlePlanSync?.let { sync -> readinessCoordinator.battlePlanWriteBlocked = { sync.blocksLegacy(listOf(it)) } }
        scope.launch {
            trackingHandoff.applied.collect { (proposal, record) ->
                assistant.proposalApplied(proposal, record, record.source)
                ambientAssistant.proposalApplied(proposal, record, record.source)
            }
        }
        scope.launch {
            activityRepository.undoneOperations.collect {
                assistant.operationUndone(it)
                ambientAssistant.operationUndone(it)
            }
        }
        recovery.foreground()
    }
    val focusController = FocusController(object : FocusStorage {
        override fun active() = false
        override fun wake() = true
        override fun save(active: Boolean, wake: Boolean) = Unit
    })

    suspend fun trackBattlePlanTask(task: BattleTask): Result<Boolean> = try {
        Result.success(if (battlePlanSync == null) activityRepository.trackTask(task) else {
            taskJournal.write(storage.partition, listOf(task.id, 0)) { activityRepository.trackTask(task) }
        })
    } catch (error: IllegalStateException) {
        Result.failure(error)
    }

    override fun close() {
        savedUi = null
        quickSpeech.cancel()
        quickTracking.close()
        scope.cancel()
        viewModelStore.clear()
        storage.close()
    }
}

internal class SessionPreferences : DataStore<Preferences> {
    private val values = MutableStateFlow(emptyPreferences())
    private val writer = Mutex()
    override val data = values.asStateFlow()

    override suspend fun updateData(transform: suspend (Preferences) -> Preferences): Preferences = writer.withLock {
        transform(values.value).also { values.value = it.toPreferences() }
    }
}
