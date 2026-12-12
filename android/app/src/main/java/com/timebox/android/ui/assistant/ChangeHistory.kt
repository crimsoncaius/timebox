package com.timebox.android.ui.assistant

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.*
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.timebox.android.data.TimeboxRepository
import com.timebox.android.data.remote.ChangeHistoryEntry
import com.timebox.android.data.remote.ChangeHistoryPage
import com.timebox.android.data.remote.ChangeSource
import com.timebox.android.ui.theme.TimeboxTheme
import java.time.Instant
import java.time.Year
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

internal data class HistoryFilter(val source: ChangeSource? = null, val oldestFirst: Boolean = false)

internal class ChangeHistoryFeed {
    var filter by mutableStateOf(HistoryFilter())
        private set
    var page by mutableStateOf<ChangeHistoryPage?>(null)
        private set
    var loading by mutableStateOf(false)
        private set
    var error by mutableStateOf<String?>(null)
        private set
    private val requests = Mutex()

    fun select(next: HistoryFilter) {
        if (filter == next) return
        filter = next
        page = null
        error = null
    }

    suspend fun load(repository: TimeboxRepository, taskId: Int?, pendingOnly: Boolean, more: Boolean = false) {
        val selected = filter
        requests.withLock {
            if (selected != filter) return
            val before = if (more) page?.nextBefore ?: return else null
            loading = true
            try {
                val result = repository.changeHistory(before, taskId, pendingOnly, selected.source, selected.oldestFirst)
                if (selected != filter) return
                result.fold(
                    onSuccess = { loaded ->
                        page = if (more) loaded.copy(items = (page?.items.orEmpty() + loaded.items).distinctBy { it.id }) else loaded
                        error = null
                    },
                    onFailure = { error = it.message ?: "Could not load Change History." },
                )
            } finally {
                loading = false
            }
        }
    }

    suspend fun markReviewed(id: Long, pendingOnly: Boolean) = requests.withLock {
        page = page?.let { current ->
            val items = if (pendingOnly) current.items.filterNot { it.id == id } else current.items.map {
                if (it.id == id) it.copy(needsReview = false) else it
            }
            current.copy(items = items)
        }
    }
}

internal fun LazyListScope.changeHistoryEntries(
    feed: ChangeHistoryFeed,
    zone: ZoneId,
    pendingOnly: Boolean,
    actionsEnabled: Boolean,
    canOpenReceipt: Boolean,
    onOpenReceipt: (ChangeHistoryEntry) -> Unit,
    onAcknowledge: (Long) -> Unit,
    onReviewCommands: () -> Unit,
    onMore: () -> Unit,
) {
    val entries = feed.page?.items.orEmpty()
    if (!pendingOnly) item(key = "history-tools") { LedgerTools(feed, zone) }
    if (pendingOnly && entries.isNotEmpty()) item {
        Text("External agent changes", Modifier.padding(top = 12.dp), style = TimeboxTheme.type.label)
    }
    items(entries, key = { "change-${it.id}" }) { entry ->
        val type = TimeboxTheme.type
        val colors = TimeboxTheme.colors
        val hasReceipt = entry.reviewId != null && canOpenReceipt
        val reviewAttempt = entry.attemptStatus != null && entry.needsReview && canOpenReceipt
        val expandable = entry.details.isNotEmpty() || entry.canAcknowledge || hasReceipt || reviewAttempt
        var expanded by rememberSaveable(entry.id, pendingOnly) { mutableStateOf(pendingOnly) }
        LedgerRow(entry, zone, expanded && expandable, if (expandable) ({ expanded = !expanded }) else null)
        if (expanded && expandable) {
            Column(Modifier.fillMaxWidth().background(colors.lowest).padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                entry.details.forEach { Text(it, style = type.body) }
                if (hasReceipt) {
                    TextButton(enabled = actionsEnabled, onClick = { onOpenReceipt(entry) }) { Text("Open recording review") }
                }
                if (reviewAttempt) TextButton(onClick = onReviewCommands) { Text("Review commands") }
                if (entry.canAcknowledge) {
                    FilledTonalButton(enabled = actionsEnabled, onClick = { onAcknowledge(entry.id) }) { Text("Mark reviewed") }
                }
            }
        }
        HorizontalDivider(color = TimeboxTheme.colors.hairline)
    }
    if (feed.page?.nextBefore != null) item {
        TextButton(enabled = !feed.loading, onClick = onMore) { Text(if (feed.filter.oldestFirst) "Later changes" else "Earlier changes") }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun LedgerTools(feed: ChangeHistoryFeed, zone: ZoneId) {
    val filter = feed.filter
    val type = TimeboxTheme.type
    val muted = TimeboxTheme.colors.onVariant
    Text("Times in ${zone.id}", style = type.bodySmall, color = muted)
    FlowRow(Modifier.fillMaxWidth().padding(vertical = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        LedgerMenu(filter.source, listOf(null) + ChangeSource.entries, { it?.label ?: "All sources" }) {
            feed.select(filter.copy(source = it))
        }
        LedgerMenu(filter.oldestFirst, listOf(false, true), { if (it) "Oldest first" else "Newest first" }) {
            feed.select(filter.copy(oldestFirst = it))
        }
        feed.page?.let { page ->
            val count = page.items.size
            val label = when {
                page.nextBefore != null -> "$count+ entries"
                count == 1 -> "1 entry"
                else -> "$count entries"
            }
            Text(label, Modifier.align(Alignment.CenterVertically), style = type.bodySmall, color = muted)
        }
    }
}

@Composable
private fun <Option> LedgerMenu(value: Option, choices: List<Option>, label: (Option) -> String, onSelect: (Option) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Box {
        OutlinedButton(onClick = { open = true }, shape = MaterialTheme.shapes.small, contentPadding = PaddingValues(horizontal = 10.dp)) {
            Text(label(value), style = TimeboxTheme.type.label)
            Icon(Icons.Outlined.ExpandMore, null, Modifier.size(18.dp))
        }
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            choices.forEach { choice ->
                DropdownMenuItem(text = { Text(label(choice)) }, onClick = { open = false; onSelect(choice) },
                    trailingIcon = { if (choice == value) Icon(Icons.Outlined.Check, "Selected") })
            }
        }
    }
}

@Composable
private fun LedgerRow(entry: ChangeHistoryEntry, zone: ZoneId, expanded: Boolean, onToggle: (() -> Unit)?) {
    val type = TimeboxTheme.type
    val colors = TimeboxTheme.colors
    val timestamp = remember(entry.occurredAt, zone) { Instant.parse(entry.occurredAt).atZone(zone) }
    val date = if (timestamp.year == Year.now(zone).value) "MMM d" else "MMM d\nyyyy"
    val toggle = if (onToggle == null) Modifier else Modifier
        .semantics { stateDescription = if (expanded) "Expanded" else "Collapsed" }
        .clickable(role = Role.Button, onClick = onToggle)
    val background = if (expanded) Modifier.background(colors.accentTint) else Modifier
    Row(Modifier.fillMaxWidth().then(background).then(toggle).padding(vertical = 12.dp, horizontal = 4.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(timestamp.format(DateTimeFormatter.ofPattern("$date\nHH:mm")), Modifier.widthIn(min = 52.dp, max = 80.dp),
            style = type.bodySmall, color = colors.onVariant)
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                val icon = when (entry.source) {
                    ChangeSource.Manual -> Icons.Outlined.Person
                    ChangeSource.Assistant -> Icons.Outlined.AutoAwesome
                    ChangeSource.QuickTracking -> Icons.Outlined.Bolt
                    ChangeSource.Mcp -> Icons.Outlined.SmartToy
                    ChangeSource.System -> Icons.Outlined.Settings
                }
                Icon(icon, null, Modifier.size(16.dp), tint = colors.onVariant)
                Text(entry.source.label, style = type.bodySmall, color = colors.onVariant)
            }
            Text(entry.summary, style = type.body, fontWeight = FontWeight.SemiBold)
            if (entry.details.size > 1) Text("${entry.details.size} changes", style = type.bodySmall, color = colors.onVariant)
            val status = when {
                entry.attemptStatus == "failed" -> "Failed" to colors.error
                entry.attemptStatus == "uncertain" -> "Uncertain" to colors.accent
                entry.needsReview -> "Needs review" to colors.accent
                entry.reviewId != null || entry.source == ChangeSource.Mcp -> "Reviewed" to colors.done
                else -> null
            }
            if (status != null) Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(5.dp)) {
                Box(Modifier.size(6.dp).background(status.second, CircleShape))
                Text(status.first, style = type.bodySmall, fontWeight = FontWeight.SemiBold, color = status.second)
            } else if (entry.source == ChangeSource.Assistant) Text("Confirmed", style = type.bodySmall, color = colors.onVariant)
        }
        if (onToggle != null) Icon(if (expanded) Icons.Outlined.ExpandLess else Icons.Outlined.ExpandMore, null,
            Modifier.align(Alignment.CenterVertically).size(18.dp), tint = colors.onVariant)
    }
}

private val ChangeSource.label: String get() = when (this) {
    ChangeSource.Manual -> "You"
    ChangeSource.Assistant -> "Assistant"
    ChangeSource.QuickTracking -> "Quick Tracking"
    ChangeSource.Mcp -> "External agent"
    ChangeSource.System -> "System"
}
