package com.timebox.android.ui.assistant

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.History
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.timebox.android.ui.theme.TimeboxTheme
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.format.FormatStyle

@Composable
internal fun AssistantHistoryButton(controller: AssistantController, enabled: Boolean, onOpened: () -> Unit) {
    var show by remember { mutableStateOf(false) }
    IconButton(enabled = enabled, onClick = { show = true }) {
        Icon(Icons.Outlined.History, contentDescription = "Conversation history")
    }
    if (show) AssistantHistoryDialog(controller, onClose = { show = false }, onOpened = {
        show = false
        onOpened()
    })
}

@Composable
private fun AssistantHistoryDialog(controller: AssistantController, onClose: () -> Unit, onOpened: () -> Unit) {
    val scope = rememberCoroutineScope()
    var rows by remember { mutableStateOf(emptyList<AssistantHistoryItem>()) }
    var next by remember { mutableStateOf<String?>(null) }
    var loading by remember { mutableStateOf(true) }
    var opening by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    var archived by remember { mutableStateOf(false) }
    var removing by remember { mutableStateOf<String?>(null) }
    suspend fun load(before: String?) {
        loading = true
        error = null
        try {
            val page = controller.conversationHistory(before, archived)
            rows = if (before == null) page.items else rows + page.items
            next = page.next
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (failure: Exception) {
            error = failure.message ?: "Could not load conversations."
        } finally {
            loading = false
        }
    }
    fun manage(id: String, action: String) {
        scope.launch {
            opening = true
            try { controller.control(action, id); load(null) }
            catch (_: Exception) { error = "Could not update this conversation." }
            finally { opening = false }
        }
    }
    removing?.let { id ->
        AlertDialog(onDismissRequest = { removing = null }, title = { Text("Delete this conversation?") },
            text = { Text("Unfinished work will stop and pending proposals will be discarded. Saved changes will stay.") },
            confirmButton = { TextButton({ removing = null; manage(id, "delete") }) { Text("Delete") } },
            dismissButton = { TextButton({ removing = null }) { Text("Cancel") } })
    }
    LaunchedEffect(controller, archived) { load(null) }
    val dates = remember { DateTimeFormatter.ofLocalizedDateTime(FormatStyle.MEDIUM, FormatStyle.SHORT).withZone(ZoneId.systemDefault()) }
    AlertDialog(
        onDismissRequest = { if (!opening) onClose() },
        title = { Text("Conversation history") },
        text = {
            Column {
                TextButton({ archived = !archived }, enabled = !opening && !loading) {
                    Text(if (archived) "All conversations" else "Archived")
                }
                if (loading) Text("Loading conversations…")
                if (opening) Text("Opening conversation…")
                error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
                if (rows.isEmpty() && !loading && error == null) Text("No saved conversations yet.")
                LazyColumn(Modifier.heightIn(max = 400.dp)) {
                    items(rows, key = { it.id }) { row ->
                        TextButton(enabled = !opening, modifier = Modifier.fillMaxWidth(), onClick = {
                            opening = true
                            controller.openConversation(row.id, resume = !row.ambient) { opened ->
                                if (opened) onOpened()
                                else { opening = false; error = controller.state.value.historyError ?: "Could not open the conversation." }
                            }
                        }) {
                            Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                                Text(row.title, style = TimeboxTheme.type.body)
                                if (row.active || row.attention) Text(listOfNotNull(
                                    "Running".takeIf { row.active }, "Needs attention".takeIf { row.attention }
                                ).joinToString(" · "), style = TimeboxTheme.type.bodySmall)
                                Text(dates.format(row.updated), style = TimeboxTheme.type.bodySmall)
                                if (row.preview.isNotEmpty() && row.preview != row.title) Text(row.preview, style = TimeboxTheme.type.bodySmall)
                            }
                        }
                        Row {
                            if (!row.ambient) TextButton({ manage(row.id, if (archived) "restore" else "archive") }, enabled = !opening) {
                                Text(if (archived) "Restore" else "Archive")
                            }
                            TextButton({ removing = row.id }, enabled = !opening) { Text("Delete") }
                        }
                    }
                    if (next != null || (rows.isEmpty() && error != null)) item {
                        TextButton(enabled = !loading && !opening, onClick = { scope.launch { load(next) } }) {
                            Text(if (next == null) "Retry" else "Earlier conversations")
                        }
                    }
                }
            }
        },
        confirmButton = { TextButton(enabled = !opening, onClick = onClose) { Text("Close") } },
    )
}

@Composable
internal fun HistoricalTrackingProposal(proposal: TrackingProposal, status: String) {
    Surface(shape = MaterialTheme.shapes.medium, color = MaterialTheme.colorScheme.surfaceVariant) {
        Column(Modifier.fillMaxWidth().padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Text(if (proposal.stop) "Stop tracking" else proposal.blockName ?: "Track activity", style = TimeboxTheme.type.body)
            if (proposal.taskTypes.isNotEmpty()) Text(proposal.taskTypes.joinToString { it.path }, style = TimeboxTheme.type.bodySmall)
            proposal.at?.let { Text("Proposed time ${clockLabel(it, ZoneId.systemDefault())}", style = TimeboxTheme.type.bodySmall) }
            Text(when (status) {
                "expired" -> "Tracking Proposal expired."
                "incomplete" -> "The response was incomplete."
                "pending" -> "Waiting for a saved result."
                "recorded" -> "Activity was recorded."
                "not_recorded" -> "Activity was not recorded."
                else -> "Confirmation status unavailable."
            }, style = TimeboxTheme.type.bodySmall)
        }
    }
}

@Composable
internal fun HistoricalTaskProposal(proposal: TaskChangeProposal, state: TaskChangeState, onOpenTask: (Int) -> Unit) {
    val result = state.result
    if (result?.receipt != null) TaskResultCard(result, onOpenTask, proposal = proposal)
    else Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        TaskReviewContent(proposal, false, onOpenTask)
        Text(taskStatusLabel(state.status, result), style = TimeboxTheme.type.bodySmall)
    }
}
