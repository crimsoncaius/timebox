package com.timebox.android.ui.assistant

import com.timebox.android.data.ActivityRepository
import com.timebox.android.data.ActivityStorage
import com.timebox.android.data.ActivityTransport
import com.timebox.android.data.remote.*
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.*
import org.junit.Assert.*
import org.junit.Test
import java.time.Instant
import java.time.ZoneId

/** Tracking Proposal schema 2: parsing, local revalidation and the journal corrections a confirmation applies. */
class TrackingChangeTest {
    private val zone = ZoneId.of("UTC")
    private val now = Instant.parse("2026-09-25T16:00:00Z")
    private val work = TaskTypeDto(1, "Work")
    private val reading = TaskTypeDto(3, "Reading")
    private val morning = ActualBlockDto(10, 1, work, startAt = "2026-09-25T09:00:00Z", endAt = "2026-09-25T11:00:00Z",
        name = "Deep work", note = "first thoughts", createdAt = "", updatedAt = "")
    private val lunch = morning.copy(id = 11, taskTypeId = 3, taskType = reading, name = null, note = null,
        startAt = "2026-09-25T12:00:00Z", endAt = "2026-09-25T12:30:00Z")
    private val plan = ActivityPlanDto(4, 1, 7, "Report block", null, "2026-09-25T14:00:00Z", "2026-09-25T15:00:00Z", "Write report")

    private fun snapshot(vararg records: ActualBlockDto, plans: List<ActivityPlanDto> = listOf(plan)) = ActivitySnapshotDto(
        cursor = 1, serverAt = now.toString(), reportingTimezone = "UTC", current = records.find { it.endAt == null },
        records = records.toList(), taskTypes = listOf(work, reading), plans = plans, switchHistoryReady = true, startHistoryReady = true)

    private fun wire(action: String, extra: JsonObjectBuilder.() -> Unit) = buildJsonObject {
        put("schema_version", 2); put("proposal_id", "p-$action"); put("action", action)
        put("proposed_at", "2026-09-25T16:00:00Z"); put("expires_at", "2026-09-25T16:15:00Z"); put("reporting_timezone", "UTC")
        putJsonArray("task_types") {}
        extra()
    }

    private fun JsonObjectBuilder.types(vararg types: TaskTypeDto) = putJsonArray("task_types") {
        types.forEach { t -> addJsonObject { put("id", t.id); put("path", t.name) } }
    }

    private fun JsonObjectBuilder.target(block: ActualBlockDto, key: String = "target") = putJsonObject(key) {
        put("id", block.id); put("start_at", block.startAt); put("end_at", block.endAt); put("name", block.name)
        putJsonObject("task_type") { put("id", block.taskTypeId); put("path", block.taskType.name) }; put("task", JsonNull)
    }

    private fun JsonObjectBuilder.plan() = putJsonObject("planned_block") {
        put("id", 4); put("start_at", "2026-09-25T14:00:00Z"); put("end_at", "2026-09-25T15:00:00Z"); put("name", "Report block")
        putJsonObject("task_type") { put("id", 1); put("path", "Work") }
        putJsonObject("task") { put("id", 7); put("title", "Write report") }
    }

    private fun backfill(start: String = "2026-09-25T11:00:00Z", end: String = "2026-09-25T12:00:00Z", vararg types: TaskTypeDto = arrayOf(reading),
                         extra: JsonObjectBuilder.() -> Unit = {}) =
        TrackingProposal.parse(wire("backfill") { types(*types); put("start", start); put("end", end); extra() })

    @Test fun parsesEverySchema2ActionAndRejectsMalformedShapes() {
        val adopted = backfill("2026-09-25T14:00:00Z", "2026-09-25T15:00:00Z", work) {
            plan(); putJsonObject("task") { put("id", 7); put("title", "Write report") }
            put("note", "Done"); put("note_mode", "replace")
        }
        assertEquals(ProposalKind.Backfill, adopted.kind)
        assertEquals(4, adopted.plan!!.id)
        assertEquals(ProposalTask(7, "Write report"), adopted.task)
        assertEquals("Done", adopted.note)
        assertTrue(adopted.changesRecordedTime)
        val edit = TrackingProposal.parse(wire("edit") { target(morning); put("note", "more"); put("note_mode", "append"); putJsonArray("clear") { add("block_name") } })
        assertTrue(edit.appendNote)
        assertEquals(setOf("block_name"), edit.clear)
        assertEquals(10, edit.target!!.id)
        val track = TrackingProposal.parse(wire("track") { types(work); plan(); put("at", JsonNull) })
        assertEquals(ProposalKind.Track, track.kind)
        assertFalse(track.changesRecordedTime)
        // Malformed: edit without target, plan with another Task Type, note without mode, empty interval, unknown action.
        assertThrows(Exception::class.java) { TrackingProposal.parse(wire("edit") {}) }
        assertThrows(Exception::class.java) { TrackingProposal.parse(wire("backfill") { types(reading); plan(); put("start", "2026-09-25T14:00:00Z"); put("end", "2026-09-25T15:00:00Z") }) }
        assertThrows(Exception::class.java) { TrackingProposal.parse(wire("edit") { target(morning); put("note", "x") }) }
        assertThrows(Exception::class.java) { backfill("2026-09-25T12:00:00Z", "2026-09-25T12:00:00Z") }
        assertThrows(Exception::class.java) { TrackingProposal.parse(wire("write") {}) }
        assertThrows(Exception::class.java) { TrackingProposal.parse(wire("delete") { target(morning); types(work) }) }
    }

    @Test fun backfillRevalidatesOverlapFutureAndThePlanLocally() {
        val ok = deriveChange(backfill(), ProposalState(), snapshot(morning, lunch), now, zone)
        assertNull(ok.invalid)
        assertEquals(ProposalAction.Add, ok.action)
        assertEquals("Adds 11:00–12:00 · 1h 0m", ok.impact.first())
        val overlap = deriveChange(backfill("2026-09-25T10:30:00Z", "2026-09-25T11:30:00Z"), ProposalState(), snapshot(morning, lunch), now, zone)
        assertEquals("Overlaps Deep work · Work (09:00–11:00). Change that block first.", overlap.invalid)
        val running = lunch.copy(id = 12, startAt = "2026-09-25T15:30:00Z", endAt = null)
        assertNotNull(deriveChange(backfill("2026-09-25T15:00:00Z", "2026-09-25T15:45:00Z"), ProposalState(), snapshot(running), now, zone).invalid)
        assertEquals("That time is in the future.",
            deriveChange(backfill("2026-09-25T15:00:00Z", "2026-09-25T16:30:00Z"), ProposalState(), snapshot(), now, zone).invalid)
        val adopted = backfill("2026-09-25T14:00:00Z", "2026-09-25T15:00:00Z", work) { plan(); putJsonObject("task") { put("id", 7); put("title", "Write report") } }
        assertTrue(deriveChange(adopted, ProposalState(), snapshot(), now, zone).impact.contains("Records planned 14:00–15:00 · Report block"))
        val moved = plan.copy(taskTypeId = 3)
        assertEquals("That Planned Block changed or was removed since the proposal.",
            deriveChange(adopted, ProposalState(), snapshot(plans = listOf(moved)), now, zone).invalid)
        // Ambiguous Task Types wait for a pick, like a live proposal.
        val choices = backfill(types = arrayOf(work, reading))
        assertNull(deriveChange(choices, ProposalState(), snapshot(), now, zone).title)
        assertThrows(IllegalStateException::class.java) { changeSteps(choices, ProposalState(), snapshot(), now, zone) }
        assertEquals(3, changeSteps(choices, ProposalState(chosen = 3), snapshot(), now, zone).single().taskTypeId)
    }

    @Test fun backfillStepAddsALinkedRangeAdoptingTheLocalPlan() {
        val adopted = backfill("2026-09-25T14:00:00Z", "2026-09-25T15:00:00Z", work) {
            plan(); putJsonObject("task") { put("id", 7); put("title", "Write report") }; put("block_name", "Report block")
            put("note", "Done"); put("note_mode", "replace")
        }
        assertEquals(listOf(CorrectionStep(ActivityKind.Add, startAt = "2026-09-25T14:00:00Z", endAt = "2026-09-25T15:00:00Z",
            taskTypeId = 1, name = "Report block", note = "Done", taskId = 7, plannedBlockId = 4)),
            changeSteps(adopted, ProposalState(), snapshot(morning), now, zone))
    }

    @Test fun editAppliesOnlyWhileTheObservedBlockIsUnchanged() {
        val edit = TrackingProposal.parse(wire("edit") {
            target(morning); types(reading); put("start", "2026-09-25T08:00:00Z"); put("end", "2026-09-25T11:30:00Z")
            put("note", "second"); put("note_mode", "append")
        })
        val view = deriveChange(edit, ProposalState(), snapshot(morning, lunch), now, zone)
        assertNull(view.invalid)
        assertEquals(listOf("09:00–11:00 → 08:00–11:30", "Task Type Work → Reading", "Adds to the Supporting Note"), view.impact)
        assertEquals(listOf(CorrectionStep(ActivityKind.Edit, 10, "2026-09-25T08:00:00Z", "2026-09-25T11:30:00Z", taskTypeId = 3,
            note = "first thoughts\nsecond")), changeSteps(edit, ProposalState(), snapshot(morning, lunch), now, zone))
        val changed = morning.copy(endAt = "2026-09-25T10:45:00Z")
        assertEquals("This Actual Block changed since the proposal.", deriveChange(edit, ProposalState(), snapshot(changed), now, zone).invalid)
        val tooLate = TrackingProposal.parse(wire("edit") { target(morning); put("end", "2026-09-25T12:15:00Z") })
        assertTrue(deriveChange(tooLate, ProposalState(), snapshot(morning, lunch), now, zone).invalid!!.startsWith("Overlaps"))
        val cleared = TrackingProposal.parse(wire("edit") { target(morning); putJsonArray("clear") { add("block_name"); add("note") } })
        val step = changeSteps(cleared, ProposalState(), snapshot(morning), now, zone).single()
        assertTrue(step.clearName && step.clearNote)
        assertEquals("2026-09-25T11:00:00Z", step.endAt)
    }

    @Test fun runningBlockEditKeepsItRunning() {
        val running = lunch.copy(id = 12, startAt = "2026-09-25T15:00:00Z", endAt = null)
        val rename = TrackingProposal.parse(wire("edit") { target(running); put("block_name", "Novel") })
        val step = changeSteps(rename, ProposalState(), snapshot(running), now, zone).single()
        assertEquals(CorrectionStep(ActivityKind.Edit, 12, "2026-09-25T15:00:00Z", null, name = "Novel", runningOnly = true), step)
    }

    @Test fun boundaryRequiresBothUnchangedRecordsAndOneOnlineCommand() = runTest {
        val first = morning.copy(endAt = lunch.startAt)
        val at = "2026-09-25T11:50:00Z"
        fun proposal(second: ActualBlockDto) = TrackingProposal.parse(wire("move_boundary") {
            target(first); target(second, "next_target"); put("at", at)
        })
        val change = proposal(lunch)
        val initial = snapshot(first, lunch).copy(offlineReady = true)
        val state = ProposalState()
        assertEquals(listOf("Deep work · Work 09:00–11:50", "Reading 11:50–12:30"),
            deriveChange(change, state, initial, now, zone).impact)
        assertEquals(CorrectionStep(ActivityKind.MoveBoundary, first.id, at), changeSteps(change, state, initial, now, zone).single())
        assertTrue(runCatching { proposal(lunch.copy(endAt = null)) }.isFailure)
        assertTrue(runCatching { proposal(lunch.copy(startAt = at)) }.isFailure)
        assertNotNull(deriveChange(change, state, snapshot(first, lunch.copy(name = "Changed")), now, zone).invalid)
        assertNotNull(deriveChange(change, state, initial, change.expiresAt, zone).invalid)
        val sent = mutableListOf<ActivityCommandDto>()
        val transport = object : ActivityTransport {
            override suspend fun read() = initial
            override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto {
                sent += command
                throw java.io.IOException("Offline")
            }
        }
        var durable: String? = null
        val repository = ActivityRepository(transport, object : ActivityStorage {
            override fun load() = durable
            override fun save(value: String) { durable = value }
        })
        repository.refresh()
        assertFalse(repository.moveBoundaryOnline(first.id, at, change.id, initial.cursor))
        assertEquals(change.id, sent.single().assistantProposalId)
        assertEquals(ActivityEffectiveDto("instant", at), sent.single().effective)
        assertEquals(ActivityKind.MoveBoundary, sent.single().kind)
        assertFalse(repository.state.value.pending)
        assertEquals(initial.records, repository.state.value.snapshot!!.records)
    }

    @Test fun splitShortensFirstThenAddsTheSecondPart() {
        val split = TrackingProposal.parse(wire("split") { target(morning); put("at", "2026-09-25T10:00:00Z"); types(reading) })
        val view = deriveChange(split, ProposalState(), snapshot(morning), now, zone)
        assertEquals(listOf("Deep work · Work 09:00–10:00", "Deep work · Reading 10:00–11:00"), view.impact)
        assertEquals(listOf(
            CorrectionStep(ActivityKind.Edit, 10, "2026-09-25T09:00:00Z", "2026-09-25T10:00:00Z"),
            CorrectionStep(ActivityKind.Add, startAt = "2026-09-25T10:00:00Z", endAt = "2026-09-25T11:00:00Z", taskTypeId = 3, name = "Deep work"),
        ), changeSteps(split, ProposalState(), snapshot(morning), now, zone))
        val after = snapshot(morning.copy(endAt = "2026-09-25T10:00:00Z"), morning.copy(id = -2, startAt = "2026-09-25T10:00:00Z"))
        assertEquals("2026-09-25T10:00:00Z", changedRecord(split, after)!!.endAt)
    }

    @Test fun deleteNamesTheBlockAndAppliesOneDeletion() {
        val delete = TrackingProposal.parse(wire("delete") { target(lunch) })
        assertEquals(listOf("Deletes 12:00–12:30 · 30m"), deriveChange(delete, ProposalState(), snapshot(lunch), now, zone).impact)
        assertEquals(listOf(CorrectionStep(ActivityKind.Delete, 11)), changeSteps(delete, ProposalState(), snapshot(lunch), now, zone))
        assertNull(changedRecord(delete, snapshot()))
        assertEquals("Deleted", changeAppliedLine(delete, ProposalState(status = ProposalStatus.Applied), snapshot(), now, zone).first)
    }

    @Test fun pastDatesAreNamedInLabels() {
        val yesterday = morning.copy(startAt = "2026-09-24T09:00:00Z", endAt = "2026-09-24T11:00:00Z")
        val delete = TrackingProposal.parse(wire("delete") { target(yesterday) })
        assertEquals(listOf("Deletes Thu 24 Sep 09:00–11:00 · 2h 0m"), deriveChange(delete, ProposalState(), snapshot(yesterday), now, zone).impact)
    }

    @Test fun liveTrackAdoptingAPlanLinksWithoutSwitchingWhenAlreadyMatching() {
        val track = TrackingProposal.parse(wire("track") { types(work); plan(); putJsonObject("task") { put("id", 7); put("title", "Write report") }; put("block_name", "Report block") })
        val matching = morning.copy(id = 20, taskId = 7, startAt = "2026-09-25T14:05:00Z", endAt = null)
        val linked = deriveProposal(track, ProposalState(), snapshot(matching), now, zone)
        assertEquals(ProposalAction.Link, linked.action)
        assertNull(linked.invalid)
        val counting = matching.copy(plannedBlockId = 4)
        assertNotNull(deriveProposal(track, ProposalState(), snapshot(counting), now, zone).invalid)
        val other = lunch.copy(id = 21, startAt = "2026-09-25T15:00:00Z", endAt = null)
        val switching = deriveProposal(track, ProposalState(), snapshot(other), now, zone)
        assertEquals(ProposalAction.Switch, switching.action)
        assertTrue(switching.impact.contains("Linked to Write report"))
        assertEquals("That Planned Block changed or was removed since the proposal.",
            deriveProposal(track, ProposalState(), snapshot(other, plans = emptyList()), now, zone).invalid)
    }

    @Test fun linkedTaskDistinguishesTheSameTaskTypeFromTheSameActivity() {
        val track = TrackingProposal.parse(wire("track") { types(work); putJsonObject("task") { put("id", 7); put("title", "Write report") }; put("block_name", "Write report") })
        val sameTask = morning.copy(id = 20, name = "Write report", taskId = 7, startAt = "2026-09-25T15:00:00Z", endAt = null)
        assertNotNull(deriveProposal(track, ProposalState(), snapshot(sameTask), now, zone).invalid)
        val otherTask = sameTask.copy(taskId = 8)
        assertNull(deriveProposal(track, ProposalState(), snapshot(otherTask), now, zone).invalid)
    }

    @Test fun backfillCorrectionCarriesThePlannedBlockToTheJournal() = runTest {
        val sent = mutableListOf<ActivityCommandDto>()
        val initial = snapshot(morning).copy(offlineReady = true, serverAt = now.toString())
        val transport = object : ActivityTransport {
            override suspend fun read() = initial
            override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto { sent += command; error("Offline") }
        }
        var durable: String? = null
        val repository = ActivityRepository(transport, object : ActivityStorage { override fun load() = durable; override fun save(value: String) { durable = value } })
        repository.refresh()
        assertFalse(repository.correct(ActivityKind.Edit, 10, endAt = "2026-09-25T10:00:00Z", plannedBlockId = 4))
        assertTrue(repository.correct(ActivityKind.Add, startAt = "2026-09-25T14:00:00Z", endAt = "2026-09-25T15:00:00Z",
            taskTypeId = 1, taskId = 7, name = "Report block", plannedBlockId = 4))
        assertEquals(4, sent.last().plannedBlockId)
        assertEquals(4, repository.state.value.snapshot!!.records.single { it.startAt == "2026-09-25T14:00:00Z" }.plannedBlockId)
    }
}
