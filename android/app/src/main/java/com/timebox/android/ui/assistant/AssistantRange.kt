package com.timebox.android.ui.assistant

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.BorderStroke
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.unit.sp
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.listSaver
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.semantics.*
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.timebox.android.data.Day
import com.timebox.android.data.Lane
import com.timebox.android.data.primaryIdentity
import com.timebox.android.ui.durationShort
import com.timebox.android.ui.hhmm
import com.timebox.android.ui.theme.TimeboxTheme
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.util.Locale
import kotlinx.serialization.json.*

data class AssistantRange(val name: String, val date: LocalDate, val start: Int, val end: Int) {
    init { require(name.isNotBlank() && start in 0..1439 && end in (start + 1)..1440) }
    val length get() = end - start
    fun move(to: Int): AssistantRange {
        val minute = to.coerceIn(0, 1440 - length)
        return copy(start = minute, end = minute + length)
    }
    fun shift(part: RangePart, delta: Int) = when (part) {
        RangePart.Move -> move(start + delta)
        RangePart.Start -> copy(start = (start + delta).coerceIn(0, end - 1))
        RangePart.End -> copy(end = (end + delta).coerceIn(start + 1, 1440))
    }
    fun wire() = buildJsonObject {
        put("name", name); put("date", date.toString()); put("start_minute", start); put("end_minute", end)
    }
    fun reply() = "Schedule $name on $date from ${hhmm(start)} to ${hhmm(end)}. Keep other blocks unchanged."
    fun conflict(day: Day?) = day?.takeIf { it.date == date }?.lane(Lane.Planned)
        ?.firstOrNull { it.startMinute < end && it.endMinute > start }
    fun nextFree(day: Day): AssistantRange? {
        var candidate = start
        for (block in day.lane(Lane.Planned).sortedBy { it.startMinute }) {
            if (block.startMinute >= candidate + length) break
            candidate = maxOf(candidate, block.endMinute)
        }
        return if (candidate + length <= 1440) move(candidate) else null
    }
    companion object {
        fun parse(row: JsonObject) = runCatching {
            AssistantRange(row.getValue("name").jsonPrimitive.content,
                LocalDate.parse(row.getValue("date").jsonPrimitive.content),
                row.getValue("start_minute").jsonPrimitive.int, row.getValue("end_minute").jsonPrimitive.int)
        }.getOrNull()
    }
}

enum class RangePart { Start, End, Move }

@Composable
internal fun rememberAssistantRange(runId: String?, initial: AssistantRange?): MutableState<AssistantRange>? {
    if (initial == null) return null
    return rememberSaveable(runId, initial, stateSaver = listSaver(
        save = { listOf(it.start, it.end) },
        restore = { initial.copy(start = it[0], end = it[1]) },
    )) { mutableStateOf(initial) }
}

@Composable
internal fun RangeQuestion(
    draft: AssistantRange, day: Day?, today: LocalDate?, onChange: (AssistantRange) -> Unit,
    onSchedule: () -> Unit, onDismiss: () -> Unit, reducedMotion: Boolean, modifier: Modifier = Modifier,
) {
    val colors = TimeboxTheme.colors
    val type = TimeboxTheme.type
    val conflict = draft.conflict(day)
    val next = if (conflict != null && day != null) draft.nextFree(day) else null
    val date = when (draft.date) {
        today -> "today"
        today?.plusDays(1) -> "tomorrow"
        else -> draft.date.format(DateTimeFormatter.ofPattern("EEE d MMM", Locale.ENGLISH))
    }
    var startField by rememberSaveable { mutableStateOf(true) }
    var expanded by rememberSaveable { mutableStateOf(false) }
    BackHandler(enabled = expanded) { expanded = false }
    Surface(modifier.widthIn(max = 560.dp).padding(horizontal = 12.dp, vertical = 8.dp),
        shape = RoundedCornerShape(24.dp), color = colors.raised, contentColor = colors.on, shadowElevation = 6.dp) {
        Column(Modifier.fillMaxWidth().heightIn(max = LocalConfiguration.current.screenHeightDp.dp * .48f)
            .padding(start = 14.dp, end = 14.dp, bottom = 10.dp)) {
            Column(Modifier.weight(1f, fill = false).verticalScroll(rememberScrollState())) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(Icons.Outlined.AutoAwesome, "Timebox Assistant", Modifier.size(20.dp), tint = colors.accent)
                    Text("${draft.name} · $date · What time?", Modifier.weight(1f).padding(horizontal = 10.dp, vertical = 8.dp)
                        .semantics { liveRegion = LiveRegionMode.Polite }, style = type.button, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    IconButton(onClick = onDismiss) { Icon(Icons.Outlined.Close, "Dismiss draft") }
                }
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    for (start in listOf(true, false)) {
                        if (!start) Text("→", color = colors.onVariant)
                        val selected = expanded && startField == start
                        val angle by animateFloatAsState(if (selected) 180f else 0f, label = "Time field arrow")
                        Surface(onClick = {
                            expanded = !selected
                            startField = start
                        }, modifier = Modifier.weight(1f).semantics {
                            role = Role.Button
                            stateDescription = if (selected) "Expanded" else "Collapsed"
                        }, shape = RoundedCornerShape(14.dp),
                            border = if (selected) BorderStroke(1.dp, colors.accent) else null,
                            color = if (selected) colors.accentTint else colors.bg) {
                            Row(Modifier.padding(horizontal = 12.dp, vertical = 7.dp), verticalAlignment = Alignment.CenterVertically) {
                                Column(Modifier.weight(1f)) {
                                    Text(if (start) "Start" else "End", style = type.bodySmall, color = if (selected) colors.accent else colors.onVariant)
                                    Text(hhmm(if (start) draft.start else draft.end), color = if (selected) colors.accent else colors.on,
                                        style = type.button.copy(fontSize = 19.sp, lineHeight = 24.sp))
                                }
                                Icon(Icons.Outlined.ExpandMore, null, Modifier.size(18.dp).rotate(angle), tint = if (selected) colors.accent else colors.onVariant)
                            }
                        }
                    }
                }
                InlineTimeWheels(draft, startField, expanded, reducedMotion, onChange)
                val issue = when {
                    conflict != null -> "Overlaps ${conflict.primaryIdentity()} · " +
                        "${hhmm(conflict.startMinute)}–${hhmm(conflict.endMinute)}" + if (next == null) ". No later slot fits." else ""
                    else -> null
                }
                if (issue != null) Text(issue, Modifier.padding(top = 8.dp), color = colors.error, style = type.bodySmall)
            }
            Row(Modifier.fillMaxWidth().padding(top = 8.dp), verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween) {
                var menu by remember { mutableStateOf(false) }
                Box {
                    Surface(onClick = { menu = true }, shape = CircleShape, color = colors.accentTint, contentColor = colors.accent) {
                        Row(Modifier.heightIn(min = 44.dp).padding(horizontal = 14.dp), verticalAlignment = Alignment.CenterVertically) {
                            Text(durationShort(draft.length), style = type.button)
                            Icon(Icons.Outlined.ExpandMore, "Choose duration", Modifier.size(20.dp))
                        }
                    }
                    DropdownMenu(menu, onDismissRequest = { menu = false }) {
                        listOf(15, 30, 45, 60, 90, 120, 180).forEach { n ->
                            DropdownMenuItem(text = { Text(durationShort(n)) }, enabled = draft.start + n <= 1440,
                                onClick = { menu = false; onChange(draft.copy(end = draft.start + n)) })
                        }
                    }
                }
                Button(onClick = { if (next != null) onChange(next) else onSchedule() },
                    enabled = conflict == null || next != null,
                    colors = ButtonDefaults.buttonColors(containerColor = colors.accent, contentColor = colors.onAccent)) {
                    Text(if (conflict != null) "Find next slot" else "Schedule", style = type.button)
                }
            }
        }
    }
}
