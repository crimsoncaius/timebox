package com.timebox.android.ui.types

import com.timebox.android.ui.components.TimeboxDialog
import com.timebox.android.ui.components.DialogTone
import com.timebox.android.ui.components.SheetPrimary
import com.timebox.android.ui.components.LocalNavigationDockInset
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Add
import androidx.compose.material.icons.outlined.ChevronRight
import androidx.compose.material.icons.outlined.ExpandMore
import androidx.compose.material.icons.outlined.Delete
import androidx.compose.material.icons.outlined.Edit
import androidx.compose.material.icons.outlined.Search
import androidx.compose.material.icons.outlined.SubdirectoryArrowRight
import androidx.compose.material3.IconButton
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TextFieldDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.timebox.android.data.TaskType
import com.timebox.android.data.taskTypePathParts
import com.timebox.android.data.toModel
import com.timebox.android.ui.components.ErrorState
import com.timebox.android.ui.components.EmptyStateCard
import com.timebox.android.ui.components.Hairline
import com.timebox.android.ui.components.LoadingState
import com.timebox.android.ui.theme.TimeboxDimens
import com.timebox.android.ui.theme.TimeboxShapes
import com.timebox.android.ui.theme.TimeboxTheme

@Composable
fun TypesScreen(
    state: TypesUiState,
    onInputChange: (String) -> Unit,
    onAdd: () -> Unit,
    onToggleBranch: (Int) -> Unit,
    onDelete: (TaskType) -> Unit,
    onConfirmDelete: (String, Int?) -> Unit,
    onMigrateTarget: (Int?) -> Unit,
    onDismissCascade: () -> Unit,
    onRetry: () -> Unit,
    onRename: (TaskType) -> Unit = {},
    onRenameChange: (String) -> Unit = {},
    onSaveRename: () -> Unit = {},
    onCancelRename: () -> Unit = {},
    onConfirmMerge: () -> Unit = {},
    onBackFromMerge: () -> Unit = {},
) {
    val colors = TimeboxTheme.colors
    val visibleGroups = state.visibleGroups
    val parentPaths = remember(state.groups) {
        state.groups.flatMap { it.items }.mapTo(mutableSetOf()) { it.name.substringBeforeLast('/', "") }
    }

    Column(modifier = Modifier.fillMaxSize()) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = TimeboxDimens.screenPadding)
                .padding(bottom = 12.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            OutlinedTextField(
                value = state.input,
                onValueChange = onInputChange,
                singleLine = true,
                leadingIcon = {
                    Icon(Icons.Outlined.Search, contentDescription = null, tint = colors.onVariant, modifier = Modifier.size(19.dp))
                },
                placeholder = {
                    Text("Search or add (e.g. coding/ai)", style = TimeboxTheme.type.body, color = colors.onVariant)
                },
                textStyle = TimeboxTheme.type.body.copy(color = colors.on, fontSize = 14.sp),
                shape = TimeboxShapes.field,
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done),
                keyboardActions = KeyboardActions(onDone = { onAdd() }),
                colors = TextFieldDefaults.colors(
                    focusedContainerColor = colors.field,
                    unfocusedContainerColor = colors.field,
                    focusedIndicatorColor = colors.outline,
                    unfocusedIndicatorColor = colors.hairline,
                    cursorColor = colors.on,
                ),
                modifier = Modifier.weight(1f),
            )
            Box(
                modifier = Modifier
                    .size(48.dp)
                    .clip(TimeboxShapes.field)
                    .background(colors.accent)
                    .clickable(enabled = !state.saving, onClick = onAdd),
                contentAlignment = Alignment.Center,
            ) {
                Icon(
                    imageVector = Icons.Outlined.Add,
                    contentDescription = "Add task type",
                    tint = colors.onAccent,
                    modifier = Modifier.size(21.dp),
                )
            }
        }

        when {
            state.loading && state.groups.isEmpty() -> LoadingState(Modifier.weight(1f))
            state.error != null && state.groups.isEmpty() -> ErrorState(
                message = state.error,
                onRetry = onRetry,
                modifier = Modifier.weight(1f),
            )
            state.groups.isEmpty() -> EmptyStateCard(
                title = "No Task Types yet",
                description = "Add a path such as coding/ai to organize Blocks and Tasks.",
                modifier = Modifier.padding(horizontal = TimeboxDimens.screenPadding, vertical = 8.dp),
            )
            visibleGroups.isEmpty() -> EmptyStateCard(
                title = "No matching Task Types",
                description = "Tap + to add ${state.input.trim()} as a new Task Type.",
                modifier = Modifier.padding(horizontal = TimeboxDimens.screenPadding, vertical = 8.dp),
            )
            else -> LazyColumn(
                modifier = Modifier.weight(1f),
                verticalArrangement = Arrangement.spacedBy(8.dp),
                contentPadding = PaddingValues(
                    start = TimeboxDimens.screenPadding,
                    end = TimeboxDimens.screenPadding,
                    bottom = TimeboxDimens.bottomInset + LocalNavigationDockInset.current,
                ),
            ) {
                visibleGroups.forEach { group ->
                    item(key = "group-${group.root}") {
                        Column(
                            modifier = Modifier
                                .fillMaxWidth()
                                .clip(TimeboxShapes.card)
                                .background(colors.low),
                        ) {
                            group.items.forEachIndexed { index, type ->
                                if (index > 0) Hairline()
                                TypeRow(
                                    type = type,
                                    showPath = state.input.isNotBlank(),
                                    collapsed = type.id in state.collapsedIds,
                                    onToggle = if (state.input.isBlank() && type.name in parentPaths) {
                                        { onToggleBranch(type.id) }
                                    } else null,
                                    onDelete = { onDelete(type) },
                                    onRename = { onRename(type) },
                                )
                            }
                        }
                    }
                }
            }
        }
    }

    if (state.renaming != null) {
        RenameTaskTypeSheet(state, onRenameChange, onSaveRename, onCancelRename, onConfirmMerge, onBackFromMerge)
    }
    val preview = state.pendingCascade
    if (preview != null) key(preview.previewToken) {
        val pending = preview.taskType.toModel()
        val hasGoals = pending.timeGoalUsageCount > 0
        val hasBlocks = pending.usageCount > 0
        val otherTypes = state.groups.flatMap { it.items }.filter { it.id > 0 && it.id != pending.id }
        val destination = otherTypes.firstOrNull { it.id == state.migrateBlocksTo }
        var migrateMenu by remember { mutableStateOf(false) }
        TimeboxDialog(
            title = "Delete ${pending.name}?",
            body = null,
            onDismiss = onDismissCascade,
            kicker = "Task Type",
            tone = DialogTone.Destructive,
            busy = state.saving,
            primary = SheetPrimary.Action(
                when {
                    state.saving -> "Deleting…"
                    hasGoals && hasBlocks -> "Delete type, blocks and goals"
                    hasGoals -> "Delete type and goals"
                    hasBlocks -> "Delete blocks and type"
                    pending.hasTaskReferences -> "Clear references and delete"
                    else -> "Delete Task Type"
                },
                { onConfirmDelete(preview.previewToken, null) },
            ),
        ) {
            if (state.deletionChanged) {
                Text(
                    "The Task Type or its references changed. Nothing was deleted. Review the updated details before deleting.",
                    style = TimeboxTheme.type.bodySmall, color = colors.error,
                )
            }
            Text(
                text = buildString {
                    if (pending.hasTaskReferences) {
                        val active = pending.taskUsageCount - pending.archivedTaskUsageCount - pending.trashedTaskUsageCount
                        append("$active active, ${pending.archivedTaskUsageCount} archived and ${pending.trashedTaskUsageCount} trashed Tasks · ${pending.recurringTemplateUsageCount} Recurring Task Series. ")
                        append("Affected Tasks and Recurring Task Series will become Unset. ")
                        if (pending.taskUsageCount > 0) append("Restoring a Task will not restore its type. ")
                    }
                    if (hasBlocks) append("${pending.usageCount} time blocks. Delete all blocks using this type or move them to another type. ")
                    if (hasGoals) {
                        append(if (pending.timeGoalUsageCount == 1) "1 Time Goal. " else "${pending.timeGoalUsageCount} Time Goals. ")
                        append("Deleting goals removes their targets and results, including ended goals. Retargeting recalculates historical progress. ")
                    }
                    append("This cannot be undone.")
                },
                style = TimeboxTheme.type.bodySmall,
                color = colors.onVariant,
            )
            preview.goalSummaries.forEach { goal ->
                Text(goal, style = TimeboxTheme.type.bodySmall, color = colors.on)
            }
            if ((hasBlocks || hasGoals) && otherTypes.isNotEmpty()) {
                Box {
                    TextButton(enabled = !state.saving, onClick = { migrateMenu = true }) {
                        Text(destination?.name ?: "Choose migration target")
                    }
                    DropdownMenu(migrateMenu, { migrateMenu = false }) {
                        otherTypes.forEach { target -> DropdownMenuItem({ Text(target.name) }, { migrateMenu = false; onMigrateTarget(target.id) }) }
                    }
                }
                TextButton(
                    enabled = !state.saving && destination != null,
                    onClick = { destination?.let { onConfirmDelete(preview.previewToken, it.id) } },
                ) {
                    Text(when {
                        hasGoals && hasBlocks -> "Retarget goals and blocks, delete type"
                        hasGoals -> "Retarget goals and delete type"
                        else -> "Migrate blocks and delete"
                    })
                }
            }
        }
    }
}

@Composable
private fun TypeRow(
    type: TaskType,
    showPath: Boolean,
    collapsed: Boolean,
    onToggle: (() -> Unit)?,
    onDelete: () -> Unit,
    onRename: () -> Unit,
) {
    val colors = TimeboxTheme.colors
    val workoutSnapshot = com.timebox.android.ui.workouts.LocalWorkouts.current.snapshot?.takeIf { it.enabled }
    val linkedWorkoutType = type.id in workoutSnapshot?.settings?.taskTypeIds.orEmpty()
    val parts = taskTypePathParts(type.name)
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .heightIn(min = 52.dp)
            .padding(start = 16.dp, end = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        val toggleModifier = if (onToggle == null) Modifier else Modifier
            .clickable(
                role = Role.Button,
                onClickLabel = if (collapsed) "Expand ${type.name}" else "Collapse ${type.name}",
                onClick = onToggle,
            )
            .semantics { stateDescription = if (collapsed) "Collapsed" else "Expanded" }
        Row(
            modifier = Modifier.weight(1f).then(toggleModifier).heightIn(min = 52.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            if (!showPath && (onToggle != null || type.depth > 0)) {
                Spacer(Modifier.width((type.depth.coerceAtMost(4) * 16).dp))
                Icon(
                    imageVector = when {
                        onToggle == null -> Icons.Outlined.SubdirectoryArrowRight
                        collapsed -> Icons.Outlined.ChevronRight
                        else -> Icons.Outlined.ExpandMore
                    },
                    contentDescription = null,
                    tint = colors.onVariant,
                    modifier = Modifier.size(18.dp),
                )
                Spacer(Modifier.width(6.dp))
            }
            Text(
                text = buildAnnotatedString {
                    if (showPath && parts.ancestors.isNotEmpty()) {
                        withStyle(SpanStyle(color = colors.onVariant, fontSize = 12.5.sp)) {
                            appendLine(parts.ancestors.trimEnd())
                        }
                    }
                    append(parts.leaf)
                    if (linkedWorkoutType) {
                        withStyle(SpanStyle(color = colors.accent, fontSize = 11.sp)) { append(" · Workouts") }
                    }
                },
                style = TimeboxTheme.type.label,
                color = colors.on,
                fontWeight = if (onToggle != null) FontWeight.SemiBold else null,
                maxLines = if (showPath) Int.MAX_VALUE else 2,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.padding(vertical = 8.dp),
            )
        }
        Text(
            text = if (type.totalUsageCount > 0) "${type.totalUsageCount}×" else "—",
            style = TimeboxTheme.type.mono,
            fontSize = 11.5.sp,
            color = colors.onVariant,
            modifier = Modifier.padding(horizontal = 8.dp),
        )
        if (type.name == "unspecified") {
            Spacer(Modifier.width(96.dp))
        } else {
            IconButton(onClick = onRename) {
                Icon(
                    imageVector = Icons.Outlined.Edit,
                    contentDescription = "Rename ${type.name}",
                    tint = colors.on,
                    modifier = Modifier.size(18.dp),
                )
            }
            IconButton(onClick = onDelete) {
                Icon(
                    imageVector = Icons.Outlined.Delete,
                    contentDescription = "Delete ${type.name}",
                    tint = colors.error,
                    modifier = Modifier.size(18.dp),
                )
            }
        }
    }
}
