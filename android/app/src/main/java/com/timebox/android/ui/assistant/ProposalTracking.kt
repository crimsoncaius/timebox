package com.timebox.android.ui.assistant

import androidx.compose.runtime.*
import com.timebox.android.ui.plannerActivityRepository
import com.timebox.android.ui.plannerTrackingHandoff
import com.timebox.android.data.ActivityRepository
import com.timebox.android.data.activityIdentityText
import com.timebox.android.data.parseActivityInstant
import com.timebox.android.data.remote.ActivityKind
import com.timebox.android.ui.day.DayLanding
import com.timebox.android.ui.day.RecordRef
import com.timebox.android.ui.day.TrackingHandoff
import com.timebox.android.ui.day.TrackingSheetRequest
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId

/**
 * Applies confirmed Tracking Proposals through the ordinary activity journal (ADR 0014), so confirmation works
 * offline and gets the same Undo as a manual change. The card's live view comes from local tracking state.
 */
class ProposalTracking internal constructor(
    private val controller: AssistantController,
    private val repository: ActivityRepository,
    private val handoff: TrackingHandoff,
    private val onOpenDay: (LocalDate) -> Unit,
    private val scope: kotlinx.coroutines.CoroutineScope,
) {
    internal var now by mutableStateOf(repository.now())
    private var errors by mutableStateOf(emptyMap<String, String>())

    private fun zone() = runCatching { ZoneId.of(repository.state.value.snapshot!!.reportingTimezone) }.getOrDefault(ZoneId.systemDefault())

    internal fun confirm(p: TrackingProposal, view: ProposalView) {
        val snapshot = repository.state.value.snapshot ?: return
        val state = controller.state.value.proposals[p.id] ?: return
        if (state.status != ProposalStatus.Pending || state.applying != null) return
        if (p.changesRecordedTime) return confirmChange(p, view, state, snapshot)
        val plan = localPlan(p, snapshot)
        val typeId = state.chosen ?: p.taskTypes.singleOrNull()?.id
        val running = snapshot.current
        controller.proposalApplying(p.id, view)
        errors = errors - p.id
        scope.launch {
            try {
                var operation: String? = null
                val saved = withContext(Dispatchers.IO) {
                    when (view.action) {
                        ProposalAction.Stop -> repository.command(ActivityKind.Stop, effectiveAt = p.at, observedTargetId = running?.id, assistantProposalId = p.id)
                        ProposalAction.Link -> repository.countTowardPlan(checkNotNull(plan), assistantProposalId = p.id)
                        ProposalAction.Start -> repository.command(ActivityKind.Start, typeId, p.blockName, taskId = p.task?.id, plan = plan,
                            effectiveAt = p.at, assistantProposalId = p.id, onOperation = { operation = it })
                        ProposalAction.Switch -> repository.command(ActivityKind.Switch, typeId, p.blockName, taskId = p.task?.id, plan = plan,
                            effectiveAt = p.at, observedTargetId = running?.id, assistantProposalId = p.id, onOperation = { operation = it })
                        else -> error("Not a live tracking action")
                    }
                }
                val after = repository.state.value.snapshot
                if (!saved || after == null) { errors = errors + (p.id to (repository.state.value.error ?: "Could not apply this change.")); return@launch }
                val record = if (view.action == ProposalAction.Stop || view.action == ProposalAction.Link) running?.let { RecordRef.of(it, snapshot) }
                    else after.records.find { after.provenance[it.id.toString()] == operation }?.let { RecordRef.of(it, after) }
                    ?: operation?.let { RecordRef(it, p.at ?: repository.now()) }
                if (record != null) controller.proposalApplied(p.id, record, operation, stopped = view.action == ProposalAction.Stop)
            } finally { controller.proposalApplying(p.id, null) }
        }
    }

    /** Backfill, edit, split or delete: ordinary journal corrections, in order, after revalidating local state. */
    private fun confirmChange(p: TrackingProposal, view: ProposalView, state: ProposalState, snapshot: com.timebox.android.data.remote.ActivitySnapshotDto) {
        val steps = try { changeSteps(p, state, snapshot, repository.now(), zone()) } catch (error: IllegalStateException) {
            errors = errors + (p.id to (error.message ?: "Could not apply this change.")); return
        }
        controller.proposalApplying(p.id, view)
        errors = errors - p.id
        scope.launch {
            try {
                var saved = 0
                for (step in steps) {
                    val ok = withContext(Dispatchers.IO) {
                        if (step.kind == ActivityKind.MoveBoundary) {
                            repository.moveBoundaryOnline(step.targetId!!, step.startAt!!, p.id, snapshot.cursor)
                        } else repository.correct(step.kind, step.targetId, step.startAt, step.endAt, step.taskTypeId, step.name, step.note,
                            step.taskId, step.clearName, step.clearNote, step.runningOnly, plannedBlockId = step.plannedBlockId,
                            assistantProposalId = p.id)
                    }
                    if (!ok) break
                    saved++
                }
                val reason = repository.state.value.error ?: "Could not apply this change."
                if (saved < steps.size) {
                    errors = errors + (p.id to if (saved > 0) "Only part of this change was saved. Check Day. $reason" else reason)
                    return@launch
                }
                val after = repository.state.value.snapshot
                val record = after?.let { changedRecord(p, it)?.let { block -> RecordRef.of(block, it) } }
                controller.proposalApplied(p.id, record ?: RecordRef("applied:${p.id}", p.start ?: p.target?.startAt ?: repository.now()), null)
            } finally { controller.proposalApplying(p.id, null) }
        }
    }

    private fun viewInDay(p: TrackingProposal, record: com.timebox.android.data.remote.ActualBlockDto) {
        val snapshot = repository.state.value.snapshot ?: return
        val zone = zone()
        val start = parseActivityInstant(record.startAt)
        val name = activityIdentityText(record.name, record.task?.title, record.taskType.name)
        handoff.land(DayLanding(RecordRef.of(record, snapshot), "$name · from ${clockLabel(start, zone)}"))
        onOpenDay((if (record.endAt == null) now else start).atZone(zone).toLocalDate())
    }

    private fun change(p: TrackingProposal) {
        val state = controller.state.value.proposals[p.id] ?: return
        handoff.requestSheet(TrackingSheetRequest(state.chosen ?: p.taskTypes.singleOrNull()?.id, p.blockName, p.at, p.id))
        onOpenDay(now.atZone(zone()).toLocalDate())
    }

    private val actions = ProposalCardActions(
        onConfirm = ::confirm,
        onDismiss = { controller.dismissProposal(it.id) },
        onChange = ::change,
        onChoose = { p, id -> controller.chooseProposal(p.id, id) },
        onViewDay = ::viewInDay,
    )

    @Composable
    fun Card(p: TrackingProposal) {
        val activity by repository.state.collectAsState()
        val states by controller.state.collectAsState()
        val state = states.proposals[p.id] ?: ProposalState()
        val busy = states.proposals[p.id]?.applying != null || activity.busy
        if (p.changesRecordedTime) TrackingChangeCard(p, state, activity.snapshot, now, zone(), busy, errors[p.id], actions)
        else TrackingProposalCard(p, state, activity.snapshot, now, zone(), busy = busy, error = errors[p.id], actions = actions)
    }
}

/** Null where Activity Tracking is unavailable, such as isolated screen tests. */
@Composable
internal fun rememberProposalTracking(controller: AssistantController, state: AssistantState, onOpenDay: (LocalDate) -> Unit): ProposalTracking? {
    val handoff = plannerTrackingHandoff() ?: return null
    val repository = plannerActivityRepository()
    val scope = rememberCoroutineScope()
    val open by rememberUpdatedState(onOpenDay)
    val tracking = remember(controller) { ProposalTracking(controller, repository, handoff, { open(it) }, scope) }
    val cards = state.exchanges.any { it.proposal != null }
    LaunchedEffect(cards) {
        if (!cards) return@LaunchedEffect
        // Cards are live: elapsed time ticks and the impact follows tracking changes made elsewhere.
        launch { while (true) { tracking.now = repository.now(); delay(1000) } }
        launch { while (true) { withContext(Dispatchers.IO) { repository.refresh() }; delay(15_000) } }
    }
    return tracking
}
