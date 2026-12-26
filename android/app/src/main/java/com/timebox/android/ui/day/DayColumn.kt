package com.timebox.android.ui.day

import androidx.compose.animation.core.animate
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.gestures.detectHorizontalDragGestures
import androidx.compose.foundation.gestures.scrollBy
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Alignment
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.LocalPinnableContainer
import androidx.compose.ui.layout.boundsInRoot
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import com.timebox.android.data.DAY_END_MINUTES
import com.timebox.android.data.Day
import com.timebox.android.data.Lane
import com.timebox.android.data.SLOT_MINUTES
import com.timebox.android.data.TimeBlock
import com.timebox.android.ui.durationShort
import com.timebox.android.ui.components.Kicker
import com.timebox.android.ui.components.LoadingState
import com.timebox.android.ui.components.TransientFeedback
import com.timebox.android.ui.theme.TimeboxDimens
import com.timebox.android.ui.theme.TimeboxShapes
import com.timebox.android.ui.theme.TimeboxTheme
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.filterNotNull
import kotlinx.coroutines.launch
import java.time.ZoneId
import java.time.LocalDate
import kotlin.math.roundToInt

/** How far sideways a drag must travel before it counts as changing the day. */
private val DAY_SWIPE_THRESHOLD = 55.dp
private const val DAY_SWIPE_SETTLE_MILLIS = 280
private val SAVED_BLOCK_DRAG_EDGE_ZONE = 48.dp
private const val SAVED_BLOCK_DRAG_SCROLL_STEP_PX = 18f
private const val SAVED_BLOCK_DRAG_SCROLL_FRAME_MILLIS = 16L
private const val GRID_SLOTS = DAY_END_MINUTES / SLOT_MINUTES

/** The date items laid out in the viewport, measured from its top. */
internal fun LazyListState.columnItems(): List<ColumnItem> =
    layoutInfo.visibleItemsInfo.map { ColumnItem(it.index, it.offset, it.size) }

internal fun LazyListState.readingLineY(): Int = (layoutInfo.viewportSize.height * READING_LINE_FRACTION).roundToInt()

/** The released drag's date change, or null when it should snap back. */
internal fun committedDayDelta(dragPx: Float, thresholdPx: Float): Long? = when {
    dragPx < -thresholdPx -> 1L
    dragPx > thresholdPx -> -1L
    else -> null
}

/** A request to bring a date into view at its opening minute; each request is distinct. */
private class Jump(val date: LocalDate) {
    /** True once the column shows [date], before its page has loaded. */
    var landed = false
}

/** The lane totals for the shown date, held above the column while dates scroll beneath. */
@Composable
internal fun DayLaneHeader(state: DayUiState, onRetry: (LocalDate) -> Unit, appLane: DayUsage? = null) {
    val colors = TimeboxTheme.colors
    val totals = state.day?.laneTotals()
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(horizontal = TimeboxDimens.screenPadding)
            .padding(vertical = if (appLane == null) 16.dp else 8.dp)
            .testTag("day-lane-headers"),
        horizontalArrangement = Arrangement.spacedBy(TimeboxDimens.laneGap),
    ) {
        Spacer(Modifier.width(TimeboxDimens.gutterWidth))
        if (appLane == null) {
            Kicker(laneHeader("Planned", totals?.planned ?: 0), colors.planned, Modifier.weight(1f))
            Kicker(laneHeader("Actual", totals?.actual ?: 0), colors.actual, Modifier.weight(1f))
        } else {
            @Composable fun header(label: String, total: String, tint: Color, weight: Float = 1f) {
                Column(Modifier.weight(weight), horizontalAlignment = Alignment.CenterHorizontally) {
                    Kicker(label, tint)
                    Text(total, color = tint, style = TimeboxTheme.type.bodySmall, maxLines = 1)
                }
            }
            header("Planned", durationShort(totals?.planned ?: 0), colors.planned)
            header("Actual", durationShort(totals?.actual ?: 0), colors.actual)
            header("Apps", appLane.totalLabel, colors.onVariant, APP_LANE_WEIGHT)
        }
    }
    val problem = state.currentPage.problem
    if (state.day != null && problem != null) StaleDayStatus(problem) { onRetry(state.date) }
}

/**
 * Every date in one vertical column. The date under the reading line is the shown date; taps,
 * selections and drags act on whichever date they land on.
 */
@Composable
internal fun DayColumn(
    state: DayUiState,
    landing: LandingTarget?,
    onReadingDateChange: (LocalDate) -> Unit,
    onRetry: (LocalDate) -> Unit,
    onTapSlot: (LocalDate, Lane, Int) -> Unit,
    onSelectBlock: (BlockRef) -> Unit,
    onCommitMove: (BlockRef, ColumnSpan) -> Unit,
    onLogGap: ((LocalDate, Int, Int) -> Unit)?,
    appLane: DayUsage? = null,
) {
    val density = LocalDensity.current
    val zoom = LocalTimelineZoom.current
    val scope = rememberCoroutineScope()
    val list = rememberLazyListState(initialFirstVisibleItemIndex = dayColumnIndex(state.date))
    val slotPx = with(density) { TimeboxDimens.slotHeight.toPx() }
    val gridPx: (Float) -> Float = { scale -> slotPx * scale * GRID_SLOTS }
    val headroomPx = with(density) { 24.dp.roundToPx() }
    val latestState by rememberUpdatedState(state)
    val latestLanding by rememberUpdatedState(landing)
    val visit = LocalAnswerVisit.current
    DisposableEffect(visit, list, zoom, slotPx) {
        visit?.readingMinute = {
            clockAnchor(list.columnItems(), list.readingLineY(), gridPx(zoom?.scale ?: 1f))
                ?.minute?.roundToInt()?.coerceIn(0, 1439) ?: 0
        }
        onDispose { visit?.readingMinute = null }
    }

    // Report the date under the reading line; the view model makes it the shown date.
    var reported by rememberSaveable { mutableStateOf<LocalDate?>(null) }
    val readingDate by remember { derivedStateOf { itemAtReadingLine(list.columnItems(), list.readingLineY())?.let { dayColumnDate(it.index) } } }
    val latestReadingChange by rememberUpdatedState(onReadingDateChange)
    LaunchedEffect(list) {
        snapshotFlow { readingDate }.filterNotNull().distinctUntilChanged().collect { date ->
            reported = date
            latestReadingChange(date)
        }
    }

    // A date the column did not report came from elsewhere: the week strip, Today, a route or a landing.
    var handledNowRequest by rememberSaveable { mutableIntStateOf(state.scrollToNowRequest) }
    var handledLanding by rememberSaveable { mutableStateOf<String?>(null) }
    // Day opens once at the shown date's opening minute (the Now Line on Today); a restored column keeps its place.
    var opened by rememberSaveable { mutableStateOf(false) }
    var jump by remember { mutableStateOf(if (opened) null else Jump(state.date)) }
    LaunchedEffect(state.date, state.scrollToNowRequest, landing?.key) {
        when {
            landing != null && landing.key != handledLanding -> { handledLanding = landing.key; jump = Jump(landing.date) }
            state.scrollToNowRequest != handledNowRequest -> { handledNowRequest = state.scrollToNowRequest; jump = Jump(state.date) }
            state.date != reported -> jump = Jump(state.date)
        }
    }
    val jumpLoaded = jump?.let { state.page(it.date).day != null } ?: false
    LaunchedEffect(jump, jumpLoaded) {
        val target = jump ?: return@LaunchedEffect
        while (list.readingLineY() <= 0) withFrameNanos { }
        val index = dayColumnIndex(target.date)
        // A user who scrolled away while the date loaded keeps their place.
        if (target.landed && readingDate != target.date) {
            jump = null
            return@LaunchedEffect
        }
        if (list.columnItems().none { it.index == index }) {
            list.scrollToItem(index)
            withFrameNanos { }
        }
        val grid = gridPx(zoom?.scale ?: 1f)
        val item = list.columnItems().firstOrNull { it.index == index } ?: return@LaunchedEffect
        val current = latestState
        val day = current.page(target.date).day
        val destination = latestLanding?.takeIf { it.date == target.date }
        val opening = destination?.let { InitialScroll(it.minute, oneThirdDown = !it.draft) }
            ?: day?.let { if (current.skipScrollToNow) InitialScroll(current.selectedBlock?.startMinute ?: DEFAULT_SCROLL_MINUTE, false) else initialScroll(it, null) }
            ?: InitialScroll(DEFAULT_SCROLL_MINUTE, oneThirdDown = false)
        val headroom = if (destination?.draft == true) {
            minOf(list.layoutInfo.viewportSize.height / 6f, grid / GRID_SLOTS * 1.5f).roundToInt()
        } else headroomPx
        val to = navigationTarget(target.date, opening, item.size - grid, grid, list.readingLineY(), headroom)
        list.scrollToItem(to.index, to.offset)
        target.landed = true
        if (day != null) { jump = null; opened = true }
    }

    var swipePx by remember { mutableFloatStateOf(0f) }
    var settling by remember { mutableStateOf(false) }
    var viewportBounds by remember { mutableStateOf(Rect.Zero) }
    var swipeHint by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(swipeHint) {
        if (swipeHint != null) { delay(3_000); swipeHint = null }
    }
    var placementFailure by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(placementFailure) {
        if (placementFailure != null) { delay(4_000); placementFailure = null }
    }

    // A saved block's move or resize, owned here so it can carry the block across dates.
    var held by remember { mutableStateOf<HeldBlock?>(null) }
    var pointerY by remember { mutableFloatStateOf(0f) }
    fun grid() = gridPx(zoom?.scale ?: 1f)
    fun viewportMinute(rootY: Float) = columnMinuteAt(list.columnItems(), rootY - viewportBounds.top, grid())
    val room by remember { derivedStateOf { held?.let { laneRoom(latestState.loadedDays(), it.ref.date, it.block) } } }
    // Read on every scroll frame too, so a block carried by auto-scroll follows the still finger.
    val drag by remember {
        derivedStateOf {
            val hold = held ?: return@derivedStateOf null
            val at = viewportMinute(pointerY) ?: return@derivedStateOf null
            resolveColumnDrag(hold.mode, hold.original, snapToBlockInteractionStep((at - hold.grab).toFloat()), room ?: return@derivedStateOf null)
        }
    }
    fun onBlockDrag(date: LocalDate, event: BlockDragEvent) {
        val day = latestState.page(date).day
        when (event) {
            is BlockDragEvent.Start -> {
                val block = day?.blocks?.firstOrNull { it.id == event.blockId } ?: return
                val at = viewportMinute(event.pointerY) ?: return
                pointerY = event.pointerY
                held = HeldBlock(BlockRef(date, block.id), block, event.mode, realSpan(block, day), at)
            }
            is BlockDragEvent.Move -> pointerY = event.pointerY
            BlockDragEvent.End -> {
                val hold = held ?: return
                val landing = drag?.landing
                held = null
                if (landing == null) placementFailure = NO_NEARBY_BLOCK_SPACE
                else if (landing != hold.original) onCommitMove(hold.ref, landing)
            }
            BlockDragEvent.Cancel -> held = null
            is BlockDragEvent.Nudge -> {
                val block = day?.blocks?.firstOrNull { it.id == event.blockId } ?: return
                val original = realSpan(block, day)
                resolveColumnDrag(DragMode.Move, original, event.minutes, laneRoom(latestState.loadedDays(), date, block)).landing
                    ?.let { onCommitMove(BlockRef(date, block.id), it) }
                    ?: run { placementFailure = NO_NEARBY_BLOCK_SPACE }
            }
        }
    }
    val edgeZonePx = with(density) { SAVED_BLOCK_DRAG_EDGE_ZONE.toPx() }
    LaunchedEffect(held != null) {
        while (held != null) {
            val bounds = room?.bounds ?: break
            val items = list.columnItems()
            val step = edgeScrollStep(
                pointerY - viewportBounds.top, viewportBounds.height, edgeZonePx, SAVED_BLOCK_DRAG_SCROLL_STEP_PX,
                roomTop = columnEdgeY(items, bounds.start, grid(), isEnd = false) ?: 0f,
                roomBottom = columnEdgeY(items, bounds.end, grid(), isEnd = true) ?: 0f,
            )
            if (step != 0f) list.scrollBy(step)
            delay(SAVED_BLOCK_DRAG_SCROLL_FRAME_MILLIS)
        }
    }

    BoxWithConstraints(Modifier.fillMaxSize().clipToBounds().testTag("day-column")) {
        val widthPx = constraints.maxWidth.toFloat()
        val thresholdPx = with(density) { DAY_SWIPE_THRESHOLD.toPx() }

        fun clockHint(delta: Long): SwipeClock? {
            val zone = latestState.day?.timezone ?: return null
            val anchor = clockAnchor(list.columnItems(), list.readingLineY(), grid()) ?: return null
            return swipeClock(dayColumnDate(anchor.index).plusDays(delta), anchor.minute.toInt(), ZoneId.of(zone))
        }

        fun destination(delta: Long) = swipeTarget(
            list.columnItems(), list.readingLineY(), grid(), delta.toInt(), clockHint(delta)?.shift ?: 0,
        )

        fun settle(dayDelta: Long?) {
            if (settling) return
            settling = true
            val target = dayDelta?.let { destination(it) }
            swipeHint = dayDelta?.let { clockHint(it)?.hint }
            scope.launch {
                try {
                    val end = if (target == null || dayDelta == null) 0f else -widthPx * dayDelta.toFloat()
                    animate(swipePx, end, animationSpec = tween(DAY_SWIPE_SETTLE_MILLIS)) { value, _ -> swipePx = value }
                    // Swap the underlying dates in the same layout pass that removes the preview.
                    if (target != null) list.requestScrollToItem(target.index, target.offset)
                } finally {
                    swipePx = 0f
                    settling = false
                }
            }
        }

        val gestures = Modifier
            .onGloballyPositioned { viewportBounds = it.boundsInRoot() }
            // Outside the list's own scrolling and the block handlers, so Compose's gesture
            // arbitration keeps their priority.
            .pointerInput(widthPx) {
                detectHorizontalDragGestures(
                    onDragStart = { if (!settling) swipePx = 0f },
                    onDragCancel = { settle(null) },
                    onDragEnd = { settle(committedDayDelta(swipePx, thresholdPx)) },
                    onHorizontalDrag = { change, amount ->
                        if (!settling) {
                            change.consume()
                            swipePx = (swipePx + amount).coerceIn(-widthPx, widthPx)
                        }
                    },
                )
            }
            .dayColumnPinch(list, gridPx)

        // Only recompose when the incoming date changes. The layers track every pixel.
        val delta = remember { derivedStateOf { committedDayDelta(swipePx, 0f) } }.value

        @Composable
        fun TimelinePage(pageList: LazyListState, preview: Boolean, modifier: Modifier) {
            LazyColumn(
                state = pageList,
                userScrollEnabled = !preview && !settling && delta == null,
                modifier = modifier.fillMaxSize(),
            ) {
                items(DAY_COLUMN_COUNT, key = { it }) { index ->
                    val date = dayColumnDate(index)
                    val interactive = !preview && !settling
                    DayColumnItem(
                        list = pageList,
                        date = date,
                        state = state,
                        appLane = appLane,
                        isShown = !preview && date == state.date,
                        onRetry = { onRetry(date) },
                        onTapSlot = { lane, minute -> if (interactive) onTapSlot(date, lane, minute) },
                        onSelectBlock = { id -> if (interactive) onSelectBlock(BlockRef(date, id)) },
                        onBlockDrag = { event -> if (interactive || event !is BlockDragEvent.Start) onBlockDrag(date, event) },
                        heldBlockId = held?.block?.id,
                        holdsDrag = held?.ref?.date == date,
                        onLogGap = onLogGap?.let { log -> { start: Int, end: Int -> if (interactive) log(date, start, end) } },
                        onPlacementError = { placementFailure = it },
                    )
                }
            }
        }

        TimelinePage(list, false, gestures.graphicsLayer { translationX = swipePx })
        if (delta != null) {
            val target = destination(delta)
            if (target != null) {
                val preview = remember(target) {
                    LazyListState().apply { requestScrollToItem(target.index, target.offset) }
                }
                TimelinePage(preview, true, Modifier.graphicsLayer {
                    translationX = swipePx + widthPx * delta.toFloat()
                })
            }
        }
        val hint = if (!settling && delta != null) clockHint(delta)?.hint else swipeHint
        hint?.let { TransientFeedback(it, Modifier.align(Alignment.BottomCenter).padding(8.dp)) }
        held?.let { hold ->
            val carried = drag ?: return@let
            val day = state.page(hold.ref.date).day ?: return@let
            val label = remember(hold, carried.landing, state.pages) {
                carried.landing?.let { landingLabel(hold.block, day, state.loadedDays().values, hold.original, it) }
            }
            HeldBlockGhost(hold, carried, list, grid(), label, appLane != null)
            val finger = with(density) { (pointerY - viewportBounds.top).toDp() }
            val readout = when {
                carried.landing == null -> NO_NEARBY_BLOCK_SPACE
                label == null -> "Choose a valid, unambiguous time"
                else -> listOfNotNull(label.range, durationShort(label.minutes), label.change).joinToString(" · ")
            }
            Text(
                readout, style = TimeboxTheme.type.bodySmall, color = TimeboxTheme.colors.on,
                modifier = Modifier.align(Alignment.TopCenter)
                    .offset(y = if (finger < 96.dp) finger + 36.dp else finger - 88.dp)
                    .padding(horizontal = 12.dp).shadow(6.dp, TimeboxShapes.cell)
                    .background(TimeboxTheme.colors.actualSurface, TimeboxShapes.cell)
                    .padding(horizontal = 12.dp, vertical = 8.dp).testTag("block-drag-clock"),
            )
        }
        placementFailure?.let { message ->
            TransientFeedback(message, Modifier.align(Alignment.BottomCenter).padding(8.dp), isError = true)
        }
    }
}

@Composable
private fun DayColumnItem(
    list: LazyListState,
    date: LocalDate,
    state: DayUiState,
    isShown: Boolean,
    appLane: DayUsage?,
    onRetry: () -> Unit,
    onTapSlot: (Lane, Int) -> Unit,
    onSelectBlock: (Int) -> Unit,
    onBlockDrag: (BlockDragEvent) -> Unit,
    heldBlockId: Int?,
    holdsDrag: Boolean,
    onLogGap: ((Int, Int) -> Unit)?,
    onPlacementError: (String) -> Unit,
) {
    // The drag's gesture lives in this date's card, so the date stays composed while the drag carries the block away.
    val pinnable = LocalPinnableContainer.current
    DisposableEffect(holdsDrag, pinnable) {
        val handle = if (holdsDrag) pinnable?.pin() else null
        onDispose { handle?.release() }
    }
    val page = state.page(date)
    val day = page.day
    // A Reporting Day of 23 or 25 hours lists its Actual Blocks above the grid instead.
    val timelineDay = day?.takeIf { d -> d.actualBlocks.any { it.dayLengthMinutes != 1440 } }
        ?.let { d -> d.copy(blocks = d.blocks.filter { it.lane != Lane.Actual }) } ?: day
    val selectedId = state.selected?.id
    Column(
        Modifier
            .fillMaxWidth()
            .padding(horizontal = TimeboxDimens.screenPadding)
            .then(if (isShown && day != null) Modifier.testTag("loaded-day-$date") else Modifier),
    ) {
        Box(
            Modifier.fillMaxWidth().height(2.dp).background(TimeboxTheme.colors.midnightDivider)
                .testTag("day-midnight").semantics { contentDescription = dateDividerTitle(date, state.today) },
        )
        when {
            day == null -> Box(Modifier.fillMaxWidth().height(timelineSlotHeight() * GRID_SLOTS)) {
                if (!page.loading && (page.problem != null || page.error != null)) {
                    DayCouldNotLoad(date, page.problem ?: LoadProblem.Other, onRetry, Modifier.fillMaxWidth())
                } else {
                    LoadingState(Modifier.fillMaxWidth().height(160.dp))
                }
            }
            else -> {
                if (timelineDay !== day) ReportingDayActuals(day, onSelectBlock)
                val layout = LocalArrivalLayout.current
                val usage = if (appLane == null || appLane.date == date) appLane else rememberDayUsage(day)
                DayTimeline(
                    modifier = if (isShown && layout != null) Modifier.onGloballyPositioned { layout.measure(it, usage != null) } else Modifier,
                    apps = if (usage == null) null else { modifier -> DayAppLane(usage, modifier) },
                    day = timelineDay ?: day,
                    continuous = true,
                    labelsAbove = visibleOvernightLabels(list, state.page(date.minusDays(1)).day),
                    selectedBlockId = selectedId,
                    draft = state.draft?.takeIf { it.date == date },
                    onTapSlot = onTapSlot,
                    onSelectBlock = onSelectBlock,
                    onBlockDrag = onBlockDrag,
                    heldBlockId = heldBlockId,
                    onPlacementError = onPlacementError,
                    onLogGap = onLogGap,
                )
            }
        }
    }
}

/** Repeat the label only once the first segment's title has scrolled away, or if it never fit. */
@Composable
private fun visibleOvernightLabels(list: LazyListState, previous: Day?): Set<Int> {
    if (previous == null) return emptySet()
    val slot = timelineSlotHeight()
    val density = LocalDensity.current
    val labels by remember(list, previous, slot, density) {
        val heights = previous.blocks.filter { midnightContinuation(it, previous)?.intoNext == true }
            .filterNot { it.lane == Lane.Actual && previous.actualBlocks.any { a -> a.dayLengthMinutes != DAY_END_MINUTES } }
            .associate { it.id to slot * ((DAY_END_MINUTES - (it.startPosition?.toFloat() ?: it.startMinute.toFloat())) / SLOT_MINUTES) }
        derivedStateOf {
            val item = list.layoutInfo.visibleItemsInfo.firstOrNull { it.index == dayColumnIndex(previous.date) }
                ?: return@derivedStateOf emptySet()
            val visible = with(density) { (item.offset + item.size).toDp() }
            heights.filterValues { height -> height >= 22.dp && height - 22.dp < visible }.keys
        }
    }
    return labels
}

/** A saved block a drag holds: [grab] is the column minute first under the finger, and [original] its whole interval then. */
private class HeldBlock(val ref: BlockRef, val block: TimeBlock, val mode: DragMode, val original: ColumnSpan, val grab: Double)

/**
 * The held block, drawn over the column so it reads as one block wherever the drag carries it, even
 * across a divider. An outline marks where a drop saves it when that differs from under the finger.
 */
@Composable
private fun HeldBlockGhost(hold: HeldBlock, drag: ColumnDrag, list: LazyListState, gridPx: Float, label: DayClockLabel?, apps: Boolean) {
    val colors = TimeboxTheme.colors
    val density = LocalDensity.current
    val items = list.columnItems()
    val lane = hold.block.lane
    fun place(span: ColumnSpan): Pair<Dp, Dp>? {
        val top = columnEdgeY(items, span.start, gridPx, isEnd = false) ?: return null
        val bottom = columnEdgeY(items, span.end, gridPx, isEnd = true) ?: return null
        return with(density) { top.toDp() to maxOf(bottom - top, 1f).toDp() }
    }
    @Composable
    fun inLane(span: ColumnSpan, content: @Composable (Dp) -> Unit) {
        val (top, height) = place(span) ?: return
        Row(
            Modifier.fillMaxWidth().padding(horizontal = TimeboxDimens.screenPadding).offset(y = top),
            horizontalArrangement = Arrangement.spacedBy(TimeboxDimens.laneGap),
        ) {
            Spacer(Modifier.width(TimeboxDimens.gutterWidth))
            for (each in listOf(Lane.Planned, Lane.Actual)) {
                Box(Modifier.weight(1f).height(height).padding(horizontal = 3.dp)) {
                    if (each == lane) content(height)
                }
            }
            if (apps) Spacer(Modifier.weight(APP_LANE_WEIGHT))
        }
    }
    drag.landing?.let { landing ->
        inLane(landing) {
            Box(
                Modifier.fillMaxSize()
                    .border(1.dp, (if (lane == Lane.Planned) colors.planned else colors.actual).copy(alpha = 0.65f), TimeboxShapes.block)
                    .testTag("saved-${lane.wire}-move-preview"),
            )
        }
    }
    inLane(drag.card) { height ->
        val grooves = height >= TimeboxDimens.resizeHandleMinHeight
        Box(
            Modifier.fillMaxSize()
                .graphicsLayer { rotationZ = -1f }
                .shadow(16.dp, TimeboxShapes.block, clip = false)
                .clipInPlace(TimeboxShapes.block)
                .background(blockFill(colors, lane, raised = true, sliver = height < 22.dp))
                .testTag("held-block-${hold.block.id}"),
        ) {
            BlockFace(
                block = hold.block,
                height = height,
                startGroove = grooves,
                endGroove = grooves,
                selected = false,
                durationMinutes = label?.minutes,
                clockChange = label?.change,
                secondary = label?.range,
            )
        }
    }
}
