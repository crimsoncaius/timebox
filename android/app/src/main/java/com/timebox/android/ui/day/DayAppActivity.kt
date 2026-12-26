package com.timebox.android.ui.day

import android.content.Context
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.*
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.repeatOnLifecycle
import com.timebox.android.SystemSetting
import com.timebox.android.openSystemSetting
import com.timebox.android.data.Day
import com.timebox.android.data.SLOT_MINUTES
import com.timebox.android.data.TaskType
import com.timebox.android.ui.chronicle.AppIdentity
import com.timebox.android.ui.chronicle.AppSession
import com.timebox.android.ui.chronicle.DeviceHistory
import com.timebox.android.ui.chronicle.appIdentity
import com.timebox.android.ui.chronicle.canReadUsage
import com.timebox.android.ui.chronicle.sessionTime
import com.timebox.android.ui.chronicle.AppTypeChoices
import com.timebox.android.ui.chronicle.dominantApp
import com.timebox.android.ui.chronicle.resolvedAppTypeId
import com.timebox.android.ui.plannerActivityRepository
import com.timebox.android.ui.rememberRepository
import com.timebox.android.ui.chronicle.usageDuration
import com.timebox.android.ui.components.Kicker
import com.timebox.android.ui.formatShortDate
import com.timebox.android.ui.rememberPlannerPreferences
import com.timebox.android.ui.theme.TimeboxShapes
import com.timebox.android.ui.theme.TimeboxTheme
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import java.io.IOException
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId

internal const val APP_LANE_WEIGHT = .81f

@Composable
internal fun hasAppLaneAccess(): Boolean {
    val context = LocalContext.current
    val lifecycle = LocalLifecycleOwner.current.lifecycle
    var granted by remember(context) { mutableStateOf(context.canReadUsage()) }
    LaunchedEffect(context, lifecycle) {
        lifecycle.repeatOnLifecycle(Lifecycle.State.RESUMED) { granted = context.canReadUsage() }
    }
    return granted
}

@Composable
internal fun rememberAppLaneToggle(change: (Boolean) -> Unit): (Boolean) -> Unit {
    val context = LocalContext.current
    val settings = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) {
        change(context.canReadUsage())
    }
    return { enabled ->
        if (!enabled || context.canReadUsage()) change(enabled)
        else if (!context.openSystemSetting(SystemSetting.UsageAccess) { settings.launch(it) }) {
            Toast.makeText(context, SystemSetting.UsageAccess.unavailable, Toast.LENGTH_LONG).show()
        }
    }
}

internal data class DayUsage(
    val date: LocalDate,
    val zone: ZoneId,
    val sessions: List<AppSession> = emptyList(),
    val identities: Map<String, AppIdentity> = emptyMap(),
) {
    val totalLabel = if (sessions.isEmpty()) "—" else usageDuration(sessions.sumOf { it.durationMillis })
}

/** Load only displayed days and opted-in evidence. A locked/revoked profile must not break Day. */
private fun Context.readUsage(date: LocalDate, zone: ZoneId, explicit: Boolean): DayUsage {
    val empty = DayUsage(date, zone)
    return try {
        if ((!explicit && !DeviceHistory.enabled(this)) || !canReadUsage()) return empty
        val sessions = DeviceHistory.sessions(this, date, zone)
        DayUsage(date, zone, sessions, sessions.map { it.packageName }.distinct().associateWith { appIdentity(it) })
    } catch (_: IOException) {
        empty
    } catch (_: SecurityException) {
        empty
    }
}

@Composable
internal fun rememberDayUsage(day: Day): DayUsage {
    val app = LocalContext.current.applicationContext
    val lifecycle = LocalLifecycleOwner.current.lifecycle
    val date = day.date
    val zone = remember(day.timezone) { ZoneId.of(day.timezone) }
    val empty = remember(date, zone) { DayUsage(date, zone) }
    var usage by remember(empty) { mutableStateOf(empty) }
    LaunchedEffect(lifecycle, empty) {
        lifecycle.repeatOnLifecycle(Lifecycle.State.RESUMED) {
            try {
                do {
                    if (date > LocalDate.now(zone)) break
                    usage = withContext(Dispatchers.IO) { app.readUsage(date, zone, explicit = true) }
                    if (date != LocalDate.now(zone)) break
                    delay(60_000)
                } while (true)
                kotlinx.coroutines.awaitCancellation()
            } finally {
                usage = empty
            }
        }
    }
    return usage
}

/** Split at offset transitions so skipped wall minutes never appear as usage. */
internal data class UsageMark(val sessionIndex: Int, val top: Float, val height: Float)

internal fun usageMarks(sessions: List<AppSession>, zone: ZoneId): List<UsageMark> = buildList {
    sessions.forEachIndexed { index, session ->
        var at = session.startMillis
        while (at < session.endMillis) {
            val instant = Instant.ofEpochMilli(at)
            val transition = zone.rules.nextTransition(instant)?.instant?.toEpochMilli()
            val end = minOf(session.endMillis, transition ?: Long.MAX_VALUE)
            val minute = instant.atZone(zone).toLocalTime().toNanoOfDay() / 60_000_000_000.0
            add(UsageMark(index, minute.toFloat(), ((end - at) / 60_000.0).toFloat()))
            at = end
        }
    }
}

@Composable
internal fun DayAppLane(usage: DayUsage, modifier: Modifier) {
    val colors = TimeboxTheme.colors
    val minuteHeight = timelineSlotHeight() / SLOT_MINUTES
    val marks = remember(usage) { usageMarks(usage.sessions, usage.zone) }
    var selected by remember(usage.date) { mutableStateOf<Int?>(null) }
    // One drawing layer and one gesture target keep hundreds of brief sessions inexpensive.
    Box(
        modifier.background(colors.card).clipToBounds().testTag("day-lane-apps")
            .drawBehind {
                val px = minuteHeight.toPx()
                for (i in 1 until 48) {
                    val y = i * SLOT_MINUTES * px
                    drawLine(if (i % 2 == 0) colors.gridStrong else colors.gridSoft, Offset(0f, y), Offset(size.width, y))
                }
                marks.forEach { mark ->
                    val height = mark.height * px
                    val inset = minOf(height / 10f, 1.dp.toPx())
                    drawRoundRect(
                        colors.highest, Offset(2.dp.toPx(), mark.top * px + inset),
                        Size(size.width - 4.dp.toPx(), (height - inset * 2).coerceAtLeast(1f)),
                        CornerRadius(5.dp.toPx()),
                    )
                }
            }
            .pointerInput(marks, minuteHeight) {
                detectTapGestures { tap ->
                    val minute = tap.y / minuteHeight.toPx()
                    selected = marks.lastOrNull { minute >= it.top && minute < it.top + it.height }?.sessionIndex
                }
            }
            .clearAndSetSemantics {
                contentDescription = "App Activity, ${formatShortDate(usage.date)}, ${usage.totalLabel}"
                if (marks.isNotEmpty()) onClick("View app sessions") { selected = 0; true }
            },
    ) {
        marks.forEach { mark ->
            val height = minuteHeight * mark.height
            if (height >= 14.dp) {
                val identity = usage.identities.getValue(usage.sessions[mark.sessionIndex].packageName)
                Row(
                    Modifier.offset(y = minuteHeight * mark.top).height(height).fillMaxWidth()
                        .padding(horizontal = 6.dp).clipToBounds(),
                    verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp),
                ) {
                    if (height >= 22.dp) identity.icon?.let { Image(it, null, Modifier.size(16.dp)) }
                    Text(identity.label, style = TimeboxTheme.type.bodySmall, color = colors.on, fontSize = 10.sp,
                        lineHeight = 12.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
        }
    }
    selected?.takeIf { it in usage.sessions.indices }?.let { index ->
        SessionList(usage, index) { selected = null }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun SessionList(usage: DayUsage, index: Int, dismiss: () -> Unit) {
    val colors = TimeboxTheme.colors
    val list = rememberLazyListState(initialFirstVisibleItemIndex = index)
    ModalBottomSheet(onDismissRequest = dismiss, containerColor = colors.sheet,
        sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 18.dp), verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text("App Activity", style = TimeboxTheme.type.screenTitle)
                Text("${formatShortDate(usage.date)} · ${usage.zone.id}", style = TimeboxTheme.type.bodySmall, color = colors.onVariant)
            }
            TextButton(onClick = dismiss) { Text("Done") }
        }
        LazyColumn(state = list, contentPadding = PaddingValues(12.dp)) {
            items(usage.sessions) { session ->
                val identity = usage.identities.getValue(session.packageName)
                val background = if (session == usage.sessions[index]) colors.selected else colors.sheet
                Row(Modifier.fillMaxWidth().background(background, TimeboxShapes.card).padding(10.dp),
                    verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    identity.icon?.let { Image(it, null, Modifier.size(28.dp)) }
                    Column(Modifier.weight(1f)) {
                        Text(identity.label, style = TimeboxTheme.type.label)
                        fun edge(at: Long) = sessionTime(at, usage.zone) + Instant.ofEpochMilli(at).atZone(usage.zone).occurrenceMark()
                        Text("${edge(session.startMillis)} – ${edge(session.endMillis)}",
                            style = TimeboxTheme.type.bodySmall, color = colors.onVariant)
                    }
                    Text(usageDuration(session.durationMillis), style = TimeboxTheme.type.bodySmall)
                }
            }
        }
    }
}

/** Restrict evidence to the editable range. Avoid carrying observations across day boundaries. */
internal fun clippedSessions(sessions: List<AppSession>, from: Long, until: Long): List<AppSession> =
    sessions.mapNotNull { it.clipped(from, until) }

@Composable
internal fun AppActivityEvidence(
    start: ActivityTimeValue,
    end: ActivityTimeValue,
    zone: ZoneId,
    fromAppActivity: Boolean,
    types: List<TaskType>,
    allowSuggestion: Boolean,
    choose: (TaskType) -> Unit,
) {
    val from = runCatching { start.resolve(zone) }.getOrNull() ?: return
    val until = runCatching { end.resolve(zone) }.getOrNull() ?: return
    val date = from.atZone(zone).toLocalDate()
    if (until <= from || until > date.plusDays(1).atStartOfDay(zone).toInstant()) return
    val context = LocalContext.current.applicationContext
    val lifecycle = LocalLifecycleOwner.current.lifecycle
    val preferences = rememberPlannerPreferences()
    val visibility by preferences.dayViewPreferences.collectAsState(initial = null)
    val explicit = fromAppActivity || visibility?.appActivity == true
    var usage by remember(date, zone, explicit) { mutableStateOf<DayUsage?>(null) }
    LaunchedEffect(date, zone, explicit, lifecycle) {
        lifecycle.repeatOnLifecycle(Lifecycle.State.RESUMED) {
            try {
                usage = withContext(Dispatchers.IO) { context.readUsage(date, zone, explicit) }
                kotlinx.coroutines.awaitCancellation()
            } finally {
                usage = null
            }
        }
    }
    val day = usage ?: return
    val sessions = remember(day, from, until) {
        clippedSessions(day.sessions, from.toEpochMilli(), until.toEpochMilli())
    }
    if (sessions.isEmpty()) return
    val totals = remember(sessions) {
        sessions.groupBy { it.packageName }.mapValues { (_, rows) -> rows.sumOf { it.durationMillis } }
            .entries.sortedByDescending { it.value }
    }
    var expanded by remember(totals) { mutableStateOf(false) }
    val colors = TimeboxTheme.colors
    Column(Modifier.fillMaxWidth().background(colors.card, TimeboxShapes.card).padding(12.dp)
        .testTag("log-app-activity"), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Kicker("App Activity", colors.onVariant, Modifier.weight(1f))
            Text(usageDuration(totals.sumOf { it.value }), style = TimeboxTheme.type.bodySmall, color = colors.onVariant)
        }
        for ((name, duration) in if (expanded) totals else totals.take(3)) {
            val app = day.identities.getValue(name)
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                app.icon?.let { Image(it, null, Modifier.size(24.dp)) }
                Text(app.label, Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis, style = TimeboxTheme.type.body)
                Text(usageDuration(duration), style = TimeboxTheme.type.bodySmall, color = colors.onVariant)
            }
        }
        if (totals.size > 3) TextButton(onClick = { expanded = !expanded }) {
            Text(if (expanded) "Show less" else "Show all ${totals.size} apps")
        }
        if (allowSuggestion) {
            val app = remember(sessions) { dominantApp(sessions) } ?: return@Column
            val account = preferences.accountPartition
            val sync = rememberRepository().battlePlanSync?.view?.collectAsState()?.value
            val activity = plannerActivityRepository()
            var choice by remember(app, account) { mutableStateOf<Int?>(null) }
            LaunchedEffect(app, account) {
                choice = try { AppTypeChoices(context, account).get(app) } catch (_: IOException) { null }
            }
            val id = resolvedAppTypeId(choice, sync?.ids.orEmpty()) ?: return@Column
            val suggestion = types.firstOrNull { it.id == id }
            // The planner can acknowledge a create before Log time has the new type.
            LaunchedEffect(id) {
                if (suggestion == null && sync?.taskTypes?.any { it.id == id } == true) activity.refresh()
            }
            suggestion?.let { type ->
                TextButton(onClick = { choose(type) }) {
                    Text("Use Task Type · ${type.name}", color = colors.accent)
                }
            }
        }
    }
}
