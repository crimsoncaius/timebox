package com.timebox.android.ui.chronicle

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.animation.expandVertically
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.shrinkVertically
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.gestures.animateScrollBy
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Add
import androidx.compose.material.icons.outlined.DeleteOutline
import androidx.compose.material.icons.outlined.Edit
import androidx.compose.material.icons.outlined.ExpandMore
import androidx.compose.material.icons.outlined.Flag
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.Shape
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.layout.LayoutCoordinates
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.layout.positionInRoot
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.timebox.android.data.TimeGoal
import com.timebox.android.data.TimeGoalsWeek
import com.timebox.android.ui.components.CenteredEmptyState
import com.timebox.android.ui.components.LocalNavigationDockInset
import com.timebox.android.ui.components.PrimaryButton
import com.timebox.android.ui.theme.TimeboxDimens
import com.timebox.android.ui.theme.TimeboxShapes
import com.timebox.android.ui.theme.TimeboxTheme
import kotlinx.coroutines.launch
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

internal fun TimeGoal.periodLabel(weekStart: LocalDate): String {
    val cadence = goalCadence(unit, interval)
    return if (period.start == weekStart && period.end == weekStart.plusDays(6)) cadence
    else "${goalRange(period.start, period.end)} · $cadence"
}

internal fun TimeGoal.outcomeLabel() = when (period.outcome) {
    "met" -> "Met"
    "missed" -> "Missed"
    "excused" -> "Excused · goal ended"
    "upcoming" -> "Upcoming"
    else -> "${goalDuration(kotlin.math.ceil((period.targetMinutes * 60 - period.durationSeconds) / 60).toInt())} to go"
}

@Composable
internal fun TimeGoalsContent(state: TimeGoalsUiState, viewModel: TimeGoalsViewModel, modifier: Modifier = Modifier) {
    val report = state.goals ?: return
    val colors = TimeboxTheme.colors
    val type = TimeboxTheme.type
    var deleteId by rememberSaveable { mutableStateOf<Int?>(null) }
    var editorId by rememberSaveable { mutableStateOf<Int?>(null) }
    if (deleteId != null || editorId != null) com.timebox.android.ui.components.HideNavigate()
    val canManage = !state.offline && !state.goalSaving && !state.loading
    val dockInset = LocalNavigationDockInset.current
    val actionMargin = 18.dp
    val actionHeight = 48.dp
    val bottomClearance = dockInset + actionHeight + actionMargin * 2
    val scroll = rememberScrollState()
    val scope = rememberCoroutineScope()
    val clearance = with(LocalDensity.current) { bottomClearance.toPx() }
    var listTop by remember { mutableFloatStateOf(0f) }
    Box(modifier.fillMaxWidth().onGloballyPositioned { listTop = it.positionInRoot().y }) {
        Column(
            Modifier.fillMaxSize().verticalScroll(scroll)
                .padding(horizontal = TimeboxDimens.screenPadding)
                .padding(top = 12.dp, bottom = bottomClearance)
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
                key(goal.id) {
                    TimeGoalCard(
                        goal = goal,
                        report = report,
                        selectedDay = state.selectedDays[goal.id],
                        onReveal = { details ->
                            // Keep the chart visible even when a long block list exceeds the viewport.
                            val top = details.positionInRoot().y - listTop
                            val overflow = top + details.size.height + clearance - scroll.viewportSize
                            val distance = minOf(overflow, top)
                            if (distance > 0) scope.launch { scroll.animateScrollBy(distance, tween(240)) }
                        },
                        selecting = state.selectingGoal == goal.id,
                        canManage = canManage,
                        onSelectDay = { viewModel.selectGoalDay(goal.id, it) },
                        onEdit = { editorId = goal.id; viewModel.clearGoalError() },
                        onDelete = { deleteId = goal.id; viewModel.clearGoalError() },
                    )
                }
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

    report.goals.find { it.id == deleteId }?.let { goal ->
        TimeGoalDeleteDialog(goal.id, state, viewModel,
            onCancel = { deleteId = null },
            onSaved = { deleteId = null })
    }
    editorId?.let { id ->
        TimeGoalEditor(report.goals.find { it.id == id }, report.today, report.timezone.id, state, viewModel) {
            editorId = null
        }
    }
}

// The header and chart have their own tap feedback. Keep keyboard focus visible without a ripple.
@Composable
internal fun Modifier.goalFocusOutline(shape: Shape): Modifier {
    var focused by remember { mutableStateOf(false) }
    return onFocusChanged { focused = it.isFocused }
        .then(if (focused) Modifier.border(2.dp, TimeboxTheme.colors.accent, shape) else Modifier)
}

@Composable
private fun TimeGoalCard(
    goal: TimeGoal,
    report: TimeGoalsWeek,
    selectedDay: LocalDate?,
    onReveal: (LayoutCoordinates) -> Unit,
    selecting: Boolean,
    canManage: Boolean,
    onSelectDay: (LocalDate) -> Unit,
    onEdit: () -> Unit,
    onDelete: () -> Unit,
) {
    val colors = TimeboxTheme.colors
    val type = TimeboxTheme.type
    var open by rememberSaveable { mutableStateOf(false) }
    var revealOnOpen by remember { mutableStateOf(false) }
    val duration = if (open) 240 else 180
    val angle by animateFloatAsState(
        targetValue = if (open) 180f else 0f,
        animationSpec = tween(duration),
        label = "Goal chevron",
    )
    Surface(
        shape = TimeboxShapes.card,
        color = colors.card,
        border = BorderStroke(1.dp, colors.hairline),
    ) {
        Column(Modifier.fillMaxWidth()) {
            Column(
                Modifier.fillMaxWidth().goalFocusOutline(TimeboxShapes.card)
                    .clickable(interactionSource = null, indication = null) {
                        open = !open
                        revealOnOpen = open
                    }
                    .padding(16.dp),
            ) {
                Row(Modifier.heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(goal.taskType, style = type.body.copy(fontWeight = FontWeight.Medium, fontSize = 16.sp), color = colors.on)
                        Text(goal.periodLabel(report.weekStart),
                            style = type.bodySmall, color = colors.onVariant, modifier = Modifier.padding(top = 4.dp))
                    }
                    AnimatedVisibility(visible = open, enter = fadeIn(tween(160)), exit = fadeOut(tween(110))) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            if (goal.endDate == null) {
                                IconButton(onClick = onEdit, enabled = canManage) {
                                    Icon(Icons.Outlined.Edit, "Edit goal", Modifier.size(20.dp),
                                        tint = if (canManage) colors.onVariant else colors.disabledContent)
                                }
                            }
                            IconButton(onClick = onDelete, enabled = canManage) {
                                Icon(Icons.Outlined.DeleteOutline, "Delete goal", Modifier.size(20.dp),
                                    tint = if (canManage) colors.onVariant else colors.disabledContent)
                            }
                            VerticalDivider(Modifier.height(22.dp).padding(end = 12.dp), color = colors.hairline)
                        }
                    }
                    Icon(
                        Icons.Outlined.ExpandMore,
                        if (open) "Collapse goal" else "Expand goal",
                        modifier = Modifier.graphicsLayer { rotationZ = angle },
                        tint = colors.onVariant,
                    )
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
            AnimatedVisibility(
                visible = open,
                enter = expandVertically(tween(duration), expandFrom = Alignment.Top) + fadeIn(tween(160)),
                exit = shrinkVertically(tween(duration), shrinkTowards = Alignment.Top) + fadeOut(tween(120)),
            ) {
                // Measure the full content once per tap, before the reveal finishes.
                Column(Modifier.onGloballyPositioned { details ->
                    if (revealOnOpen) {
                        revealOnOpen = false
                        onReveal(details)
                    }
                }) {
                    HorizontalDivider(Modifier.padding(horizontal = 16.dp), color = colors.hairline)
                    Spacer(Modifier.height(12.dp))
                    GoalWeek(goal, report, selectedDay, canManage, onSelectDay)
                    if (selecting) LinearProgressIndicator(Modifier.fillMaxWidth().padding(top = 8.dp))
                }
            }
        }
    }
}
