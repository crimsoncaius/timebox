package com.timebox.android.ui.assistant

import com.timebox.android.data.CheckInPreferences
import com.timebox.android.reminders.DailyReminder
import com.timebox.android.reminders.DailyReminderSettings
import com.timebox.android.reminders.PlannedBlockReminderSettings
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.takeWhile
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.*
import org.junit.Assert.*
import org.junit.Test
import java.time.Instant
import java.time.LocalTime

@OptIn(ExperimentalCoroutinesApi::class)
class DomainProposalTest {
    private fun proposal(
        id: String = "p1", applier: String = "server", device: JsonObject? = null,
        conversation: String = "conversation-1", run: String = "run-1", expires: String = "2026-12-01T12:15:00Z",
    ) = buildJsonObject {
        put("schema_version", 1); put("proposal_id", id); put("conversation_id", conversation); put("run_id", run)
        put("kind", if (device != null) "setting" else "habit_ticks"); put("applier", applier); put("status", "pending")
        put("title", "Tick 1 Habit day")
        putJsonArray("changes") { addJsonObject { put("summary", "Gym · Wed 25 Nov: Missed → Met") } }
        putJsonArray("notes") { add("A backdated tick records a Task Completion dated that day.") }
        put("proposed_at", "2026-12-01T12:00:00Z"); put("expires_at", expires); put("receipt", JsonNull)
        device?.let { put("device_change", it) }
    }

    private val reminder = buildJsonObject { put("setting", "day_planning_reminder"); put("enabled", true); put("time", "08:30") }

    private class Transport(var reply: Pair<Int, JsonObject>? = null, var failure: Exception? = null) : AssistantTransport {
        val paths = mutableListOf<String>()
        override var supportsDomainProposals = true
        val events = MutableSharedFlow<AssistantEvent>()
        var run = ""
        var sequence = 0
        override suspend fun domainRequest(path: String, body: JsonObject?): Pair<Int, JsonObject> {
            paths += path
            failure?.let { throw it }
            return reply!!
        }
        override suspend fun create() = "conversation-1"
        override suspend fun delete(conversation: String) {}
        override suspend fun stop(conversation: String, run: String) {}
        override suspend fun acknowledge(conversation: String, run: String) {}
        override fun stream(conversation: String, run: String, message: String): Flow<AssistantEvent> {
            this.run = run; sequence = 0
            return events.takeWhile { it.kind != "eof" }
        }
        suspend fun emit(kind: String, data: JsonObject = JsonObject(emptyMap())) =
            events.emit(AssistantEvent(kind, JsonObject(data + mapOf("run_id" to JsonPrimitive(run), "sequence" to JsonPrimitive(++sequence)))))
    }

    private class Device(val fail: Boolean = false) : DeviceSettingsPort {
        val applied = mutableListOf<DeviceSettingChange>()
        override suspend fun snapshot() = JsonObject(emptyMap())
        override suspend fun apply(change: DeviceSettingChange) { if (fail) error("Not saved"); applied += change }
    }

    @Test fun `parses server and device proposals and rejects inconsistent ones`() {
        val server = DomainProposal.parse(proposal())
        assertEquals(listOf("Gym · Wed 25 Nov: Missed → Met"), server.changes)
        assertFalse(server.appliesOnDevice)
        val device = DomainProposal.parse(proposal(applier = "device", device = reminder))
        assertEquals(DeviceSettingChange("day_planning_reminder", enabled = true, time = LocalTime.of(8, 30)), device.deviceChange)
        assertThrows(IllegalStateException::class.java) { DomainProposal.parse(proposal(applier = "device")) }
        assertThrows(IllegalStateException::class.java) { DomainProposal.parse(proposal(device = reminder)) }
        assertThrows(IllegalStateException::class.java) {
            DomainProposal.parse(proposal(applier = "device", device = buildJsonObject { put("setting", "dark_theme"); put("enabled", true) }))
        }
        assertThrows(IllegalStateException::class.java) {
            DomainProposal.parse(proposal(applier = "device", device = buildJsonObject { put("setting", "planned_block_reminders"); put("lead_minutes", 7) }))
        }
    }

    @Test fun `server confirmation follows the saved outcome and an unknown result can be checked`() = runTest {
        val api = Transport(failure = java.io.IOException("offline"))
        val store = DomainProposals(backgroundScope) { api }
        val p = DomainProposal.parse(proposal())
        store.add(p)
        val now = Instant.parse("2026-12-01T12:01:00Z")
        store.confirm(p, null, now); runCurrent()
        assertEquals(DomainProposalStatus.Unknown, store.states.value.getValue("p1").status)
        api.failure = null
        api.reply = 200 to buildJsonObject { put("proposal_id", "p1"); put("status", "applied") }
        store.check(p); runCurrent()
        assertEquals(DomainProposalStatus.Applied, store.states.value.getValue("p1").status)
        assertEquals(listOf("domain-proposals/p1/confirm", "domain-proposals/p1"), api.paths)
        store.confirm(p, null, now); runCurrent()
        assertEquals(2, api.paths.size)
    }

    @Test fun `stale rejected expired and dismissed outcomes are terminal`() = runTest {
        val api = Transport(reply = 409 to buildJsonObject { put("status", "stale"); put("message", "Gym changed.") })
        val store = DomainProposals(backgroundScope) { api }
        val now = Instant.parse("2026-12-01T12:01:00Z")
        val stale = DomainProposal.parse(proposal("stale"))
        store.add(stale); store.confirm(stale, null, now); runCurrent()
        assertEquals(DomainProposalState(DomainProposalStatus.Stale, "Gym changed."), store.states.value["stale"])
        val expired = DomainProposal.parse(proposal("expired", expires = "2026-12-01T12:00:30Z"))
        store.add(expired); store.confirm(expired, null, now); runCurrent()
        assertEquals(DomainProposalStatus.Expired, store.states.value.getValue("expired").status)
        api.reply = 200 to buildJsonObject { put("proposal_id", "dismissed"); put("status", "dismissed") }
        val dismissed = DomainProposal.parse(proposal("dismissed"))
        store.add(dismissed); store.dismiss(dismissed); runCurrent()
        assertEquals(DomainProposalStatus.Dismissed, store.states.value.getValue("dismissed").status)
        assertEquals(listOf("domain-proposals/stale/confirm", "domain-proposals/dismissed/dismiss"), api.paths)
        assertEquals(DomainProposalStatus.Rejected, domainState(422, buildJsonObject { put("status", "rejected") }).status)
        assertEquals(DomainProposalStatus.Unknown, domainState(202, buildJsonObject { put("status", "checking") }).status)
    }

    @Test fun `device proposals apply locally and never call the server`() = runTest {
        val api = Transport()
        val store = DomainProposals(backgroundScope) { api }
        val now = Instant.parse("2026-12-01T12:01:00Z")
        val p = DomainProposal.parse(proposal(applier = "device", device = reminder))
        store.add(p)
        store.confirm(p, Device(fail = true), now); runCurrent()
        assertEquals(DomainProposalStatus.Pending, store.states.value.getValue("p1").status)
        assertNotNull(store.states.value.getValue("p1").message)
        val device = Device()
        store.confirm(p, device, now); runCurrent()
        assertEquals(listOf(p.deviceChange), device.applied)
        assertEquals(DomainProposalStatus.Applied, store.states.value.getValue("p1").status)
        val other = DomainProposal.parse(proposal("p2", applier = "device", device = reminder))
        store.add(other); store.dismiss(other); runCurrent()
        assertEquals(DomainProposalStatus.Dismissed, store.states.value.getValue("p2").status)
        assertTrue(api.paths.isEmpty())
    }

    @Test fun `device changes merge with current values and the report uses wire names`() {
        assertEquals(CheckInPreferences(enabled = true, thresholdMinutes = 30),
            CheckInPreferences(true, 60).with(DeviceSettingChange("inactivity_prompts", thresholdMinutes = 30)))
        val daily = DailyReminderSettings().with(DeviceSettingChange("day_review_reminder", enabled = true))
        assertEquals(DailyReminder(true, LocalTime.of(18, 0)), daily.review)
        assertEquals(DailyReminder(false, LocalTime.of(9, 0)), daily.planning)
        assertEquals(PlannedBlockReminderSettings(true, 10),
            PlannedBlockReminderSettings().with(DeviceSettingChange("planned_block_reminders", enabled = true, leadMinutes = 10)))
        val report = deviceSettingsJson(true, CheckInPreferences(), DailyReminderSettings(planning = DailyReminder(true, LocalTime.of(7, 5))),
            PlannedBlockReminderSettings(), notificationsAllowed = false)
        assertEquals("07:05", report["daily_reminders"]!!.jsonObject["planning"]!!.jsonObject["time"]!!.jsonPrimitive.content)
        assertEquals(60, report["inactivity_prompts"]!!.jsonObject["threshold_minutes"]!!.jsonPrimitive.int)
        assertTrue(report["focus_keep_awake"]!!.jsonPrimitive.boolean)
    }

    @Test fun `controller shows a negotiated domain proposal and a proposal only response completes`() = runTest {
        val api = Transport()
        val controller = AssistantController(backgroundScope) { api }
        controller.send("Tick Gym for Wednesday"); runCurrent()
        api.emit("domain_proposal", proposal(run = api.run)); api.emit("completed"); api.emit("eof"); runCurrent()
        val exchange = controller.state.value.exchanges.single()
        assertEquals("Complete", exchange.status)
        assertEquals("p1", exchange.domainProposal?.id)
        assertEquals(DomainProposalStatus.Pending, controller.domainProposals.states.value.getValue("p1").status)
        api.supportsDomainProposals = false
        controller.send("Again"); runCurrent()
        api.emit("domain_proposal", proposal("p2", run = api.run)); runCurrent()
        assertEquals("Interrupted", controller.state.value.exchanges.last().status)
        controller.newConversation()
        assertTrue(controller.domainProposals.states.value.isEmpty())
    }
}
