package com.timebox.android.ui.assistant

import com.timebox.android.canUploadVoice
import com.timebox.android.data.assistantIdentity
import com.timebox.android.data.AppSettings
import com.timebox.android.data.remote.ApiFactory
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.channels.awaitClose
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.callbackFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.serialization.json.*
import okhttp3.*
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.IOException
import java.util.concurrent.TimeUnit
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException

data class AssistantEvent(val kind: String, val data: JsonObject)
data class AssistantQuickHandoff(val runId: String, val directInternal: Boolean, val quickRequestId: String?)
class AssistantEndedException(message: String) : IOException(message)
class ReviewRejectedException(val status: Int, message: String) : IOException(message)
class AssistantHttpException(val statusCode: Int, message: String) : IOException(message)

interface AssistantTransport {
    suspend fun interpretQuick(body: JsonObject, retryRevision: Int? = null): com.timebox.android.data.QuickInterpretation = error("Quick Tracking unavailable")
    suspend fun commands(): List<AssistantCommand> = emptyList()
    suspend fun commandAction(id: String, action: String): Unit = error("Command unavailable")
    suspend fun enqueue(id: String?, run: String, message: String, screen: AssistantScreenContext?, voice: Boolean, ambient: Boolean): Unit =
        error("Queue unavailable")
    suspend fun reviewRequest(path: String, body: JsonObject? = null): JsonObject = error("Review unavailable")
    suspend fun conversationHistory(before: String?): AssistantHistoryPage =
        AssistantHistoryPage.parse(reviewRequest("conversations?include_ambient=true" + (before?.let { "&before=$it" } ?: "")))
    suspend fun openConversation(id: String, resume: Boolean): AssistantTranscript = AssistantTranscript.parse(
        if (resume) reviewRequest("conversations/$id/resume", JsonObject(emptyMap())) else reviewRequest("conversations/$id"),
    )
    suspend fun selectedConversation(localId: String?): String? = localId
    suspend fun refreshTranscript(id: String): AssistantTranscript? = null
    suspend fun currentConversation(): AssistantTranscript? = null
    fun stream(conversation: String, run: String, message: String, reviewLater: Boolean,
               screen: AssistantScreenContext?, voice: Boolean): Flow<AssistantEvent> = stream(conversation, run, message, reviewLater)
    fun streamReply(conversation: String, run: String, message: String, screen: AssistantScreenContext,
                    voice: Boolean, replyTo: String, continueDayScheduling: Boolean, selectedRange: AssistantRange?): Flow<AssistantEvent> = error("Question replies unavailable")
    fun streamAmbient(conversation: String, run: String, message: String, reviewLater: Boolean,
                      screen: AssistantScreenContext, voice: Boolean, quick: AssistantQuickHandoff?): Flow<AssistantEvent> =
        stream(conversation, run, message, reviewLater, screen, voice)
    fun stream(conversation: String, run: String, message: String, reviewLater: Boolean): Flow<AssistantEvent> = stream(conversation, run, message)
    val serverIdentity: String get() = "test"
    suspend fun taskStatuses(records: List<com.timebox.android.data.TaskSubmission>): List<TaskOperationResult> = error("Task recovery unavailable")
    suspend fun confirmTask(record: com.timebox.android.data.TaskSubmission): TaskOperationResult? = error("Task confirmation unavailable")
    suspend fun create(previousConversation: String?): String = create()
    suspend fun createAmbient(): String = error("Ambient Assistant unavailable")
    val supportsParallelCommands: Boolean get() = false
    val supportsActivityCards: Boolean get() = false
    val supportsTrackingProposals: Boolean get() = false
    val supportsPlanningProposals: Boolean get() = false
    val supportsDomainProposals: Boolean get() = false
    /** Habit, Goal or Setting Proposal endpoints; returns the HTTP status with its JSON body. */
    suspend fun domainRequest(path: String, body: JsonObject? = null): Pair<Int, JsonObject> = error("Domain proposals unavailable")
    suspend fun taskReview(id: String): TaskChangeProposal = error("Task review unavailable")
    suspend fun taskStatus(operation: String): TaskOperationResult? = error("Task status unavailable")
    suspend fun keepTask(id: String): TaskOperationResult? = error("Task recovery unavailable")
    suspend fun dismissTask(id: String): TaskOperationResult? = error("Task dismissal unavailable")
    suspend fun refreshTask(id: String): TaskChangeProposal = error("Task refresh unavailable")
    suspend fun create(): String
    suspend fun delete(conversation: String)
    suspend fun stop(conversation: String, run: String)
    suspend fun acknowledge(conversation: String, run: String)
    fun stream(conversation: String, run: String, message: String): Flow<AssistantEvent>
}

class HttpAssistantTransport(
    private val settings: AppSettings,
    /** Device-local settings reported with each message for read_settings (ADR 0028). */
    private val deviceSettings: (suspend () -> JsonObject?)? = null,
    accountClient: OkHttpClient? = null,
    private val routerDirectory: java.io.File? = null,
) : AssistantTransport {
    init {
        require((settings.accountPartition != null) == (accountClient != null))
        require(!com.timebox.android.BuildConfig.MULTI_USER || accountClient != null)
    }
    override val serverIdentity = settings.assistantIdentity()
    override var supportsTrackingProposals: Boolean = false
        private set
    override val supportsParallelCommands get() = plan == null
    override var supportsActivityCards: Boolean = false
        private set
    override var supportsPlanningProposals: Boolean = false
    override var supportsDomainProposals: Boolean = false
        private set
    private val client = (accountClient?.newBuilder() ?: OkHttpClient.Builder()).connectTimeout(10, TimeUnit.SECONDS)
        .readTimeout(30, TimeUnit.SECONDS).callTimeout(130, TimeUnit.SECONDS)
        .retryOnConnectionFailure(false).build()

    internal var plan: com.timebox.android.auth.ChatGPTConnection? = null
    private val taskClient = client.newBuilder().callTimeout(30, TimeUnit.SECONDS).build()
    private val readClient = taskClient.newBuilder().retryOnConnectionFailure(true).build()
    private val quickClient = client.newBuilder().readTimeout(115, TimeUnit.SECONDS).callTimeout(120, TimeUnit.SECONDS).build()
    internal suspend fun transcribe(pcm: ByteArray, hints: List<String>, retained: Boolean = false): String = kotlinx.coroutines.withContext(Dispatchers.IO) {
        check(settings.cloudTranscription && settings.canUploadVoice())
        val body = buildJsonObject {
            if (retained) put("retained", true)
            put("pcm", java.util.Base64.getEncoder().encodeToString(pcm))
            put("hints", buildJsonArray { hints.forEach { add(it) } })
        }
        val voiceClient = client.newBuilder().followRedirects(false).callTimeout(10, TimeUnit.SECONDS).build()
        execute(request("transcribe", body = body), voiceClient).use { response ->
            if (!response.isSuccessful) throw IOException("Transcription unavailable")
            val text = ApiFactory.json.parseToJsonElement(response.body!!.string()).jsonObject["text"] as? JsonPrimitive
            text?.takeIf { it.isString }?.content?.trim()?.takeIf { it.length in 1..4000 }
                ?: throw IOException("No usable transcript")
        }
    }

    override suspend fun interpretQuick(body: JsonObject, retryRevision: Int?): com.timebox.android.data.QuickInterpretation = kotlinx.coroutines.withContext(Dispatchers.IO) {
        val connection = plan
        val selected = connection?.status()?.model
        if (selected != null) {
            var result: com.timebox.android.data.QuickInterpretation? = null
            connection.turn(client, request("device-turn", "GET"), selected, body, null) {
                require(it.kind == "quick")
                result = ApiFactory.json.decodeFromJsonElement<com.timebox.android.data.QuickInterpretation>(it.data)
            }
            return@withContext checkNotNull(result)
        }
        val payload = buildJsonObject {
            (body - "allow_assistant").forEach { (key, value) -> put(key, value) }
            put("background_v1", true)
            retryRevision?.let { put("retry_revision", it) }
        }
        val request = request("quick-tracking", body = payload).newBuilder().apply {
            if (body["allow_assistant"]?.jsonPrimitive?.booleanOrNull == true) header("X-Timebox-Voice-Assistant", "true")
        }
        execute(request.build(), quickClient).use {
            check(it)
            ApiFactory.json.decodeFromString<com.timebox.android.data.QuickInterpretation>(it.body!!.string())
        }
    }

    private fun request(path: String, method: String = "POST", body: JsonObject = JsonObject(emptyMap())): Request =
        Request.Builder().url(ApiFactory.normalizeBaseUrl(settings.baseUrl) + "assistant/" + path)
            .apply { if (settings.accountPartition == null && settings.apiKey.isNotBlank()) header("X-API-Key", settings.apiKey) }
            .header("X-Timebox-Protocol", "activity-online-v1")
            .method(method, if (method in setOf("DELETE", "GET")) null else body.toString().toRequestBody("application/json".toMediaType()))
            .build()

    @OptIn(kotlinx.coroutines.ExperimentalCoroutinesApi::class)
    private suspend fun execute(request: Request, httpClient: OkHttpClient = client): Response = suspendCancellableCoroutine { continuation ->
        val call = httpClient.newCall(request)
        continuation.invokeOnCancellation { call.cancel() }
        call.enqueue(object : Callback {
            override fun onFailure(call: Call, e: IOException) {
                if (continuation.isActive) continuation.resumeWithException(IOException("Cannot reach Assistant. Check your connection.", e))
            }
            override fun onResponse(call: Call, response: Response) {
                continuation.resume(response) { response.close() }
            }
        })
    }

    private fun check(response: Response) {
        if (response.isSuccessful) return
        val detail = runCatching {
            when (val value = ApiFactory.json.parseToJsonElement(response.body?.string().orEmpty()).jsonObject["detail"]) {
                is JsonPrimitive -> value.contentOrNull
                is JsonObject -> value["message"]?.jsonPrimitive?.contentOrNull
                else -> null
            }
        }.getOrNull()
        if (response.code == 410 || (response.code == 409 && detail?.contains("20 exchanges") == true)) {
            throw AssistantEndedException(detail ?: "Conversation expired. Start a new conversation.")
        }
        throw AssistantHttpException(response.code, detail ?: when (response.code) {
            401, 403 -> "Sign in to Timebox again."
            428 -> "Sign out and sign in again to confirm this change."
            410 -> "Conversation expired. Start a new conversation."
            else -> "Assistant could not respond (${response.code}). Please retry."
        })
    }

    override suspend fun create(): String = create(null)
    override suspend fun openConversation(id: String, resume: Boolean): AssistantTranscript =
        super.openConversation(id, resume).also { readCapabilities(it.capabilities) }

    override suspend fun selectedConversation(localId: String?): String? =
        reviewRequest("current")["id"]?.jsonPrimitive?.contentOrNull

    override suspend fun refreshTranscript(id: String) = openConversation(id, resume = false)

    override suspend fun currentConversation(): AssistantTranscript {
        val id = reviewRequest("current", conversationRequest()).text("id")
        val saved = openConversation(id, resume = false)
        check(saved.id == id)
        return saved
    }

    private fun readCapabilities(granted: Collection<String>) {
        supportsActivityCards = "activity_cards_v1" in granted
        supportsTrackingProposals = "tracking_proposal_v1" in granted
        supportsPlanningProposals = "planning_proposal_v1" in granted
        supportsDomainProposals = "domain_proposals_v1" in granted
    }

    private fun conversationRequest(previousConversation: String? = null, ambient: Boolean = false) = buildJsonObject {
        previousConversation?.let { put("previous_conversation_id", it) }
        if (ambient) put("surface", "ambient")
        put("capabilities", if (ambient) JsonArray(capabilities + JsonPrimitive("ambient_v1")) else capabilities)
    }

    override suspend fun create(previousConversation: String?): String = createConversation(conversationRequest(previousConversation))
    override suspend fun createAmbient(): String = createConversation(conversationRequest(ambient = true), ambient = true)

    private suspend fun createConversation(body: JsonObject, ambient: Boolean = false): String = kotlinx.coroutines.withContext(Dispatchers.IO) { execute(request("conversations", body = body)).use {
        check(it)
        val result = ApiFactory.json.parseToJsonElement(it.body!!.string()).jsonObject
        val granted = result["capabilities"]?.jsonArray?.map { value -> value.jsonPrimitive.content }.orEmpty()
        if (ambient && "ambient_v1" !in granted) throw IOException("This server does not support Ambient Assistant.")
        readCapabilities(granted)
        result.getValue("conversation_id").jsonPrimitive.content
    } }
    override suspend fun delete(conversation: String) = kotlinx.coroutines.withContext(Dispatchers.IO) { execute(request("conversations/$conversation", "DELETE")).use(::check) }
    override suspend fun stop(conversation: String, run: String) = kotlinx.coroutines.withContext(Dispatchers.IO) {
        execute(request("conversations/$conversation/runs/$run/stop")).use(::check)
    }
    override suspend fun acknowledge(conversation: String, run: String) = kotlinx.coroutines.withContext(Dispatchers.IO) {
        execute(request("conversations/$conversation/runs/$run/ack")).use(::check)
    }

    // Task reads use the bounded request deadline, independently of the SSE lifetime.
    private suspend fun taskRequest(path: String, method: String = "POST", body: JsonObject = JsonObject(emptyMap()), maxBytes: Int = 64 * 1024): JsonObject =
        kotlinx.coroutines.withContext(Dispatchers.IO) { kotlinx.coroutines.withTimeout(30_000) {
            execute(request(path, method, body), taskClient).use { response ->
                val source = response.body?.source() ?: throw IOException("Empty task response")
                if (source.request(maxBytes.toLong() + 1)) throw IOException("Task response exceeds its bound")
                val data = ApiFactory.json.parseToJsonElement(source.readUtf8()).jsonObject
                if (!response.isSuccessful && "operation_id" !in data) throw IOException("Could not establish Task result (${response.code}). Check result.")
                data
            }
        } }

    override suspend fun taskStatuses(records: List<com.timebox.android.data.TaskSubmission>): List<TaskOperationResult> {
        require(records.size in 1..20)
        val data = taskRequest("task-operations/status", maxBytes = records.size * 64 * 1024 + 1024, body = buildJsonObject {
            putJsonArray("operations") { records.forEach { record ->
                check(record.serverIdentity == serverIdentity)
                add(buildJsonObject { put("operation_id", record.operationId); put("submission_id", record.submissionId) })
            } }
        })
        if (data["status"]?.jsonPrimitive?.content == "checking") return emptyList()
        return data.getValue("operations").jsonArray.map { TaskOperationResult.parse(it.jsonObject) }.also { results ->
            check(results.size == records.size)
            results.zip(records).forEach { (result, record) -> check(result.operationId == record.operationId && result.proposalId == record.proposalId && result.submission?.uuid("submission_id") == record.submissionId) }
        }
    }
    override suspend fun confirmTask(record: com.timebox.android.data.TaskSubmission): TaskOperationResult? {
        check(record.serverIdentity == serverIdentity)
        val path = if (record.kind == "undo") "task-operations/${record.originalOperationId}/undo" else "task-proposals/${record.proposalId}/confirm"
        val data = taskRequest(path, body = buildJsonObject {
            if (record.kind == "undo") put("undo_operation_id", record.operationId)
            else { put("revision", record.revision); put("operation_id", record.operationId) }
            put("submission_id", record.submissionId)
        })
        if (data["status"]?.jsonPrimitive?.content == "checking") return null
        return TaskOperationResult.parse(data).also { check(it.operationId == record.operationId && it.proposalId == record.proposalId) }
    }

    override suspend fun taskReview(id: String) = TaskChangeProposal.parse(taskRequest("task-proposals/$id", "GET"), fullDescription = true)
    override suspend fun taskStatus(operation: String): TaskOperationResult? {
        val data = taskRequest("task-operations/status", body = buildJsonObject {
            putJsonArray("operations") { add(buildJsonObject { put("operation_id", operation) }) }
        })
        if (data["status"]?.jsonPrimitive?.content == "checking") return null
        return TaskOperationResult.parse(data.getValue("operations").jsonArray.single().jsonObject).also { check(it.operationId == operation) }
    }
    override suspend fun keepTask(id: String): TaskOperationResult? {
        val data = taskRequest("task-proposals/$id/keep")
        if (data["status"]?.jsonPrimitive?.content == "checking") return null
        return TaskOperationResult.parse(data).also { check(it.proposalId == id) }
    }
    override suspend fun dismissTask(id: String): TaskOperationResult? {
        val data = taskRequest("task-proposals/$id/dismiss")
        if (data["status"]?.jsonPrimitive?.content == "checking") return null
        return TaskOperationResult.parse(data).also { check(it.proposalId == id) }
    }
    override suspend fun refreshTask(id: String) = TaskChangeProposal.parse(taskRequest("task-proposals/$id/refresh"))

    override suspend fun domainRequest(path: String, body: JsonObject?): Pair<Int, JsonObject> = kotlinx.coroutines.withContext(Dispatchers.IO) {
        execute(request(path, if (body == null) "GET" else "POST", body ?: JsonObject(emptyMap())), taskClient).use { response ->
            if (response.code == 401 || response.code == 403) check(response)
            val data = runCatching { ApiFactory.json.parseToJsonElement(response.body!!.string()).jsonObject }
                .getOrElse { throw IOException("Could not read the proposal result (${response.code}).") }
            response.code to data
        }
    }

    override suspend fun commands(): List<AssistantCommand> = withContext(Dispatchers.IO) {
        execute(request("commands", "GET"), readClient).use {
            check(it)
            ApiFactory.json.parseToJsonElement(it.body!!.string()).jsonArray.map { row -> AssistantCommand(row.jsonObject) }
        }
    }

    override suspend fun commandAction(id: String, action: String) = withContext(Dispatchers.IO) {
        execute(request("commands/$id/$action"), taskClient).use { check(it) }
    }

    override suspend fun enqueue(id: String?, run: String, message: String, screen: AssistantScreenContext?, voice: Boolean, ambient: Boolean) {
        check(withContext(Dispatchers.IO) { plan?.status()?.model } == null) {
            "This model needs a connected phone. Try again when the current response finishes."
        }
        val body = queuedBody(id, run, message, screen, voice, ambient)
        check(reviewRequest("commands", body)["run_id"]?.jsonPrimitive?.content == run)
    }

    override suspend fun reviewRequest(path: String, body: JsonObject?): JsonObject = kotlinx.coroutines.withContext(Dispatchers.IO) {
        val request = request(path, if (body == null) "GET" else "POST", body ?: JsonObject(emptyMap()))
        execute(request, if (body == null) readClient else taskClient).use {
            try { check(it) } catch (e: IOException) {
                if (it.code in 400..499) throw ReviewRejectedException(it.code, e.message ?: "Review request was rejected.")
                throw e
            }
            ApiFactory.json.parseToJsonElement(it.body!!.string()).jsonObject
        }
    }

    override fun stream(conversation: String, run: String, message: String) = stream(conversation, run, message, false)
    override fun stream(conversation: String, run: String, message: String, reviewLater: Boolean) =
        stream(conversation, run, message, reviewLater, screen = null, voice = false)

    override fun stream(conversation: String, run: String, message: String, reviewLater: Boolean,
                        screen: AssistantScreenContext?, voice: Boolean): Flow<AssistantEvent> =
        streamMessage(conversation, run, message, reviewLater, screen, voice,
            capability = "internal_v1".takeIf { screen?.page == AssistantPage.assistant })

    override fun streamAmbient(conversation: String, run: String, message: String, reviewLater: Boolean,
                               screen: AssistantScreenContext, voice: Boolean, quick: AssistantQuickHandoff?): Flow<AssistantEvent> =
        streamMessage(conversation, run, message, reviewLater, screen, voice, "ambient_v1", quick)

    override fun streamReply(conversation: String, run: String, message: String, screen: AssistantScreenContext,
                             voice: Boolean, replyTo: String, continueDayScheduling: Boolean, selectedRange: AssistantRange?): Flow<AssistantEvent> =
        streamMessage(conversation, run, message, false, screen, voice,
            if (screen.page == AssistantPage.assistant) "internal_v1" else "ambient_v1", replyTo = replyTo,
            continueDayScheduling = continueDayScheduling, selectedRange = selectedRange)

    private fun streamMessage(conversation: String, run: String, message: String, reviewLater: Boolean,
                              screen: AssistantScreenContext?, voice: Boolean, capability: String?,
                              quick: AssistantQuickHandoff? = null, replyTo: String? = null,
                              continueDayScheduling: Boolean = false, selectedRange: AssistantRange? = null): Flow<AssistantEvent> = callbackFlow {
        readCapabilities(capabilities.map { it.jsonPrimitive.content })
        // A missing report only makes device settings unknown to the Assistant.
        val reported = runCatching { deviceSettings?.invoke() }.getOrNull()
        val logit = if (capability == "ambient_v1" && screen != null && quick == null && routerDirectory != null)
            localRouteLogit(routerDirectory, screen, message) else null
        val body = buildJsonObject {
            put("run_id", run); put("message", message); put("tracking_mode", if (reviewLater) "review_later" else "confirm")
            val requested = capabilities.toMutableList()
            capability?.let { requested.add(JsonPrimitive(it)) }
            if (capability == "ambient_v1" && screen?.page == AssistantPage.day) {
                requested.add(JsonPrimitive("day_actions_v1"))
                requested.add(JsonPrimitive("day_ranges_v1"))
                requested.add(JsonPrimitive("day_option_actions_v1"))
            }
            put("capabilities", JsonArray(requested))
            replyTo?.let { put("reply_to", it) }
            selectedRange?.let { put("selected_range", it.wire()) }
            if (continueDayScheduling) put("continue_day_scheduling", true)
            logit?.let { put("ts150_dense_v1", it) }
            reported?.let { put("device_settings", it) }
            screen?.let { put("screen", Json.encodeToJsonElement(AssistantScreenContext.serializer(), it.bounded())) }
            if (voice) put("input_mode", "voice")
            quick?.let {
                put("direct_internal", it.directInternal)
                it.quickRequestId?.let { id -> put("quick_request_id", id) }
            }
        }
        val connection = plan
        val selected = withContext(Dispatchers.IO) { connection?.status()?.model }
        if (connection != null && selected != null) {
            connection.turn(client, request("device-turn", "GET"), selected, body, conversation) { send(it) }
            close()
            return@callbackFlow
        }
        val call = client.newCall(request("conversations/$conversation/messages", body = JsonObject(body + ("background_v1" to JsonPrimitive(true)))))
        val reader = launch(Dispatchers.IO) {
            try {
                call.execute().use { response ->
                    check(response)
                    val source = response.body?.source() ?: throw IOException("Empty response")
                    var kind = ""
                    val data = StringBuilder()
                    while (!source.exhausted()) {
                        val line = source.readUtf8Line() ?: break
                        when {
                            line.startsWith("event:") -> kind = line.substringAfter(':').trim()
                            line.startsWith("data:") -> { if (data.isNotEmpty()) data.append('\n'); data.append(line.substringAfter(':').trimStart()) }
                            line.isEmpty() -> {
                                if (data.isNotEmpty()) send(AssistantEvent(kind, ApiFactory.json.parseToJsonElement(data.toString()).jsonObject))
                                kind = ""; data.clear()
                            }
                        }
                    }
                }
                close()
            } catch (error: Exception) { close(error) }
        }
        awaitClose { call.cancel(); reader.cancel() }
    }
}

internal val capabilities = buildJsonArray {
        add("account_policy_v1"); add("activity_cards_v1"); add("tracking_proposal_v1"); add("tracking_proposal_v2")
        add("tracking_boundary_v1"); add("questions_v1")
        add("planning_proposal_v1"); add("domain_proposals_v1")
        // Lets the server stream every model call; answer_reset retracts an attempt that turns into a tool call.
        add("answer_reset_v1")
    }

internal fun queuedBody(id: String?, run: String, message: String, screen: AssistantScreenContext?, voice: Boolean, ambient: Boolean) =
    buildJsonObject {
            id?.let { put("conversation_id", it) }
            put("run_id", run)
            put("message", message)
            put("tracking_mode", "account")
            put("capabilities", JsonArray(capabilities + JsonPrimitive(if (ambient) "ambient_v1" else "internal_v1")))
            if (voice) put("input_mode", "voice")
            screen?.let { put("screen", Json.encodeToJsonElement(AssistantScreenContext.serializer(), it.bounded())) }
        }
