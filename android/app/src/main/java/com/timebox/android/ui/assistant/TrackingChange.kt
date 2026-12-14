package com.timebox.android.ui.assistant

import com.timebox.android.data.activityIdentityText
import com.timebox.android.data.identityText
import com.timebox.android.data.matchesPlan
import com.timebox.android.data.parseActivityInstant
import com.timebox.android.data.remote.ActivityKind
import com.timebox.android.data.remote.ActivityPlanDto
import com.timebox.android.data.remote.ActivitySnapshotDto
import com.timebox.android.data.remote.ActualBlockDto
import kotlinx.serialization.json.*
import java.time.Duration
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter

/*
 * Tracking Proposal schema 2 (ADR 0026): links a Battle Plan Task, adopts a Planned Block, backfills a closed past
 * interval, and edits, splits or deletes a recorded Actual Block. The server proposes; this file revalidates against
 * local Activity Tracking state and turns a confirmed change into ordinary journal corrections (ADR 0014).
 */

data class ProposalTask(val id: Int, val title: String)
data class ProposalPlan(val id: Int, val startAt: Instant, val endAt: Instant, val name: String?, val taskType: ProposalTaskType, val task: ProposalTask?)
data class ProposalTarget(val id: Int, val startAt: Instant, val endAt: Instant?, val name: String?, val taskType: ProposalTaskType, val task: ProposalTask?)

private fun JsonObject.wireText(key: String): String = getValue(key).jsonPrimitive.let { check(it.isString); it.content }
private fun JsonObject.wireOptional(key: String): String? = get(key)?.takeUnless { it == JsonNull }?.let { wireText(key) }
private fun JsonObject.wireNumber(key: String): Int = getValue(key).jsonPrimitive.let { check(!it.isString); it.int }
private fun JsonObject.wireInstant(key: String): Instant? = wireOptional(key)?.let(Instant::parse)
private fun JsonObject.wireChild(key: String): JsonObject? = get(key)?.takeUnless { it == JsonNull }?.jsonObject
private fun JsonObject.wireTaskType() = ProposalTaskType(wireNumber("id"), wireText("path"))
private fun JsonObject.wireTask() = ProposalTask(wireNumber("id"), wireText("title"))

internal fun parseV2(data: JsonObject): TrackingProposal {
    val kind = when (data.wireText("action")) {
        "track" -> ProposalKind.Track; "stop" -> ProposalKind.Stop; "backfill" -> ProposalKind.Backfill
        "edit" -> ProposalKind.Edit; "split" -> ProposalKind.Split; "delete" -> ProposalKind.Delete
        "move_boundary" -> ProposalKind.MoveBoundary
        else -> error("Unknown tracking action")
    }
    val types = data.getValue("task_types").jsonArray.map { it.jsonObject.wireTaskType() }
    val plan = data.wireChild("planned_block")?.let {
        ProposalPlan(it.wireNumber("id"), Instant.parse(it.wireText("start_at")), Instant.parse(it.wireText("end_at")), it.wireOptional("name"),
            it.getValue("task_type").jsonObject.wireTaskType(), it.wireChild("task")?.wireTask())
    }
    fun readTarget(key: String) = data.wireChild(key)?.let {
        ProposalTarget(it.wireNumber("id"), Instant.parse(it.wireText("start_at")), it.wireInstant("end_at"), it.wireOptional("name"),
            it.getValue("task_type").jsonObject.wireTaskType(), it.wireChild("task")?.wireTask())
    }
    val target = readTarget("target")
    val next = readTarget("next_target")
    val noteMode = data.wireOptional("note_mode")
    val note = data.wireOptional("note")
    val clear = data["clear"]?.jsonArray?.map { it.jsonPrimitive.content }?.toSet().orEmpty()
    val p = TrackingProposal(data.wireText("proposal_id").also { check(it.isNotBlank()) }, kind == ProposalKind.Stop, types,
        data.wireOptional("block_name"), data.wireInstant("at"), Instant.parse(data.wireText("proposed_at")), Instant.parse(data.wireText("expires_at")),
        kind, data.wireChild("task")?.wireTask(), plan, data.wireInstant("start"), data.wireInstant("end"), note, noteMode == "append", clear, target, next)
    // Mirror the server's shape rules so a malformed event cannot become a confirmable card.
    check(when (kind) {
        ProposalKind.Track, ProposalKind.Backfill -> types.size in 1..4
        ProposalKind.Stop, ProposalKind.Delete, ProposalKind.MoveBoundary -> types.isEmpty()
        ProposalKind.Edit, ProposalKind.Split -> types.size <= 1
    })
    check((target != null) == (kind in setOf(ProposalKind.Edit, ProposalKind.Split, ProposalKind.Delete, ProposalKind.MoveBoundary)))
    check((next != null) == (kind == ProposalKind.MoveBoundary))
    if (next != null) {
        check(target != null && target.id > 0 && next.id > 0 && target.id != next.id)
        check(target.endAt == next.startAt && target.startAt < next.startAt && next.endAt != null && next.startAt < next.endAt)
        check(p.at != null && target.startAt < p.at && p.at < next.endAt && p.at != next.startAt)
        check(p.task == null && p.blockName == null && p.start == null && p.end == null && note == null)
    }
    check(plan == null || (kind in setOf(ProposalKind.Track, ProposalKind.Backfill) && types.singleOrNull()?.id == plan.taskType.id))
    check(kind != ProposalKind.Backfill || (p.start != null && p.end != null && p.start < p.end))
    check(kind != ProposalKind.Split || p.at != null)
    check((note == null) == (noteMode == null) && noteMode in setOf(null, "replace", "append"))
    check(clear.all { it in setOf("block_name", "note") } && (clear.isEmpty() || kind == ProposalKind.Edit))
    return p
}

private val dated = DateTimeFormatter.ofPattern("EEE d MMM HH:mm")

/** A clock time, with its date when it is not on [reference]'s local date. */
internal fun whenLabel(at: Instant, reference: Instant, zone: ZoneId): String =
    if (at.atZone(zone).toLocalDate() == reference.atZone(zone).toLocalDate()) clockLabel(at, zone) else at.atZone(zone).format(dated)

internal fun rangeLabel(start: Instant, end: Instant, now: Instant, zone: ZoneId): String =
    "${whenLabel(start, now, zone)}–${whenLabel(end, start, zone)}"

private fun ActualBlockDto.start() = parseActivityInstant(startAt)
private fun ActualBlockDto.end() = endAt?.let(::parseActivityInstant)

/** The adopted Planned Block in local state, if it still has the Task Type and Task the proposal saw. */
internal fun localPlan(p: TrackingProposal, snapshot: ActivitySnapshotDto): ActivityPlanDto? = p.plan?.let { plan ->
    snapshot.plans.find { it.id == plan.id && it.taskTypeId == plan.taskType.id && it.taskId == plan.task?.id }
}

internal fun linkLines(p: TrackingProposal, zone: ZoneId): List<String> = listOfNotNull(
    p.plan?.let { "Records planned ${clockLabel(it.startAt, zone)}–${clockLabel(it.endAt, zone)}" + (it.name?.let { name -> " · $name" } ?: "") },
    p.task?.let { "Linked to ${it.title}" },
)

/** A live track that adopts a Planned Block: invalid when the plan changed, or a link when nothing needs switching. */
internal fun linkedTrackView(p: TrackingProposal, snapshot: ActivitySnapshotDto, now: Instant, zone: ZoneId,
                             action: ProposalAction, title: String): ProposalView? {
    if (p.plan == null) return null
    val plan = localPlan(p, snapshot) ?: return ProposalView(action, title, "That Planned Block changed or was removed since the proposal.", emptyList(), false)
    val running = snapshot.current ?: return null
    if (!running.matchesPlan(plan) || (p.at != null && p.at < running.start())) return null
    if (running.plannedBlockId == plan.id) return ProposalView(ProposalAction.Link, title, "${running.identityText()} already counts toward this Planned Block.", emptyList(), false)
    return ProposalView(ProposalAction.Link, title, null,
        listOf("${running.identityText()} counts toward it without switching", *linkLines(p, zone).toTypedArray()), false)
}

/** The recorded Actual Block the proposal saw, if local state still has it unchanged. */
internal fun localTarget(p: TrackingProposal, snapshot: ActivitySnapshotDto): ActualBlockDto? = p.target?.let { t ->
    snapshot.records.find { it.id == t.id && it.start() == t.startAt && it.end() == t.endAt }
}

private fun overlapMessage(snapshot: ActivitySnapshotDto, start: Instant, end: Instant?, except: Int?, now: Instant, zone: ZoneId): String? =
    snapshot.records.firstOrNull { it.id != except && start < (it.end() ?: Instant.MAX) && it.start() < (end ?: Instant.MAX) }
        ?.let { "Overlaps ${it.identityText()} (${rangeLabel(it.start(), it.end() ?: now, now, zone)}). Change that block first." }

/** What a backfill, edit, split or delete card shows, computed from local tracking state each time it changes. */
fun deriveChange(p: TrackingProposal, state: ProposalState, snapshot: ActivitySnapshotDto, now: Instant, zone: ZoneId): ProposalView {
    if (p.kind == ProposalKind.Backfill) {
        val start = p.start!!; val end = p.end!!
        val type = p.taskTypes.find { it.id == (state.chosen ?: p.taskTypes.singleOrNull()?.id) }
            ?: return ProposalView(ProposalAction.Add, null, null, emptyList(), false)
        val title = activityIdentityText(p.blockName, p.task?.title, type.path)
        val invalid = when {
            end > now -> "That time is in the future."
            p.plan != null && localPlan(p, snapshot) == null -> "That Planned Block changed or was removed since the proposal."
            else -> overlapMessage(snapshot, start, end, null, now, zone)
        }
        val impact = listOf("Adds ${rangeLabel(start, end, now, zone)} · ${spanLabel(Duration.between(start, end))}") +
            linkLines(p, zone) + listOfNotNull(p.note?.let { "Adds a Supporting Note" })
        return ProposalView(ProposalAction.Add, title, invalid, if (invalid == null) impact else emptyList(), false)
    }
    val action = when (p.kind) { ProposalKind.Split -> ProposalAction.Split; ProposalKind.Delete -> ProposalAction.Delete; else -> ProposalAction.Edit }
    val t = p.target!!
    val record = localTarget(p, snapshot)
        ?: return ProposalView(action, activityIdentityText(t.name, t.task?.title, t.taskType.path), "This Actual Block changed since the proposal.", emptyList(), false)
    val title = record.identityText()
    val start = record.start(); val end = record.end()
    return when (p.kind) {
        ProposalKind.MoveBoundary -> {
            val next = p.nextTarget!!
            val at = p.at!!
            fun matches(block: ActualBlockDto, target: ProposalTarget) = block.id == target.id &&
                block.start() == target.startAt && block.end() == target.endAt && block.name == target.name &&
                block.taskTypeId == target.taskType.id && block.taskId == target.task?.id
            val following = snapshot.records.find { matches(it, next) }
            if (!matches(record, t) || following == null || next.endAt!! > now || now >= p.expiresAt)
                return ProposalView(action, title, "These activities changed or the proposal expired. Ask again.", emptyList(), false)
            ProposalView(action, "$title / ${following.identityText()}", null,
                listOf("$title ${rangeLabel(start, at, now, zone)}", "${following.identityText()} ${rangeLabel(at, next.endAt, now, zone)}"), false)
        }
        ProposalKind.Delete -> ProposalView(action, title, null,
            listOf("Deletes ${rangeLabel(start, end!!, now, zone)} · ${spanLabel(Duration.between(start, end))}"), false)
        ProposalKind.Split -> {
            val at = p.at!!
            if (end == null || at <= start || at >= end) return ProposalView(action, title, "The split time is no longer inside this block.", emptyList(), false)
            val second = activityIdentityText(p.blockName ?: record.name, p.task?.title ?: record.task?.title, p.taskTypes.singleOrNull()?.path ?: record.taskType.name)
            ProposalView(action, title, null, listOf("${record.identityText()} ${rangeLabel(start, at, now, zone)}", "$second ${rangeLabel(at, end, now, zone)}"), false)
        }
        else -> {
            val newStart = p.start ?: start
            val newEnd = p.end ?: end
            val invalid = when {
                newEnd != null && newEnd > now || newStart > now -> "That time is in the future."
                newEnd != null && newEnd <= newStart -> "The block would end before it starts."
                else -> if (newStart != start || newEnd != end) overlapMessage(snapshot, newStart, newEnd, record.id, now, zone) else null
            }
            val lines = mutableListOf<String>()
            if (newStart != start || newEnd != end) lines += "${rangeLabel(start, end ?: now, now, zone)} → ${rangeLabel(newStart, newEnd ?: now, now, zone)}"
            p.taskTypes.singleOrNull()?.takeIf { it.id != record.taskTypeId }?.let { lines += "Task Type ${record.taskType.name} → ${it.path}" }
            p.blockName?.let { lines += "Name → $it" }
            if ("block_name" in p.clear) lines += "Name cleared"
            p.task?.let { lines += "Linked to ${it.title}" }
            p.note?.let { lines += if (p.appendNote && !record.note.isNullOrBlank()) "Adds to the Supporting Note" else "Supporting Note replaced" }
            if ("note" in p.clear) lines += "Supporting Note cleared"
            ProposalView(action, title, invalid, if (invalid == null) lines else emptyList(), false)
        }
    }
}

/** One ordinary journal correction, as [com.timebox.android.data.ActivityRepository.correct] takes it. */
data class CorrectionStep(
    val kind: ActivityKind, val targetId: Int? = null, val startAt: String? = null, val endAt: String? = null,
    val taskTypeId: Int? = null, val name: String? = null, val note: String? = null, val taskId: Int? = null,
    val clearName: Boolean = false, val clearNote: Boolean = false, val runningOnly: Boolean = false, val plannedBlockId: Int? = null,
)

/**
 * The corrections that apply a confirmed change, in order. A split shortens the block before adding its second part, so
 * neither step overlaps recorded time. Fails with the card's explanation when local state no longer allows the change.
 */
fun changeSteps(p: TrackingProposal, state: ProposalState, snapshot: ActivitySnapshotDto, now: Instant, zone: ZoneId): List<CorrectionStep> {
    val view = deriveChange(p, state, snapshot, now, zone)
    check(view.invalid == null) { view.invalid!! }
    if (p.kind == ProposalKind.Backfill) {
        val type = checkNotNull(state.chosen ?: p.taskTypes.singleOrNull()?.id) { "Choose an activity." }
        return listOf(CorrectionStep(ActivityKind.Add, startAt = p.start.toString(), endAt = p.end.toString(), taskTypeId = type,
            name = p.blockName, note = p.note, taskId = p.task?.id, plannedBlockId = localPlan(p, snapshot)?.id))
    }
    val record = checkNotNull(localTarget(p, snapshot))
    return when (p.kind) {
        ProposalKind.MoveBoundary -> listOf(CorrectionStep(ActivityKind.MoveBoundary, record.id, p.at.toString()))
        ProposalKind.Delete -> listOf(CorrectionStep(ActivityKind.Delete, record.id))
        ProposalKind.Split -> listOf(
            CorrectionStep(ActivityKind.Edit, record.id, record.startAt, p.at.toString()),
            CorrectionStep(ActivityKind.Add, startAt = p.at.toString(), endAt = record.endAt,
                taskTypeId = p.taskTypes.singleOrNull()?.id ?: record.taskTypeId, name = p.blockName ?: record.name,
                taskId = p.task?.id ?: record.taskId),
        )
        else -> {
            val note = p.note?.let { if (p.appendNote && !record.note.isNullOrBlank()) "${record.note}\n$it" else it }
            listOf(CorrectionStep(ActivityKind.Edit, record.id, (p.start ?: record.start()).toString(),
                if (record.endAt == null) null else (p.end ?: record.end()).toString(),
                taskTypeId = p.taskTypes.singleOrNull()?.id, name = p.blockName, note = note, taskId = p.task?.id,
                clearName = "block_name" in p.clear, clearNote = "note" in p.clear, runningOnly = record.endAt == null))
        }
    }
}

/** The Actual Block a confirmed change produced, for the applied card and View in Day; null after a delete. */
fun changedRecord(p: TrackingProposal, snapshot: ActivitySnapshotDto): ActualBlockDto? {
    val (start, end) = when (p.kind) {
        ProposalKind.Backfill -> p.start to p.end
        ProposalKind.Edit -> (p.start ?: p.target!!.startAt) to (p.end ?: p.target!!.endAt)
        ProposalKind.Split, ProposalKind.MoveBoundary -> p.target!!.startAt to p.at
        else -> return null
    }
    return snapshot.records.find { it.start() == start && it.end() == end }
}
