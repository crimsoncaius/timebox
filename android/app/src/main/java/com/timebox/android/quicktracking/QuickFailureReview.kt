package com.timebox.android.quicktracking

import com.timebox.android.ui.components.TimeboxDialog
import com.timebox.android.ui.components.DialogTone
import com.timebox.android.ui.components.SheetPrimary
import com.timebox.android.ui.theme.TimeboxShapes
import androidx.compose.ui.draw.clip
import androidx.compose.foundation.background
import android.content.Intent
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import com.timebox.android.TimeboxApplication
import com.timebox.android.data.DEFAULT_QUICK_RETRY_WINDOW_SECONDS
import com.timebox.android.data.QuickInterpretation
import com.timebox.android.ui.assistant.AssistantController
import com.timebox.android.ui.assistant.clockLabel
import com.timebox.android.ui.theme.TimeboxTheme
import kotlinx.coroutines.launch
import kotlinx.serialization.json.*
import java.time.*
import java.time.format.DateTimeFormatter

@Composable
fun QuickFailureReview(controller: AssistantController, history: Boolean, onOpenDay: (LocalDate) -> Unit, onPendingCount: (Int, Boolean) -> Unit = { _, _ -> }) {
    val context = LocalContext.current
    val app = context.applicationContext as TimeboxApplication
    val recovery = com.timebox.android.ui.LocalAccountPlanner.current?.quickTracking ?: app.quickTracking
    val repository = com.timebox.android.ui.plannerActivityRepository()
    val local by recovery.failures.collectAsState()
    val endpoint by recovery.endpoint.collectAsState()
    val capture by recovery.state.collectAsState()
    val preview by recovery.preview.collectAsState()
    val activity by repository.state.collectAsState()
    val scope = rememberCoroutineScope()
    var loaded by remember(endpoint, history) { mutableStateOf(false) }
    var remote by remember(endpoint, history) { mutableStateOf<List<JsonObject>>(emptyList()) }
    var error by remember(endpoint, history) { mutableStateOf<String?>(null) }
    var next by remember(endpoint, history) { mutableStateOf<String?>(null) }
    var retryWindow by remember(endpoint) { mutableLongStateOf(DEFAULT_QUICK_RETRY_WINDOW_SECONDS) }
    var refresh by remember { mutableIntStateOf(0) }
    val zone = ZoneId.of(activity.snapshot?.reportingTimezone ?: "UTC")
    fun day(at: String) = runCatching { Instant.parse(at).takeUnless { it == Instant.EPOCH }?.atZone(zone)?.toLocalDate() ?: LocalDate.now(zone) }.getOrDefault(LocalDate.now(zone))
    fun time(at: String) = runCatching { Instant.parse(at).takeUnless { it == Instant.EPOCH }?.atZone(zone)?.format(DateTimeFormatter.ofPattern("d MMM · HH:mm")) ?: "Original time unavailable" }.getOrDefault(at)
    suspend fun load(more: Boolean = false) {
        try {
            val page = controller.reviewRequest("quick-failures?history=$history" + if (more && next != null) "&before=$next" else "")
            val rows = page.getValue("items").jsonArray.map { it.jsonObject }
            remote = if (more) remote + rows else rows
            next = page["next_before"]?.takeUnless { it is JsonNull }?.jsonPrimitive?.content
            retryWindow = page["retry_window_seconds"]?.jsonPrimitive?.longOrNull ?: DEFAULT_QUICK_RETRY_WINDOW_SECONDS
            error = null
            loaded = true
        } catch (cancelled: kotlinx.coroutines.CancellationException) { throw cancelled }
        catch (_: Exception) { error = "Could not load shared command history. Saved commands on this phone are still available." }
    }
    LaunchedEffect(endpoint, history, refresh) { recovery.refresh(); load() }
    val ownIds = local.filter(recovery::owns).map { it.id }.toSet()
    val sharedIds = remote.map { it.getValue("id").jsonPrimitive.content }.toSet()
    val shown = local.filter { (it.dismissed || it.status in listOf("recorded", "information")) == history }
        .filter { recovery.owns(it) || it.id !in sharedIds }
        .filter { it.history.isNotEmpty() || it.status !in listOf("recorded", "information") || it.stage == "capture" }
        .sortedByDescending { it.occurredAt }
    val shared = remote.filter { it.getValue("id").jsonPrimitive.content !in ownIds }
    if (!history && error == null) SideEffect { onPendingCount(shown.size + shared.size, next != null) }
    Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        if (history && shown.isEmpty() && shared.isEmpty() && error == null && next == null) {
            Text(if (loaded) "No past commands" else "Loading commands…", style = TimeboxTheme.type.bodySmall)
        }
        if (!history && (capture.undoId != null || capture.undoFeedback)) Row {
            Text(capture.message.orEmpty(), Modifier.weight(1f).semantics { liveRegion = LiveRegionMode.Polite })
            if (capture.undoId != null) TextButton(onClick = recovery::undo) { Text("Undo") }
        }
        if (recovery.historyUnavailable) Text("Saved command history could not be read. It has been retained on this phone. Check Day before repeating commands.")
        if (shown.isNotEmpty() || remote.isNotEmpty() || error != null) {
            Text(if (history) "Command history" else "Commands needing attention", style = TimeboxTheme.type.sectionTitle)
            TextButton(onClick = { refresh++ }) { Text("Refresh commands") }
        }
        error?.let { Text(it, style = TimeboxTheme.type.bodySmall) }
        for (record in shown) {
            val owned = recovery.owns(record)
            Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text(record.command?.let { "“$it”" } ?: "No transcript captured", style = TimeboxTheme.type.body)
                Text(time(record.occurredAt), style = TimeboxTheme.type.bodySmall)
                Text(record.reason, style = TimeboxTheme.type.body)
                if (!owned) Text("Retry requires the originating phone and original server.", style = TimeboxTheme.type.bodySmall)
                if (record.status == "uncertain") Text("Waiting to check recording. Reconnect this phone before retrying.", style = TimeboxTheme.type.bodySmall)
                val expired = record.expired(now = repository.now(), timezone = zone.id, windowSeconds = retryWindow)
                if (expired && record.command != null && record.status == "failed") Text("Too old to retry safely. Correct the activity in Day.", style = TimeboxTheme.type.bodySmall)
                if (record.history.isNotEmpty()) {
                    var expanded by remember(record.id) { mutableStateOf(false) }
                    TextButton(onClick = { expanded = !expanded }) { Text(if (expanded) "Hide attempt history" else "Attempt history") }
                    if (expanded) for (event in record.history) Text("${time(event.at)} · ${event.command ?: "No transcript captured"}\n${event.reason}", style = TimeboxTheme.type.bodySmall)
                }
                if (!history && owned && record.status == "failed") {
                    Row {
                        if (record.retryable && !expired) TextButton(enabled = !capture.busy, onClick = { recovery.retry(record.id) }) { Text("Retry command") }
                        if (record.requestIds.none(repository::hasQuickOperation)) TextButton(enabled = !capture.busy, onClick = {
                            try {
                                recovery.speakAgain(record.id)
                                context.startActivity(Intent(context, QuickTrackingActivity::class.java).putExtra("source", "app"))
                            } catch (_: Exception) { error = "Check this command's recording status before speaking again." }
                        }) { Text("Speak again") }
                    }
                }
                Row {
                    TextButton(enabled = record.endpoint == endpoint, onClick = { onOpenDay(day(record.result?.effectiveAt ?: record.occurredAt)) }) { Text(if (record.status == "recorded") "View recorded activity" else "Open Day") }
                    if (!history) TextButton(enabled = !capture.busy, onClick = { recovery.dismiss(record.id) }) { Text("Dismiss") }
                }
            }
            HorizontalDivider()
        }
        for (row in shared) {
            fun field(key: String) = row[key]?.takeUnless { it is JsonNull }?.jsonPrimitive?.content
            val id = field("id")!!
            Text(field("command")?.let { "“$it”" } ?: "No transcript captured", style = TimeboxTheme.type.body)
            Text(field("reason").orEmpty(), style = TimeboxTheme.type.bodySmall)
            if (!history) Text(if (field("command") == null) "Speak again on the originating phone." else "Retry on the originating phone. If it is unavailable, correct the activity in Day.", style = TimeboxTheme.type.bodySmall)
            row["history"]?.jsonArray?.forEach { event -> Text(event.jsonObject["reason"]!!.jsonPrimitive.content, style = TimeboxTheme.type.bodySmall) }
            Row {
                TextButton(onClick = { onOpenDay(day(field("recorded_at") ?: field("occurred_at")!!)) }) { Text("Open Day") }
                if (!history) TextButton(onClick = { scope.launch {
                    try { controller.reviewRequest("quick-failures/$id/dismiss", buildJsonObject {}); load() }
                    catch (_: Exception) { error = "Could not dismiss this command. Try again." }
                } }) { Text("Dismiss") }
            }
            HorizontalDivider()
        }
        if (next != null) TextButton(onClick = { scope.launch { load(true) } }) { Text("Earlier commands") }
    }
    preview?.takeIf { !history && it.retry }?.let { proposed ->
        QuickConfirmationDialog(proposed, capture.busy, recovery::confirmRetry, recovery::cancelPreview)
    }
}

@Composable
internal fun QuickConfirmationDialog(
    proposed: QuickRetryPreview,
    busy: Boolean,
    onConfirm: () -> Unit,
    onCancel: () -> Unit,
    onReviewLater: (() -> Unit)? = null,
) {
    val replaces = proposed.result.effectiveEnd == null
    val colors = TimeboxTheme.colors
    TimeboxDialog(
        title = if (proposed.retry) "Confirm retry" else "Confirm activity change",
        body = proposed.result.question,
        onDismiss = onCancel,
        kicker = "Quick tracking",
        // Replacing recorded activity earns amber; filling an empty interval records something real.
        tone = if (replaces) DialogTone.Warn else DialogTone.Done,
        busy = busy,
        primary = SheetPrimary.Action(if (proposed.retry) "Record activity" else "Confirm", onConfirm),
    ) {
        Column(Modifier.fillMaxWidth().clip(TimeboxShapes.field).background(colors.card).padding(horizontal = 12.dp, vertical = 10.dp)) {
            Text(proposed.title, style = TimeboxTheme.type.body, color = colors.on)
            Text(quickTrackingTime(proposed.result), style = TimeboxTheme.type.bodySmall, color = colors.onVariant)
        }
        Text(if (replaces) "This uses the original command time and may replace recorded activity from that time onward."
            else "This records the original interval if it still has no recorded activity.",
            style = TimeboxTheme.type.bodySmall, color = colors.onVariant)
        if (onReviewLater != null) TextButton(enabled = !busy, onClick = onReviewLater) { Text("Review later") }
    }
}

private val retryDate = DateTimeFormatter.ofPattern("d MMM")

internal fun quickTrackingTime(result: QuickInterpretation): String =
    quickTrackingTime(checkNotNull(result.effectiveAt), result.effectiveEnd, ZoneId.of(result.timezone))

internal fun quickTrackingTime(at: String, until: String?, zone: ZoneId): String {
    val start = Instant.parse(at)
    fun dated(at: Instant) = "${at.atZone(zone).format(retryDate)} · ${clockLabel(at, zone)}"
    val end = until?.let(Instant::parse) ?: return dated(start)
    val endLabel = if (start.atZone(zone).toLocalDate() == end.atZone(zone).toLocalDate())
        clockLabel(end, zone) else dated(end)
    return "${dated(start)}–$endLabel"
}
