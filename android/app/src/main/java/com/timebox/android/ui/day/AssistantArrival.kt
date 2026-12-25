package com.timebox.android.ui.day

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.AutoAwesome
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.composed
import androidx.compose.ui.geometry.*
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.PointerEventPass
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.*
import androidx.compose.ui.platform.LocalAccessibilityManager
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.*
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.*
import com.timebox.android.data.Lane
import com.timebox.android.ui.assistant.AssistantReplyDock
import com.timebox.android.ui.hhmm
import com.timebox.android.ui.theme.TimeboxDimens
import com.timebox.android.ui.theme.TimeboxTheme
import com.timebox.android.ui.undo.UndoLifecycle
import com.timebox.android.ui.undo.UndoNotice
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.util.Locale
import kotlin.math.roundToInt
import kotlinx.serialization.json.*

internal data class ArrivalTarget(
    val id: Int, val lane: Lane, val date: LocalDate, val start: Int, val end: Int?, val name: String,
)

internal fun JsonObject.arrivalTargets(): List<ArrivalTarget> {
    if ((get("status") as? JsonPrimitive)?.content != "recorded") return emptyList()
    return (get("block_targets") as? JsonArray).orEmpty().mapNotNull { item ->
        runCatching {
            val row = item.jsonObject
            val lane = when (row.getValue("lane").jsonPrimitive.content) {
                "planned" -> Lane.Planned
                "actual" -> Lane.Actual
                else -> return@mapNotNull null
            }
            ArrivalTarget(row.getValue("id").jsonPrimitive.int, lane,
                LocalDate.parse(row.getValue("date").jsonPrimitive.content),
                row.getValue("start_minute").jsonPrimitive.int.also { require(it in 0..1439) },
                row["end_minute"]?.jsonPrimitive?.intOrNull, row.getValue("name").jsonPrimitive.content)
        }.getOrNull()
    }
}

internal enum class ArrivalPlace(val duration: Long) {
    Visible(2000), Above(4000), Below(4000), Date(5000)
}

internal fun arrivalPlace(otherDay: Boolean, block: Rect, viewport: Rect) = when {
    otherDay -> ArrivalPlace.Date
    block.bottom <= viewport.top -> ArrivalPlace.Above
    block.top >= viewport.bottom -> ArrivalPlace.Below
    else -> ArrivalPlace.Visible
}

internal fun arrivalAlpha(elapsed: Long, duration: Long, reduced: Boolean): Float = when {
    elapsed !in 0 until duration -> 0f
    reduced -> 1f
    else -> ((duration - elapsed) / 500f).coerceAtMost(1f)
}

internal const val ASSISTANT_FLIGHT_MS = 900L

// "age" is measured from impact, using the same clock as the sparkle and cue.
internal fun arrivalRevealAlpha(age: Long, animate: Boolean): Float =
    if (animate) (age / 160f).coerceIn(0f, 1f) else 1f

/** Coordinates are reported by the active Day only, never by either pager preview. */
internal class ArrivalLayout {
    var target by mutableStateOf<ArrivalTarget?>(null)
    var card by mutableStateOf<Rect?>(null)
    var cardAlpha by mutableFloatStateOf(1f)
    var viewport by mutableStateOf(Rect.Zero)
    var timeline by mutableStateOf(Rect.Zero)
    var month by mutableStateOf(Rect.Zero)
    val dates = mutableStateMapOf<LocalDate, Rect>()
    var draftTop by mutableFloatStateOf(0f)
    var source = Offset.Zero
    var landing by mutableStateOf<LandingTarget?>(null)
    var indicator = Rect.Zero
    var receipt = Rect.Zero
    var highlight = Rect.Zero

    var hasAppLane by mutableStateOf(false)
    fun measure(coordinates: LayoutCoordinates, apps: Boolean = false) {
        hasAppLane = apps
        timeline = coordinates.findRootCoordinates().localBoundingBoxOf(coordinates, clipBounds = false)
        viewport = coordinates.boundsInRoot()
    }
}

internal val LocalArrivalLayout = compositionLocalOf<ArrivalLayout?> { null }

// The receipt has no end minute for a running activity. Use the same card the
// user sees, including its live height, lane padding and fractional positions.
internal fun ArrivalTarget.matches(date: LocalDate, lane: Lane, id: Int?) =
    this.date == date && this.lane == lane && this.id == id

internal fun Modifier.arrivalCard(date: LocalDate, lane: Lane, id: Int?) = composed {
    val layout = LocalArrivalLayout.current ?: return@composed this
    val target = layout.target ?: return@composed this
    if (!target.matches(date, lane, id)) return@composed this
    DisposableEffect(layout, target) {
        onDispose { layout.card = null }
    }
    onGloballyPositioned {
        layout.card = it.findRootCoordinates().localBoundingBoxOf(it, clipBounds = false)
    }.graphicsLayer { alpha = layout.cardAlpha }
}

internal fun ArrivalTarget.useStartMarker(height: Dp) = lane == Lane.Actual && end == null && height < 12.dp

// Observe the initial pass so buttons, drags and timeline taps still receive the gesture.
internal fun Modifier.holdArrival(layout: ArrivalLayout, undo: UndoLifecycle, id: Long?) =
    if (id == null) this else pointerInput(id) {
        try {
            awaitEachGesture {
                val down = awaitFirstDown(requireUnconsumed = false, pass = PointerEventPass.Initial)
                val p = down.position
                if (p in layout.indicator || p in layout.receipt || p in layout.highlight) {
                    undo.hold(id, true)
                    do {
                        val event = awaitPointerEvent(PointerEventPass.Final)
                    } while (event.changes.any { it.pressed })
                    undo.hold(id, false)
                }
            }
        } finally { undo.hold(id, false) }
    }

internal fun ArrivalTarget.bounds(timeline: Rect, density: Density, apps: Boolean = false): Rect = with(density) {
    val gap = TimeboxDimens.laneGap.toPx()
    val first = timeline.left + TimeboxDimens.gutterWidth.toPx() + gap
    val width = if (apps) (timeline.right - first - 2 * gap) / (2 + APP_LANE_WEIGHT)
        else (timeline.right - first - gap) / 2
    val x = if (lane == Lane.Planned) first else first + width + gap
    val top = timeline.top + timeline.height * start / 1440f
    val height = timeline.height * ((end ?: start) - start) / 1440f
    Rect(x + 3.dp.toPx(), top, x + width - 3.dp.toPx(), top + height.coerceAtLeast(12.dp.toPx()))
}

@Composable
internal fun AssistantArrival(
    notice: UndoNotice, lifecycle: UndoLifecycle, layout: ArrivalLayout, date: LocalDate,
    targets: List<ArrivalTarget>, revealTracking: Boolean, flight: Long, timeout: Long, reduced: Boolean, onDate: (LocalDate) -> Unit,
) {
    val colors = TimeboxTheme.colors
    val density = LocalDensity.current
    val accessibility = LocalAccessibilityManager.current
    val target = remember(notice.id) { targets.firstOrNull { it.date == date } ?: targets.firstOrNull() }
    val actual = target?.lane == Lane.Actual
    val tint = if (actual) colors.actual else colors.planned
    var elapsed by remember(notice.id) { mutableLongStateOf(lifecycle.exposureMillis()) }
    var followed by remember(notice.id) { mutableStateOf(false) }
    val reveal = actual && revealTracking && flight > 0 && !reduced
    LaunchedEffect(notice.id, reveal, flight) {
        while (true) withFrameMillis {
            elapsed = lifecycle.exposureMillis()
            layout.cardAlpha = arrivalRevealAlpha(elapsed - flight, reveal)
        }
    }
    DisposableEffect(layout, notice.id, reveal) {
        layout.target = target
        layout.cardAlpha = arrivalRevealAlpha(elapsed - flight, reveal)
        onDispose {
            layout.target = null
            layout.cardAlpha = 1f
            layout.card = null
            layout.indicator = Rect.Zero
            layout.highlight = Rect.Zero
            layout.receipt = Rect.Zero
        }
    }
    BoxWithConstraints(Modifier.fillMaxSize()) {
        val width = constraints.maxWidth.toFloat()
        val height = constraints.maxHeight.toFloat()
        val margin = with(density) { 12.dp.toPx() }
        val dockTop = height - WindowInsets.navigationBars.getBottom(density) - with(density) { 82.dp.toPx() }
        val view = layout.viewport.let { it.copy(bottom = minOf(it.bottom, dockTop)) }
        val age = elapsed - flight
        if (target != null && !view.isEmpty) {
            val card = layout.card.takeIf { layout.target == target }
            val bounds = card ?: target.bounds(layout.timeline, density, layout.hasAppLane)
            val marker = target.useStartMarker(with(density) { bounds.height.toDp() })
            val place = arrivalPlace(target.date != date, bounds, view)
            val initial = remember(notice.id) { place }
            val duration = accessibility?.calculateRecommendedTimeoutMillis(initial.duration, true, true, true)
                ?: initial.duration
            val alpha = arrivalAlpha(age, duration, reduced) * arrivalRevealAlpha(age, reveal)
            val anchor = layout.dates[target.date] ?: Rect.Zero
            val destination = when (place) {
                ArrivalPlace.Visible -> bounds.intersect(view).center
                ArrivalPlace.Above -> Offset(bounds.center.x, view.top)
                ArrivalPlace.Below -> Offset(bounds.center.x, view.bottom)
                ArrivalPlace.Date -> when {
                    !anchor.isEmpty -> anchor.center
                    !layout.month.isEmpty -> Offset(width - margin - with(density) { 72.dp.toPx() }, layout.month.center.y)
                    else -> Offset(width / 2, view.top)
                }
            }
            if (age < 0 && flight > 0) {
                AssistantFlight(layout, destination, place, elapsed.toFloat() / flight, width, dockTop, actual)
            }
            val visible = place == ArrivalPlace.Visible
            val ring = when {
                visible && (card != null || !actual) -> bounds.intersect(view)
                place == ArrivalPlace.Date -> anchor
                else -> Rect.Zero
            }
            SideEffect {
                layout.highlight = if (alpha > 0) ring else Rect.Zero
                if (alpha == 0f) layout.indicator = Rect.Zero
            }
            if (alpha > 0f && (!followed || visible) && (!visible || !ring.isEmpty)) {
                Canvas(Modifier.fillMaxSize()) {
                    if (visible && marker && !ring.isEmpty) {
                        drawCircle(tint.copy(alpha = alpha), 5.dp.toPx(), ring.center)
                    } else if (!ring.isEmpty) {
                        val stroke = 2.dp.toPx().coerceAtMost(ring.size.minDimension / 2)
                        val inset = ring.deflate(stroke / 2)
                        drawRoundRect(tint.copy(alpha = .10f * alpha), ring.topLeft, ring.size, CornerRadius(6.dp.toPx()))
                        drawRoundRect(tint.copy(alpha = alpha), inset.topLeft, inset.size, CornerRadius(5.dp.toPx()),
                            style = Stroke(stroke))
                    }
                }
                val label = when (place) {
                    ArrivalPlace.Visible -> if (actual) "Logged by Assistant" else "Scheduled by Assistant"
                    ArrivalPlace.Above -> "↑  ${target.name} · ${hhmm(target.start)}"
                    ArrivalPlace.Below -> "↓  ${target.name} · ${hhmm(target.start)}"
                    ArrivalPlace.Date -> target.date.format(DateTimeFormatter.ofPattern("EEE d MMM", Locale.ENGLISH)) +
                        " · ${hhmm(target.start)}  ›"
                }
                val offset = Modifier.layout { measurable, constraints ->
                    val labelBox = measurable.measure(constraints)
                    val size = IntSize(labelBox.width, labelBox.height)
                    val gap = if (marker) 9.dp.toPx() else margin / 3
                    val x = if (place == ArrivalPlace.Date && !layout.month.isEmpty) width - margin - size.width
                        else destination.x - size.width / 2f
                    val y = when (place) {
                        ArrivalPlace.Visible -> if (ring.top - size.height - gap < view.top) ring.bottom + gap else ring.top - size.height - gap
                        ArrivalPlace.Above -> view.top + margin / 2
                        ArrivalPlace.Below -> view.bottom - size.height
                        ArrivalPlace.Date -> if (layout.month.isEmpty) view.top else layout.month.center.y - size.height / 2f
                    }
                    this.layout(size.width, size.height) {
                        labelBox.place(
                            x.coerceIn(margin, (width - size.width - margin).coerceAtLeast(margin)).roundToInt(),
                            y.coerceAtMost(dockTop - size.height).roundToInt(),
                        )
                    }
                }.widthIn(max = maxWidth * .53f)
                    .onGloballyPositioned { layout.indicator = it.boundsInRoot() }
                    .graphicsLayer { this.alpha = alpha }
                    .semantics { liveRegion = LiveRegionMode.Polite }
                val foreground = if (actual) colors.onDone else colors.onAccent
                if (visible) {
                    Surface(offset, shape = CircleShape, color = tint) {
                        Text(label, Modifier.padding(horizontal = 10.dp, vertical = 4.dp), style = TimeboxTheme.type.bodySmall, color = foreground)
                    }
                } else {
                    Surface(onClick = {
                        followed = true
                        layout.landing = LandingTarget("assistant-${notice.id}", target.date, target.start)
                        onDate(target.date)
                    }, modifier = offset, shape = CircleShape, color = tint, shadowElevation = 4.dp) {
                        Text(label, Modifier.padding(horizontal = 12.dp, vertical = 12.dp), style = TimeboxTheme.type.button,
                            color = foreground, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    }
                }
            }
        }
        if (age >= 0) Box(Modifier.align(Alignment.BottomCenter)
            .onGloballyPositioned { layout.receipt = it.boundsInRoot() }
            .graphicsLayer { alpha = arrivalAlpha(elapsed, timeout, reduced) }) {
            AssistantReplyDock(notice.message, reduced, action = "Undo", onAction = { lifecycle.undo(notice.id) })
        }
    }
}


@Composable
internal fun AssistantFlight(layout: ArrivalLayout, destination: Offset, place: ArrivalPlace, t: Float,
                             width: Float, dockTop: Float, actual: Boolean = false) {
    val colors = TimeboxTheme.colors
    val tint = if (actual) colors.actual else colors.planned
    val margin = with(LocalDensity.current) { 12.dp.toPx() }
    val start = layout.source.takeUnless { it == Offset.Zero } ?: Offset(width * .7f, dockTop + margin * 3)
    val bend = Offset(destination.x, if (place == ArrivalPlace.Below) dockTop - margin * 14 else start.y - margin * 8)
    fun point(f: Float) = lerp(lerp(start, bend, f), lerp(bend, destination, f), f)
    Canvas(Modifier.fillMaxSize()) {
        repeat(12) { i ->
            drawCircle(tint.copy(alpha = .5f - i * .04f), (4 - i * .26f).dp.toPx(),
                point((t - i * .012f).coerceAtLeast(0f)))
        }
    }
    val center = point(t)
    Surface(Modifier.offset { IntOffset(center.x.roundToInt() - 14.dp.roundToPx(), center.y.roundToInt() - 14.dp.roundToPx()) }
        .size(28.dp), shape = CircleShape, color = tint) {
        Icon(Icons.Outlined.AutoAwesome, null, Modifier.padding(5.dp), tint = if (actual) colors.onDone else colors.onAccent)
    }
}
