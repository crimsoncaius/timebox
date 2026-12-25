package com.timebox.android.ui.workouts

import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import com.timebox.android.data.workouts.*
import com.timebox.android.ui.components.DialogTone
import com.timebox.android.ui.components.SheetPrimary
import com.timebox.android.ui.components.TimeboxDialog
import com.timebox.android.ui.theme.TimeboxTheme
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.*

@Composable
internal fun WorkoutSettingsPane(store: WorkoutStore, state: WorkoutState, close: () -> Unit, openTypes: () -> Unit) {
    val actions = workoutActions(store)
    val snapshot = state.snapshot
    val context = LocalContext.current
    val prefs = remember(context) { workoutDevicePreferences(context) }
    var sound by remember { mutableStateOf(prefs.getBoolean("sound", false)) }
    var vibration by remember { mutableStateOf(prefs.getBoolean("vibrate", false)) }
    var confirmDisable by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    var exportError by remember { mutableStateOf(false) }
    val export = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("text/csv")) { uri ->
        if (uri != null && snapshot != null) scope.launch {
            exportError = !withContext(Dispatchers.IO) {
                runCatching {
                    checkNotNull(context.contentResolver.openOutputStream(uri)).bufferedWriter().use { it.write(snapshot.csv()) }
                }.isSuccess
            }
        }
    }
    if (snapshot == null) {
        WorkoutSheet("Workouts", close) {
            WorkoutSyncNotice(state, store)
            if (!state.offline && state.storageError == null) CircularProgressIndicator()
        }
        return
    }
    val settings = snapshot.settings
    var typeIds by remember(settings.taskTypeIds) { mutableStateOf(settings.taskTypeIds) }
    var create by remember(snapshot.enabled, settings.taskTypeIds) { mutableStateOf(settings.taskTypeIds.isEmpty()) }
    var unit by remember(settings.unit) { mutableStateOf(settings.unit) }
    var names by remember(settings.names) { mutableStateOf(settings.names.joinToString(", ")) }
    var rest by remember(settings.restSeconds) { mutableStateOf(settings.restSeconds.toString()) }
    var autoRest by remember(settings.autoRest) { mutableStateOf(settings.autoRest) }
    var increment by remember(settings.increment) { mutableStateOf(workoutNumber(settings.increment)) }
    var overrides by remember(settings.restOverrides) { mutableStateOf(settings.restOverrides) }
    var overrideId by remember { mutableStateOf<String?>(null) }
    var overrideValue by remember(overrideId, overrides) { mutableStateOf(overrides[overrideId]?.toString().orEmpty()) }
    var habit by remember(settings.habitId) { mutableStateOf(settings.habitId) }
    var habitMinutes by remember(settings.habitMinutes) { mutableStateOf(settings.habitMinutes.toString()) }
    var includeTimeOnly by remember(settings.habitTimeOnly) { mutableStateOf(settings.habitTimeOnly) }
    val minimum = habitMinutes.toIntOrNull()
    val restSeconds = rest.toIntOrNull()
    val weightIncrement = increment.toDoubleOrNull()?.takeIf { it.isFinite() && it > 0 && it <= 10000 }
    val shortcuts = names.split(',').map { it.trim() }.filter { it.isNotBlank() }
    val saveValid = (create && !snapshot.enabled || typeIds.isNotEmpty()) &&
        (!snapshot.enabled || (restSeconds != null && restSeconds in 0..86400 && weightIncrement != null &&
            (habit == null || minimum != null && minimum in 0..1440) && shortcuts.size <= 50 && shortcuts.all { it.length <= 100 }))
    val save = {
        val patch = buildJsonObject {
            if (!snapshot.enabled) put("enabled", true)
            if (!snapshot.enabled && create) put("create_type", "exercise/gym")
            else if (typeIds != settings.taskTypeIds || !snapshot.enabled) put("task_type_ids", JsonArray(typeIds.map(::JsonPrimitive)))
            if (unit != settings.unit || !snapshot.enabled) put("unit", unit)
            if (snapshot.enabled) {
                if (shortcuts != settings.names) put("names", JsonArray(shortcuts.map(::JsonPrimitive)))
                if (restSeconds != null && restSeconds != settings.restSeconds) put("rest_seconds", restSeconds)
                if (autoRest != settings.autoRest) put("auto_rest", autoRest)
                if (weightIncrement != null && weightIncrement != settings.increment) put("increment", weightIncrement)
                if (overrides != settings.restOverrides) put("rest_overrides", JsonObject(overrides.mapValues { JsonPrimitive(it.value) }))
                if (habit != settings.habitId) put("habit_id", habit?.let(::JsonPrimitive) ?: JsonNull)
                if (minimum != null && minimum != settings.habitMinutes) put("habit_minutes", minimum)
                if (includeTimeOnly != settings.habitTimeOnly) put("habit_time_only", includeTimeOnly)
            }
        }
        if (patch.isEmpty()) close() else actions.send("configure", mapOf("settings" to patch)) { close() }
    }
    WorkoutSheet("Workouts", close, footer = {
        WorkoutButton(if (snapshot.enabled) "Save settings" else "Enable Workouts", saveValid, onClick = save)
    }) {
        WorkoutSyncNotice(state, store)
        if (!snapshot.enabled) {
            Text("Enable the Workouts plugin to record strength training and link it to your Actual Blocks.",
                style = TimeboxTheme.type.body)
            WorkoutToggle("Create exercise/gym", create) { create = it }
        }
        if (!create || snapshot.enabled) {
            WorkoutHeading("Linked Task Types")
            Text("The first linked Task Type is the default. Its child Task Types also count.", style = TimeboxTheme.type.bodySmall)
            snapshot.types.filterNot { it.name == "unspecified" }.forEach { type ->
                WorkoutToggle(type.name + if (typeIds.firstOrNull() == type.id) " · Default" else "", type.id in typeIds) {
                    typeIds = if (it) typeIds + type.id else typeIds - type.id
                }
            }
            if (typeIds.size > 1) {
                WorkoutChoiceMenu("Default Task Type", snapshot.types.filter { it.id in typeIds }, { it.name }) {
                    typeIds = listOf(it.id) + (typeIds - it.id)
                }
            }
        }
        TextButton(onClick = { close(); openTypes() }) { Text("Manage Task Types") }
        WorkoutChoiceMenu("Weight unit · $unit", listOf("kg", "lb"), { it }) { unit = it }
        if (snapshot.enabled) {
            WorkoutInput("Workout shortcuts (comma separated)", names, { names = it })
            WorkoutInput("Weight increment", increment, { increment = it }, keyboard = KeyboardType.Decimal)
            WorkoutHeading("Rest timer")
            WorkoutToggle("Start rest after logging a set", autoRest) { autoRest = it }
            WorkoutInput("Default rest (seconds)", rest, { rest = it }, keyboard = KeyboardType.Number)
            WorkoutChoiceMenu("Exercise rest overrides", snapshot.library.keys.sortedBy { snapshot.library[it]?.name },
                { snapshot.library[it]?.name ?: it }) { overrideId = it }
            overrideId?.let { id ->
                WorkoutInput("Rest for ${snapshot.library[id]?.name ?: id} (seconds)", overrideValue, { overrideValue = it }, keyboard = KeyboardType.Number)
                Row {
                    TextButton(enabled = (overrideValue.toIntOrNull() ?: -1) in 0..86400, onClick = {
                        overrideValue.toIntOrNull()?.let { overrides = overrides + (id to it) }
                        overrideId = null
                    }) { Text("Set override") }
                    TextButton(enabled = id in overrides, onClick = { overrides = overrides - id; overrideId = null }) { Text("Use default") }
                }
            }
            overrides.entries.sortedBy { snapshot.library[it.key]?.name }.forEach {
                TextButton(onClick = { overrideId = it.key }) { Text("${snapshot.library[it.key]?.name ?: it.key} · ${it.value}s") }
            }
            WorkoutToggle("Play sound on this device", sound) { sound = it; prefs.edit().putBoolean("sound", it).apply() }
            WorkoutToggle("Vibrate on this device", vibration) { vibration = it; prefs.edit().putBoolean("vibrate", it).apply() }
            WorkoutHeading("Habit")
            val habitOptions = listOf(WorkoutChoice(0, "No habit")) + snapshot.habits
            WorkoutChoiceMenu(snapshot.habits.find { it.id == habit }?.name ?: "No habit", habitOptions, { it.name }) {
                habit = it.id.takeIf { id -> id != 0 }
            }
            if (habit != null) {
                WorkoutInput("Minimum workout minutes", habitMinutes, { habitMinutes = it }, keyboard = KeyboardType.Number)
                WorkoutToggle("Include time-only workouts", includeTimeOnly) { includeTimeOnly = it }
            }
            TextButton(onClick = { exportError = false; export.launch("timebox-workouts.csv") }) { Text("Export CSV") }
            if (exportError) Text("Could not export workouts.", color = TimeboxTheme.colors.error)
            TextButton(onClick = { confirmDisable = true }) { Text("Disable Workouts") }
        }
    }
    if (confirmDisable) {
        val cancel = { confirmDisable = false }
        TimeboxDialog("Disable Workouts?", "Your workout history will be available when you enable the plugin again.", cancel,
            SheetPrimary.Action("Disable Workouts", onClick = {
                cancel()
                actions.send("configure", mapOf("settings" to buildJsonObject { put("enabled", false) })) { close() }
            }), tone = DialogTone.Neutral)
    }
}

internal fun WorkoutSnapshot.csv(): String = buildString {
    fun row(vararg fields: Any?) {
        appendLine(fields.joinToString(",") { field ->
            val raw = field?.toString().orEmpty()
            val value = if (field is String && raw.trimStart().firstOrNull() in setOf('=', '+', '-', '@')) "'$raw" else raw
            "\"${value.replace("\"", "\"\"")}\""
        })
    }
    row("Workout ID", "Workout", "Start", "End", "Status", "Partial", "Workout notes", "Exercise", "Exercise notes",
        "Set ID", "Weight", "Unit", "Reps", "Left reps", "Right reps", "Seconds", "Set type", "Set notes", "Done", "Completed")
    workouts.values.sortedByDescending { it.start }.forEach { workout ->
        val exercises: List<WorkoutExercise?> = workout.exercises.ifEmpty { listOf(null) }
        exercises.forEach { exercise ->
            val sets: List<WorkoutSet?> = exercise?.sets.orEmpty().ifEmpty { listOf(null) }
            sets.forEach { set ->
                row(workout.id, workout.name, workout.start, workout.end, workout.status, workout.partial, workout.notes,
                    library[exercise?.id]?.name, exercise?.notes, set?.id, set?.weight, set?.unit, set?.reps,
                    set?.leftReps, set?.rightReps, set?.seconds, set?.kind, set?.notes, set?.done, set?.completed)
            }
        }
    }
}
