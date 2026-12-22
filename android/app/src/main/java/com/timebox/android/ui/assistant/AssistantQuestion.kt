package com.timebox.android.ui.assistant

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.ArrowForward
import androidx.compose.material.icons.outlined.CalendarToday
import androidx.compose.material.icons.outlined.Schedule
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.rememberTextMeasurer
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.onClick
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import com.timebox.android.ui.components.PrimaryButton
import com.timebox.android.ui.components.TimeboxDatePickerSheet
import com.timebox.android.ui.components.TimeboxTimePicker
import com.timebox.android.ui.theme.TimeboxTheme
import java.time.LocalDate
import java.time.LocalTime
import kotlinx.serialization.json.*

data class AssistantQuestion(val kind: String, val options: List<String>, val recommended: String?,
                             val draft: AssistantRange? = null, val directActions: Boolean = false) {
    companion object {
        fun parse(data: JsonObject) = AssistantQuestion(
            data.getValue("kind").jsonPrimitive.content,
            data.getValue("options").jsonArray.map { it.jsonPrimitive.content },
            data["recommended"]?.jsonPrimitive?.contentOrNull,
            if (data["kind"]?.jsonPrimitive?.content == "time_range")
                (data["draft"] as? JsonObject)?.let(AssistantRange::parse) else null,
            directActions = data["direct_actions"]?.jsonPrimitive?.booleanOrNull == true,
        )
    }
}

private val AssistantQuestion.optionClickLabel: String
    get() = if (directActions) "Apply option" else "Send answer"

internal val AssistantQuestion.inlineOptions: List<String>
    get() = if (kind == "duration" && options.isEmpty()) listOf("15 min", "30 min", "1 hour") else options

@Composable
private fun InlineAnswers(question: AssistantQuestion, send: (String) -> Unit) {
    val colors = TimeboxTheme.colors
    val type = TimeboxTheme.type
    val options = question.inlineOptions
    val measure = rememberTextMeasurer()
    val density = LocalDensity.current
    BoxWithConstraints(Modifier.fillMaxWidth()) {
        // Fit complete labels, including at larger system font sizes.
        val widest = options.maxOf { with(density) { measure.measure(it, type.button).size.width.toDp() } }
        val columns = when {
            question.recommended != null -> 1
            options.size == 3 && widest + 28.dp <= (maxWidth - 16.dp) / 3 -> 3
            widest + 28.dp <= (maxWidth - 8.dp) / 2 -> 2
            else -> 1
        }
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            options.chunked(columns).forEach { group ->
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    group.forEach { option ->
                        Surface(
                            onClick = { send(option) },
                            modifier = Modifier.weight(1f).semantics {
                                role = Role.Button
                                onClick(label = question.optionClickLabel, action = null)
                            },
                            color = colors.accentTint, contentColor = colors.accent, shape = RoundedCornerShape(14.dp),
                        ) {
                            Row(Modifier.heightIn(min = 48.dp).padding(horizontal = 12.dp, vertical = 8.dp),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.Center) {
                                if (columns == 1) {
                                    Column(Modifier.weight(1f).padding(end = 8.dp)) {
                                        Text(option, style = type.button)
                                        if (option == question.recommended) Text("Recommended", style = type.bodySmall)
                                    }
                                    Icon(Icons.AutoMirrored.Outlined.ArrowForward, null, Modifier.size(18.dp))
                                } else Text(option, style = type.button)
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
internal fun QuestionControls(question: AssistantQuestion, inline: Boolean = false, reply: (String) -> Unit) {
    val colors = TimeboxTheme.colors
    val type = TimeboxTheme.type
    val focus = LocalFocusManager.current
    val rank = question.kind == "rank"
    val multiple = rank || question.kind == "multiple"
    var selected by rememberSaveable(question) { mutableStateOf(emptyList<String>()) }
    var minutes by rememberSaveable(question) { mutableStateOf("") }
    var pickingTime by rememberSaveable(question) { mutableStateOf(false) }
    var choosingDate by rememberSaveable(question) { mutableStateOf(false) }

    fun send(value: String) {
        focus.clearFocus()
        reply(value)
    }

    Column(Modifier.fillMaxWidth()) {
        if (multiple) {
            Text(
                if (rank) "Tap in priority order · ${selected.size} of ${question.options.size} ranked"
                else "Choose one or more",
                style = type.bodySmall, color = colors.onVariant, modifier = Modifier.padding(bottom = 8.dp),
            )
        }
        if (inline && !multiple && question.inlineOptions.isNotEmpty()) {
            InlineAnswers(question, ::send)
            if (question.kind == "time" || question.kind == "date") Spacer(Modifier.height(6.dp))
        } else if (question.options.isNotEmpty()) {
            Column(Modifier.fillMaxWidth().clip(RoundedCornerShape(16.dp)).background(colors.raised)) {
                question.options.forEachIndexed { index, option ->
                    if (index > 0) HorizontalDivider(Modifier.padding(horizontal = 16.dp), color = colors.hairline)
                    val position = selected.indexOf(option) + 1
                    val chosen = position > 0
                    val action = if (multiple) {
                        Modifier.toggleable(chosen, role = Role.Checkbox) {
                            selected = if (chosen) selected - option else selected + option
                        }
                    } else Modifier.clickable(role = Role.Button, onClickLabel = question.optionClickLabel) { send(option) }
                    Row(
                        Modifier.fillMaxWidth().background(if (chosen) colors.accentTint else colors.raised)
                            .then(action).heightIn(min = 54.dp).padding(horizontal = 16.dp, vertical = 10.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(12.dp),
                    ) {
                        Column(Modifier.weight(1f)) {
                            Text(option, style = type.label, color = if (chosen) colors.accent else colors.on)
                            if (option == question.recommended) {
                                Text("Recommended", style = type.bodySmall, color = colors.accent)
                            }
                        }
                        when {
                            !multiple -> Icon(Icons.AutoMirrored.Outlined.ArrowForward, null,
                                Modifier.size(18.dp), tint = colors.onVariant)
                            rank -> Box(
                                Modifier.size(24.dp).clip(CircleShape).then(
                                    if (chosen) Modifier.background(colors.accent).semantics {
                                        stateDescription = "Priority $position"
                                    } else Modifier.border(1.dp, colors.outlineVariant, CircleShape)
                                ), contentAlignment = Alignment.Center,
                            ) {
                                if (chosen) Text(position.toString(), color = colors.onAccent, style = type.label)
                            }
                            else -> Checkbox(checked = chosen, onCheckedChange = null,
                                colors = CheckboxDefaults.colors(checkedColor = colors.accent, checkmarkColor = colors.onAccent))
                        }
                    }
                }
            }
        }
        if (multiple) {
            PrimaryButton(
                text = if (rank) "Send ranking" else if (selected.isEmpty()) "Send selection" else "Send selection (${selected.size})",
                enabled = selected.isNotEmpty() && (!rank || selected.size == question.options.size),
                onClick = { send(selected.joinToString(if (rank) " > " else ", ")) },
                modifier = Modifier.fillMaxWidth().padding(top = 12.dp),
            )
        }
        when (question.kind) {
            "date", "time" -> {
                val date = question.kind == "date"
                if (choosingDate) TimeboxDatePickerSheet(
                    kicker = "Answer", initial = LocalDate.now(),
                    onConfirm = { chosen -> choosingDate = false; send(chosen.toString()) }, onDismiss = { choosingDate = false },
                )
                OutlinedButton(
                    modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp),
                    onClick = {
                        if (date) {
                            choosingDate = true
                        } else pickingTime = true
                    },
                ) {
                    Icon(if (date) Icons.Outlined.CalendarToday else Icons.Outlined.Schedule, null, Modifier.size(18.dp))
                    Spacer(Modifier.width(8.dp))
                    Text(if (date) "Choose date" else "Choose time", style = type.button)
                }
                if (pickingTime) TimeboxTimePicker(
                    kicker = "Assistant question",
                    // The next five-minute mark, so a fresh answer is never in the past.
                    initial = LocalTime.now().withSecond(0).withNano(0).let { it.plusMinutes(((5 - it.minute % 5) % 5).toLong()) },
                    confirmVerb = "Send",
                    onConfirm = { time -> pickingTime = false; send(time.toString()) },
                    onDismiss = { pickingTime = false },
                )
            }
            "duration" -> if (!inline) {
                OutlinedTextField(minutes, { if (it.length <= 9 && it.all(Char::isDigit)) minutes = it },
                    modifier = Modifier.fillMaxWidth(), shape = RoundedCornerShape(12.dp),
                    label = { Text("Minutes") }, singleLine = true,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number))
                PrimaryButton("Send duration", { send("$minutes minutes") },
                    Modifier.fillMaxWidth().padding(top = 12.dp), enabled = (minutes.toIntOrNull() ?: 0) > 0)
            }
        }
        if (!inline) Row(Modifier.fillMaxWidth()) {
            TextButton(onClick = { send("Cancel request") }) { Text("Cancel", style = type.button, color = colors.onVariant) }
        }
    }
}
