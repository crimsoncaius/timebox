package com.timebox.android.ui.chronicle

import androidx.compose.foundation.Image
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.timebox.android.data.TaskType
import com.timebox.android.ui.components.*
import com.timebox.android.ui.day.TaskTypePicker
import com.timebox.android.ui.day.UntrackedGap
import com.timebox.android.ui.durationShort
import com.timebox.android.ui.hhmm
import com.timebox.android.ui.rememberPlannerPreferences
import com.timebox.android.ui.rememberRepository
import com.timebox.android.ui.theme.TimeboxShapes
import com.timebox.android.ui.theme.TimeboxTheme
import kotlinx.coroutines.launch
import java.io.IOException
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import kotlin.math.abs

@Composable
internal fun AppMark(identity: AppIdentity) {
    val size = Modifier.size(34.dp)
    if (identity.icon == null) Icon(Icons.Outlined.Apps, null, size, tint = TimeboxTheme.colors.onVariant)
    else Image(identity.icon, null, size)
}

@Composable
private fun UsageHeading(title: String, caption: String? = null, action: (() -> Unit)? = null) {
    Row(Modifier.fillMaxWidth().heightIn(min = 44.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(title, style = TimeboxTheme.type.sectionTitle, fontWeight = FontWeight.Medium, modifier = Modifier.weight(1f))
        if (caption != null && action != null) TextButton(onClick = action) {
            Text(caption, style = TimeboxTheme.type.label, color = TimeboxTheme.colors.accent)
            Icon(Icons.Outlined.ChevronRight, null, Modifier.size(17.dp), tint = TimeboxTheme.colors.accent)
        } else if (caption != null) Text(caption, style = TimeboxTheme.type.bodySmall, color = TimeboxTheme.colors.onVariant)
    }
}

@Composable
private fun AppRow(identity: AppIdentity, value: Long, note: String? = null,
    progress: Float? = null, sparkline: List<Long?>? = null, onClick: () -> Unit) {
    val colors = TimeboxTheme.colors
    val type = TimeboxTheme.type
    Row(Modifier.fillMaxWidth().clip(TimeboxShapes.cell).clickable(role = Role.Button, onClick = onClick)
        .heightIn(min = 58.dp).padding(vertical = 6.dp), verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        AppMark(identity)
        Column(Modifier.weight(1f)) {
            Text(identity.label, style = type.label, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (note != null) Text(note, style = type.bodySmall, color = colors.onVariant)
            if (progress != null) {
                Spacer(Modifier.height(6.dp))
                Box(Modifier.fillMaxWidth().height(4.dp).clip(TimeboxShapes.chip).background(colors.high)) {
                    Box(Modifier.fillMaxHeight().fillMaxWidth(progress).background(colors.outline))
                }
            }
        }
        if (sparkline != null) {
            val max = sparkline.filterNotNull().maxOrNull()?.coerceAtLeast(1) ?: 1
            Row(Modifier.height(24.dp), Arrangement.spacedBy(3.dp), Alignment.Bottom) {
                sparkline.forEachIndexed { i, ms ->
                    val height = if (ms == null) 0.dp else (24.dp * (ms.toFloat() / max)).coerceAtLeast(2.dp)
                    Box(Modifier.width(4.dp).height(height).clip(TimeboxShapes.chip)
                        .background(if (i == sparkline.lastIndex) colors.accent else colors.highest))
                }
            }
        }
        Text(usageDuration(value), style = type.label)
        Icon(Icons.Outlined.ChevronRight, null, Modifier.size(17.dp), tint = colors.onVariant)
    }
}

@Composable
private fun Hours(data: UsageReport, onHour: (Int) -> Unit) {
    val colors = TimeboxTheme.colors
    val type = TimeboxTheme.type
    val hours = data.usage.hours
    val peak = hours.max()
    val scale = maxOf(60, ((peak + 3_599_999) / 3_600_000).toInt() * 60)
    Row(Modifier.padding(top = 14.dp, bottom = 12.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        Column(Modifier.weight(1f)) {
            Box(Modifier.fillMaxWidth().height(116.dp)) {
                Column(Modifier.fillMaxSize(), Arrangement.SpaceBetween) {
                    repeat(3) { HorizontalDivider(color = colors.hairline) }
                }
                Row(Modifier.fillMaxSize()) {
                    hours.forEachIndexed { h, ms ->
                        Box(Modifier.weight(1f).fillMaxHeight()
                            .semantics { contentDescription = "${hhmm(h * 60)}, ${usageDuration(ms)}" }
                            .clickable(enabled = ms > 0, role = Role.Button) { onHour(h) }
                            .padding(horizontal = 1.5.dp), contentAlignment = Alignment.BottomCenter) {
                            val height = 116.dp * (ms.toFloat() / (scale * 60_000))
                            Box(Modifier.fillMaxWidth().height(height.coerceAtLeast(if (ms > 0) 3.dp else 1.dp))
                                .clip(androidx.compose.foundation.shape.RoundedCornerShape(3.dp))
                                .background(if (ms == 0L) colors.hairline else colors.accent.copy(alpha = if (ms == peak) 1f else .74f)))
                        }
                    }
                }
            }
            Row(Modifier.fillMaxWidth().padding(top = 6.dp), Arrangement.SpaceBetween) {
                listOf("00", "06", "12", "18", "24").forEach { Text(it, style = type.gutter, color = colors.onVariant) }
            }
        }
        Column(Modifier.height(116.dp), Arrangement.SpaceBetween) {
            listOf(scale, scale / 2, 0).forEach { Text("${it}m", style = type.gutter, color = colors.onVariant) }
        }
    }
}

@Composable
private fun WeekChart(data: UsageReport, app: String?, onDate: (LocalDate) -> Unit) {
    val colors = TimeboxTheme.colors
    val days = data.week.toSortedMap().mapValues { (_, usage) ->
        if (!usage.available) null else if (app == null) usage.totalMillis else usage.apps[app] ?: 0L
    }
    val max = days.values.filterNotNull().maxOrNull()?.coerceAtLeast(1) ?: 1
    val label = DateTimeFormatter.ofPattern("EEE")
    UsageHeading("Last 7 days", "${trendDayLabel(days.keys.first(), data.date)} – ${trendDayLabel(data.date, data.date)}")
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.Bottom) {
        days.forEach { (date, ms) ->
            val color = if (date == data.date) colors.accent else colors.onVariant
            Column(Modifier.weight(1f).clickable(role = Role.Button) { onDate(date) }.padding(vertical = 5.dp),
                horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(5.dp)) {
                Text(ms?.let(::usageDuration) ?: "—", style = TimeboxTheme.type.gutter, color = color)
                Box(Modifier.width(22.dp).height(if (ms == null) 0.dp else (80.dp * (ms.toFloat() / max)).coerceAtLeast(2.dp))
                    .clip(TimeboxShapes.block).background(if (date == data.date) colors.accent else colors.highest))
                Text(label.format(date), style = TimeboxTheme.type.bodySmall, color = color)
            }
        }
    }
}

@Composable
internal fun UsageContent(data: UsageReport, tab: UsageTab, gaps: Map<AppSession, List<UntrackedGap>>,
    onApp: (String) -> Unit, onOpenDay: (Int, Boolean) -> Unit, onAll: () -> Unit, onDate: (LocalDate) -> Unit) {
    var sort by rememberSaveable { mutableStateOf(AppSort.Time) }
    var selectedHour by remember(data.date) { mutableStateOf<Int?>(null) }
    var selectedSession by remember(data.date) { mutableStateOf<AppSession?>(null) }
    val colors = TimeboxTheme.colors
    val type = TimeboxTheme.type
    val order = if (tab == UsageTab.Apps) sort else AppSort.Time
    val apps = remember(data, order) { data.sortedApps(order) }
    val sessions = data.usage.sessions
    val insets = PaddingValues(start = 19.dp, end = 19.dp, bottom = LocalNavigationDockInset.current + 30.dp)
    key(tab, data.date) {
        LazyColumn(Modifier.fillMaxSize(), contentPadding = insets) {
            when (tab) {
                UsageTab.Overview -> {
                    item {
                        Row(Modifier.fillMaxWidth().padding(top = 6.dp), verticalAlignment = Alignment.Bottom) {
                            Column(Modifier.weight(1f)) {
                                Text("APP USAGE", style = type.laneLabel, color = colors.onVariant)
                                Text(usageDuration(data.total), style = type.display, fontSize = 40.sp)
                            }
                            data.previous?.let { previous ->
                                val delta = data.total - previous
                                Column(horizontalAlignment = Alignment.End, modifier = Modifier.padding(bottom = 5.dp)) {
                                    val change = when {
                                        delta == 0L -> "No change"
                                        delta > 0 -> "${usageDuration(delta)} more"
                                        else -> "${usageDuration(abs(delta))} less"
                                    }
                                    Text(change, style = type.label)
                                    Text("vs previous day", style = type.bodySmall, color = colors.onVariant)
                                }
                            }
                        }
                        if (data.usage.hours.isEmpty()) {
                            SheetHelp("This saved summary only has daily totals for other apps.")
                        } else {
                            Hours(data) { selectedHour = it }
                        }
                        UsageHeading("Most used", "All apps", onAll)
                    }
                    val max = data.usage.apps.values.max()
                    items(apps.take(4)) { name ->
                        val millis = data.usage.apps.getValue(name)
                        AppRow(data.identities.getValue(name), millis, progress = millis.toFloat() / max) { onApp(name) }
                    }
                    item {
                        Spacer(Modifier.height(12.dp))
                        Hairline()
                        WeekChart(data, null, onDate)
                        SheetRowLink("View in Day", {
                            val minute = sessions.firstOrNull()?.let { sessionMinute(it.startMillis, data.zone) }
                            onOpenDay(minute ?: 9 * 60, false)
                        })
                        SheetHelp("Estimated foreground time in ${data.zone.id}. Excludes Timebox, Settings and system navigation when identifiable. Older days can be incomplete.")
                    }
                }
                UsageTab.Apps -> {
                    item {
                        Row(Modifier.padding(vertical = 8.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            AppSort.entries.forEach { option ->
                                TimeboxChip(option.label, order == option, { sort = option },
                                    enabled = option != AppSort.Sessions || sessions.isNotEmpty())
                            }
                        }
                    }
                    items(apps) { name ->
                        val count = data.byApp[name]?.size
                        val note = when (count) {
                            null -> "Daily total"
                            1 -> "1 session"
                            else -> "$count sessions"
                        }
                        val week = data.week.toSortedMap().values.map { if (it.available) it.apps[name] ?: 0L else null }
                        AppRow(data.identities.getValue(name), data.usage.apps.getValue(name), note, sparkline = week) { onApp(name) }
                    }
                }
                UsageTab.Timeline -> {
                    if (sessions.isEmpty()) item { SheetHelp("No individual sessions available on this day.") }
                    val periods = sessions.asReversed().groupBy { sessionMinute(it.startMillis, data.zone) / 360 }
                    periods.forEach { (period, rows) ->
                        item {
                            UsageHeading(listOf("Night", "Morning", "Afternoon", "Evening")[period],
                                usageDuration(rows.sumOf { it.durationMillis }))
                        }
                        items(rows) { session ->
                            for (gap in gaps[session].orEmpty()) {
                                Row(Modifier.fillMaxWidth().clip(TimeboxShapes.card).background(colors.low)
                                    .clickable(role = Role.Button) {
                                        val start = sessionMinute(session.startMillis, data.zone)
                                        onOpenDay(maxOf(gap.startMinute, start), true)
                                    }
                                    .padding(horizontal = 12.dp, vertical = 10.dp), verticalAlignment = Alignment.CenterVertically) {
                                    Column(Modifier.weight(1f)) {
                                        Text("${durationShort(gap.minutes)} untracked", style = type.label)
                                        Text(gap.rangeLabel, style = type.bodySmall, color = colors.onVariant)
                                    }
                                    Text("Review", style = type.label, color = colors.accent)
                                    Icon(Icons.Outlined.ChevronRight, null, tint = colors.accent)
                                }
                            }
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Text(hhmm(sessionMinute(session.startMillis, data.zone)), style = type.bodySmall,
                                    modifier = Modifier.width(45.dp), color = colors.onVariant)
                                AppRow(data.identities.getValue(session.packageName), session.durationMillis) { selectedSession = session }
                            }
                        }
                    }
                }
            }
        }
    }
    selectedHour?.takeIf { it in data.usage.hours.indices }?.let { h ->
        UsageSheet("${hhmm(h * 60)}–${hhmm((h + 1) * 60)}", { selectedHour = null }) {
            Text(usageDuration(data.usage.hours[h]), style = type.display)
            if (sessions.isEmpty()) SheetHelp("This saved summary doesn’t include individual sessions.")
            else data.byApp.mapValues { (_, rows) ->
                usageForDay(data.date, data.zone, rows, true).hours[h]
            }.filterValues { it > 0 }.entries.sortedByDescending { it.value }.forEach { (name, ms) ->
                AppRow(data.identities.getValue(name), ms) { selectedHour = null; onApp(name) }
            }
            SheetRowLink("Show in Day", { selectedHour = null; onOpenDay(h * 60, false) })
        }
    }
    selectedSession?.let { session ->
        val name = session.packageName
        UsageSheet(data.identities[name]?.label ?: name, { selectedSession = null }) {
            Text(sessionRange(session, data), style = type.sectionTitle)
            Text(usageDuration(session.durationMillis), style = type.body)
            SheetRowLink("App history", { selectedSession = null; onApp(name) })
            SheetRowLink("Show in Day", { selectedSession = null; onOpenDay(sessionMinute(session.startMillis, data.zone), false) })
        }
    }
}

private fun sessionRange(session: AppSession, data: UsageReport) =
    "${sessionTime(session.startMillis, data.zone)}–${sessionTime(session.endMillis, data.zone)}"

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun UsageSheet(title: String, dismiss: () -> Unit, content: @Composable ColumnScope.() -> Unit) {
    HideNavigate()
    ModalBottomSheet(onDismissRequest = dismiss, containerColor = TimeboxTheme.colors.sheet, contentColor = TimeboxTheme.colors.on,
        sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp).padding(bottom = 28.dp)) {
            Text(title, style = TimeboxTheme.type.screenTitle, modifier = Modifier.padding(bottom = 12.dp))
            content()
        }
    }
}

@Composable
internal fun AppHistory(data: UsageReport, name: String, onDate: (LocalDate) -> Unit, onOpenDay: (Int, Boolean) -> Unit) {
    val type = TimeboxTheme.type
    val rows = data.byApp[name].orEmpty()
    val hasSessions = rows.isNotEmpty()
    val total = data.usage.apps[name] ?: 0
    val sessions = if (hasSessions) rows.size.toString() else "—"
    val longest = rows.maxOfOrNull { it.durationMillis }?.let(::usageDuration) ?: "—"
    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(start = 19.dp, end = 19.dp, bottom = 36.dp)) {
        item {
            Row(Modifier.fillMaxWidth().padding(vertical = 12.dp), verticalAlignment = Alignment.Bottom,
                horizontalArrangement = Arrangement.SpaceBetween) {
                Column {
                    Text("APP USAGE", style = type.laneLabel)
                    Text(if (data.usage.available) usageDuration(total) else "—", style = type.display)
                }
                Column { Text("Sessions", style = type.bodySmall); Text(sessions, style = type.sectionTitle) }
                Column { Text("Longest", style = type.bodySmall); Text(longest, style = type.sectionTitle) }
            }
            WeekChart(data, name, onDate)
            Spacer(Modifier.height(14.dp))
            AppSuggestionPicker(name)
            UsageHeading("Sessions")
            if (!hasSessions) SheetHelp("No individual sessions available on this day.")
        }
        items(rows) { session ->
            SheetRowLink(sessionRange(session, data), { onOpenDay(sessionMinute(session.startMillis, data.zone), false) },
                value = usageDuration(session.durationMillis))
        }
    }
}

@Composable
private fun AppSuggestionPicker(name: String) {
    val context = LocalContext.current.applicationContext
    val account = rememberPlannerPreferences().accountPartition
    val choices = remember(account) { AppTypeChoices(context, account) }
    val repository = rememberRepository()
    val sync = repository.battlePlanSync?.view?.collectAsState()?.value
    val scope = rememberCoroutineScope()
    var types by remember { mutableStateOf<List<TaskType>?>(null) }
    val available = sync?.takeIf { it.tasks != null }?.taskTypes ?: types
    var choiceId by remember(name) { mutableStateOf<Int?>(null) }
    val selected = resolvedAppTypeId(choiceId, sync?.ids.orEmpty()) ?: choiceId
    var picking by remember { mutableStateOf(false) }
    var query by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var problem by remember { mutableStateOf<String?>(null) }
    var revision by remember { mutableIntStateOf(0) }
    LaunchedEffect(name, revision) {
        problem = null
        try {
            choiceId = choices.get(name)
            types = repository.listTaskTypes().getOrNull()
            if (types == null) problem = "Couldn’t load Task Types."
        } catch (_: IOException) {
            problem = "Couldn’t load this preference."
        }
    }
    fun save(id: Int?, create: String? = null) {
        if (busy) return
        busy = true
        scope.launch {
            try {
                val choice = if (create == null) id else {
                    val created = repository.createTaskType(create).getOrNull()
                    if (created == null) {
                        problem = "Couldn’t create Task Type."
                        picking = false
                        return@launch
                    }
                    types = types.orEmpty() + created
                    created.id
                }
                choices.set(name, choice)
                choiceId = choice
                problem = null
                picking = false
            } catch (_: IOException) {
                problem = "Couldn’t save this preference."
                picking = false
            } finally {
                busy = false
            }
        }
    }
    Column(Modifier.fillMaxWidth().clip(TimeboxShapes.card).background(TimeboxTheme.colors.low).padding(horizontal = 12.dp, vertical = 6.dp)) {
        SheetRowLink("Suggested Task Type", onClick = { query = ""; picking = true }, enabled = available != null && !busy,
            value = available?.find { it.id == selected }?.name ?: "Ask each time")
        SheetHelp("Suggest this type when this app accounts for most phone use in a gap. You decide what to log.")
        problem?.let { message -> TextButton(onClick = { revision++ }) { Text("$message Retry") } }
    }
    if (picking) {
        TaskTypePicker(available.orEmpty(), query, { query = it }, selected, onChoose = { save(it.id) },
            onCreate = { save(null, it) }, allowUnset = true, onUnset = { save(null) },
            recommendationEnabled = false, onDismiss = { picking = false }, busy = busy)
    }
}
