package com.timebox.android.ui.workouts

import android.content.Context
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import com.timebox.android.data.AccountStorage
import com.timebox.android.data.TimeboxRepository
import com.timebox.android.data.assistantIdentity
import com.timebox.android.data.remote.ApiFactory
import com.timebox.android.data.workouts.*
import com.timebox.android.ui.LocalAccountPlanner
import com.timebox.android.ui.components.HideNavigate
import com.timebox.android.ui.components.SheetPrimary
import com.timebox.android.ui.components.TimeboxDialog
import com.timebox.android.ui.theme.TimeboxShapes
import com.timebox.android.ui.theme.TimeboxTheme
import java.time.Instant
import java.util.UUID
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonElement

internal val LocalWorkouts = staticCompositionLocalOf { WorkoutState() }
internal val LocalWorkoutStore = staticCompositionLocalOf<WorkoutStore?> { null }
internal val LocalOpenWorkout = staticCompositionLocalOf<(String?) -> Unit> { {} }

@Composable
internal fun rememberWorkoutStore(repository: TimeboxRepository): WorkoutStore? {
    LocalAccountPlanner.current?.let { return it.workouts }
    val context = LocalContext.current.applicationContext
    val configuration by repository.settings.collectAsState(initial = null)
    val server = configuration?.takeIf { it.isConfigured } ?: return null
    val identity = server.assistantIdentity()
    val storage = remember(context, identity) { AccountStorage(context, identity, UUID(0L, 0L)) }
    DisposableEffect(storage) { onDispose(storage::close) }
    return remember(storage) {
        val api = ApiFactory.create(server.baseUrl) { server.apiKey }
        WorkoutStore(api::workouts, api::workout, storage.workouts)
    }
}

/** The snapshot is what the person confirmed or edited, or null when the screen is live. */
internal typealias WorkoutAction = (String, Map<String, JsonElement>, String?, WorkoutSnapshot?, (String) -> Unit) -> Unit

@Composable
internal fun workoutActions(store: WorkoutStore): WorkoutAction {
    val scope = rememberCoroutineScope()
    return { action, fields, rest, seen, saved ->
        scope.launch {
            store.enqueue(action, fields, rest, seen)?.let { id ->
                saved(id)
                store.refresh()
            }
        }
    }
}

internal fun WorkoutAction.send(action: String, fields: Map<String, JsonElement>, seen: WorkoutSnapshot? = null, done: (String) -> Unit = {}) =
    invoke(action, fields, null, seen, done)

@Composable
internal fun WorkoutAlerts(store: WorkoutStore?, state: WorkoutState) {
    val context = LocalContext.current
    val timer = state.rest
    LaunchedEffect(store, timer, state.snapshot != null) {
        if (store == null || state.snapshot == null) return@LaunchedEffect
        scheduleWorkoutRestAlert(context, timer)
        if (timer == null) return@LaunchedEffect
        val remaining = timer.deadline * 1000 - System.currentTimeMillis()
        if (remaining > 0) delay(remaining)
        playWorkoutRestAlert(context, timer.alertToken())
        store.clearRest(timer)
    }
}

internal fun workoutDevicePreferences(context: Context) = context.getSharedPreferences("workout-alerts", Context.MODE_PRIVATE)

@Composable
internal fun WorkoutLink(blockId: Int?, onOpen: () -> Unit = {}) {
    val snapshot = LocalWorkouts.current.snapshot?.takeIf { it.enabled } ?: return
    val workout = blockId?.let(snapshot::linked) ?: return
    val open = LocalOpenWorkout.current
    TextButton(onClick = { onOpen(); open(workout.id) }) {
        Text(if (workout.status == "active") "Open workout" else "View workout")
    }
}

@Composable
internal fun WorkoutSyncNotice(state: WorkoutState, store: WorkoutStore) {
    val scope = rememberCoroutineScope()
    // Frozen while open: a sync must not change what Retry approves.
    var reviewed by remember { mutableStateOf<WorkoutReview?>(null) }
    val held = state.review
    val issue = state.issue
    val message = state.storageError ?: issue ?: when {
        state.offline && state.pending > 0 -> "Offline · ${state.pending} workout changes saved on this device"
        state.offline -> "Offline · showing saved workouts"
        state.pending > 0 -> "Syncing ${state.pending} workout changes"
        else -> return
    }
    WorkoutCard {
        Text(message, style = TimeboxTheme.type.bodySmall)
        when {
            issue != null -> if (held != null) TextButton(onClick = { reviewed = held }) { Text("Review pending change") }
            state.offline -> TextButton(onClick = { scope.launch { store.refresh() } }) { Text("Retry sync") }
        }
    }
    val open = reviewed
    // Close when the change was sent or discarded elsewhere, such as from another screen.
    if (open != null && held != null && held.command.text("operation_id") == open.command.text("operation_id")) {
        val outdated = open.outdatedBy(held.seen)
        TimeboxDialog("Review pending change", open.effect, { reviewed = null }, when {
            outdated -> SheetPrimary.Action("Show latest version") { reviewed = held }
            open.canRetry -> SheetPrimary.Action("Retry change") { reviewed = null; scope.launch { store.resolve(open, true) } }
            else -> SheetPrimary.Disabled("Retry change")
        }, content = {
            if (outdated) Text("This entry changed while you were reviewing it. Check the latest version before retrying.",
                style = TimeboxTheme.type.label)
            WorkoutReviewDetails(open)
            TextButton(onClick = { reviewed = null; scope.launch { store.resolve(open, false) } }) {
                Text("Discard pending change", color = TimeboxTheme.colors.error)
            }
        })
    }
}

@Composable
private fun WorkoutReviewDetails(review: WorkoutReview) {
    review.target?.let { Text(it, style = TimeboxTheme.type.label) }
    review.notice?.let { Text(it, style = TimeboxTheme.type.bodySmall) }
    review.rows.forEach { row ->
        WorkoutCard {
            Text(row.label, style = TimeboxTheme.type.label)
            Text("Latest saved: ${row.latest}", style = TimeboxTheme.type.bodySmall)
            Text("Your change: ${row.pending}", style = TimeboxTheme.type.bodySmall)
        }
    }
    review.overwritten?.let { Text(it, style = TimeboxTheme.type.bodySmall) }
    WorkoutContentsList(review.contents)
}

/** Everything a deletion removes, as listed when its dialog opened. */
@Composable
internal fun WorkoutContentsList(contents: List<WorkoutContents>) = contents.forEach { group ->
    WorkoutCard {
        Text(group.title, style = TimeboxTheme.type.label)
        group.lines.forEach { Text(it, style = TimeboxTheme.type.bodySmall) }
    }
}

@Composable
internal fun WorkoutCard(content: @Composable ColumnScope.() -> Unit) {
    Surface(color = TimeboxTheme.colors.card, shape = TimeboxShapes.card, modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp), content = content)
    }
}

@Composable
internal fun WorkoutHeading(title: String) {
    Text(title, modifier = Modifier.semantics { heading() }, style = TimeboxTheme.type.sectionTitle, color = TimeboxTheme.colors.on)
}

@Composable
internal fun WorkoutButton(
    label: String, enabled: Boolean = true, recorded: Boolean = false, modifier: Modifier = Modifier, onClick: () -> Unit,
) {
    val colors = TimeboxTheme.colors
    Button(onClick, modifier = modifier, enabled = enabled, colors = ButtonDefaults.buttonColors(
        containerColor = if (recorded) colors.done else colors.accent,
        contentColor = if (recorded) colors.onDone else colors.onAccent,
    )) { Text(label, style = TimeboxTheme.type.label) }
}

@Composable
internal fun <T> WorkoutChoiceMenu(label: String, choices: List<T>, name: (T) -> String, choose: (T) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Box {
        OutlinedButton(onClick = { open = true }, enabled = choices.isNotEmpty()) { Text(label) }
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            choices.forEach { option ->
                DropdownMenuItem(text = { Text(name(option)) }, onClick = { open = false; choose(option) })
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun WorkoutSheet(
    title: String, close: () -> Unit, footer: @Composable RowScope.() -> Unit = {},
    content: @Composable ColumnScope.() -> Unit,
) {
    HideNavigate()
    ModalBottomSheet(
        onDismissRequest = close, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true),
        containerColor = TimeboxTheme.colors.sheet, contentColor = TimeboxTheme.colors.on, shape = TimeboxShapes.sheet,
    ) {
        Column(Modifier.fillMaxWidth().imePadding().padding(horizontal = 16.dp)) {
            Text(title, Modifier.semantics { heading() }, style = TimeboxTheme.type.screenTitle)
            Column(Modifier.weight(1f, fill = false).verticalScroll(rememberScrollState()).padding(vertical = 12.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp), content = content)
            Row(Modifier.fillMaxWidth().padding(bottom = 8.dp), horizontalArrangement = Arrangement.End,
                verticalAlignment = Alignment.CenterVertically) {
                TextButton(onClick = close) { Text("Cancel") }
                Spacer(Modifier.width(4.dp))
                footer()
            }
        }
    }
}

@Composable
internal fun WorkoutInput(label: String, value: String, change: (String) -> Unit, modifier: Modifier = Modifier,
    keyboard: KeyboardType = KeyboardType.Text, multiline: Boolean = false,
) {
    OutlinedTextField(value, change, modifier = modifier.fillMaxWidth(), label = { Text(label) },
        singleLine = !multiline, shape = TimeboxShapes.field, keyboardOptions = KeyboardOptions(keyboardType = keyboard))
}

@Composable
internal fun WorkoutToggle(label: String, checked: Boolean, toggle: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth().toggleable(checked, role = Role.Switch, onValueChange = toggle).heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(label, Modifier.weight(1f), style = TimeboxTheme.type.body)
        Switch(checked = checked, onCheckedChange = null)
    }
}

@Composable
internal fun workoutNow(): Instant {
    var now by remember { mutableStateOf(Instant.now()) }
    LaunchedEffect(Unit) {
        while (true) {
            now = Instant.now()
            delay(1000)
        }
    }
    return now
}

internal fun workoutNumber(value: Double): String =
    java.math.BigDecimal.valueOf(value).setScale(2, java.math.RoundingMode.HALF_UP).stripTrailingZeros().toPlainString()

@Composable
internal fun WorkoutResumeBar(workout: Workout, open: (String) -> Unit) {
    val now = workoutNow()
    Surface(color = TimeboxTheme.colors.doneTint) {
        Row(Modifier.fillMaxWidth().clickable(onClickLabel = "Open workout") { open(workout.id) }
            .heightIn(min = 44.dp).padding(horizontal = 16.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(workout.name, Modifier.weight(1f), style = TimeboxTheme.type.label, color = TimeboxTheme.colors.done)
            Text(workoutDuration(workout.elapsed(now)), style = TimeboxTheme.type.mono, color = TimeboxTheme.colors.done)
            Text("Open workout", Modifier.padding(start = 12.dp), style = TimeboxTheme.type.label, color = TimeboxTheme.colors.done)
        }
    }
}

@Composable
internal fun WorkoutChronicleLink(month: java.time.LocalDate) {
    val snapshot = LocalWorkouts.current.snapshot?.takeIf { it.enabled } ?: return
    val entries = snapshot.history.filter { it.activity != null &&
        java.time.YearMonth.from(snapshot.day(it)) == java.time.YearMonth.from(month) }
    if (entries.isEmpty()) return
    val navigate = LocalOpenWorkout.current
    var open by remember(month) { mutableStateOf(false) }
    TextButton(onClick = { open = true }, modifier = Modifier.padding(horizontal = 12.dp)) {
        Text("Workouts this month")
    }
    if (open) WorkoutSheet("Workouts this month", { open = false }) {
        entries.forEach { workout -> WorkoutListRow(snapshot, workout) { open = false; navigate(it.id) } }
    }
}
