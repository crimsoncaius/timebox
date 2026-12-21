package com.timebox.android.ui.assistant

import com.timebox.android.ui.theme.TimeboxShapes
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.selection.selectable
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Tune
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.listSaver
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.semantics.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.timebox.android.data.ActivityRepository
import com.timebox.android.data.Lane
import com.timebox.android.data.TaskType
import com.timebox.android.data.TimeboxRepository
import com.timebox.android.data.assistantIdentity
import com.timebox.android.data.remote.ChangeHistoryEntry
import com.timebox.android.ui.components.*
import com.timebox.android.ui.day.TaskTypePicker
import com.timebox.android.ui.day.ActivityTimeField
import com.timebox.android.ui.day.ActivityTimeValue
import com.timebox.android.ui.theme.TimeboxTheme
import com.timebox.android.ui.plannerActivityRepository
import com.timebox.android.ui.rememberRepository
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.launch
import kotlinx.serialization.json.*
import java.time.*
import java.time.format.DateTimeFormatter
import java.util.UUID

private fun JsonObject.reviewText(key: String) = get(key)?.jsonPrimitive?.contentOrNull
private fun JsonObject.reviewRecord() = get("record")?.takeUnless { it is JsonNull }?.jsonObject
private fun JsonObject.isStop() = getValue("receipt").jsonObject.reviewText("action") == "stop"
private fun JsonObject.canCorrect() = get("correction_available")?.jsonPrimitive?.booleanOrNull
    ?: (reviewRecord() != null && (!isStop() || reviewRecord()?.reviewText("end_at") != null))
private fun JsonObject.eventTime(): String? {
    val receipt = getValue("receipt").jsonObject
    val key = if (isStop()) "end_at" else "start_at"
    return if (canCorrect()) reviewRecord()?.reviewText(key)
        else receipt.reviewText("effective_at") ?: receipt.getValue("record").jsonObject.reviewText(key)
}
internal fun displayReviewTime(value: String?, zone: ZoneId): String = value?.let {
    val time = Instant.parse(it).atZone(zone)
    time.format(DateTimeFormatter.ofPattern(if (time.toLocalDate() == LocalDate.now(zone)) "HH:mm" else "d MMM yyyy · HH:mm"))
} ?: "Time unavailable"

// Destination-scoped data survives navigation, including loaded review pages.
internal class AssistantReviewState : androidx.lifecycle.ViewModel() {
    val pendingReceipts = ReviewTabState()
    val pendingChanges = ChangeHistoryFeed()
    val allChanges = ChangeHistoryFeed()
}

internal class ReviewTabState {
    val page = mutableStateOf<JsonObject?>(null)
    val rows = mutableStateOf<List<JsonObject>>(emptyList())
}

private enum class ReviewSection { NeedsReview, AllChanges }

internal data class ReviewSelection(val row: JsonObject, val zone: ZoneId, val taskTypes: JsonArray) {
    companion object {
        val Saver = listSaver<ReviewSelection?, String>(
            save = { selection -> selection?.let { listOf(it.row.toString(), it.zone.id, it.taskTypes.toString()) }.orEmpty() },
            restore = { ReviewSelection(Json.parseToJsonElement(it[0]).jsonObject, ZoneId.of(it[1]), Json.parseToJsonElement(it[2]).jsonArray) },
        )

        fun fromPage(row: JsonObject, page: JsonObject, fallbackZone: ZoneId) = ReviewSelection(
            row, page.reviewText("timezone")?.let(ZoneId::of) ?: fallbackZone, page["task_types"]?.jsonArray ?: JsonArray(emptyList()),
        )
    }
}

internal suspend fun AssistantController.findReview(entry: ChangeHistoryEntry, zone: ZoneId): ReviewSelection? {
    val id = checkNotNull(entry.reviewId)
    val before = if (id < Long.MAX_VALUE) "&before=${id + 1}" else ""
    for (reviewed in listOf(!entry.needsReview, entry.needsReview)) {
        val page = reviewRequest("reviews?reviewed=$reviewed$before")
        val row = page.getValue("items").jsonArray.map { it.jsonObject }.firstOrNull { it.reviewText("id")?.toLongOrNull() == id }
        if (row != null) return ReviewSelection.fromPage(row, page, zone)
    }
    return null
}

@Composable
internal fun AssistantReviewScreen(
    controller: AssistantController?,
    onOpenDay: (LocalDate) -> Unit,
    modifier: Modifier = Modifier,
    repository: TimeboxRepository = rememberRepository(),
    activityRepository: ActivityRepository = plannerActivityRepository(),
    taskId: Int? = null,
    onQueueOpened: (() -> Unit)? = null,
) {
    val identityFlow = remember(repository) { repository.settings.map { it.assistantIdentity() }.distinctUntilChanged() }
    val identity by identityFlow.collectAsState(initial = null)
    val owner = identity ?: return
    key(owner, taskId) {
        val retained: AssistantReviewState = androidx.lifecycle.viewmodel.compose.viewModel(key = "$repository:$owner:$taskId")
        ReviewContent(controller, onOpenDay, modifier, repository, activityRepository, taskId, retained, onQueueOpened)
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun ReviewContent(
    controller: AssistantController?,
    onOpenDay: (LocalDate) -> Unit,
    modifier: Modifier,
    repository: TimeboxRepository,
    activityRepository: ActivityRepository,
    taskId: Int?,
    retained: AssistantReviewState,
    onQueueOpened: (() -> Unit)?,
) {
    val local by activityRepository.state.collectAsState()
    val scope = rememberCoroutineScope()
    var section by rememberSaveable {
        mutableStateOf(if (onQueueOpened != null) ReviewSection.NeedsReview else ReviewSection.AllChanges)
    }
    LaunchedEffect(onQueueOpened != null) {
        onQueueOpened?.let {
            section = ReviewSection.NeedsReview
            it()
        }
    }
    var commandCount by remember { mutableStateOf<Int?>(null) }
    var moreCommands by remember { mutableStateOf(false) }
    val needsReview = section == ReviewSection.NeedsReview
    val tab = retained.pendingReceipts
    var commandHistory by rememberSaveable { mutableStateOf(false) }
    val feed = if (needsReview) retained.pendingChanges else retained.allChanges
    val pendingScroll = rememberLazyListState()
    val allChangesScroll = rememberLazyListState()
    val listState = if (needsReview) pendingScroll else allChangesScroll
    val showReceipts = controller != null && needsReview
    var page by tab.page
    var rows by tab.rows
    var busy by remember(section) { mutableStateOf(false) }
    var error by remember(section) { mutableStateOf<String?>(null) }
    var historyActionBusy by remember { mutableStateOf(false) }
    var historyActionError by remember(section) { mutableStateOf<String?>(null) }
    var edit by rememberSaveable(stateSaver = ReviewSelection.Saver) { mutableStateOf<ReviewSelection?>(null) }
    if (edit != null) HideNavigate()
    var details by remember { mutableStateOf<ReviewSelection?>(null) }
    var refresh by rememberSaveable { mutableIntStateOf(0) }
    val localZone = ZoneId.of(local.snapshot?.reportingTimezone ?: ZoneId.systemDefault().id)
    val zone = ZoneId.of(page?.reviewText("timezone") ?: localZone.id)
    val colors = TimeboxTheme.colors
    val type = TimeboxTheme.type
    LaunchedEffect(retained.allChanges.filter) {
        allChangesScroll.scrollToItem(0)
    }

    suspend fun fetchReceipts(more: Boolean = false) {
        val before = if (more) page?.reviewText("next_before") else null
        val data = checkNotNull(controller).reviewRequest("reviews?reviewed=false" + (before?.let { "&before=$it" } ?: ""))
        val loaded = data.getValue("items").jsonArray.map { it.jsonObject }
        rows = if (more) (rows + loaded).distinctBy { it.getValue("id") } else loaded
        page = data
        error = null
    }
    // One cancellable load per tab/refresh. Cursor changes are folded into this same load.
    LaunchedEffect(section, refresh, local.snapshot?.cursor, local.offline) {
        if (!showReceipts) return@LaunchedEffect
        busy = true
        try { fetchReceipts() }
        catch (e: CancellationException) { throw e }
        catch (e: Exception) { error = e.message ?: "Could not load Review. Try again." }
        finally { busy = false }
    }
    LaunchedEffect(section, refresh, local.snapshot?.cursor, local.offline, feed.filter) {
        if (!needsReview) feed.load(repository, taskId, false)
    }
    LaunchedEffect(needsReview, refresh, local.snapshot?.cursor, local.offline) {
        if (taskId == null) retained.pendingChanges.load(repository, null, true)
    }
    fun acknowledge(row: JsonObject, onSuccess: () -> Unit = {}) {
        busy = true
        scope.launch {
            try {
                checkNotNull(controller).reviewRequest("reviews/acknowledge", buildJsonObject {
                    putJsonArray("items") { add(buildJsonObject { put("id", row.getValue("id")); put("revision", row.getValue("revision")) }) }
                })
                onSuccess()
                refresh++
            } catch (e: CancellationException) { throw e }
            catch (e: Exception) { error = e.message ?: "Could not mark reviewed. Reload Review and try again." }
            finally { busy = false }
        }
    }
    fun runHistoryAction(failure: String, action: suspend () -> Unit) {
        if (historyActionBusy) return
        historyActionBusy = true
        historyActionError = null
        scope.launch {
            try { action() }
            catch (e: CancellationException) { throw e }
            catch (e: Exception) { historyActionError = e.message ?: failure }
            finally { historyActionBusy = false }
        }
    }
    Column(modifier.fillMaxWidth().padding(horizontal = 20.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        var filters by rememberSaveable(section) { mutableStateOf(false) }
        if (taskId == null) {
            val pending = retained.pendingChanges.page
            val history = retained.allChanges.unfilteredPage
            val receipts = retained.pendingReceipts
            val recordings = if (receipts.page.value != null) receipts.rows.value.size
                else history?.items.orEmpty().count { it.needsReview && it.reviewId != null }
            val commands = commandCount ?: history?.items.orEmpty().count { it.needsReview && it.attemptStatus != null }
            val count = pending?.items.orEmpty().size +
                if (controller == null) 0 else local.quickReviews.size + recordings + commands
            val more = pending?.nextBefore != null || receipts.page.value?.reviewText("next_before") != null || moreCommands ||
                (controller != null && (receipts.page.value == null || commandCount == null) && history?.nextBefore != null)
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                for (target in listOf(ReviewSection.AllChanges, ReviewSection.NeedsReview)) {
                    val active = section == target
                    Column(Modifier.padding(end = 16.dp).width(IntrinsicSize.Max)
                        .selectable(active, role = Role.Tab, onClick = { section = target })) {
                        Row(Modifier.heightIn(min = 46.dp), verticalAlignment = Alignment.CenterVertically) {
                            Text(if (target == ReviewSection.AllChanges) "All changes" else "Needs review",
                                style = type.label, color = if (active) colors.on else colors.onVariant)
                            if (target == ReviewSection.NeedsReview && count > 0) {
                                Text(if (more) "$count+" else "$count", Modifier.padding(start = 6.dp), style = type.label, color = colors.accent)
                            }
                        }
                        HorizontalDivider(thickness = 2.dp, color = if (active) colors.on else colors.bg)
                    }
                }
                Spacer(Modifier.weight(1f))
                if (!needsReview) IconButton(onClick = { filters = !filters }) {
                    Icon(Icons.Outlined.Tune, "History filters", tint = if (filters || feed.filter != HistoryFilter()) colors.accent else colors.onVariant)
                }
            }
            HorizontalDivider(color = colors.hairline)
        }
        if (section == ReviewSection.AllChanges && (filters || taskId != null)) {
            LedgerTools(feed)
        }
        if (local.offline) Text("Offline · Reconnect to review changes.", style = type.bodySmall)
        if (local.pending) Text("Syncing activity. Corrections are available after sync.", style = type.bodySmall)
        listOfNotNull(error, historyActionError, feed.error).distinct().forEach {
            Text(it, Modifier.semantics { liveRegion = LiveRegionMode.Polite }, color = colors.error, style = type.bodySmall)
        }
        if (local.offline || error != null || feed.error != null) TextButton(enabled = !busy && !feed.loading, onClick = {
            refresh++
            scope.launch { activityRepository.refresh() }
        }) { Text("Retry") }
        LazyColumn(Modifier.weight(1f).padding(bottom = LocalNavigationDockInset.current), state = listState, contentPadding = PaddingValues(bottom = 24.dp)) {
            if (showReceipts) item {
                com.timebox.android.quicktracking.QuickFailureReview(controller, false, onOpenDay) { count, more ->
                    commandCount = count
                    moreCommands = more
                }
            }
            if (needsReview && controller != null) items(local.quickReviews, key = { it.interpretation.requestId }) { pending ->
                val result = pending.interpretation
                Column(Modifier.fillMaxWidth().padding(vertical = 16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    val category = local.snapshot?.taskTypes?.find { it.id == result.taskTypeId }?.name
                    val title = result.blockName ?: result.task?.title ?: category ?: "Recorded activity"
                    Text(if (result.action == "stop") "Stopped tracking" else title, style = type.sectionTitle)
                    Text(if (result.effectiveEnd != null) com.timebox.android.quicktracking.quickTrackingTime(result)
                    else "${if (result.action == "stop") "Stopped" else "Started"} at ${displayReviewTime(result.effectiveAt, ZoneId.of(result.timezone))}", style = type.body)
                    Text("You said: “${result.question}”", style = type.body, color = colors.onVariant)
                    Text(if (pending.rejected) "Could not sync · Open Day for recovery" else "Saved on this device · Unsynced", style = type.bodySmall)
                    TextButton(onClick = { onOpenDay(Instant.parse(result.effectiveAt).atZone(ZoneId.of(result.timezone)).toLocalDate()) }) { Text("Open day") }
                }
                HorizontalDivider(color = colors.hairline)
            }
            changeHistoryEntries(
                feed, localZone, pendingOnly = needsReview,
                actionsEnabled = !local.offline && !local.pending && !feed.loading && !historyActionBusy,
                canOpenReceipt = controller != null,
                onOpenReceipt = { entry ->
                    val sourceSection = section
                    runHistoryAction("Could not open the recording review.") {
                        val selection = checkNotNull(controller?.findReview(entry, localZone)) { "This recording review is unavailable." }
                        if (section == sourceSection) details = selection
                    }
                },
                onAcknowledge = { ids -> runHistoryAction("Could not mark reviewed. Try again.") {
                    for (id in ids) {
                        repository.acknowledgeChange(id).getOrThrow()
                        retained.pendingChanges.markReviewed(id, pendingOnly = true)
                        retained.allChanges.markReviewed(id, pendingOnly = false)
                    }
                } },
                onReviewCommands = { section = ReviewSection.NeedsReview },
                onMore = { scope.launch { feed.load(repository, taskId, needsReview, more = true) } },
            )
            if (showReceipts) items(rows, key = { "review-${it.getValue("id").jsonPrimitive.content}" }) { row ->
                val receipt = row.getValue("receipt").jsonObject
                val shown = row.reviewRecord() ?: receipt.getValue("record").jsonObject
                val category = shown.getValue("task_type").jsonObject.reviewText("name").orEmpty()
                Column(Modifier.fillMaxWidth().padding(vertical = 16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    val identity = shown.reviewText("name")?.takeIf { it.isNotBlank() }
                        ?: (shown["task"] as? JsonObject)?.reviewText("title") ?: category
                    Text(identity, style = type.sectionTitle)
                    if (identity != category) Text(category, style = type.bodySmall, color = colors.onVariant)
                    val start = shown.reviewText("start_at")
                    Text(if (receipt.reviewText("action") == "add" && start != null)
                        com.timebox.android.quicktracking.quickTrackingTime(start, shown.reviewText("end_at"), zone)
                    else "${if (row.isStop()) "Stopped" else "Started"} at ${displayReviewTime(row.eventTime(), zone)}", style = type.body)
                    Text("You said: “${receipt.reviewText("question").orEmpty()}”", style = type.body, color = colors.onVariant)
                    if (!row.canCorrect()) Text("This event no longer has one editable record. Inspect it in Day.", style = type.bodySmall)
                    else if (row.reviewText("outcome") != "applied") Text("Changed by later activity", style = type.bodySmall, color = colors.onVariant)
                    if (row["changed_since_review"]?.jsonPrimitive?.boolean == true) Text("Changed since you reviewed it", style = type.bodySmall)
                    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                        TextButton(onClick = { details = ReviewSelection.fromPage(row, checkNotNull(page), localZone) }) { Text("Details") }
                        Spacer(Modifier.weight(1f))
                        TextButton(enabled = row.canCorrect() && !busy && !local.offline && !local.pending, onClick = {
                            edit = ReviewSelection.fromPage(row, checkNotNull(page), localZone)
                        }) { Text("Adjust") }
                        FilledTonalButton(enabled = !busy && !local.offline && !local.pending, onClick = { acknowledge(row) }) { Text("Looks right") }
                    }
                }
                HorizontalDivider(color = colors.hairline)
            }
            if (showReceipts && page?.reviewText("next_before") != null) item {
                TextButton(enabled = !busy, onClick = {
                    busy = true
                    scope.launch {
                        try { fetchReceipts(more = true) }
                        catch (e: CancellationException) { throw e }
                        catch (e: Exception) { error = e.message }
                        finally { busy = false }
                    }
                }) { Text("Earlier activity") }
            }
            if (feed.page == null && feed.error == null) item {
                Text("Loading changes…", Modifier.padding(vertical = 16.dp), style = type.bodySmall, color = colors.onVariant)
            }
            if (feed.page?.items?.isEmpty() == true && feed.page?.nextBefore == null &&
                (!needsReview || (controller == null || page != null && rows.isEmpty() && local.quickReviews.isEmpty() && commandCount == 0)) &&
                error == null && feed.error == null) item {
                Text(when {
                    needsReview -> "No saved changes to review"
                    feed.filter.status != HistoryStatus.Any -> "No changes match these filters"
                    feed.filter.source != null -> "No changes from this source"
                    taskId != null -> "No changes recorded for this task"
                    else -> "No changes recorded yet"
                }, Modifier.padding(vertical = 32.dp), style = type.sectionTitle)
            }
            if (showReceipts) item {
                TextButton(onClick = { commandHistory = !commandHistory }) {
                    Text(if (commandHistory) "Hide command history" else "Show command history")
                }
                if (commandHistory) {
                    com.timebox.android.quicktracking.QuickFailureReview(controller, true, onOpenDay)
                }
            }
        }
    }
    details?.let { selection ->
        val (row, zone) = selection
        val receipt = row.getValue("receipt").jsonObject
        val original = receipt.getValue("record").jsonObject
        val current = row.reviewRecord()
        val shown = current ?: original
        val start = Instant.parse(shown.reviewText("start_at")).atZone(zone)
        val end = shown.reviewText("end_at")?.let { Instant.parse(it).atZone(zone) }
        val clock = DateTimeFormatter.ofPattern("HH:mm")
        val endText = end?.format(if (end.toLocalDate() == start.toLocalDate()) clock else DateTimeFormatter.ofPattern("d MMM · HH:mm"))
            ?: if (current != null) "Running" else "Running when recorded"
        var history by remember(row.getValue("id")) { mutableStateOf(false) }
        TimeboxSheet(
            lane = Lane.Actual, kicker = if (current != null) "Actual block" else "Originally recorded",
            title = "${start.format(clock)} – $endText",
            subtitle = "${start.format(DateTimeFormatter.ofPattern("EEE, d MMM yyyy"))} · ${zone.id}",
            meta = end?.let { com.timebox.android.ui.elapsedDuration(Duration.between(start, it).toMinutes().coerceAtLeast(0)) },
            onDismiss = { details = null },
            secondary = SheetSecondary.Action("Open day", {
                details = null
                onOpenDay(start.toLocalDate())
            }),
            primary = when {
                !row.canCorrect() -> SheetPrimary.Action("Close") { details = null }
                local.offline -> SheetPrimary.Disabled("Adjust · Offline")
                local.pending -> SheetPrimary.Disabled("Waiting for sync")
                busy -> SheetPrimary.Disabled("Please wait")
                else -> SheetPrimary.Action("Adjust") { details = null; edit = selection }
            },
        ) {
            Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                val category = shown.getValue("task_type").jsonObject.reviewText("name").orEmpty()
                val identity = shown.reviewText("name")?.takeIf { it.isNotBlank() } ?: category
                Text(identity, style = type.sectionTitle)
                if (identity != category) Text(category, style = type.bodySmall, color = colors.onVariant)
            }
            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text("You said", style = type.label, color = colors.onVariant)
                Text("“${receipt.reviewText("question").orEmpty()}”", style = type.body)
                Text("${if (row.isStop()) "Stopped" else "Started"} at ${displayReviewTime(row.eventTime(), zone)}", style = type.bodySmall, color = colors.onVariant)
            }
            if (!row.canCorrect()) Text("This event no longer has one editable record. Inspect it in Day.", style = type.bodySmall)
            else if (row.reviewText("outcome") != "applied") Text("Changed by later activity", style = type.bodySmall)
            if (row["changed_since_review"]?.jsonPrimitive?.boolean == true) Text("Changed since you reviewed it", style = type.bodySmall)
            if (row["reviewed"]?.jsonPrimitive?.booleanOrNull == false) {
                error?.let { Text(it, color = colors.error, style = type.bodySmall) }
                FilledTonalButton(enabled = !busy && !local.offline && !local.pending, onClick = {
                    acknowledge(row) { details = null }
                }) { Text("Looks right") }
            }
            HorizontalDivider(color = colors.hairline)
            TextButton(onClick = { history = !history }, contentPadding = PaddingValues(0.dp),
                modifier = Modifier.semantics { stateDescription = if (history) "Expanded" else "Collapsed" }) {
                Text(if (history) "Hide original recording" else "Originally recorded", style = type.label)
            }
            if (history) Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                ReviewIdentity(original)
                Text("${if (row.isStop()) "Stopped" else "Started"} at ${displayReviewTime(receipt.reviewText("effective_at") ?: original.reviewText(if (row.isStop()) "end_at" else "start_at"), zone)}", style = type.bodySmall)
            }
        }
    }
    if (controller != null) edit?.let { selection ->
        ReviewCorrectionSheet(selection.row, selection.taskTypes, selection.zone, controller, repository,
            available = !local.offline && !local.pending, onDismiss = { edit = null; refresh++ },
            onSaved = { edit = null; refresh++; scope.launch { activityRepository.refresh() } })
    }
}

@Composable
private fun ReviewIdentity(record: JsonObject) {
    val category = record.getValue("task_type").jsonObject.reviewText("name").orEmpty()
    val identity = record.reviewText("name")?.takeIf { it.isNotBlank() } ?: category
    Text(identity, style = TimeboxTheme.type.body)
    if (identity != category) Text(category, style = TimeboxTheme.type.bodySmall, color = TimeboxTheme.colors.onVariant)
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ReviewCorrectionSheet(row: JsonObject, types: List<JsonElement>, zone: ZoneId, controller: AssistantController, repository: TimeboxRepository,
    available: Boolean, onDismiss: () -> Unit, onSaved: () -> Unit) {
    val record = row.getValue("record").jsonObject
    val stop = row.isStop()
    val originalInstant = Instant.parse(record.reviewText(if (stop) "end_at" else "start_at"))
    var name by rememberSaveable { mutableStateOf(record.reviewText("name").orEmpty()) }
    var type by rememberSaveable { mutableIntStateOf(record.getValue("task_type_id").jsonPrimitive.int) }
    var timeLocal by rememberSaveable { mutableStateOf(ActivityTimeValue.from(originalInstant, zone).local) }
    var timeChanged by rememberSaveable { mutableStateOf(false) }
    var occurrence by rememberSaveable { mutableStateOf<String?>(null) }
    val time = if (!timeChanged) ActivityTimeValue.from(originalInstant, zone) else ActivityTimeValue(timeLocal,
        occurrence?.let { com.timebox.android.data.ReportingTime.Occurrence.valueOf(it) })
    var chooseCategory by rememberSaveable { mutableStateOf(false) }
    var search by rememberSaveable { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var error by rememberSaveable { mutableStateOf<String?>(null) }
    var pendingText by rememberSaveable { mutableStateOf<String?>(null) }
    var discard by remember { mutableStateOf(false) }
    val changed = name != record.reviewText("name").orEmpty() || type != record.getValue("task_type_id").jsonPrimitive.int || timeChanged
    fun dismiss() { if (!busy) { if (changed || pendingText != null) discard = true else onDismiss() } }
    val scope = rememberCoroutineScope()
    val style = TimeboxTheme.type
    val colors = TimeboxTheme.colors
    // After a lost reply, only Retry is offered until the exact operation has a known result.
    val editable = !busy && pendingText == null
    var createdTypesText by rememberSaveable { mutableStateOf("[]") }
    val taskTypes = (types + Json.parseToJsonElement(createdTypesText).jsonArray).map {
        val item = it.jsonObject
        TaskType(item.getValue("id").jsonPrimitive.int, item.reviewText("name").orEmpty(), item["usage_count"]?.jsonPrimitive?.intOrNull ?: 0)
    }.distinctBy { it.id }
    val save: () -> Unit = {
        scope.launch {
            busy = true
            try {
                val body = pendingText?.let { Json.parseToJsonElement(it).jsonObject } ?: run {
                    val at = time.resolve(zone)
                    require(at <= Instant.now()) { "Choose a time no later than now." }
                    if (stop) require(at > Instant.parse(record.reviewText("start_at"))) { "Stopped time must be after this activity started." }
                    else record.reviewText("end_at")?.let { require(at < Instant.parse(it)) { "Later activity ended this record at ${displayReviewTime(it, zone)}. Choose an earlier start." } }
                    buildJsonObject {
                        put("operation_id", UUID.randomUUID().toString()); put("revision", row.getValue("revision"))
                        put("effective_at", at.toString())
                        if (!stop) { put("task_type_id", type); put("name", name.ifBlank { null }) }
                    }.also { pendingText = it.toString() }
                }
                controller.reviewRequest("reviews/${row.reviewText("id")}/correct-event", body)
                onSaved()
            } catch (e: CancellationException) { throw e }
            catch (e: Exception) {
                // A definitive rejection did not save this request; keep the draft editable.
                // Only an unknown outcome needs an exact, locked retry.
                if (e is ReviewRejectedException) pendingText = null
                error = (e.message ?: "Could not save.") + if (pendingText != null) " Retry to check this save. Closing does not cancel the submitted change." else ""
            }
            finally { busy = false }
        }
    }
    TimeboxSheet(
        lane = Lane.Actual, kicker = "Recorded activity",
        title = if (chooseCategory) "Task Type" else if (stop) "Adjust stop" else "Adjust activity",
        onDismiss = { if (chooseCategory) chooseCategory = false else dismiss() },
        dismissAllowed = !changed && pendingText == null && !chooseCategory,
        onCancel = { if (chooseCategory) chooseCategory = false else dismiss() },
        busy = busy,
        secondary = if (pendingText != null) SheetSecondary.Action("Close", { dismiss() }) else SheetSecondary.Cancel,
        primary = when {
            busy -> SheetPrimary.Disabled(if (chooseCategory) "Creating…" else "Saving…")
            chooseCategory -> SheetPrimary.Action("Back", { chooseCategory = false })
            !available -> SheetPrimary.Disabled("Waiting for sync")
            else -> SheetPrimary.Action(if (pendingText != null) "Retry save" else "Save & mark reviewed", save)
        },
    ) {
        if (chooseCategory) {
            if (!busy) TaskTypePicker(
                taskTypes = taskTypes, query = search, onQueryChange = { search = it }, selectedTypeId = type,
                onChoose = { type = it.id; chooseCategory = false; error = null },
                onCreate = { path ->
                    scope.launch {
                        busy = true
                        error = null
                        try {
                            val created = repository.createTaskType(path).getOrThrow()
                            createdTypesText = JsonArray(Json.parseToJsonElement(createdTypesText).jsonArray + buildJsonObject {
                                put("id", created.id); put("name", created.name); put("usage_count", created.usageCount)
                            }).toString()
                            type = created.id
                            chooseCategory = false
                        } catch (e: CancellationException) { throw e }
                        catch (e: Exception) { error = e.message ?: "Could not create Task Type. Try again." }
                        finally { busy = false }
                    }
                },
            )
        } else {
            Text("You said: “${row.getValue("receipt").jsonObject.reviewText("question").orEmpty()}”", style = style.body, color = colors.onVariant)
            if (!stop) {
                OutlinedButton(enabled = editable, onClick = { search = ""; chooseCategory = true },
                    shape = com.timebox.android.ui.theme.TimeboxShapes.field, modifier = Modifier.fillMaxWidth()) {
                    Column(Modifier.weight(1f).padding(vertical = 8.dp)) {
                        Text("Task Type", style = style.bodySmall)
                        Text(taskTypes.find { it.id == type }?.name ?: record.getValue("task_type").jsonObject.reviewText("name").orEmpty(), style = style.label)
                    }
                    Text("Change")
                }
                SheetTextField(name, { name = it; error = null }, "Block Name", optional = true, enabled = editable,
                    fieldModifier = Modifier.semantics { contentDescription = "Block Name" })
            } else {
                ReviewIdentity(record)
                Text("Started ${displayReviewTime(record.reviewText("start_at"), zone)}", style = style.body)
            }
            Text("Times in $zone", style = style.bodySmall, color = colors.onVariant)
            ActivityTimeField(if (stop) "Stopped at" else "Started at", time, zone, compact = true, actual = true, enabled = editable) {
                timeLocal = it.local; occurrence = it.occurrence?.name; timeChanged = true; error = null
            }
            if (!available) Text("Reconnect and finish syncing before saving.", style = style.bodySmall)
            if (pendingText != null) Text("The save may have completed. Closing does not cancel the submitted change.", style = style.bodySmall)
        }
        error?.let { Text(it, Modifier.semantics { liveRegion = LiveRegionMode.Polite }, color = colors.error, style = style.bodySmall) }
    }
    if (discard) TimeboxDialog(
        title = if (pendingText != null) "Close before checking the save?" else "Discard correction?",
        body = if (pendingText != null) "The save may have completed. Closing does not cancel it. Return to Review to reload the current result." else "Your unsaved changes will be lost.",
        onDismiss = { discard = false },
        kicker = "Correction",
        tone = DialogTone.Neutral,
        dismissLabel = if (pendingText != null) "Keep checking" else "Keep editing",
        primary = SheetPrimary.Action(if (pendingText != null) "Close" else "Discard correction", onDismiss),
    )
}
