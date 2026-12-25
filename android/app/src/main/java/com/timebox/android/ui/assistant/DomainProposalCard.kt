package com.timebox.android.ui.assistant

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import com.timebox.android.TimeboxApplication
import com.timebox.android.ui.theme.TimeboxShapes
import com.timebox.android.ui.theme.TimeboxTheme

/** Renders an exchange's Habit, Goal or Setting Proposal with its live card state. */
@Composable
fun DomainProposalSlot(controller: AssistantController, exchange: AssistantExchange) {
    val proposal = exchange.domainProposal ?: return
    val states by controller.domainProposals.states.collectAsState()
    val assistantState by controller.state.collectAsState()
    val readOnly = ((exchange.historicalDomain || com.timebox.android.BuildConfig.MULTI_USER) && proposal.appliesOnDevice) || assistantState.historyClosed
    val app = LocalContext.current.applicationContext as TimeboxApplication
    val device = remember(app) { AndroidDeviceSettings(app) }
    DomainProposalCard(proposal, states[proposal.id] ?: DomainProposalState(DomainProposalStatus.Dismissed),
        confirmable = exchange.status == "Complete",
        readOnly = readOnly,
        onConfirm = { controller.domainProposals.confirm(proposal, device) },
        onDismiss = { controller.domainProposals.dismiss(proposal) },
        onCheck = { controller.domainProposals.check(proposal) })
}

internal fun domainStatusLine(proposal: DomainProposal, state: DomainProposalState): String? = when (state.status) {
    DomainProposalStatus.Pending -> null
    DomainProposalStatus.Working -> if (proposal.appliesOnDevice) "Applying on this device…" else "Saving…"
    DomainProposalStatus.Applied -> if (proposal.appliesOnDevice) "Applied on this device" else "Applied"
    DomainProposalStatus.Dismissed -> "Dismissed · not applied"
    DomainProposalStatus.Stale -> "Changed since proposed · not applied"
    DomainProposalStatus.Rejected -> "Not applied"
    DomainProposalStatus.Expired -> "Expired · not applied"
    DomainProposalStatus.Unknown -> "Result unknown"
}

@Composable
fun DomainProposalCard(
    proposal: DomainProposal, state: DomainProposalState, confirmable: Boolean,
    onConfirm: () -> Unit, onDismiss: () -> Unit, onCheck: () -> Unit,
    readOnly: Boolean = false,
) {
    val colors = TimeboxTheme.colors
    val type = TimeboxTheme.type
    val pending = state.status == DomainProposalStatus.Pending
    val kicker = when (proposal.kind) { "habit_ticks" -> "HABITS"; "time_goal" -> "TIME GOAL"; "workout" -> "WORKOUTS"; else -> "SETTING" }
    Surface(color = colors.field, shape = TimeboxShapes.card, border = BorderStroke(1.dp, if (pending) colors.actualBorder else colors.hairline)) {
        Column(Modifier.fillMaxWidth().padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(kicker, Modifier.weight(1f).semantics { heading() }, style = type.kicker, color = colors.onVariant)
                if (proposal.appliesOnDevice) Text("This device", style = type.bodySmall, color = colors.onVariant)
            }
            Text(proposal.title, style = type.sectionTitle, color = if (pending) colors.on else colors.onVariant)
            proposal.changes.forEach { Text(it, style = type.body, color = colors.on) }
            if (pending) proposal.notes.forEach { Text(it, style = type.bodySmall, color = colors.onVariant) }
            domainStatusLine(proposal, state)?.let {
                Text(it, Modifier.semantics { liveRegion = LiveRegionMode.Polite }, style = type.label, color = colors.onVariant)
            }
            state.message?.let { Text(it, style = type.bodySmall, color = colors.onVariant) }
            if (!readOnly && confirmable && (pending || state.status == DomainProposalStatus.Unknown)) Row(
                Modifier.fillMaxWidth().padding(top = 4.dp), horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                if (pending) TextButton(onClick = onDismiss) { Text("Dismiss", style = type.button) }
                if (state.status == DomainProposalStatus.Unknown) TextButton(onClick = onCheck) { Text("Check result", style = type.button) }
                Spacer(Modifier.weight(1f))
                if (pending) Button(onClick = onConfirm, enabled = confirmable, shape = RoundedCornerShape(50), modifier = Modifier.heightIn(min = 44.dp)) {
                    Text(if (proposal.appliesOnDevice) "Apply" else "Confirm", style = type.button)
                }
            }
        }
    }
}
