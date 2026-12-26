package com.timebox.android.ui.components

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.*
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.MutableState
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.paneTitle
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.unit.dp
import androidx.compose.material3.IconButton
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.ui.text.style.TextOverflow
import com.timebox.android.ui.AppRoutes
import com.timebox.android.ui.theme.TimeboxTheme

internal val LocalNavigationBlockers = compositionLocalOf<MutableState<Int>?> { null }

/** Editors and local detail surfaces temporarily suspend global navigation. */
@Composable
internal fun HideNavigate() {
    val blockers = LocalNavigationBlockers.current
    DisposableEffect(blockers) {
        blockers?.let { it.value++ }
        onDispose { blockers?.let { it.value-- } }
    }
}

internal data class NavigationDestination(val label: String, val route: String, val icon: ImageVector)

internal val navigationDestinations = listOf(
    NavigationDestination("Day", AppRoutes.DayPattern, Icons.Outlined.CalendarToday),
    NavigationDestination("Tasks", AppRoutes.BattlePlan, Icons.Outlined.Checklist),
    NavigationDestination("Calendar", AppRoutes.Chronicle, Icons.Outlined.CalendarMonth),
    NavigationDestination("Trends", AppRoutes.Trends, Icons.Outlined.ShowChart),
    NavigationDestination("App Activity", AppRoutes.AppActivity, Icons.Outlined.Apps),
    NavigationDestination("Habits", AppRoutes.Habits, Icons.Outlined.DoneAll),
    NavigationDestination("Workouts", AppRoutes.Workouts, Icons.Outlined.FitnessCenter),
    NavigationDestination("Recurring Tasks", AppRoutes.Recurring, Icons.Outlined.Repeat),
    NavigationDestination("Time Goals", AppRoutes.TimeGoals, Icons.Outlined.Flag),
    NavigationDestination("Conversation", AppRoutes.Assistant, Icons.Outlined.ChatBubbleOutline),
    NavigationDestination("Change History", AppRoutes.Review, Icons.Outlined.FactCheck),
    NavigationDestination("Task Types", AppRoutes.Types, Icons.Outlined.Category),
    NavigationDestination("Settings", AppRoutes.Settings, Icons.Outlined.Settings),
)

@Composable
internal fun NavigationDirectory(
    currentRoute: String,
    onSelect: (String) -> Unit,
    onEditShortcuts: () -> Unit = {},
    layout: NavigationLayout = NavigationLayout.decode(null),
    name: String = "Timebox",
) {
    val colors = TimeboxTheme.colors
    Column(Modifier.fillMaxWidth().pointerInput(Unit) { detectTapGestures {} }
        .semantics { paneTitle = "Navigation" }.padding(10.dp)) {
        Row(Modifier.fillMaxWidth().padding(start = 12.dp, bottom = 8.dp),
            verticalAlignment = Alignment.CenterVertically) {
            Box(Modifier.size(26.dp).background(colors.planned, CircleShape), contentAlignment = Alignment.Center) {
                Text(name.take(1).uppercase(), color = colors.bg, style = TimeboxTheme.type.label)
            }
            Text(name, Modifier.weight(1f).padding(horizontal = 10.dp).semantics { heading() },
                maxLines = 1, overflow = TextOverflow.Ellipsis, style = TimeboxTheme.type.body, color = colors.on)
            IconButton(onClick = onEditShortcuts, modifier = Modifier.background(colors.high, CircleShape)) {
                Icon(Icons.Outlined.SwapVert, "Customize", tint = colors.on)
            }
        }
        Hairline()
        Column(Modifier.padding(top = 6.dp).verticalScroll(rememberScrollState())) {
            (layout.pinned + layout.more + AppRoutes.Settings).forEach { route ->
                val destination = navigationDestinations.first { it.route == route }
                val current = currentRoute == route
                Row(Modifier.fillMaxWidth().clip(CircleShape)
                    .background(if (current) colors.on.copy(alpha = .10f) else Color.Transparent)
                    .semantics { selected = current }
                    .clickable { onSelect(route) }.heightIn(min = 48.dp).padding(horizontal = 13.dp, vertical = 6.dp),
                    verticalAlignment = Alignment.CenterVertically) {
                    Icon(destination.icon, null, Modifier.size(22.dp), tint = colors.on)
                    Text(destination.label, Modifier.padding(start = 14.dp), style = TimeboxTheme.type.body, color = colors.on)
                }
            }
        }
    }
}
