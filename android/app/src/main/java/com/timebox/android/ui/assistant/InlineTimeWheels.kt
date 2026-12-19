package com.timebox.android.ui.assistant

import androidx.compose.animation.*
import androidx.compose.animation.core.*
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.Orientation
import androidx.compose.foundation.gestures.draggable
import androidx.compose.foundation.gestures.rememberDraggableState
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.*
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.*
import com.timebox.android.ui.hhmm
import com.timebox.android.ui.theme.TimeboxTheme
import kotlin.math.roundToInt

// Work in minutes of the reporting day so 23:55 can roll into 24:00 without changing dates.
internal fun AssistantRange.wheelStep(startField: Boolean, delta: Int): AssistantRange =
    if (startField) move(start + delta)
    else copy(end = (end + delta).coerceIn(start + minOf(5, length), 1440))

@Composable
internal fun InlineTimeWheels(
    draft: AssistantRange, startField: Boolean, expanded: Boolean, reduced: Boolean,
    onChange: (AssistantRange) -> Unit,
) {
    val colors = TimeboxTheme.colors
    val row = with(LocalDensity.current) { maxOf(42.dp, 34.sp.toDp()) }
    AnimatedVisibility(
        visible = expanded,
        enter = if (reduced) EnterTransition.None else
            expandVertically(tween(340, easing = CubicBezierEasing(.2f, .78f, .22f, 1f)), expandFrom = Alignment.Top) +
                fadeIn(tween(185, delayMillis = 55)),
        exit = if (reduced) ExitTransition.None else
            shrinkVertically(tween(230), shrinkTowards = Alignment.Top) + fadeOut(tween(130)),
    ) {
        Box(Modifier.fillMaxWidth().padding(top = 8.dp).height(row * 3), contentAlignment = Alignment.Center) {
            Box(Modifier.fillMaxWidth().height(row).background(colors.accentTint, RoundedCornerShape(12.dp)))
            AnimatedContent(
                targetState = startField, label = "Active time field",
                transitionSpec = {
                    if (reduced) EnterTransition.None togetherWith ExitTransition.None
                    else (fadeIn(tween(185)) + slideInVertically(tween(185)) { if (targetState) -it / 10 else it / 10 })
                        .togetherWith(fadeOut(tween(100)))
                },
            ) { start ->
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.Center) {
                    TimeWheel(draft, start, 60, row, reduced, onChange)
                    Text(":", style = TimeboxTheme.type.label.copy(fontSize = 20.sp), color = colors.accent)
                    TimeWheel(draft, start, 5, row, reduced, onChange)
                }
            }
        }
    }
}

@Composable
private fun TimeWheel(
    draft: AssistantRange, startField: Boolean, step: Int, row: Dp, reduced: Boolean,
    onChange: (AssistantRange) -> Unit,
) {
    val colors = TimeboxTheme.colors
    val pixels = with(LocalDensity.current) { row.toPx() }
    val latest by rememberUpdatedState(draft)
    val change by rememberUpdatedState(onChange)
    var dragValue by remember { mutableStateOf<AssistantRange?>(null) }
    var offset by remember { mutableFloatStateOf(0f) }
    val settled by animateFloatAsState(offset, if (dragValue != null || reduced) snap() else tween(130),
        label = "Wheel snap")
    val drag = rememberDraggableState { dy ->
        val base = dragValue ?: latest
        val distance = offset + dy
        val ticks = (distance / pixels).roundToInt()
        val next = base.wheelStep(startField, -ticks * step)
        if (next != base) change(next)
        dragValue = next
        offset = if (ticks != 0 && next == base) 0f else distance - ticks * pixels
    }
    val unit = if (step == 60) "hours" else "minutes"
    val field = if (startField) "Start" else "End"
    fun value(item: AssistantRange) = hhmm(if (startField) item.start else item.end)
    fun advance(delta: Int): Boolean {
        val next = latest.wheelStep(startField, delta)
        if (next == latest) return false
        change(next)
        return true
    }
    Box(Modifier.width(row * 2.7f).fillMaxHeight().clipToBounds()
        .draggable(drag, Orientation.Vertical, onDragStarted = { dragValue = latest },
            onDragStopped = { dragValue = null; offset = 0f })
        .clearAndSetSemantics {
            contentDescription = "$field $unit"
            stateDescription = value(draft)
            customActions = listOf(
                CustomAccessibilityAction("Increase $unit") { advance(step) },
                CustomAccessibilityAction("Decrease $unit") { advance(-step) },
            )
        }, contentAlignment = Alignment.Center) {
        for (i in -2..2) {
            val candidate = draft.wheelStep(startField, i * step)
            if (i != 0 && candidate == draft) continue
            val text = value(candidate)
            Box(Modifier.fillMaxWidth().height(row)
                .graphicsLayer { translationY = i * pixels + settled }
                .clickable(enabled = i != 0) { advance(i * step) }, contentAlignment = Alignment.Center) {
                Text(if (step == 60) text.substringBefore(':') else text.substringAfter(':'),
                    style = TimeboxTheme.type.body.copy(fontSize = if (i == 0) 23.sp else 17.sp,
                        lineHeight = 28.sp, fontWeight = if (i == 0) FontWeight.SemiBold else FontWeight.Normal,
                        fontFeatureSettings = "tnum"),
                    color = if (i == 0) colors.accent else colors.onVariant.copy(alpha = .72f))
            }
        }
    }
}
