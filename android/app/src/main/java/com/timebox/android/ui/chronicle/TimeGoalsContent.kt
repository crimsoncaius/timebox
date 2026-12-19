package com.timebox.android.ui.chronicle

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Add
import androidx.compose.material.icons.outlined.ExpandLess
import androidx.compose.material.icons.outlined.ExpandMore
import androidx.compose.material.icons.outlined.Flag
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.timebox.android.data.TimeGoal
import com.timebox.android.ui.components.CenteredEmptyState
import com.timebox.android.ui.components.LocalNavigationDockInset
import com.timebox.android.ui.components.PrimaryButton
import com.timebox.android.ui.theme.TimeboxDimens
import com.timebox.android.ui.theme.TimeboxShapes
import com.timebox.android.ui.theme.TimeboxTheme
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.util.Locale

internal val goalDateFormat: DateTimeFormatter = DateTimeFormatter.ofPattern("d MMM yyyy", Locale.ENGLISH)
internal fun goalRange(start: LocalDate, end: LocalDate): String =
    if (start == end) start.format(goalDateFormat) else "${start.format(goalDateFormat)} – ${end.format(goalDateFormat)}"

internal fun goalDuration(minutes: Int): String = when {
    minutes < 60 -> "${minutes}m"
    minutes % 60 == 0 -> "${minutes / 60}h"
    else -> "${minutes / 60}h ${minutes % 60}m"
}

internal fun goalCadence(unit: String, interval: Int): String =
    if (interval == 1) "Every $unit" else "Every $interval ${unit}s"

internal fun TimeGoal.outcomeLabel() = when (period.outcome) {
    "met" -> "Met"
    "missed" -> "Missed"
    "excused" -> "Excused · goal ended"
    "upcoming" -> "Upcoming"
    else -> "${goalDuration(kotlin.math.ceil((period.targetMinutes * 60 - period.durationSeconds) / 60).toInt())} to go"
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun TimeGoalsContent(state: TimeGoalsUiState, viewModel: TimeGoalsViewModel, modifier: Modifier = Modifier) {
    val report = state.goals ?: return
    val colors = TimeboxTheme.colors
    val type = TimeboxTheme.type
    var expanded by rememberSaveable { mutableStateOf<Int?>(null) }
    var detailId by rememberSaveable { mutableStateOf<Int?>(null) }
    var editorId by rememberSaveable { mutableStateOf<Int?>(null) }
    if (detailId != null || editorId != null) com.timebox.android.ui.components.HideNavigate()
    val canManage = !state.offline && !state.goalSaving && !state.loading
    val dockInset = LocalNavigationDockInset.current
    val actionMargin = 18.dp
    val actionHeight = 48.dp
    Box(modifier.fillMaxWidth()) {
        Column(
            Modifier.fillMaxSize().verticalScroll(rememberScrollState())
                .padding(horizontal = TimeboxDimens.screenPadding)
                .padding(top = 12.dp, bottom = dockInset + actionHeight + actionMargin * 2)
                .testTag("time-goals-week"),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            state.goalError?.let { message ->
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(message, Modifier.weight(1f), style = type.bodySmall, color = colors.error)
                    TextButton(onClick = viewModel::clearGoalError) { Text("Dismiss") }
                }
            }
            if (report.goals.isEmpty()) {
                CenteredEmptyState(
                    icon = Icons.Outlined.Flag,
                    title = "No time goals for this week",
                    description = "Choose a Task Type and a repeating time target. Your Actual Blocks supply the progress.",
                )
            }
            report.goals.forEach { goal ->
                TimeGoalCard(
                    goal = goal,
                    weekStart = report.weekStart,
                    today = report.today,
                    open = expanded == goal.id,
                    selecting = state.selectingGoal == goal.id,
                    canManage = canManage,
                    onToggle = { expanded = if (expanded == goal.id) null else goal.id },
                    onSelectDay = { viewModel.selectGoalDay(goal.id, it) },
                    onDetails = { detailId = goal.id; viewModel.clearGoalError() },
                )
            }
        }
        PrimaryButton(
            text = "Add Time Goal",
            onClick = { editorId = 0 },
            modifier = Modifier.align(Alignment.BottomEnd).padding(bottom = dockInset).padding(actionMargin),
            height = actionHeight,
            enabled = canManage,
            leading = {
                Icon(Icons.Outlined.Add, null, Modifier.size(18.dp),
                    tint = if (canManage) colors.onAccent else colors.disabledContent)
            },
        )
    }

    report.goals.find { it.id == detailId }?.let { goal ->
        TimeGoalDetails(goal, report.today, report.timezone, state, viewModel,
            onDismiss = { detailId = null },
            onEdit = { editorId = goal.id; detailId = null })
    }
    editorId?.let { id ->
        TimeGoalEditor(report.goals.find { it.id == id }, report.today, report.timezone.id, state, viewModel) {
            editorId = null
        }
    }
}

@Composable
private fun TimeGoalCard(
    goal: TimeGoal,
    weekStart: LocalDate,
    today: LocalDate,
    open: Boolean,
    selecting: Boolean,
    canManage: Boolean,
    onToggle: () -> Unit,
    onSelectDay: (LocalDate) -> Unit,
    onDetails: () -> Unit,
) {
    val colors = TimeboxTheme.colors
    val type = TimeboxTheme.type
    Surface(
        shape = TimeboxShapes.card,
        color = colors.card,
        border = BorderStroke(1.dp, colors.hairline),
    ) {
        Column(Modifier.fillMaxWidth()) {
            Column(Modifier.fillMaxWidth().clickable(onClick = onToggle).padding(16.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(goal.taskType, style = type.body.copy(fontWeight = FontWeight.Medium, fontSize = 16.sp), color = colors.on)
                        Text("${goalRange(goal.period.start, goal.period.end)} · ${goalCadence(goal.unit, goal.interval)}",
                            style = type.bodySmall, color = colors.onVariant, modifier = Modifier.padding(top = 4.dp))
                    }
                    Icon(if (open) Icons.Outlined.ExpandLess else Icons.Outlined.ExpandMore,
                        if (open) "Collapse goal" else "Expand goal", tint = colors.onVariant)
                }
                Row(Modifier.fillMaxWidth().padding(top = 12.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("${goalDuration((goal.period.durationSeconds / 60).toInt())} / ${goalDuration(goal.period.targetMinutes)}",
                        Modifier.weight(1f), style = type.label, color = colors.on)
                    Text(goal.outcomeLabel(), style = type.bodySmall, color = colors.onVariant)
                }
                LinearProgressIndicator(progress = { (goal.period.durationSeconds / (goal.period.targetMinutes * 60)).toFloat().coerceIn(0f, 1f) },
                    modifier = Modifier.fillMaxWidth().padding(top = 8.dp).height(7.dp),
                    color = colors.goalProgress,
                    trackColor = colors.goalTrack,
                    gapSize = 0.dp,
                    drawStopIndicator = {},
                )
                if (goal.endDate != null) Text("Ended ${goal.endDate.format(goalDateFormat)}", style = type.bodySmall,
                    color = colors.onVariant, modifier = Modifier.padding(top = 8.dp))
                else goal.nextTargetMinutes?.let {
                    Text("${goalDuration(it)} from ${goal.nextTargetDate.format(goalDateFormat)}", style = type.bodySmall,
                        color = colors.onVariant, modifier = Modifier.padding(top = 8.dp))
                }
            }
            if (open) {
                HorizontalDivider(Modifier.padding(horizontal = 16.dp), color = colors.hairline)
                Spacer(Modifier.height(12.dp))
                Row(
                    Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 8.dp),
                    horizontalArrangement = Arrangement.spacedBy(4.dp, Alignment.CenterHorizontally),
                ) {
                    repeat(7) { index ->
                        val date = weekStart.plusDays(index.toLong())
                        val active = date >= goal.startDate && (goal.endDate == null || date <= goal.endDate) && date <= today
                        val selected = date >= goal.period.start && date <= goal.period.end
                        val minutes = ((goal.days[date] ?: 0.0) / 60).toInt()
                        val foreground = if (selected) colors.onSelected else colors.onVariant
                        Column(Modifier.widthIn(min = 48.dp).clip(TimeboxShapes.cell)
                            .background(if (selected) colors.selected else colors.low)
                            .clickable(enabled = active && canManage) { onSelectDay(date) }
                            .semantics { contentDescription = "${date.format(goalDateFormat)}, ${goalDuration(minutes)}, select period" }
                            .padding(horizontal = 5.dp, vertical = 10.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                            Text(listOf("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")[index], style = type.bodySmall, color = foreground)
                            Text(if (active) goalDuration(minutes) else "–", style = type.label, color = foreground,
                                modifier = Modifier.padding(top = 8.dp))
                        }
                    }
                }
                if (selecting) LinearProgressIndicator(Modifier.fillMaxWidth().padding(top = 8.dp))
                TextButton(onClick = onDetails, modifier = Modifier.padding(start = 4.dp)) { Text("View period & blocks") }
            }
        }
    }
}
