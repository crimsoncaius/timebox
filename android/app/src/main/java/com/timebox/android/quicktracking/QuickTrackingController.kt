package com.timebox.android.quicktracking

import android.content.Context
import android.os.Build
import android.view.accessibility.AccessibilityManager
import com.timebox.android.BuildConfig
import com.timebox.android.data.*
import com.timebox.android.data.remote.ActivityKind
import com.timebox.android.data.remote.ActivitySnapshotDto
import com.timebox.android.data.remote.ApiFactory
import com.timebox.android.data.remote.TaskTypeDto
import com.timebox.android.ui.assistant.HttpAssistantTransport
import com.timebox.android.ui.assistant.AssistantStep
import com.timebox.android.ui.assistant.ReviewRejectedException
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.*
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.*
import java.time.Instant
import java.util.UUID

data class QuickTypeOffer(
    val requestId: String, val selected: TaskTypeDto, val choices: List<TaskTypeDto>,
) {
    val action get() = if (selected.name == "unspecified") "Add type" else "Change type"
}

internal fun TaskTypeDto.quickLabel() = if (name == "unspecified") "No Task Type" else name

data class QuickCaptureState(
    val text: String = "", val busy: Boolean = false, val message: String? = null, val saved: Boolean = false,
    val recorded: Boolean = false, val failureId: String? = null, val undoId: String? = null,
    val undoIsHabit: Boolean = false, val undoFeedback: Boolean = false,
    val assistantRequest: VoiceAssistantRequest? = null,
    val canStop: Boolean = false,
    val steps: List<AssistantStep> = emptyList(),
    val typeOffer: QuickTypeOffer? = null,
    val typeError: String? = null,
)

data class VoiceAssistantRequest(
    val text: String,
    val endpoint: String,
    val directInternal: Boolean = true,
    val handoffRunId: String = UUID.randomUUID().toString(),
    val quickRequestId: String? = null,
) {
    companion object {
        fun handoff(text: String, endpoint: String, requestId: String) = VoiceAssistantRequest(
            text, endpoint, directInternal = false,
            handoffRunId = UUID.nameUUIDFromBytes("timebox:quick-handoff:$requestId".toByteArray(Charsets.UTF_8)).toString(),
            quickRequestId = requestId,
        )
    }
}

internal fun needsQuickConfirmation(result: QuickInterpretation, snapshot: ActivitySnapshotDto, kind: ActivityKind?, alwaysConfirm: Boolean): Boolean {
    if (kind == null) return false
    if (alwaysConfirm || kind !in setOf(ActivityKind.Start, ActivityKind.Switch, ActivityKind.Stop) ||
        result.timing != "now" || result.effectiveEnd != null || result.taskId != null) return true
    val at = Instant.parse(result.effectiveAt)
    return at != Instant.parse(result.receivedAt) || snapshot.records.any { record ->
        record.endAt?.let { Instant.parse(it) > at } ?: (Instant.parse(record.startAt) > at)
    }
}

private val askAssistant = Regex("^ask (?:timebox|the assistant)\\b[\\s,:]*", RegexOption.IGNORE_CASE)

internal fun explicitAssistantRequest(text: String): String? {
    val request = text.trim()
    val prefix = askAssistant.find(request) ?: return null
    return request.substring(prefix.range.last + 1).trim()
}

/** Save before submission. Uploading history and diagnostics never executes a command. */
class QuickTrackingController(context: Context, private val repository: TimeboxRepository, private val activity: ActivityRepository,
    private val accountHistory: ActivityStorage? = null,
    private val transport: (AppSettings) -> com.timebox.android.ui.assistant.AssistantTransport = { HttpAssistantTransport(it) }) {
    internal var local: com.timebox.android.ui.assistant.LocalCommands? = null
    private val applicationContext = context.applicationContext
    private val accessibility = context.getSystemService(AccessibilityManager::class.java)
    val undoTimeoutMillis: Long
        get() = if (Build.VERSION.SDK_INT >= 29) accessibility?.getRecommendedTimeoutMillis(
            8_000, AccessibilityManager.FLAG_CONTENT_TEXT or AccessibilityManager.FLAG_CONTENT_CONTROLS,
        )?.toLong() ?: 8_000 else 8_000
    private val preferences by lazy { context.getSharedPreferences("quick-tracking-failures", Context.MODE_PRIVATE) }
    private val legacy by lazy { context.getSharedPreferences("quick-tracking-draft", Context.MODE_PRIVATE) }
    private val json = ApiFactory.json
    private val installationFile = java.io.File(context.noBackupFilesDir, "quick-tracking-installation" +
        if (accountHistory != null) "-${repository.accountPartition}" else "")
    private val deviceId = if (installationFile.exists()) installationFile.readText() else UUID.randomUUID().toString().also { installationFile.writeText(it) }
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private val loaded = runCatching {
        val saved = if (accountHistory != null) accountHistory.load() else preferences.getString("entries", null)
        json.decodeFromString<List<QuickFailure>>(saved ?: "[]")
    }
    val historyUnavailable = loaded.isFailure
    private val mutableFailures = MutableStateFlow(loaded.getOrDefault(emptyList()))
    val failures = mutableFailures.asStateFlow()
    private val mutableState = MutableStateFlow(QuickCaptureState())
    val state = mutableState.asStateFlow()
    private val mutablePreview = MutableStateFlow<QuickRetryPreview?>(null)
    val preview = mutablePreview.asStateFlow()
    private val mutableEndpoint = MutableStateFlow("")
    val endpoint = mutableEndpoint.asStateFlow()
    private var active: String? = null
    private var running: Job? = null
    private var replacement: String? = null
    private var syncing = false
    fun close() { scope.cancel() }

    init {
        scope.launch {
            repository.settings.collect { settings ->
                val identity = settings.assistantIdentity()
                if (mutableEndpoint.value.isNotEmpty() && mutableEndpoint.value != identity) {
                    stop()
                    cancelPreview()
                    if (state.value.typeOffer != null) mutableState.value = QuickCaptureState() else edit("")
                }
                mutableEndpoint.value = identity
                if (accountHistory == null && legacy.contains("text")) {
                    save(QuickFailure(endpoint = legacy.getString("endpoint", "").orEmpty(), deviceId = deviceId,
                        command = legacy.getString("text", null), occurredAt = Instant.EPOCH.toString(),
                        requestIds = listOfNotNull(legacy.getString("request", null)), reason = "An earlier command needs checking. Its original time is unavailable; use Day to correct it."))
                    legacy.edit().clear().commit()
                }
            }
        }
        scope.launch {
            while (isActive) {
                try { synchronize() } catch (cancelled: CancellationException) { throw cancelled } catch (_: Exception) { /* Retain the queue. */ }
                delay(15_000)
            }
        }
    }

    private fun save(record: QuickFailure) {
        check(!historyUnavailable) { "Saved command history could not be read. It has been retained on this device; check Day before repeating commands." }
        val next = failures.value.filterNot { it.id == record.id } + record
        val saved = json.encodeToString(next)
        if (accountHistory != null) accountHistory.save(saved)
        else check(preferences.edit().putString("entries", saved).commit()) { "Could not retain your command on this device." }
        mutableFailures.value = next
        if (accountHistory != null) return
        if (record.uploadedRevision < record.revision || record.diagnostics.isNotEmpty() || (record.dismissed && !record.dismissalUploaded)) {
            androidx.work.WorkManager.getInstance(applicationContext).enqueueUniqueWork("quick-tracking-diagnostics",
                androidx.work.ExistingWorkPolicy.KEEP,
                androidx.work.OneTimeWorkRequestBuilder<QuickFailureUploadWorker>().setConstraints(
                    androidx.work.Constraints.Builder().setRequiredNetworkType(androidx.work.NetworkType.CONNECTED).build()).build())
        }
    }
    private fun entry(id: String) = failures.value.first { it.id == id }
    fun owns(record: QuickFailure) = record.deviceId == deviceId && record.endpoint == endpoint.value
    private fun update(id: String, change: (QuickFailure) -> QuickFailure) {
        val old = entry(id); save(change(old).copy(revision = old.revision + 1))
    }
    fun edit(text: String) { if (!state.value.busy) mutableState.value = QuickCaptureState(text) }
    fun cancelPreview() { mutablePreview.value = null }
    fun cancelConfirmation() {
        val proposed = preview.value?.takeUnless { it.retry } ?: return
        if (state.value.busy) return
        update(proposed.failureId) { it.copy(status = "information", reason = "Change cancelled.", retryable = false) }
        cancelPreview()
        edit("")
    }
    fun replaceCurrent(): Boolean {
        val id = state.value.failureId ?: return true
        return try { speakAgain(id); true } catch (_: Exception) {
            mutableState.value = state.value.copy(message = "Check whether this command recorded in Review before speaking again.")
            false
        }
    }
    fun speakAgain(id: String) {
        val old = entry(id)
        check(owns(old) && old.status == "failed" && old.requestIds.none(activity::hasQuickOperation)) { "Check this command in Review before speaking again." }
        replacement = id
    }
    fun dismiss(id: String) { update(id) { it.copy(dismissed = true) }; refresh() }
    fun refresh() { scope.launch { try { synchronize() } catch (cancelled: CancellationException) { throw cancelled } catch (_: Exception) { } } }

    private suspend fun create(text: String?, source: String): QuickFailure {
        val identity = repository.settings.first().assistantIdentity()
        val parent = replacement?.let(::entry)
        check(parent == null || parent.endpoint == identity) { "Return to the original server to recover this command." }
        replacement = null
        return if (parent == null) QuickFailure(endpoint = identity, deviceId = deviceId, command = text, source = source, occurredAt = activity.now().toString())
        else parent.copy(command = text, source = source, occurredAt = activity.now().toString(), request = null, result = null,
            status = "uncertain", dismissed = false, dismissalUploaded = false, revision = parent.revision + 1,
            history = parent.history + QuickFailureEvent(parent.occurredAt, parent.command, parent.reason))
    }

    fun captureFailed(reason: String, source: String, error: Throwable = IllegalStateException("Speech capture failed")) {
        scope.launch {
            try {
                val record = create(null, source).copy(status = "failed", reason = reason, stage = "capture")
                save(record.copy(diagnostics = record.diagnostics + diagnostic(error, "capture", null)))
                if (!state.value.busy) mutableState.value = QuickCaptureState(message = reason, failureId = record.id)
            } catch (_: Exception) {
                if (!state.value.busy) mutableState.value = QuickCaptureState(message = "Could not save the capture failure on this device.")
            }
        }
    }
    private fun diagnostic(error: Throwable, stage: String, requestId: String?) =
        quickDiagnostic(error, stage, requestId, BuildConfig.VERSION_NAME, Build.VERSION.RELEASE)

    private fun run(id: String?, text: String = "", canStop: Boolean = false, work: suspend () -> Unit) {
        if (state.value.busy || running != null) return
        mutableState.value = QuickCaptureState(text, busy = true, canStop = canStop)
        active = id
        val job = scope.launch(start = CoroutineStart.LAZY) {
            try { work() }
            catch (cancelled: CancellationException) { throw cancelled }
            catch (error: Exception) {
                currentCoroutineContext().ensureActive()
                mutablePreview.value = null
                try { fail(active, error) } catch (_: Exception) { mutableState.value = QuickCaptureState(message = "Could not retain this failure on the device. Check Day before repeating the command.") }
            }
            finally { active = null; running = null }
        }
        running = job
        job.start()
    }
    fun stop() {
        if (!state.value.canStop) return
        val id = active
        running?.cancel()
        if (id != null) update(id) { it.copy(status = "information", reason = "Request stopped.", retryable = false) }
        mutableState.value = QuickCaptureState(message = "Request stopped.")
    }
    fun submit(text: String, source: String) {
        if (text.isBlank()) return
        run(null, text, canStop = true) {
            if (text.length > 4000) {
                mutableState.value = QuickCaptureState(message = "Use at most 4,000 characters.")
                return@run
            }
            val assistantText = explicitAssistantRequest(text)
            if (assistantText != null) {
                mutableState.value = if (assistantText.isEmpty()) QuickCaptureState(message = "Say what you want to ask the Assistant.")
                    else QuickCaptureState(assistantRequest = VoiceAssistantRequest(assistantText, repository.settings.first().assistantIdentity()))
                return@run
            }
            val record = create(text, source); save(record); active = record.id
            val reference = try { activity.freshQuickReference() }
            catch (cancelled: CancellationException) { throw cancelled }
            catch (e: IllegalStateException) {
                if (local?.quick(record.id, text, record.occurredAt) != true) throw e
                val notice = com.timebox.android.ui.assistant.savedLocally
                update(record.id) { it.copy(status = "information", reason = notice, retryable = false) }
                mutableState.value = QuickCaptureState(message = notice)
                return@run
            }
            update(record.id) { it.copy(occurredAt = reference.toString()) }
            val (result, fingerprint) = interpret(record.id, ambient = true)
            when (result.action) {
                null -> noAction(record.id, result)
                "habit_tick" -> recordHabit(record.id, result)
                else -> apply(record.id, result, fingerprint)
            }
        }
    }

    private class TypeAttempt(val requestId: String, val typeId: Int, val operationId: String, var unconfirmed: Boolean = false)
    private var typeAttempt: TypeAttempt? = null

    private suspend fun checkType(attempt: TypeAttempt) {
        activity.refresh()
        attempt.unconfirmed = activity.state.value.error != null
    }

    /** Returns only once the submitted type is saved. A lost reply is checked against the running recording. */
    private suspend fun saveType(offer: QuickTypeOffer, choice: TaskTypeDto, settings: AppSettings) {
        val earlier = typeAttempt?.takeIf { it.requestId == offer.requestId }
        if (earlier?.unconfirmed == true) {
            checkType(earlier)
            if (earlier.typeId == choice.id && activity.quickTypeSaved(offer.requestId, choice.id)) return
            check(!earlier.unconfirmed || earlier.typeId == choice.id) { "Reconnect to check the earlier type change first." }
        }
        check(!activity.state.value.pending && activity.canUndoQuick(offer.requestId)) { "This recording changed. Check the activity in Day." }
        // A repeated choice reuses its operation. A different one is a new change.
        val attempt = earlier?.takeIf { it.typeId == choice.id }
            ?: TypeAttempt(offer.requestId, choice.id, UUID.randomUUID().toString())
        typeAttempt = attempt
        val reply = try {
            transport(settings).reviewRequest("quick-tracking/${offer.requestId}/type", buildJsonObject {
                put("operation_id", attempt.operationId)
                put("task_type_id", choice.id)
                put("task_type_name", choice.name)
            })
        } catch (error: CancellationException) {
            throw error
        } catch (error: Exception) {
            val rejected = error is ReviewRejectedException && error.status in setOf(400, 404, 409, 422)
            checkType(attempt)
            if (rejected) attempt.unconfirmed = false
            else if (activity.quickTypeSaved(offer.requestId, choice.id)) return
            check(!attempt.unconfirmed) { "Could not confirm the type change. Reconnect and choose the same type to check it." }
            throw error
        }
        activity.refresh()
        val record = reply["record"]?.jsonObject
        check(record?.get("task_type_id")?.jsonPrimitive?.intOrNull == choice.id && record?.get("end_at") == JsonNull) {
            "This recording changed. Check the activity in Day."
        }
    }

    fun changeType(offer: QuickTypeOffer, choice: TaskTypeDto) {
        val saved = state.value
        if (saved.busy || saved.typeOffer != offer || choice.id == offer.selected.id || choice !in offer.choices) return
        val origin = endpoint.value
        mutableState.value = saved.copy(busy = true, typeError = null)
        scope.launch {
            try {
                val settings = repository.settings.first()
                check(settings.assistantIdentity() == origin) { "This recording changed. Check the activity in Day." }
                saveType(offer, choice, settings)
                typeAttempt = null
                if (state.value.typeOffer == offer && endpoint.value == origin)
                    mutableState.value = saved.copy(message = "Tracking · ${choice.quickLabel()}", typeOffer = null, undoId = null)
            } catch (error: CancellationException) {
                throw error
            } catch (error: Exception) {
                if (state.value.typeOffer == offer && endpoint.value == origin)
                    mutableState.value = state.value.copy(busy = false, typeError = error.message ?: "Check the activity in Day.")
            }
        }
    }

    private fun clearUndo(id: String) {
        if (state.value.undoId == id) mutableState.value = state.value.copy(undoId = null, undoIsHabit = false)
    }

    fun undo() {
        val previous = state.value
        val id = previous.undoId ?: return
        if (previous.busy) return
        if (previous.undoIsHabit) {
            mutableState.value = QuickCaptureState(busy = true, message = "Undoing habit tick…", undoFeedback = true)
            scope.launch {
                val result = runCatching {
                    val settings = repository.settings.first()
                    transport(settings).reviewRequest("quick-tracking/$id/undo", buildJsonObject {})
                }
                val message = result.fold(
                    onSuccess = { it["message"]?.jsonPrimitive?.contentOrNull ?: "Habit tick undone." },
                    onFailure = { it.message ?: "Could not undo this Habit tick. Check it in Habits." },
                )
                val feedback = QuickCaptureState(message = message, saved = result.isSuccess, undoFeedback = true)
                mutableState.value = feedback
                delay(undoTimeoutMillis)
                if (state.value === feedback) mutableState.value = QuickCaptureState()
            }
            return
        }
        mutableState.value = QuickCaptureState(busy = true, message = "Undoing activity change…", undoFeedback = true)
        scope.launch {
            val attempt = typeAttempt?.takeIf { it.requestId == id && it.unconfirmed }
            if (attempt != null) {
                checkType(attempt)
                if (attempt.unconfirmed) {
                    mutableState.value = previous.copy(message = "Reconnect to check whether the type change saved, then try Undo again.")
                    delay(undoTimeoutMillis)
                    clearUndo(id)
                    return@launch
                }
            }
            var undoOperation: String? = null
            val result = activity.undoSwitch(id) { undoOperation = it }
            if (result.isSuccess) activity.refresh()
            val changed = undoOperation?.let { activity.state.value.snapshot?.operationOutcomes?.get(it)?.outcome } ==
                com.timebox.android.data.remote.ActivityOutcome.Superseded
            val sync = activity.state.value
            val error = if (changed) "The affected activity changed. Check it in Day." else sync.error.takeUnless { sync.offline && sync.pending }
            val message = result.fold(
                onSuccess = { error ?: if (sync.pending) "Undo saved on this device." else "Activity change undone." },
                onFailure = {
                    val current = activity.state.value.snapshot?.current
                    "Could not undo this change." + (current?.let { " ${it.name ?: it.taskType.name} is running." } ?: "") + " Check the activity in Day."
                },
            )
            val feedback = QuickCaptureState(message = message, saved = result.isSuccess && error == null, undoFeedback = true)
            mutableState.value = feedback
            delay(undoTimeoutMillis)
            if (state.value === feedback) mutableState.value = QuickCaptureState()
        }
    }

    private suspend fun interpret(id: String, ambient: Boolean = false, retryRevision: Int? = null): Pair<QuickInterpretation, String> {
        val settings = repository.settings.first()
        val record = entry(id)
        check(record.endpoint == settings.assistantIdentity()) { "Return to the original server to recover this command." }
        if (!activity.bootstrappedThisRun) activity.refresh()
        checkNotNull(activity.state.value.snapshot) { "Connect once to initialize Activity Tracking, then retry." }
        val fingerprint = activity.quickFingerprint()
        record.result?.let { return it to fingerprint }
        val current = activity.state.value.snapshot?.current
        val owner = if (record.request == null && current == null && record.command != null) {
            PhoneQuickOwner.predict(applicationContext, record.command)
        } else null
        currentCoroutineContext().ensureActive()
        val request = record.request ?: buildJsonObject {
            if (owner != null) put("quick_owner_v1", owner)
            put("request_id", UUID.randomUUID().toString()); put("attempt_id", id)
            put("device_id", deviceId)
            put("message", record.command); put("source", record.source); put("reference_at", record.occurredAt)
            put("allow_assistant", true)
            if (ambient) {
                put("ambient_v1", true)
                if (settings.allowAmbientTracking) put("quick_habits_v1", true)
            }
            current?.let { current ->
                putJsonObject("current") { put("task_type_id", current.taskTypeId); put("name", current.name) }
            }
        }
        val requestId = request.getValue("request_id").jsonPrimitive.content
        update(id) { it.copy(request = request, requestIds = (it.requestIds + requestId).distinct(), stage = "interpretation", status = "uncertain", reason = "Checking command") }
        mutableState.value = state.value.copy(steps = listOf(
            AssistantStep("context", "Checked current activity", true),
            AssistantStep("interpret", "Interpreting request…"),
        ))
        val result = try { transport(settings).interpretQuick(request, retryRevision) }
        catch (e: java.io.IOException) {
            if (e !is java.net.UnknownHostException && e !is java.net.ConnectException) throw e
            if (retryRevision != null || record.command == null || local?.quick(requestId, record.command, record.occurredAt) != true) throw e
            throw IllegalStateException(com.timebox.android.ui.assistant.savedLocally)
        }
        currentCoroutineContext().ensureActive()
        check(repository.settings.first().assistantIdentity() == record.endpoint) { "Return to the original server to recover this command." }
        check(result.requestId == requestId) { "The interpretation did not match this command." }
        update(id) { it.copy(result = result) }
        return result to fingerprint
    }

    private fun noAction(id: String, result: QuickInterpretation) {
        val record = entry(id)
        val message = if (result.assistant) "Continue in Assistant." else result.message
        val information = result.assistant || result.clarification || result.habitResult?.status == "noop" ||
            message == "No tracking change requested."
        update(id) { it.copy(status = if (information) "information" else "failed", reason = message, retryable = false) }
        val command = record.command.orEmpty()
        val request = if (result.assistant && command.isNotBlank()) VoiceAssistantRequest.handoff(command, record.endpoint, result.requestId) else null
        mutableState.value = QuickCaptureState(command, message = message, failureId = if (information) null else id, assistantRequest = request)
    }

    private fun recordHabit(id: String, result: QuickInterpretation) {
        val command = entry(id).command.orEmpty()
        val undoId = result.requestId.takeIf { result.habitResult?.undoAvailable == true }
        val steps = state.value.steps.filter { it.ok == true } + listOf(
            AssistantStep("interpret", "Interpreted request", true),
            AssistantStep("record", "Saved Habit tick", true),
        )
        update(id) { it.copy(stage = "recording", status = "recorded", reason = result.message, retryable = false) }
        mutableState.value = QuickCaptureState(
            command, message = result.message, saved = true, recorded = true,
            undoId = undoId, undoIsHabit = undoId != null, steps = steps,
        )
        if (undoId != null) scope.launch { delay(undoTimeoutMillis); clearUndo(undoId) }
        mutablePreview.value = null
    }
    private suspend fun apply(id: String, result: QuickInterpretation, fingerprint: String, confirmed: Boolean = false) {
        val settings = repository.settings.first()
        check(settings.assistantIdentity() == entry(id).endpoint) { "Return to the original server to recover this command." }
        currentCoroutineContext().ensureActive()
        val ambient = entry(id).request?.get("ambient_v1")?.jsonPrimitive?.booleanOrNull == true
        if (!confirmed && (ambient || settings.alwaysConfirmChanges) && !activity.hasQuickOperation(result.requestId)) {
            check(activity.quickFingerprint() == fingerprint) { "Activity changed while listening. Retry your command." }
            val snapshot = checkNotNull(activity.state.value.snapshot)
            val kind = quickTrackingKind(result, snapshot, activity.now())
            if (needsQuickConfirmation(result, snapshot, kind, !settings.allowAmbientTracking)) {
                prepareReview(id, result, fingerprint, snapshot, retry = false)
                return
            }
        }
        val steps = state.value.steps.filter { it.ok == true } + listOf(
            AssistantStep("interpret", "Interpreted request", true),
            AssistantStep("record", "Updating activity…"),
        )
        mutableState.value = state.value.copy(canStop = false, steps = steps)
        update(id) { it.copy(stage = "recording", status = "uncertain", reason = "Checking whether this was recorded", retryable = false) }
        val before = activity.state.value.snapshot
        val transition = before != null && !activity.hasQuickOperation(result.requestId) &&
            quickTrackingKind(result, before, activity.now()) in setOf(ActivityKind.Start, ActivityKind.Switch)
        val message = activity.applyQuick(result, fingerprint)
        val recorded = activity.hasQuickOperation(result.requestId)
        val pending = recorded && activity.state.value.quickReviews.any { it.interpretation.requestId == result.requestId }
        update(id) { it.copy(status = if (pending) "uncertain" else if (recorded) "recorded" else "information",
            reason = if (pending) "Saved on this device. Waiting to check recording." else message, stage = if (pending) "sync" else it.stage, retryable = false) }
        val undoId = result.requestId.takeIf(activity::canUndoQuick)
        val snapshot = activity.state.value.snapshot
        val selected = snapshot?.taskTypes?.find { it.id == result.taskTypeId }
        val offer = if (transition && !pending && undoId != null && selected != null && snapshot != null)
            QuickTypeOffer(result.requestId, selected, snapshot.taskTypes) else null
        val label = if (transition && recorded && selected != null) {
            "Tracking · ${selected.quickLabel()}" + (if (pending) " · Pending sync" else "")
        } else message
        mutableState.value = QuickCaptureState(entry(id).command.orEmpty(), message = label, saved = true, recorded = recorded,
            undoId = undoId, typeOffer = offer,
            steps = if (recorded) steps.dropLast(1) + AssistantStep("record", "Recorded on this device", true) else emptyList())
        if (undoId != null) scope.launch { delay(undoTimeoutMillis); clearUndo(undoId) }
        mutablePreview.value = null
    }
    private fun fail(id: String?, error: Exception) {
        val reason = error.message ?: "The command could not finish. Try again."
        if (id != null) {
            val old = entry(id)
            val hasOperation = old.requestIds.any(activity::hasQuickOperation)
            val readable = if (hasOperation) "Saved on this device. Waiting to check recording." else reason
            update(id) { it.copy(status = if (hasOperation) "uncertain" else "failed", reason = readable,
                retryable = !hasOperation && it.command != null && it.request != null && reason != com.timebox.android.ui.assistant.savedLocally, diagnostics = it.diagnostics + diagnostic(error, it.stage, it.requestIds.lastOrNull()),
                history = it.history + QuickFailureEvent(Instant.now().toString(), it.command, readable)) }
        }
        mutableState.value = QuickCaptureState(id?.let { entry(it).command }.orEmpty(), message = reason, failureId = id)
    }

    fun retry(id: String) = run(id, entry(id).command.orEmpty()) {
        val record = entry(id)
        check(record.deviceId == deviceId) { "Retry is only available on the originating installation. Use Day to correct the activity." }
        check(record.endpoint == repository.settings.first().assistantIdentity()) { "Return to the original server to recover this command." }
        activity.reconcileTask()
        val shared = transport(repository.settings.first()).reviewRequest("quick-failures", record.report())
        if (record.requestIds.any(activity::hasQuickOperation) || shared["status"]?.jsonPrimitive?.content == "recorded") {
            update(id) { it.copy(status = "recorded", reason = "Already saved. Check the recorded activity.", retryable = false) }
            mutableState.value = QuickCaptureState(message = "Already saved. Check Change History.")
        } else {
            val window = shared["retry_window_seconds"]?.jsonPrimitive?.longOrNull ?: DEFAULT_QUICK_RETRY_WINDOW_SECONDS
            check(!record.expired(activity.now(), activity.state.value.snapshot!!.reportingTimezone, window)) { "This command is too old to retry. Correct the activity in Day." }
            check(record.command != null && record.retryable) { "Speak again to replace this command." }
            val snapshotBefore = checkNotNull(activity.state.value.snapshot)
            val ambient = record.request?.get("ambient_v1")?.jsonPrimitive?.booleanOrNull == true
            val resultInvalid = record.result?.let { it.timezone != snapshotBefore.reportingTimezone ||
                (it.action == "track" && snapshotBefore.taskTypes.none { type -> type.id == it.taskTypeId }) } ?: !ambient
            if (resultInvalid) update(id) { it.copy(request = null, result = null) }
            else update(id) { it.copy(result = it.result?.copy(retryWindowSeconds = window)) }
            val (result, fingerprint) = interpret(id, ambient, retryRevision = record.revision)
            when (result.action) {
                null -> noAction(id, result)
                "habit_tick" -> recordHabit(id, result)
                else -> {
                    val snapshot = checkNotNull(activity.state.value.snapshot)
                    quickTrackingKind(result, snapshot, activity.now())
                    prepareReview(id, result, fingerprint, snapshot, retry = true)
                }
            }
        }
    }
    private fun prepareReview(id: String, result: QuickInterpretation, fingerprint: String, snapshot: ActivitySnapshotDto, retry: Boolean) {
        val title = if (result.action == "stop") {
            val at = Instant.parse(result.effectiveAt)
            val target = snapshot.records.firstOrNull { record ->
                Instant.parse(record.startAt) < at && (record.endAt == null || Instant.parse(record.endAt) >= at)
            } ?: snapshot.current
            if (target == null) "Stop tracking" else "Stop tracking ${activityIdentityText(target.name, target.task?.title, target.taskType.name)}"
        } else {
            val type = snapshot.taskTypes.first { it.id == result.taskTypeId }.name
            val verb = if (result.effectiveEnd == null) "Track" else "Record"
            "$verb ${activityIdentityText(result.blockName, result.task?.title, type)}"
        }
        update(id) { it.copy(status = "failed", reason = "Waiting for confirmation. Review the activity and time.", retryable = true) }
        mutablePreview.value = QuickRetryPreview(id, result, fingerprint, title, retry)
        mutableState.value = QuickCaptureState(entry(id).command.orEmpty(), message = "Confirm the activity change.")
    }
    fun confirmRetry() {
        val proposed = preview.value ?: return
        run(proposed.failureId) {
            check(entry(proposed.failureId).endpoint == repository.settings.first().assistantIdentity()) { "Return to the original server to recover this command." }
            activity.reconcileTask()
            if (activity.quickFingerprint() != proposed.fingerprint) {
                mutablePreview.value = null
                update(proposed.failureId) { it.copy(status = "failed", reason = "Activity changed. Review a fresh retry preview.", retryable = true) }
                mutableState.value = QuickCaptureState(entry(proposed.failureId).command.orEmpty(),
                    message = "Activity changed. Review the updated result.", failureId = proposed.failureId)
            } else apply(proposed.failureId, proposed.result, proposed.fingerprint, confirmed = true)
        }
    }

    suspend fun synchronize() {
        if (syncing) throw java.io.IOException("Command history is already synchronizing")
        syncing = true
        try {
            val cutoff = Instant.now().minusSeconds(30L * 24 * 3600)
            for (record in failures.value) {
                val retained = record.diagnostics.filter { Instant.parse(it.getValue("occurred_at").jsonPrimitive.content) > cutoff }
                if (retained.size != record.diagnostics.size) save(record.copy(diagnostics = retained))
            }
            val settings = repository.settings.first()
            val transport = transport(settings)
            val candidates = failures.value.filter { it.deviceId == deviceId && it.endpoint == settings.assistantIdentity() && it.id != active &&
                (it.uploadedRevision < it.revision || it.diagnostics.isNotEmpty() || (it.dismissed && !it.dismissalUploaded) ||
                    it.status == "uncertain" || (it.status == "failed" && !it.dismissed)) }
            if (candidates.any { it.status == "uncertain" || (it.status == "failed" && it.requestIds.any(activity::hasQuickOperation)) }) activity.refresh()
            for (candidate in candidates) {
                if (repository.settings.first().assistantIdentity() != settings.assistantIdentity()) break
                if (candidate.id == active) continue
                var record = entry(candidate.id)
                val operation = record.requestIds.firstOrNull(activity::hasQuickOperation)
                if (operation != null) {
                    val local = activity.state.value.quickReviews.find { it.interpretation.requestId == operation }
                    val status = if (local?.rejected == true) "failed" else if (local != null) "uncertain" else "recorded"
                    val reason = if (local?.rejected == true) "Could not sync. Open Day for recovery; repeating the command cannot fix the conflict." else if (local != null) "Saved on this device. Waiting to check recording." else "Recorded. Open the activity in Day."
                    if (record.status != status || record.reason != reason) update(record.id) { it.copy(status = status, reason = reason, retryable = false,
                        stage = "sync", diagnostics = if (status == "failed") it.diagnostics + diagnostic(IllegalStateException("Activity sync rejected"), "sync", operation) else it.diagnostics) }
                } else if (record.status == "uncertain" && activity.bootstrappedThisRun && !activity.state.value.offline && activity.state.value.error == null) {
                    update(record.id) { it.copy(status = "failed", reason = "The previous attempt stopped before recording.", retryable = it.command != null && it.request != null) }
                }
                record = entry(record.id)
                if (record.uploadedRevision < record.revision) {
                    val response = transport.reviewRequest("quick-failures", record.report())
                    val latest = entry(record.id)
                    save(latest.copy(uploadedRevision = record.revision, dismissed = latest.dismissed || response["dismissed"]?.jsonPrimitive?.boolean == true,
                        reviewId = response["review_id"]?.takeUnless { it is JsonNull }?.jsonPrimitive?.int))
                }
                if (record.id != active && record.uploadedRevision >= record.revision) {
                    val shared = transport.reviewRequest("quick-failures/${record.id}")
                    val latest = entry(record.id)
                    save(latest.copy(dismissed = latest.dismissed || shared["dismissed"]?.jsonPrimitive?.boolean == true,
                        reviewId = shared["review_id"]?.takeUnless { it is JsonNull }?.jsonPrimitive?.int))
                }
                record = entry(record.id)
                if (record.dismissed && !record.dismissalUploaded) {
                    transport.reviewRequest("quick-failures/${record.id}/dismiss", buildJsonObject {})
                    save(entry(record.id).copy(dismissalUploaded = true))
                }
                for (event in record.diagnostics) {
                    transport.reviewRequest("quick-failures/${record.id}/diagnostics", event)
                    save(entry(record.id).copy(diagnostics = entry(record.id).diagnostics.filterNot { it["id"] == event["id"] }))
                }
            }
        } finally { syncing = false }
    }
}
