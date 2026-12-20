package com.timebox.android.ui.assistant

import androidx.activity.compose.BackHandler
import androidx.compose.animation.animateContentSize
import androidx.compose.animation.core.*
import androidx.compose.foundation.background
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
import androidx.compose.ui.draw.drawBehind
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
import com.timebox.android.ui.components.dockIconSize
import com.timebox.android.ui.components.dockSlotSize
import com.timebox.android.ui.components.dockSurface
import com.timebox.android.ui.theme.TimeboxTheme
import kotlin.math.abs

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
    val start = rememberVoiceStart(speech, canRecord && !textMode, onOpen, onRecord)
    val command = speech.command
    BackHandler(enabled = command != null, onBack = speech::cancel)
    DisposableEffect(speech) { onDispose { speech.cancel() } }
    Box(Modifier.padding(start = if (inHeader) 6.dp else 0.dp)
        .then(when {
            !inHeader -> Modifier.dockSurface()
            command != null -> Modifier.clip(CircleShape).background(TimeboxTheme.colors.low)
            else -> Modifier.clip(CircleShape)
        })
        .animateContentSize(tween(180, easing = LinearOutSlowInEasing), alignment = Alignment.Center),
        contentAlignment = Alignment.Center) {
        if (command != null) {
            RecordingPill(
                confirmed = command.confirmed, status = speech.status ?: "Recording",
                level = if (speech.listening) speech.level else null, inHeader = inHeader,
                onCancel = speech::cancel, onSend = speech::confirm,
            )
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
    val button = if (inHeader) Modifier.size(48.dp).clip(CircleShape)
        .background(if (enabled) colors.accent else colors.accentTint)
    else Modifier.size(dockSlotSize)
    Box(button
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
            if (textMode) "Open Ambient Assistant" else "Start voice assistant", Modifier.size(if (inHeader) 20.dp else dockIconSize),
            tint = if (!enabled) colors.disabledContent else if (inHeader) colors.onAccent else colors.on)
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
internal fun RecordingPill(
    confirmed: Boolean, status: String, level: Float?, inHeader: Boolean,
    onCancel: () -> Unit, onSend: () -> Unit,
) {
    val colors = TimeboxTheme.colors
    Row(Modifier.height(if (inHeader) 48.dp else dockSlotSize).semantics { stateDescription = status },
        verticalAlignment = Alignment.CenterVertically) {
        IconButton(onClick = onCancel, modifier = Modifier.size(48.dp)) {
            Icon(Icons.Outlined.Close, "Cancel recording", Modifier.size(22.dp), tint = colors.on)
        }
        if (confirmed) {
            Box(Modifier.size(48.dp), contentAlignment = Alignment.Center) {
                CircularProgressIndicator(Modifier.size(24.dp), color = colors.accent, strokeWidth = 2.dp)
            }
        } else {
            val amplitude by animateFloatAsState(level ?: 0f, tween(100), label = "Microphone level")
            IconButton(onClick = onSend, modifier = Modifier.size(48.dp).drawBehind {
                if (level != null) {
                    drawCircle(colors.accent.copy(alpha = .22f), (19.dp + 5.dp * amplitude).toPx())
                }
            }) {
                Icon(Icons.Outlined.Check, "Send recording",
                    Modifier.size(32.dp).background(colors.accent, CircleShape).padding(5.dp),
                    tint = colors.onAccent)
            }
        }
    }
}
