package com.timebox.android.ui.battleplan

import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.SizeTransform
import androidx.compose.animation.animateContentSize
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.Label
import androidx.compose.material.icons.automirrored.outlined.ListAlt
import androidx.compose.material.icons.automirrored.outlined.Sort
import androidx.compose.material.icons.outlined.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.*
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.timebox.android.data.BattlePlanSort
import com.timebox.android.data.TaskCollection
import com.timebox.android.ui.components.SheetPrimary
import com.timebox.android.ui.components.SheetSegmented
import com.timebox.android.ui.components.TimeboxChip
import com.timebox.android.ui.components.TimeboxDialog
import com.timebox.android.ui.theme.TimeboxDimens
import com.timebox.android.ui.theme.TimeboxShapes
import com.timebox.android.ui.theme.TimeboxTheme

private enum class ViewTab { Projects, Filters, Display }

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun BattlePlanViewControl(
    state: BattlePlanUiState,
    filters: BattlePlanFilterActions,
    projects: BattlePlanProjectActions,
    archiveCompleted: () -> Unit,
    openRecurring: () -> Unit,
) {
    val colors = TimeboxTheme.colors
    var tab by rememberSaveable { mutableStateOf<ViewTab?>(null) }
    var lastOptions by rememberSaveable { mutableStateOf(ViewTab.Filters) }
    val count = state.activeFilterCount
    Row(
        Modifier.clip(TimeboxShapes.chip).background(mobileTaskCardSurface(colors))
            .border(1.dp, colors.hairline, TimeboxShapes.chip),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Row(
            Modifier.weight(1f, fill = false)
                .clickable(role = Role.Button, onClickLabel = "Projects") { tab = ViewTab.Projects }
                .heightIn(min = 48.dp).padding(start = 16.dp, end = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            Text(state.selectedScope.label, Modifier.weight(1f, fill = false), style = TimeboxTheme.type.label,
                fontSize = 16.sp, color = colors.on, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Icon(Icons.Outlined.KeyboardArrowDown, null, Modifier.size(18.dp), tint = colors.onVariant)
        }
        Spacer(Modifier.width(1.dp).height(22.dp).background(colors.hairline))
        Row(
            Modifier.clickable(role = Role.Button) { tab = lastOptions }
                .semantics {
                    contentDescription = "Filter tasks"
                    stateDescription = if (count == 1) "1 active filter" else "$count active filters"
                }
                .heightIn(min = 48.dp).padding(horizontal = 14.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(5.dp),
        ) {
            Icon(Icons.Outlined.FilterList, null, Modifier.size(21.dp), tint = colors.on)
            if (count > 0) Text(
                "$count", Modifier.clip(TimeboxShapes.chip).background(colors.accent)
                    .padding(horizontal = 6.dp, vertical = 2.dp).clearAndSetSemantics {},
                style = TimeboxTheme.type.laneLabel, color = colors.onAccent,
            )
        }
    }
    val selected = tab ?: return
    ModalBottomSheet(
        onDismissRequest = { tab = null },
        sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true),
        containerColor = colors.lowest, scrimColor = colors.scrim,
        shape = RoundedCornerShape(topStart = 26.dp, topEnd = 26.dp),
    ) {
        Row(Modifier.padding(horizontal = 16.dp), verticalAlignment = Alignment.CenterVertically) {
            SheetSegmented(ViewTab.entries.map { it.name }, selected.ordinal, { index ->
                tab = ViewTab.entries[index]
                if (tab != ViewTab.Projects) lastOptions = ViewTab.entries[index]
            }, Modifier.weight(1f))
            Spacer(Modifier.width(8.dp))
            IconButton(onClick = { tab = null }, modifier = Modifier.clip(TimeboxShapes.chip).background(colors.low)) {
                Icon(Icons.Outlined.Close, "Close", tint = colors.on)
            }
        }
        AnimatedContent(
            targetState = selected,
            transitionSpec = {
                (fadeIn(tween(160, delayMillis = 80)) togetherWith fadeOut(tween(100)))
                    .using(SizeTransform { _, _ -> tween(240) })
            },
            label = "Battle Plan view options",
        ) { page ->
            Column(Modifier.fillMaxWidth().navigationBarsPadding().padding(horizontal = 16.dp).padding(bottom = 16.dp)) {
                Column(Modifier.weight(1f, fill = false).verticalScroll(rememberScrollState()).padding(top = 16.dp)) {
                    if (page == ViewTab.Projects) {
                        ProjectOptions(state, filters, projects, archiveCompleted, openRecurring) { tab = null }
                    } else {
                        Text("${state.selectedScope.label} · All statuses", Modifier.padding(start = 4.dp, bottom = 10.dp),
                            style = TimeboxTheme.type.bodySmall, color = colors.onVariant)
                        Column(
                            Modifier.fillMaxWidth().clip(TimeboxShapes.group).background(colors.low)
                                .animateContentSize(tween(240)),
                        ) {
                            if (page == ViewTab.Filters) FilterOptions(state, filters)
                            else DisplayOptions(state, filters)
                        }
                    }
                }
                if (page != ViewTab.Projects) {
                    val total = state.filteredTasks.size
                    Row(Modifier.fillMaxWidth().padding(top = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                        Text("$total ${if (total == 1) "task" else "tasks"}", Modifier.weight(1f).padding(start = 4.dp),
                            color = colors.onVariant, style = TimeboxTheme.type.bodySmall)
                        if (page == ViewTab.Filters) {
                            TextButton(onClick = filters.clearFilters, enabled = count > 0) { Text("Clear filters") }
                        } else {
                            TextButton(onClick = { filters.setDisplay(BattlePlanSort.Manual, true, false) }) { Text("Reset display") }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun ProjectOptions(
    state: BattlePlanUiState,
    filters: BattlePlanFilterActions,
    projects: BattlePlanProjectActions,
    archiveCompleted: () -> Unit,
    openRecurring: () -> Unit,
    dismiss: () -> Unit,
) {
    fun choose(action: () -> Unit) { dismiss(); action() }
    var archiving by remember { mutableStateOf(false) }
    val completed = state.completedForArchive.size
    Column(Modifier.testTag("battle-plan-scope-menu"), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        ScopeMenuInsetSection("Tasks", "battle-plan-scope-menu-tasks") {
            ScopeMenuItem("All Tasks", Icons.AutoMirrored.Outlined.ListAlt, state.selectedScope == BattlePlanScope.All) {
                choose { filters.selectScope(BattlePlanScope.All) }
            }
            ScopeMenuInsetDivider()
            ScopeMenuItem("Admin", Icons.Outlined.Inbox, state.selectedScope == BattlePlanScope.Admin) {
                choose { filters.selectScope(BattlePlanScope.Admin) }
            }
            ScopeMenuInsetDivider()
            ScopeMenuItem("Recurring", Icons.Outlined.Repeat) { choose(openRecurring) }
        }
        ScopeMenuInsetSection(if (state.projectOrderSaving) "Projects · Saving…" else "Projects", "battle-plan-scope-menu-projects") {
            ProjectNavigationList(
                projects = state.projects, selectedId = state.selectedScope.projectId, saving = state.projectOrderSaving,
                onSelect = { project -> choose { filters.selectScope(BattlePlanScope.project(project)) } },
                onReorder = projects.reorder,
                onEdit = { project -> choose { projects.edit(project) } },
                onDelete = { project -> choose { projects.prepareDelete(project) } },
            )
            state.error?.let { Text(it, color = TimeboxTheme.colors.error) }
            ScopeMenuItem("New project", Icons.Outlined.Add) { choose(projects.create) }
        }
        ScopeMenuInsetSection("Library", "battle-plan-scope-menu-library") {
            ScopeMenuItem("Archive", Icons.Outlined.Archive) { choose { filters.selectCollection(TaskCollection.Archived) } }
            ScopeMenuInsetDivider()
            ScopeMenuItem("Trash", Icons.Outlined.Delete, destructive = true) { choose { filters.selectCollection(TaskCollection.Trash) } }
            if (completed > 0) {
                ScopeMenuInsetDivider()
                ScopeMenuItem("Archive completed ($completed)", Icons.Outlined.Archive) { archiving = true }
            }
        }
    }
    if (archiving && completed > 0) TimeboxDialog(
        title = "Archive $completed completed Tasks?", body = null, onDismiss = { archiving = false },
        primary = SheetPrimary.Action("Archive completed") { choose(archiveCompleted) },
    )
}

@Composable
private fun ScopeMenuInsetSection(
    label: String,
    testTag: String,
    content: @Composable () -> Unit,
) {
    val colors = TimeboxTheme.colors
    Column {
        Text(
            text = label.uppercase(),
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
            style = TimeboxTheme.type.laneLabel,
            color = colors.onVariant,
            modifier = Modifier
                .padding(start = 4.dp, bottom = 6.dp)
                .semantics { heading() },
        )
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .clip(TimeboxShapes.card)
                .background(colors.low)
                .testTag(testTag),
        ) {
            content()
        }
    }
}

@Composable
private fun ScopeMenuInsetDivider() {
    HorizontalDivider(
        modifier = Modifier.padding(start = 48.dp),
        color = TimeboxTheme.colors.hairline,
    )
}

@Composable
private fun ScopeMenuItem(
    label: String,
    icon: ImageVector,
    selected: Boolean = false,
    destructive: Boolean = false,
    onClick: () -> Unit,
) {
    val colors = TimeboxTheme.colors
    val contentColor = if (destructive) colors.error else colors.on
    DropdownMenuItem(
        text = {
            Text(
                text = label,
                style = TimeboxTheme.type.label,
                color = contentColor,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
            )
        },
        leadingIcon = {
            Box(
                modifier = Modifier
                    .size(28.dp)
                    .clip(TimeboxShapes.chip)
                    .background(if (selected) colors.lowest else colors.raised),
                contentAlignment = Alignment.Center,
            ) {
                Icon(
                    imageVector = icon,
                    contentDescription = null,
                    tint = contentColor,
                    modifier = Modifier.size(17.dp),
                )
            }
        },
        trailingIcon = if (selected) {
            { Icon(Icons.Outlined.Check, contentDescription = "Selected", tint = colors.on) }
        } else null,
        onClick = onClick,
        contentPadding = PaddingValues(horizontal = 13.dp, vertical = 2.dp),
        modifier = Modifier
            .fillMaxWidth()
            .heightIn(min = TimeboxDimens.touchTarget)
            .background(if (selected) colors.selected else Color.Transparent),
    )
}

@Composable
private fun OptionRow(
    icon: ImageVector,
    title: String,
    value: String,
    expanded: Boolean = false,
    onClick: () -> Unit,
) {
    val colors = TimeboxTheme.colors
    Row(
        Modifier.fillMaxWidth().clickable(role = Role.Button, onClick = onClick)
            .heightIn(min = 50.dp).padding(horizontal = 14.dp, vertical = 8.dp),
        horizontalArrangement = Arrangement.spacedBy(10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(icon, null, Modifier.size(18.dp), tint = colors.onVariant)
        Text(title, Modifier.weight(1f), style = TimeboxTheme.type.label, color = colors.on)
        Text(value, Modifier.widthIn(max = 128.dp), style = TimeboxTheme.type.bodySmall,
            color = colors.onVariant, maxLines = 2, overflow = TextOverflow.Ellipsis)
        Icon(if (expanded) Icons.Outlined.KeyboardArrowUp else Icons.Outlined.KeyboardArrowDown,
            null, Modifier.size(16.dp), tint = colors.onVariant)
    }
}

private fun Set<String>.summary(): String = when (size) {
    0 -> "Any"
    1 -> first().replaceFirstChar(Char::uppercase)
    else -> "$size selected"
}

@Composable
private fun FilterOptions(state: BattlePlanUiState, filters: BattlePlanFilterActions) {
    var expanded by rememberSaveable { mutableStateOf<String?>(null) }
    fun toggle(title: String) { expanded = title.takeUnless { expanded == title } }
    @Composable
    fun priority(icon: ImageVector, title: String, values: Set<String>, onToggle: (String) -> Unit) {
        OptionRow(icon, title, values.summary(), expanded == title) { toggle(title) }
        if (expanded == title) {
            Row(Modifier.padding(start = 12.dp, bottom = 12.dp, end = 12.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                listOf("low", "medium", "high").forEach { value ->
                    TimeboxChip(
                        value.replaceFirstChar(Char::uppercase), value in values, { onToggle(value) },
                        modifier = Modifier.weight(1f).heightIn(min = 44.dp), shape = TimeboxShapes.field,
                        contentPadding = PaddingValues(horizontal = 4.dp, vertical = 8.dp),
                    )
                }
            }
        }
        ScopeMenuInsetDivider()
    }
    priority(Icons.Outlined.Bolt, "Urgency", state.urgencyFilter, filters.toggleUrgency)
    priority(Icons.Outlined.Flag, "Importance", state.importanceFilter, filters.toggleImportance)
    val selected = state.taskTypeFilter
    val type = selected.singleOrNull()?.let { id -> state.taskTypes.find { it.id.toString() == id }?.name }
    OptionRow(Icons.AutoMirrored.Outlined.Label, "Task type",
        type ?: if (selected.isEmpty()) "Any" else "${selected.size} selected", expanded == "Task type") { toggle("Task type") }
    if (expanded == "Task type") {
        Box(Modifier.padding(start = 12.dp, end = 12.dp, bottom = 12.dp)) {
            TaskTypeFilterSection(
                taskTypes = state.taskTypes, tasks = state.tasks.inScope(state.selectedScope),
                selected = state.taskTypeFilter, onToggle = filters.toggleTaskType,
            )
        }
    }
}

@Composable
private fun DisplayOptions(state: BattlePlanUiState, filters: BattlePlanFilterActions) {
    DisplayChoice(Icons.AutoMirrored.Outlined.Sort, "Order by", state.sort.label, BattlePlanSort.entries.map { it.label }) { index ->
        filters.setDisplay(BattlePlanSort.entries[index], state.showDetails, state.hideCompleted)
    }
    ScopeMenuInsetDivider()
    val visibility = listOf("Show", "Hide")
    DisplayChoice(Icons.AutoMirrored.Outlined.ListAlt, "Task details", if (state.showDetails) "Show" else "Hide", visibility) {
        filters.setDisplay(state.sort, it == 0, state.hideCompleted)
    }
    ScopeMenuInsetDivider()
    DisplayChoice(Icons.Outlined.CheckCircle, "Done", if (state.hideCompleted) "Hide" else "Show", visibility) {
        filters.setDisplay(state.sort, state.showDetails, it == 1)
    }
}

@Composable
private fun DisplayChoice(icon: ImageVector, title: String, value: String, options: List<String>, select: (Int) -> Unit) {
    var expanded by remember { mutableStateOf(false) }
    Box {
        OptionRow(icon, title, value, expanded) { expanded = true }
        DropdownMenu(expanded = expanded, onDismissRequest = { expanded = false }) {
            options.forEachIndexed { index, item ->
                DropdownMenuItem(
                    text = { Text(item) },
                    trailingIcon = { if (item == value) Icon(Icons.Outlined.Check, "Selected") },
                    onClick = {
                        expanded = false
                        select(index)
                    },
                )
            }
        }
    }
}
