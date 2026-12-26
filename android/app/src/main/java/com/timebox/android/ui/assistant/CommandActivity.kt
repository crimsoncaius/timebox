package com.timebox.android.ui.assistant

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalAccessibilityManager
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import com.timebox.android.ui.theme.TimeboxTheme
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.serialization.json.*
import java.time.LocalDate
import java.util.UUID

data class AssistantCommand(val data: JsonObject) {
    val id = UUID.fromString(data.getValue("run_id").jsonPrimitive.content).toString()
    val thread = data["conversation_id"]?.jsonPrimitive?.contentOrNull
    val pending = data["status"]?.jsonPrimitive?.content in setOf("queued", "running")
    val quick = data["surface"]?.jsonPrimitive?.content == "quick"
    val ambient = data["surface"]?.jsonPrimitive?.content == "ambient"
    private val result = data["tracking_result"] as? JsonObject
    val date = (result?.get("block_targets") as? JsonArray)?.firstOrNull()?.jsonObject?.get("date")
        ?.jsonPrimitive?.contentOrNull?.let { runCatching { LocalDate.parse(it) }.getOrNull() }
    val undo = result?.get("status")?.jsonPrimitive?.content == "recorded" && result["undo_available"] == JsonPrimitive(true)
    val silent = data["private"] == JsonPrimitive(true) || data["status"] == JsonPrimitive("stopped") || (quick && !undo)
    val label = if (data["private"] == JsonPrimitive(true)) "Private command" else data["question"]?.jsonPrimitive?.content.orEmpty()
    val step = data["step"]?.jsonPrimitive?.content ?: "Working…"
    val summary = data["summary"]?.jsonPrimitive?.contentOrNull ?: "Open Assistant to review the result."
}

@Composable
internal fun CommandActivity(
    assistant: AssistantController, ambient: AssistantController, server: String,
    conversation: AssistantState, dock: AssistantState, visible: Boolean, inlineRun: String?,
    modifier: Modifier, onRefresh: () -> Unit, onView: (AssistantCommand) -> Unit,
) {
    val scope = rememberCoroutineScope()
    val inbox = LocalInbox.current
    val duration = (inbox?.duration ?: 5) * 1000L
    val timeout = LocalAccessibilityManager.current?.calculateRecommendedTimeoutMillis(duration,
        containsIcons = true, containsText = true, containsControls = true) ?: duration
    val device = LocalDelivery.current
    val queued by assistant.queueSize.collectAsState()
    val ambientQueued by ambient.queueSize.collectAsState()
    var commands by remember { mutableStateOf(emptyList<AssistantCommand>()) }
    val delivered = remember { mutableSetOf<String>() }
    val observed = remember { mutableSetOf<String>() }
    var expanded by remember { mutableStateOf(false) }
    var confirm by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    var changing by remember { mutableStateOf(false) }
    var pressed by remember { mutableStateOf(false) }
    val active = commands.filter { it.pending }
    val ordinary = commands.filter { !it.pending && !it.silent && it.data.field("suppress_banner") != "true" && it.id != inlineRun }
    val alert = inbox?.alert
    val results = ordinary + if (alert == null) emptyList() else listOf(AssistantCommand(buildJsonObject {
        put("run_id",alert.id); put("status","completed"); put("surface","notification")
        put("summary", alert.data.field("detail")); put("question", alert.data.field("title"))
    }))
    val currentInline by rememberUpdatedState(inlineRun)
    val refresh by rememberUpdatedState(onRefresh)
    fun dismiss(item: AssistantCommand) {
        if (item.id == alert?.id) { inbox?.alert = null; return }
        if (!delivered.add(item.id)) return
        commands = commands.filterNot { it.id == item.id }
        error = null
        scope.launch {
            try { assistant.commandTransport(server).commandAction(item.id, "delivered") }
            catch (e: Exception) { delivered.remove(item.id) }
        }
    }
    fun stop(items: List<AssistantCommand>) {
        scope.launch {
            try { items.forEach { assistant.commandTransport(server).commandAction(it.id, "stop") } }
            catch (_: Exception) { error = "Could not stop the command. Check its status in Assistant." }
        }
    }
    LaunchedEffect(assistant, conversation.busy, dock.busy, queued, ambientQueued) {
        var api: AssistantTransport? = null
        while (isActive) {
            try {
                val client = api ?: assistant.commandTransport(server).also { api = it }
                val list = client.commands().filter { it.id !in delivered }
                commands = list
                if (list.none { it.pending }) { expanded = false; confirm = false }
                for (item in list.filterNot { it.pending }) {
                    if (observed.add(item.id) && item.undo) refresh()
                    (if (item.ambient) ambient else assistant).reconcileCommand(item)
                    if (item.silent || item.id == currentInline) dismiss(item)
                }
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (_: Exception) { api = null }
            delay(if (commands.any { it.pending } || queued + ambientQueued > 0 || conversation.busy || dock.busy) 850L else 15_000L)
        }
    }
    if (!visible) return
    val colors = TimeboxTheme.colors
    Column(modifier.widthIn(max = 380.dp), horizontalAlignment = Alignment.End, verticalArrangement = Arrangement.spacedBy(4.dp)) {
        results.firstOrNull()?.let { item ->
            val notice = alert?.takeIf { item.id == it.id }
            LaunchedEffect(notice?.id) {
                if (notice != null && inbox?.displayed?.add(notice.id)==true) device?.change("display") {
                    put("id",notice.id); put("version",notice.version)
                }
            }
            LaunchedEffect(item.id, expanded, pressed, changing, error, timeout) {
                if (duration > 0 && !expanded && !pressed && !changing && error == null) { delay(timeout); dismiss(item) }
            }
            Surface(Modifier.fillMaxWidth().pointerInput(item.id) {
                detectTapGestures(onPress = { pressed = true; try { tryAwaitRelease() } finally { pressed = false } })
            }, color = colors.card, shape = RoundedCornerShape(20.dp), border = BorderStroke(1.dp, colors.hairline)) {
                Column(Modifier.padding(horizontal = 16.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(notice?.data?.field("title") ?: if (results.size > 1) "Assistant · ${results.size} results" else "Assistant",
                            Modifier.weight(1f), style = TimeboxTheme.type.body, color = colors.on)
                        TextButton(onClick = { inbox?.read(item.id); dismiss(item) }, enabled = !changing) { Text("Dismiss") }
                    }
                    Text(error ?: item.summary, style = TimeboxTheme.type.bodySmall, color = colors.on, maxLines = 4)
                    Row {
                        TextButton(onClick = { inbox?.read(item.id); dismiss(item); if (notice != null) { if (notice.targets.isNotEmpty()) inbox?.pendingVisit = notice; inbox?.open?.invoke() } else onView(item) }, enabled = !changing) {
                            Text(if (notice != null && notice.targets.isEmpty()) "Review" else if (item.summary.length > 160) "Read more" else "View")
                        }
                        if (item.undo && error == null) TextButton(enabled = !changing, onClick = {
                            changing = true
                            scope.launch {
                                try {
                                    val source = if (item.quick) "quick-tracking" else "runs"
                                    val response = assistant.commandTransport(server).reviewRequest("$source/${item.id}/undo", buildJsonObject {})
                                    check(response["status"] == JsonPrimitive("undone"))
                                    refresh()
                                    dismiss(item)
                                } catch (_: Exception) {
                                    error = "Could not undo. View the latest result before making another change."
                                } finally { changing = false }
                            }
                        }) { Text("Undo") }
                    }
                }
            }
        }
        if (active.isNotEmpty()) Surface(onClick = { expanded = true }, shape = RoundedCornerShape(28.dp), color = colors.card,
            border = BorderStroke(1.dp, colors.hairline), modifier = Modifier.semantics {
                contentDescription = "Assistant progress, ${active.size} active"
            }) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                val first = active.first()
                if ((first.data["elapsed_seconds"]?.jsonPrimitive?.intOrNull ?: 0) >= 10)
                    Text(first.step, Modifier.padding(start = 14.dp), color = colors.on, style = TimeboxTheme.type.bodySmall)
                Box(Modifier.size(48.dp), contentAlignment = Alignment.Center) {
                    CircularProgressIndicator(Modifier.size(26.dp), strokeWidth = 2.dp)
                    Text(active.size.toString(), style = TimeboxTheme.type.bodySmall, color = colors.on)
                }
            }
        }
    }
    if (expanded) AlertDialog(onDismissRequest = { expanded = false }, title = { Text("Assistant activity") },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState())) {
                error?.let { Text(it) }
                active.forEach { item ->
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text(item.label, maxLines = 2)
                            Text(item.step, style = TimeboxTheme.type.bodySmall)
                        }
                        TextButton(enabled = item.data["stop_requested"] != JsonPrimitive(true), onClick = { stop(listOf(item)) }) { Text("Stop") }
                    }
                }
            }
        }, confirmButton = { TextButton(onClick = { expanded = false }) { Text("Done") } },
        dismissButton = { if (active.size > 1) TextButton(onClick = { confirm = true }) { Text("Stop all") } })
    if (confirm) AlertDialog(onDismissRequest = { confirm = false }, title = { Text("Stop all running and queued commands?") },
        confirmButton = { TextButton(onClick = { confirm = false; stop(active) }) { Text("Stop all") } },
        dismissButton = { TextButton(onClick = { confirm = false }) { Text("Cancel") } })
}
