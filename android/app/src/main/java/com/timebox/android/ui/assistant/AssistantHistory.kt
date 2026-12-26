package com.timebox.android.ui.assistant

import android.content.Context
import kotlinx.serialization.json.*
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId

/** Persist only the selected conversation ID, scoped to the configured server and API key. */
interface AssistantConversationSelection {
    fun read(server: String): String?
    fun write(server: String, conversation: String?)
}

class AndroidAssistantConversationSelection(context: Context) : AssistantConversationSelection {
    private val preferences = context.getSharedPreferences("assistant_conversations", Context.MODE_PRIVATE)
    override fun read(server: String): String? = preferences.getString(server, null)
    override fun write(server: String, conversation: String?) {
        preferences.edit().putString(server, conversation).apply()
    }
}

data class AssistantHistoryItem(val id: String, val title: String, val preview: String, val updated: Instant, val ambient: Boolean = false, val active: Boolean = false, val attention: Boolean = false)
data class AssistantHistoryPage(val items: List<AssistantHistoryItem>, val next: String?) {
    companion object {
        fun parse(data: JsonObject) = AssistantHistoryPage(
            data.getValue("items").jsonArray.map {
                val item = it.jsonObject
                AssistantHistoryItem(item.uuid("conversation_id"), item.text("title"), item.text("preview"),
                    Instant.parse(item.text("updated_at")), item.field("surface") == "ambient",
                    item.field("active") == "true", item.field("attention") == "true")
            },
            data.optionalText("next_before"),
        )
    }
}

data class AssistantTranscript(val id: String, val capabilities: Set<String>, val state: AssistantState, val unacknowledged: List<String>,
                               val domainChanges: Map<String, DomainProposalState> = emptyMap()) {
    companion object {
        private fun status(value: String) = when (value) {
            "completed" -> "Complete"
            "stopped" -> "Stopped"
            "interrupted" -> "Interrupted"
            "running" -> "Response in progress"
            else -> error("Unsupported response status")
        }

        fun parse(data: JsonObject): AssistantTranscript {
            val id = data.uuid("conversation_id")
            val pending = mutableListOf<String>()
            val proposals = mutableMapOf<String, TaskChangeState>()
            val planningChanges = mutableMapOf<String, PlanningProposalState>()
            val domainChanges = mutableMapOf<String, DomainProposalState>()
            val refreshed = mutableListOf<TaskChangeProposal>()
            val attempts = data.getValue("attempts").jsonArray.map { value ->
                val attempt = value.jsonObject
                val runId = attempt.uuid("run_id")
                val status = status(attempt.text("status"))
                if (status == "Complete" && !attempt.getValue("acknowledged").jsonPrimitive.boolean) pending += runId
                val cards = mutableListOf<AssistantCard>()
                val taskCards = mutableListOf<AssistantTaskCard>()
                val order = attempt.getValue("cards").jsonArray.map {
                    val card = it.jsonObject
                    when (card.integer("schema_version")) {
                        1 -> historicalPlan(card).also(cards::add).id
                        4 -> AssistantTaskCard.parse(card).also(taskCards::add).id
                        else -> AssistantCard.parse(card).also(cards::add).id
                    }
                }
                val reviews = attempt.getValue("task_proposals").jsonArray.map {
                    val payload = it.jsonObject
                    val proposal = TaskChangeProposal.parse(payload.getValue("review").jsonObject)
                    val result = TaskOperationResult.parse(payload.getValue("result").jsonObject)
                    check(proposal.conversationId == id && proposal.runId == runId &&
                        result.operationId == proposal.operationId && result.proposalId == proposal.id)
                    proposals[proposal.operationId] = TaskChangeState(result.status, proposal.sourceCompleted, result)
                    proposal
                }
                refreshed += reviews.drop(1)
                val planning = attempt.objectOrNull("planning_proposal")?.let { payload ->
                    PlanningProposal.parse(payload.getValue("review").jsonObject).also { proposal ->
                        check(proposal.conversationId == id && proposal.runId == runId)
                        planningChanges[proposal.id] = PlanningProposalState.parse(payload.getValue("result").jsonObject, proposal.id)
                    }
                }
                val domain = attempt["domain_proposals"]?.jsonArray?.singleOrNull()?.jsonObject?.let { payload ->
                    DomainProposal.parse(payload).also { proposal ->
                        check(proposal.conversationId == id && proposal.runId == runId)
                        domainChanges[proposal.id] = when (payload.text("status")) {
                            "draft" -> DomainProposalState(DomainProposalStatus.Pending, "Waiting for the response to finish.")
                            "invalid" -> DomainProposalState(DomainProposalStatus.Rejected, "The response did not finish.")
                            else -> domainState(200, payload)
                        }
                    }
                }
                (attempt.optionalText("created_at") ?: "") to AssistantExchange(
                    question = attempt.text("question"),
                    savedSteps = (attempt["steps"] as? JsonArray).orEmpty().mapNotNull { it.jsonPrimitive.contentOrNull },
                    answer = attempt.text("answer"),
                    askUser = attempt.objectOrNull("ask_user")?.let(AssistantQuestion::parse),
                    status = status,
                    error = attempt.optionalText("error"),
                    proposal = attempt.objectOrNull("tracking_proposal")?.let(TrackingProposal::parse),
                    cards = cards,
                    taskProposal = reviews.firstOrNull(),
                    taskCards = taskCards,
                    cardOrder = order,
                    reviewLater = attempt.text("tracking_mode") == "review_later",
                    runId = runId,
                    trackingResult = attempt.objectOrNull("tracking_result"),
                    planningProposal = planning,
                    domainProposal = domain,
                    historicalDomain = domain != null,
                    historicalTrackingStatus = attempt.optionalText("tracking_proposal_status"),
                )
            }
            val handoffs = (data["handoffs"] as? JsonArray).orEmpty().map { value ->
                val handoff = value.jsonObject
                (handoff.optionalText("created_at") ?: "\uffff") to AssistantExchange(
                    question = handoff.optionalText("question").orEmpty(),
                    status = status(handoff.optionalText("status") ?: "completed"),
                    runId = handoff.uuid("run_id"),
                    internalConversationId = handoff.uuid("conversation_id"),
                )
            }
            val exchanges = (attempts + handoffs).sortedBy { it.first }.map { it.second }
            val capabilities = data.getValue("capabilities").jsonArray.map { it.jsonPrimitive.content }.toSet()
            return AssistantTranscript(id, capabilities, AssistantState(
                exchanges = exchanges,
                taskChanges = proposals,
                planningChanges = planningChanges,
                refreshedTaskProposals = refreshed,
                askBefore = data.field("ask_before") == "true", ambientHistory = data.field("surface") == "ambient",
                historyClosed = data.optionalText("closed_at") != null,
                historyRunning = exchanges.any { it.status == "Response in progress" },
            ), pending, domainChanges)
        }
    }
}

private fun JsonObject.objectOrNull(key: String) = this[key]?.takeUnless { it == JsonNull }?.jsonObject

/** Version one used minute offsets and displayed only Planned Blocks. */
private fun historicalPlan(card: JsonObject): AssistantCard {
    val date = LocalDate.parse(card.text("date"))
    val zone = ZoneId.of(card.text("reporting_timezone"))
    fun at(minute: Int) = date.atStartOfDay().plusMinutes(minute.toLong()).atZone(zone).toInstant()
    val blocks = card.getValue("planned_blocks").jsonArray.map {
        val row = it.jsonObject
        val start = row.integer("start_minute")
        val end = row.integer("end_minute")
        val type = row.text("task_type")
        AssistantBlock("planned", at(start), at(end), false, end - start, end - start,
            row.optionalText("name") ?: row.optionalText("task_title") ?: type, type)
    }
    return AssistantCard(card.text("snapshot_id"), date, date, zone, Instant.parse(card.text("read_at")),
        "planned", null, false, blocks)
}
