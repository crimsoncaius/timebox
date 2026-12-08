package com.timebox.android.ui.assistant

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import com.timebox.android.ui.theme.TimeboxTheme
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonPrimitive
import java.time.Instant

data class PlanningProposal(
    val id: String,
    val conversationId: String,
    val runId: String,
    val action: String,
    val title: String,
    val details: List<String>,
    val confirmLabel: String,
    val expiresAt: Instant,
) {
    companion object {
        fun parse(data: JsonObject): PlanningProposal {
            check(data.integer("schema_version") == 1)
            return PlanningProposal(
                data.uuid("proposal_id"), data.uuid("conversation_id"), data.uuid("originating_run_id"),
                data.text("action"), data.text("title"),
                data.getValue("details").jsonArray.map { it.jsonPrimitive.also { value -> check(value.isString) }.content },
                data.text("confirm_label"), Instant.parse(data.text("expires_at")),
            )
        }
    }
}

data class PlanningProposalState(val status: String = "pending", val message: String? = null, val busy: Boolean = false) {
    companion object {
        fun parse(data: JsonObject, proposalId: String): PlanningProposalState {
            check(data.integer("schema_version") == 1 && data.uuid("proposal_id") == proposalId)
            val status = data.text("status").also {
                check(it in setOf("pending", "draft", "applied", "stale", "dismissed", "cancelled", "expired", "replaced", "invalid"))
            }
            if (status == "applied") Instant.parse(data.text("committed_at"))
            return PlanningProposalState(status, data.optionalText("message"))
        }
    }
}

internal enum class PlanningAction(val suffix: String) {
    Confirm("/confirm"), Dismiss("/dismiss"), Check("")
}

@Composable
internal fun PlanningProposalCard(
    proposal: PlanningProposal,
    state: PlanningProposalState,
    sourceStatus: String,
    onAction: (PlanningAction) -> Unit,
) {
    val colors = TimeboxTheme.colors
    Surface(
        modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(12.dp),
        color = colors.card,
        border = BorderStroke(1.dp, colors.hairline),
    ) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(proposal.title, Modifier.semantics { heading() }, style = TimeboxTheme.type.body)
            proposal.details.forEach { Text(it, style = TimeboxTheme.type.bodySmall) }
            val message = when {
                sourceStatus == "Interrupted" || sourceStatus == "Stopped" -> "The response did not finish."
                sourceStatus != "Complete" -> "Waiting for the response to finish."
                state.busy -> "Checking with Timebox…"
                else -> state.message
            }
            message?.let { Text(it, Modifier.semantics { liveRegion = LiveRegionMode.Polite }, style = TimeboxTheme.type.bodySmall) }
            if (sourceStatus == "Complete") {
                when (state.status) {
                    "pending" -> {
                        Button(onClick = { onAction(PlanningAction.Confirm) }, enabled = !state.busy, modifier = Modifier.fillMaxWidth()) {
                            Text(proposal.confirmLabel)
                        }
                        TextButton(onClick = { onAction(PlanningAction.Dismiss) }, enabled = !state.busy) { Text("Dismiss proposal") }
                    }
                    "unknown" -> {
                        TextButton(onClick = { onAction(PlanningAction.Check) }, enabled = !state.busy) { Text("Check result") }
                    }
                }
            }
        }
    }
}
