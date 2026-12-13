package com.timebox.android.ui.assistant

import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.*
import org.junit.Assert.*
import org.junit.Test
import java.util.UUID

@OptIn(ExperimentalCoroutinesApi::class)
class AssistantHistoryTest {
    private val conversation = UUID.randomUUID().toString()
    private val runId = UUID.randomUUID().toString()
    private val planningId = UUID.randomUUID().toString()
    private val date = "2026-09-25T12:00:00Z"

    private fun saved(closed: Boolean = false) = AssistantTranscript.parse(Json.parseToJsonElement("""
        {
            "conversation_id": "$conversation",
            "closed_at": ${if (closed) "\"$date\"" else "null"},
            "capabilities": ["activity_cards_v1"],
            "attempts": [{
                "run_id": "$runId", "question": "Show my plan", "answer": "Saved answer",
                "status": "completed", "acknowledged": false, "error": null,
                "cards": [{
                    "schema_version": 1, "snapshot_id": "old-plan", "date": "2026-09-25",
                    "reporting_timezone": "UTC", "read_at": "$date",
                    "planned_blocks": [{
                        "start_minute": 540, "end_minute": 600, "name": "Workshop",
                        "task_type": "Work", "task_id": null, "task_title": null
                    }]
                }], "task_proposals": [], "planning_proposal": {
                    "review": {"schema_version": 1, "proposal_id": "$planningId", "conversation_id": "$conversation",
                        "originating_run_id": "$runId", "action": "create_planned_block", "title": "Plan Workshop",
                        "details": ["Tomorrow at 9 AM"], "confirm_label": "Create Planned Block", "expires_at": "$date"},
                    "result": {"schema_version": 1, "proposal_id": "$planningId", "status": "applied", "committed_at": "$date"}
                }, "domain_proposals": [{
                    "schema_version": 1, "proposal_id": "goal", "conversation_id": "$conversation", "run_id": "$runId",
                    "kind": "time_goal", "applier": "server", "title": "Weekly goal", "changes": [{"summary": "One hour"}],
                    "proposed_at": "$date", "expires_at": "$date", "status": "stale",
                    "receipt": {"outcome": "stale", "message": "Goal changed"}
                }], "tracking_proposal": {
                    "schema_version": 1, "proposal_id": "tracking", "action": "stop",
                    "task_types": [], "block_name": null, "at": null,
                    "proposed_at": "$date", "expires_at": "2026-09-25T12:15:00Z"
                }, "tracking_proposal_status": "expired", "tracking_mode": "confirm", "tracking_result": null
            }]
        }
    """).jsonObject)

    @Test fun `restarted controller restores cards and acknowledges the visible answer before continuing`() = runTest {
        val selection = Selection().apply { write("test", conversation) }
        val api = Transport()
        val controller = AssistantController(backgroundScope, historySelection = selection) { api }
        controller.restoreConversation()
        assertTrue(controller.state.value.historyLoading)
        runCurrent()
        val exchange = controller.state.value.exchanges.single()
        assertEquals("Saved answer", exchange.answer)
        assertEquals(listOf("old-plan"), exchange.cardOrder)
        assertEquals("Workshop", exchange.cards.single().blocks.single().title)
        assertEquals("expired", exchange.historicalTrackingStatus)
        assertTrue(controller.state.value.proposals.isEmpty())
        assertTrue(exchange.proposal!!.stop)
        assertEquals("Plan Workshop", exchange.planningProposal!!.title)
        assertEquals("applied", controller.state.value.planningChanges.getValue(planningId).status)
        assertEquals("Weekly goal", exchange.domainProposal!!.title)
        assertEquals(DomainProposalState(DomainProposalStatus.Stale, "Goal changed"),
            controller.domainProposals.states.value.getValue("goal"))
        controller.send("Continue")
        runCurrent()
        assertEquals(listOf("read:$conversation", "ack:$conversation:$runId", "stream:$conversation:Continue"), api.calls)
        assertEquals("Follow-up answer", controller.state.value.exchanges.last().answer)
        controller.newConversation()
        runCurrent()
        assertNull(selection.read("test"))
        assertEquals("close:$conversation", api.calls.last())
    }

    @Test fun `closed selection stays read only until explicitly resumed`() = runTest {
        val selection = Selection().apply { write("test", conversation) }
        val api = Transport(closed = true)
        val controller = AssistantController(backgroundScope, historySelection = selection) { api }
        controller.restoreConversation()
        runCurrent()
        assertTrue(controller.state.value.historyClosed)
        controller.send("Skip reopening")
        runCurrent()
        assertEquals(listOf("read:$conversation"), api.calls)
        controller.refreshConversation(resume = true)
        runCurrent()
        assertFalse(controller.state.value.historyClosed)
        assertEquals("resume:$conversation", api.calls.last())
    }

    @Test fun `restoring a handoff selects its saved answer and keeps the prior conversation available`() = runTest {
        val target = UUID.randomUUID().toString()
        val selection = Selection().apply { write("test", conversation) }
        val api = Transport(handoff = target)
        val controller = AssistantController(backgroundScope, historySelection = selection) { api }
        controller.restoreConversation()
        runCurrent()
        controller.restoreHandoff(target, "test") { assertTrue(it) }
        runCurrent()

        assertEquals(target, selection.read("test"))
        assertEquals("Combined answer", controller.state.value.exchanges.single().answer)
        controller.openConversation(conversation) { assertTrue(it) }
        runCurrent()
        assertEquals("Saved answer", controller.state.value.exchanges.single().answer)
        assertEquals(listOf("read:$conversation", "read:$target", "resume:$conversation"), api.calls)
    }

    @Test fun `transcript restores server task cards and proposal results`() {
        val fixture = Json.parseToJsonElement(javaClass.getResource("/assistant-tasks.json")!!.readText()).jsonObject
        val review = fixture.getValue("proposal").jsonObject
        val savedConversation = review.text("conversation_id")
        val savedRun = review.text("originating_run_id")
        val transcript = AssistantTranscript.parse(buildJsonObject {
            put("conversation_id", savedConversation)
            put("closed_at", JsonNull)
            putJsonArray("capabilities") {}
            putJsonArray("attempts") {
                add(buildJsonObject {
                    put("run_id", savedRun)
                    put("question", "Show my saved tasks")
                    put("answer", "")
                    put("status", "completed")
                    put("acknowledged", true)
                    put("tracking_mode", "confirm")
                    putJsonArray("cards") { add(fixture.getValue("card")) }
                    putJsonArray("task_proposals") {
                        add(buildJsonObject {
                            put("review", JsonObject(review + mapOf(
                                "status" to JsonPrimitive("applied"), "source_completed_at" to JsonPrimitive(date),
                            )))
                            put("result", fixture.getValue("result"))
                        })
                    }
                })
            }
        })
        val exchange = transcript.state.exchanges.single()
        assertEquals(4, exchange.taskCards.single().rows.size)
        assertEquals(exchange.taskCards.single().id, exchange.cardOrder.single())
        val change = transcript.state.taskChanges.getValue(exchange.taskProposal!!.operationId)
        assertTrue(change.sourceCompleted)
        assertEquals("applied", change.status)
        assertNotNull(change.result!!.receipt)
        assertTrue(transcript.unacknowledged.isEmpty())
    }

    private class Selection : AssistantConversationSelection {
        private val values = mutableMapOf<String, String?>()
        override fun read(server: String) = values[server]
        override fun write(server: String, conversation: String?) { values[server] = conversation }
    }

    private inner class Transport(private val closed: Boolean = false, private val handoff: String? = null) : AssistantTransport {
        val calls = mutableListOf<String>()
        override suspend fun openConversation(id: String, resume: Boolean): AssistantTranscript {
            calls += if (resume) "resume:$id" else "read:$id"
            if (id == handoff) return AssistantTranscript(id, emptySet(),
                AssistantState(exchanges = listOf(AssistantExchange("Compare plans", "Combined answer", "Complete"))), emptyList())
            return saved(closed && !resume)
        }
        override suspend fun create(): String = error("History must reuse the conversation ID")
        override suspend fun delete(conversation: String) { calls += "close:$conversation" }
        override suspend fun stop(conversation: String, run: String) = Unit
        override suspend fun acknowledge(conversation: String, run: String) { calls += "ack:$conversation:$run" }
        override fun stream(conversation: String, run: String, message: String) = flowOf(
            event("started", 1, run), event("text_delta", 2, run), event("completed", 3, run),
        ).also { calls += "stream:$conversation:$message" }
        private fun event(kind: String, sequence: Int, run: String) = AssistantEvent(kind, buildJsonObject {
            put("run_id", run)
            put("sequence", sequence)
            if (kind == "text_delta") put("text", "Follow-up answer")
        })
    }
}
