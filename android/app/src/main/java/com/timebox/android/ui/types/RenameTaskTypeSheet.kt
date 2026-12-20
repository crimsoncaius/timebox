package com.timebox.android.ui.types

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.ExpandLess
import androidx.compose.material.icons.outlined.ExpandMore
import androidx.compose.material.icons.outlined.SubdirectoryArrowRight
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.timebox.android.data.TaskType
import com.timebox.android.data.remote.TaskTypeMergePreview
import com.timebox.android.ui.theme.TimeboxShapes
import com.timebox.android.ui.theme.TimeboxTheme
import kotlinx.coroutines.flow.first

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun RenameTaskTypeSheet(state: TypesUiState, onChange: (String) -> Unit, onSave: () -> Unit, onCancel: () -> Unit, onMerge: () -> Unit = {}, onBack: () -> Unit = {}) {
    val type = state.renaming ?: return
    val colors = TimeboxTheme.colors
    val busy by rememberUpdatedState(state.saving)
    val sheet = rememberModalBottomSheetState(skipPartiallyExpanded = true, confirmValueChange = { it != SheetValue.Hidden || !busy })
    val focus = remember { FocusRequester() }
    val keyboard = LocalSoftwareKeyboardController.current
    val types = state.groups.flatMap { it.items }
    val nested = types.filter { it.name.startsWith("${type.name}/") }
    val path = state.renamePath
    val target = types.firstOrNull { it.name == path && it.id != type.id }
    val blocked = target != null && (target.name == "unspecified" || target.name.startsWith("${type.name}/") || type.name.startsWith("${target.name}/"))
    val error = when {
        path.split('/').any { it.isEmpty() } -> "Enter a path with no empty segments."
        blocked -> "Choose a separate branch. A type cannot merge with its ancestors, descendants, or unspecified."
        else -> null
    }
    val changed = path != type.name
    val canSave = !busy && changed && error == null
    LaunchedEffect(type.id, state.mergePreview != null) {
        if (state.mergePreview == null) {
            snapshotFlow { sheet.currentValue }.first { it == SheetValue.Expanded }
            focus.requestFocus()
        } else keyboard?.hide()
    }
    ModalBottomSheet(onDismissRequest = { if (!busy) onCancel() }, sheetState = sheet, sheetMaxWidth = 640.dp,
        shape = TimeboxShapes.sheet, containerColor = colors.sheet.copy(alpha = 1f), contentColor = colors.on, scrimColor = colors.scrim) {
        val preview = state.mergePreview
        if (preview != null) MergeSummary(preview, state.saving, state.renameError, onMerge, onBack)
        else Column(Modifier.fillMaxWidth().padding(horizontal = 24.dp).padding(bottom = 16.dp)) {
            val text = TimeboxTheme.type
            Column(
                Modifier.weight(1f, fill = false).verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Text("Rename task type", style = text.screenTitle.copy(fontSize = 22.sp, lineHeight = 28.sp))
                OutlinedTextField(
                    state.renameInput, onChange,
                    modifier = Modifier.fillMaxWidth().focusRequester(focus),
                    label = { Text("Task type path") },
                    textStyle = text.body.copy(fontSize = 16.sp),
                    singleLine = true, enabled = !busy, isError = error != null || state.renameError != null,
                    shape = TimeboxShapes.field, keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done),
                    keyboardActions = KeyboardActions(onDone = { if (canSave) onSave() }),
                )
                when {
                    error != null -> Text(error, style = text.body, color = colors.error)
                    target != null -> {
                        Text("This path already exists", style = text.label)
                        Text("Review how ${type.name} will merge with ${target.name} before confirming.",
                            style = text.body, color = colors.onVariant)
                    }
                    else -> {
                        val action = if (changed) "Renames ${type.name}" else "Updates this type"
                        val count = when (nested.size) {
                            0 -> ""
                            1 -> " and 1 nested type"
                            else -> " and ${nested.size} nested types"
                        }
                        Text("$action$count, including in past work.", style = text.body, color = colors.onVariant)
                        if (changed && path != state.renameInput) Text("Saved as $path", style = text.label)
                        if (nested.isNotEmpty()) NestedTypes(type, path, nested)
                    }
                }
                state.renameError?.let { Text(it, color = colors.error, style = text.body) }
            }
            Row(
                Modifier.fillMaxWidth().padding(top = 20.dp),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                TextButton(onClick = onCancel, enabled = !busy) { Text("Cancel", style = text.button) }
                Button(
                    onClick = onSave, enabled = canSave, modifier = Modifier.widthIn(min = 112.dp),
                    colors = ButtonDefaults.buttonColors(containerColor = colors.accent, contentColor = colors.onAccent),
                ) {
                    Text(when {
                        busy -> "Loading…"
                        target != null -> "Review merge"
                        else -> "Rename"
                    }, style = text.button)
                }
            }
        }
    }
}

@Composable
private fun NestedTypes(parent: TaskType, destination: String, nested: List<TaskType>) {
    val colors = TimeboxTheme.colors
    val text = TimeboxTheme.type
    var expanded by remember(parent.id) { mutableStateOf(false) }
    val label = if (nested.size == 1) "1 nested type" else "${nested.size} nested types"
    Column(Modifier.fillMaxWidth()) {
        HorizontalDivider(color = colors.hairline)
        Row(
            Modifier.fillMaxWidth()
                .clickable(role = Role.Button) { expanded = !expanded }
                .semantics { stateDescription = if (expanded) "Expanded" else "Collapsed" }
                .heightIn(min = 52.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(if (expanded) "Hide $label" else "Show $label", Modifier.weight(1f), style = text.label)
            Icon(if (expanded) Icons.Outlined.ExpandLess else Icons.Outlined.ExpandMore, null, tint = colors.accent)
        }
        HorizontalDivider(color = colors.hairline)
        if (expanded) {
            Spacer(Modifier.height(8.dp))
            nested.forEach { child ->
                val depth = child.depth - parent.depth - 1
                Row(
                    Modifier.fillMaxWidth().padding(start = (depth.coerceAtMost(4) * 16).dp, top = 4.dp, bottom = 4.dp)
                        .clearAndSetSemantics { contentDescription = destination + child.name.removePrefix(parent.name) },
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    if (depth > 0) {
                        Icon(Icons.Outlined.SubdirectoryArrowRight, null, Modifier.size(16.dp), tint = colors.onVariant)
                        Spacer(Modifier.width(6.dp))
                    }
                    Text(child.name.substringAfterLast('/'), style = text.body)
                }
            }
        }
    }
}

@Composable
private fun MergeSummary(preview: TaskTypeMergePreview, busy: Boolean, error: String?, onMerge: () -> Unit, onBack: () -> Unit) {
    val colors = TimeboxTheme.colors
    var details by remember(preview.previewToken) { mutableStateOf(preview.changes.size > 1) }
    val counts = listOf("Tasks" to preview.taskCount, "Planned Blocks" to preview.plannedBlockCount, "Actual Blocks" to preview.actualBlockCount, "Recurring Task Series" to preview.recurringSeriesCount, "Time Goals (kept separately)" to preview.timeGoalCount)
    Column(Modifier.fillMaxWidth().fillMaxHeight(0.93f)) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 24.dp).padding(bottom = 16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text("Merge task types", style = MaterialTheme.typography.headlineSmall)
            Text("${preview.sourceName} → ${preview.targetName}", style = MaterialTheme.typography.titleMedium, color = colors.onVariant)
        }
        Column(Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(horizontal = 24.dp), verticalArrangement = Arrangement.spacedBy(20.dp)) {
            Column(Modifier.fillMaxWidth().background(colors.low, TimeboxShapes.card).padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text("CATEGORY TO KEEP", style = MaterialTheme.typography.labelSmall, color = colors.onVariant)
                Text(preview.targetName, style = MaterialTheme.typography.titleLarge)
                Text("All work from ${preview.sourceName} joins this branch.", style = MaterialTheme.typography.bodyMedium)
            }
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text("Affected work", style = MaterialTheme.typography.titleMedium)
                counts.chunked(2).forEach { row -> Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    row.forEach { (label, count) -> Column(Modifier.weight(1f).background(colors.low, TimeboxShapes.card).padding(12.dp)) {
                        Text(count.toString(), style = MaterialTheme.typography.headlineSmall)
                        Text(label, style = MaterialTheme.typography.bodySmall, color = colors.onVariant)
                    } }
                } }
                Text("Includes ${preview.completedTaskCount} completed, ${preview.archivedTaskCount} archived and ${preview.trashedTaskCount} trashed Tasks. These counts may overlap.", style = MaterialTheme.typography.bodySmall, color = colors.onVariant)
            }
            Column {
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text("Branch changes", style = MaterialTheme.typography.titleMedium)
                        Text("${preview.changes.count { it.action == "combine" }} combine · ${preview.changes.count { it.action == "move" }} move", style = MaterialTheme.typography.bodySmall, color = colors.onVariant)
                    }
                    TextButton(onClick = { details = !details }) { Text(if (details) "Hide ↑" else "View ↓") }
                }
                if (details) Column(Modifier.fillMaxWidth().background(colors.low, TimeboxShapes.card).padding(16.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
                    preview.changes.forEachIndexed { index, change ->
                        if (index > 0) HorizontalDivider(color = colors.hairline)
                        Text(change.targetName, style = MaterialTheme.typography.titleSmall)
                        Text("${if (change.action == "combine") "Combine" else "Move"} from ${change.sourceName}", style = MaterialTheme.typography.bodySmall, color = colors.onVariant)
                    }
                }
            }
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("Your work is preserved", style = MaterialTheme.typography.titleSmall)
                Text("History combines. Task and Block links stay intact. Other classifications stay unchanged.", style = MaterialTheme.typography.bodySmall, color = colors.onVariant)
                Text("Activity tracking continues", style = MaterialTheme.typography.labelMedium)
            }
            Spacer(Modifier.height(8.dp))
        }
        HorizontalDivider(color = colors.hairline)
        Column(Modifier.fillMaxWidth().padding(horizontal = 24.dp, vertical = 12.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            error?.let { Text(it, color = colors.error, style = MaterialTheme.typography.bodyMedium) }
            Text("Permanent merge. No undo.", style = MaterialTheme.typography.labelLarge)
            Text("${preview.sourceName} disappears; its work is preserved.", style = MaterialTheme.typography.bodySmall, color = colors.onVariant)
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
                TextButton(onClick = onBack, enabled = !busy) { Text("Back") }
                Button(onClick = onMerge, enabled = !busy, modifier = Modifier.weight(1f).heightIn(min = 48.dp)) { Text(if (busy) "Merging…" else "Confirm merge") }
            }
        }
    }
}
