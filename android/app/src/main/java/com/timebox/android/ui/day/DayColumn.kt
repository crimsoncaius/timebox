package com.timebox.android.ui.day

import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.animate
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.animateScrollBy
import androidx.compose.foundation.gestures.detectHorizontalDragGestures
import androidx.compose.foundation.gestures.scrollBy
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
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
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.boundsInRoot
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import com.timebox.android.data.DAY_END_MINUTES
import com.timebox.android.data.Lane
import com.timebox.android.data.SLOT_MINUTES
import com.timebox.android.data.TimeBlock
import com.timebox.android.ui.components.Kicker
import com.timebox.android.ui.components.LoadingState
import com.timebox.android.ui.components.TransientFeedback
import com.timebox.android.ui.theme.TimeboxDimens
import com.timebox.android.ui.theme.TimeboxShapes
import com.timebox.android.ui.theme.TimeboxTheme
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.filterNotNull
import kotlinx.coroutines.launch
import java.time.LocalDate
import kotlin.math.roundToInt

/** How far sideways a drag must travel before it counts as changing the day. */
private val DAY_SWIPE_THRESHOLD = 55.dp
/** The column follows a sideways drag at this fraction of the finger's travel. */
private const val DAY_SWIPE_FOLLOW = 0.3f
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
internal fun DayLaneHeader(state: DayUiState, onRetry: (LocalDate) -> Unit) {
    val colors = TimeboxTheme.colors
    val totals = state.day?.laneTotals()
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(horizontal = TimeboxDimens.screenPadding)
            .padding(vertical = 16.dp)
            .testTag("day-lane-headers"),
        horizontalArrangement = Arrangement.spacedBy(TimeboxDimens.laneGap),
    ) {
        Spacer(Modifier.width(TimeboxDimens.gutterWidth))
        Kicker(laneHeader("Planned", totals?.planned ?: 0), colors.planned, Modifier.weight(1f))
        Kicker(laneHeader("Actual", totals?.actual ?: 0), colors.actual, Modifier.weight(1f))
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
    onCommitMove: (BlockRef, Int, Int) -> Unit,
    onLogGap: ((LocalDate, Int, Int) -> Unit)?,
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
        val opening = latestLanding?.takeIf { it.date == target.date }?.let { InitialScroll(it.minute, oneThirdDown = true) }
            ?: day?.let { if (current.skipScrollToNow) InitialScroll(current.selectedBlock?.startMinute ?: DEFAULT_SCROLL_MINUTE, false) else initialScroll(it, null) }
            ?: InitialScroll(DEFAULT_SCROLL_MINUTE, oneThirdDown = false)
        val to = navigationTarget(target.date, opening, item.size - grid, grid, list.readingLineY(), headroomPx)
        list.scrollToItem(to.index, to.offset)
        target.landed = true
        if (day != null) { jump = null; opened = true }
    }

    var swipePx by remember { mutableFloatStateOf(0f) }
    var settling by remember { mutableStateOf(false) }
    var viewportBounds by remember { mutableStateOf(Rect.Zero) }
    var dragPointer by remember { mutableStateOf<Pair<LocalDate, Float>?>(null) }
    var placementFailure by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(placementFailure) {
        if (placementFailure != null) { delay(4_000); placementFailure = null }
    }
    val edgeZonePx = with(density) { SAVED_BLOCK_DRAG_EDGE_ZONE.toPx() }
    LaunchedEffect(dragPointer != null) {
        while (true) {
            val (date, pointerY) = dragPointer ?: break
            val item = list.columnItems().firstOrNull { it.index == dayColumnIndex(date) }
            val step = edgeScrollStep(pointerY, viewportBounds.top, viewportBounds.bottom, edgeZonePx, SAVED_BLOCK_DRAG_SCROLL_STEP_PX, item)
            if (step != 0f) list.scrollBy(step)
            delay(SAVED_BLOCK_DRAG_SCROLL_FRAME_MILLIS)
        }
    }

    BoxWithConstraints(Modifier.fillMaxSize().clipToBounds().testTag("day-column")) {
        val widthPx = constraints.maxWidth.toFloat()
        val thresholdPx = with(density) { DAY_SWIPE_THRESHOLD.toPx() }

        fun settle(dayDelta: Long?) {
            if (settling) return
            settling = true
            scope.launch {
                val distance = dayDelta?.let {
                    sameClockScrollDistance(list.columnItems(), list.readingLineY(), gridPx(zoom?.scale ?: 1f), it.toInt())
                }
                coroutineScope {
                    launch { animate(swipePx, 0f, animationSpec = tween(DAY_SWIPE_SETTLE_MILLIS)) { value, _ -> swipePx = value } }
                    if (distance != null) list.animateScrollBy(distance, tween(DAY_SWIPE_SETTLE_MILLIS, easing = FastOutSlowInEasing))
                }
                settling = false
            }
        }

        LazyColumn(
            state = list,
            modifier = Modifier
                .fillMaxSize()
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
                .graphicsLayer { translationX = swipePx * DAY_SWIPE_FOLLOW }
                .dayColumnPinch(list, gridPx),
        ) {
            items(DAY_COLUMN_COUNT, key = { it }) { index ->
                val date = dayColumnDate(index)
                val interactive = !settling
                DayColumnItem(
                    date = date,
                    state = state,
                    isShown = date == state.date,
                    onRetry = { onRetry(date) },
                    onTapSlot = { lane, minute -> if (interactive) onTapSlot(date, lane, minute) },
                    onSelectBlock = { id -> if (interactive) onSelectBlock(BlockRef(date, id)) },
                    onCommitMove = { id, start, end -> onCommitMove(BlockRef(date, id), start, end) },
                    onLogGap = onLogGap?.let { log -> { start: Int, end: Int -> if (interactive) log(date, start, end) } },
                    onDragPointer = { y -> dragPointer = y?.let { date to it } },
                    onPlacementError = { placementFailure = it },
                )
            }
        }
        placementFailure?.let { message ->
            TransientFeedback(message, Modifier.align(Alignment.BottomCenter).padding(8.dp), isError = true)
        }
    }
}

@Composable
private fun DayColumnItem(
    date: LocalDate,
    state: DayUiState,
    isShown: Boolean,
    onRetry: () -> Unit,
    onTapSlot: (Lane, Int) -> Unit,
    onSelectBlock: (Int) -> Unit,
    onCommitMove: (Int, Int, Int) -> Unit,
    onLogGap: ((Int, Int) -> Unit)?,
    onDragPointer: (Float?) -> Unit,
    onPlacementError: (String) -> Unit,
) {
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
        DateDivider(
            title = dateDividerTitle(date, state.today),
            isToday = date == state.today,
            chip = endedDateChip(date.minusDays(1), state.pages[date.minusDays(1)]?.day?.laneTotals()),
            carried = timelineDay?.let { d -> d.blocks.filter { midnightContinuation(it, d)?.fromPrevious == true } }.orEmpty(),
            selectedId = selectedId,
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
                DayTimeline(
                    day = timelineDay ?: day,
                    selectedBlockId = selectedId,
                    draft = state.draft?.takeIf { it.date == date },
                    onTapSlot = onTapSlot,
                    onSelectBlock = onSelectBlock,
                    onCommitMove = onCommitMove,
                    onSavedPlannedBlockDragPointer = onDragPointer,
                    onPlacementError = onPlacementError,
                    onLogGap = onLogGap,
                )
            }
        }
    }
}

/**
 * The top of a date: its name, a quieter chip for the date that just ended, and a strong rule at
 * midnight. Blocks carried over from the previous date run through it, so both cards read as one.
 */
@Composable
private fun DateDivider(title: String, isToday: Boolean, chip: String?, carried: List<TimeBlock>, selectedId: Int?) {
    val colors = TimeboxTheme.colors
    Box(Modifier.fillMaxWidth()) {
        Row(Modifier.matchParentSize(), horizontalArrangement = Arrangement.spacedBy(TimeboxDimens.laneGap)) {
            Spacer(Modifier.width(TimeboxDimens.gutterWidth))
            for (lane in listOf(Lane.Planned, Lane.Actual)) {
                val block = carried.firstOrNull { it.lane == lane }
                Box(Modifier.weight(1f).fillMaxHeight().padding(horizontal = 3.dp)) {
                    if (block != null) {
                        Box(Modifier.fillMaxSize().background(blockFill(colors, lane, raised = block.id == selectedId, sliver = false)))
                        Box(Modifier.width(3.dp).fillMaxHeight().background(if (lane == Lane.Planned) colors.planned else colors.actual))
                    }
                }
            }
        }
        Column(Modifier.padding(top = 16.dp, bottom = 8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            // The title sits on a page-coloured pill so it stays legible over a carried block's strip.
            Text(
                title,
                style = TimeboxTheme.type.label,
                color = if (isToday) colors.planned else colors.on,
                modifier = Modifier.background(colors.bg, TimeboxShapes.chip).padding(horizontal = 8.dp, vertical = 2.dp),
            )
            chip?.let {
                Text(
                    it,
                    style = TimeboxTheme.type.bodySmall,
                    color = colors.onVariant,
                    modifier = Modifier.background(colors.low, TimeboxShapes.chip).padding(horizontal = 8.dp, vertical = 2.dp),
                )
            }
        }
    }
    Box(Modifier.fillMaxWidth().height(2.dp).background(colors.gridStrong).testTag("day-midnight"))
}
