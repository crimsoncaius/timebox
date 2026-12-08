package com.timebox.android.ui.assistant

import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import java.io.IOException
import java.util.UUID

@OptIn(ExperimentalCoroutinesApi::class)
class PlanningProposalTest {
    @Test fun `a lost confirmation response can be checked without executing again`() = runTest {
        val api = PlanningTransport()
        val controller = AssistantController(this) { api }
        controller.send("Create Project Launch")
        advanceUntilIdle()
        val exchange = controller.state.value.exchanges.single()
        assertEquals("Complete", exchange.status)
        val proposal = checkNotNull(exchange.planningProposal)
        assertEquals(listOf("Review Project Launch"), proposal.details)

        controller.planningAction(proposal, PlanningAction.Confirm)
        controller.planningAction(proposal, PlanningAction.Confirm)
        advanceUntilIdle()
        assertEquals("unknown", controller.state.value.planningChanges[proposal.id]?.status)
        assertEquals(listOf("planning-proposals/${proposal.id}/confirm"), api.requests)

        controller.planningAction(proposal, PlanningAction.Check)
        advanceUntilIdle()
        assertEquals("applied", controller.state.value.planningChanges[proposal.id]?.status)
        assertEquals("planning-proposals/${proposal.id}", api.requests.last())
    }

    @Test fun `an interrupted response cannot confirm a planning proposal`() = runTest {
        val api = PlanningTransport(completes = false)
        val controller = AssistantController(this) { api }
        controller.send("Create Project Launch")
        advanceUntilIdle()
        val exchange = controller.state.value.exchanges.single()
        assertEquals("Interrupted", exchange.status)
        controller.planningAction(checkNotNull(exchange.planningProposal), PlanningAction.Confirm)
        advanceUntilIdle()
        assertEquals(emptyList<String>(), api.requests)
        assertNull(controller.state.value.planningChanges[exchange.planningProposal.id])
    }
}

private class PlanningTransport(private val completes: Boolean = true) : AssistantTransport {
    private val conversation = UUID.randomUUID().toString()
    private val id = UUID.randomUUID().toString()
    val requests = mutableListOf<String>()
    override val supportsPlanningProposals = true
    override suspend fun create() = conversation
    override suspend fun delete(conversation: String) = Unit
    override suspend fun stop(conversation: String, run: String) = Unit
    override suspend fun acknowledge(conversation: String, run: String) = Unit

    override fun stream(conversation: String, run: String, message: String) = flow {
        emit(AssistantEvent("started", buildJsonObject { put("run_id", run); put("sequence", 1) }))
        emit(AssistantEvent("planning_proposal", buildJsonObject {
            put("run_id", run)
            put("sequence", 2)
            put("schema_version", 1)
            put("proposal_id", id)
            put("conversation_id", conversation)
            put("originating_run_id", run)
            put("action", "create_project")
            put("title", "Create Project Launch")
            putJsonArray("details") { add(kotlinx.serialization.json.JsonPrimitive("Review Project Launch")) }
            put("confirm_label", "Create Project")
            put("expires_at", "2030-01-01T00:15:00Z")
        }))
        if (completes) emit(AssistantEvent("completed", buildJsonObject { put("run_id", run); put("sequence", 3) }))
    }

    override suspend fun reviewRequest(path: String, body: JsonObject?): JsonObject {
        requests += path
        if (body != null) throw IOException("Reply lost")
        return buildJsonObject {
            put("schema_version", 1)
            put("proposal_id", id)
            put("status", "applied")
            put("committed_at", "2030-01-01T00:00:00Z")
        }
    }
}
