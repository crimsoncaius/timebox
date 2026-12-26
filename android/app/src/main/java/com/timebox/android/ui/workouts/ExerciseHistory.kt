package com.timebox.android.ui.workouts

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.gestures.animateScrollBy
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.Search
import androidx.compose.material.icons.outlined.Tune
import androidx.compose.material.icons.automirrored.outlined.KeyboardArrowRight
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import com.timebox.android.data.workouts.*
import com.timebox.android.ui.components.SheetSegmented
import com.timebox.android.ui.theme.TimeboxShapes
import com.timebox.android.ui.theme.TimeboxTheme
import java.time.DayOfWeek
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.time.temporal.TemporalAdjusters
import kotlinx.serialization.json.*

internal enum class ExerciseOrder(val label: String) {
    All("All"), Recent("Recent"), Frequent("Frequent"),
}

internal data class ExerciseFilters(
    val query: String = "", val equipment: String? = null, val muscle: String? = null,
    val order: ExerciseOrder = ExerciseOrder.All,
) {
    val activeCount get() = listOfNotNull(equipment, muscle).size
}

internal data class ExerciseLibraryRow(
    val id: String,
    val definition: ExerciseDefinition,
    val latest: Workout? = null,
    val uses: Int = 0,
)

internal fun WorkoutSnapshot.searchExercises(filters: ExerciseFilters): List<ExerciseLibraryRow> {
    val used = history.flatMap { session -> session.loggedExercises.map { it.id to session } }
        .groupBy({ it.first }, { it.second })
    val query = filters.query.trim()
    val matching = library.mapNotNull { (id, exercise) ->
        if ((filters.equipment != null && filters.equipment != exercise.equipment) ||
            (filters.muscle != null && filters.muscle != exercise.muscle) ||
            (filters.order != ExerciseOrder.All && id !in used) ||
            (query.isNotEmpty() && !(listOf(exercise.name) + exercise.aliases).any { it.contains(query, ignoreCase = true) })) {
            null
        } else {
            val sessions = used[id].orEmpty()
            ExerciseLibraryRow(id, exercise, sessions.firstOrNull(), sessions.size)
        }
    }.sortedBy { it.definition.name.lowercase() }
    return when (filters.order) {
        ExerciseOrder.All -> matching
        ExerciseOrder.Recent -> matching.sortedByDescending { it.latest?.startedAt }
        ExerciseOrder.Frequent -> matching.sortedWith(compareByDescending<ExerciseLibraryRow> { it.uses }
            .thenByDescending { it.latest?.startedAt })
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun ExerciseFilterRows(snapshot: WorkoutSnapshot, filters: ExerciseFilters, apply: (ExerciseFilters) -> Unit) {
    WorkoutInput("Search exercises", filters.query, { apply(filters.copy(query = it)) })
    val equipment = listOf("All equipment") + snapshot.library.values.map { it.equipment }.filter { it.isNotBlank() }.distinct().sorted()
    val muscles = listOf("All muscles") + snapshot.library.values.map { it.muscle }.filter { it.isNotBlank() }.distinct().sorted()
    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        WorkoutChoiceMenu(filters.order.label, ExerciseOrder.entries, { it.label }) { apply(filters.copy(order = it)) }
        WorkoutChoiceMenu(filters.equipment ?: equipment.first(), equipment, { it }) {
            apply(filters.copy(equipment = it.takeUnless { value -> value == equipment.first() }))
        }
        WorkoutChoiceMenu(filters.muscle ?: muscles.first(), muscles, { it }) {
            apply(filters.copy(muscle = it.takeUnless { value -> value == muscles.first() }))
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun ExerciseBrowser(snapshot: WorkoutSnapshot, onOpen: (String) -> Unit, actions: WorkoutAction) {
    var query by rememberSaveable { mutableStateOf("") }
    var order by rememberSaveable { mutableStateOf(ExerciseOrder.All) }
    var equipment by rememberSaveable { mutableStateOf<String?>(null) }
    var muscle by rememberSaveable { mutableStateOf<String?>(null) }
    var creating by rememberSaveable { mutableStateOf(false) }
    var filtering by rememberSaveable { mutableStateOf(false) }
    val filters = ExerciseFilters(query, equipment, muscle, order)
    val rows = remember(snapshot, filters) { snapshot.searchExercises(filters) }
    val muted = TimeboxTheme.colors.onVariant
    LazyColumn(contentPadding = workoutListPadding(), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        item {
            OutlinedTextField(
                value = query, onValueChange = { query = it }, label = { Text("Search exercises") },
                modifier = Modifier.fillMaxWidth(), singleLine = true, shape = TimeboxShapes.field,
                leadingIcon = { Icon(Icons.Outlined.Search, null) },
                trailingIcon = if (query.isNotEmpty()) ({
                    IconButton(onClick = { query = "" }) { Icon(Icons.Outlined.Close, "Clear search") }
                }) else null,
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
            )
        }
        item {
            SheetSegmented(ExerciseOrder.entries.map { it.label }, order.ordinal, { order = ExerciseOrder.entries[it] })
            FlowRow(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                TextButton(onClick = { creating = true }) { Text("Create exercise", color = TimeboxTheme.colors.accent) }
                TextButton(onClick = { filtering = true }) {
                    Icon(Icons.Outlined.Tune, null, Modifier.size(18.dp))
                    Spacer(Modifier.width(4.dp))
                    Text(if (filters.activeCount == 0) "Filters" else "Filters (${filters.activeCount})")
                }
                if (filters.activeCount > 0) {
                    TextButton(onClick = { equipment = null; muscle = null }) { Text("Clear filters") }
                }
            }
        }
        if (rows.isEmpty()) item {
            val text = when {
                query.isNotBlank() || filters.activeCount > 0 -> "No matching exercises."
                order != ExerciseOrder.All -> "Log a workout to see the exercises you use."
                else -> "Create an exercise to add it to your library."
            }
            Text(text, style = TimeboxTheme.type.bodySmall, color = muted)
        }
        items(rows, key = { it.id }) { row ->
            val definition = row.definition
            WorkoutBrowseRow(onClick = { onOpen(row.id) }) {
                Text(definition.name, style = TimeboxTheme.type.label)
                val details = listOf(definition.equipment, definition.muscle).filter { it.isNotBlank() }.joinToString(" · ")
                if (details.isNotEmpty()) Text(details, style = TimeboxTheme.type.bodySmall, color = muted)
                row.latest?.let { latest ->
                    val usage = if (order == ExerciseOrder.Frequent) {
                        if (row.uses == 1) "1 session" else "${row.uses} sessions"
                    } else {
                        "Last used ${snapshot.day(latest).format(DateTimeFormatter.ofPattern("d MMM yyyy"))}"
                    }
                    Text(usage, style = TimeboxTheme.type.bodySmall, color = muted)
                }
            }
        }
    }
    if (filtering) ExerciseFiltersSheet(snapshot, equipment, muscle, close = { filtering = false }) { nextEquipment, nextMuscle ->
        equipment = nextEquipment
        muscle = nextMuscle
        filtering = false
    }
    if (creating) CustomExerciseSheet { definition ->
        if (definition == null) creating = false else actions.send("create",
            mapOf("custom" to workoutJson.encodeToJsonElement(ExerciseDefinition.serializer(), definition))) {
            creating = false
            onOpen(it)
        }
    }
}

@Composable
private fun ExerciseFiltersSheet(
    snapshot: WorkoutSnapshot,
    equipment: String?,
    muscle: String?,
    close: () -> Unit,
    apply: (String?, String?) -> Unit,
) {
    var selectedEquipment by rememberSaveable { mutableStateOf(equipment) }
    var selectedMuscle by rememberSaveable { mutableStateOf(muscle) }
    val equipmentOptions = listOf(null) + snapshot.library.values.map { it.equipment }.filter { it.isNotBlank() }.distinct().sorted()
    val muscleOptions = listOf(null) + snapshot.library.values.map { it.muscle }.filter { it.isNotBlank() }.distinct().sorted()
    WorkoutSheet("Filters", close, footer = {
        WorkoutButton("Apply filters", onClick = { apply(selectedEquipment, selectedMuscle) })
    }) {
        Text("Equipment", style = TimeboxTheme.type.label)
        WorkoutChoiceMenu(selectedEquipment ?: "All equipment", equipmentOptions, { it ?: "All equipment" }) { selectedEquipment = it }
        Text("Muscle", style = TimeboxTheme.type.label)
        WorkoutChoiceMenu(selectedMuscle ?: "All muscles", muscleOptions, { it ?: "All muscles" }) { selectedMuscle = it }
    }
}

@Composable
internal fun ExercisePicker(snapshot: WorkoutSnapshot, workout: Workout, actions: WorkoutAction, add: (List<String>) -> Unit) {
    var filters by remember { mutableStateOf(ExerciseFilters()) }
    var selected by remember { mutableStateOf(emptySet<String>()) }
    var creating by remember { mutableStateOf(false) }
    val added = workout.exercises.map { it.id }.toSet()
    val fromPrevious = snapshot.history.firstOrNull {
        it.id != workout.id && it.status == "finished" && it.name.equals(workout.name, ignoreCase = true) && it.canRepeat
    }?.loggedExercises.orEmpty().map { it.id }.filterNot { it in added }
    ExerciseFilterRows(snapshot, filters) { filters = it }
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        WorkoutButton("Add ${selected.size} exercises", selected.isNotEmpty()) { add(selected.toList()) }
        TextButton(onClick = { creating = true }) { Text("Create exercise") }
    }
    if (fromPrevious.isNotEmpty() && filters == ExerciseFilters()) {
        WorkoutHeading("From previous ${workout.name}")
        fromPrevious.forEach { id ->
            snapshot.library[id]?.let { definition ->
                WorkoutToggle(definition.name, id in selected) { selected = if (it) selected + id else selected - id }
            }
        }
    }
    val rows = snapshot.searchExercises(filters).filterNot { it.id in added || (filters == ExerciseFilters() && it.id in fromPrevious) }
    rows.forEach { (id, exercise) ->
        WorkoutToggle("${exercise.name} · ${exercise.equipment}", id in selected) { selected = if (it) selected + id else selected - id }
    }
    if (rows.isEmpty() && fromPrevious.isEmpty()) Text("No matching exercises.", style = TimeboxTheme.type.bodySmall)
    if (creating) CustomExerciseSheet { definition ->
        if (definition == null) creating = false else actions.send("create",
            mapOf("custom" to workoutJson.encodeToJsonElement(ExerciseDefinition.serializer(), definition))) {
            creating = false
            selected = selected + it
        }
    }
}

@Composable
private fun CustomExerciseSheet(close: (ExerciseDefinition?) -> Unit) {
    var name by remember { mutableStateOf("") }
    var equipment by remember { mutableStateOf("") }
    var muscle by remember { mutableStateOf("") }
    var mode by remember { mutableStateOf("total") }
    var aliases by remember { mutableStateOf("") }
    val synonyms = aliases.split(',').map { it.trim() }.filter { it.isNotBlank() }
    WorkoutSheet("Create exercise", { close(null) }, footer = {
        WorkoutButton("Create exercise", name.isNotBlank() && name.length <= 100 &&
            equipment.isNotBlank() && equipment.length <= 80 && muscle.length <= 80 && synonyms.size <= 20) {
            close(ExerciseDefinition(name.trim(), equipment.trim(), muscle.trim(), mode, synonyms))
        }
    }) {
        WorkoutInput("Exercise name", name, { name = it })
        WorkoutInput("Equipment", equipment, { equipment = it })
        WorkoutInput("Muscle group", muscle, { muscle = it })
        WorkoutChoiceMenu("Measurement · $mode", listOf("total", "per hand", "added", "assisted", "bodyweight", "seconds", "unilateral"),
            { it }) { mode = it }
        WorkoutInput("Search aliases (comma separated)", aliases, { aliases = it })
    }
}

internal enum class ExerciseChart(val label: String, val bars: Boolean = false) {
    Max("Max load"), Estimate("Estimated 1RM"), AtWeight("Reps at weight"),
    Duration("Duration", true), Volume("Volume", true), Reps("Reps", true), Sets("Sets", true), Frequency("Frequency", true);

    companion object {
        fun forMode(mode: String): List<ExerciseChart> = when (mode) {
            "seconds" -> listOf(Duration, Sets, Frequency)
            "bodyweight" -> listOf(Reps, Sets, Frequency)
            "assisted" -> listOf(AtWeight, Reps, Sets, Frequency)
            "added" -> listOf(Max, AtWeight, Reps, Sets, Frequency)
            else -> listOf(Max, Estimate, AtWeight, Volume, Reps, Sets, Frequency)
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun ExerciseHistory(
    snapshot: WorkoutSnapshot, exerciseId: String, definition: ExerciseDefinition, back: () -> Unit, open: (Workout) -> Unit,
) {
    var months by rememberSaveable(exerciseId) { mutableIntStateOf(3) }
    val charts = ExerciseChart.forMode(definition.mode)
    var selectedChart by rememberSaveable(exerciseId) { mutableStateOf(charts.first()) }
    val chart = selectedChart.takeIf { it in charts } ?: charts.first()
    var weight by rememberSaveable(exerciseId) { mutableStateOf<String?>(null) }
    val today = LocalDate.now(snapshot.zone)
    val entries = snapshot.exerciseHistory(exerciseId).filter { (workout, _) ->
        months == 0 || snapshot.day(workout) >= today.minusMonths(months.toLong())
    }
    val weights = entries.flatMap { (_, row) -> row.metrics.best.keys }.distinct().sortedBy { it.toDoubleOrNull() }
    val chosenWeight = weight?.takeIf { it in weights } ?: weights.lastOrNull()
    val points = if (chart == ExerciseChart.Frequency) snapshot.weeklyFrequency(entries.map { it.first })
        .map { week -> ChartPoint(week.latest, week.count.toDouble(), week.start) }
    else entries.mapNotNull { (workout, row) ->
        val metrics = row.metrics
        val value = when (chart) {
            ExerciseChart.Max -> metrics.max
            ExerciseChart.Estimate -> metrics.oneRM
            ExerciseChart.AtWeight -> metrics.best[chosenWeight]?.toDouble()
            ExerciseChart.Duration -> metrics.seconds.toDouble().takeIf { it > 0 }
            ExerciseChart.Volume -> metrics.volume
            ExerciseChart.Reps -> metrics.reps.toDouble()
            ExerciseChart.Sets -> metrics.count.toDouble()
            ExerciseChart.Frequency -> null
        }
        value?.let { ChartPoint(workout, it) }
    }
    var baseline by rememberSaveable(exerciseId) { mutableStateOf<String?>(null) }
    Column {
        Row(verticalAlignment = Alignment.CenterVertically) {
            WorkoutBack(back)
            Text(definition.name, style = TimeboxTheme.type.screenTitle)
        }
        LazyColumn(contentPadding = workoutListPadding(), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            item {
                WorkoutCard {
                    SheetSegmented(
                        options = listOf("1M", "3M", "6M", "1Y", "All"),
                        selectedIndex = chartPeriods.indexOf(months),
                        onSelect = { months = chartPeriods[it] },
                        modifier = Modifier.semantics { contentDescription = "Chart period" },
                    )
                    ChartMeasureChips(charts, chart) { selectedChart = it }
                    if (chart == ExerciseChart.AtWeight && chosenWeight != null) {
                        WorkoutChoiceMenu("$chosenWeight ${snapshot.settings.unit}", weights, { "$it ${snapshot.settings.unit}" }) { weight = it }
                    }
                    if (points.isEmpty()) Text("No recorded values for this measure in this range.", style = TimeboxTheme.type.bodySmall)
                    else {
                        WorkoutChart(snapshot, points.reversed(), chart, open)
                    }
                }
            }
            item { WorkoutHeading("Records") }
            val records = entries.filter { it.second.records.isNotEmpty() }
            if (records.isEmpty()) item { Text("No records in this range.", style = TimeboxTheme.type.bodySmall) }
            items(records, key = { "record-${it.first.id}" }) { (workout, row) ->
                TextButton(onClick = { open(workout) }) {
                    Text("${snapshot.day(workout)} · ${row.records.joinToString(" · ")}" + if (workout.partial) " · Partial" else "")
                }
            }
            item { WorkoutHeading("Exercise history") }
            if (entries.isEmpty()) item {
                Text("No recorded sets in this range.", style = TimeboxTheme.type.bodySmall, color = TimeboxTheme.colors.onVariant)
            }
            val previous = entries.firstOrNull { it.first.id == baseline }
            items(entries, key = { it.first.id }) { (workout, row) ->
                WorkoutCard {
                    TextButton(onClick = { open(workout) }) {
                        Text("${snapshot.day(workout)} · ${workout.name}" + if (workout.partial) " · Partial" else "")
                    }
                    row.sets.forEach { Text(it.display(definition.mode), style = TimeboxTheme.type.bodySmall) }
                    Text(row.metrics.description(snapshot.settings.unit), style = TimeboxTheme.type.bodySmall)
                    val difference = previous?.takeIf { it.first.id != workout.id }?.let { compareMetrics(row.metrics, it.second.metrics, snapshot.settings.unit) }
                    if (!difference.isNullOrEmpty()) Text(difference, color = TimeboxTheme.colors.accent, style = TimeboxTheme.type.bodySmall)
                    TextButton(onClick = { baseline = workout.id.takeUnless { it == baseline } }) {
                        Text(if (workout.id == baseline) "Clear comparison" else "Compare with this workout")
                    }
                }
            }
        }
    }
}

internal data class WorkoutFrequencyWeek(val start: LocalDate, val latest: Workout, val count: Int)

internal fun WorkoutSnapshot.weeklyFrequency(sessions: List<Workout>): List<WorkoutFrequencyWeek> =
    sessions.groupBy { day(it).with(TemporalAdjusters.previousOrSame(DayOfWeek.MONDAY)) }
        .map { (week, workouts) -> WorkoutFrequencyWeek(week, workouts.maxBy { it.startedAt }, workouts.size) }
        .sortedByDescending { it.start }

private data class ChartPoint(val workout: Workout, val value: Double, val week: LocalDate? = null)

@Composable
private fun ChartMeasureChips(charts: List<ExerciseChart>, selected: ExerciseChart, onSelect: (ExerciseChart) -> Unit) {
    val scroll = rememberLazyListState()
    val colors = TimeboxTheme.colors
    LaunchedEffect(charts, selected) {
        val index = charts.indexOf(selected)
        if (index < 0) return@LaunchedEffect
        val layout = scroll.layoutInfo
        val chip = layout.visibleItemsInfo.firstOrNull { it.index == index }
        if (chip == null) {
            scroll.animateScrollToItem(index)
        } else {
            val start = chip.offset
            val end = start + chip.size
            val distance = when {
                start < layout.viewportStartOffset -> start - layout.viewportStartOffset
                end > layout.viewportEndOffset -> end - layout.viewportEndOffset
                else -> 0
            }
            if (distance != 0) scroll.animateScrollBy(distance.toFloat())
        }
    }
    LazyRow(Modifier.fillMaxWidth(), state = scroll, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        items(charts, key = { it.name }) { chart ->
            val active = chart == selected
            FilterChip(selected = active, onClick = { onSelect(chart) },
                label = { Text(chart.label, style = TimeboxTheme.type.bodySmall) },
                shape = TimeboxShapes.chip,
                border = BorderStroke(1.dp, if (active) colors.accentBorder else colors.outlineVariant),
                colors = FilterChipDefaults.filterChipColors(selectedContainerColor = colors.accentTint,
                    selectedLabelColor = colors.accent, labelColor = colors.onVariant))
        }
    }
}

private val chartPeriods = listOf(1, 3, 6, 12, 0)

private fun ExerciseChart.unit(value: Double, weightUnit: String) = when (this) {
    ExerciseChart.Frequency -> if (value == 1.0) "workout" else "workouts"
    ExerciseChart.AtWeight, ExerciseChart.Reps -> if (value == 1.0) "rep" else "reps"
    ExerciseChart.Sets -> if (value == 1.0) "set" else "sets"
    ExerciseChart.Duration -> "s"
    else -> weightUnit
}

@Composable
private fun WorkoutChart(snapshot: WorkoutSnapshot, points: List<ChartPoint>, chart: ExerciseChart, open: (Workout) -> Unit) {
    val color = TimeboxTheme.colors.done
    val guide = TimeboxTheme.colors.outlineVariant
    val marker = TimeboxTheme.colors.accent
    var selected by remember(points, chart) { mutableIntStateOf(points.lastIndex) }
    val dateFormat = DateTimeFormatter.ofPattern("d MMM yyyy")
    fun date(point: ChartPoint) = point.week ?: snapshot.day(point.workout)
    fun label(point: ChartPoint): String {
        val prefix = if (chart == ExerciseChart.Frequency) "Week of " else ""
        val unit = chart.unit(point.value, snapshot.settings.unit)
        return "$prefix${date(point).format(dateFormat)} · ${workoutNumber(point.value)} $unit"
    }
    val maximum = points.maxOf { it.value }.coerceAtLeast(1.0)
    Canvas(Modifier.fillMaxWidth().height(164.dp).semantics {
        contentDescription = "${chart.label} chart. " + points.joinToString(", ", transform = ::label)
    }.pointerInput(points, chart) {
        detectTapGestures { point ->
            selected = (point.x / size.width * points.size).toInt().coerceIn(points.indices)
        }
    }) {
        val column = size.width / points.size
        val bottom = size.height - 8.dp.toPx()
        val top = 8.dp.toPx()
        drawLine(guide, Offset(0f, bottom), Offset(size.width, bottom), 1.dp.toPx())
        var previous: Offset? = null
        points.forEachIndexed { index, point ->
            val center = column * (index + .5f)
            val y = bottom - (point.value / maximum).toFloat() * (bottom - top)
            if (chart.bars) {
                drawRect(color, topLeft = Offset(center - column * .3f, y),
                    size = Size(column * .6f, (bottom - y).coerceAtLeast(1f)))
            } else {
                val dot = Offset(center, y)
                previous?.let { drawLine(color, it, dot, 2.dp.toPx()) }
                drawCircle(color, 4.dp.toPx(), dot)
                previous = dot
            }
            if (index == selected) drawLine(marker, Offset(center, top), Offset(center, bottom), 1.dp.toPx())
        }
    }
    ChartDateLabels(date(points.first()), date(points.last()))
    val point = points[selected]
    val previous = points.getOrNull(selected - 1)
    val change = workoutChartChange(point.value, previous?.value) { chart.unit(it, snapshot.settings.unit) }
    TextButton(onClick = { open(point.workout) }) {
        Column(Modifier.weight(1f)) {
            Text(label(point))
            if (change != null) Text(change, style = TimeboxTheme.type.bodySmall, color = TimeboxTheme.colors.onVariant)
        }
        Icon(Icons.AutoMirrored.Outlined.KeyboardArrowRight, "Open workout", tint = marker, modifier = Modifier.size(18.dp))
    }
}

@Composable
private fun ChartDateLabels(first: LocalDate, last: LocalDate) {
    val format = DateTimeFormatter.ofPattern(if (first.year == last.year) "d MMM" else "d MMM yy")
    val color = TimeboxTheme.colors.onVariant
    val type = TimeboxTheme.type.bodySmall
    Row(Modifier.fillMaxWidth().clearAndSetSemantics {}, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        if (first == last) {
            Text(first.format(format), Modifier.weight(1f), style = type, color = color, textAlign = TextAlign.Center)
        } else {
            Text(first.format(format), Modifier.weight(1f), style = type, color = color)
            Text(last.format(format), Modifier.weight(1f), style = type, color = color, textAlign = TextAlign.End)
        }
    }
}

internal fun compareMetrics(current: WorkoutMetrics, baseline: WorkoutMetrics, unit: String): String {
    fun signed(value: Double) = (if (value >= 0) "+" else "−") + workoutNumber(kotlin.math.abs(value))
    return buildList {
        add("${signed((current.reps - baseline.reps).toDouble())} reps")
        add("${signed((current.count - baseline.count).toDouble())} sets")
        if (current.volume != null && baseline.volume != null) add("${signed(current.volume - baseline.volume)} $unit volume")
        if (current.max != null && baseline.max != null) add("${signed(current.max - baseline.max)} $unit max")
        if (current.seconds > 0 || baseline.seconds > 0) add("${signed((current.seconds - baseline.seconds).toDouble())} s")
    }.joinToString(" · ")
}

@Composable
internal fun WorkoutCompare(snapshot: WorkoutSnapshot, workout: Workout, close: () -> Unit, open: (Workout) -> Unit) {
    val candidates = snapshot.history.filter { it.id != workout.id }
    var baselineId by rememberSaveable(workout.id) {
        mutableStateOf((candidates.firstOrNull { it.name == workout.name } ?: candidates.firstOrNull())?.id)
    }
    val baseline = snapshot.workouts[baselineId]
    WorkoutSheet("Compare workouts", close) {
        Text("${workout.name} · ${snapshot.day(workout)}", style = TimeboxTheme.type.label)
        if (candidates.isEmpty()) Text("Log another workout to compare.", style = TimeboxTheme.type.bodySmall)
        else WorkoutChoiceMenu(baseline?.let { "${it.name} · ${snapshot.day(it)}" } ?: "Choose workout", candidates,
            { "${it.name} · ${snapshot.day(it)}" }) { baselineId = it.id }
        if (baseline != null) {
            val baselineRows = baseline.exercises.associateBy { it.id }
            val currentRows = workout.exercises.associateBy { it.id }
            currentRows.filterKeys { it in baselineRows }.forEach { (id, current) ->
                val before = baselineRows.getValue(id)
                val definition = snapshot.library[id]
                WorkoutCard {
                    WorkoutHeading(definition?.name ?: id)
                    Text("Current · ${current.metrics.description(snapshot.settings.unit)}", style = TimeboxTheme.type.bodySmall)
                    Text(current.sets.joinToString(" | ") { it.display(definition?.mode ?: "total") }, style = TimeboxTheme.type.bodySmall)
                    Text("Previous · ${before.metrics.description(snapshot.settings.unit)}", style = TimeboxTheme.type.bodySmall)
                    Text(before.sets.joinToString(" | ") { it.display(definition?.mode ?: "total") }, style = TimeboxTheme.type.bodySmall)
                    Text(compareMetrics(current.metrics, before.metrics, snapshot.settings.unit), color = TimeboxTheme.colors.accent, style = TimeboxTheme.type.label)
                }
            }
            val unmatched = (currentRows.keys - baselineRows.keys) + (baselineRows.keys - currentRows.keys)
            if (unmatched.isNotEmpty()) WorkoutHeading("Exercises in one workout")
            unmatched.forEach { id ->
                val row = currentRows[id] ?: baselineRows.getValue(id)
                Text("${snapshot.library[id]?.name ?: id} · ${if (id in currentRows) "Current" else "Previous"} · ${row.metrics.description(snapshot.settings.unit)}",
                    style = TimeboxTheme.type.bodySmall)
            }
            TextButton(onClick = { close(); open(baseline) }) { Text("Open compared workout") }
        }
    }
}
