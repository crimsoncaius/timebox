package com.timebox.android.ui.day

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import com.timebox.android.TimeboxApplication
import com.timebox.android.ui.LocalAccountPlanner
import com.timebox.android.ui.components.SheetRowLink
import com.timebox.android.data.TaskType
import com.timebox.android.ui.theme.TimeboxShapes
import com.timebox.android.ui.theme.TimeboxTheme
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay

class TaskTypeRecommendationState {
    var dismissed by mutableStateOf(false)
    internal var resultId by mutableStateOf<Int?>(null)
    fun dismiss() { dismissed = true; resultId = null }
}

@Composable
fun rememberTaskTypeRecommendation(name: String?, types: List<TaskType>, selectedId: Int?, enabled: Boolean,
                                   query: String = "", linkedTaskName: String? = null): Pair<TaskTypeRecommendationState, TaskType?> {
    val context = listOf(name.orEmpty().trim(), query.trim(), linkedTaskName.orEmpty().trim())
    val catalog = types.map { it.id to it.name }.sortedBy { it.first }
    // A context change or new picker session cannot display an old response.
    val state = remember(context, catalog, enabled) { TaskTypeRecommendationState() }
    val eligible = enabled && context.any { it.isNotBlank() } && !state.dismissed
    val repository = LocalAccountPlanner.current?.repository ?: (LocalContext.current.applicationContext as? TimeboxApplication)?.repository
    LaunchedEffect(state, eligible) {
        if (!eligible || repository == null) return@LaunchedEffect
        delay(500)
        try {
            val result = repository.recommendTaskType(context[0], context[1], context[2])
            if (result.reason == "recommended" && (result.confidence ?: 0.0) >= 0.8) state.resultId = result.taskTypeId
        } catch (cancelled: CancellationException) { throw cancelled
        } catch (_: Exception) { /* Optional: manual selection remains available. */ }
    }
    val result = if (eligible) types.find { it.id == state.resultId && it.id != selectedId && it.name != "unspecified" } else null
    return state to result
}

@Composable
fun TaskTypeRecommendation(recommendation: TaskType?, onAccept: (TaskType) -> Unit, onDismiss: () -> Unit, enabled: Boolean = true) {
    recommendation ?: return
    val colors = TimeboxTheme.colors
    Surface(color = colors.low, shape = TimeboxShapes.card, border = BorderStroke(1.dp, colors.outlineVariant)) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f).clickable(enabled = enabled) { onAccept(recommendation) }.padding(12.dp)) {
                Text("Suggested Task Type", style = TimeboxTheme.type.bodySmall, color = colors.onVariant)
                Text(recommendation.name, style = TimeboxTheme.type.body, color = colors.on)
            }
            TextButton(enabled = enabled, onClick = { onAccept(recommendation) }) { Text("Use") }
            IconButton(enabled = enabled, onClick = onDismiss) { Icon(Icons.Outlined.Close, "Dismiss Task Type recommendation", Modifier.size(18.dp)) }
        }
    }
}

/** The default a draft displays. Save sends it, so another draft cannot replace it. */
data class ShownTaskType(val name: String, val typeId: Int?, val path: String?)

internal fun inferenceName(name: String) = name.trim().replace(Regex("\\s+"), " ")

@Composable
internal fun DraftTaskType(name: String, types: List<TaskType>, selectedId: Int?, pendingPath: String?,
                           cleared: Boolean, aligned: Boolean = false, missing: String = "Unset",
                           onShown: (ShownTaskType?) -> Unit = {}, choose: (TaskType) -> Unit, clear: () -> Unit, change: () -> Unit) {
    val selected = pendingPath ?: types.find { it.id == selectedId }?.name ?: missing.takeIf { selectedId != null && it != "Unset" }
    if (selectedId == null && pendingPath == null && !cleared && name.isNotBlank()) {
        AutomaticTaskType(name, types, choose, clear, rowLabel = "Task Type", onShown = onShown, change = change)
    } else if (aligned) {
        com.timebox.android.ui.components.SheetProperty("Task Type", selected ?: "Unset", onClear = clear.takeIf { selected != null }, onClick = change)
    } else {
        SheetRowLink("Task Type", change, value = selected ?: "Unset")
    }
}

/** The draft stays untouched until the user overrides or clears this preview. */
@Composable
fun AutomaticTaskType(name: String, types: List<TaskType>, choose: (TaskType) -> Unit,
                      clear: () -> Unit, rowLabel: String? = null, emptyLabel: String = "Unset",
                      onShown: (ShownTaskType?) -> Unit = {}, change: () -> Unit = {}) {
    if (name.isBlank()) return
    val repository = LocalAccountPlanner.current?.repository
        ?: (LocalContext.current.applicationContext as? TimeboxApplication)?.repository
    val normalized = inferenceName(name)
    val report by rememberUpdatedState(onShown)
    val catalog = types.associate { it.id to it.name }
    key(repository, normalized, catalog) {
        var loading by remember { mutableStateOf(false) }
        var result by remember { mutableStateOf<com.timebox.android.data.remote.TaskTypeRecommendationDto?>(null) }
        LaunchedEffect(Unit) {
            if (repository == null) return@LaunchedEffect
            delay(450)
            loading = true
            try {
                result = repository.recommendTaskType(normalized, automatic = true)
            } catch (cancelled: CancellationException) { throw cancelled }
            catch (_: Exception) { /* Saving and manual selection remain available. */ }
            finally { loading = false }
        }
        val typeId = result?.taskTypeId?.takeIf { it in catalog }
        val path = typeId?.let(catalog::get) ?: result?.newPath
        LaunchedEffect(typeId, path) { report(path?.let { ShownTaskType(normalized, typeId, it.takeIf { typeId == null }) }) }
        Column {
            val summary = when {
                loading -> "Identifying…"
                path != null -> "✦ Inferred · $path"
                else -> emptyLabel
            }
            Row(verticalAlignment = Alignment.CenterVertically) {
                if (rowLabel != null) SheetRowLink(rowLabel, change, Modifier.weight(1f), value = summary)
                else Text(summary, Modifier.weight(1f).clickable(onClick = change), style = TimeboxTheme.type.body)
                if (result?.newPath != null) Surface(shape = TimeboxShapes.card, color = TimeboxTheme.colors.low) {
                    Text("New", Modifier.padding(6.dp), style = TimeboxTheme.type.bodySmall)
                }
                if (rowLabel == null) TextButton(onClick = change) { Text("Change") }
                TextButton(onClick = clear) { Text("Clear") }
            }
            types.filter { it.id in result?.alternatives.orEmpty() && it.id != result?.taskTypeId }
                .forEach { option -> TextButton({ choose(option) }) { Text(option.name) } }
        }
    }
}
