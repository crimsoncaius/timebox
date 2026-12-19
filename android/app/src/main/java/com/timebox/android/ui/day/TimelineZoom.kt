package com.timebox.android.ui.day

import androidx.compose.foundation.ScrollState
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.calculateCentroid
import androidx.compose.foundation.gestures.calculateZoom
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.Saver
import androidx.compose.ui.Modifier
import androidx.compose.ui.composed
import androidx.compose.ui.input.pointer.PointerEventPass
import androidx.compose.ui.input.pointer.pointerInput
import com.timebox.android.ui.theme.TimeboxDimens
import kotlinx.coroutines.launch

internal const val MIN_TIMELINE_ZOOM = 0.5f
internal const val MAX_TIMELINE_ZOOM = 12f

@Stable
internal class TimelineZoom(initial: Float = 1f) {
    var scale by mutableFloatStateOf(initial)
        private set
    fun set(value: Float) { if (value.isFinite()) scale = value.coerceIn(MIN_TIMELINE_ZOOM, MAX_TIMELINE_ZOOM) }
    var resetPosition: (() -> Unit)? = null
    fun reset() {
        resetPosition?.invoke()
        set(1f)
    }
    companion object {
        val Saver = Saver<TimelineZoom, Float>(save = { it.scale }, restore = { TimelineZoom(it) })
    }
}

internal val LocalTimelineZoom = staticCompositionLocalOf<TimelineZoom?> { null }

@Composable
internal fun timelineSlotHeight() = TimeboxDimens.slotHeight * (LocalTimelineZoom.current?.scale ?: 1f)

internal fun zoomScrollOffset(scroll: Int, anchor: Float, before: Float, after: Float): Int =
    ((scroll + anchor) * after / before - anchor).toInt().coerceAtLeast(0)

/** Two fingers claim the gesture before block/pager handlers; one finger keeps normal behavior. */
internal fun Modifier.timelinePinch(scroll: ScrollState, active: Boolean = true): Modifier = composed {
    val zoom = LocalTimelineZoom.current
    val scope = rememberCoroutineScope()
    DisposableEffect(zoom, scroll, active) {
        val reset: () -> Unit = {
            val target = zoomScrollOffset(scroll.value, scroll.viewportSize / 2f, zoom?.scale ?: 1f, 1f)
            scope.launch {
                // Wait for the scale change to be measured before ScrollState clamps the target.
                withFrameNanos { }
                withFrameNanos { }
                scroll.scrollTo(target)
            }
        }
        if (active && zoom != null) zoom.resetPosition = reset
        onDispose {
            if (zoom?.resetPosition === reset) zoom.resetPosition = null
        }
    }
    if (zoom == null) this else pointerInput(zoom, scroll) {
        awaitEachGesture {
            awaitFirstDown(requireUnconsumed = false)
            do {
                val event = awaitPointerEvent(PointerEventPass.Initial)
                if (event.changes.count { it.pressed } >= 2) {
                    val before = zoom.scale
                    zoom.set(before * event.calculateZoom())
                    val target = zoomScrollOffset(scroll.value, event.calculateCentroid(false).y, before, zoom.scale)
                    scope.launch {
                        // Let the enlarged content update its scroll bounds before clamping.
                        withFrameNanos { }
                        scroll.scrollTo(target)
                    }
                    event.changes.forEach { it.consume() }
                }
            } while (event.changes.any { it.pressed })
        }
    }
}

/**
 * The Day column's pinch. Two fingers zoom about the reading line, which keeps its clock time;
 * [gridPx] is a date's grid height at a given scale.
 */
internal fun Modifier.dayColumnPinch(list: LazyListState, gridPx: (Float) -> Float): Modifier = composed {
    val zoom = LocalTimelineZoom.current
    val scope = rememberCoroutineScope()
    fun hold(scale: Float) = clockAnchor(list.columnItems(), list.readingLineY(), gridPx(scale))
    fun restore(anchor: ClockAnchor?, scale: Float) {
        val target = anchor?.target(gridPx(scale), list.readingLineY()) ?: return
        scope.launch { list.scrollToItem(target.index, target.offset) }
    }
    DisposableEffect(zoom, list) {
        val reset: () -> Unit = { zoom?.let { restore(hold(it.scale), 1f) } }
        zoom?.resetPosition = reset
        onDispose { if (zoom?.resetPosition === reset) zoom.resetPosition = null }
    }
    if (zoom == null) this else pointerInput(zoom, list) {
        awaitEachGesture {
            awaitFirstDown(requireUnconsumed = false)
            // Held from the gesture's first pinch frame, since layout lags each scale change.
            var anchor: ClockAnchor? = null
            do {
                val event = awaitPointerEvent(PointerEventPass.Initial)
                if (event.changes.count { it.pressed } >= 2) {
                    if (anchor == null) anchor = hold(zoom.scale)
                    zoom.set(zoom.scale * event.calculateZoom())
                    restore(anchor, zoom.scale)
                    event.changes.forEach { it.consume() }
                }
            } while (event.changes.any { it.pressed })
        }
    }
}
