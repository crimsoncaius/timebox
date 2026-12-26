package com.timebox.android.ui.assistant

import kotlinx.coroutines.*
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.serialization.json.*
import java.util.UUID

data class AssistantExchange(val question: String, val answer: String = "", val status: String = "", val error: String? = null,
                             val proposal: TrackingProposal? = null, val cards: List<AssistantCard> = emptyList(),
                             val taskProposal: TaskChangeProposal? = null, val taskCards: List<AssistantTaskCard> = emptyList(),
                             val cardOrder: List<String> = emptyList(), val reviewLater: Boolean = false, val runId: String = "", val trackingResult: JsonObject? = null,
                             val planningProposal: PlanningProposal? = null,
                             val domainProposal: DomainProposal? = null,
                             val historicalDomain: Boolean = false, val savedSteps: List<String> = emptyList(),
                             val historicalTrackingStatus: String? = null,
                             val screen: AssistantScreenContext? = null, val voice: Boolean = false,
                             val expectedServer: String? = null, val navigation: AssistantNavigation? = null,
                             val internalConversationId: String? = null, val askUser: AssistantQuestion? = null,
                             val selectedRange: AssistantRange? = null,
                             val steps: List<AssistantStep> = emptyList(),
                             val standalone: Boolean = false) {
    internal val canRetryResponse: Boolean
        get() = status == "Interrupted" && standalone && !hasProposal && internalConversationId == null &&
            (if (trackingResult == null) !reviewLater else trackingResult["status"]?.jsonPrimitive?.content == "not_recorded")

    internal val isDayChange: Boolean
        get() = trackingResult?.get("action")?.jsonPrimitive?.content == "day"

    internal val hasProposal: Boolean
        get() = proposal != null || taskProposal != null || planningProposal != null || domainProposal != null

    fun acceptsProposal() = cards.isEmpty() && taskCards.isEmpty() && !hasProposal && answer.isEmpty()
}
data class AssistantState(val exchanges: List<AssistantExchange> = emptyList(), val busy: Boolean = false, val readingPlan: Boolean = false, val ended: String? = null,
                          /** Tracking Proposal card states by proposal id, retained with the conversation. */
                          val proposals: Map<String, ProposalState> = emptyMap(),
                          val taskChanges: Map<String, TaskChangeState> = emptyMap(),
                          val refreshedTaskProposals: List<TaskChangeProposal> = emptyList(),
                          val planningChanges: Map<String, PlanningProposalState> = emptyMap(),
                          val historyLoading: Boolean = false, val historyClosed: Boolean = false,
                          val historyRunning: Boolean = false, val historyError: String? = null,
                          val historyRestoreFailed: Boolean = false, val askBefore: Boolean = false, val ambientHistory: Boolean = false)

internal val AssistantState.canCompose: Boolean
    get() = ended == null && !historyLoading && !historyClosed && !historyRestoreFailed

internal val AssistantState.canSendMessage: Boolean
    get() = canCompose && !busy && !historyRunning

internal val AssistantState.pendingQuestion: AssistantExchange?
    get() = exchanges.lastOrNull { it.status == "Complete" }?.takeIf {
        it.askUser != null && it.internalConversationId == null
    }

internal val AssistantState.needsAmbientRefresh: Boolean
    get() = historyRunning || exchanges.lastOrNull()?.status == "Interrupted"

/** Process-owned: tab navigation and activity recreation do not cancel a response. */
class AssistantController(
    private val scope: CoroutineScope,
    val taskRecovery: AssistantTaskRecovery? = null,
    private val historySelection: AssistantConversationSelection? = null,
    internal val ambient: Boolean = false,
    private val isCurrentServer: (String) -> Boolean = { true },
    private val transportFactory: suspend () -> AssistantTransport,
) {
    private val mutableState = MutableStateFlow(AssistantState())
    val state = mutableState.asStateFlow()
    private val navigationRequests = Channel<AssistantNavigation>(Channel.UNLIMITED)
    val navigation = navigationRequests.receiveAsFlow()
    private var conversation: String? = null
    private var startNew = false
    private var transport: AssistantTransport? = null
    private var run: String? = null
    private val completedRuns = mutableListOf<Pair<String, String>>()
    private var restored = false
    private var historyServer: String? = null
    private var job: Job? = null
    private var generation = 0
    /** Habit, Goal or Setting Proposal card states for this conversation (ADR 0028). */
    val domainProposals = DomainProposals(scope) { transport?.takeIf { isCurrentServer(it.serverIdentity) } }

    private fun updateLast(change: (AssistantExchange) -> AssistantExchange) {
        val current = mutableState.value
        mutableState.value = current.copy(exchanges = current.exchanges.dropLast(1) + change(current.exchanges.last()))
    }

    internal var local: LocalCommands? = null
    private var accepted = false
    internal val slots = MutableStateFlow<List<AssistantExchange>>(emptyList())
    private val queued = mutableSetOf<String>()
    internal val queueSize = MutableStateFlow(0)

    /** Only an explicit new Send may enqueue. Question replies and retries retain their original guards. */
    internal fun submit(message: String, reviewLater: Boolean, expectedServer: String,
                        screen: AssistantScreenContext?, voice: Boolean): String? {
        if (!state.value.busy && !state.value.historyRunning && queued.isEmpty())
            return send(message, reviewLater, expectedServer, screen, voice)
        if (message.isBlank() || message.length > 4000 || !state.value.canCompose ||
            (ambient && screen?.page?.supportsAmbient != true)) return null
        val id = UUID.randomUUID().toString()
        val epoch = generation
        val outbox = local
        outbox?.stage(queuedBody(conversation, id, message, screen, voice, ambient))
        queued.add(id)
        slots.value += AssistantExchange(message, status = "Response in progress", runId = id)
        queueSize.value = queued.size
        scope.launch {
            try {
                while (state.value.busy && epoch == generation && !accepted) delay(40)
                val api = transportFactory()
                check(epoch == generation && api.serverIdentity == expectedServer && isCurrentServer(expectedServer)) {
                    "The conversation changed before this message was sent."
                }
                api.enqueue(conversation, id, message, screen, voice, ambient)
                outbox?.remove(id)
            } catch (cancelled: CancellationException) {
                outbox?.wait(id)
                throw cancelled
            } catch (error: Exception) {
                if (error is ReviewRejectedException || error is IllegalStateException || error is AssistantHttpException && error.statusCode in 400..499) outbox?.remove(id)
                val waiting = outbox?.wait(id) == true
                slots.value = slots.value.filterNot { it.runId == id }
                queued.remove(id)
                queueSize.value = queued.size
                if (epoch == generation && isCurrentServer(expectedServer)) {
                    mutableState.value = state.value.copy(historyError = if (waiting) savedLocally else error.message ?: "Could not queue the message.")
                }
            }
        }
        return id
    }

    internal suspend fun commandTransport(server: String): AssistantTransport =
        transportFactory().also { check(isCurrentServer(server) && it.serverIdentity == server) }

    internal fun reconcileCommand(item: AssistantCommand) {
        if (item.thread == conversation && item.id in queued) {
            slots.value = slots.value.map {
                if (it.runId != item.id) it else it.copy(question = item.data.field("question") ?: it.question,
                    status = if (item.pending) "Response in progress" else "Complete",
                    answer = if (item.pending) "" else item.summary)
            }
        }
        if (item.pending || state.value.busy || state.value.historyLoading) return
        val wasQueued = queued.remove(item.id)
        queueSize.value = queued.size
        val wasRunning = state.value.exchanges.any { it.runId == item.id && it.status == "Response in progress" }
        if ((wasQueued || wasRunning) && item.thread == conversation) {
            loadConversation(item.thread)
        }
    }

    fun send(message: String, reviewLater: Boolean = false, expectedServer: String? = null,
             screen: AssistantScreenContext? = null, voice: Boolean = false,
             quick: AssistantQuickHandoff? = null, selectedRange: AssistantRange? = null): String? {
        if (!state.value.canSendMessage || message.isBlank() || message.length > 4000) return null
        if (ambient && screen?.page?.supportsAmbient != true) return null
        if (quick != null && (!ambient || screen?.page != AssistantPage.quick)) return null
        val runId = quick?.runId ?: UUID.randomUUID().toString()
        if (state.value.exchanges.any { it.runId == runId }) return null
        val epoch = generation
        val recovering = ambient && state.value.needsAmbientRefresh
        val pending = if (quick == null) state.value.pendingQuestion else null
        if (selectedRange != null && (pending?.askUser?.draft?.date != selectedRange.date ||
                pending.askUser.draft.name != selectedRange.name || screen?.page != AssistantPage.day)) return null
        run = runId
        accepted = false
        val replyTo = pending?.runId
        val continueDayScheduling = ambient && screen?.page == AssistantPage.day && pending?.reviewLater == true &&
            reviewLater && message != "Cancel request"
        val exchange = AssistantExchange(message, reviewLater = if (replyTo == null) reviewLater else continueDayScheduling, runId = runId, screen = screen,
            voice = voice, expectedServer = expectedServer, selectedRange = selectedRange,
            standalone = replyTo == null && quick == null && selectedRange == null)
        val outbox = local?.takeIf { quick == null && selectedRange == null && !continueDayScheduling }
        outbox?.stage(JsonObject(queuedBody(conversation, runId, message, screen, voice, ambient) + buildJsonObject {
            if (replyTo != null) { put("reply_to", replyTo); put("tracking_mode", "confirm") }
        }))
        var pausedDrafts = emptySet<String>()
        fun begin(previous: AssistantState) {
            val drafts = previous.exchanges.mapNotNull { it.taskProposal } + previous.refreshedTaskProposals
            pausedDrafts = drafts.filter { it.creationOnly && it.conversationId == conversation &&
                previous.taskChanges[it.operationId]?.status == "pending" }.map { it.operationId }.toSet()
            mutableState.value = previous.copy(exchanges = previous.exchanges + exchange, busy = true,
                taskChanges = previous.taskChanges.mapValues { (operation, value) ->
                    if (operation in pausedDrafts) value.copy(status = "suspended") else value
                })
        }
        begin(state.value)
        job = scope.launch {
            var sequence = 0
            var completed = false
            var skippedRetiredCard = false
            var destination: AssistantNavigation? = null
            try {
                val fresh = transportFactory()
                if (expectedServer != null && fresh.serverIdentity != expectedServer) {
                    throw java.io.IOException("Return to the original server to send the voice request.")
                }
                check(transport == null || transport?.serverIdentity == fresh.serverIdentity) { "Server changed. Start a new conversation." }
                val api = transport ?: fresh
                check(isCurrentServer(api.serverIdentity)) { "Assistant account changed" }
                val previous = if (ambient) null else taskRecovery?.journal?.closures(api.serverIdentity)?.lastOrNull()
                val existing = conversation
                val id = if (ambient) {
                    existing ?: api.createAmbient().also { created ->
                        if (epoch != generation || run != runId) return@launch
                        val saved = api.refreshTranscript(created)?.bindServer(api.serverIdentity)
                        if (epoch != generation || run != runId) return@launch
                        if (saved != null) {
                            check(saved.id == created)
                            if (saved.state.historyClosed || (saved.state.historyRunning && !api.supportsParallelCommands)) {
                                throw java.io.IOException("The previous Ambient response is still being recovered. Try again shortly.")
                            }
                            restoreTranscript(api, saved)
                            if (saved.state.exchanges.any { it.runId == runId }) {
                                mutableState.value = saved.state
                                return@launch
                            }
                            begin(saved.state)
                        } else {
                            selectConversation(api, created)
                        }
                    }
                } else existing ?: run {
                    if (!startNew && previous != null) taskRecovery?.closePendingConversation(api, previous)
                    val saved = if (startNew) null else api.currentConversation()?.bindServer(api.serverIdentity)
                    if (epoch != generation || run != runId) return@launch
                    if (saved != null) {
                        restoreTranscript(api, saved)
                        begin(saved.state)
                        if (saved.state.historyClosed || (saved.state.historyRunning && !api.supportsParallelCommands)) {
                            throw java.io.IOException("Refresh the conversation before sending another message.")
                        }
                        saved.id
                    } else {
                        val created = api.create(previous)
                        if (previous != null) taskRecovery?.journal?.closed(api.serverIdentity, previous)
                        if (epoch != generation || run != runId) { api.delete(created); return@launch }
                        selectConversation(api, created)
                        startNew = false
                        created
                    }
                }
                if (existing != null && (!ambient || recovering)) {
                    val saved = api.refreshTranscript(id)?.bindServer(api.serverIdentity)
                    if (epoch != generation || run != runId) return@launch
                    if (saved != null) {
                        check(saved.id == id && !saved.state.historyClosed && (!saved.state.historyRunning || api.supportsParallelCommands)) {
                            "Refresh the conversation before sending another message."
                        }
                        val known = state.value.exchanges.mapTo(mutableSetOf()) { it.runId }
                        if (recovering || saved.state.exchanges.any { it.runId !in known }) {
                            restoreTranscript(api, saved)
                            begin(saved.state)
                        }
                    }
                }
                // Confirm the previous terminal event before starting another turn.
                // A lost acknowledgement is safe to repeat; generation is never retried.
                while (completedRuns.isNotEmpty()) {
                    val (source, completedRun) = completedRuns.first()
                    api.acknowledge(source, completedRun)
                    if (epoch != generation) return@launch
                    completedRuns.removeAt(0)
                }
                outbox?.thread(runId, id)
                var owner = id
                val events = if (replyTo != null) api.streamReply(id, runId, message,
                    screen ?: AssistantScreenContext(AssistantPage.assistant), voice, replyTo, continueDayScheduling, selectedRange)
                    else if (ambient) api.streamAmbient(id, runId, message, reviewLater, checkNotNull(screen), voice, quick)
                    else if (screen == null && !voice) api.stream(id, runId, message, reviewLater)
                    else api.stream(id, runId, message, reviewLater, screen, voice)
                events.collect { event ->
                    if (!accepted) outbox?.remove(runId)
                    if (epoch == generation && run == runId) accepted = true
                    if (epoch != generation || run != runId) return@collect
                    check(isCurrentServer(api.serverIdentity)) { "Assistant account changed" }
                    if (event.data["run_id"]?.jsonPrimitive?.content != runId) return@collect
                    val next = event.data.integer("sequence")
                    check(next == sequence + 1) { "Interrupted stream" }
                    sequence = next
                    check(!completed) { "Event after completion" }
                    when (event.kind) {
                        "started" -> check(sequence == 1) { "Invalid stream start" }
                        "plan_card" -> {
                            // Retired day-plan snapshots must not interrupt historical response text or supported cards.
                            if (event.data.integer("schema_version") == 1) { skippedRetiredCard = true; return@collect }
                            check(api.supportsActivityCards) { "Unnegotiated activity card" }
                            check(state.value.exchanges.last().let { (it.cards.size + it.taskCards.size) < 3 && it.answer.isEmpty() }) { "Invalid card order" }
                            val card = AssistantCard.parse(event.data)
                            check(state.value.exchanges.last().let { e -> e.cards.none { it.id == card.id } && e.taskCards.none { it.id == card.id } }) { "Duplicate card" }
                            updateLast { it.copy(cards = it.cards + card, cardOrder = it.cardOrder + card.id) }
                        }
                        "task_card" -> {
                            check(state.value.exchanges.last().let { it.cards.size + it.taskCards.size < 3 && it.answer.isEmpty() }) { "Invalid card order" }
                            val card = AssistantTaskCard.parse(event.data)
                            check(state.value.exchanges.last().let { e -> e.cards.none { it.id == card.id } && e.taskCards.none { it.id == card.id } }) { "Duplicate card" }
                            updateLast { it.copy(taskCards = it.taskCards + card, cardOrder = it.cardOrder + card.id) }
                        }
                        "task_proposal" -> {
                            // A Tracking Proposal may share the response (ADR 0026); each card is confirmed on its own.
                            check(state.value.exchanges.last().let { it.cards.isEmpty() && it.taskCards.isEmpty() && it.taskProposal == null && it.planningProposal == null && it.domainProposal == null && it.answer.isEmpty() }) { "Invalid proposal order" }
                            val proposal = TaskChangeProposal.parse(event.data)
                            check(proposal.conversationId == owner && proposal.runId == runId && proposal.status == "draft") { "Invalid proposal identity" }
                            updateLast { it.copy(taskProposal = proposal) }
                            updateTask(proposal.operationId, TaskChangeState())
                        }
                        "planning_proposal" -> {
                            check(api.supportsPlanningProposals && state.value.exchanges.last().acceptsProposal()) { "Invalid planning proposal order" }
                            val proposal = PlanningProposal.parse(event.data)
                            check(proposal.conversationId == owner && proposal.runId == runId) { "Invalid planning proposal identity" }
                            updateLast { it.copy(planningProposal = proposal) }
                        }
                        "domain_proposal" -> {
                            check(api.supportsDomainProposals) { "Unnegotiated domain proposal" }
                            check(state.value.exchanges.last().acceptsProposal()) { "Invalid proposal order" }
                            val proposal = DomainProposal.parse(event.data)
                            check(proposal.conversationId == owner && proposal.runId == runId) { "Invalid proposal identity" }
                            updateLast { it.copy(domainProposal = proposal) }
                            domainProposals.add(proposal)
                        }
                        "tracking_proposal" -> {
                            check(api.supportsTrackingProposals) { "Unnegotiated tracking proposal" }
                            check(state.value.exchanges.last().let { it.cards.isEmpty() && it.taskCards.isEmpty() && it.proposal == null && it.planningProposal == null && it.domainProposal == null && it.answer.isEmpty() }) { "Invalid card order" }
                            val proposal = TrackingProposal.parse(event.data)
                            updateLast { it.copy(proposal = proposal) }
                            mutableState.value = state.value.let { it.copy(proposals = it.proposals + (proposal.id to ProposalState())) }
                        }
                        "tracking_result" -> {
                            check(state.value.exchanges.last().let { it.reviewLater && it.trackingResult == null }) { "Unexpected tracking result" }
                            check(event.data["status"]?.jsonPrimitive?.content in setOf("recorded", "not_recorded")) { "Invalid tracking result" }
                            updateLast { it.copy(trackingResult = event.data) }
                        }
                        "text_delta" -> {
                            event.data["dismissed_proposal_id"]?.jsonPrimitive?.content?.let(domainProposals::dismissed)
                            updateLast { it.copy(answer = it.answer + event.data.getValue("text").jsonPrimitive.content,
                                askUser = event.data["ask_user"]?.jsonObject?.let(AssistantQuestion::parse) ?: it.askUser) }
                        }
                        "answer_reset" -> {
                            // The streamed attempt became a tool call or was rejected: drop its text and cards.
                            // Proposals are never retracted (docs/assistant.md, issue #287).
                            skippedRetiredCard = false
                            updateLast { it.copy(answer = "", cards = emptyList(), taskCards = emptyList(), cardOrder = emptyList()) }
                        }
                        "tool_started", "tool_completed" -> {
                            val steps = state.value.exchanges.last().steps.progress(event)
                            updateLast { it.copy(steps = steps) }
                            mutableState.value = state.value.copy(readingPlan = steps.any { it.ok == null })
                        }
                        "navigation" -> {
                            destination = AssistantNavigation.parse(event.data)
                            if (ambient && destination != null) updateLast { it.copy(navigation = destination) }
                        }
                        "handoff" -> {
                            check(ambient && owner == id) { "Unexpected conversation handoff" }
                            val target = event.data.uuid("conversation_id")
                            check(target != id && state.value.exchanges.last().acceptsProposal()) { "Invalid conversation handoff" }
                            owner = target
                            updateLast { it.copy(internalConversationId = target) }
                        }
                        "confirmation_required" -> {
                            check(ambient || screen?.page == AssistantPage.assistant) { "Unexpected confirmation policy" }
                            updateLast { it.copy(reviewLater = false) }
                        }
                        "completed" -> {
                            check(owner != id || destination != null || skippedRetiredCard || state.value.exchanges.last().let {
                                it.answer.isNotBlank() || it.cards.isNotEmpty() || it.taskCards.isNotEmpty() || it.hasProposal ||
                                    it.trackingResult != null
                            }) { "Empty response" }
                            if (ambient && pausedDrafts.isNotEmpty() && event.data["preserve_task_drafts"]?.jsonPrimitive?.booleanOrNull == true) {
                                pausedDrafts.forEach { operation ->
                                    state.value.taskChanges[operation]?.takeIf { it.status == "suspended" }?.let {
                                        updateTask(operation, it.copy(status = "pending"))
                                    }
                                }
                            }
                            completed = true
                        }
                        "failed" -> throw java.io.IOException(event.data.getValue("message").jsonPrimitive.content)
                        "stopped" -> { state.value.exchanges.last().taskProposal?.let { updateTask(it.operationId, TaskChangeState(status = "invalid")) }; updateLast { it.copy(status = "Stopped") }; throw CancellationException("Stopped") }
                        else -> error("Unsupported Assistant event")
                    }
                }
                if (!completed) {
                    val last = state.value.exchanges.last()
                    val message = if (last.reviewLater && last.trackingResult == null)
                        "Connection lost. Check whether the change was saved before asking again."
                    else if (ambient) "Connection lost. Refresh the previous response."
                    else "Connection lost before the response finished. Please retry."
                    throw java.io.IOException(message)
                }
                completedRuns += owner to runId
                updateLast { it.copy(status = "Complete") }
                state.value.exchanges.last().taskProposal?.let { proposal ->
                    // Only a saved terminal response activates a draft. HTTP owns later execution state.
                    replacePreviousTasks(proposal.conversationId)
                    updateTask(proposal.operationId, TaskChangeState(status = "pending", sourceCompleted = true))
                }
                if (!ambient) destination?.let { navigationRequests.trySend(it) }
                if (owner != id) {
                    try {
                        api.acknowledge(owner, runId)
                        if (epoch == generation && run == runId) completedRuns.remove(owner to runId)
                    } catch (cancelled: CancellationException) {
                        throw cancelled
                    } catch (_: Exception) {
                    }
                }
            } catch (cancelled: CancellationException) { throw cancelled
            } catch (error: Exception) {
                if (epoch == generation && run == runId) {
                    state.value.exchanges.last().taskProposal?.let { updateTask(it.operationId, TaskChangeState(status = "invalid")) }
                    if (error is AssistantEndedException) mutableState.value = state.value.copy(ended = error.message)
                    val rejected = sequence == 0 && error is AssistantHttpException && error.statusCode in setOf(400, 401, 403, 409, 422)
                    if (rejected || error is ReviewRejectedException || error is AssistantEndedException || error !is java.io.IOException) outbox?.remove(runId)
                    val waiting = outbox?.wait(runId) == true
                    updateLast {
                        it.copy(status = if (waiting) "Waiting for connection" else "Interrupted", reviewLater = it.reviewLater && !rejected, error = when {
                            waiting -> savedLocally
                            error is java.io.IOException -> error.message
                            ambient -> "Response interrupted. Refresh the previous response."
                            else -> "Response interrupted. Please retry."
                        })
                    }
                }
            } finally {
                outbox?.wait(runId)
                if (epoch == generation && run == runId) {
                    mutableState.value = state.value.copy(busy = false, readingPlan = false)
                    run = null
                    if (slots.value.any { it.status == "Complete" }) loadConversation(conversation)
                }
            }
        }
        return runId
    }

    suspend fun reviewRequest(path: String, body: JsonObject? = null): JsonObject = transportFactory().reviewRequest(path, body)

    internal suspend fun undoTracking(exchange: AssistantExchange): Result<Unit> {
        return try {
            val api = transportFactory()
            check(exchange.expectedServer == api.serverIdentity && isCurrentServer(api.serverIdentity)) {
                "Return to the original server to undo this change."
            }
            val reply = api.reviewRequest("runs/${exchange.runId}/undo", JsonObject(emptyMap()))
            check(reply.text("status") == "undone") { "Could not verify that the change was undone." }
            if (isCurrentServer(api.serverIdentity)) mutableState.value = state.value.copy(exchanges = state.value.exchanges.map {
                if (it.runId == exchange.runId) it.copy(trackingResult = reply) else it
            })
            Result.success(Unit)
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (error: Exception) {
            Result.failure(error)
        }
    }

    internal fun planningAction(proposal: PlanningProposal, action: PlanningAction) {
        val api = transport ?: return
        val exchange = state.value.exchanges.find { it.planningProposal == proposal } ?: return
        val prior = state.value.planningChanges[proposal.id] ?: PlanningProposalState()
        val expected = if (action == PlanningAction.Check) "unknown" else "pending"
        if (exchange.status != "Complete" || prior.busy || prior.status != expected) return
        val epoch = generation
        fun update(value: PlanningProposalState) {
            if (generation == epoch) {
                mutableState.value = state.value.copy(planningChanges = state.value.planningChanges + (proposal.id to value))
            }
        }
        update(prior.copy(busy = true))
        scope.launch {
            try {
                if (transportFactory().serverIdentity != api.serverIdentity) {
                    update(prior.copy(message = "Switch back to the server where you made this proposal."))
                    return@launch
                }
                val body = if (action == PlanningAction.Check) null else JsonObject(emptyMap())
                val reply = api.reviewRequest("planning-proposals/${proposal.id}${action.suffix}", body)
                update(PlanningProposalState.parse(reply, proposal.id))
            } catch (error: CancellationException) {
                throw error
            } catch (_: Exception) {
                update(PlanningProposalState("unknown", "The result could not be checked. Check it again when connected."))
            }
        }
    }

    suspend fun conversationHistory(before: String?, archived: Boolean = false): AssistantHistoryPage {
        val api = transportFactory()
        if (!archived) return api.conversationHistory(before)
        return AssistantHistoryPage.parse(api.reviewRequest("conversations?archived=true" + (before?.let { "&before=$it" } ?: "")))
    }

    internal suspend fun control(action: String, id: String? = conversation, runId: String? = null) {
        if (id == null) return
        val api = transportFactory()
        if (!isCurrentServer(api.serverIdentity)) return
        val result = api.reviewRequest("conversations/$id/control", buildJsonObject {
            put("action", action)
            if (action == "delete") put("confirmed", true)
            if (runId != null) put("run_id", runId)
        })
        if (!isCurrentServer(api.serverIdentity)) return
        if (action == "continue") loadConversation(result.field("conversation_id"))
        if (conversation != id) return
        when (action) {
            "delete" -> newConversation()
            "ask", "inherit" -> mutableState.value = state.value.copy(askBefore = result.field("ask_before") == "true")
        }
    }

    internal fun updateConversation(action: String, runId: String? = null) {
        scope.launch {
            try { control(action, runId = runId) }
            catch (error: CancellationException) { throw error }
            catch (_: Exception) { mutableState.value = state.value.copy(historyError = "Could not update this conversation.") }
        }
    }

    fun restoreConversation() {
        if (restored || historySelection == null || state.value.exchanges.isNotEmpty()) return
        restored = true
        loadConversation()
    }

    internal fun restoreAmbientConversation() {
        if (!ambient || state.value.busy || state.value.historyLoading || (conversation != null && !state.value.needsAmbientRefresh)) return
        val epoch = generation
        mutableState.value = state.value.copy(historyLoading = true, historyError = null)
        scope.launch {
            try {
                val api = transportFactory()
                check(isCurrentServer(api.serverIdentity) && (transport == null || transport?.serverIdentity == api.serverIdentity))
                val id = conversation ?: api.createAmbient()
                val saved = api.refreshTranscript(id)?.bindServer(api.serverIdentity)
                if (epoch != generation || !isCurrentServer(api.serverIdentity)) return@launch
                if (saved == null) selectConversation(api, id)
                else {
                    check(saved.id == id)
                    restoreTranscript(api, saved)
                    mutableState.value = saved.state
                }
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (error: Exception) {
                if (epoch == generation) mutableState.value = state.value.copy(historyError = error.message ?: "Could not open Ambient Assistant.")
            } finally {
                if (epoch == generation) mutableState.value = state.value.copy(historyLoading = false)
            }
        }
    }

    private fun AssistantTranscript.bindServer(server: String) = copy(
        state = state.copy(exchanges = state.exchanges.map { it.copy(expectedServer = server) }),
    )

    fun refreshConversation(resume: Boolean) = loadConversation(conversation, resume, transport?.serverIdentity)

    fun openConversation(id: String, resume: Boolean = true, onResult: (Boolean) -> Unit) = loadConversation(id, resume = resume, onResult = onResult)

    internal fun restoreHandoff(id: String, expectedServer: String?, resume: Boolean = false,
                                canSelect: () -> Boolean = { true }, onResult: (Boolean) -> Unit) {
        restored = true
        loadConversation(id, resume = resume, expectedServer = expectedServer, canSelect = canSelect, onResult = onResult)
    }

    private fun selectConversation(api: AssistantTransport, id: String) {
        transport = api
        conversation = id
        historyServer = api.serverIdentity
        if (!ambient) historySelection?.write(api.serverIdentity, id)
    }

    private fun restoreTranscript(api: AssistantTransport, saved: AssistantTranscript) {
        domainProposals.restore(saved.domainChanges)
        selectConversation(api, saved.id)
        slots.value = slots.value.filterNot { slot -> saved.state.exchanges.any { it.runId == slot.runId } }
        queued.removeAll(saved.state.exchanges.filter { it.status != "Response in progress" }.map { it.runId }.toSet())
        queueSize.value = queued.size
        completedRuns.clear()
        completedRuns += saved.unacknowledged.map { saved.id to it }
    }

    private fun loadConversation(id: String? = null, resume: Boolean = false, expectedServer: String? = null,
                                 canSelect: () -> Boolean = { true },
                                 onResult: (Boolean) -> Unit = {}) {
        if (state.value.busy || state.value.historyLoading) { onResult(false); return }
        mutableState.value = state.value.copy(historyLoading = true, historyError = null)
        scope.launch {
            try {
                val api = transportFactory()
                check((expectedServer == null || api.serverIdentity == expectedServer) && isCurrentServer(api.serverIdentity)) { "Server changed. Open conversation history for this server." }
                if (id == null) historyServer = api.serverIdentity
                val key = id ?: api.selectedConversation(historySelection?.read(api.serverIdentity)) ?: return@launch
                taskRecovery?.closePendingConversation(api, key)
                val saved = api.openConversation(key, resume).bindServer(api.serverIdentity)
                check(saved.id == key && isCurrentServer(api.serverIdentity))
                if (!canSelect()) { onResult(false); return@launch }
                generation++
                restoreTranscript(api, saved)
                startNew = false
                mutableState.value = saved.state
                onResult(true)
            } catch (error: CancellationException) {
                throw error
            } catch (error: Exception) {
                if (id == null && error is ReviewRejectedException && error.status == 404) {
                    historyServer?.let { historySelection?.write(it, null) }
                    mutableState.value = state.value.copy(historyRestoreFailed = false)
                } else {
                    mutableState.value = state.value.copy(historyError = error.message ?: "Could not open the conversation.",
                        historyRestoreFailed = id == null || state.value.historyRestoreFailed)
                }
                onResult(false)
            } finally {
                mutableState.value = state.value.copy(historyLoading = false)
            }
        }
    }

    fun checkTracking(runId: String) {
        scope.launch {
            try {
                val api = transportFactory()
                val exchange = state.value.exchanges.firstOrNull { it.runId == runId } ?: return@launch
                if (api.serverIdentity != exchange.expectedServer || !isCurrentServer(api.serverIdentity)) return@launch
                val result = api.reviewRequest("tracking-results/$runId")
                mutableState.value = state.value.copy(exchanges = state.value.exchanges.map {
                    if (it.runId == runId) it.copy(trackingResult = result) else it
                })
            } catch (_: Exception) { /* The visible unresolved state remains retryable. */ }
        }
    }

    private fun updateTask(operation: String, value: TaskChangeState) {
        mutableState.value = state.value.copy(taskChanges = state.value.taskChanges + (operation to value))
    }

    suspend fun descriptionReview(proposal: TaskChangeProposal): TaskChangeProposal {
        check(proposal.descriptionReview)
        val full = (transport ?: error("Assistant unavailable")).taskReview(proposal.id)
        check(full.id == proposal.id && full.operationId == proposal.operationId && full.contentHash == proposal.contentHash && full.conversationId == proposal.conversationId && full.runId == proposal.runId)
        return full
    }

    fun confirmTask(proposal: TaskChangeProposal) {
        var current = state.value.taskChanges[proposal.operationId] ?: return
        if (proposal.creationOnly && current.status == "suspended") return
        val recovered = taskRecovery?.state?.value?.items?.lastOrNull { it.record.operationId == proposal.operationId }
        if (recovered != null) {
            if (!recovered.record.resolved) return
            val kept = proposal.creationOnly && current.status == "pending" && current.result?.status == "pending" && current.result?.submission == null
            if (!kept || recovered.result?.receipt != null) current = current.copy(status = recovered.result?.status ?: current.status, result = recovered.result)
        }
        if ((state.value.busy && proposal.creationOnly) || current.busy || current.status != "pending" || !current.sourceCompleted) return
        val api = transport ?: return
        val epoch = generation
        taskRecovery?.confirm(proposal.copy(sourceCompleted = true, status = "pending"), api.serverIdentity) { result ->
            if (epoch == generation) updateTask(proposal.operationId, current.copy(status = result?.status ?: "unknown", result = result))
        }
    }

    fun checkTask(proposal: TaskChangeProposal) = taskAction(proposal) { api -> api.taskStatus(proposal.operationId) }
    fun keepTask(proposal: TaskChangeProposal) {
        if (state.value.busy) return
        taskAction(proposal, restorePrevious = true) { api -> api.keepTask(proposal.id) }
    }
    fun dismissTask(proposal: TaskChangeProposal) = taskAction(proposal) { api -> api.dismissTask(proposal.id) }

    private fun taskAction(proposal: TaskChangeProposal, restorePrevious: Boolean = false, action: suspend (AssistantTransport) -> TaskOperationResult?) {
        val current = state.value.taskChanges[proposal.operationId] ?: return
        if (current.busy) return
        val epoch = generation
        updateTask(proposal.operationId, current.copy(busy = true, error = null))
        scope.launch {
            try {
                val result = action(transport ?: error("Assistant unavailable"))
                if (epoch != generation) return@launch
                check(result == null || (result.operationId == proposal.operationId && result.proposalId == proposal.id))
                val live = state.value.taskChanges[proposal.operationId] ?: current
                val status = if (live.status == "suspended" && result?.status == "pending" && (!restorePrevious || state.value.busy)) "suspended" else result?.status ?: "checking"
                updateTask(proposal.operationId, live.copy(status = status, busy = false, result = result ?: live.result))
            } catch (error: Exception) {
                if (epoch == generation) updateTask(proposal.operationId, (state.value.taskChanges[proposal.operationId] ?: current).copy(busy = false, error = "Could not check task changes. Check your connection and try again."))
            }
        }
    }

    private fun replacePreviousTasks(owner: String) {
        val drafts = state.value.exchanges.mapNotNull { it.taskProposal } + state.value.refreshedTaskProposals
        val owned = drafts.filter { it.conversationId == owner }.map { it.operationId }.toSet()
        mutableState.value = state.value.copy(taskChanges = state.value.taskChanges.mapValues { (operation, value) ->
            if (operation in owned && value.status in setOf("pending", "suspended")) value.copy(status = "replaced") else value
        })
    }

    fun refreshTask(proposal: TaskChangeProposal) {
        val current = state.value.taskChanges[proposal.operationId] ?: return
        if (current.busy) return
        val epoch = generation
        updateTask(proposal.operationId, current.copy(busy = true, error = null))
        scope.launch {
            try {
                val next = (transport ?: error("Assistant unavailable")).refreshTask(proposal.id)
                if (epoch != generation) return@launch
                check(next.id != proposal.id && next.operationId != proposal.operationId && next.conversationId == proposal.conversationId && next.sourceCompleted && next.status == "pending")
                updateTask(proposal.operationId, current.copy(status = "replaced"))
                mutableState.value = state.value.copy(refreshedTaskProposals = state.value.refreshedTaskProposals + next)
                replacePreviousTasks(next.conversationId)
                updateTask(next.operationId, TaskChangeState(status = "pending", sourceCompleted = true))
            } catch (error: Exception) {
                if (epoch == generation) updateTask(proposal.operationId, current.copy(error = "Could not refresh review. Check the result or make a new request."))
            }
        }
    }

    private fun updateProposal(id: String, change: (ProposalState) -> ProposalState) {
        val current = state.value.proposals[id] ?: return
        mutableState.value = state.value.copy(proposals = state.value.proposals + (id to change(current)))
    }

    /** A choice chip fills the card; confirming it is still a separate tap. */
    fun chooseProposal(id: String, taskTypeId: Int) = updateProposal(id) { if (it.status == ProposalStatus.Pending) it.copy(chosen = taskTypeId) else it }
    fun dismissProposal(id: String) = updateProposal(id) { if (it.status == ProposalStatus.Pending) it.copy(status = ProposalStatus.Dismissed) else it }
    fun proposalApplying(id: String, view: ProposalView?) = updateProposal(id) { it.copy(applying = view) }
    fun proposalApplied(id: String, record: com.timebox.android.ui.day.RecordRef, operationId: String?, stopped: Boolean = false) =
        updateProposal(id) { it.copy(status = ProposalStatus.Applied, record = record, operationId = operationId, stopped = stopped, applying = null) }
    /** Undo means the change never happened: the card may be confirmed again until it expires. */
    fun operationUndone(operationId: String) = state.value.proposals.filterValues { it.operationId == operationId }.keys
        .forEach { id -> updateProposal(id) { it.copy(status = ProposalStatus.Pending, record = null, operationId = null) } }

    fun stop() {
        if (!state.value.busy || state.value.exchanges.lastOrNull()?.status == "Complete") return
        val id = conversation
        val runId = run
        if (runId != null) local?.remove(runId)
        val api = transport
        run = null
        job?.cancel()
        state.value.exchanges.last().taskProposal?.let { updateTask(it.operationId, TaskChangeState(status = "invalid")) }
        updateLast { it.copy(status = "Stopped") }
        mutableState.value = state.value.copy(busy = false, readingPlan = false)
        if (id != null && runId != null && api != null) scope.launch { runCatching { api.stop(id, runId) } }
    }

    fun retry() {
        if (ambient) return restoreAmbientConversation()
        if (state.value.busy || state.value.ended != null) return
        val last = state.value.exchanges.lastOrNull() ?: return
        if (last.status !in listOf("Stopped", "Interrupted")) return
        if (!last.reviewLater || last.canRetryResponse) send(last.question, false, last.expectedServer, last.screen, last.voice)
    }

    internal fun resetAmbientAccount() {
        check(ambient)
        queued.clear()
        slots.value = emptyList()
        queueSize.value = 0
        generation++
        job?.cancel()
        conversation = null
        transport = null
        run = null
        completedRuns.clear()
        domainProposals.clear()
        mutableState.value = AssistantState()
    }

    fun newConversation() {
        if (ambient || state.value.historyLoading) return
        val previousApi = transport
        val previousId = conversation
        if (previousApi != null && previousId != null) {
            try { taskRecovery?.journal?.closeLater(previousApi.serverIdentity, previousId) }
            catch (_: Exception) { mutableState.value = state.value.copy(ended = "Could not save conversation closure. Try again."); return }
        }
        generation++
        job?.cancel()
        restored = true
        queued.clear()
        slots.value = emptyList()
        queueSize.value = 0
        startNew = true
        val old = conversation
        val api = transport
        conversation = null; transport = null; run = null; completedRuns.clear()
        historyServer?.let { historySelection?.write(it, null) }
        historyServer = null
        domainProposals.clear()
        mutableState.value = AssistantState()
        if (old != null && api != null) scope.launch {
            runCatching { if (taskRecovery == null) api.delete(old) else taskRecovery.closePendingConversation(api, old) }
        }
    }
}
