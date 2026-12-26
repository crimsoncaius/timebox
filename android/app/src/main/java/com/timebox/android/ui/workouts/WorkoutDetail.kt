package com.timebox.android.ui.workouts

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.Undo
import androidx.compose.material.icons.outlined.Add
import androidx.compose.material.icons.outlined.CheckCircle
import androidx.compose.material.icons.outlined.ChevronRight
import androidx.compose.material.icons.outlined.ExpandMore
import androidx.compose.material.icons.outlined.Remove
import androidx.compose.material.icons.outlined.Schedule
import androidx.compose.material.icons.outlined.Timer
import androidx.compose.material.icons.outlined.MoreVert
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.timebox.android.data.workouts.*
import com.timebox.android.ui.elapsedDurationSeconds
import com.timebox.android.ui.components.DialogTone
import com.timebox.android.ui.components.SheetPrimary
import com.timebox.android.ui.components.TimeboxDialog
import com.timebox.android.ui.theme.TimeboxTheme
import java.math.BigDecimal
import java.math.RoundingMode
import java.time.Instant
import java.time.LocalDate
import java.time.LocalTime
import java.time.format.DateTimeFormatter
import java.util.UUID
import kotlinx.coroutines.launch
import kotlinx.serialization.json.*

@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun WorkoutDetail(
    snapshot: WorkoutSnapshot, workout: Workout, state: WorkoutState, store: WorkoutStore, action: WorkoutAction,
    back: () -> Unit, openDay: () -> Unit, repeat: () -> Unit, compare: () -> Unit,
    openExercise: (String) -> Unit, onFinish: () -> Unit,
) {
    val now = workoutNow()
    val active = workout.status == "active"
    val scope = rememberCoroutineScope()
    var adding by rememberSaveable(workout.id) { mutableStateOf(false) }
    var menu by remember { mutableStateOf(false) }
    var details by rememberSaveable(workout.id) { mutableStateOf(false) }
    // The version listed in the dialog. A sync underneath must not widen what gets deleted.
    var discard by remember(workout.id) { mutableStateOf<WorkoutSnapshot?>(null) }
    var deleteTime by remember { mutableStateOf(false) }
    var recovery by rememberSaveable(workout.id) { mutableStateOf(false) }
    var merge by remember { mutableStateOf(false) }
    var startRest by remember { mutableStateOf(false) }
    var undo by remember(workout.id) { mutableStateOf<Pair<String, WorkoutSet>?>(null) }
    val otherActive = snapshot.active?.takeIf { it.id != workout.id && workout.resumable }
    fun change(name: String, extra: Map<String, JsonElement> = emptyMap(), seen: WorkoutSnapshot? = null, onSaved: (String) -> Unit = {}) =
        action.send(name, extra + ("workout" to JsonPrimitive(workout.id)), seen, onSaved)

    Column(Modifier.fillMaxSize()) {
        Surface(color = TimeboxTheme.colors.raised) {
            Column(Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 4.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    WorkoutBack(back)
                    Text(workout.name, Modifier.weight(1f).padding(horizontal = 4.dp),
                        style = TimeboxTheme.type.screenTitle, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    Box {
                        IconButton(onClick = { menu = true }) { Icon(Icons.Outlined.MoreVert, "Workout actions") }
                        DropdownMenu(menu, onDismissRequest = { menu = false }) {
                            DropdownMenuItem(text = { Text("Edit workout details") }, onClick = { menu = false; details = true })
                            if (workout.activity != null) DropdownMenuItem(text = { Text("Open linked day") }, onClick = { menu = false; openDay() })
                            if (!active) {
                                if (workout.canRepeat) {
                                    DropdownMenuItem(text = { Text("Repeat workout") }, onClick = { menu = false; repeat() })
                                }
                                DropdownMenuItem(text = { Text("Compare workouts") }, onClick = { menu = false; compare() })
                            }
                            if (workout.status == "detached") DropdownMenuItem(text = { Text("Reconnect workout") }, onClick = { menu = false; recovery = true })
                            if (otherActive != null) DropdownMenuItem(text = { Text("Merge with active workout") }, onClick = { menu = false; merge = true })
                            DropdownMenuItem(text = { Text("Discard workout", color = TimeboxTheme.colors.error) },
                                onClick = { menu = false; deleteTime = false; discard = snapshot })
                        }
                    }
                }
                Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                    val statusColor = if (active) TimeboxTheme.colors.done else TimeboxTheme.colors.onVariant
                    if (active) Icon(Icons.Outlined.Schedule, null, Modifier.size(18.dp), tint = statusColor)
                    Text(if (active) "In progress" else snapshot.day(workout).format(DateTimeFormatter.ofPattern("EEE, d MMM yyyy")),
                        modifier = Modifier.weight(1f).padding(start = if (active) 8.dp else 0.dp),
                        style = TimeboxTheme.type.label, color = statusColor)
                }
                Column(Modifier.padding(start = 8.dp, end = 8.dp, bottom = 6.dp)) {
                    WorkoutSessionTotals(workout, snapshot.settings.unit, now, elapsedTag = "workoutElapsed")
                }
            }
        }
        Column(Modifier.padding(horizontal = 12.dp)) { WorkoutSyncNotice(state, store) }
        LazyColumn(Modifier.weight(1f), contentPadding = PaddingValues(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            if (workout.notes.isNotEmpty() || workout.partial || workout.status == "detached") item {
                WorkoutCard {
                    if (workout.partial) Text("Partial workout", style = TimeboxTheme.type.bodySmall)
                    if (workout.notes.isNotEmpty()) Text(workout.notes, style = TimeboxTheme.type.body)
                    if (workout.status == "detached") TextButton(onClick = { recovery = true }) { Text("Reconnect workout") }
                }
            }
            if (workout.exercises.isEmpty()) item {
                Text(if (active) "Add an exercise to start logging sets." else "Time-only workout", style = TimeboxTheme.type.body)
            }
            itemsIndexed(workout.exercises, key = { _, exercise -> exercise.id }) { index, exercise ->
                val definition = snapshot.library[exercise.id] ?: return@itemsIndexed
                val previous = if (active) snapshot.previous(workout, exercise.id) else null
                ExerciseCard(snapshot, workout, exercise, definition, previous,
                    index, action, onHistory = { openExercise(exercise.id) },
                    onRest = { scope.launch { store.rest(exercise.id) } },
                    onLogged = { set -> undo = exercise.id to set },
                )
            }
        }
        val timer = state.rest
        if (timer != null) {
            Column(Modifier.fillMaxWidth().padding(horizontal = 12.dp)) {
                Text("Rest · ${snapshot.library[timer.exercise]?.name.orEmpty()} · ${workoutDuration(timer.deadline - now.epochSecond)}",
                    style = TimeboxTheme.type.label)
                Row {
                    TextButton(onClick = { scope.launch { store.rest(timer.exercise, -15) } }) { Text("−15 s") }
                    TextButton(onClick = { scope.launch { store.rest(timer.exercise, 15) } }) { Text("+15 s") }
                    TextButton(onClick = { scope.launch { store.clearRest() } }) { Text("Skip") }
                }
            }
        }
        Surface(color = TimeboxTheme.colors.raised, modifier = Modifier.fillMaxWidth()) {
            FlowRow(Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 4.dp),
                horizontalArrangement = Arrangement.SpaceBetween, verticalArrangement = Arrangement.Center) {
                TextButton(onClick = { adding = true }) {
                    Icon(Icons.Outlined.Add, null, Modifier.size(18.dp))
                    Spacer(Modifier.width(4.dp))
                    Text("Add exercise")
                }
                if (active && timer == null) {
                    TextButton(enabled = workout.exercises.isNotEmpty(), onClick = {
                        if (workout.exercises.size == 1) scope.launch { store.rest(workout.exercises.single().id) }
                        else startRest = true
                    }) {
                        Icon(Icons.Outlined.Timer, null, Modifier.size(18.dp))
                        Spacer(Modifier.width(4.dp))
                        Text("Rest")
                    }
                }
                undo?.let { (id, set) ->
                    IconButton(onClick = {
                        val confirmed = workout.exercises.find { it.id == id }?.sets?.find { it.id == set.id } ?: set
                        change("delete", mapOf("exercise" to JsonPrimitive(id), "set_id" to JsonPrimitive(set.id),
                            "expected_set" to workoutJson.encodeToJsonElement(WorkoutSet.serializer(), confirmed))) { undo = null }
                    }) { Icon(Icons.AutoMirrored.Outlined.Undo, "Undo last set", tint = TimeboxTheme.colors.accent) }
                }
                if (active) WorkoutButton("Finish", recorded = true, onClick = { change("finish") { onFinish() } })
            }
        }
    }
    if (startRest) WorkoutSheet("Start rest", { startRest = false }) {
        workout.exercises.forEach { exercise ->
            TextButton(onClick = { startRest = false; scope.launch { store.rest(exercise.id) } }) {
                Text(snapshot.library[exercise.id]?.name ?: exercise.id)
            }
        }
    }
    if (adding) {
        WorkoutSheet("Add exercises", { adding = false }) {
            ExercisePicker(snapshot, workout, action) { ids ->
                change("add", mapOf("exercises" to JsonArray(ids.map(::JsonPrimitive)))) { adding = false }
            }
        }
    }
    if (details) WorkoutDetailsSheet(snapshot, workout, "Workout details", action, close = { details = false })
    discard?.let { seen ->
        val reviewed = seen.workouts[workout.id] ?: return@let
        val time = if (deleteTime) "Its recorded time will be permanently deleted." else "Its recorded time will stay in Day."
        TimeboxDialog("Discard this workout?", "Its exercises, sets and notes will be deleted. $time",
            { discard = null }, SheetPrimary.Action("Discard workout") {
                change("discard", mapOf("delete_time" to JsonPrimitive(deleteTime)), seen) { discard = null; back() }
            }, tone = DialogTone.Destructive, content = {
                if (reviewed.activity != null) WorkoutToggle("Also delete recorded time", deleteTime) { deleteTime = it }
                WorkoutContentsList(remember(seen) { seen.contents(reviewed) })
            })
    }
    if (recovery) {
        val options = snapshot.history.filter { it.id != workout.id && it.activity != null && it.exercises.isEmpty() && it.intervals.size == 1 }
        WorkoutSheet("Reconnect workout", { recovery = false }) {
            Text("Reconnect the workout to an existing Actual Block, or restore its linked Task Type.")
            if (options.isNotEmpty()) WorkoutChoiceMenu("Choose recorded block", options, { "${it.name} · ${snapshot.recordDate(it.intervals.single().start)}" }) {
                change("relink", mapOf("attach" to JsonPrimitive(it.activity!!))) { recovery = false }
            }
            WorkoutButton("Restore linked Task Type") { change("relink", mapOf("restore_type" to JsonPrimitive(true))) { recovery = false } }
        }
    }
    if (merge && otherActive != null) {
        TimeboxDialog("Merge with active workout?", "Combine this workout with ${otherActive.name} and continue recording.",
            { merge = false }, SheetPrimary.Action("Merge workouts") {
                change("merge", mapOf("other" to JsonPrimitive(otherActive.id))) { merge = false }
            })
    }
}

private data class SetEditor(val value: WorkoutSet, val editing: Boolean)

@Composable
private fun ExerciseCard(
    snapshot: WorkoutSnapshot, workout: Workout, exercise: WorkoutExercise, definition: ExerciseDefinition, previous: WorkoutExercise?,
    index: Int, action: WorkoutAction, onHistory: () -> Unit, onRest: () -> Unit, onLogged: (WorkoutSet) -> Unit,
) {
    val settings = snapshot.settings
    var collapsed by rememberSaveable(workout.id, exercise.id) { mutableStateOf(false) }
    var menu by remember { mutableStateOf(false) }
    var noteEditor by remember { mutableStateOf(false) }
    var deleteExercise by remember { mutableStateOf<WorkoutSnapshot?>(null) }
    var setEditor by remember { mutableStateOf<SetEditor?>(null) }
    val active = workout.status == "active"
    val draft = if (active) exercise.suggest(previous, settings.unit) else null
    val matches = if (active && previous != null) exercise.matchPreviousSets(previous) else null
    val fields = mapOf("workout" to JsonPrimitive(workout.id), "exercise" to JsonPrimitive(exercise.id))
    fun log(value: WorkoutSet) {
        val set = value.copy(id = UUID.randomUUID().toString(), completed = null)
        action("log", fields + ("sets" to JsonArray(listOf(set.payload()))),
            exercise.id.takeIf { workout.status == "active" && set.done }, null) {
            setEditor = null
            onLogged(set)
        }
    }
    fun edit(old: WorkoutSet, replacement: WorkoutSet) {
        action("edit", fields + mapOf("set_id" to JsonPrimitive(old.id), "sets" to JsonArray(listOf(replacement.payload())),
            "expected_set" to workoutJson.encodeToJsonElement(WorkoutSet.serializer(), old)),
            exercise.id.takeIf { workout.status == "active" && replacement.done && !old.done }, null) { setEditor = null }
    }

    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = { collapsed = !collapsed }) {
                Icon(if (collapsed) Icons.Outlined.ChevronRight else Icons.Outlined.ExpandMore,
                    if (collapsed) "Expand ${definition.name}" else "Collapse ${definition.name}")
            }
            Column(Modifier.weight(1f)) {
                WorkoutHeading(definition.name)
                val mode = if (definition.mode == "unilateral") "per side" else definition.mode
                Text("${definition.equipment} · $mode", style = TimeboxTheme.type.bodySmall, color = TimeboxTheme.colors.onVariant)
            }
            Box {
                IconButton(onClick = { menu = true }) { Icon(Icons.Outlined.MoreVert, "Actions for ${definition.name}", tint = TimeboxTheme.colors.accent) }
                DropdownMenu(menu, { menu = false }) {
                    DropdownMenuItem(text = { Text("Exercise history") }, onClick = { menu = false; onHistory() })
                    DropdownMenuItem(text = { Text("Exercise notes") }, onClick = { menu = false; noteEditor = true })
                    if (index > 0) DropdownMenuItem(text = { Text("Move up") }, onClick = {
                        menu = false; action.send("move", fields + ("position" to JsonPrimitive(index - 1)))
                    })
                    if (index < workout.exercises.lastIndex) DropdownMenuItem(text = { Text("Move down") }, onClick = {
                        menu = false; action.send("move", fields + ("position" to JsonPrimitive(index + 1)))
                    })
                    if (workout.status == "active") DropdownMenuItem(text = { Text("Start rest") }, onClick = { menu = false; onRest() })
                    DropdownMenuItem(text = { Text("Remove exercise", color = TimeboxTheme.colors.error) }, onClick = { menu = false; deleteExercise = snapshot })
                }
            }
        }
        if (!collapsed) WorkoutCard {
            if (exercise.notes.isNotBlank()) Text(exercise.notes, style = TimeboxTheme.type.bodySmall)
            if (matches != null) {
                SetComparisonRow(previous = {
                    Text("Previous", style = TimeboxTheme.type.bodySmall, color = TimeboxTheme.colors.onVariant)
                }, current = {
                    Text("Current", style = TimeboxTheme.type.bodySmall, color = TimeboxTheme.colors.onVariant)
                })
            }
            exercise.sets.forEachIndexed { i, set ->
                key(set.id) {
                    val open = { setEditor = SetEditor(set, true) }
                    val options: @Composable () -> Unit = {
                        if (set.done) {
                            RecordedSetMenu(i + 1, onEdit = open, onDuplicate = { log(set) })
                        } else {
                            IconButton(onClick = { edit(set, set.copy(done = true)) }) {
                                Icon(Icons.Outlined.CheckCircle, "Confirm set ${i + 1}", tint = TimeboxTheme.colors.accent)
                            }
                        }
                    }
                    if (matches != null) {
                        SetComparisonRow(previous = {
                            PreviousSetButton(matches.recorded[i], definition.mode) { setEditor = SetEditor(it.copyForNewSet(), false) }
                        }, current = {
                            Column(Modifier.fillMaxWidth().heightIn(min = 44.dp)
                                .clickable(role = Role.Button, onClickLabel = "Edit set ${i + 1}", onClick = open),
                                verticalArrangement = Arrangement.Center) {
                                Text(set.compactMeasurement(definition.mode),
                                    style = TimeboxTheme.type.label.copy(fontFeatureSettings = "tnum"),
                                    color = if (set.done) TimeboxTheme.colors.done else TimeboxTheme.colors.on)
                                Text("Set ${i + 1}" + if (set.kind != "working") " · ${set.kind}" else "",
                                    style = TimeboxTheme.type.bodySmall, color = TimeboxTheme.colors.onVariant)
                                if (set.notes.isNotBlank()) {
                                    Text(set.notes, style = TimeboxTheme.type.bodySmall, color = TimeboxTheme.colors.onVariant)
                                }
                            }
                        }, action = options)
                    } else {
                        Row(Modifier.fillMaxWidth().heightIn(min = 44.dp), verticalAlignment = Alignment.CenterVertically) {
                            if (set.done) Icon(Icons.Outlined.CheckCircle, "Recorded", tint = TimeboxTheme.colors.done,
                                modifier = Modifier.size(20.dp))
                            Text("Set ${i + 1} · ${set.display(definition.mode)}", Modifier.weight(1f)
                                .clickable(role = Role.Button, onClickLabel = "Edit set ${i + 1}", onClick = open)
                                .padding(horizontal = 8.dp, vertical = 10.dp),
                                style = TimeboxTheme.type.label, color = if (set.done) TimeboxTheme.colors.done else TimeboxTheme.colors.on)
                            options()
                        }
                    }
                    HorizontalDivider(color = TimeboxTheme.colors.hairline)
                }
            }
            if (matches != null || draft != null) {
                val nextSet: @Composable () -> Unit = {
                    Column(Modifier.fillMaxWidth().heightIn(min = 44.dp)
                        .clickable(role = Role.Button, onClickLabel = if (draft == null) "Add set" else "Edit suggested set") {
                            setEditor = SetEditor(draft ?: WorkoutSet(unit = settings.unit), false)
                        }, verticalArrangement = Arrangement.Center) {
                        if (draft != null) {
                            Text(draft.compactMeasurement(definition.mode),
                                style = TimeboxTheme.type.label.copy(fontFeatureSettings = "tnum"), color = TimeboxTheme.colors.accent)
                        }
                        Text(if (draft == null) "Add set" else "Suggested", style = TimeboxTheme.type.bodySmall, color = TimeboxTheme.colors.accent)
                    }
                }
                val confirm: @Composable () -> Unit = {
                    if (draft != null) {
                        IconButton(onClick = { log(draft) }) {
                            Icon(Icons.Outlined.CheckCircle, "Confirm set", tint = TimeboxTheme.colors.accent)
                        }
                    }
                }
                if (matches != null) {
                    SetComparisonRow(previous = {
                        PreviousSetButton(matches.next, definition.mode) { setEditor = SetEditor(it.copyForNewSet(), false) }
                    }, current = nextSet, action = confirm)
                } else {
                    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                        Box(Modifier.weight(1f)) { nextSet() }
                        confirm()
                    }
                }
            } else {
                TextButton(onClick = { setEditor = SetEditor(WorkoutSet(unit = settings.unit), false) }) {
                    Icon(Icons.Outlined.Add, null, Modifier.size(18.dp))
                    Text("Add set", Modifier.padding(start = 4.dp), color = TimeboxTheme.colors.accent)
                }
            }
            if (exercise.metrics.count > 0) Text(exercise.metrics.description(settings.unit), style = TimeboxTheme.type.bodySmall)
            if (exercise.records.isNotEmpty()) Text(exercise.records.joinToString(" · "), style = TimeboxTheme.type.bodySmall, color = TimeboxTheme.colors.done)
        }
    }
    setEditor?.let { editor ->
        WorkoutSetSheet(definition, editor.value, editor.editing, settings.increment, { setEditor = null },
            onSave = { if (editor.editing) edit(editor.value, it) else log(it) },
            onDelete = if (editor.editing) ({
                action.send("delete", fields + mapOf("set_id" to JsonPrimitive(editor.value.id),
                    "expected_set" to workoutJson.encodeToJsonElement(WorkoutSet.serializer(), editor.value))) { setEditor = null }
            }) else null,
        )
    }
    if (noteEditor) {
        val seen = remember { snapshot }
        val loaded = remember { exercise.notes }
        var notes by remember { mutableStateOf(loaded) }
        WorkoutSheet("Exercise notes", { noteEditor = false }, footer = {
            WorkoutButton("Save notes", notes.length <= 2000) {
                if (notes == loaded) noteEditor = false
                else action.send("update", fields + ("notes" to JsonPrimitive(notes)), seen) { noteEditor = false }
            }
        }) { WorkoutInput("Notes", notes, { notes = it }, multiline = true) }
    }
    deleteExercise?.let { seen ->
        val reviewed = seen.workouts[workout.id]?.exercises?.find { it.id == exercise.id } ?: return@let
        TimeboxDialog("Remove ${definition.name}?", "This removes its sets and notes from this workout.",
            { deleteExercise = null }, SheetPrimary.Action("Remove exercise") {
                action.send("remove", fields, seen) { deleteExercise = null }
            }, tone = DialogTone.Destructive, content = { WorkoutContentsList(listOf(seen.contents(reviewed))) })
    }
}

@Composable
private fun SetComparisonRow(
    previous: @Composable () -> Unit, current: @Composable () -> Unit, action: @Composable () -> Unit = {},
) {
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
        Box(Modifier.weight(1f)) { previous() }
        Box(Modifier.weight(1.15f)) { current() }
        Box(Modifier.width(48.dp), contentAlignment = Alignment.Center) { action() }
    }
}

@Composable
private fun PreviousSetButton(set: WorkoutSet?, mode: String, copy: (WorkoutSet) -> Unit) {
    if (set == null) {
        Text("—", style = TimeboxTheme.type.bodySmall, color = TimeboxTheme.colors.outline)
        return
    }
    Box(Modifier.fillMaxWidth().heightIn(min = 44.dp)
        .clickable(role = Role.Button, onClickLabel = "Copy previous set") { copy(set) },
        contentAlignment = Alignment.CenterStart) {
        Text(set.compactMeasurement(mode), style = TimeboxTheme.type.bodySmall.copy(
            fontFeatureSettings = "tnum", textDecoration = TextDecoration.Underline),
            color = TimeboxTheme.colors.onVariant)
    }
}

@Composable
private fun RecordedSetMenu(number: Int, onEdit: () -> Unit, onDuplicate: () -> Unit) {
    var open by remember { mutableStateOf(false) }
    Box {
        IconButton(onClick = { open = true }) {
            Icon(Icons.Outlined.MoreVert, "Actions for set $number", tint = TimeboxTheme.colors.accent)
        }
        DropdownMenu(open, onDismissRequest = { open = false }) {
            DropdownMenuItem(text = { Text("Edit set") }, onClick = { open = false; onEdit() })
            DropdownMenuItem(text = { Text("Duplicate set") }, onClick = { open = false; onDuplicate() })
        }
    }
}

internal fun WorkoutSet.display(mode: String): String = buildList {
    weight?.let { add("$it $unit" + if (mode == "per hand") " per hand" else "") }
    reps?.let { add("$it reps" + if (mode == "unilateral") " per side" else "") }
    if (leftReps != null || rightReps != null) add("L ${leftReps ?: "—"} / R ${rightReps ?: "—"}")
    seconds?.let { add("${it}s") }
    if (kind != "working") add(kind)
    if (notes.isNotEmpty()) add(notes)
}.joinToString(" · ")

internal fun WorkoutMetrics.description(unit: String) = buildList {
    add("$count sets")
    if (reps > 0) add("$reps reps")
    if (seconds > 0) add("${seconds}s")
    volume?.let { add("${workoutNumber(it)} $unit volume") }
}.joinToString(" · ")

@Composable
private fun WorkoutSetSheet(
    definition: ExerciseDefinition, set: WorkoutSet, editing: Boolean, increment: Double, close: () -> Unit,
    onSave: (WorkoutSet) -> Unit, onDelete: (() -> Unit)?,
) {
    val mode = definition.mode
    val weighted = mode !in setOf("seconds", "bodyweight")
    var weight by remember { mutableStateOf(set.weight.orEmpty()) }
    var reps by remember { mutableStateOf(set.reps?.toString().orEmpty()) }
    var left by remember { mutableStateOf(set.leftReps?.toString().orEmpty()) }
    var right by remember { mutableStateOf(set.rightReps?.toString().orEmpty()) }
    var split by remember { mutableStateOf(set.leftReps != null || set.rightReps != null) }
    var seconds by remember { mutableStateOf(set.seconds?.toString().orEmpty()) }
    var kind by remember { mutableStateOf(set.kind) }
    var notes by remember { mutableStateOf(set.notes) }
    var unit by remember { mutableStateOf(set.unit) }
    var delete by remember { mutableStateOf(false) }
    val maximumLoad = BigDecimal("999999.999")
    val load = weight.replace(',', '.').toBigDecimalOrNull()?.takeIf { it.signum() >= 0 && it.scale() <= 3 && it <= maximumLoad }
    val enteredReps = reps.toIntOrNull()?.takeIf { it in 1..100000 }
    val leftReps = left.toIntOrNull()?.takeIf { it in 1..100000 }
    val rightReps = right.toIntOrNull()?.takeIf { it in 1..100000 }
    val duration = seconds.toIntOrNull()?.takeIf { it in 1..86400 }
    val valid = notes.length <= 2000 && (!weighted || load != null) &&
        when {
            mode == "seconds" -> duration != null
            split -> (left.isBlank() || leftReps != null) && (right.isBlank() || rightReps != null) &&
                (leftReps != null || rightReps != null)
            else -> enteredReps != null
        }
    WorkoutSheet(if (editing) "Edit set" else "Log set", close, footer = {
        WorkoutButton(if (editing) "Save set" else "Log set", valid, recorded = !editing) {
            onSave(set.copy(weight = load?.toPlainString().takeIf { weighted }, reps = enteredReps.takeUnless { split || mode == "seconds" },
                leftReps = leftReps.takeIf { split }, rightReps = rightReps.takeIf { split },
                seconds = duration.takeIf { mode == "seconds" }, kind = kind, notes = notes, unit = unit))
        }
    }) {
        if (weighted) {
            val label = when (mode) {
                "per hand" -> "Weight per hand"
                "added" -> "Added weight"
                "assisted" -> "Assistance"
                else -> "Weight"
            }
            val step = BigDecimal.valueOf(increment)
            MeasurementStepper(label, "$label ($unit)", weight, { weight = it }, keyboard = KeyboardType.Decimal) { direction ->
                weight = ((load ?: BigDecimal.ZERO) + step * BigDecimal.valueOf(direction.toLong()))
                    .coerceIn(BigDecimal.ZERO, maximumLoad).setScale(3, RoundingMode.HALF_UP).stripTrailingZeros().toPlainString()
            }
            WorkoutChoiceMenu(unit, listOf("kg", "lb"), { it }) { unit = it }
        }
        if (mode == "unilateral") WorkoutToggle("Enter each side separately", split) { split = it }
        when {
            mode == "seconds" -> CountStepper("Seconds", seconds, { seconds = it }, maximum = 86400)
            split -> {
                CountStepper("Left reps", left, { left = it }, maximum = 100000)
                CountStepper("Right reps", right, { right = it }, maximum = 100000)
            }
            else -> CountStepper(if (mode == "unilateral") "Reps per side" else "Reps", reps, { reps = it }, maximum = 100000)
        }
        WorkoutChoiceMenu("Set type · $kind", listOf("working", "warm-up", "drop", "failure"), { it }) { kind = it }
        WorkoutInput("Set notes", notes, { notes = it }, multiline = true)
        if (onDelete != null) TextButton(onClick = { delete = true }) { Text("Delete set", color = TimeboxTheme.colors.error) }
    }
    if (delete && onDelete != null) TimeboxDialog("Delete set?", "Remove this set from the workout.\n\n${set.reviewDetails(mode)}", { delete = false },
        SheetPrimary.Action("Delete set", onDelete), tone = DialogTone.Destructive)
}

@Composable
private fun MeasurementStepper(
    name: String, label: String, value: String, change: (String) -> Unit, keyboard: KeyboardType, step: (Int) -> Unit,
) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        IconButton(onClick = { step(-1) }) { Icon(Icons.Outlined.Remove, "Decrease ${name.lowercase()}") }
        WorkoutInput(label, value, change, modifier = Modifier.weight(1f), keyboard = keyboard)
        IconButton(onClick = { step(1) }) { Icon(Icons.Outlined.Add, "Increase ${name.lowercase()}") }
    }
}

@Composable
private fun CountStepper(label: String, value: String, change: (String) -> Unit, maximum: Int) {
    MeasurementStepper(label, label, value, change, keyboard = KeyboardType.Number) { direction ->
        val current = value.toIntOrNull()?.coerceIn(0, maximum) ?: 0
        change((current + direction).coerceIn(0, maximum).takeIf { it > 0 }?.toString().orEmpty())
    }
}

@Composable
private fun WorkoutSessionTotals(workout: Workout, unit: String, now: Instant, elapsedTag: String? = null) {
    val duration = workout.elapsed(now)
    val volume = workout.workingVolume?.let { "${workoutNumber(it)} $unit" }
    val totals = listOf(
        WorkoutTotal("Duration", workoutDuration(duration), "Duration, ${elapsedDurationSeconds(duration)}", elapsedTag),
        WorkoutTotal("Volume", volume ?: "—", volume?.let { "Volume, $it" } ?: "Volume unavailable"),
        WorkoutTotal("Sets", workout.completedSets.toString(), "Completed sets, ${workout.completedSets}"),
    )
    WorkoutTotals(totals, compact = true)
}

@Composable
internal fun WorkoutDetailsSheet(snapshot: WorkoutSnapshot, workout: Workout, title: String, action: WorkoutAction, close: () -> Unit) {
    // Only fields changed since loading are sent, and a newer saved value is held for review.
    val seen = remember(workout.id) { snapshot }
    val loaded = remember(workout.id) { workout }
    var name by remember(workout.id) { mutableStateOf(workout.name) }
    var notes by remember(workout.id) { mutableStateOf(workout.notes) }
    var partial by remember(workout.id) { mutableStateOf(workout.partial) }
    WorkoutSheet(title, close, footer = {
        WorkoutButton("Save workout", name.isNotBlank() && name.length <= 100 && notes.length <= 2000) {
            action.send("update", buildJsonObject {
                put("workout", workout.id)
                if (name.trim() != loaded.name) put("name", name.trim())
                if (notes != loaded.notes) put("notes", notes)
                if (partial != loaded.partial) put("partial", partial)
            }, seen) { close() }
        }
    }) {
        if (workout.status != "active") WorkoutSessionTotals(workout, snapshot.settings.unit, Instant.now())
        WorkoutInput("Workout name", name, { name = it })
        WorkoutToggle("Partial workout", partial) { partial = it }
        WorkoutInput("Workout notes", notes, { notes = it }, multiline = true)
    }
}

@Composable
internal fun HistoricalWorkoutSheet(
    snapshot: WorkoutSnapshot, selectedDay: LocalDate?, close: () -> Unit, action: WorkoutAction, opened: (String) -> Unit,
) {
    val today = LocalDate.now(snapshot.zone)
    var name by remember { mutableStateOf("") }
    var day by rememberSaveable(selectedDay) { mutableStateOf(selectedDay?.coerceAtMost(today) ?: today) }
    val initialHour = if (selectedDay != null && selectedDay < today) 9 else 8
    var start by rememberSaveable(selectedDay) { mutableStateOf(LocalTime.of(initialHour, 0)) }
    var end by rememberSaveable(selectedDay) { mutableStateOf(LocalTime.of(initialHour + 1, 0)) }
    var type by remember { mutableStateOf(snapshot.settings.taskTypeIds.firstOrNull()) }
    var pick by rememberSaveable { mutableStateOf<String?>(null) }
    val from = start.atDate(day).atZone(snapshot.zone)
    val to = end.atDate(if (end < start) day.plusDays(1) else day).atZone(snapshot.zone)
    val clock = DateTimeFormatter.ofPattern("HH:mm")
    val valid = to.isAfter(from) && !to.toInstant().isAfter(java.time.Instant.now()) && name.length <= 100 && type != null
    WorkoutSheet("Log past workout", close, footer = {
        WorkoutButton("Save workout", valid, recorded = true) {
            action.send("historical", buildJsonObject {
                put("name", name.trim().ifBlank { "Workout" }); put("start", from.toInstant().toString())
                put("end", to.toInstant().toString()); put("task_type_id", type!!)
            }, done = opened)
        }
    }) {
        WorkoutInput("Workout name", name, { name = it })
        OutlinedButton(onClick = { pick = "Date" }) { Text("Date · ${day.format(DateTimeFormatter.ofPattern("EEE, d MMM yyyy"))}") }
        OutlinedButton(onClick = { pick = "Start time" }) { Text("Start · ${start.format(clock)}") }
        OutlinedButton(onClick = { pick = "End time" }) { Text("End · ${end.format(clock)}" + if (end < start) " next day" else "") }
        val types = snapshot.types.filter { it.id in snapshot.settings.taskTypeIds }
        WorkoutChoiceMenu(types.find { it.id == type }?.name ?: "Task Type", types, { it.name }) { type = it.id }
    }
    val picking = pick
    if (picking == "Date") {
        com.timebox.android.ui.components.TimeboxDatePickerSheet("Workout date", day, { day = it; pick = null },
            { pick = null }, today = today, maxDate = today, picks = emptyList())
    } else if (picking != null) {
        com.timebox.android.ui.components.TimeboxTimePicker(picking, if (picking == "Start time") start else end,
            { if (picking == "Start time") start = it else end = it; pick = null }, { pick = null })
    }

}
