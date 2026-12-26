package com.timebox.android.ui.assistant

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.LazyListLayoutInfo
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.KeyboardArrowLeft
import androidx.compose.material.icons.outlined.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.*
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.timebox.android.ui.theme.TimeboxTheme
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.json.*
import java.util.UUID

internal fun JsonObject.field(key: String) = (get(key) as? JsonPrimitive)?.contentOrNull

internal data class PlannerNotice(val data: JsonObject) {
    val id = UUID.fromString(data.field("id")).toString()
    val run = UUID.fromString(data.field("run_id")).toString()
    val version = data.getValue("version").jsonPrimitive.long
    val unread = data.field("unread") == "true"
    val group = data.field("group") ?: "Today"
    val section = data.field("section")
    val complete = section == "recent"
    val question = data["question"] as? JsonObject
    val actions = data["actions"]?.jsonArray.orEmpty().map { it.jsonPrimitive.content }
    val remaining = data["remaining"]?.jsonArray.orEmpty().map { it.jsonObject }
    val targets = data["targets"]?.jsonArray.orEmpty().map { it.jsonObject }
    val ref = buildJsonObject { put("id", id); put("version", version) }
}

internal data class PlannerNoticeTarget(
    val run: String, val id: Int, val date: java.time.LocalDate, val minute: Int, val name: String,
)

internal class NotificationInbox {
    var items by mutableStateOf(emptyList<PlannerNotice>())
        private set
    var revision by mutableLongStateOf(-1)
        private set
    var enabled by mutableStateOf(true)
    var alert by mutableStateOf<PlannerNotice?>(null)
    var duration by mutableIntStateOf(5)
    val displayed = mutableSetOf<String>()
    var offline by mutableStateOf(false)
    var busy by mutableStateOf(false)
    var error by mutableStateOf<String?>(null)
    var links by mutableStateOf(emptyList<PlannerNotice>())
    var copies = emptyMap<String, Long>()
    var pendingVisit by mutableStateOf<PlannerNotice?>(null)
    var refresh: suspend () -> Unit = {}
    var requestedAction by mutableStateOf<PushTap?>(null)
    var entry by mutableStateOf<String?>(null)
    var exchange by mutableStateOf<String?>(null)
    var habitCell by mutableStateOf<String?>(null)
    var block by mutableStateOf<PlannerNoticeTarget?>(null)
    var showing by mutableStateOf(false)
    var open: () -> Unit = {}
    var act: (String, List<PlannerNotice>, String?) -> Unit = { _, _, _ -> }
    val unread get() = items.filter { it.unread }
    var local by mutableStateOf<LocalCommands?>(null)
    val attention get() = local?.pending == true || items.any { it.section == "attention" }
    val expanded = mutableStateMapOf<String, Boolean>()
    val drafts = mutableStateMapOf<String, String>()
    val selections = mutableStateMapOf<String, List<String>>()

    fun receive(snapshot: JsonObject) {
        val incoming = snapshot.getValue("revision").jsonPrimitive.long
        val active = snapshot.getValue("enabled").jsonPrimitive.boolean
        if (active && incoming < revision) return
        val rows = if (active) snapshot.getValue("items").jsonArray.map { PlannerNotice(it.jsonObject) } else emptyList()
        duration = snapshot.field("duration")?.toIntOrNull() ?: 5
        links = snapshot["links"]?.jsonArray.orEmpty().map { PlannerNotice(it.jsonObject) }
        copies = snapshot["channel_items"]?.jsonArray?.associate {
            it.jsonObject.field("id").orEmpty() to it.jsonObject.getValue("version").jsonPrimitive.long
        } ?: rows.filter { it.unread }.associate { it.id to it.version }
        val candidate = (snapshot["alert"] as? JsonObject)?.let(::PlannerNotice)
        if (!active || (alert != null && (rows + links).none { it.id == alert?.id && it.unread && it.version == alert?.version } && alert?.id != candidate?.id)) alert = null
        if (alert == null && candidate != null && candidate.id !in displayed) alert = candidate
        revision = incoming
        enabled = active
        if (!active) entry = null
        items = rows
        offline = false
        val runs = rows.map { it.run }.toSet()
        drafts.keys.retainAll(runs)
        selections.keys.retainAll(runs)
        expanded.keys.retainAll(rows.map { it.id }.toSet())
    }
    suspend fun resolve(reference: PlannerNotice): PlannerNotice? {
        refresh()
        val fresh = links.firstOrNull { !offline && it.id == reference.id && it.version == reference.version }
        if (fresh == null) error = "This notification changed. Review the latest details."
        return fresh
    }

    fun read(run: String) {
        val rows = unread.filter { it.run == run }
        if (rows.isNotEmpty()) act("read", rows, null)
    }
}

internal val LocalInbox = compositionLocalOf<NotificationInbox?> { null }

@Composable
internal fun ObserveNotifications(
    inbox: NotificationInbox, assistant: AssistantController, server: String, active: Boolean,
    list: LazyListState, open: () -> Unit, onChange: () -> Unit,
) {
    val scope = rememberCoroutineScope()
    suspend fun refresh() {
        try {
            val transport = assistant.commandTransport(server)
            val response = transport.reviewRequest("notifications")
            val atTop = inbox.showing && !list.canScrollBackward && !list.isScrollInProgress
            val previous = inbox.items.firstOrNull()?.id
            inbox.receive(response)
            (response["anchor"] as? JsonObject)?.let { assistant.local?.reconcile(it, transport) }
            // Keep the top visible when a new Running section is inserted above the old first key.
            if (atTop && previous != inbox.items.firstOrNull()?.id) list.requestScrollToItem(0)
        }
        catch (cancelled: CancellationException) { throw cancelled }
        catch (_: Exception) { inbox.offline = true }
    }
    SideEffect {
        inbox.refresh = ::refresh
        inbox.local = assistant.local
        inbox.open = open
        inbox.act = { action, rows, message ->
            scope.launch {
                if (action == "refresh") {
                    inbox.error = null
                    refresh()
                    return@launch
                }
                val writing = action != "read"
                if (rows.isEmpty() || (writing && inbox.busy)) return@launch
                if (writing) { inbox.busy = true; inbox.error = null }
                try {
                    val body = buildJsonObject {
                        put("action", action)
                        put("items", JsonArray(rows.map { it.ref }))
                        if (action in listOf("reply", "cancel", "retry", "revise", "use_provider")) put("run_id", UUID.randomUUID().toString())
                        if (message != null) put("message", message)
                    }
                    inbox.receive(assistant.commandTransport(server).reviewRequest("notifications", body))
                    if (action in listOf("undo", "apply_group", "undo_selected")) onChange()
                } catch (cancelled: CancellationException) { throw cancelled }
                catch (_: Exception) {
                    if (writing) inbox.error = "Could not complete this action. The result may have changed."
                    refresh()
                } finally { if (writing) inbox.busy = false }
            }
        }
    }
    LaunchedEffect(active, inbox.entry) {
        while (active) {
            refresh()
            delay(2300)
        }
    }
}

@Composable
internal fun NotificationBell() {
    val inbox = LocalInbox.current ?: return
    if (!inbox.enabled) return
    val count = inbox.unread.size
    val colors = TimeboxTheme.colors
    val description = "Notifications" + when {
        count > 0 -> ", $count unread"
        inbox.attention -> ", needs attention"
        else -> ""
    }
    IconButton(onClick = { inbox.open() }) {
        BadgedBox(badge = {
            if (count > 0) Badge(containerColor = colors.planned) { Text(count.toString()) }
            else if (inbox.attention) Badge(containerColor = colors.planned)
        }) { Icon(Icons.Outlined.Notifications, description, tint = colors.on) }
    }
}

internal fun LazyListLayoutInfo.visible(id: Any): Boolean {
    val row = visibleItemsInfo.find { it.key == id } ?: return false
    val height = minOf(viewportEndOffset, row.offset + row.size) - maxOf(viewportStartOffset, row.offset)
    return height * 2 >= minOf(row.size, viewportEndOffset - viewportStartOffset)
}

@Composable
internal fun NotificationCentre(
    inbox: NotificationInbox, list: LazyListState, modifier: Modifier, active: Boolean,
    onSettings: () -> Unit, onVisit: (PlannerNotice, JsonObject?) -> Unit,
) {
    val colors = TimeboxTheme.colors
    val type = TimeboxTheme.type
    LaunchedEffect(inbox.pendingVisit) {
        val link = inbox.pendingVisit ?: return@LaunchedEffect
        inbox.resolve(link)?.let { fresh ->
            inbox.read(fresh.run)
            onVisit(fresh, fresh.targets.single())
        }
        inbox.pendingVisit = null
    }
    val unread = inbox.unread
    val running = inbox.items.filter { "stop" in it.actions }
    var stop by remember { mutableStateOf<List<PlannerNotice>>(emptyList()) }
    if (stop.isNotEmpty()) AlertDialog(onDismissRequest = { stop = emptyList() },
        title = { Text("Stop all running and queued commands?") }, text = { Text("Saved changes will stay.") },
        confirmButton = { TextButton({ inbox.act("stop_all", stop, null); stop = emptyList() }) { Text("Stop all") } },
        dismissButton = { TextButton({ stop = emptyList() }) { Text("Cancel") } })
    inbox.requestedAction?.let { tap ->
        val row = inbox.items.firstOrNull { it.id == tap.id }
        val label = if (tap.action == "retry") "Retry" else "Undo"
        val binding = LocalDelivery.current?.binding.orEmpty()
        AlertDialog(onDismissRequest = { inbox.requestedAction = null }, title = { Text("$label this command?") },
            text = { Text(row?.data?.field("title") ?: "This notification changed.") },
            confirmButton = { TextButton({
                inbox.requestedAction = null
                if (row != null && tap.binding == binding && row.version == tap.version && tap.action in row.actions)
                    inbox.act(tap.action, listOf(row), null)
                else inbox.error = "This notification changed. Review the latest details."
            }) { Text(label) } },
            dismissButton = { TextButton({ inbox.requestedAction = null }) { Text("Cancel") } })
    }
    val recent = inbox.items.filter { it.complete }
    BackHandler { inbox.entry = null }
    MaterialTheme(colorScheme = MaterialTheme.colorScheme.copy(
        primary = colors.planned, secondaryContainer = colors.accentTint, onSecondaryContainer = colors.planned,
    )) {
        Column(modifier.background(colors.bg).statusBarsPadding().imePadding()) {
            Row(Modifier.fillMaxWidth().padding(vertical = 8.dp, horizontal = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                IconButton({ inbox.entry = null }) { Icon(Icons.AutoMirrored.Outlined.KeyboardArrowLeft, "Back") }
                Text("Notifications", Modifier.weight(1f).semantics { heading() }, color = colors.on, style = type.screenTitle)
                TextButton({ inbox.act("read", unread, null) }, enabled = !inbox.offline && unread.isNotEmpty()) { Text("Read all") }
                IconButton(onSettings) { Icon(Icons.Outlined.Settings, "Notification settings", tint = colors.planned) }
            }
            if (inbox.offline || inbox.error != null) {
                Text(inbox.error ?: "Unable to refresh notifications. Check your connection.", Modifier.padding(horizontal = 16.dp))
                TextButton({ inbox.act("refresh", emptyList(), null) }) { Text(if (inbox.error == null) "Retry" else "View current state") }
            }
            if (inbox.items.isEmpty() && !inbox.offline && inbox.local?.pending != true) Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                Text(if (inbox.revision < 0) "Loading notifications…" else "No notifications yet", color = colors.onVariant)
            }
            LazyColumn(state = list, contentPadding = PaddingValues(horizontal = 16.dp, vertical = 8.dp)) {
                inbox.local?.let { queue -> item(key = "local") { LocalCommandRows(queue) } }
                inbox.items.groupBy { it.group }.forEach { (title, group) ->
                    item(key = title) {
                        val count = if (group.first().complete) "" else "  " + group.size
                        Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(title + count, Modifier.padding(vertical = 10.dp).semantics { heading() },
                            color = colors.on, style = type.bodySmall, fontWeight = FontWeight.SemiBold)
                        if ("cancel_all" in group.first().actions) {
                            var confirm by remember(group) { mutableStateOf<String?>(null) }
                            val retry = confirm == "retry_all"
                            if (confirm != null) AlertDialog(onDismissRequest = { confirm = null },
                                title = { Text(if (retry) "Retry all commands?" else "Cancel all commands?") },
                                text = { Text(if (retry) "This may use your AI allowance." else "Previously saved changes will stay.") },
                                confirmButton = { TextButton({ inbox.act(confirm!!, group, null); confirm = null }) { Text("Continue") } },
                                dismissButton = { TextButton({ confirm = null }) { Text("Back") } })
                            if ("retry_all" in group.first().actions) TextButton({ confirm = "retry_all" }) { Text("Retry all") }
                            TextButton({ confirm = "cancel_all" }) { Text("Cancel all") }
                        }
                        if (group.first().section == "running" && running.size > 1) TextButton({ stop = running }) { Text("Stop all") }
                        }
                    }
                    itemsIndexed(group, key = { _, row -> row.id }) { index, row ->
                        val visible by remember(row.id) { derivedStateOf { list.layoutInfo.visible(row.id) } }
                        LaunchedEffect(visible, active, row.unread, row.version, inbox.offline) {
                            if (active && visible && row.unread && !inbox.offline) {
                                delay(1000)
                                inbox.read(row.run)
                            }
                        }
                        val top = if (index == 0) 16.dp else 0.dp
                        val bottom = if (index == group.lastIndex) 16.dp else 0.dp
                        Column(Modifier.clip(RoundedCornerShape(top, top, bottom, bottom)).background(colors.card)) {
                            if (index != 0) HorizontalDivider(color = colors.hairline)
                            if (row.complete) {
                                val swipe = rememberSwipeToDismissBoxState()
                                LaunchedEffect(swipe.currentValue) {
                                    if (swipe.currentValue == SwipeToDismissBoxValue.EndToStart) {
                                        inbox.act("dismiss", listOf(row), null)
                                        swipe.reset()
                                    }
                                }
                                SwipeToDismissBox(swipe, enableDismissFromStartToEnd = false,
                                    enableDismissFromEndToStart = !inbox.offline && !inbox.busy,
                                    backgroundContent = {
                                        Box(Modifier.fillMaxSize().padding(16.dp), contentAlignment = Alignment.CenterEnd) { Text("Dismiss") }
                                    }) { NoticeContent(row, inbox, onVisit, onSettings) }
                            } else NoticeContent(row, inbox, onVisit, onSettings)
                        }
                    }
                }
                if (recent.isNotEmpty()) item {
                    TextButton({ inbox.act("clear", recent, null) }, enabled = !inbox.offline && !inbox.busy) { Text("Clear completed") }
                }
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun NoticeContent(row: PlannerNotice, inbox: NotificationInbox, visit: (PlannerNotice, JsonObject?) -> Unit, onSettings: () -> Unit) {
    val colors = TimeboxTheme.colors
    val type = TimeboxTheme.type
    val enabled = !inbox.offline && !inbox.busy
    val expanded = inbox.expanded[row.id] == true
    val question = row.question
    val thread = row.data.field("conversation_id")
    val detail = row.data.field(if (question == null) "detail" else "title").orEmpty()
    val single = row.targets.singleOrNull()
    val recovery = row.data["recovery"] as? JsonObject
    val guidance = recovery?.field("label")
    val failure = row.data.field("status") == "failed"
    var resolving by remember(row.run) { mutableStateOf(false) }
    fun toggle() { inbox.read(row.run); inbox.expanded[row.id] = !expanded }
    fun open(target: JsonObject?) {
        if (row.data.field("source") == "reminder") inbox.pendingVisit = row
        else { inbox.read(row.run); visit(row, target) }
    }
    fun act(action: String, text: String? = null) = inbox.act(action, listOf(row), text)
    var edit by remember(row.run, row.version) { mutableStateOf<String?>(null) }
    var cancelGroup by remember(row.run, row.version) { mutableStateOf(false) }
    if (cancelGroup) AlertDialog(onDismissRequest = { cancelGroup = false },
        title = { Text("Cancel all requests waiting for this one?") },
        confirmButton = { TextButton({ act("cancel_group"); cancelGroup = false }) { Text("Cancel all") } },
        dismissButton = { TextButton({ cancelGroup = false }) { Text("Keep") } })
    if (edit != null) AlertDialog(onDismissRequest = { edit = null }, title = { Text("Edit request") },
        text = { OutlinedTextField(edit.orEmpty(), { edit = it.take(4000) }) },
        confirmButton = { TextButton({
            act(if ("edit" in row.actions) "edit" else "revise", edit?.trim()); edit = null
        }, enabled = !edit.isNullOrBlank()) { Text(if ("edit" in row.actions) "Save" else "Retry") } },
        dismissButton = { TextButton({ edit = null }) { Text("Cancel") } })
    Row(Modifier.fillMaxWidth().background(colors.card).padding(start = 14.dp, end = 12.dp, top = 12.dp, bottom = 4.dp),
        horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        Icon(when (row.section) {
            "attention" -> Icons.Outlined.AutoAwesome
            "running" -> Icons.Outlined.Schedule
            else -> Icons.Outlined.CheckCircle
        }, null, Modifier.size(21.dp), tint = colors.planned)
        Column(Modifier.weight(1f)) {
            Column(Modifier.clickable {
                if (single != null) open(single)
                else if (row.targets.isNotEmpty() || failure || thread == null) toggle()
                else open(null)
            }) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(question?.field("prompt") ?: row.data.field("title").orEmpty(), Modifier.weight(1f),
                        style = type.body, fontWeight = FontWeight.SemiBold, color = colors.on)
                    if (row.unread) Box(Modifier.padding(horizontal = 4.dp).size(7.dp).background(colors.planned, RoundedCornerShape(50))
                        .semantics { contentDescription = "Unread" })
                    Text(row.data.field("time").orEmpty(), style = type.bodySmall, color = colors.onVariant)
                }
                Text(detail, style = type.bodySmall, color = colors.onVariant, maxLines = if (expanded || "dismiss_group" in row.actions) Int.MAX_VALUE else 3)
            }
            val undoOptions = (row.data["undo_options"] as? JsonArray).orEmpty()
            if (undoOptions.isNotEmpty()) {
                var selected by remember(row.version) { mutableStateOf(setOf<String>()) }
                undoOptions.forEach { item ->
                    val key = item.jsonObject.getValue("key").jsonPrimitive.content
                    val safe = item.jsonObject.field("safe") == "true"
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Checkbox(key in selected, { selected = if (it) selected + key else selected - key }, enabled = safe && enabled)
                        Text(item.jsonObject.field("label").orEmpty() + if (safe) "" else " · Changed", style = type.bodySmall)
                    }
                }
                if ("undo_selected" in row.actions) TextButton({ act("undo_selected", selected.joinToString(",")) },
                    enabled = enabled && selected.isNotEmpty()) { Text("Undo selected") }
            }
            if (question != null && inbox.drafts.containsKey(row.run)) {
                val draft = inbox.drafts[row.run].orEmpty()
                Row(verticalAlignment = Alignment.CenterVertically) {
                    OutlinedTextField(draft, { inbox.drafts[row.run] = it }, Modifier.weight(1f), placeholder = { Text("Your reply") })
                    TextButton({ act("reply", draft.trim()) }, enabled = enabled && draft.isNotBlank()) { Text("Send") }
                }
            }
            FlowRow(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                val options = question?.get("options")?.jsonArray.orEmpty()
                val rank = question?.field("kind") == "rank"
                val multiple = rank || question?.field("kind") == "multiple"
                val choices = inbox.selections[row.run].orEmpty()
                if (rank) Text("Choose in priority order. Select again to remove.", style = type.bodySmall)
                options.forEach {
                    val text = it.jsonPrimitive.content
                    val prefix = if (text !in choices) "" else if (rank) (choices.indexOf(text) + 1).toString() + ". " else "✓ "
                    FilledTonalButton({
                        if (multiple) {
                            inbox.read(row.run)
                            inbox.selections[row.run] = if (text in choices) choices - text else choices + text
                        } else act("reply", text)
                    }, enabled = enabled, contentPadding = PaddingValues(horizontal = 12.dp)) { Text(prefix + text) }
                }
                if (multiple) TextButton({ act("reply", choices.joinToString(if (rank) " > " else ", ")) },
                    enabled = enabled && choices.isNotEmpty() && (!rank || choices.size == options.size)) { Text("Send selection") }
                if (question != null && !inbox.drafts.containsKey(row.run)) TextButton({
                    inbox.read(row.run); inbox.drafts[row.run] = ""
                }) { Text("Reply") }
                if (single != null) TextButton({ open(single) }) { Text("View") }
                if (row.remaining.isNotEmpty()) TextButton({ resolving = !resolving }) {
                    Text("Resolve remaining (${row.remaining.size})")
                }
                if (row.targets.size > 1 || row.remaining.isNotEmpty() || failure || detail.length > 120) TextButton(::toggle) { Text(if (expanded) "Less" else "Details") }
                if (guidance == "Reconnect") TextButton(onSettings) { Text("Reconnect") }
                if ("use_provider" in row.actions) {
                    val provider = recovery?.field("provider")
                    var confirm by remember(row.version) { mutableStateOf(false) }
                    if (confirm) AlertDialog(onDismissRequest = { confirm = false },
                        title = { Text("Retry using $provider?") }, text = { Text("This may use your AI allowance.") },
                        confirmButton = { TextButton({ act("use_provider", provider); confirm = false }) { Text("Retry") } },
                        dismissButton = { TextButton({ confirm = false }) { Text("Cancel") } })
                    TextButton({ confirm = true }) { Text("Use $provider") }
                }
                row.actions.filterNot { it == "dismiss" }.forEach { action ->
                    val label = when (action) {
                        "retry" -> if (row.data.field("status") == "expired") "Try again" else guidance ?: "Retry"
                        "check_status" -> "Check status"
                        "resolve" -> "Acknowledge"
                        "edit", "revise" -> guidance?.takeIf { it.startsWith("Review") } ?: "Edit"
                        "cancel_group" -> "Cancel all"
                        "apply_group" -> "Apply all"
                        "dismiss_group" -> "Dismiss"
                        "undo" -> if (row.targets.size > 1) "Undo all" else "Undo"
                        "cancel", "stop" -> action.replaceFirstChar { it.uppercase() }
                        else -> null
                    }
                    if (label != null) TextButton({
                        when (action) {
                            "edit", "revise" -> edit = row.data.field("title").orEmpty()
                            "cancel_group" -> cancelGroup = true
                            else -> act(action)
                        }
                    }, enabled = enabled) { Text(label) }
                }
                if (thread != null) TextButton({ open(null) }) { Text(if ("review" in row.actions) "Review" else "Open conversation") }
                if ("dismiss" in row.actions) TextButton({ act("dismiss") }, enabled = enabled) { Text("Dismiss", color = colors.onVariant) }
            }
            if (resolving) row.remaining.forEach { task ->
                TextButton({ open(task) }) { Text(task.field("name") ?: "View task") }
            }
            if (expanded) row.targets.forEach { target ->
                TextButton({ open(target) }) { Text(target.field("name") ?: "View") }
            }
        }
    }
}
