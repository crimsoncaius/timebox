package com.timebox.android.ui.assistant

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.AutoAwesome
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import com.timebox.android.ui.theme.TimeboxTheme
import java.time.LocalDate

// Older specialists also ask follow-ups in ordinary Markdown answers.
internal val AssistantExchange.awaitingAnswer: Boolean
    get() = status == "Complete" && !hasProposal && trackingResult == null &&
        internalConversationId == null && (askUser != null || answer.contains('?') || answer.contains('？'))

/** A single response above the shortcuts. No window, scrim or automatic focus. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun AmbientNotification(
    controller: AssistantController,
    state: AssistantState,
    exchange: AssistantExchange,
    onCollapse: () -> Unit,
    onDismiss: () -> Unit,
    onReply: () -> Unit,
    onSend: (String) -> Unit,
    onOpenTask: (Int) -> Unit,
    onOpenDay: (LocalDate) -> Unit,
    onOpenTrends: (LocalDate, LocalDate) -> Unit,
) {
    val colors = TimeboxTheme.colors
    val type = TimeboxTheme.type
    val question = exchange.awaitingAnswer
    val prompt = exchange.askUser
    val hasCancel = question && prompt != null && state.canSendMessage
    val screenHeight = LocalConfiguration.current.screenHeightDp.dp
    Surface(
        Modifier.widthIn(max = 560.dp).padding(horizontal = 12.dp, vertical = 8.dp),
        shape = RoundedCornerShape(24.dp), color = colors.raised, contentColor = colors.on, shadowElevation = 6.dp,
    ) {
        Column {
            Row(Modifier.padding(start = 16.dp, end = if (hasCancel) 16.dp else 4.dp), verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Outlined.AutoAwesome, "Timebox Assistant", Modifier.size(20.dp), tint = colors.accent)
                Box(Modifier.weight(1f).padding(start = 10.dp, end = if (hasCancel) 0.dp else 10.dp, top = 10.dp, bottom = 10.dp)
                    .heightIn(max = screenHeight * .16f).verticalScroll(rememberScrollState())
                    .semantics { liveRegion = LiveRegionMode.Polite }) {
                    when {
                        question -> AssistantMarkdown(exchange.answer)
                        exchange.hasProposal -> Text("Review changes", style = type.label)
                        else -> Text(exchange.error ?: "Assistant response", style = type.label)
                    }
                }
                if (!hasCancel) IconButton(onClick = onDismiss) { Icon(Icons.Outlined.Close, "Dismiss") }
            }
            if (question) {
                if (prompt != null && state.canSendMessage) {
                    Column(Modifier.fillMaxWidth().heightIn(max = screenHeight * .30f)
                        .verticalScroll(rememberScrollState()).padding(horizontal = 14.dp, vertical = 4.dp)) {
                        QuestionControls(prompt, inline = true, reply = onSend)
                    }
                }
            } else {
                Column(Modifier.fillMaxWidth().heightIn(max = screenHeight * .34f).verticalScroll(rememberScrollState())
                    .padding(horizontal = 12.dp, vertical = 4.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    val recovery = controller.taskRecovery?.state?.collectAsState()?.value ?: TaskRecoveryState()
                    val tracking = rememberProposalTracking(controller, state, onOpenDay)
                    AssistantExchangeContent(controller, state, exchange, recovery, tracking, onOpenTask, onOpenDay, onOpenTrends)
                    if (state.needsAmbientRefresh) TextButton(onClick = controller::restoreAmbientConversation,
                        enabled = !state.historyLoading) { Text("Refresh result") }
                    state.historyError?.let { Text(it, color = colors.error) }
                }
            }
            FlowRow(Modifier.fillMaxWidth().padding(horizontal = 10.dp, vertical = 2.dp),
                horizontalArrangement = Arrangement.SpaceBetween) {
                if (!question) {
                    TextButton(onClick = onCollapse) { Text("Collapse", color = colors.accent) }
                } else if (hasCancel) {
                    TextButton(onClick = { onSend("Cancel request") }) {
                        Text("Cancel", style = type.button, color = colors.onVariant)
                    }
                }
                if (state.canSendMessage) TextButton(onClick = onReply) {
                    Text(if (question) "Type reply" else "Reply",
                        style = type.button, color = colors.accent)
                }
            }
        }
    }
}
