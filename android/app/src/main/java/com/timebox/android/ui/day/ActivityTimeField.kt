package com.timebox.android.ui.day

import com.timebox.android.ui.components.HelperText
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import com.timebox.android.data.Lane
import com.timebox.android.ui.components.SkippedTimeProblem
import com.timebox.android.ui.components.TimeChip
import com.timebox.android.ui.components.TimeboxTimePicker
import com.timebox.android.ui.components.shortDuration
import com.timebox.android.ui.elapsedDuration
import java.time.LocalTime
import androidx.compose.ui.Modifier
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.selection.selectable
import androidx.compose.ui.Alignment
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.timebox.android.ui.theme.TimeboxShapes
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import com.timebox.android.ui.theme.TimeboxTheme
import com.timebox.android.ui.components.TimeboxDatePickerSheet
import com.timebox.android.ui.components.recentDatePicks
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.runtime.saveable.rememberSaveable
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import androidx.compose.ui.platform.LocalContext
import com.timebox.android.data.ReportingTime
import java.time.Instant
import java.time.LocalDateTime
import java.time.ZoneId

data class ActivityTimeValue(val local: String, val occurrence: ReportingTime.Occurrence? = null, val original: Instant? = null) {
    fun resolve(zone: ZoneId): Instant = original ?: ReportingTime.resolve(LocalDateTime.parse(local), zone, occurrence)
    companion object {
        fun from(instant: Instant, zone: ZoneId): ActivityTimeValue {
            val local = instant.atZone(zone).toLocalDateTime().withSecond(0).withNano(0)
            val candidates = ReportingTime.candidates(local, zone)
            return ActivityTimeValue(local.toString(), if (candidates.size > 1) {
                if (instant >= candidates.last()) ReportingTime.Occurrence.Later else ReportingTime.Occurrence.Earlier
            } else null, instant)
        }
    }
}

/** The wall time [minutesBack] before [now]. */
internal fun recentTime(now: Instant, minutesBack: Long, zone: ZoneId): LocalDateTime =
    now.minusSeconds(minutesBack * 60).atZone(zone).toLocalDateTime().withSecond(0).withNano(0)

@Composable
/**
 * [actual] marks recorded time: the picker opens at a 1-minute step with Now presets when the date is
 * today. Calendar event times leave it off. [clock] is read again when a preset is tapped.
 */
fun ActivityTimeField(label: String, value: ActivityTimeValue, zone: ZoneId, compact: Boolean = false, enabled: Boolean = true, actual: Boolean = false, clock: () -> Instant = { Instant.now() }, onChange: (ActivityTimeValue) -> Unit) {
    val context = LocalContext.current
    val local = runCatching { LocalDateTime.parse(value.local) }.getOrNull()
    val candidates = local?.let { ReportingTime.candidates(it, zone) }.orEmpty()
    Column {
        var choosingDate by rememberSaveable { mutableStateOf(false) }
        val chooseDate = { choosingDate = true }
        if (choosingDate) {
            val selected = local ?: LocalDateTime.now(zone)
            TimeboxDatePickerSheet(
                kicker = label, initial = selected.toLocalDate(), today = LocalDate.now(zone),
                picks = recentDatePicks(LocalDate.now(zone)),
                onConfirm = { date -> choosingDate = false; onChange(ActivityTimeValue(date.atTime(selected.toLocalTime()).toString())) },
                onDismiss = { choosingDate = false },
            )
        }
        var pickingTime by remember { mutableStateOf(false) }
        val chooseTime = { pickingTime = true }
        if (pickingTime) {
            var now by remember { mutableStateOf(recentTime(clock(), 0, zone)) }
            // A preset tapped after midnight moves to its own date.
            var presetDate by remember { mutableStateOf<LocalDate?>(null) }
            val opened = local ?: now
            val selected = presetDate?.atTime(opened.toLocalTime()) ?: opened
            val today = actual && selected.toLocalDate() == now.toLocalDate()
            fun ago(time: LocalTime): String? {
                val minutes = java.time.Duration.between(selected.with(time), recentTime(clock(), 0, zone)).toMinutes()
                return if (minutes > 0) "${elapsedDuration(minutes)} ago" else null
            }
            TimeboxTimePicker(
                kicker = label,
                initial = selected.toLocalTime(),
                lane = if (actual) Lane.Actual else null,
                subtitle = selected.format(DateTimeFormatter.ofPattern("EEE d MMM")),
                meta = { if (today) ago(it) else null },
                chips = if (!today) emptyList() else listOf(0L, 5L, 15L, 30L).mapNotNull { back ->
                    val at = now.minusMinutes(back)
                    if (at.toLocalDate() != now.toLocalDate()) null
                    else TimeChip(if (back == 0L) "Now" else "−${shortDuration(back)}", at.toLocalTime()) {
                        val instant = clock()
                        now = recentTime(instant, 0, zone)
                        recentTime(instant, back, zone).also { presetDate = it.toLocalDate() }.toLocalTime()
                    }
                },
                problem = { if (ReportingTime.candidates(selected.with(it), zone).isEmpty()) SkippedTimeProblem else null },
                preferredStep = if (actual) 1 else 5,
                onConfirm = { time ->
                    pickingTime = false
                    onChange(ActivityTimeValue(selected.with(time).withSecond(0).withNano(0).toString()))
                },
                onDismiss = { pickingTime = false },
            )
        }
        if (compact) {
            val colors = TimeboxTheme.colors
            // One outlined field: the caption carries the date, the large figure the time.
            Column(
                Modifier.fillMaxWidth().clip(TimeboxShapes.field).border(1.dp, colors.outlineVariant, TimeboxShapes.field)
                    .padding(vertical = 4.dp),
            ) {
                Text(
                    "$label · " + (local?.format(DateTimeFormatter.ofPattern("d MMM")) ?: "Choose date"),
                    Modifier.fillMaxWidth().clickable(enabled = enabled, role = Role.Button) { chooseDate() }
                        .semantics { contentDescription = "$label date" }.padding(horizontal = 13.dp, vertical = 4.dp),
                    style = TimeboxTheme.type.bodySmall, color = colors.outline, maxLines = 1,
                )
                Text(
                    local?.format(DateTimeFormatter.ofPattern("HH:mm")) ?: "Choose time",
                    Modifier.fillMaxWidth().clickable(enabled = enabled, role = Role.Button) { chooseTime() }
                        .semantics { contentDescription = "$label time" }.heightIn(min = 40.dp).padding(horizontal = 13.dp, vertical = 4.dp),
                    style = TimeboxTheme.type.screenTitle.copy(fontSize = 23.sp, fontWeight = FontWeight.Light),
                    color = if (enabled) colors.on else colors.onVariant,
                )
            }
        } else {
            OutlinedTextField(value.local, { onChange(ActivityTimeValue(it)) }, enabled = enabled, label = { Text(label) }, modifier = Modifier.fillMaxWidth(), singleLine = true)
            Row {
                TextButton(enabled = enabled, onClick = { chooseDate() }) { Text("$label date") }
                TextButton(enabled = enabled, onClick = { chooseTime() }) { Text("$label time") }
            }
        }
        if (candidates.size > 1) {
            HelperText("This time occurs twice. Choose an occurrence.")
            ReportingTime.Occurrence.entries.forEach { occurrence ->
                val instant = if (occurrence == ReportingTime.Occurrence.Earlier) candidates.first() else candidates.last()
                val choiceLabel = "${occurrence.name} · UTC${instant.atZone(zone).offset}"
                Row(Modifier.fillMaxWidth().heightIn(min = 48.dp)
                    .selectable(selected = value.occurrence == occurrence, enabled = enabled, role = Role.RadioButton,
                        onClick = { onChange(value.copy(occurrence = occurrence, original = null)) })
                    .semantics(mergeDescendants = true) { contentDescription = "$label, $choiceLabel" },
                    verticalAlignment = Alignment.CenterVertically) {
                    RadioButton(value.occurrence == occurrence, enabled = enabled, onClick = null)
                    Text(choiceLabel, style = TimeboxTheme.type.bodySmall)
                }
            }
        } else if (local != null && candidates.isEmpty()) HelperText("That local time does not exist in $zone.", error = true)
    }
}
