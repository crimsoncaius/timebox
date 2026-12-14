package com.timebox.android.ui.assistant

import androidx.activity.compose.BackHandler
import androidx.compose.animation.animateContentSize
import androidx.compose.animation.core.*
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.awaitLongPressOrCancellation
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Check
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.Keyboard
import androidx.compose.material.icons.outlined.Mic
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.input.pointer.PointerEventPass
import androidx.compose.ui.input.pointer.PointerEventType
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.semantics.*
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Popup
import com.timebox.android.ui.theme.TimeboxTheme
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.sin

@Composable
internal fun AmbientAssistantControl(
    speech: AssistantSpeech,
    textMode: Boolean,
    inHeader: Boolean,
    canRecord: Boolean,
    onRecord: () -> Unit,
    onOpen: () -> Unit,
    onModeChange: (Boolean) -> Unit,
) {
    val start = rememberVoiceStart(speech, canRecord && !textMode, onRecord)
    val command = speech.command
    BackHandler(enabled = command != null, onBack = speech::cancel)
    DisposableEffect(speech) { onDispose { speech.cancel() } }
    Box(Modifier.padding(start = if (inHeader) 6.dp else 0.dp).clip(CircleShape)
        .animateContentSize(tween(180, easing = LinearOutSlowInEasing), alignment = Alignment.Center),
        contentAlignment = Alignment.Center) {
        if (command != null) {
            RecordingPill(speech, command)
        } else {
            AssistantButton(textMode, inHeader, enabled = textMode || canRecord,
                onTap = if (textMode) onOpen else start, onSwitch = {
                    speech.cancel()
                    onModeChange(!textMode)
                    if (!textMode) onOpen()
                })
        }
    }
}

private val targetWidth = 96.dp
private val targetHeight = 52.dp

@Composable
internal fun AssistantButton(textMode: Boolean, inHeader: Boolean, enabled: Boolean, onTap: () -> Unit, onSwitch: () -> Unit) {
    val colors = TimeboxTheme.colors
    val haptics = LocalHapticFeedback.current
    val switch by rememberUpdatedState(onSwitch)
    val targetLabel = if (textMode) "Voice" else "Text"
    val targetY = with(LocalDensity.current) { 88.dp.roundToPx() } * if (inHeader) 1 else -1
    var overTarget by remember { mutableStateOf<Boolean?>(null) }
    Box(Modifier.size(48.dp).clip(CircleShape).background(if (enabled) colors.accent else colors.accentTint)
        .semantics {
            customActions = listOf(CustomAccessibilityAction("Switch to $targetLabel") { switch(); true })
        }
        .clickable(enabled = enabled, role = Role.Button, onClick = onTap)
        .pointerInput(textMode, targetY) {
            awaitEachGesture {
                val down = awaitFirstDown(requireUnconsumed = false)
                awaitLongPressOrCancellation(down.id) ?: return@awaitEachGesture
                overTarget = false
                haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                try {
                    while (true) {
                        val event = awaitPointerEvent(PointerEventPass.Initial)
                        val change = event.changes.singleOrNull() ?: break
                        if (change.id != down.id || change.isConsumed) break
                        change.consume()
                        val inside = abs(change.position.x - size.width / 2f) <= targetWidth.toPx() / 2 &&
                            abs(change.position.y - size.height / 2f - targetY) <= targetHeight.toPx() / 2
                        if (inside && overTarget == false) haptics.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                        overTarget = inside
                        if (!change.pressed) {
                            if (inside && event.type == PointerEventType.Release) switch()
                            break
                        }
                    }
                } finally {
                    overTarget = null
                }
            }
        }, contentAlignment = Alignment.Center) {
        Icon(if (textMode) Icons.Outlined.Keyboard else Icons.Outlined.Mic,
            if (textMode) "Open Ambient Assistant" else "Start voice assistant", Modifier.size(20.dp),
            tint = if (enabled) colors.onAccent else colors.disabledContent)
        overTarget?.let { selected ->
            Popup(alignment = Alignment.Center, offset = IntOffset(0, targetY)) {
                Surface(Modifier.size(targetWidth, targetHeight), shape = CircleShape, shadowElevation = 6.dp,
                    color = if (selected) colors.accent else colors.raised,
                    contentColor = if (selected) colors.onAccent else colors.accent) {
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.CenterHorizontally),
                        verticalAlignment = Alignment.CenterVertically) {
                        Icon(if (textMode) Icons.Outlined.Mic else Icons.Outlined.Keyboard, null, Modifier.size(20.dp))
                        Text(targetLabel, style = TimeboxTheme.type.button)
                    }
                }
            }
        }
    }
}

@Composable
private fun RecordingPill(speech: AssistantSpeech, command: AmbientVoiceCommand) {
    Row(Modifier.height(48.dp).background(Color.Black, CircleShape).border(1.dp, Color(0xFF383838), CircleShape),
        verticalAlignment = Alignment.CenterVertically) {
        IconButton(onClick = speech::cancel) {
            Icon(Icons.Outlined.Close, "Cancel recording",
                Modifier.size(30.dp).background(Color(0xFF4C4943), CircleShape).padding(5.dp), tint = Color.White)
        }
        val amplitude by animateFloatAsState(speech.level, tween(100), label = "Microphone level")
        val phase = if (speech.listening) rememberInfiniteTransition(label = "Recording").animateFloat(
            initialValue = 0f, targetValue = (2 * PI).toFloat(),
            animationSpec = infiniteRepeatable(tween(2400, easing = LinearEasing)), label = "Waveform",
        ) else null
        Canvas(Modifier.size(68.dp, 26.dp).semantics { contentDescription = speech.status ?: "Recording" }) {
            val dot = 3.5.dp.toPx()
            val angle = phase?.value ?: 0f
            repeat(10) { index ->
                val wave = abs(sin(angle * 3 - index * .6f) * .65f + sin(angle * 5 + index * .9f) * .35f)
                val height = dot + (size.height - dot) * amplitude * wave
                val centerX = (index + .5f) * size.width / 10
                drawRoundRect(Color.White, Offset(centerX - dot / 2, center.y - height / 2),
                    Size(dot, height), CornerRadius(1.dp.toPx()))
            }
        }
        if (command.confirmed) {
            Box(Modifier.size(48.dp), contentAlignment = Alignment.Center) {
                CircularProgressIndicator(Modifier.size(24.dp), color = Color.White, strokeWidth = 2.dp)
            }
        } else IconButton(onClick = speech::confirm) {
            Icon(Icons.Outlined.Check, "Send recording",
                Modifier.size(30.dp).background(Color.White, CircleShape).padding(5.dp), tint = Color.Black)
        }
    }
}
