package com.timebox.android.ui.assistant

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowForward
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.timebox.android.data.parseActivityInstant
import com.timebox.android.data.remote.ActivitySnapshotDto
import com.timebox.android.data.remote.ActualBlockDto
import com.timebox.android.ui.theme.TimeboxShapes
import com.timebox.android.ui.theme.TimeboxTheme
import java.time.Duration
import java.time.Instant
import java.time.ZoneId

/** What an applied change card shows: the resulting block's range, or that it was deleted. */
internal fun changeAppliedLine(p: TrackingProposal, state: ProposalState, snapshot: ActivitySnapshotDto?, now: Instant, zone: ZoneId): Pair<String, ActualBlockDto?> {
    if (p.kind == ProposalKind.Delete) return "Deleted" to null
    val record = snapshot?.let { state.record?.find(it) } ?: return "Applied · since changed" to null
    val start = parseActivityInstant(record.startAt)
    val end = record.endAt?.let(::parseActivityInstant) ?: now
    if (p.kind == ProposalKind.MoveBoundary) {
        val next = p.nextTarget!!
        val following = snapshot.records.find { it.id == next.id && parseActivityInstant(it.startAt) == p.at &&
            it.endAt?.let(::parseActivityInstant) == next.endAt }
        if (following == null || record.id != p.target!!.id || start != p.target.startAt || end != p.at)
            return "Applied · since changed" to null
        return "Saved · ${rangeLabel(start, end, now, zone)} / ${rangeLabel(end, next.endAt!!, now, zone)}" to record
    }
    return "Saved · ${rangeLabel(start, end, now, zone)} · ${spanLabel(Duration.between(start, end))}" to record
}

/**
 * A schema 2 change to recorded time — backfill, edit, split or delete — in the conversation. Like a live Tracking
 * Proposal it is pending until confirmed, revalidated against local tracking state, and expires after fifteen minutes.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun TrackingChangeCard(
    p: TrackingProposal, state: ProposalState, snapshot: ActivitySnapshotDto?, now: Instant, zone: ZoneId,
    busy: Boolean, error: String?, actions: ProposalCardActions,
) {
    val colors = TimeboxTheme.colors
    val type = TimeboxTheme.type
    val expired = state.status == ProposalStatus.Pending && state.applying == null && now >= p.expiresAt
    val pending = state.status == ProposalStatus.Pending && !expired
    val view = state.applying ?: snapshot?.let { deriveChange(p, state, it, now, zone) }
    val live = pending && view != null && view.invalid == null
    val applied = if (state.status == ProposalStatus.Applied) changeAppliedLine(p, state, snapshot, now, zone) else null
    val chosen = state.chosen ?: p.taskTypes.singleOrNull()?.id
    Surface(color = colors.field, shape = TimeboxShapes.card, border = BorderStroke(1.dp, if (live) colors.actualBorder else colors.hairline)) {
        Column(Modifier.fillMaxWidth().padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                Box(Modifier.size(6.dp).clip(CircleShape).background(if (live) colors.actual else colors.onVariant.copy(alpha = .4f)))
                Text(when {
                    state.status == ProposalStatus.Applied -> if (p.kind == ProposalKind.Delete) "DELETED" else "SAVED"
                    state.status == ProposalStatus.Dismissed -> "DISMISSED"
                    expired -> "EXPIRED"
                    view == null -> "TRACKING CHANGE"
                    view.invalid != null -> "CAN'T ${view.action.kicker.uppercase()}"
                    else -> view.action.kicker.uppercase()
                }, Modifier.weight(1f).semantics { heading() }, style = type.kicker, color = colors.onVariant)
                val left = Duration.between(now, p.expiresAt)
                if (live && state.applying == null && left <= Duration.ofMinutes(5)) Text("Expires in ${left.toMinutes() + 1} min", style = type.bodySmall, color = colors.onVariant)
            }
            Text(if (p.nextTarget != null) "${p.target!!.name ?: p.target.taskType.path} / ${p.nextTarget.name ?: p.nextTarget.taskType.path}"
                else view?.title ?: p.target?.let { it.name ?: it.taskType.path } ?: p.taskTypes.singleOrNull()?.path ?: "Choose an activity",
                style = type.sectionTitle, color = if (pending) colors.on else colors.onVariant, maxLines = 2, overflow = TextOverflow.Ellipsis)
            when {
                pending && state.applying != null -> Text(state.applying.action.progress,
                    Modifier.semantics { liveRegion = LiveRegionMode.Polite }, style = type.body, color = colors.onVariant)
                pending && view != null -> {
                    if (p.kind == ProposalKind.Backfill && p.taskTypes.size > 1) FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        p.taskTypes.forEach { option ->
                            FilterChip(selected = chosen == option.id, onClick = { actions.onChoose(p, option.id) }, enabled = !busy, label = { Text(option.path) })
                        }
                    }
                    if (view.invalid != null) Text(view.invalid, style = type.body, color = colors.onVariant)
                    view.impact.forEach { Text(it, style = type.bodySmall, color = colors.onVariant) }
                    error?.let { Text(it, style = type.bodySmall, color = MaterialTheme.colorScheme.error, modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite }) }
                    Row(Modifier.fillMaxWidth().padding(top = 4.dp), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                        TextButton(onClick = { actions.onDismiss(p) }, enabled = !busy) { Text("Dismiss", style = type.button) }
                        Spacer(Modifier.weight(1f))
                        if (view.invalid == null) Button(onClick = { actions.onConfirm(p, view) }, enabled = !busy && (chosen != null || p.kind != ProposalKind.Backfill),
                            shape = RoundedCornerShape(50), modifier = Modifier.heightIn(min = 44.dp),
                            colors = if (p.kind == ProposalKind.Delete) ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.error) else ButtonDefaults.buttonColors()) {
                            Text(if (busy) view.action.progress else view.action.label, style = type.button)
                        }
                    }
                }
                pending -> Text("Connect once to load Activity Tracking.", style = type.bodySmall, color = colors.onVariant)
                applied != null -> {
                    Text(applied.first, style = type.mono.copy(fontSize = 13.sp), color = colors.onVariant)
                    applied.second?.let { record ->
                        TextButton(onClick = { actions.onViewDay(p, record) }, contentPadding = PaddingValues(0.dp)) {
                            Text("View in Day", style = type.button)
                            Spacer(Modifier.width(4.dp))
                            Icon(Icons.AutoMirrored.Rounded.ArrowForward, null, Modifier.size(16.dp))
                        }
                    }
                }
                else -> Text(if (expired) "Expired · not applied" else "Dismissed · not applied", style = type.mono.copy(fontSize = 13.sp), color = colors.onVariant)
            }
        }
    }
}
