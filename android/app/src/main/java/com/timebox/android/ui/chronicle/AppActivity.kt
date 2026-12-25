package com.timebox.android.ui.chronicle

import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.ArrowBack
import androidx.compose.material.icons.outlined.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.repeatOnLifecycle
import com.timebox.android.SystemSetting
import com.timebox.android.openSystemSetting
import com.timebox.android.data.DayViewPreferences
import com.timebox.android.data.DayViewSection
import com.timebox.android.data.projectDay
import com.timebox.android.ui.components.*
import com.timebox.android.ui.day.rememberAppLaneToggle
import com.timebox.android.ui.plannerActivityRepository
import com.timebox.android.ui.rememberPlannerPreferences
import com.timebox.android.ui.theme.TimeboxShapes
import com.timebox.android.ui.theme.TimeboxTheme
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.IOException
import java.time.LocalDate
import java.time.ZoneId
import java.time.format.DateTimeFormatter

internal enum class UsageTab { Overview, Timeline, Apps }

/** Explicit destination. The planner journal is read locally; app identities never enter the journal or Assistant. */
@Composable
internal fun AppActivityScreen(
    onOpenDay: (LocalDate, Int, Boolean) -> Unit,
    onCustomize: () -> Unit,
) {
    val context = LocalContext.current
    val app = context.applicationContext
    val lifecycle = LocalLifecycleOwner.current.lifecycle
    val activity = plannerActivityRepository()
    val journal by activity.state.collectAsState()
    val zone = journal.snapshot?.reportingTimezone?.let(ZoneId::of) ?: ZoneId.systemDefault()
    val colors = TimeboxTheme.colors
    val type = TimeboxTheme.type
    var tab by rememberSaveable { mutableStateOf(UsageTab.Overview) }
    var selectedDay by rememberSaveable { mutableStateOf<LocalDate?>(null) }
    var today by remember(zone) { mutableStateOf(LocalDate.now(zone)) }
    val date = selectedDay?.coerceAtMost(today) ?: today
    var detail by remember { mutableStateOf<String?>(null) }
    var picking by remember { mutableStateOf(false) }
    var settings by remember { mutableStateOf(false) }
    var allowed by remember { mutableStateOf(context.canReadUsage()) }
    var denied by remember { mutableStateOf(false) }
    var failed by remember(date) { mutableStateOf(false) }
    var reload by remember { mutableIntStateOf(0) }
    var report by remember(date, zone) { mutableStateOf<UsageReport?>(null) }
    val currentDetail by rememberUpdatedState(detail)
    val access = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) {
        allowed = app.canReadUsage()
        denied = !allowed
    }
    val requestAccess = {
        if (!context.openSystemSetting(SystemSetting.UsageAccess) { access.launch(it) }) denied = true
    }

    LaunchedEffect(lifecycle, date, zone, reload) {
        lifecycle.repeatOnLifecycle(Lifecycle.State.RESUMED) {
            while (true) {
                today = LocalDate.now(zone)
                allowed = app.canReadUsage()
                if (!allowed) {
                    detail = null
                    report = null
                    return@repeatOnLifecycle
                }
                try {
                    val selected = currentDetail
                    val data = withContext(Dispatchers.IO) { readReport(app, date, zone, selected) }
                    report = data
                    failed = false
                } catch (e: CancellationException) {
                    throw e
                } catch (_: Exception) {
                    allowed = app.canReadUsage()
                    failed = true
                    report = null
                    return@repeatOnLifecycle
                }
                delay(60_000)
            }
        }
    }
    val data = report
    val selected = detail
    val identity = selected?.let { data?.identities?.get(it) }
    val openDay: (Int, Boolean) -> Unit = { minute, review -> onOpenDay(date, minute, review) }
    if (selected != null) {
        HideNavigate()
        BackHandler { detail = null }
    }
    Column(Modifier.fillMaxSize()) {
        Row(Modifier.fillMaxWidth().statusBarsPadding().padding(start = 16.dp, end = 8.dp, top = 5.dp, bottom = 5.dp),
            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            if (selected == null) ScreenBackButton() else {
                IconButton(onClick = { detail = null }) { Icon(Icons.AutoMirrored.Outlined.ArrowBack, "Back") }
                if (identity != null) AppMark(identity)
            }
            Text(identity?.label ?: "App Activity", style = type.screenTitle, modifier = Modifier.weight(1f),
                maxLines = 1, overflow = TextOverflow.Ellipsis, color = colors.on)
            IconButton(onClick = { settings = true }) { Icon(Icons.Outlined.Tune, "App Activity settings", tint = colors.on) }
        }
        if (!allowed) {
            Column(Modifier.verticalScroll(rememberScrollState()).padding(horizontal = 20.dp, vertical = 16.dp),
                verticalArrangement = Arrangement.spacedBy(16.dp)) {
                Text("See time spent in other apps and your busiest hours. Usage stays on this device and won’t change your recorded time.", style = type.body)
                Text("Allow usage access for Timebox in Settings. Android keeps only a few days of detailed history.",
                    style = type.body, color = colors.onVariant)
                if (denied) Text("Check usage access in Settings and try again.", color = colors.error)
                PrimaryButton("View app usage", requestAccess, Modifier.fillMaxWidth())
            }
        } else {
            if (selected == null) {
                Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp).clip(TimeboxShapes.chip)
                    .background(colors.low).padding(4.dp)) {
                    UsageTab.entries.forEach { option ->
                        Box(Modifier.weight(1f).height(40.dp).clip(TimeboxShapes.chip)
                            .background(if (tab == option) colors.raised else colors.low)
                            .selectable(tab == option, role = Role.Tab) { tab = option }, contentAlignment = Alignment.Center) {
                            Text(option.name, style = type.label, color = if (tab == option) colors.on else colors.onVariant)
                        }
                    }
                }
            }
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.Center, verticalAlignment = Alignment.CenterVertically) {
                IconButton(onClick = { selectedDay = date.minusDays(1) }) { Icon(Icons.Outlined.ChevronLeft, "Previous day") }
                TextButton(onClick = { picking = true }) {
                    val prefix = when (date) {
                        today -> "Today"
                        today.minusDays(1) -> "Yesterday"
                        else -> date.format(DateTimeFormatter.ofPattern("EEE"))
                    }
                    Text("$prefix, ${trendDayLabel(date, today)}", color = colors.on, style = type.label)
                    Icon(Icons.Outlined.ExpandMore, null, Modifier.size(18.dp), tint = colors.onVariant)
                }
                IconButton(onClick = { selectedDay = date.plusDays(1).takeIf { it < today } }, enabled = date < today) {
                    Icon(Icons.Outlined.ChevronRight, "Next day")
                }
            }
            when {
                failed -> ErrorState("Couldn’t load app activity.", onRetry = { failed = false; reload++ })
                data == null -> LoadingState(Modifier.fillMaxSize())
                selected != null -> AppHistory(data, selected, onDate = { selectedDay = it.takeIf { it < today } }, openDay)
                !data.usage.available || data.usage.apps.isEmpty() -> Column(
                    Modifier.padding(horizontal = 20.dp, vertical = 24.dp), verticalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    Text("No app activity available for this day.", style = type.body)
                    TextButton(onClick = { settings = true }) { Text("History settings") }
                }
                else -> {
                    val day = remember(journal.snapshot, date, data) {
                        journal.snapshot?.copy(serverAt = activity.now().toString())?.projectDay(date, null)
                    }
                    val gaps = remember(day, data) { day?.let { reviewableSessions(it, data.usage.sessions) }.orEmpty() }
                    UsageContent(data, tab, gaps, onApp = { detail = it }, onOpenDay = openDay,
                        onAll = { tab = UsageTab.Apps }, onDate = { selectedDay = it.takeIf { it < today } })
                }
            }
        }
    }
    if (picking) TimeboxDatePickerSheet(
        kicker = "App Activity", initial = date, today = today, maxDate = today, picks = recentDatePicks(today),
        onConfirm = { selectedDay = it.takeIf { it != today }; picking = false }, onDismiss = { picking = false },
    )
    if (settings) ActivityOptions(
        allowed, report, onRequest = requestAccess,
        onChanged = { excluded ->
            if (detail in excluded) detail = null
            report = null
            reload++
        },
        onCustomize = { settings = false; onCustomize() }, onDismiss = { settings = false },
    )
}

@Composable
internal fun ActivityOption(label: String, checked: Boolean, enabled: Boolean = true, change: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth().heightIn(min = 52.dp)
        .toggleable(checked, enabled = enabled, role = Role.Switch, onValueChange = change),
        verticalAlignment = Alignment.CenterVertically) {
        Text(label, Modifier.weight(1f), style = TimeboxTheme.type.label)
        Switch(checked, onCheckedChange = null, enabled = enabled,
            colors = SwitchDefaults.colors(checkedTrackColor = TimeboxTheme.colors.accent))
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ActivityOptions(allowed: Boolean, report: UsageReport?, onRequest: () -> Unit, onChanged: (Set<String>) -> Unit,
    onCustomize: () -> Unit, onDismiss: () -> Unit) {
    val app = LocalContext.current.applicationContext
    val prefs = rememberPlannerPreferences()
    val day by prefs.dayViewPreferences.collectAsState(DayViewPreferences())
    val colors = TimeboxTheme.colors
    val scope = rememberCoroutineScope()
    var saving by remember { mutableStateOf<Boolean?>(null) }
    var archived by remember { mutableStateOf(false) }
    var busy by remember { mutableStateOf(false) }
    var failed by remember { mutableStateOf(false) }
    var confirm by remember { mutableStateOf(false) }
    var excluded by remember { mutableStateOf<Set<String>?>(null) }
    var editing by remember { mutableStateOf(false) }
    var loadFailed by remember { mutableStateOf(false) }
    var attempt by remember { mutableIntStateOf(0) }
    LaunchedEffect(app, attempt) {
        loadFailed = false
        try {
            excluded = withContext(Dispatchers.IO) { DeviceHistory.excludedApps(app) }
        } catch (_: IOException) {
            loadFailed = true
        }
    }
    LaunchedEffect(app) {
        withContext(Dispatchers.IO) {
            saving = DeviceHistory.enabled(app)
            archived = DeviceHistory.hasHistory(app)
        }
    }
    fun setSaving(value: Boolean) {
        busy = true
        scope.launch {
            try {
                withContext(Dispatchers.IO) { DeviceHistory.setEnabled(app, value) }
                saving = value
                archived = value
                failed = false
                onChanged(excluded.orEmpty())
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                failed = true
            } finally {
                busy = false
            }
        }
    }
    HideNavigate()
    if (editing) {
        ExcludedAppsSheet(excluded.orEmpty(), report, onCancel = { editing = false }) { selection ->
            excluded = selection
            editing = false
            onChanged(selection)
        }
        return
    }
    ModalBottomSheet(onDismissRequest = { if (!busy) onDismiss() }, containerColor = colors.sheet.copy(alpha = 1f),
        shape = TimeboxShapes.sheet, scrimColor = colors.scrim, contentColor = colors.on,
        sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true,
            confirmValueChange = { !busy || it != SheetValue.Hidden })) {
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp).padding(bottom = 24.dp)) {
            Text("App Activity", style = TimeboxTheme.type.screenTitle)
            ActivityOption("Save usage history", saving == true, saving != null && !busy && (allowed || saving == true)) {
                if (it) setSaving(true) else confirm = true
            }
            if (!allowed) SheetHelp("Allow usage access below to save activity.")
            SheetHelp("Keep recent and future app names, session times and totals on this Android profile until deleted. Anyone using Timebox on this profile can view them.")
            if (archived && saving == false) {
                SheetHelp("Your earlier summaries are still available. Turn on saving to keep new sessions.")
                TextButton(onClick = { confirm = true }) { Text("Delete saved summaries", color = colors.error) }
            }
            if (failed) SheetHelp("Couldn’t change saved history. Try again.", color = colors.error)
            ActivityOption("Show apps in Day", day.appActivity && allowed, change = rememberAppLaneToggle { enabled ->
                scope.launch { prefs.setDaySectionVisible(DayViewSection.AppActivity, enabled) }
            })
            SheetHelp("See app sessions beside Planned and Actual. Only time you log counts as recorded time.")
            SheetRowLink("Excluded apps", {
                if (loadFailed) attempt++ else editing = true
            }, Modifier.padding(top = 14.dp), enabled = !busy && (excluded != null || loadFailed), value = when {
                loadFailed -> "Try again"
                excluded == null -> "…"
                excluded.isNullOrEmpty() -> "None"
                else -> excluded.orEmpty().size.toString()
            })
            SheetHelp("Hide selected apps from past and future reports on this device. You can include them again at any time.",
                Modifier.padding(top = 6.dp, bottom = 14.dp))
            SheetRowLink("Customize shortcuts", onCustomize, detail = "Pin App Activity to the shortcut bar", enabled = !busy)
            SheetRowLink("Usage access", onRequest, Modifier.padding(top = 6.dp), enabled = !busy,
                value = if (allowed) "Allowed" else "Off")
            PrimaryButton("Done", onDismiss, Modifier.fillMaxWidth().padding(top = 16.dp), enabled = !busy)
        }
    }
    if (confirm) TimeboxDialog(
        title = "Stop saving and delete history?",
        body = "This deletes all app usage saved by Timebox on this device. Android’s recent usage, app exclusions, Task Type preferences and recorded time stay unchanged.",
        onDismiss = { confirm = false }, tone = DialogTone.Destructive,
        primary = SheetPrimary.Action("Stop and delete") { confirm = false; setSaving(false) },
    )
}
