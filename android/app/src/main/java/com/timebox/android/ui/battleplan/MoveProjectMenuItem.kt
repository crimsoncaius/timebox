package com.timebox.android.ui.battleplan

import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.AnimatedContentTransitionScope.SlideDirection
import androidx.compose.animation.core.tween
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.ArrowBack
import androidx.compose.material.icons.outlined.Check
import androidx.compose.material.icons.outlined.Folder
import androidx.compose.material.icons.outlined.Inbox
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import com.timebox.android.data.BattleTask
import com.timebox.android.data.Project
import com.timebox.android.ui.theme.TimeboxShapes
import com.timebox.android.ui.theme.TimeboxTheme

/** Both panes share the task menu's popup, anchor and border. */
@Composable
internal fun ProjectMenuTransition(
    task: BattleTask,
    projects: List<Project>,
    saving: Boolean,
    onMove: (Int?) -> Unit,
    actions: @Composable (showProjects: () -> Unit) -> Unit,
) {
    var choosing by remember(task.id) { mutableStateOf(false) }
    AnimatedContent(
        targetState = choosing,
        transitionSpec = {
            val direction = if (targetState) SlideDirection.Start else SlideDirection.End
            slideIntoContainer(direction, tween(190)) togetherWith slideOutOfContainer(direction, tween(190))
        },
        label = "Task menu",
    ) { showProjects ->
        Column(Modifier.fillMaxWidth()) {
            if (showProjects) {
                ProjectDestinations(task, projects, saving, onBack = { choosing = false }, onMove = onMove)
            } else {
                actions { choosing = true }
            }
        }
    }
}

@Composable
private fun ProjectDestinations(
    task: BattleTask,
    projects: List<Project>,
    saving: Boolean,
    onBack: () -> Unit,
    onMove: (Int?) -> Unit,
) {
    val colors = TimeboxTheme.colors
    val current = if (task.projectId == null) "Admin"
        else projects.find { it.id == task.projectId }?.name ?: task.project?.name ?: "Unavailable"
    val destinations = (listOf(null to "Admin") + projects.map { it.id to it.name })
        .filter { it.first != task.projectId }
    var query by remember(destinations.size > 6) { mutableStateOf("") }
    val matches = destinations.filter { it.second.contains(query.trim(), ignoreCase = true) }
    DropdownMenuItem(
        text = { Text("Move to project", style = TimeboxTheme.type.label) },
        leadingIcon = { Icon(Icons.AutoMirrored.Outlined.ArrowBack, null, Modifier.size(20.dp)) },
        onClick = onBack,
    )
    Row(
        Modifier.fillMaxWidth().padding(horizontal = 12.dp)
            .background(colors.accentTint, TimeboxShapes.field)
            .heightIn(min = 44.dp).padding(horizontal = 10.dp, vertical = 8.dp)
            .semantics(mergeDescendants = true) { heading() },
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Icon(Icons.Outlined.Check, null, Modifier.size(18.dp), tint = colors.accent)
        Text(current, Modifier.weight(1f), style = TimeboxTheme.type.label, color = colors.accent)
        Text("Current", style = TimeboxTheme.type.bodySmall, color = colors.accent)
    }
    if (destinations.size > 6) {
        OutlinedTextField(query, { query = it }, label = { Text("Find project") },
            singleLine = true, modifier = Modifier.fillMaxWidth().padding(horizontal = 12.dp))
    }
    if (matches.isEmpty()) {
        Text(if (destinations.isEmpty()) "No other projects available" else "No projects found",
            Modifier.padding(16.dp), style = TimeboxTheme.type.bodySmall, color = colors.onVariant)
    }
    Column(Modifier.heightIn(max = 288.dp).verticalScroll(rememberScrollState())) {
        matches.forEach { (id, name) ->
            DropdownMenuItem(
                text = { Text(name, style = TimeboxTheme.type.body) },
                leadingIcon = {
                    Icon(if (id == null) Icons.Outlined.Inbox else Icons.Outlined.Folder,
                        null, Modifier.size(18.dp), tint = colors.onVariant)
                },
                enabled = !saving,
                onClick = { onMove(id) },
                contentPadding = PaddingValues(horizontal = 22.dp),
            )
        }
    }
}
