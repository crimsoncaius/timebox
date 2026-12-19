package com.timebox.android.ui.assistant

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Check
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.*
import androidx.compose.ui.unit.dp
import com.timebox.android.ui.theme.TimeboxTheme
import kotlinx.serialization.json.*

/** Transient execution evidence. Preparing a change never implies it was saved. */
data class AssistantStep(val id: String, val label: String, val ok: Boolean? = null, val tool: String? = null)

private fun stepLabel(tool: String?, ok: Boolean?): String {
    fun check(subject: String) = when (ok) {
        null -> "Checking $subject…"
        true -> "Checked $subject"
        false -> "Couldn’t check $subject"
    }
    fun prepare(subject: String) = when (ok) {
        null -> "Preparing $subject…"
        true -> "Prepared $subject"
        false -> "Couldn’t prepare $subject"
    }
    return when (tool) {
        "read_today_plan" -> check("today’s plan")
        "read_activity" -> check("schedule and activity")
        "read_current_activity" -> check("current activity")
        "read_untracked_gaps" -> check("untracked time")
        "check_recording_overlap" -> check("activity overlaps")
        "read_tasks" -> check("tasks")
        "read_task_choices" -> check("projects and task types")
        "read_habits" -> check("habits")
        "read_chronicle_month" -> check("monthly history")
        "read_routine_calendar", "read_recurrence_preview" -> check("recurring schedule")
        "read_time_goals", "read_time_goal_period" -> check("time goals")
        "read_settings" -> check("settings")
        "read_change_history" -> check("change history")
        "change_plan", "propose_planning_change" -> prepare("plan change")
        "change_tasks", "propose_task_changes" -> prepare("task changes")
        "record_activity", "change_recording", "propose_tracking", "propose_actual_block_change" -> prepare("activity change")
        "propose_time_goal" -> prepare("time goal change")
        "propose_habit_ticks" -> prepare("habit update")
        "propose_setting" -> prepare("settings change")
        else -> check("request")
    }
}

internal fun List<AssistantStep>.progress(event: AssistantEvent): List<AssistantStep> {
    val data = event.data
    val id = data["step_id"]?.jsonPrimitive?.contentOrNull.orEmpty()
    if (event.kind == "tool_started") {
        val tool = data["tool"]?.jsonPrimitive?.contentOrNull
        return this + AssistantStep(id, stepLabel(tool, null), tool = tool)
    }
    val index = indexOfFirst { it.id == id && it.ok == null }
    if (index < 0) return this
    // Older servers sent empty events. Don't claim success without an outcome.
    val ok = data["ok"]?.jsonPrimitive?.booleanOrNull
    return toMutableList().apply {
        val step = get(index)
        if (ok == null) removeAt(index) else set(index, step.copy(label = stepLabel(step.tool, ok), ok = ok))
    }
}

@Composable
internal fun AssistantSteps(steps: List<AssistantStep>, running: Boolean, onExpand: (Boolean) -> Unit = {}) {
    if (steps.isEmpty()) return
    var expanded by remember { mutableStateOf(false) }
    val colors = TimeboxTheme.colors
    val type = TimeboxTheme.type
    if (!running) {
        TextButton(onClick = { expanded = !expanded; onExpand(expanded) }) {
            Text(if (expanded) "Hide steps" else "Show steps (${steps.size})", style = type.label)
        }
        if (!expanded) return
    }
    val scroll = rememberScrollState()
    LaunchedEffect(scroll.maxValue, running) { scroll.scrollTo(if (running) scroll.maxValue else 0) }
    Column(Modifier.fillMaxWidth().heightIn(max = 160.dp).verticalScroll(scroll)
        .semantics { liveRegion = LiveRegionMode.Polite }) {
        for (step in steps) {
            Row(Modifier.heightIn(min = 36.dp), verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                when {
                    step.ok == true -> Icon(Icons.Outlined.Check, "Completed",
                        Modifier.size(20.dp).background(colors.doneTint, CircleShape).padding(2.dp), tint = colors.done)
                    step.ok == false || !running -> Icon(Icons.Outlined.Close, "Not completed",
                        Modifier.size(20.dp), tint = colors.error)
                    else -> CircularProgressIndicator(Modifier.size(20.dp), color = colors.done, strokeWidth = 2.dp)
                }
                Text(step.label, style = if (step.ok == null && running) type.button else type.body,
                    color = if (step.ok == false) colors.error else if (step.ok == null && running) colors.on else colors.onVariant)
            }
        }
    }
}
