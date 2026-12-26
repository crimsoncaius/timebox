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
    var edits by remember { mutableStateOf(WorkoutSettingsDraft(snapshot.settings)) }
    val draft = edits.following(snapshot.settings)
    var overrideId by remember { mutableStateOf<String?>(null) }
    var overrideValue by remember(overrideId) { mutableStateOf(draft.overrides[overrideId]?.toString().orEmpty()) }
    val save = {
        val patch = draft.changes(snapshot.enabled)
        if (patch.isEmpty()) close()
        else actions.send("configure", mapOf("settings" to patch), seen = draft.baseline(snapshot)) { close() }
    }
    WorkoutSheet("Workouts", close, footer = {
        WorkoutButton(if (snapshot.enabled) "Save settings" else "Enable Workouts", draft.valid(snapshot.enabled), onClick = save)
    }) {
        WorkoutSyncNotice(state, store)
        if (!snapshot.enabled) {
            Text("Enable the Workouts plugin to record strength training and link it to your Actual Blocks.",
                style = TimeboxTheme.type.body)
            WorkoutToggle("Create exercise/gym", draft.create) { edits = draft.copy(create = it) }
        }
        if (!draft.create || snapshot.enabled) {
            WorkoutHeading("Linked Task Types")
            Text("The first linked Task Type is the default. Its child Task Types also count.", style = TimeboxTheme.type.bodySmall)
            snapshot.types.filterNot { it.name == "unspecified" }.forEach { type ->
                WorkoutToggle(type.name + if (draft.typeIds.firstOrNull() == type.id) " · Default" else "", type.id in draft.typeIds) {
                    edits = draft.copy(typeIds = if (it) draft.typeIds + type.id else draft.typeIds - type.id)
                }
            }
            if (draft.typeIds.size > 1) {
                WorkoutChoiceMenu("Default Task Type", snapshot.types.filter { it.id in draft.typeIds }, { it.name }) {
                    edits = draft.copy(typeIds = listOf(it.id) + (draft.typeIds - it.id))
                }
            }
        }
        TextButton(onClick = { close(); openTypes() }) { Text("Manage Task Types") }
        WorkoutChoiceMenu("Weight unit · ${draft.unit}", listOf("kg", "lb"), { it }) { edits = draft.copy(unit = it) }
        if (snapshot.enabled) {
            WorkoutInput("Workout shortcuts (comma separated)", draft.names, { edits = draft.copy(names = it) })
            WorkoutInput("Weight increment", draft.increment, { edits = draft.copy(increment = it) }, keyboard = KeyboardType.Decimal)
            WorkoutHeading("Rest timer")
            WorkoutToggle("Start rest after logging a set", draft.autoRest) { edits = draft.copy(autoRest = it) }
            WorkoutInput("Default rest (seconds)", draft.rest, { edits = draft.copy(rest = it) }, keyboard = KeyboardType.Number)
            WorkoutChoiceMenu("Exercise rest overrides", snapshot.library.keys.sortedBy { snapshot.library[it]?.name },
                { snapshot.library[it]?.name ?: it }) { overrideId = it }
            overrideId?.let { id ->
                WorkoutInput("Rest for ${snapshot.library[id]?.name ?: id} (seconds)", overrideValue, { overrideValue = it }, keyboard = KeyboardType.Number)
                Row {
                    TextButton(enabled = (overrideValue.toIntOrNull() ?: -1) in workoutRestRange, onClick = {
                        overrideValue.toIntOrNull()?.let { edits = draft.copy(overrides = draft.overrides + (id to it)) }
                        overrideId = null
                    }) { Text("Set override") }
                    TextButton(enabled = id in draft.overrides, onClick = { edits = draft.copy(overrides = draft.overrides - id); overrideId = null }) { Text("Use default") }
                }
            }
            draft.overrides.entries.sortedBy { snapshot.library[it.key]?.name }.forEach {
                TextButton(onClick = { overrideId = it.key }) { Text("${snapshot.library[it.key]?.name ?: it.key} · ${it.value}s") }
            }
            WorkoutToggle("Play sound on this device", sound) { sound = it; prefs.edit().putBoolean("sound", it).apply() }
            WorkoutToggle("Vibrate on this device", vibration) { vibration = it; prefs.edit().putBoolean("vibrate", it).apply() }
            WorkoutHeading("Habit")
            val habitOptions = listOf(WorkoutChoice(0, "No habit")) + snapshot.habits
            WorkoutChoiceMenu(snapshot.habits.find { it.id == draft.habit }?.name ?: "No habit", habitOptions, { it.name }) {
                edits = draft.copy(habit = it.id.takeIf { id -> id != 0 })
            }
            if (draft.habit != null) {
                WorkoutInput("Minimum workout minutes", draft.habitMinutes, { edits = draft.copy(habitMinutes = it) }, keyboard = KeyboardType.Number)
                WorkoutToggle("Include time-only workouts", draft.habitTimeOnly) { edits = draft.copy(habitTimeOnly = it) }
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
