package com.timebox.android.ui.workouts

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.ArrowBack
import androidx.compose.material.icons.automirrored.outlined.KeyboardArrowLeft
import androidx.compose.material.icons.automirrored.outlined.KeyboardArrowRight
import androidx.compose.material.icons.outlined.EmojiEvents
import androidx.compose.material.icons.outlined.Replay
import androidx.compose.material.icons.outlined.Settings
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.saveable.rememberSaveableStateHolder
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.timebox.android.data.workouts.*
import com.timebox.android.ui.components.HideNavigate
import com.timebox.android.ui.components.LocalNavigationDockInset
import com.timebox.android.ui.components.SheetPrimary
import com.timebox.android.ui.components.TimeboxDialog
import com.timebox.android.ui.elapsedDurationSeconds
import com.timebox.android.ui.theme.TimeboxShapes
import com.timebox.android.ui.theme.TimeboxTheme
import java.time.DayOfWeek
import java.time.Instant
import java.time.LocalDate
import java.time.YearMonth
import java.time.format.DateTimeFormatter
import java.time.temporal.TemporalAdjusters
import java.util.Locale
import kotlinx.serialization.json.*

private enum class WorkoutPage(val title: String) {
    Overview("Overview"), History("History"), Exercises("Exercises"),
}

@Composable
internal fun WorkoutScreen(
    store: WorkoutStore,
    state: WorkoutState,
    requestedId: String?,
    onOpenDay: (LocalDate, Int?) -> Unit,
    onOpenTypes: () -> Unit,
    onOpenSettings: () -> Unit,
    onBackToSource: () -> Unit,
) {
    val snapshot = state.snapshot
    var page by rememberSaveable { mutableStateOf(WorkoutPage.Overview) }
    var historyDay by rememberSaveable { mutableStateOf<String?>(null) }
    var historyMonth by rememberSaveable { mutableStateOf<String?>(null) }
    val tabState = rememberSaveableStateHolder()
    var selection by rememberSaveable(requestedId) { mutableStateOf(requestedId) }
    var autoOpened by rememberSaveable(requestedId) { mutableStateOf(requestedId != null) }
    val active = snapshot?.active
    LaunchedEffect(active?.id, autoOpened) {
        if (!autoOpened && active != null) {
            autoOpened = true
            selection = active.id
        }
    }

    var settings by rememberSaveable { mutableStateOf(false) }
    var start by rememberSaveable { mutableStateOf(false) }
    var repeat by rememberSaveable { mutableStateOf<String?>(null) }
    var historical by rememberSaveable { mutableStateOf(false) }
    var pastWorkoutDay by rememberSaveable { mutableStateOf<String?>(null) }
    fun logPast(day: String? = null) {
        pastWorkoutDay = day
        historical = true
    }
    var exerciseDetail by rememberSaveable { mutableStateOf<String?>(null) }
    var compare by rememberSaveable { mutableStateOf<String?>(null) }
    var summary by rememberSaveable { mutableStateOf<String?>(null) }
    val actions = workoutActions(store)
    val selected = snapshot?.workouts?.get(selection)
    val definition = snapshot?.library?.get(exerciseDetail)
    fun browse() {
        autoOpened = true
        selection = null
        exerciseDetail = null
        compare = null
    }
    fun showWorkout(workout: Workout) {
        browse()
        selection = workout.id
    }

    val insets = Modifier.windowInsetsPadding(WindowInsets.safeDrawing)
    fun leaveDetail() {
        when {
            definition != null -> exerciseDetail = null
            requestedId != null && selected?.id == requestedId -> onBackToSource()
            else -> browse()
        }
    }

    if (snapshot == null) {
        Column(insets.padding(16.dp)) {
            WorkoutHeading("Workouts")
            WorkoutSyncNotice(state, store)
            if (!state.offline && state.storageError == null) CircularProgressIndicator()
        }
        return
    }
    if (!snapshot.enabled) {
        Column(insets.padding(16.dp)) {
            WorkoutSyncNotice(state, store)
            if (state.pending > 0) Text("Saving plugin settings…")
            else TextButton(onClick = onOpenSettings) { Text("Open Plugins settings") }
        }
        return
    }
    if (selected != null || definition != null) {
        HideNavigate()
        BackHandler { leaveDetail() }
    }

    Column(Modifier.fillMaxSize().then(insets)) {
        when {
            definition != null && exerciseDetail != null ->
                ExerciseHistory(snapshot, exerciseDetail!!, definition, ::leaveDetail, ::showWorkout)
            selected != null -> WorkoutDetail(snapshot, selected, state, store, actions, ::leaveDetail,
                { onOpenDay(snapshot.day(selected), selected.activity?.takeIf { it > 0 }) },
                { repeat = selected.id; start = true },
                { compare = selected.id },
                { id -> exerciseDetail = id },
                onFinish = { summary = selected.id },
            )
            else -> {
                Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text("Workouts", Modifier.weight(1f).semantics { heading() }, style = TimeboxTheme.type.screenTitle)
                    IconButton(onClick = { settings = true }) { Icon(Icons.Outlined.Settings, "Workout settings") }
                }
                TabRow(selectedTabIndex = page.ordinal, containerColor = TimeboxTheme.colors.bg,
                    contentColor = TimeboxTheme.colors.accent) {
                    WorkoutPage.entries.forEach { item ->
                        Tab(selected = page == item, onClick = { autoOpened = true; page = item }, text = { Text(item.title) },
                            selectedContentColor = TimeboxTheme.colors.accent, unselectedContentColor = TimeboxTheme.colors.onVariant)
                    }
                }
                Column(Modifier.padding(horizontal = 12.dp)) { WorkoutSyncNotice(state, store) }
                tabState.SaveableStateProvider(page.name) {
                    when (page) {
                        WorkoutPage.Overview -> WorkoutOverview(snapshot,
                            onStart = { repeat = null; start = true },
                            onRepeat = { repeat = it.id; start = true },
                            onOpen = ::showWorkout, onLogPast = { logPast() },
                            onDay = {
                                historyDay = it.toString()
                                historyMonth = YearMonth.from(it).toString()
                                page = WorkoutPage.History
                            })
                        WorkoutPage.History -> WorkoutHistory(snapshot,
                            date = historyDay?.let(LocalDate::parse),
                            month = historyMonth?.let(YearMonth::parse) ?: YearMonth.now(snapshot.zone),
                            selectDate = { historyDay = it?.toString() },
                            selectMonth = {
                                historyMonth = it.toString()
                                historyDay = null
                            },
                            addPast = { logPast(historyDay) }, open = ::showWorkout)
                        WorkoutPage.Exercises -> ExerciseBrowser(snapshot, onOpen = { exerciseDetail = it }, actions = actions)
                    }
                }
            }
        }
    }
    if (settings) WorkoutSettingsPane(store, state, { settings = false }, onOpenTypes)
    if (start) WorkoutStartSheet(snapshot, repeat, { start = false }, actions) { id ->
        start = false
        autoOpened = true
        selection = id
    }
    if (historical) HistoricalWorkoutSheet(snapshot, pastWorkoutDay?.let(LocalDate::parse), { historical = false }, actions) {
        historical = false
        autoOpened = true
        selection = it
    }
    val comparison = snapshot.workouts[compare]
    if (comparison != null) WorkoutCompare(snapshot, comparison, { compare = null }, ::showWorkout)
    val finished = snapshot.workouts[summary]
    if (finished != null) WorkoutDetailsSheet(finished, "Workout summary", snapshot.settings.unit, actions, { summary = null })
}

private const val RecentLimit = 5
private val workoutDayLabel = DateTimeFormatter.ofPattern("EEE, d MMM")
private val workoutTimeLabel = DateTimeFormatter.ofPattern("HH:mm")

private data class RecentRecord(val workout: Workout, val exercise: WorkoutExercise)

@Composable
private fun WorkoutOverview(
    snapshot: WorkoutSnapshot,
    onStart: () -> Unit,
    onRepeat: (Workout) -> Unit,
    onOpen: (Workout) -> Unit,
    onLogPast: () -> Unit,
    onDay: (LocalDate) -> Unit,
) {
    val now = workoutNow()
    val today = now.atZone(snapshot.zone).toLocalDate()
    val monday = today.with(TemporalAdjusters.previousOrSame(DayOfWeek.MONDAY))
    val week = snapshot.workouts.values.filter { snapshot.day(it) in monday..monday.plusDays(6) }
    val history = snapshot.history
    val quickRepeats = snapshot.quickRepeats()
    val recentRecords = history.asSequence().flatMap { workout ->
        workout.loggedExercises.asSequence().filter { it.records.isNotEmpty() }.map { RecentRecord(workout, it) }
    }.take(RecentLimit).toList()
    val colors = TimeboxTheme.colors
    LazyColumn(contentPadding = workoutListPadding(), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        item {
            val active = snapshot.active
            if (active == null) {
                WorkoutButton("Start workout", enabled = snapshot.settings.taskTypeIds.isNotEmpty(),
                    modifier = Modifier.fillMaxWidth(), onClick = onStart)
            } else {
                val duration = active.elapsed(now)
                Button(
                    onClick = { onOpen(active) }, modifier = Modifier.fillMaxWidth(),
                    colors = ButtonDefaults.buttonColors(containerColor = colors.done, contentColor = colors.onDone),
                ) {
                    Column(horizontalAlignment = Alignment.CenterHorizontally) {
                        Text("Open ${active.name}", style = TimeboxTheme.type.label)
                        Text("${workoutDuration(duration)} · ${setCountLabel(active.completedSets)}",
                            modifier = Modifier.clearAndSetSemantics {
                                contentDescription = "${elapsedDurationSeconds(duration)}, ${setCountLabel(active.completedSets)}"
                            }, style = TimeboxTheme.type.bodySmall.copy(fontFeatureSettings = "tnum"))
                    }
                }
            }
        }
        item {
            val duration = week.sumOf { it.elapsed(now) }
            val sets = week.sumOf { it.completedSets }
            val totals = listOf(
                WorkoutTotal("Sessions", week.size.toString(), "Sessions, ${week.size}"),
                WorkoutTotal("Duration", workoutDuration(duration), "Duration, ${elapsedDurationSeconds(duration)}"),
                WorkoutTotal("Sets", sets.toString(), setCountLabel(sets)),
            )
            WorkoutCard {
                WorkoutHeading("This week")
                WorkoutTotals(totals)
            }
        }
        item {
            WorkoutWeekHeader()
            CalendarWeek(monday, today, week.groupBy(snapshot::day), choose = onDay)
        }
        if (quickRepeats.isNotEmpty()) {
            item { WorkoutHeading("Quick repeat") }
            items(quickRepeats, key = { "repeat-${it.id}" }) { workout ->
                WorkoutBrowseRow(onClick = { onRepeat(workout) }) {
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        Icon(Icons.Outlined.Replay, "Repeat workout", tint = colors.accent, modifier = Modifier.size(18.dp))
                        Column {
                            Text(workout.name, style = TimeboxTheme.type.label, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            Text(snapshot.exercisePreview(workout), style = TimeboxTheme.type.bodySmall, color = colors.onVariant,
                                maxLines = 2, overflow = TextOverflow.Ellipsis)
                        }
                    }
                }
            }
        }
        if (history.isEmpty()) {
            item {
                WorkoutCard {
                    Text("No workouts in your history yet.", style = TimeboxTheme.type.bodySmall)
                    TextButton(enabled = snapshot.settings.taskTypeIds.isNotEmpty(), onClick = onLogPast) { Text("Log past workout") }
                }
            }
        } else {
            item { WorkoutHeading("Recent workouts") }
            items(history.take(RecentLimit), key = { it.id }) { WorkoutListRow(snapshot, it, open = onOpen) }
        }
        if (recentRecords.isNotEmpty()) {
            item { WorkoutHeading("Recent records") }
            items(recentRecords, key = { "record-${it.workout.id}-${it.exercise.id}" }) { record ->
                WorkoutBrowseRow(onClick = { onOpen(record.workout) }) {
                    Text(snapshot.library[record.exercise.id]?.name ?: record.exercise.id, style = TimeboxTheme.type.label)
                    Text("${record.workout.name} · ${snapshot.day(record.workout).format(workoutDayLabel)}",
                        style = TimeboxTheme.type.bodySmall, color = colors.onVariant)
                    Text(record.exercise.records.joinToString(" · "), style = TimeboxTheme.type.bodySmall, color = colors.done)
                }
            }
        }
    }
}

internal data class WorkoutTotal(val label: String, val value: String, val description: String, val tag: String? = null) {
    fun semantics(modifier: Modifier): Modifier =
        modifier.then(tag?.let { Modifier.testTag(it) } ?: Modifier).clearAndSetSemantics { contentDescription = description }
}

@Composable
internal fun WorkoutTotals(totals: List<WorkoutTotal>, compact: Boolean = false) {
    BoxWithConstraints(Modifier.fillMaxWidth()) {
        if (LocalDensity.current.fontScale > 1.35f || maxWidth < 244.dp) {
            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                totals.forEach { total ->
                    Row(
                        total.semantics(Modifier.fillMaxWidth()),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text(total.label, Modifier.weight(1f), color = TimeboxTheme.colors.onVariant, style = TimeboxTheme.type.bodySmall)
                        Text(total.value, style = TimeboxTheme.type.label.copy(fontFeatureSettings = "tnum"))
                    }
                }
            }
        } else {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                totals.forEach { total ->
                    Column(total.semantics(Modifier.weight(1f))) {
                        Text(total.value, style = TimeboxTheme.type.display.copy(fontSize = if (compact) 19.sp else 24.sp,
                            lineHeight = if (compact) 25.sp else 30.sp, fontFeatureSettings = "tnum"))
                        Text(total.label, color = TimeboxTheme.colors.onVariant, style = TimeboxTheme.type.bodySmall)
                    }
                }
            }
        }
    }
}

internal fun workoutMonthWeeks(month: YearMonth): List<LocalDate> {
    val first = month.atDay(1).with(TemporalAdjusters.previousOrSame(DayOfWeek.MONDAY))
    return generateSequence(first) { it.plusWeeks(1) }.takeWhile { it <= month.atEndOfMonth() }.toList()
}

@Composable
private fun WorkoutHistory(
    snapshot: WorkoutSnapshot,
    date: LocalDate?,
    month: YearMonth,
    selectDate: (LocalDate?) -> Unit,
    selectMonth: (YearMonth) -> Unit,
    addPast: () -> Unit,
    open: (Workout) -> Unit,
) {
    val today = LocalDate.now(snapshot.zone)
    val history = snapshot.history
    val byDate = history.groupBy(snapshot::day)
    val visible = date?.let { byDate[it].orEmpty() } ?: history
    LazyColumn(contentPadding = workoutListPadding(), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        item {
            WorkoutCard {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    IconButton(onClick = { selectMonth(month.minusMonths(1)) }) {
                        Icon(Icons.AutoMirrored.Outlined.KeyboardArrowLeft, "Previous month")
                    }
                    Text(month.atDay(1).format(DateTimeFormatter.ofPattern("MMMM yyyy")),
                        Modifier.weight(1f).semantics { heading() }, style = TimeboxTheme.type.label)
                    IconButton(onClick = { selectMonth(month.plusMonths(1)) }, enabled = month < YearMonth.from(today)) {
                        Icon(Icons.AutoMirrored.Outlined.KeyboardArrowRight, "Next month")
                    }
                }
                Column {
                    WorkoutWeekHeader()
                    workoutMonthWeeks(month).forEach { week ->
                        CalendarWeek(week, today, byDate, selected = date, month = month) { selectDate(it) }
                    }
                }
            }
        }
        item {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    WorkoutHeading(date?.format(workoutDayLabel) ?: "All workouts")
                    Text(workoutCountLabel(visible.size), color = TimeboxTheme.colors.onVariant, style = TimeboxTheme.type.bodySmall)
                }
                if (date != null) TextButton(onClick = { selectDate(null) }) { Text("Show all") }
            }
            TextButton(onClick = addPast, enabled = snapshot.settings.taskTypeIds.isNotEmpty()) { Text("Log past workout") }
        }
        if (visible.isEmpty()) item {
            Text(if (date == null) "No workouts in your history yet." else "No workouts on this date.",
                color = TimeboxTheme.colors.onVariant, style = TimeboxTheme.type.bodySmall)
        }
        items(visible, key = { it.id }) { WorkoutListRow(snapshot, it, expanded = true, open = open) }
    }
}

@Composable
private fun WorkoutWeekHeader() {
    Row(Modifier.fillMaxWidth().clearAndSetSemantics {}) {
        DayOfWeek.entries.forEach { day ->
            Box(Modifier.weight(1f), contentAlignment = Alignment.Center) {
                Text(day.getDisplayName(java.time.format.TextStyle.SHORT, Locale.getDefault()),
                    style = TimeboxTheme.type.bodySmall, color = TimeboxTheme.colors.onVariant, maxLines = 1)
            }
        }
    }
}

@Composable
private fun CalendarWeek(
    first: LocalDate,
    today: LocalDate,
    byDay: Map<LocalDate, List<Workout>>,
    selected: LocalDate? = null,
    month: YearMonth? = null,
    choose: (LocalDate) -> Unit,
) {
    val colors = TimeboxTheme.colors
    val todayShape = TimeboxShapes.cell
    val fullDate = DateTimeFormatter.ofPattern("EEEE, d MMMM yyyy")
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(2.dp)) {
        repeat(7) { index ->
            val day = first.plusDays(index.toLong())
            val inMonth = month == null || YearMonth.from(day) == month
            val count = if (inMonth) byDay[day].orEmpty().size else 0
            val picked = inMonth && day == selected
            val isToday = day == today && inMonth
            val enabled = inMonth && day <= today
            Column(
                Modifier.weight(1f).heightIn(min = 44.dp).clip(todayShape)
                    .background(if (picked) colors.accentTint else Color.Transparent)
                    .then(if (isToday) Modifier.border(1.5.dp, colors.accent, todayShape) else Modifier)
                    .selectable(selected = picked, enabled = enabled, role = Role.Button, onClick = { choose(day) })
                    .semantics {
                        contentDescription = day.format(fullDate) + (if (isToday) ", today" else "") + ", ${workoutCountLabel(count)}"
                    }
                    .padding(vertical = 5.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.Center,
            ) {
                Text(day.dayOfMonth.toString(), Modifier.clearAndSetSemantics {}, style = TimeboxTheme.type.label,
                    color = when {
                        !enabled -> colors.outline
                        isToday || picked -> colors.accent
                        else -> colors.on
                    })
                Spacer(Modifier.height(2.dp))
                Box(Modifier.size(4.dp).background(if (count > 0) colors.done else Color.Transparent, CircleShape))
            }
        }
    }
}

private fun setCountLabel(count: Int) = if (count == 1) "1 set" else "$count sets"
private fun workoutCountLabel(count: Int) = if (count == 1) "1 workout" else "$count workouts"

@Composable
internal fun workoutListPadding() = PaddingValues(start = 12.dp, top = 12.dp, end = 12.dp,
    bottom = 16.dp + LocalNavigationDockInset.current)

@Composable
internal fun WorkoutBrowseRow(
    onClick: () -> Unit,
    trailing: @Composable () -> Unit = {},
    footer: (@Composable ColumnScope.() -> Unit)? = null,
    content: @Composable ColumnScope.() -> Unit,
) {
    Surface(onClick = onClick, modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp),
        shape = TimeboxShapes.card, color = TimeboxTheme.colors.card, contentColor = TimeboxTheme.colors.on) {
        Column(Modifier.padding(horizontal = 12.dp, vertical = 8.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp), content = content)
                trailing()
                Icon(Icons.AutoMirrored.Outlined.KeyboardArrowRight, null, Modifier.size(18.dp), tint = TimeboxTheme.colors.onVariant)
            }
            footer?.invoke(this)
        }
    }
}

@Composable
internal fun WorkoutListRow(snapshot: WorkoutSnapshot, workout: Workout, expanded: Boolean = false, open: (Workout) -> Unit) {
    val training = if (expanded) snapshot.historyTraining(workout) else null
    val reportingStart = workout.startedAt.atZone(snapshot.zone)
    val duration = workout.elapsed(Instant.now())
    val status = when {
        workout.status == "active" -> "In progress"
        workout.status == "detached" -> "Disconnected"
        workout.exercises.isEmpty() -> "Time only"
        else -> null
    }
    val detail = listOfNotNull(reportingStart.format(workoutDayLabel), reportingStart.format(workoutTimeLabel),
        status, "Partial".takeIf { workout.partial }).joinToString(" · ")
    WorkoutBrowseRow(onClick = { open(workout) }, trailing = {
        Column(horizontalAlignment = Alignment.End) {
            Text(workoutDuration(duration), style = TimeboxTheme.type.label.copy(fontFeatureSettings = "tnum"),
                modifier = Modifier.clearAndSetSemantics { contentDescription = elapsedDurationSeconds(duration) })
            Text(setCountLabel(training?.sets ?: workout.completedSets), style = TimeboxTheme.type.bodySmall, color = TimeboxTheme.colors.onVariant)
        }
    }, footer = if (training != null) ({ WorkoutHistoryPreview(training, snapshot.settings.unit) }) else null) {
        Text(workout.name, style = TimeboxTheme.type.label)
        Text(detail, style = TimeboxTheme.type.bodySmall, color = TimeboxTheme.colors.onVariant)
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun WorkoutHistoryPreview(training: HistoryTraining, unit: String) {
    val colors = TimeboxTheme.colors
    val type = TimeboxTheme.type.bodySmall
    if (training.exercises.isNotEmpty()) {
        HorizontalDivider(Modifier.padding(vertical = 6.dp), color = colors.hairline)
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Text("Exercise", Modifier.weight(1.4f), style = type, color = colors.onVariant)
            Text("Top set", Modifier.weight(1f), style = type, color = colors.onVariant)
        }
        training.exercises.forEach { exercise ->
            Row(Modifier.fillMaxWidth().padding(vertical = 2.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("${exercise.count} × ${exercise.name}", Modifier.weight(1.4f), style = type)
                Text(exercise.topSet, Modifier.weight(1f), style = type.copy(fontFeatureSettings = "tnum"))
            }
        }
        if (training.additionalExercises > 0) {
            Text("+${training.additionalExercises} more", style = type, color = colors.onVariant)
        }
    }
    if (training.volume != null || training.records > 0) {
        FlowRow(Modifier.padding(top = 6.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            training.volume?.let { Text("${workoutNumber(it)} $unit volume", style = type, color = colors.onVariant) }
            if (training.records > 0) {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                    Icon(Icons.Outlined.EmojiEvents, null, Modifier.size(14.dp), tint = colors.done)
                    Text(if (training.records == 1) "1 record" else "${training.records} records", style = type, color = colors.done)
                }
            }
        }
    }
}

@Composable
internal fun WorkoutBack(onClick: () -> Unit) {
    IconButton(onClick = onClick) { Icon(Icons.AutoMirrored.Outlined.ArrowBack, "Back") }
}

@Composable
private fun WorkoutStartSheet(
    snapshot: WorkoutSnapshot, repeatId: String?, close: () -> Unit, action: WorkoutAction, opened: (String) -> Unit,
) {
    var repeat by remember(repeatId) { mutableStateOf(snapshot.workouts[repeatId]?.takeIf { it.canRepeat }) }
    var name by remember(repeatId) { mutableStateOf(snapshot.workouts[repeatId]?.name.orEmpty()) }
    var resume by remember { mutableStateOf<Workout?>(null) }
    var plan by remember { mutableStateOf<WorkoutPlan?>(null) }
    var typeId by remember { mutableStateOf(snapshot.settings.taskTypeIds.firstOrNull()) }
    var confirm by remember { mutableStateOf(false) }
    val matchingTypes = snapshot.types.filter { it.id in snapshot.settings.taskTypeIds }
    fun send() {
        val fields = buildJsonObject {
            put("name", name.trim().ifBlank { "Workout" })
            typeId?.let { put("task_type_id", it) }
            plan?.let { put("planned_block_id", it.id) }
            resume?.let { put("resume", it.id) }
            repeat?.let { put("repeat", it.id) }
            put("expected_current", snapshot.current?.let(::JsonPrimitive) ?: JsonNull)
        }
        val reopen = resume?.id
        action.send("start", fields) { opened(reopen ?: it) }
    }
    WorkoutSheet("Start workout", close, footer = {
        WorkoutButton(if (resume != null) "Resume workout" else "Start workout", name.length <= 100 && typeId != null, recorded = true,
            onClick = { if (snapshot.current != null && snapshot.active?.activity != snapshot.current) confirm = true else send() })
    }) {
        WorkoutInput("Workout name", name, { name = it; resume = null })
        Column {
            snapshot.settings.names.forEach { shortcut ->
                TextButton(onClick = { name = shortcut; repeat = null; resume = null; plan = null }) { Text(shortcut) }
            }
            TextButton(onClick = { name = ""; repeat = null; resume = null; plan = null }) { Text("Empty workout") }
        }
        WorkoutChoiceMenu(matchingTypes.find { it.id == typeId }?.name ?: "Task Type", matchingTypes, { it.name }) {
            typeId = it.id; plan = null; resume = null
        }
        if (snapshot.plans.isNotEmpty()) WorkoutChoiceMenu(plan?.name ?: "Use planned workout", snapshot.plans, { it.name }) {
            plan = it; typeId = it.taskTypeId; name = it.name; resume = null; repeat = null
        }
        val repeats = snapshot.history.filter { it.canRepeat }
        if (repeats.isNotEmpty()) WorkoutChoiceMenu(repeat?.let { "Repeat ${it.name}" } ?: "Repeat workout",
            repeats, { "${it.name} · ${snapshot.day(it)}" }) {
            repeat = it; resume = null; plan = null; name = it.name
        }
        val resumable = snapshot.history.filter { it.resumable }
        if (resumable.isNotEmpty()) WorkoutChoiceMenu(resume?.let { "Resume ${it.name}" } ?: "Resume interrupted workout",
            resumable, { "${it.name} · ${snapshot.day(it)}" }) {
            resume = it; plan = null; repeat = null; name = it.name; typeId = it.taskTypeId ?: typeId
        }
    }
    if (confirm) TimeboxDialog("Switch to workout?", "This stops the current timer and starts recording the workout.",
        { confirm = false }, SheetPrimary.Action("Switch to workout") { confirm = false; send() })
}
