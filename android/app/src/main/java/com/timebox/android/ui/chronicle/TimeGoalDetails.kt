package com.timebox.android.ui.chronicle

import com.timebox.android.ui.components.TimeboxDialog
import com.timebox.android.ui.components.DialogTone
import com.timebox.android.ui.components.SheetPrimary
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import com.timebox.android.data.GoalBlock
import com.timebox.android.data.TimeGoal
import com.timebox.android.data.TimeGoalsWeek
import com.timebox.android.ui.theme.TimeboxShapes
import com.timebox.android.ui.theme.TimeboxTheme
import java.time.Duration
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale

private val dayTitle = DateTimeFormatter.ofPattern("EEEE, d MMM", Locale.ENGLISH)
private val clock = DateTimeFormatter.ofPattern("HH:mm", Locale.ENGLISH)

// The API credits a block once for the whole period. Split it at local day boundaries,
// using the report snapshot for running blocks so their rows agree with the chart.
internal fun GoalBlock.onDay(day: LocalDate, zone: ZoneId, capturedAt: Instant): GoalBlock? {
    val start = maxOf(startAt, day.atStartOfDay(zone).toInstant())
    val midnight = day.plusDays(1).atStartOfDay(zone).toInstant()
    val end = minOf(endAt ?: capturedAt, capturedAt, midnight)
    if (end <= start) return null
    return copy(
        startAt = start,
        endAt = if (endAt == null && capturedAt < midnight) null else end,
        creditedSeconds = Duration.between(start, end).toMillis() / 1000.0,
    )
}

@Composable
internal fun GoalWeek(
    goal: TimeGoal,
    report: TimeGoalsWeek,
    selectedDay: LocalDate?,
    canManage: Boolean,
    onSelectDay: (LocalDate) -> Unit,
) {
    val colors = TimeboxTheme.colors
    val type = TimeboxTheme.type
    val dates = List(7) { report.weekStart.plusDays(it.toLong()) }
    val period = goal.period
    val eligible = dates.filter { it in period.start..period.end && it <= report.today }
    val day = selectedDay?.takeIf { it in eligible }
        ?: eligible.lastOrNull { (goal.days[it] ?: 0.0) > 0 }
        ?: eligible.lastOrNull()
    val peak = goal.days.values.maxOrNull() ?: 0.0
    BoxWithConstraints(Modifier.fillMaxWidth().padding(horizontal = 10.dp)) {
        val labelWidth = with(LocalDensity.current) { type.bodySmall.fontSize.toDp() * 2.4f }
        val compact = maxWidth < labelWidth * 7 + 12.dp
        Row(horizontalArrangement = Arrangement.spacedBy(2.dp)) {
            dates.forEach { date ->
                val active = date >= goal.startDate && (goal.endDate == null || date <= goal.endDate) && date <= report.today
                val selected = date == day
                val seconds = goal.days[date] ?: 0.0
                val value = if (active) goalDuration((seconds / 60).toInt()) else "Unavailable"
                val label = date.dayOfWeek.getDisplayName(java.time.format.TextStyle.SHORT, Locale.ENGLISH)
                val background by animateColorAsState(
                    if (selected) colors.actualBlockRaised else colors.card,
                    animationSpec = tween(140), label = "Goal day background",
                )
                Column(
                    Modifier.weight(1f).clip(TimeboxShapes.cell)
                        .background(background)
                        .goalFocusOutline(TimeboxShapes.cell)
                        .selectable(
                            selected = selected,
                            enabled = active && (canManage || date in eligible),
                            interactionSource = null,
                            indication = null,
                            onClick = { onSelectDay(date) },
                        )
                        .semantics { contentDescription = "${date.format(goalDateFormat)}, $value" }
                        .padding(vertical = 7.dp),
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    Box(Modifier.fillMaxWidth().height(80.dp), contentAlignment = Alignment.BottomCenter) {
                        val height = if (seconds > 0) (80.dp * (seconds / peak).toFloat()).coerceAtLeast(3.dp) else 2.dp
                        val color by animateColorAsState(
                            when {
                                !active -> colors.goalTrack
                                seconds == 0.0 -> colors.outline
                                selected -> colors.actual
                                else -> colors.goalProgress
                            },
                            animationSpec = tween(140), label = "Goal day bar",
                        )
                        Box(Modifier.fillMaxWidth(.46f).widthIn(max = 22.dp).height(height)
                            .background(color, RoundedCornerShape(topStart = 4.dp, topEnd = 4.dp)))
                    }
                    Text(if (compact) label.take(1) else label, style = type.bodySmall,
                        color = when {
                            !active -> colors.disabledContent
                            selected -> colors.actual
                            else -> colors.onVariant
                        })
                }
            }
        }
    }
    Column(Modifier.fillMaxWidth().padding(start = 16.dp, end = 16.dp, bottom = 8.dp)) {
        if (day == null) {
            Text("This goal has not started.", style = type.bodySmall, color = colors.onVariant,
                modifier = Modifier.padding(top = 16.dp, bottom = 8.dp))
            return@Column
        }
        val blocks = remember(period.blocks, report.timezone, report.capturedAt, day) {
            period.blocks.asReversed().mapNotNull { it.onDay(day, report.timezone, report.capturedAt) }
        }
        val seconds = goal.days[day] ?: 0.0
        Row(Modifier.padding(top = 14.dp, bottom = 4.dp), verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(day.format(dayTitle), Modifier.weight(1f),
                style = type.label, color = colors.on)
            Text(goalDuration((seconds / 60).toInt()), style = type.label, color = colors.actual)
        }
        if (blocks.isEmpty()) {
            Text("No time recorded on this day.", style = type.bodySmall, color = colors.onVariant,
                modifier = Modifier.padding(vertical = 8.dp))
        }
        blocks.forEach { block ->
            GoalBlockRow(block, report.timezone, day, goal.taskType)
        }
    }
}

@Composable
private fun GoalBlockRow(block: GoalBlock, zone: ZoneId, day: LocalDate, goalType: String) {
    val colors = TimeboxTheme.colors
    val type = TimeboxTheme.type
    val start = block.startAt.atZone(zone).format(clock)
    val end = block.endAt?.atZone(zone)?.let {
        if (it.toLocalDate() > day) "24:00" else it.format(clock)
    } ?: "Running"
    Row(Modifier.fillMaxWidth().padding(vertical = 8.dp).height(IntrinsicSize.Min),
        horizontalArrangement = Arrangement.spacedBy(10.dp), verticalAlignment = Alignment.CenterVertically) {
        Box(Modifier.width(3.dp).fillMaxHeight().background(colors.goalProgress, RoundedCornerShape(2.dp)))
        Column(Modifier.weight(1f)) {
            Text(block.name.ifBlank { block.taskType }, style = type.body, color = colors.on)
            Text("$start – $end", style = type.bodySmall, color = colors.onVariant)
            if (block.name.isNotBlank() && block.taskType != goalType) {
                Text(block.taskType, style = type.bodySmall, color = colors.onVariant)
            }
        }
        Text(goalDuration((block.creditedSeconds / 60).toInt()), style = type.label, color = colors.on)
    }
}

@Composable
internal fun TimeGoalDeleteDialog(id: Int, state: TimeGoalsUiState, viewModel: TimeGoalsViewModel,
                                 onCancel: () -> Unit, onSaved: () -> Unit) {
    val colors = TimeboxTheme.colors
    val goalError = state.goalError
    TimeboxDialog(
        title = "Delete this goal?",
        body = "Permanently remove this goal and all its targets and results. This cannot be undone.",
        onDismiss = onCancel,
        kicker = "Time goal",
        tone = DialogTone.Destructive,
        note = "Actual Blocks stay unchanged.",
        busy = state.goalSaving,
        primary = when {
            state.goalSaving -> SheetPrimary.Disabled("Deleting…")
            state.offline -> SheetPrimary.Disabled("Unavailable offline")
            else -> SheetPrimary.Action("Delete goal") { viewModel.deleteGoal(id, onSaved) }
        },
        content = if (goalError != null) { { Text(goalError, style = TimeboxTheme.type.body, color = colors.error) } } else null,
    )
}
