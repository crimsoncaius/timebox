package com.timebox.android.ui.assistant

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.rememberScrollState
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
import java.time.LocalDate
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

internal enum class HistoryStatus(val label: String, val wireName: String?) {
    Any("Any status", null),
    Pending("Needs review", "needs_review"),
    Reviewed("Reviewed", "reviewed"),
    Failed("Failed", "failed");

    // Servers predating the status query return unfiltered pages.
    fun matches(entry: ChangeHistoryEntry): Boolean = when (this) {
        Any -> true
        Pending -> entry.needsReview
        Reviewed -> !entry.needsReview && (entry.reviewId != null || entry.source == ChangeSource.Mcp)
        Failed -> entry.attemptStatus == "failed"
    }
}

internal data class HistoryFilter(
    val source: ChangeSource? = null,
    val oldestFirst: Boolean = false,
    val status: HistoryStatus = HistoryStatus.Any,
)

internal class ChangeHistoryFeed {
    var filter by mutableStateOf(HistoryFilter())
        private set
    var page by mutableStateOf<ChangeHistoryPage?>(null)
        private set
    // Preserve the inbox badge while the activity feed is filtered.
    var unfilteredPage by mutableStateOf<ChangeHistoryPage?>(null)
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
                val result = repository.changeHistory(before, taskId, pendingOnly, selected.source, selected.oldestFirst, selected.status.wireName)
                if (selected != filter) return
                result.fold(
                    onSuccess = { loaded ->
                        val matches = loaded.items.filter(selected.status::matches)
                        page = loaded.copy(items = if (more) (page?.items.orEmpty() + matches).distinctBy { it.id } else matches)
                        if (!pendingOnly && selected.source == null && selected.status == HistoryStatus.Any) {
                            unfilteredPage = page
                        }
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
            val items = if (pendingOnly || filter.status == HistoryStatus.Pending) current.items.filterNot { it.id == id } else current.items.map {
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
    onAcknowledge: (List<Long>) -> Unit,
    onReviewCommands: () -> Unit,
    onMore: () -> Unit,
) {
    val entries = feed.page?.items.orEmpty()
    val today = LocalDate.now(zone)
    var previous: LocalDate? = null
    for ((entry, blocks) in historyGroups(entries, zone)) {
        val timestamp = Instant.parse(entry.occurredAt).atZone(zone)
        val day = timestamp.toLocalDate()
        if (day != previous) item(key = "day-${entry.id}") {
            Row(Modifier.fillMaxWidth().padding(top = 18.dp, bottom = 4.dp), horizontalArrangement = Arrangement.SpaceBetween) {
                val label = when (day) {
                    today -> "Today"
                    today.minusDays(1) -> "Yesterday"
                    else -> day.format(DateTimeFormatter.ofPattern("EEEE"))
                }
                Text(label, style = TimeboxTheme.type.label, fontWeight = FontWeight.SemiBold)
                Text(day.historyDate(today), style = TimeboxTheme.type.bodySmall, color = TimeboxTheme.colors.onVariant)
            }
        }
        previous = day
        item(key = "change-${entry.id}") {
            if (blocks.isNotEmpty()) {
                BlockGroup(blocks, entry, zone, pendingOnly, actionsEnabled, onAcknowledge)
            } else {
                val type = TimeboxTheme.type
                val colors = TimeboxTheme.colors
                val hasReceipt = entry.reviewId != null && canOpenReceipt
                val reviewAttempt = entry.attemptStatus != null && entry.needsReview && canOpenReceipt
                val expandable = entry.details.isNotEmpty() || entry.canAcknowledge || hasReceipt || reviewAttempt
                var expanded by rememberSaveable(entry.id, pendingOnly) { mutableStateOf(pendingOnly) }
                LedgerRow(entry, zone, expanded && expandable, if (expandable) ({ expanded = !expanded }) else null)
                if (expanded && expandable) {
                    Column(Modifier.fillMaxWidth().padding(start = 26.dp, bottom = 12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        entry.details.forEach { Text(it, style = type.body, color = colors.onVariant) }
                        if (hasReceipt) {
                            TextButton(enabled = actionsEnabled, onClick = { onOpenReceipt(entry) }) { Text("Open recording review") }
                        }
                        if (reviewAttempt) TextButton(onClick = onReviewCommands) { Text("Review commands") }
                        if (entry.canAcknowledge) {
                            FilledTonalButton(enabled = actionsEnabled, onClick = { onAcknowledge(listOf(entry.id)) }) { Text("Mark reviewed") }
                        }
                    }
                }
            }
            HorizontalDivider(color = TimeboxTheme.colors.hairline)
        }
    }
    if (feed.page?.nextBefore != null) item {
        TextButton(enabled = !feed.loading, onClick = onMore) { Text(if (feed.filter.oldestFirst) "Later changes" else "Earlier changes") }
    }
}

@Composable
internal fun LedgerTools(feed: ChangeHistoryFeed) {
    val filter = feed.filter
    val colors = TimeboxTheme.colors
    Column(Modifier.fillMaxWidth()) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Row(Modifier.weight(1f).horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                LedgerMenu(filter.source, listOf(null) + ChangeSource.entries, { it?.label ?: "All sources" }) {
                    feed.select(filter.copy(source = it))
                }
                LedgerMenu(filter.status, HistoryStatus.entries, { it.label }) {
                    feed.select(filter.copy(status = it))
                }
            }
            IconButton(onClick = { feed.select(filter.copy(oldestFirst = !filter.oldestFirst)) }) {
                Icon(
                    if (filter.oldestFirst) Icons.Outlined.ArrowUpward else Icons.Outlined.ArrowDownward,
                    if (filter.oldestFirst) "Oldest first. Show newest first" else "Newest first. Show oldest first",
                    tint = if (filter.oldestFirst) colors.accent else colors.onVariant,
                )
            }
        }
        HorizontalDivider(Modifier.padding(top = 8.dp), color = colors.hairline)
    }
}

@Composable
private fun <Option> LedgerMenu(value: Option, choices: List<Option>, label: (Option) -> String, onSelect: (Option) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Box {
        OutlinedButton(onClick = { open = true }, shape = MaterialTheme.shapes.small, contentPadding = PaddingValues(horizontal = 8.dp)) {
            Text(label(value), style = TimeboxTheme.type.label, maxLines = 1)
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
@OptIn(ExperimentalLayoutApi::class)
private fun LedgerRow(entry: ChangeHistoryEntry, zone: ZoneId, expanded: Boolean, onToggle: (() -> Unit)?, count: Int = 0) {
    val type = TimeboxTheme.type
    val colors = TimeboxTheme.colors
    val timestamp = remember(entry.occurredAt, zone) { Instant.parse(entry.occurredAt).atZone(zone) }
    val toggle = if (onToggle == null) Modifier else Modifier
        .semantics { stateDescription = if (expanded) "Expanded" else "Collapsed" }
        .clickable(role = Role.Button, onClick = onToggle)
    Row(Modifier.fillMaxWidth().then(toggle).padding(vertical = 12.dp),
        horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        val icon = when (entry.source) {
            ChangeSource.Manual -> Icons.Outlined.Person
            ChangeSource.Assistant -> Icons.Outlined.AutoAwesome
            ChangeSource.QuickTracking -> Icons.Outlined.Bolt
            ChangeSource.Mcp -> Icons.Outlined.SmartToy
            ChangeSource.System -> Icons.Outlined.Settings
        }
        Icon(icon, null, Modifier.size(16.dp), tint = colors.onVariant)
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
            Text(entry.summary, style = type.body, color = if (entry.attemptStatus == "failed") colors.error else colors.on)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(5.dp)) {
                Text(entry.source.label, style = type.bodySmall, color = colors.onVariant)
                if (entry.details.size > 1) Text("· ${entry.details.size} changes", style = type.bodySmall, color = colors.onVariant)
                val status = when {
                    entry.attemptStatus == "failed" -> "Failed" to colors.error
                    entry.attemptStatus == "uncertain" -> "Uncertain" to colors.accent
                    count > 0 -> "$count pending" to colors.accent
                    entry.needsReview -> "Needs review" to colors.accent
                    entry.reviewId != null || entry.source == ChangeSource.Mcp -> "Reviewed" to colors.done
                    else -> null
                }
                if (status != null) Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(5.dp)) {
                    Box(Modifier.size(6.dp).background(status.second, CircleShape))
                    Text(status.first, style = type.bodySmall, fontWeight = FontWeight.SemiBold, color = status.second)
                } else if (entry.source == ChangeSource.Assistant) Text("Confirmed", style = type.bodySmall, color = colors.onVariant)
            }
        }
        Text(timestamp.format(DateTimeFormatter.ofPattern("HH:mm")), style = type.bodySmall, color = colors.onVariant)
    }
}

private val ChangeSource.label: String get() = when (this) {
    ChangeSource.Manual -> "You"
    ChangeSource.Assistant -> "Assistant"
    ChangeSource.QuickTracking -> "Quick Tracking"
    ChangeSource.Mcp -> "External agent"
    ChangeSource.System -> "System"
}

private fun LocalDate.historyDate(today: LocalDate): String =
    format(DateTimeFormatter.ofPattern(if (year == today.year) "MMM d" else "MMM d, yyyy"))

@Composable
private fun BlockGroup(
    blocks: List<HistoryBlock>,
    entry: ChangeHistoryEntry,
    zone: ZoneId,
    pendingOnly: Boolean,
    enabled: Boolean,
    acknowledge: (List<Long>) -> Unit,
) {
    val colors = TimeboxTheme.colors
    val type = TimeboxTheme.type
    val pending = blocks.filter { it.entry.canAcknowledge }.map { it.entry.id }
    val title = if (blocks.size == 1) entry.summary else "Added ${blocks.size} planned blocks"
    var expanded by rememberSaveable(entry.id, pendingOnly) { mutableStateOf(false) }
    var selected by rememberSaveable(entry.id) { mutableStateOf<Long?>(null) }
    var showDetails by rememberSaveable(entry.id) { mutableStateOf(false) }
    val today = LocalDate.now(zone)
    LedgerRow(
        entry.copy(summary = title), zone, expanded,
        onToggle = if (pendingOnly) null else ({ expanded = !expanded }),
        count = pending.size,
    )
    if (!pendingOnly && !expanded) return
    for ((index, block) in blocks.withIndex()) {
        if (block.day != blocks.getOrNull(index - 1)?.day) {
            Text("${block.day.format(DateTimeFormatter.ofPattern("EEE"))}, ${block.day.historyDate(today)}",
                Modifier.padding(top = if (index == 0) 2.dp else 12.dp), color = colors.onVariant, style = type.bodySmall)
        }
        val id = block.entry.id
        val open = selected == id
        Row(Modifier.fillMaxWidth().clickable(role = Role.Button) { selected = if (open) null else id }
            .heightIn(min = 52.dp).padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Text(block.time, style = type.bodySmall.copy(fontFeatureSettings = "tnum"), color = colors.onVariant)
            Text(block.name, Modifier.weight(1f), style = type.body)
            if (!block.entry.needsReview) Icon(Icons.Outlined.Check, "Reviewed", Modifier.size(16.dp), tint = colors.done)
            Icon(if (open) Icons.Outlined.ExpandLess else Icons.Outlined.ChevronRight, null, Modifier.size(16.dp), tint = colors.onVariant)
        }
        if (open || showDetails) {
            Text(block.details.ifBlank { block.entry.details.single() }, Modifier.padding(bottom = 8.dp), style = type.bodySmall, color = colors.onVariant)
            if (open && block.entry.canAcknowledge && pending.size > 1) {
                TextButton(enabled = enabled, onClick = { acknowledge(listOf(id)) }) { Text("Mark reviewed") }
            }
        }
        HorizontalDivider(color = colors.hairline)
    }
    Row(Modifier.fillMaxWidth().padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        TextButton(
            onClick = { showDetails = !showDetails; selected = null },
            modifier = Modifier.weight(1f),
            contentPadding = PaddingValues(0.dp),
        ) {
            Text(if (showDetails) "Hide details" else "View details", Modifier.fillMaxWidth(), color = colors.onVariant)
        }
        if (pending.isNotEmpty()) {
            Button(enabled = enabled, onClick = { acknowledge(pending) }, colors = ButtonDefaults.buttonColors(
                containerColor = colors.on, contentColor = colors.bg
            )) { Text(if (pending.size == 1) "Mark reviewed" else "Mark all ${pending.size} reviewed") }
        }
    }
}
