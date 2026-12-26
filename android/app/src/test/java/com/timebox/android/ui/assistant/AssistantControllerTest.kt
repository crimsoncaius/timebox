package com.timebox.android.ui.assistant

import com.timebox.android.ui.dayChangedSince
import com.timebox.android.VoiceResult
import com.timebox.android.data.*
import com.timebox.android.data.remote.*
import com.timebox.android.quicktracking.explicitAssistantRequest
import com.timebox.android.ui.day.ArrivalTarget
import com.timebox.android.ui.day.TrackingHandoff
import com.timebox.android.ui.day.arrivalTargets
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.*
import kotlinx.coroutines.test.*
import kotlinx.serialization.json.*
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.Assert.*
import org.junit.Test
import okio.Buffer
import okio.buffer
import okio.source
import java.net.InetAddress
import java.net.ServerSocket
import java.time.LocalDate
import java.util.concurrent.CopyOnWriteArrayList

@OptIn(ExperimentalCoroutinesApi::class)
class AssistantControllerTest {
    @Test fun `first voice send restores the current transcript and navigates after completion`() = runBlocking {
        val id = "00000000-0000-0000-0000-000000000001"
        val previousRun = "00000000-0000-0000-0000-000000000002"
        val requests = CopyOnWriteArrayList<String>()
        val messages = CopyOnWriteArrayList<JsonObject>()
        val server = ServerSocket(0, 4, InetAddress.getByName("127.0.0.1"))
        val responder = launch(Dispatchers.IO) {
            repeat(4) {
                server.accept().use { socket ->
                    val source = socket.source().buffer()
                    val (method, path) = source.readUtf8LineStrict().split(' ')
                    val headers = generateSequence { source.readUtf8LineStrict().takeIf(String::isNotEmpty) }.toList()
                    val length = headers.firstOrNull { it.startsWith("Content-Length:", ignoreCase = true) }
                        ?.substringAfter(':')?.trim()?.toLong() ?: 0L
                    val body = source.readUtf8(length)
                    requests += "$method $path"
                    val reply = when (path) {
                        "/assistant/current" -> """{"id":"$id"}"""
                        "/assistant/conversations/$id" -> """{"conversation_id":"$id","capabilities":[],"attempts":[
                            {"run_id":"$previousRun","status":"completed","acknowledged":false,"cards":[],"task_proposals":[],
                            "question":"Prior question","answer":"Prior answer","tracking_mode":"confirm"}]}"""
                        "/assistant/conversations/$id/messages" -> {
                            val message = Json.parseToJsonElement(body).jsonObject
                            messages += message
                            val runId = message.getValue("run_id").jsonPrimitive.content
                            "event: started\ndata: {\"run_id\":\"$runId\",\"sequence\":1}\n\n" +
                                "event: navigation\ndata: {\"run_id\":\"$runId\",\"sequence\":2,\"page\":\"day\",\"date\":\"2026-12-11\"}\n\n" +
                                "event: completed\ndata: {\"run_id\":\"$runId\",\"sequence\":3}\n\n"
                        }
                        else -> ""
                    }
                    val data = reply.toByteArray()
                    val status = if (reply.isEmpty()) "204 No Content" else "200 OK"
                    socket.getOutputStream().apply {
                        write("HTTP/1.1 $status\r\nContent-Length: ${data.size}\r\nConnection: close\r\n\r\n".toByteArray())
                        write(data)
                        flush()
                    }
                }
            }
        }
        val scope = CoroutineScope(coroutineContext + SupervisorJob())
        try {
            val controller = AssistantController(scope) {
                assistantFixture(server.localPort)
            }
            controller.send("Open yesterday", voice = true, screen = AssistantScreenContext(AssistantPage.habits,
                date = "2026-12-12", habits = List(201) { AssistantScreenContext.Row(it, "🌱".repeat(501)) },
                tasks = List(201) { AssistantScreenContext.Row(it, "Task $it") }, selected_ids = (200 downTo 0).map(Int::toString)))
            assertEquals(AssistantNavigation(AssistantPage.day, LocalDate.parse("2026-12-11")),
                withTimeout(5_000) { controller.navigation.first() })
            assertEquals(listOf("POST /assistant/current", "GET /assistant/conversations/$id",
                "POST /assistant/conversations/$id/runs/$previousRun/ack", "POST /assistant/conversations/$id/messages"), requests)
            assertEquals(listOf("Prior question", "Open yesterday"), controller.state.value.exchanges.map { it.question })
            assertEquals("Complete", controller.state.value.exchanges.last().status)
            val message = messages.single()
            assertEquals("voice", message.getValue("input_mode").jsonPrimitive.content)
            assertTrue("Android streams ordinary replies (issue #287)",
                JsonPrimitive("answer_reset_v1") in message.getValue("capabilities").jsonArray)
            val screen = message.getValue("screen").jsonObject
            assertEquals("habits", screen.getValue("page").jsonPrimitive.content)
            assertEquals("2026-12-12", screen.getValue("date").jsonPrimitive.content)
            val habits = screen.getValue("habits").jsonArray
            assertEquals((0 until 200).map(Int::toString), habits.map { it.jsonObject.getValue("id").jsonPrimitive.content })
            assertEquals("🌱".repeat(500), habits.first().jsonObject.getValue("label").jsonPrimitive.content)
            assertEquals((0 until 200).map(Int::toString), screen.getValue("tasks").jsonArray.map { it.jsonObject.getValue("id").jsonPrimitive.content })
            assertEquals((200 downTo 1).map(Int::toString), screen.getValue("selected_ids").jsonArray.map { it.jsonPrimitive.content })
        } finally {
            scope.cancel()
            responder.cancel()
            server.close()
        }
    }

    @Test fun `explicit voice routing keeps the whole request and ordinary tracking stays eligible`() {
        assertEquals("Stop tracking and plan tomorrow", explicitAssistantRequest("Ask Timebox, Stop tracking and plan tomorrow"))
        assertEquals("Show my Time Goal", explicitAssistantRequest("ask the assistant: Show my Time Goal"))
        assertEquals("", explicitAssistantRequest("Ask Timebox"))
        assertNull(explicitAssistantRequest("Start tracking writing"))
        assertNull(explicitAssistantRequest("Ask Timeboxes for help"))
    }

    @Test fun `voice request stays bound to the server where it was captured`() = runTest {
        val api = Fake()
        val controller = AssistantController(backgroundScope) { api }
        controller.send("What is on my plan?", expectedServer = "another-server")
        runCurrent()
        val exchange = controller.state.value.exchanges.single()
        assertEquals("Interrupted", exchange.status)
        assertTrue(exchange.error.orEmpty().contains("original server"))
        assertEquals(0, api.streams)
    }

    @Test fun `retired payloads preserve text and all three supported cards in a completed response`() = runTest {
        val api = Fake()
        val controller = AssistantController(backgroundScope) { api }
        controller.send("Read saved response"); runCurrent()
        val events = Json.parseToJsonElement(javaClass.getResource("/assistant-historical-response.json")!!.readText()).jsonArray
        for (value in events) {
            val event = value.jsonObject
            api.events.emit(AssistantEvent(event.getValue("kind").jsonPrimitive.content,
                JsonObject(event.getValue("data").jsonObject + mapOf("run_id" to JsonPrimitive(api.run), "sequence" to JsonPrimitive(++api.sequence)))))
        }
        api.emit("eof"); runCurrent()
        val exchange = controller.state.value.exchanges.single()
        assertEquals("Complete", exchange.status)
        assertNull(exchange.error)
        assertEquals("Your saved response is still readable.", exchange.answer)
        assertEquals(listOf("blocks", "types"), exchange.cards.map { it.id })
        assertEquals(1, exchange.taskCards.size)
        assertEquals(listOf("blocks", "types", exchange.taskCards.single().id), exchange.cardOrder)
        controller.send("Follow up"); runCurrent()
        assertEquals(1, api.acks)
    }

    @Test fun `retired payload needs no capability and leaves a text only conversation readable`() = runTest {
        val api = Fake().apply { supportsActivityCards = false }
        val controller = AssistantController(backgroundScope) { api }
        controller.send("Read old plan"); runCurrent()
        api.events.emit(AssistantEvent("plan_card", buildJsonObject {
            put("run_id", api.run); put("sequence", ++api.sequence); put("schema_version", 1)
        }))
        api.emit("text_delta", "Historical answer"); api.emit("completed"); api.emit("eof"); runCurrent()
        val exchange = controller.state.value.exchanges.single()
        assertEquals("Complete", exchange.status)
        assertEquals("Historical answer", exchange.answer)
        assertTrue(exchange.cards.isEmpty())
        assertTrue(exchange.cardOrder.isEmpty())
        controller.send("New card without capability"); runCurrent(); api.card(); runCurrent()
        assertEquals("Interrupted", controller.state.value.exchanges.last().status)
    }

    @Test fun `retired card only response completes while a truly empty response is still rejected`() = runTest {
        val api = Fake()
        val controller = AssistantController(backgroundScope) { api }
        controller.send("Old card only"); runCurrent()
        api.events.emit(AssistantEvent("plan_card", buildJsonObject {
            put("run_id", api.run); put("sequence", ++api.sequence); put("schema_version", 1)
        }))
        api.emit("completed"); api.emit("eof"); runCurrent()
        assertEquals("Complete", controller.state.value.exchanges.single().status)
        assertTrue(controller.state.value.exchanges.single().cards.isEmpty())
        controller.send("Empty response"); runCurrent()
        api.emit("completed"); runCurrent()
        assertEquals(1, api.acks)
        assertEquals("Interrupted", controller.state.value.exchanges.last().status)
    }

    @Test fun `confirmed switch retains its valid view while the repository publishes the new activity`() = runTest {
        val now = java.time.Instant.parse("2026-09-25T12:50:00Z")
        val zone = java.time.ZoneId.of("UTC")
        val work = TaskTypeDto(1, "Work")
        val running = TaskTypeDto(3, "Exercise/Running")
        val current = ActualBlockDto(1, 1, work,
            startAt = now.minusSeconds(3600).toString(), createdAt = "", updatedAt = "")
        var snapshot = ActivitySnapshotDto(cursor = 1, serverAt = now.toString(),
            reportingTimezone = "UTC", offlineReady = true, current = current, records = listOf(current),
            taskTypes = listOf(work, running), switchHistoryReady = true)
        val entered = CompletableDeferred<Unit>()
        val release = CompletableDeferred<Unit>()
        var commands = 0
        val repository = ActivityRepository(object : ActivityTransport {
            override suspend fun read() = snapshot
            override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto {
                commands++
                entered.complete(Unit)
                release.await()
                val next = current.copy(id = 2, taskTypeId = running.id, taskType = running, startAt = command.effective.at!!)
                snapshot = snapshot.copy(cursor = 2, current = next, records = listOf(current.copy(endAt = next.startAt), next),
                    provenance = mapOf("2" to command.operationId), acknowledgement = ActivityAcknowledgementDto(
                        command.operationId, ActivityOutcome.Applied))
                return snapshot
            }
        }, object : ActivityStorage {
            override fun load(): String? = null
            override fun save(value: String) {}
        }, wallTime = { now.toEpochMilli() }, monotonicTime = { 0L })
        repository.refresh()
        val api = Fake()
        val controller = AssistantController(backgroundScope) { api }
        controller.send("Switch to running"); runCurrent()
        api.proposal(); api.emit("completed"); api.emit("eof"); runCurrent()
        controller.chooseProposal("p1", 3)
        val proposal = controller.state.value.exchanges.single().proposal!!
        val before = deriveProposal(proposal, controller.state.value.proposals.getValue("p1"), snapshot, now, zone)
        val tracking = ProposalTracking(controller, repository, TrackingHandoff(), {}, this)
        tracking.confirm(proposal, before)
        tracking.confirm(proposal, before) // A second tap must not queue another switch.
        runCurrent()
        try {
            withContext(Dispatchers.Default) { withTimeout(5000) { entered.await() } }
            val during = controller.state.value.proposals.getValue("p1")
            val after = repository.state.value.snapshot!!
            assertEquals(3, after.current!!.taskTypeId)
            assertNotNull("The live view would show the spurious warning", deriveProposal(proposal, during, after, now, zone).invalid)
            assertEquals("Confirmation must retain its original valid view", before, during.applying)
            assertEquals(1, commands)
        } finally { release.complete(Unit) }
        val applied = controller.state.first { it.proposals["p1"]?.status == ProposalStatus.Applied }.proposals.getValue("p1")
        assertNull(applied.applying)
        assertNotNull(applied.record)
    }

    @Test fun `parallel actions keep their own outcome and old servers never invent completion`() = runTest {
        val api = Fake()
        val controller = AssistantController(backgroundScope, ambient = true) { api }
        controller.send("Check my day", screen = AssistantScreenContext(AssistantPage.day, "2026-12-12"))
        runCurrent()
        api.emit("started")
        api.emitData("tool_started") { put("step_id", "a"); put("tool", "read_activity") }
        api.emitData("tool_started") { put("step_id", "b"); put("tool", "read_tasks") }
        api.emitData("tool_completed") { put("step_id", "b"); put("ok", false) }
        runCurrent()
        fun steps() = controller.state.value.exchanges.single().dockCaption().steps
        assertTrue(controller.state.value.readingPlan)
        assertEquals(listOf(null, false), steps().map { it.ok })
        assertEquals(listOf("Checking schedule and activity…", "Couldn’t check tasks"), steps().map { it.label })
        api.emitData("tool_completed") { put("step_id", "a"); put("ok", true) }
        api.emit("tool_started")
        api.emit("tool_completed")
        api.emit("text_delta", "Could not read tasks.")
        api.emit("completed")
        api.emit("eof")
        runCurrent()
        assertFalse(controller.state.value.readingPlan)
        assertEquals(listOf(true, false), steps().map { it.ok })
        assertEquals("Complete", controller.state.value.exchanges.single().status)
    }

    @Test fun `Day saves without a proposal and refreshes on receipt and Undo`() = runTest {
        val api = Fake()
        val controller = AssistantController(backgroundScope, ambient = true) { api }
        controller.send("Plan lunch", reviewLater = true, screen = AssistantScreenContext(AssistantPage.day, "2026-12-12"))
        runCurrent()
        val before = controller.state.value
        api.emit("started")
        api.emitData("tracking_result") {
            put("action", "day")
            put("status", "recorded")
            put("message", "Saved Lunch.")
            put("planned_block_ids", buildJsonArray { add(23); add(31) })
            put("undo_available", true)
        }
        api.emit("completed")
        api.emit("eof")
        runCurrent()
        val saved = controller.state.value
        val exchange = saved.exchanges.single()
        assertEquals("Complete", exchange.status)
        assertEquals("Saved Lunch.", exchange.trackingFeedback())
        assertEquals(setOf(23, 31), exchange.savedPlanIds())
        assertTrue(exchange.copy(trackingResult = null).savedPlanIds().isEmpty())
        assertFalse(exchange.hasProposal)
        assertTrue(saved.dayChangedSince(before))
        assertFalse(saved.copy(busy = true).dayChangedSince(saved))
        val undone = exchange.copy(trackingResult = buildJsonObject {
            put("action", "day")
            put("status", "undone")
            put("message", "Day change undone.")
        })
        assertTrue(saved.copy(exchanges = listOf(undone)).dayChangedSince(saved))
        assertEquals("Day change undone.", undone.trackingFeedback())
        assertTrue(undone.savedPlanIds().isEmpty())
    }

    @Test fun `Day option applies through a linked reply and completes with a receipt alone`() = runBlocking {
        val id = "00000000-0000-0000-0000-000000000001"
        val messages = CopyOnWriteArrayList<JsonObject>()
        val client = OkHttpClient.Builder().addInterceptor { chain ->
            val request = chain.request()
            val path = request.url.encodedPath
            val response = when {
                path == "/assistant/conversations" ->
                    """{"conversation_id":"$id","capabilities":["ambient_v1"]}"""
                path == "/assistant/conversations/$id" ->
                    """{"conversation_id":"$id","capabilities":["ambient_v1"],"attempts":[]}"""
                path.endsWith("/ack") -> ""
                path == "/assistant/conversations/$id/messages" -> {
                    val body = Buffer().also { checkNotNull(request.body).writeTo(it) }.readUtf8()
                    val message = Json.parseToJsonElement(body).jsonObject
                    messages += message
                    val run = message.getValue("run_id").jsonPrimitive.content
                    fun event(kind: String, sequence: Int, fields: String = "") =
                        "event: $kind\ndata: {\"run_id\":\"$run\",\"sequence\":$sequence$fields}\n\n"
                    val output = when (message.getValue("message").jsonPrimitive.content) {
                        "Move my workout" -> event("text_delta", 2,
                            ""","text":"Which workout?","ask_user":{"kind":"single","options":["Run","Gym"],"direct_actions":true}""")
                        "Gym" -> event("tracking_result", 2,
                            ""","action":"day","status":"recorded","message":"Moved Gym.","undo_available":true,"block_targets":[""" +
                                """{"id":23,"lane":"planned","date":"2026-12-12","start_minute":540,"end_minute":600,"name":"Gym"}]""")
                        else -> event("text_delta", 2, ",\"text\":\"Settings answer.\"")
                    }
                    event("started", 1) + output + event("completed", 3)
                }
                else -> null
            }
            Response.Builder().request(request).protocol(Protocol.HTTP_1_1)
                .code(if (response == null) 404 else 200).message("Fixture response")
                .body(response.orEmpty().toResponseBody()).build()
        }.build()
        val api = HttpAssistantTransport(AppSettings("https://assistant.test/", "", null, "account"), accountClient = client)
        val controller = AssistantController(this, ambient = true) { api }
        val date = LocalDate.of(2026, 12, 12)
        val day = AssistantScreenContext(AssistantPage.day, date.toString())
        suspend fun send(message: String, screen: AssistantScreenContext): AssistantState {
            val run = checkNotNull(controller.send(message, screen = screen, reviewLater = true))
            return withTimeout(5_000) { controller.state.first { !it.busy && it.exchanges.lastOrNull()?.runId == run } }
        }

        val asked = send("Move my workout", day)
        val pending = checkNotNull(asked.pendingQuestion)
        val question = checkNotNull(pending.askUser)
        assertTrue(question.directActions)
        val saved = send(question.options.last(), day)
        val reply = saved.exchanges.last()
        assertEquals("Complete", reply.status)
        assertEquals("", reply.answer)
        assertFalse(reply.hasProposal)
        assertEquals("Moved Gym.", reply.trackingFeedback())
        assertTrue(saved.dayChangedSince(asked))
        val receipt = checkNotNull(reply.trackingResult)
        assertEquals("day", receipt.getValue("action").jsonPrimitive.content)
        assertTrue(receipt.getValue("undo_available").jsonPrimitive.boolean)
        assertEquals(listOf(ArrivalTarget(23, Lane.Planned, date, 540, 600, "Gym")), receipt.arrivalTargets())

        assertEquals("Complete", send("Explain this setting", AssistantScreenContext(AssistantPage.settings)).exchanges.last().status)
        assertEquals(3, messages.size)
        val (initial, selection, settings) = messages
        val dayCapabilities = listOf("day_actions_v1", "day_ranges_v1", "day_option_actions_v1").map(::JsonPrimitive)
        assertTrue(initial.getValue("capabilities").jsonArray.containsAll(dayCapabilities))
        assertTrue(selection.getValue("capabilities").jsonArray.containsAll(dayCapabilities))
        assertFalse(JsonPrimitive("day_option_actions_v1") in settings.getValue("capabilities").jsonArray)
        assertEquals(pending.runId, selection.getValue("reply_to").jsonPrimitive.content)
        assertTrue(selection.getValue("continue_day_scheduling").jsonPrimitive.boolean)
    }

    @Test fun `review later is per command and a lost completion preserves its saved receipt`() = runTest {
        val api = Fake()
        val controller = AssistantController(backgroundScope) { api }
        controller.send("Gym now", reviewLater = true); runCurrent()
        assertTrue(api.reviewLater)
        api.proposal()
        api.events.emit(AssistantEvent("tracking_result", buildJsonObject {
            put("run_id", api.run); put("sequence", ++api.sequence); put("status", "recorded"); put("review_id", 1)
        }))
        api.emit("eof"); runCurrent()
        val exchange = controller.state.value.exchanges.single()
        assertTrue(exchange.reviewLater)
        assertEquals("recorded", exchange.trackingResult?.get("status")?.jsonPrimitive?.content)
        assertEquals("Interrupted", exchange.status)
        controller.retry(); runCurrent()
        assertEquals(1, api.streams)
        controller.send("Next command"); runCurrent()
        assertFalse(api.reviewLater)
    }

    @Test fun `confirmed voice and typed follow-up share one ambient conversation`() = runTest {
        val api = Fake()
        val controller = AssistantController(backgroundScope, ambient = true) { api }
        val screen = AssistantScreenContext(AssistantPage.day, "2026-12-12")
        val recording = AmbientVoiceCommand { controller.send(it, screen = screen, voice = true) }
        recording.complete(VoiceResult("What's next?"))
        runCurrent()
        assertEquals(0, api.streams)
        assertTrue(controller.state.value.exchanges.isEmpty())

        recording.confirm()
        runCurrent()
        api.emit("started")
        api.emit("text_delta", "Write report")
        api.emit("completed")
        api.emit("eof")
        runCurrent()
        controller.send("When is it due?", screen = screen)
        runCurrent()

        assertEquals(1, api.ambientCreates)
        assertEquals(0, api.creates)
        assertEquals(2, api.streams)
        assertEquals(listOf("What's next?" to true, "When is it due?" to false),
            controller.state.value.exchanges.map { it.question to it.voice })
    }

    @Test fun `Settings dock opens Habits without a Conversation handoff`() = runTest {
        val api = Fake()
        val controller = AssistantController(backgroundScope, ambient = true) { api }
        val settings = AssistantScreenContext(AssistantPage.settings)
        controller.send("Can you take me to the habits page?", screen = settings)
        runCurrent()
        api.emit("started")
        api.emitData("navigation") { put("page", "habits") }
        api.emit("completed")
        api.emit("eof")
        runCurrent()

        val exchange = controller.state.value.exchanges.single()
        assertEquals(settings, api.ambientScreen)
        assertEquals(com.timebox.android.ui.AppRoutes.Habits, exchange.navigation?.page?.route)
        assertEquals(null, exchange.internalConversationId)
        assertEquals("Complete", exchange.status)
    }

    @Test fun `ambient navigation is visible before a silent response completes`() = runTest {
        val api = Fake()
        val controller = AssistantController(backgroundScope, ambient = true) { api }
        val original = AssistantScreenContext(AssistantPage.day, "2026-12-12",
            tasks = listOf(AssistantScreenContext.Row(35, "Write report")))
        controller.send("Open Habits", screen = original, voice = true)
        runCurrent()
        api.emit("started")
        api.emitData("navigation") { put("page", "habits"); put("date", "2026-12-11") }
        runCurrent()

        assertEquals(original, api.ambientScreen)
        assertEquals(AssistantNavigation(AssistantPage.habits, LocalDate.parse("2026-12-11")),
            controller.state.value.exchanges.single().navigation)
        assertTrue(controller.state.value.busy)
        api.emit("completed")
        api.emit("eof")
        runCurrent()
        assertEquals("Complete", controller.state.value.exchanges.single().status)
        assertEquals("", controller.state.value.exchanges.single().answer)
        assertEquals(1, api.ambientCreates)
        assertEquals(0, api.creates)
    }

    @Test fun `interrupted ambient run refreshes and acknowledges without sending it twice`() = runTest {
        val api = Fake()
        val controller = AssistantController(backgroundScope, ambient = true) { api }
        val screen = AssistantScreenContext(AssistantPage.day)
        val run = checkNotNull(controller.send("My plan?", screen = screen))
        runCurrent()
        api.emit("started")
        api.emit("eof")
        runCurrent()
        assertTrue(controller.state.value.needsAmbientRefresh)
        val completed = AssistantExchange("My plan?", answer = "Reading", status = "Complete", runId = run)
        api.transcript = AssistantTranscript("ambient-1", emptySet(), AssistantState(listOf(completed)), listOf(run))
        controller.retry()
        runCurrent()
        assertEquals(1, api.streams)
        assertEquals(completed.copy(expectedServer = api.serverIdentity), controller.state.value.exchanges.single())
        controller.send("What time?", screen = screen)
        runCurrent()
        assertEquals(listOf("ambient-1" to run), api.ackTargets)
        assertEquals(2, api.streams)
    }

    @Test fun `quick handoff streams once and acknowledges the internal conversation`() = runTest {
        val api = Fake()
        val controller = AssistantController(backgroundScope, ambient = true) { api }
        val quick = AssistantQuickHandoff("00000000-0000-0000-0000-000000000011", false,
            "00000000-0000-0000-0000-000000000012")
        val target = "00000000-0000-0000-0000-000000000013"
        val screen = AssistantScreenContext(AssistantPage.quick)
        controller.send("Compare trends and goals", reviewLater = true, screen = screen, voice = true, quick = quick)
        runCurrent()
        api.emit("started")
        api.emitData("handoff") { put("conversation_id", target) }
        api.emitData("confirmation_required") {}
        api.emit("text_delta", "Combined answer")
        api.emit("completed")
        api.emit("eof")
        runCurrent()

        val exchange = controller.state.value.exchanges.single()
        assertEquals(quick, api.quickHandoff)
        assertEquals(quick.runId, exchange.runId)
        assertEquals("Complete", exchange.status)
        assertEquals("Combined answer", exchange.answer)
        assertEquals(target, exchange.internalConversationId)
        assertFalse(exchange.reviewLater)
        assertEquals(listOf(target to quick.runId), api.ackTargets)
        assertNull(controller.send("Compare trends and goals", screen = screen, quick = quick))
        assertEquals(1, api.streams)
    }

    @Test fun `stop after handoff keeps the run stopped even if the old stream sends more events`() = runTest {
        val api = Fake()
        val controller = AssistantController(backgroundScope, ambient = true) { api }
        val run = controller.send("Compare trends and goals", screen = AssistantScreenContext(AssistantPage.day))
        runCurrent()
        api.emit("started")
        api.emitData("handoff") { put("conversation_id", "00000000-0000-0000-0000-000000000013") }
        runCurrent()
        controller.stop()
        runCurrent()
        api.emit("text_delta", "Late answer")
        api.emit("completed")
        runCurrent()

        assertEquals("Stopped", controller.state.value.exchanges.single().status)
        assertEquals("", controller.state.value.exchanges.single().answer)
        assertEquals(listOf("ambient-1" to run), api.stopTargets)
        assertTrue(api.ackTargets.isEmpty())
    }

    @Test fun `only Day replies with immediate saves enabled on both turns continue scheduling`() = runTest {
        for ((ambient, initial, current) in listOf(Triple(false, true, true), Triple(true, false, true),
            Triple(true, true, false), Triple(true, true, true))) {
            val api = Fake()
            val controller = AssistantController(backgroundScope, ambient = ambient) { api }
            val screen = AssistantScreenContext(if (ambient) AssistantPage.day else AssistantPage.assistant)
            val original = controller.send("Move my workout", screen = screen, reviewLater = initial)
            runCurrent()
            api.emit("started")
            api.emitData("text_delta") {
                put("text", "Which workout?")
                putJsonObject("ask_user") {
                    put("kind", "single")
                    putJsonArray("options") { add("Run"); add("Gym") }
                    put("recommended", "Run")
                }
            }
            api.emit("completed")
            api.emit("eof")
            runCurrent()
            assertEquals("Run", controller.state.value.exchanges.single().askUser?.recommended)
            controller.send("Gym", screen = screen, voice = true, reviewLater = current)
            runCurrent()
            assertEquals(original, api.replyTo)
            assertEquals(ambient && initial && current, api.reviewLater)
            assertEquals(api.reviewLater, controller.state.value.exchanges.last().reviewLater)
        }
    }

    @Test fun `cancelling a Day question clears pendingQuestion without continuing scheduling`() = runTest {
        val api = Fake()
        val controller = AssistantController(backgroundScope, ambient = true) { api }
        val screen = AssistantScreenContext(AssistantPage.day)
        val original = controller.send("Schedule Call Sam", screen = screen, reviewLater = true)
        runCurrent()
        api.emit("started")
        api.emitData("text_delta") {
            put("text", "When should Call Sam go?")
            putJsonObject("ask_user") {
                put("kind", "single")
                putJsonArray("options") { add("13:30–14:00"); add("15:30–16:00") }
                put("recommended", "15:30–16:00")
            }
        }
        api.emit("completed")
        api.emit("eof")
        runCurrent()
        assertEquals(original, controller.state.value.pendingQuestion?.runId)

        controller.send("Cancel request", screen = screen, reviewLater = true)
        runCurrent()
        assertEquals(original, api.replyTo)
        assertFalse(api.reviewLater)
        api.emit("started")
        api.emit("text_delta", "Request cancelled.")
        api.emit("completed")
        api.emit("eof")
        runCurrent()
        assertNull(controller.state.value.pendingQuestion)
        assertEquals("Request cancelled.", controller.state.value.exchanges.last().answer)
    }

    @Test fun `another Send queues with its own context while the first stream remains active`() = runTest {
        val api = Fake()
        val controller = AssistantController(backgroundScope, ambient = true) { api }
        val day = AssistantScreenContext(AssistantPage.day, "2026-12-25")
        val first = controller.submit("Plan Gym", true, "test", day, false)
        runCurrent()
        api.emit("started")
        runCurrent()
        val next = day.copy(date = "2026-12-26")
        val second = controller.submit("And tomorrow?", true, "test", next, true)
        runCurrent()
        assertTrue(first != null && second != null && first != second)
        assertTrue(controller.state.value.busy && controller.state.value.canCompose)
        assertEquals(next, api.queuedScreen)
        assertEquals(second, api.queuedId)
        assertEquals(second, controller.slots.value.single().runId)
        assertEquals("And tomorrow?", controller.slots.value.single().question)
        assertEquals(1, api.streams)
        controller.resetAmbientAccount()
        runCurrent()
        assertEquals(0, api.stops)
        assertEquals(0, controller.queueSize.value)
        assertTrue(controller.state.value.exchanges.isEmpty())
    }

    @Test fun `only an explicitly reversible recorded effect can offer Undo`() {
        val receipt = buildJsonObject {
            put("run_id", java.util.UUID.randomUUID().toString())
            put("private", true)
            put("tracking_result", buildJsonObject { put("status", "recorded"); put("undo_available", true) })
        }
        assertTrue(AssistantCommand(receipt).silent)
        assertTrue(AssistantCommand(receipt).undo)
        assertFalse(AssistantCommand(kotlinx.serialization.json.JsonObject(receipt - "tracking_result")).undo)
    }

    private class Fake : AssistantTransport {
        var queuedId: String? = null
        var queuedScreen: AssistantScreenContext? = null
        override suspend fun enqueue(id: String?, run: String, message: String, screen: AssistantScreenContext?, voice: Boolean, ambient: Boolean) {
            queuedId = run
            queuedScreen = screen
        }
        var replyTo: String? = null
        override fun streamReply(conversation: String, run: String, message: String, screen: AssistantScreenContext,
                                 voice: Boolean, replyTo: String, continueDayScheduling: Boolean, selectedRange: AssistantRange?): Flow<AssistantEvent> {
            this.replyTo = replyTo
            return stream(conversation, run, message, continueDayScheduling)
        }
        override var supportsActivityCards = true
        override var supportsTrackingProposals = true
        val events = MutableSharedFlow<AssistantEvent>()
        var run = ""
        var sequence = 0
        var creates = 0
        var ambientCreates = 0
        var transcript: AssistantTranscript? = null
        override suspend fun refreshTranscript(id: String) = transcript
        var stops = 0
        var deletes = 0
        var acks = 0
        var ackFailures = 0
        var streams = 0
        var reviewLater = false
        var ambientScreen: AssistantScreenContext? = null
        var quickHandoff: AssistantQuickHandoff? = null
        val ackTargets = mutableListOf<Pair<String, String>>()
        val stopTargets = mutableListOf<Pair<String, String>>()
        override fun streamAmbient(conversation: String, run: String, message: String, reviewLater: Boolean,
                                   screen: AssistantScreenContext, voice: Boolean, quick: AssistantQuickHandoff?): Flow<AssistantEvent> {
            ambientScreen = screen
            quickHandoff = quick
            return stream(conversation, run, message, reviewLater)
        }
        override fun stream(conversation: String, run: String, message: String, reviewLater: Boolean): Flow<AssistantEvent> {
            this.reviewLater = reviewLater
            return stream(conversation, run, message)
        }
        override suspend fun create() = "conversation-${++creates}"
        override suspend fun createAmbient() = "ambient-${++ambientCreates}"
        override suspend fun delete(conversation: String) { deletes++ }
        override suspend fun stop(conversation: String, run: String) { stops++; stopTargets += conversation to run }
        override suspend fun acknowledge(conversation: String, run: String) {
            acks++
            ackTargets += conversation to run
            if (ackFailures > 0) { ackFailures--; throw java.io.IOException("Connection lost") }
        }
        override fun stream(conversation: String, run: String, message: String): Flow<AssistantEvent> {
            this.run = run; sequence = 0
            streams++
            return events.takeWhile { it.kind != "eof" }
        }
        suspend fun emit(kind: String, text: String = "") {
            emitData(kind) { put("text", text); put("message", text) }
        }
        suspend fun emitData(kind: String, fields: JsonObjectBuilder.() -> Unit) {
            events.emit(AssistantEvent(kind, buildJsonObject {
                put("run_id", run); put("sequence", ++sequence); fields()
            }))
        }
    }

    private suspend fun Fake.card(id: String = "snapshot-1") {
        events.emit(AssistantEvent("plan_card", buildJsonObject {
            put("run_id", run); put("sequence", ++sequence); put("schema_version", 2)
            put("lane", "planned"); put("recurring_not_materialized", false)
            put("snapshot_id", id); put("date", "2026-09-21")
            put("reporting_timezone", "Asia/Singapore"); put("read_at", "2026-09-21T01:41:00Z")
            putJsonArray("blocks") {}
        }))
    }

    private suspend fun Fake.proposal(id: String = "p1") {
        events.emit(AssistantEvent("tracking_proposal", buildJsonObject {
            put("run_id", run); put("sequence", ++sequence); put("schema_version", 1); put("proposal_id", id); put("action", "track")
            putJsonArray("task_types") { addJsonObject { put("id", 2); put("path", "Exercise/Gym") }; addJsonObject { put("id", 3); put("path", "Exercise/Running") } }
            put("block_name", JsonNull); put("at", JsonNull); put("reporting_timezone", "UTC")
            put("proposed_at", "2026-09-25T12:50:00Z"); put("expires_at", "2026-09-25T13:05:00Z")
        }))
    }

    @Test fun `ordinary reply streams each delta as it arrives`() = runTest {
        val api = Fake()
        val controller = AssistantController(backgroundScope) { api }
        controller.send("Hi"); runCurrent()
        api.emit("started"); api.emit("text_delta", "Hello"); runCurrent()
        assertEquals("Hello", controller.state.value.exchanges.single().answer)
        assertTrue(controller.state.value.busy)
        api.emit("text_delta", ", Alice."); runCurrent()
        assertEquals("Hello, Alice.", controller.state.value.exchanges.single().answer)
        api.emit("completed"); api.emit("eof"); runCurrent()
        assertEquals("Complete", controller.state.value.exchanges.single().status)
        assertEquals("Hello, Alice.", controller.state.value.exchanges.single().answer)
    }

    @Test fun `answer reset discards streamed text and cards before a tool call and keeps the final answer`() = runTest {
        val api = Fake()
        val controller = AssistantController(backgroundScope) { api }
        controller.send("What is on my plan?"); runCurrent()
        api.emit("started"); api.card("early"); api.emit("text_delta", "Let me check"); runCurrent()
        assertEquals("Let me check", controller.state.value.exchanges.single().answer)
        api.emit("answer_reset"); runCurrent()
        controller.state.value.exchanges.single().let {
            assertEquals("", it.answer)
            assertTrue(it.cards.isEmpty() && it.taskCards.isEmpty() && it.cardOrder.isEmpty())
            assertEquals("", it.status)
        }
        api.emit("tool_started"); api.emit("tool_completed")
        // Cards after a reset are valid in their usual order, even one with a retracted ID.
        api.card("early"); api.emit("text_delta", "You have "); api.emit("text_delta", "two blocks."); runCurrent()
        assertEquals("You have two blocks.", controller.state.value.exchanges.single().answer)
        api.emit("completed"); api.emit("eof"); runCurrent()
        controller.state.value.exchanges.single().let {
            assertEquals("Complete", it.status)
            assertEquals("You have two blocks.", it.answer)
            assertEquals(listOf("early"), it.cards.map { card -> card.id })
        }
        controller.send("Next"); runCurrent()
        assertEquals(1, api.acks)
    }

    @Test fun `rejected answer is reset while proposals survive and a later proposal is accepted`() = runTest {
        val api = Fake()
        val controller = AssistantController(backgroundScope) { api }
        controller.send("switch to exercise"); runCurrent()
        api.emit("started"); api.emit("text_delta", "Done, you are now tracking exercise."); runCurrent()
        api.emit("answer_reset"); runCurrent()
        assertEquals("", controller.state.value.exchanges.single().answer)
        api.proposal(); api.emit("text_delta", "Which kind?"); runCurrent()
        api.emit("answer_reset"); runCurrent()
        controller.state.value.exchanges.single().let {
            assertEquals("", it.answer)
            assertEquals("p1", it.proposal?.id)
        }
        api.emit("text_delta", "Pick gym or running."); api.emit("completed"); api.emit("eof"); runCurrent()
        controller.state.value.exchanges.single().let {
            assertEquals("Complete", it.status)
            assertEquals("Pick gym or running.", it.answer)
            assertEquals("p1", it.proposal?.id)
        }
        assertEquals(ProposalStatus.Pending, controller.state.value.proposals.getValue("p1").status)
    }

    @Test fun `reset with nothing after it fails as an empty response`() = runTest {
        val api = Fake()
        val controller = AssistantController(backgroundScope) { api }
        controller.send("Hi"); runCurrent()
        api.emit("text_delta", "Retracted"); api.emit("answer_reset"); api.emit("completed"); runCurrent()
        controller.state.value.exchanges.single().let {
            assertEquals("Interrupted", it.status)
            assertEquals("", it.answer)
        }
    }

    @Test fun `negotiated cards retain order after proposal and reject a fourth card`() = runTest {
        val api = Fake().apply { supportsActivityCards = true }
        val controller = AssistantController(backgroundScope) { api }
        controller.send("Compare"); runCurrent()
        api.proposal(); api.card("b"); api.card("a"); api.card("c"); runCurrent()
        assertEquals(listOf("b", "a", "c"), controller.state.value.exchanges.single().cards.map { it.id })
        api.card("d"); runCurrent()
        assertEquals("Interrupted", controller.state.value.exchanges.single().status)
        assertEquals(3, controller.state.value.exchanges.single().cards.size)
    }

    @Test fun `tracking proposal precedes text and its card state is retained`() = runTest {
        val api = Fake()
        val controller = AssistantController(backgroundScope) { api }
        controller.send("switch to exercise"); runCurrent()
        api.proposal(); api.emit("text_delta", "Which kind?"); api.emit("completed"); api.emit("eof"); runCurrent()
        val exchange = controller.state.value.exchanges.single()
        assertEquals("Complete", exchange.status)
        assertEquals(2, exchange.proposal!!.taskTypes.size)
        assertEquals(ProposalStatus.Pending, controller.state.value.proposals.getValue("p1").status)
        controller.chooseProposal("p1", 3)
        assertEquals(3, controller.state.value.proposals.getValue("p1").chosen)
        val record = com.timebox.android.ui.day.RecordRef("op-1", java.time.Instant.parse("2026-09-25T12:50:00Z"))
        controller.proposalApplied("p1", record, "op-1")
        controller.chooseProposal("p1", 2)
        assertEquals("an applied card no longer changes its choice", 3, controller.state.value.proposals.getValue("p1").chosen)
        controller.operationUndone("op-1")
        assertEquals(ProposalStatus.Pending, controller.state.value.proposals.getValue("p1").status)
        controller.dismissProposal("p1")
        assertEquals(ProposalStatus.Dismissed, controller.state.value.proposals.getValue("p1").status)
    }

    @Test fun `unnegotiated or late proposal interrupts the response`() = runTest {
        val api = Fake().apply { supportsTrackingProposals = false }
        val controller = AssistantController(backgroundScope) { api }
        controller.send("eating"); runCurrent()
        api.proposal(); runCurrent()
        assertEquals("Interrupted", controller.state.value.exchanges.single().status)
        api.supportsTrackingProposals = true
        controller.retry(); runCurrent()
        api.emit("text_delta", "Sure"); api.proposal("p2"); runCurrent()
        assertEquals("Interrupted", controller.state.value.exchanges.last().status)
    }

    @Test fun `card only completes and acknowledgement is atomic`() = runTest {
        val api = Fake()
        val controller = AssistantController(backgroundScope) { api }
        controller.send("Show plan"); runCurrent()
        api.card(); runCurrent()
        assertEquals(1, controller.state.value.exchanges.single().cards.size)
        assertEquals("", controller.state.value.exchanges.single().status)
        api.emit("completed"); api.emit("eof"); runCurrent()
        assertEquals("Complete", controller.state.value.exchanges.single().status)
        controller.send("Earlier plan?"); runCurrent()
        assertEquals(1, api.acks)
    }

    @Test fun `duplicate card interrupts and later completion cannot repair it`() = runTest {
        val api = Fake()
        val controller = AssistantController(backgroundScope) { api }
        controller.send("Show plan"); runCurrent()
        api.card(); api.card(); runCurrent()
        api.emit("completed"); runCurrent()
        assertEquals("Interrupted", controller.state.value.exchanges.single().status)
        assertEquals(1, controller.state.value.exchanges.single().cards.size)
        controller.send("Next"); runCurrent()
        assertEquals(0, api.acks)
    }

    @Test fun `card after text is rejected and stop retains validated card`() = runTest {
        val api = Fake()
        val controller = AssistantController(backgroundScope) { api }
        controller.send("Show plan"); runCurrent()
        api.emit("text_delta", "answer"); api.card(); runCurrent()
        assertEquals("Interrupted", controller.state.value.exchanges.single().status)
        assertTrue(controller.state.value.exchanges.single().cards.isEmpty())
        controller.retry(); runCurrent(); api.card(); runCurrent()
        controller.stop(); runCurrent()
        assertEquals(1, controller.state.value.exchanges.last().cards.size)
        assertEquals("Stopped", controller.state.value.exchanges.last().status)
    }

    @Test fun `unknown event after completion prevents acknowledgement`() = runTest {
        val api = Fake()
        val controller = AssistantController(backgroundScope) { api }
        controller.send("Show plan"); runCurrent(); api.card(); api.emit("completed"); api.emit("unknown"); runCurrent()
        assertEquals("Interrupted", controller.state.value.exchanges.single().status)
        controller.retry(); runCurrent(); assertEquals(0, api.acks)
    }

    @Test fun `stop retains partial text and retry is explicit`() = runTest {
        val api = Fake()
        val controller = AssistantController(backgroundScope) { api }
        controller.send("Today?"); runCurrent()
        api.emit("text_delta", "Partial"); runCurrent()
        controller.stop(); runCurrent()
        assertEquals("Partial", controller.state.value.exchanges.last().answer)
        assertEquals("Stopped", controller.state.value.exchanges.last().status)
        assertEquals(1, api.stops)
        assertEquals(0, api.acks)
        controller.retry(); runCurrent()
        assertEquals(2, controller.state.value.exchanges.size)
        assertTrue(controller.state.value.busy)
    }

    @Test fun `reset cancels old run and next conversation is fresh`() = runTest {
        val api = Fake()
        val controller = AssistantController(backgroundScope) { api }
        controller.send("First"); runCurrent()
        controller.newConversation(); runCurrent()
        api.emit("text_delta", "Late old output"); runCurrent()
        assertTrue(controller.state.value.exchanges.isEmpty())
        assertEquals(1, api.deletes)
        controller.send("Second"); runCurrent()
        assertEquals(2, api.creates)
        assertEquals("Second", controller.state.value.exchanges.single().question)
    }

    @Test fun `EOF is interrupted and cannot acknowledge partial context`() = runTest {
        val api = Fake()
        val controller = AssistantController(backgroundScope) { api }
        controller.send("Today?"); runCurrent()
        api.emit("text_delta", "Partial"); runCurrent()
        api.emit("eof"); runCurrent()
        assertEquals("Interrupted", controller.state.value.exchanges.single().status)
        assertFalse(controller.state.value.busy)
        assertEquals(0, api.acks)
        assertEquals(1, controller.state.value.exchanges.size)
    }

    @Test fun `completed response is acknowledged and duplicate send is blocked`() = runTest {
        val api = Fake()
        val controller = AssistantController(backgroundScope) { api }
        controller.send("Today?"); controller.send("Duplicate"); runCurrent()
        api.emit("text_delta", "Answer"); runCurrent()
        api.emit("completed"); runCurrent()
        api.emit("eof"); runCurrent()
        assertEquals("Complete", controller.state.value.exchanges.single().status)
        assertEquals(0, api.acks)
        assertFalse(controller.state.value.busy)
        controller.send("Follow up"); runCurrent()
        assertEquals(1, api.acks)
    }

    @Test fun `lost acknowledgement does not replay generation or discard completed answer`() = runTest {
        val api = Fake()
        val controller = AssistantController(backgroundScope) { api }
        controller.send("First"); runCurrent()
        api.emit("text_delta", "Complete answer"); runCurrent()
        api.emit("completed"); runCurrent()
        api.emit("eof"); runCurrent()
        api.ackFailures = 1
        controller.send("Follow up"); runCurrent()
        assertEquals("Complete", controller.state.value.exchanges.first().status)
        assertEquals(1, api.streams)
        assertEquals("Interrupted", controller.state.value.exchanges.last().status)
        controller.retry(); runCurrent()
        assertEquals(2, api.acks)
        assertEquals(2, api.streams)
    }

    @Test fun `save failure retains visible answer and never acknowledges it`() = runTest {
        val api = Fake()
        val controller = AssistantController(backgroundScope) { api }
        controller.send("First"); runCurrent()
        api.emit("text_delta", "Visible answer"); runCurrent()
        api.emit("failed", "The response could not be saved. Please retry."); runCurrent()
        val exchange = controller.state.value.exchanges.single()
        assertEquals("Visible answer", exchange.answer)
        assertEquals("Interrupted", exchange.status)
        assertEquals("The response could not be saved. Please retry.", exchange.error)
        controller.send("Next"); runCurrent()
        assertEquals(0, api.acks)
    }

    @Test fun `new process controller starts fresh without restoring previous conversation`() = runTest {
        val api = Fake()
        val first = AssistantController(backgroundScope) { api }
        first.send("First"); runCurrent()
        api.emit("text_delta", "Answer"); api.emit("completed"); api.emit("eof"); runCurrent()
        val restarted = AssistantController(backgroundScope) { api }
        assertTrue(restarted.state.value.exchanges.isEmpty())
        restarted.send("Fresh"); runCurrent()
        assertEquals(2, api.creates)
        assertEquals(0, api.acks)
    }
}
