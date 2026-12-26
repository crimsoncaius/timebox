package com.timebox.android.ui.assistant

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.*
import java.time.Instant
import java.time.LocalTime

/** One device-local setting change; null fields keep the device's current value. */
data class DeviceSettingChange(
    val setting: String, val enabled: Boolean? = null, val thresholdMinutes: Int? = null,
    val time: LocalTime? = null, val leadMinutes: Int? = null,
)

/**
 * A Habit, Goal or Setting Proposal (ADR 0028). Server proposals are confirmed by the backend;
 * device proposals ([deviceChange]) change this device's own preferences when confirmed.
 */
data class DomainProposal(
    val id: String, val conversationId: String, val runId: String, val kind: String, val applier: String,
    val title: String, val changes: List<String>, val notes: List<String>,
    val proposedAt: Instant, val expiresAt: Instant, val deviceChange: DeviceSettingChange?,
) {
    val appliesOnDevice: Boolean get() = applier == "device"

    companion object {
        val Kinds = setOf("habit_ticks", "time_goal", "setting", "workout")
        val DeviceSettings = setOf("focus_keep_awake", "inactivity_prompts", "day_planning_reminder", "day_review_reminder", "planned_block_reminders")

        fun parse(data: JsonObject): DomainProposal {
            fun JsonObject.text(key: String): String = getValue(key).jsonPrimitive.let { check(it.isString); it.content }
            check(data.getValue("schema_version").jsonPrimitive.let { !it.isString && it.int == 1 })
            val kind = data.text("kind").also { check(it in Kinds) }
            val applier = data.text("applier").also { check(it == "server" || it == "device") }
            val changes = data.getValue("changes").jsonArray.map { it.jsonObject.text("summary") }
            check(changes.isNotEmpty())
            val device = (data["device_change"] as? JsonObject)?.let { value ->
                fun int(key: String) = value[key]?.takeIf { it != JsonNull }?.jsonPrimitive?.int
                DeviceSettingChange(
                    setting = value.text("setting").also { check(it in DeviceSettings) },
                    enabled = value["enabled"]?.takeIf { it != JsonNull }?.jsonPrimitive?.boolean,
                    thresholdMinutes = int("threshold_minutes")?.also { check(it in 15..480) },
                    time = value["time"]?.takeIf { it != JsonNull }?.jsonPrimitive?.content?.let(LocalTime::parse),
                    leadMinutes = int("lead_minutes")?.also { check(it in listOf(0, 1, 5, 10, 15, 30)) },
                )
            }
            check((applier == "device") == (device != null)) { "Device proposals must carry their change" }
            return DomainProposal(
                id = data.text("proposal_id").also { check(it.isNotBlank()) }, conversationId = data.text("conversation_id"),
                runId = data.text("run_id"), kind = kind, applier = applier, title = data.text("title"), changes = changes,
                notes = data["notes"]?.jsonArray?.map { it.jsonPrimitive.content }.orEmpty(),
                proposedAt = Instant.parse(data.text("proposed_at")), expiresAt = Instant.parse(data.text("expires_at")),
                deviceChange = device,
            )
        }
    }
}

enum class DomainProposalStatus { Pending, Working, Applied, Dismissed, Stale, Rejected, Expired, Unknown }

data class DomainProposalState(val status: DomainProposalStatus = DomainProposalStatus.Pending, val message: String? = null)

/** Device-local settings the Assistant can read and change (Focus, check-ins, reminders). */
interface DeviceSettingsPort {
    suspend fun snapshot(): JsonObject
    suspend fun apply(change: DeviceSettingChange)
}

/** Maps a confirm/dismiss/status reply to the card state; the server owns the outcome. */
internal fun domainState(code: Int, body: JsonObject): DomainProposalState {
    val status = body["status"]?.jsonPrimitive?.contentOrNull
    val message = body["message"]?.jsonPrimitive?.contentOrNull
        ?: (body["receipt"] as? JsonObject)?.get("message")?.jsonPrimitive?.contentOrNull
    return when {
        code == 202 || status == "checking" -> DomainProposalState(DomainProposalStatus.Unknown, "Still checking the saved result. Check again shortly.")
        status == "applied" -> DomainProposalState(DomainProposalStatus.Applied)
        status == "dismissed" -> DomainProposalState(DomainProposalStatus.Dismissed)
        status == "stale" -> DomainProposalState(DomainProposalStatus.Stale, message ?: "This changed since it was proposed. Ask again.")
        status == "rejected" -> DomainProposalState(DomainProposalStatus.Rejected, message ?: "Timebox could not apply this. Nothing was changed.")
        status == "expired" -> DomainProposalState(DomainProposalStatus.Expired, message)
        status == "pending" -> DomainProposalState(DomainProposalStatus.Pending, message)
        else -> DomainProposalState(DomainProposalStatus.Unknown, message ?: "Could not establish the result. Check again.")
    }
}

/** Card states for the current conversation. Confirmation never runs automatically. */
class DomainProposals(private val scope: CoroutineScope, private val transport: () -> AssistantTransport?) {
    private val mutable = MutableStateFlow<Map<String, DomainProposalState>>(emptyMap())
    val states = mutable.asStateFlow()

    internal fun dismissed(id: String) = mutable.update { states ->
        if (id in states) states + (id to DomainProposalState(DomainProposalStatus.Dismissed)) else states
    }

    fun add(proposal: DomainProposal) = mutable.update { it + (proposal.id to DomainProposalState()) }
    fun clear() = restore(emptyMap())
    internal fun restore(states: Map<String, DomainProposalState>) { mutable.value = states }
    private fun set(id: String, state: DomainProposalState) = mutable.update { if (id in it) it + (id to state) else it }

    fun confirm(proposal: DomainProposal, device: DeviceSettingsPort?, now: Instant = Instant.now()) {
        val current = states.value[proposal.id] ?: return
        if (current.status != DomainProposalStatus.Pending && current.status != DomainProposalStatus.Unknown) return
        if (now >= proposal.expiresAt && current.status == DomainProposalStatus.Pending) {
            set(proposal.id, DomainProposalState(DomainProposalStatus.Expired, "This proposal expired. Ask again."))
            return
        }
        set(proposal.id, DomainProposalState(DomainProposalStatus.Working))
        scope.launch {
            val change = proposal.deviceChange
            if (change != null) {
                set(proposal.id, try {
                    checkNotNull(device) { "This device cannot apply settings." }.apply(change)
                    DomainProposalState(DomainProposalStatus.Applied)
                } catch (error: Exception) {
                    DomainProposalState(DomainProposalStatus.Pending, "Could not change this setting on this device.")
                })
                return@launch
            }
            request(proposal, "domain-proposals/${proposal.id}/confirm", JsonObject(emptyMap()))
        }
    }

    fun dismiss(proposal: DomainProposal) {
        val current = states.value[proposal.id] ?: return
        if (current.status != DomainProposalStatus.Pending) return
        if (proposal.appliesOnDevice) { set(proposal.id, DomainProposalState(DomainProposalStatus.Dismissed)); return }
        set(proposal.id, DomainProposalState(DomainProposalStatus.Working))
        scope.launch { request(proposal, "domain-proposals/${proposal.id}/dismiss", JsonObject(emptyMap())) }
    }

    fun check(proposal: DomainProposal) {
        if (proposal.appliesOnDevice || states.value[proposal.id]?.status != DomainProposalStatus.Unknown) return
        set(proposal.id, DomainProposalState(DomainProposalStatus.Working))
        scope.launch { request(proposal, "domain-proposals/${proposal.id}", null) }
    }

    private suspend fun request(proposal: DomainProposal, path: String, body: JsonObject?) {
        set(proposal.id, try {
            val (code, reply) = (transport() ?: error("Assistant unavailable")).domainRequest(path, body)
            check(reply["proposal_id"]?.jsonPrimitive?.contentOrNull.let { it == null || it == proposal.id })
            domainState(code, reply)
        } catch (error: Exception) {
            DomainProposalState(DomainProposalStatus.Unknown, "Could not reach Timebox. Check the result before asking again.")
        })
    }
}
