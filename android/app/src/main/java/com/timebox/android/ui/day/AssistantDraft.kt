package com.timebox.android.ui.day

import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.AutoAwesome
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.*
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.*
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.*
import com.timebox.android.data.Lane
import com.timebox.android.ui.assistant.AssistantRange
import com.timebox.android.ui.assistant.RangePart
import com.timebox.android.ui.durationShort
import com.timebox.android.ui.hhmm
import com.timebox.android.ui.theme.TimeboxTheme
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.util.Locale
import java.util.UUID
import kotlin.math.roundToInt

// A sliver behind the dock cannot be dragged. A short block still counts if it fits.
internal fun draftPlace(otherDay: Boolean, bounds: Rect, view: Rect, minVisible: Float): ArrivalPlace {
    val place = arrivalPlace(otherDay, bounds, view)
    if (place != ArrivalPlace.Visible || bounds.intersect(view).height >= minOf(bounds.height, minVisible))
        return place
    return if (bounds.top < view.top) ArrivalPlace.Above else ArrivalPlace.Below
}

/** A pending question owns this overlay. Dragging never mutates a saved Day block. */
@Composable
internal fun AssistantDraft(
    layout: ArrivalLayout, date: LocalDate, draft: AssistantRange, conflict: Boolean,
    reduced: Boolean, saving: Boolean, onChange: (AssistantRange) -> Unit, onDate: (LocalDate) -> Unit,
) {
    val colors = TimeboxTheme.colors
    val density = LocalDensity.current
    val progress = remember { Animatable(if (reduced) 1f else 0f) }
    val view = layout.viewport.copy(bottom = minOf(layout.viewport.bottom, layout.draftTop))
    if (view.isEmpty || layout.timeline.isEmpty) return
    val bounds = ArrivalTarget(0, Lane.Planned, draft.date, draft.start, draft.end, draft.name)
        .bounds(layout.timeline, density, layout.hasAppLane)
    if (saving) {
        if (draft.date == date && bounds.overlaps(view)) {
            DraftBlock(bounds.intersect(view), bounds, draft, layout.timeline.height, false, onChange, saving = true)
        }
        return
    }
    LaunchedEffect(reduced) {
        if (reduced) progress.snapTo(1f) else progress.animateTo(1f, tween(ASSISTANT_FLIGHT_MS.toInt(), easing = LinearEasing))
    }
    val place = draftPlace(date != draft.date, bounds, view, with(density) { 40.dp.toPx() })
    val anchor = layout.dates[draft.date]
    val tint = if (conflict) colors.error else colors.planned
    BoxWithConstraints(Modifier.fillMaxSize()) {
        val width = constraints.maxWidth.toFloat()
        val margin = with(density) { 12.dp.toPx() }
        var cueSize by remember { mutableStateOf(IntSize.Zero) }
        val x = if (place == ArrivalPlace.Date) width - margin - cueSize.width
            else (bounds.center.x - cueSize.width / 2f).coerceIn(margin, (width - margin - cueSize.width).coerceAtLeast(margin))
        val y = when (place) {
            ArrivalPlace.Date -> if (!layout.month.isEmpty && x > layout.month.right)
                layout.month.center.y - cueSize.height / 2f else view.top + margin / 2
            ArrivalPlace.Above -> view.top + margin / 2
            else -> view.bottom - cueSize.height - margin / 2
        }
        val visible = bounds.intersect(view)
        fun visit() {
            layout.landing = LandingTarget(UUID.randomUUID().toString(), draft.date, draft.start, draft = true)
            if (date != draft.date) onDate(draft.date)
        }
        val destination = when (place) {
            ArrivalPlace.Visible -> visible.center
            ArrivalPlace.Date -> anchor?.center ?: Offset(x + cueSize.width / 2f, y + cueSize.height / 2f)
            else -> Offset(x + cueSize.width / 2f, y + cueSize.height / 2f)
        }
        if (place == ArrivalPlace.Visible) {
            DraftBlock(visible, bounds, draft, layout.timeline.height, conflict, onChange)
        } else {
            if (place == ArrivalPlace.Date && anchor != null) {
                Box(Modifier.offset { IntOffset(anchor.left.roundToInt(), anchor.top.roundToInt()) }
                    .size(with(density) { anchor.width.toDp() }, with(density) { anchor.height.toDp() })
                    .border(2.dp, tint, RoundedCornerShape(10.dp))
                    .clickable(onClickLabel = "Show ${draft.name} draft", onClick = ::visit))
            }
            val label = when (place) {
                ArrivalPlace.Date -> draft.date.format(DateTimeFormatter.ofPattern("EEE d MMM", Locale.ENGLISH)) +
                    " · ${hhmm(draft.start)}  ›"
                else -> (if (place == ArrivalPlace.Above) "↑  " else "↓  ") + draft.name.take(18) +
                    " · ${hhmm(draft.start)}–${hhmm(draft.end)}"
            }
            Surface(onClick = ::visit, modifier = Modifier.offset { IntOffset(x.roundToInt(), y.roundToInt()) }
                .widthIn(max = maxWidth * .72f).onSizeChanged { cueSize = it }
                .semantics { role = Role.Button; contentDescription = "Show ${draft.name} draft" },
                color = tint, contentColor = colors.onAccent, shape = CircleShape, shadowElevation = 4.dp) {
                Row(Modifier.heightIn(min = 44.dp).padding(horizontal = 13.dp, vertical = 6.dp),
                    verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    Icon(Icons.Outlined.AutoAwesome, null, Modifier.size(16.dp))
                    Text(label, style = TimeboxTheme.type.label, maxLines = 2, overflow = TextOverflow.Ellipsis)
                }
            }
        }
        if (progress.value < 1f) AssistantFlight(layout, destination, place, progress.value, width, view.bottom)
    }
}

@Composable
private fun DraftBlock(rect: Rect, full: Rect, draft: AssistantRange, timelineHeight: Float,
                       conflict: Boolean, onChange: (AssistantRange) -> Unit, saving: Boolean = false) {
    val density = LocalDensity.current
    val colors = TimeboxTheme.colors
    val tint = if (conflict) colors.error else colors.planned
    val latest by rememberUpdatedState(draft)
    val change by rememberUpdatedState(onChange)
    Box(Modifier.offset { IntOffset(rect.left.roundToInt(), rect.top.roundToInt()) }
        .size(with(density) { rect.width.toDp() }, with(density) { rect.height.toDp() })
        .drawBehind {
            val corner = CornerRadius(8.dp.toPx())
            drawRoundRect(tint.copy(alpha = .14f), cornerRadius = corner)
            drawRoundRect(tint, cornerRadius = corner, style = Stroke(1.5.dp.toPx(),
                pathEffect = PathEffect.dashPathEffect(floatArrayOf(5.dp.toPx(), 3.dp.toPx()))))
        }
        .semantics { contentDescription = "${draft.name} draft, ${hhmm(draft.start)} to ${hhmm(draft.end)}" }
        .pointerInput(timelineHeight, saving) {
            if (saving) return@pointerInput
            var original = latest
            var part = RangePart.Move
            var distance = 0f
            detectDragGestures(onDragStart = { point ->
                original = latest
                distance = 0f
                val grip = minOf(14.dp.toPx(), size.height / 4f)
                part = when {
                    point.y < grip -> RangePart.Start
                    point.y > size.height - grip -> RangePart.End
                    else -> RangePart.Move
                }
            }) { event, amount ->
                event.consume()
                distance += amount.y
                val delta = (distance * 1440f / timelineHeight / 5).roundToInt() * 5
                change(original.shift(part, delta))
            }
        }, contentAlignment = Alignment.Center) {
        if (rect.height >= with(density) { 17.dp.toPx() }) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp),
                modifier = Modifier.padding(horizontal = 6.dp)) {
                Icon(Icons.Outlined.AutoAwesome, null, Modifier.size(15.dp), tint = tint)
                Text(draft.name, Modifier.weight(1f, fill = false), color = tint, style = TimeboxTheme.type.label,
                    maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(durationShort(draft.length), style = TimeboxTheme.type.bodySmall, color = tint)
            }
        }
        if (!saving) for (top in listOf(true, false)) {
            if (if (top) rect.top == full.top else rect.bottom == full.bottom) {
                Box(Modifier.align(if (top) Alignment.TopCenter else Alignment.BottomCenter)
                    .offset(y = if (top) (-3).dp else 3.dp).size(34.dp, 7.dp)
                    .background(colors.raised, CircleShape).border(1.dp, tint, CircleShape))
            }
        }
    }
}
