package com.timebox.android.ui.day

import androidx.compose.animation.core.animateDpAsState
import androidx.compose.animation.core.spring
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.ui.unit.sp
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.requiredSize
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.RectangleShape
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.input.pointer.PointerInputScope
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.findRootCoordinates
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.layout.positionInRoot
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.CustomAccessibilityAction
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.customActions
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import com.timebox.android.data.Day
import com.timebox.android.data.Lane
import com.timebox.android.data.MIN_PLANNED_BLOCK_MINUTES
import com.timebox.android.data.SLOT_MINUTES
import com.timebox.android.data.TimeBlock
import com.timebox.android.data.primaryIdentity
import com.timebox.android.data.secondaryIdentity
import com.timebox.android.ui.gutterLabel
import com.timebox.android.ui.durationShort
import com.timebox.android.ui.hhmm
import com.timebox.android.ui.planning.PlanningDraftPlacement
import com.timebox.android.ui.theme.TimeboxDimens
import com.timebox.android.ui.theme.TimeboxShapes
import com.timebox.android.ui.theme.TimeboxTheme
import kotlinx.coroutines.delay
import kotlin.math.max
import kotlin.math.roundToInt

enum class DragMode { Move, ResizeStart, ResizeEnd }

/**
 * A saved block's move or resize as a timeline reports it. The Day column owns the drag, since a
 * block can be carried across dates; pointer y's are in root coordinates.
 */
sealed interface BlockDragEvent {
    data class Start(val blockId: Int, val mode: DragMode, val pointerY: Float) : BlockDragEvent
    data class Move(val pointerY: Float) : BlockDragEvent
    data object End : BlockDragEvent
    data object Cancel : BlockDragEvent
    /** The accessibility action that moves a block by [minutes]. */
    data class Nudge(val blockId: Int, val minutes: Int) : BlockDragEvent
}

/**
 * The drawn groove is only 8dp, so the grab zone reaches a little further than the paint, but never
 * more than a third of the card, or a one-slot block would have no move surface. An edge without a
 * groove only moves.
 */
private fun PointerInputScope.dragModeForPress(pressY: Float, startEdge: Boolean = true, endEdge: Boolean = true): DragMode {
    val grab = minOf(
        maxOf(TimeboxDimens.grooveHeight.toPx(), 14.dp.toPx()),
        size.height / 3f,
    )
    return when {
        startEdge && pressY < grab -> DragMode.ResizeStart
        endEdge && pressY > size.height - grab -> DragMode.ResizeEnd
        else -> DragMode.Move
    }
}

enum class PlanningPreviewState { Valid, Invalid, Pending }

/**
 * Running Actuals grow to now. A Planned Block that merely corresponds to a
 * running Actual must not inherit that live height — the plan keeps its own times.
 */
internal fun isLiveActualBlock(block: TimeBlock, day: Day): Boolean =
    block.lane == Lane.Actual &&
        day.date == day.today &&
        day.actualBlocks.any { it.actualBlock.id == block.actualBlockId && it.actualBlock.endAt == null }

internal fun displayedBlockEndMinute(block: TimeBlock, day: Day, nowMinute: Int?): Int {
    val running = isLiveActualBlock(block, day)
    return if (running) (nowMinute ?: block.endMinute).coerceIn(
        block.startMinute,
        maxOf(block.startMinute, day.visibleEnd),
    ) else block.endMinute
}

data class PlanningDropPreview(
    val title: String,
    val startMinute: Int,
    val endMinute: Int,
    val state: PlanningPreviewState,
)

@Composable
fun DayTimeline(
    day: Day,
    selectedBlockId: Int?,
    draft: Draft?,
    onTapSlot: (Lane, Int) -> Unit,
    onSelectBlock: (Int) -> Unit,
    /** Saved blocks' moves and resizes; null leaves their times fixed. */
    onBlockDrag: ((BlockDragEvent) -> Unit)? = null,
    /** The block a drag holds. Its cards hide while the Day column draws it. */
    heldBlockId: Int? = null,
    showActual: Boolean = true,
    continuous: Boolean = false,
    labelsAbove: Set<Int> = emptySet(),
    planningPreview: PlanningDropPreview? = null,
    placementSelected: Boolean = false,
    onPlacementError: (String) -> Unit = {},
    onPlannedLaneBoundsChanged: (Rect) -> Unit = {},
    planningDrafts: List<PlanningDraftPlacement> = emptyList(),
    planningDraftGesturesEnabled: Boolean = true,
    draggingPlanningTaskId: Int? = null,
    onPlanningDraftDragStart: (PlanningDraftPlacement, Offset, Float) -> Unit = { _, _, _ -> },
    onPlanningDraftDrag: (Offset) -> Unit = {},
    onPlanningDraftDragEnd: (PlanningDraftPlacement, Offset) -> Unit = { _, _ -> },
    onPlanningDraftDragCancel: () -> Unit = {},
    onPlanningDraftResize: (Int, Int, Int) -> Unit = { _, _, _ -> },
    onReturnPlanningDraft: (Int) -> Unit = {},
    onLogGap: ((Int, Int) -> Unit)? = null,
    modifier: Modifier = Modifier,
    apps: (@Composable (Modifier) -> Unit)? = null,
) {
    val colors = TimeboxTheme.colors
    val slotHeight = timelineSlotHeight()
    val slots = day.slotCount
    val totalHeight = slotHeight * slots

    Box(modifier = modifier.fillMaxWidth().height(totalHeight)) {
        Row(
            modifier = Modifier.fillMaxSize(),
            horizontalArrangement = Arrangement.spacedBy(TimeboxDimens.laneGap),
        ) {
            HourGutter(
                continuous = continuous,
                day = day,
                slotHeight = slotHeight,
                modifier = Modifier
                    .width(TimeboxDimens.gutterWidth)
                    .fillMaxSize(),
            )
            LaneColumn(
                day = day,
                continuous = continuous,
                labelsAbove = labelsAbove,
                lane = Lane.Planned,
                slotHeight = slotHeight,
                selectedBlockId = selectedBlockId,
                draft = draft,
                onBlockDrag = onBlockDrag,
                heldBlockId = heldBlockId,
                onTapSlot = onTapSlot,
                onSelectBlock = onSelectBlock,
                planningPreview = planningPreview,
                placementSelected = placementSelected,
                onPlacementError = onPlacementError,
                onBoundsChanged = onPlannedLaneBoundsChanged,
                planningDrafts = planningDrafts,
                planningDraftGesturesEnabled = planningDraftGesturesEnabled,
                draggingPlanningTaskId = draggingPlanningTaskId,
                onPlanningDraftDragStart = onPlanningDraftDragStart,
                onPlanningDraftDrag = onPlanningDraftDrag,
                onPlanningDraftDragEnd = onPlanningDraftDragEnd,
                onPlanningDraftDragCancel = onPlanningDraftDragCancel,
                onPlanningDraftResize = onPlanningDraftResize,
                onReturnPlanningDraft = onReturnPlanningDraft,
                modifier = Modifier.weight(1f).fillMaxSize(),
            )
            if (showActual) {
                LaneColumn(
                    day = day,
                    continuous = continuous,
                    labelsAbove = labelsAbove,
                    lane = Lane.Actual,
                    onPlacementError = onPlacementError,
                    slotHeight = slotHeight,
                    selectedBlockId = selectedBlockId,
                    draft = draft,
                    onBlockDrag = onBlockDrag,
                    heldBlockId = heldBlockId,
                    onTapSlot = onTapSlot,
                    onSelectBlock = onSelectBlock,
                    onLogGap = onLogGap,
                    compactGaps = apps != null,
                    modifier = Modifier.weight(1f).fillMaxSize(),
                )
                apps?.invoke(Modifier.weight(APP_LANE_WEIGHT).fillMaxSize())
            }
        }

        val nowMinute = rememberNowMinute(day)
        if (day.date == day.today && nowMinute != null &&
            nowMinute >= day.visibleStart && nowMinute < day.visibleEnd
        ) {
            val y = slotHeight * ((nowMinute - day.visibleStart).toFloat() / SLOT_MINUTES)
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    // The lanes sit one gap past the gutter, so the rule has to start there
                    // too or it hangs over the gutter's hairline.
                    .padding(start = TimeboxDimens.gutterWidth + TimeboxDimens.laneGap)
                    .offset(y = y)
                    .height(1.dp)
                    .background(colors.now)
                    .testTag("day-now-line"),
                // The knob is seven times the rule's height, so it is centred on the rule
                // rather than hung off its top corner.
                contentAlignment = Alignment.CenterStart,
            ) {
                // requiredSize, not size: the rule is 1dp tall and hands that down as a
                // maximum, which squashes the knob into a dash floating clear of the line.
                Box(
                    modifier = Modifier
                        .offset(x = (-3).dp)
                        .requiredSize(7.dp)
                        .clipInPlace(CircleShape)
                        .background(colors.now),
                )
            }
        }
    }
}

// A tracking receipt can refresh the journal before the Day clock ticks.
// Keep the line and live card together at the latest observed minute.
internal fun Day.timelineNowMinute(): Int? {
    val minute = nowMinuteAt()
    if (date != today) return minute
    val live = actualBlocks.firstOrNull { it.actualBlock.endAt == null } ?: return minute
    return maxOf(minute ?: live.endMinute, live.endMinute)
}

/** A slot is 30 minutes tall, so anything finer than this moves the rule sub-pixel. */
private const val NOW_TICK_MILLIS = 30_000L

/**
 * The now line's minute, ticking locally so the rule creeps down between fetches.
 *
 * `serverNowMinute` is a snapshot taken when the day was loaded; without this the line
 * would sit wherever it was when the screen opened until something reloaded the day.
 */
@Composable
private fun rememberNowMinute(day: Day): Int? {
    var minute by remember(day) { mutableStateOf(day.timelineNowMinute()) }
    LaunchedEffect(day) {
        // Re-synced at the top of the loop as well as on first composition, so a fresh day
        // takes effect immediately rather than after the next tick.
        minute = day.timelineNowMinute()
        while (true) {
            delay(NOW_TICK_MILLIS)
            minute = day.timelineNowMinute()
        }
    }
    return minute
}

@Composable
private fun HourGutter(continuous: Boolean, day: Day, slotHeight: Dp, modifier: Modifier = Modifier) {
    val colors = TimeboxTheme.colors
    // The rule is drawn against the gutter's full width so the hour ticks meet it.
    // Only the labels are inset, which is what keeps them clear of the rule.
    Box(modifier = modifier.drawRightHairline(colors.hairline)) {
        repeat(day.slotCount) { index ->
            val minute = day.visibleStart + index * SLOT_MINUTES
            val onHour = minute % 60 == 0
            Column(
                modifier = Modifier
                    .offset(y = slotHeight * index)
                    .fillMaxWidth()
                    .height(slotHeight),
            ) {
                Box(
                    Modifier
                        .fillMaxWidth()
                        .height(1.dp)
                        .background(when {
                            continuous && index == 0 -> Color.Transparent
                            onHour -> colors.gridStrong
                            else -> colors.gridSoft
                        }),
                )
                if (onHour || index == 0) {
                    Text(
                        text = gutterLabel(minute),
                        style = TimeboxTheme.type.gutter,
                        color = colors.timelineLabel,
                        textAlign = TextAlign.End,
                        maxLines = 1,
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(top = 2.dp, end = TimeboxDimens.gutterLabelGap)
                            .testTag("day-hour-$minute"),
                    )
                }
            }
        }
    }
}

/** 1px rule down the right edge of the hour gutter. */
private fun Modifier.drawRightHairline(color: Color): Modifier = drawBehind {
    drawRect(
        color = color,
        topLeft = Offset(size.width - 1f, 0f),
        size = Size(1f, size.height),
    )
}

@Composable
private fun LaneColumn(
    continuous: Boolean,
    labelsAbove: Set<Int>,
    day: Day,
    lane: Lane,
    slotHeight: Dp,
    selectedBlockId: Int?,
    draft: Draft?,
    onBlockDrag: ((BlockDragEvent) -> Unit)?,
    heldBlockId: Int?,
    onTapSlot: (Lane, Int) -> Unit,
    onSelectBlock: (Int) -> Unit,
    planningPreview: PlanningDropPreview? = null,
    placementSelected: Boolean = false,
    onPlacementError: (String) -> Unit = {},
    onBoundsChanged: ((Rect) -> Unit)? = null,
    planningDrafts: List<PlanningDraftPlacement> = emptyList(),
    planningDraftGesturesEnabled: Boolean = true,
    draggingPlanningTaskId: Int? = null,
    onPlanningDraftDragStart: (PlanningDraftPlacement, Offset, Float) -> Unit = { _, _, _ -> },
    onPlanningDraftDrag: (Offset) -> Unit = {},
    onPlanningDraftDragEnd: (PlanningDraftPlacement, Offset) -> Unit = { _, _ -> },
    onPlanningDraftDragCancel: () -> Unit = {},
    onPlanningDraftResize: (Int, Int, Int) -> Unit = { _, _, _ -> },
    onReturnPlanningDraft: (Int) -> Unit = {},
    onLogGap: ((Int, Int) -> Unit)? = null,
    compactGaps: Boolean = false,
    modifier: Modifier = Modifier,
) {
    val colors = TimeboxTheme.colors
    val surface = if (lane == Lane.Planned) colors.plannedSurface else colors.actualSurface
    val borderColor = if (lane == Lane.Planned) colors.plannedBorder else colors.actualBorder
    val density = LocalDensity.current
    val slotPx = with(density) { slotHeight.toPx() }

    // In the scrolling column, midnight owns the only horizontal rule between dates.
    val frame = if (continuous) {
        Modifier.clipInPlace(RectangleShape).background(surface).drawBehind {
            val width = 1.dp.roundToPx().toFloat()
            drawRect(borderColor, size = Size(width, size.height))
            drawRect(borderColor, Offset(size.width - width, 0f), Size(width, size.height))
        }
    } else {
        val shape = RoundedCornerShape(3.dp)
        Modifier.clipInPlace(shape).background(surface).border(1.dp, borderColor, shape)
    }
    Box(
        modifier = modifier.then(frame)
            .testTag("day-lane-${lane.name.lowercase()}")
            .then(
                if (onBoundsChanged != null) {
                    Modifier.onGloballyPositioned {
                        // Drop times need the full lane origin, including the portion above
                        // the scroll viewport. Clipped bounds would reset it to the viewport top.
                        onBoundsChanged(it.findRootCoordinates().localBoundingBoxOf(it, clipBounds = false))
                    }
                } else {
                    Modifier
                }
            )
            .pointerInput(day.visibleStart, day.visibleEnd, lane, slotHeight) {
                detectTapGestures { offset ->
                    val rawMinute = day.visibleStart + offset.y / slotPx * SLOT_MINUTES
                    val minute = initialBlockStart(rawMinute, day.visibleStart, day.visibleEnd)
                    onTapSlot(lane, minute)
                }
            },
    ) {
        // Slot rules, matching the gutter's hour/half-hour weighting.
        for (index in (if (continuous) 1 else 0) until day.slotCount) {
            val minute = day.visibleStart + index * SLOT_MINUTES
            Box(
                modifier = Modifier
                    .offset(y = slotHeight * index)
                    .fillMaxWidth()
                    .height(1.dp)
                    .background(
                        (if (minute % 60 == 0) colors.gridStrong else colors.gridSoft)
                            .copy(alpha = 0.55f)
                    ),
            )
        }

        val nowMinute = rememberNowMinute(day)
        if (lane == Lane.Actual && onLogGap != null && heldBlockId == null) {
            untrackedGaps(day, nowMinute).forEach { gap ->
                UntrackedGapRegion(gap, day.visibleStart, slotHeight, onLogGap, compactGaps)
            }
        }
        day.lane(lane).forEach { block ->
            val running = isLiveActualBlock(block, day)
            val end = if (running) displayedBlockEndMinute(block, day, nowMinute) else block.endMinute
            val clockLabel = remember(day, block) {
                if (block.lane == Lane.Planned) plannedLabel(day, block, block.startMinute, block.endMinute)
                else day.actualBlocks.firstOrNull { it.actualBlock.id == block.actualBlockId }?.actualBlock?.let { record ->
                    record.endAt?.let { ExactInterval(record.startAt, it).label(java.time.ZoneId.of(day.timezone), day.date) }
                }
            }?.takeIf { it.explanation != null }
            BlockCard(
                date = day.date,
                showDetails = block.id !in labelsAbove,
                clockLabel = clockLabel,
                block = block,
                startMinute = block.startMinute,
                endMinute = end,
                visibleStart = day.visibleStart,
                slotHeight = slotHeight,
                selected = selectedBlockId == block.id,
                continuation = midnightContinuation(block, day),
                held = heldBlockId == block.id,
                durationMinutes = clockLabel?.minutes ?: blockDurationMinutes(block, day, block.startMinute, end),
                onTap = { onSelectBlock(block.id) },
                onDrag = onBlockDrag?.takeIf { !running && block.googleCalendar == null },
            )
        }

        if (lane == Lane.Planned && planningPreview != null) {
            PlanningPreviewCard(
                preview = planningPreview,
                visibleStart = day.visibleStart,
                slotHeight = slotHeight,
            )
        }

        if (lane == Lane.Planned) {
            planningDrafts.forEach { placement ->
                PlanningDraftCard(
                    placement = placement,
                    visibleStart = day.visibleStart,
                    visibleEnd = day.visibleEnd,
                    slotHeight = slotHeight,
                    dragging = placement.taskId == draggingPlanningTaskId,
                    gesturesEnabled = planningDraftGesturesEnabled,
                    resizeBounds = blockResizeBounds(day, placement.startMinute, placement.endMinute,
                        drafts = planningDrafts, movingTaskId = placement.taskId),
                    onAccessibleMove = { delta ->
                        val duration = placement.endMinute - placement.startMinute
                        val start = nearestPlanningDragStart(day, planningDrafts, placement.taskId,
                            placement.startMinute + delta, duration)
                        if (start == null) onPlacementError(NO_NEARBY_BLOCK_SPACE)
                        else onPlanningDraftResize(placement.taskId, start, start + duration)
                    },
                    onDragStart = { pointer, grabOffset ->
                        onPlanningDraftDragStart(placement, pointer, grabOffset)
                    },
                    onDrag = onPlanningDraftDrag,
                    onDragEnd = { pointer -> onPlanningDraftDragEnd(placement, pointer) },
                    onDragCancel = onPlanningDraftDragCancel,
                    onResize = { start, end -> onPlanningDraftResize(placement.taskId, start, end) },
                    onReturn = { onReturnPlanningDraft(placement.taskId) },
                )
            }
        }

        if (draft != null && draft.lane == lane) {
            val top = slotHeight * ((draft.startMinute - day.visibleStart).toFloat() / SLOT_MINUTES)
            val height = slotHeight * ((draft.endMinute - draft.startMinute).toFloat() / SLOT_MINUTES)
            Box(
                modifier = Modifier
                    .offset(y = top)
                    .padding(horizontal = 3.dp)
                    .fillMaxWidth()
                    .height(height)
                    .border(1.5.dp, colors.outline, TimeboxShapes.block)
                    .background(Color(0x14808080), TimeboxShapes.block),
            )
        }
        if (lane == Lane.Planned && placementSelected) {
            Box(Modifier.matchParentSize().testTag("planned-placement-target")
                .pointerInput(day.visibleStart, day.visibleEnd, onTapSlot) {
                    detectTapGestures { offset ->
                        val minute = initialBlockStart(
                            day.visibleStart + offset.y / slotPx * SLOT_MINUTES,
                            day.visibleStart, day.visibleEnd,
                        )
                        onTapSlot(Lane.Planned, minute)
                    }
                })
        }
    }
}

@Composable
private fun PlanningPreviewCard(
    preview: PlanningDropPreview,
    visibleStart: Int,
    slotHeight: Dp,
) {
    val colors = TimeboxTheme.colors
    val top = slotHeight * ((preview.startMinute - visibleStart).toFloat() / SLOT_MINUTES)
    val height = slotHeight * ((preview.endMinute - preview.startMinute).toFloat() / SLOT_MINUTES)
    val border = when (preview.state) {
        PlanningPreviewState.Invalid -> colors.error
        PlanningPreviewState.Valid, PlanningPreviewState.Pending -> colors.planned
    }
    Box(
        modifier = Modifier
            .offset(y = top)
            .padding(horizontal = 3.dp)
            .fillMaxWidth()
            .height(height)
            .border(1.dp, border.copy(alpha = 0.65f), TimeboxShapes.block)
            .testTag("planning-drop-outline"),
    )
}

@Composable
private fun PlanningDraftCard(
    placement: PlanningDraftPlacement,
    visibleStart: Int,
    visibleEnd: Int,
    slotHeight: Dp,
    dragging: Boolean,
    gesturesEnabled: Boolean,
    resizeBounds: Pair<Int, Int>,
    onAccessibleMove: (Int) -> Unit,
    onDragStart: (Offset, Float) -> Unit,
    onDrag: (Offset) -> Unit,
    onDragEnd: (Offset) -> Unit,
    onDragCancel: () -> Unit,
    onResize: (Int, Int) -> Unit,
    onReturn: () -> Unit,
) {
    val colors = TimeboxTheme.colors
    val haptics = LocalHapticFeedback.current
    var cardRoot by remember(placement.taskId) { mutableStateOf(Offset.Zero) }
    val currentResizeBounds by rememberUpdatedState(resizeBounds)
    var resizePreview by remember(placement.taskId) { mutableStateOf<Pair<Int, Int>?>(null) }
    val startMinute = resizePreview?.first ?: placement.startMinute
    val endMinute = resizePreview?.second ?: placement.endMinute
    val top = slotHeight * ((startMinute - visibleStart).toFloat() / SLOT_MINUTES)
    val slotsTall = (endMinute - startMinute).toFloat() / SLOT_MINUTES
    val height = max(slotHeight.value * slotsTall, 1f).dp
    val grooves = height >= TimeboxDimens.resizeHandleMinHeight || resizePreview != null
    val innerHeight = height - if (grooves) TimeboxDimens.grooveHeight * 2 else 0.dp
    val animatedTop by animateDpAsState(
        targetValue = top,
        animationSpec = spring(dampingRatio = 0.86f, stiffness = 520f),
        label = "planning draft position",
    )
    val animatedHeight by animateDpAsState(
        targetValue = height,
        animationSpec = spring(dampingRatio = 0.86f, stiffness = 520f),
        label = "planning draft height",
    )

    Box(
        modifier = Modifier
            .offset(y = if (resizePreview != null) top else animatedTop)
            .padding(horizontal = 3.dp)
            .fillMaxWidth()
            .height(if (resizePreview != null) height else animatedHeight)
            .onGloballyPositioned { cardRoot = it.positionInRoot() }
            .then(
                if (dragging) Modifier.graphicsLayer {
                    alpha = 0f
                    scaleX = 0.98f
                    scaleY = 0.98f
                } else Modifier
            )
            .clipInPlace(TimeboxShapes.block)
            .background(colors.planned.copy(alpha = if (colors.isDark) 0.30f else 0.13f))
            .border(1.dp, colors.plannedBorder, TimeboxShapes.block)
            .semantics {
                contentDescription = "Planning draft ${placement.taskTitle}"
                customActions = if (gesturesEnabled) listOf(
                    CustomAccessibilityAction("Move 5 minutes earlier") {
                        onAccessibleMove(-BLOCK_INTERACTION_STEP_MINUTES)
                        true
                    },
                    CustomAccessibilityAction("Move 5 minutes later") {
                        onAccessibleMove(BLOCK_INTERACTION_STEP_MINUTES)
                        true
                    },
                    CustomAccessibilityAction("Return to Tasks to Plan") {
                        onReturn()
                        true
                    },
                ) else emptyList()
            }
            .pointerInput(
                placement.taskId,
                placement.startMinute,
                placement.endMinute,
                visibleStart,
                visibleEnd,
                gesturesEnabled,
                slotHeight,
            ) {
                if (!gesturesEnabled) return@pointerInput
                val slotPx = slotHeight.toPx()
                var mode = DragMode.Move
                var total = Offset.Zero
                var pointerRoot = Offset.Zero
                detectLongPressArmedDragGestures(
                    onLongPress = {
                        haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                    },
                    armImmediately = { down ->
                        grooves && dragModeForPress(down.y) != DragMode.Move
                    },
                    onDragStart = { down ->
                        mode = if (grooves) dragModeForPress(down.y) else DragMode.Move
                        total = Offset.Zero
                        pointerRoot = cardRoot + down
                        if (mode == DragMode.Move) onDragStart(pointerRoot, down.y)
                    },
                    onDrag = { _, moved ->
                        total += moved
                        pointerRoot += moved
                        if (mode == DragMode.Move) {
                            onDrag(pointerRoot)
                        } else {
                            val rawDeltaMinutes = total.y / slotPx * SLOT_MINUTES
                            val minuteDelta = snapToBlockInteractionStep(rawDeltaMinutes)
                            resizePreview = when (mode) {
                                DragMode.ResizeStart -> Pair(
                                    (placement.startMinute + minuteDelta)
                                        .coerceIn(
                                            currentResizeBounds.first,
                                            placement.endMinute - MIN_PLANNED_BLOCK_MINUTES,
                                        ),
                                    placement.endMinute,
                                )
                                DragMode.ResizeEnd -> Pair(
                                    placement.startMinute,
                                    (placement.endMinute + minuteDelta)
                                        .coerceIn(
                                            placement.startMinute + MIN_PLANNED_BLOCK_MINUTES,
                                            currentResizeBounds.second,
                                        ),
                                )
                                DragMode.Move -> null
                            }
                        }
                    },
                    onDragEnd = {
                        if (mode == DragMode.Move) {
                            onDragEnd(pointerRoot)
                        } else {
                            resizePreview?.let { onResize(it.first, it.second) }
                            resizePreview = null
                        }
                    },
                    onDragCancel = {
                        if (mode == DragMode.Move) onDragCancel()
                        resizePreview = null
                    },
                )
            },
    ) {
        Column(Modifier.fillMaxSize()) {
            if (grooves) Groove()
            Column(
                modifier = Modifier.weight(1f).fillMaxWidth().padding(horizontal = 8.dp),
                verticalArrangement = Arrangement.Center,
            ) {
                if (innerHeight >= 22.dp) Text(
                    placement.taskTitle,
                    style = TimeboxTheme.type.blockTitleSelected,
                    color = colors.on,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
                if (innerHeight >= 30.dp) {
                    TimeRangeWithDuration(
                        range = "${hhmm(startMinute)} – ${hhmm(endMinute)}",
                        duration = durationShort(endMinute - startMinute),
                        style = TimeboxTheme.type.monoSmall,
                        color = colors.planned,
                    )
                }
            }
            if (grooves) Groove()
        }
    }
}

@Composable
private fun BlockCard(
    date: java.time.LocalDate,
    block: TimeBlock,
    startMinute: Int,
    endMinute: Int,
    visibleStart: Int,
    slotHeight: Dp,
    selected: Boolean,
    continuation: MidnightContinuation?,
    showDetails: Boolean,
    clockLabel: DayClockLabel?,
    held: Boolean,
    durationMinutes: Int,
    onTap: () -> Unit,
    onDrag: ((BlockDragEvent) -> Unit)?,
) {
    val colors = TimeboxTheme.colors
    val haptics = LocalHapticFeedback.current
    val preciseStart = block.startPosition?.toFloat() ?: startMinute.toFloat()
    val preciseEnd = block.endPosition?.toFloat() ?: endMinute.toFloat()
    val top = slotHeight * ((preciseStart - visibleStart) / SLOT_MINUTES)
    val slotsTall = (preciseEnd - preciseStart) / SLOT_MINUTES
    val height = max(slotHeight.value * slotsTall, 1f).dp
    val editable = onDrag != null
    // Only a real edge resizes. A card's midnight edge continues the block on the next or previous date.
    val grooves = editable && height >= TimeboxDimens.resizeHandleMinHeight
    val startEdge = grooves && continuation?.fromPrevious != true
    val endEdge = grooves && continuation?.intoNext != true
    val cardTopInRoot = remember(block.id) { mutableFloatStateOf(0f) }
    val currentDrag by rememberUpdatedState(onDrag)
    val currentTap by rememberUpdatedState(onTap)
    val shape = continuation?.let { blockShape(it) } ?: TimeboxShapes.block

    Box(
        modifier = Modifier
            .offset(y = top)
            .padding(horizontal = 3.dp)
            .fillMaxWidth()
            .height(height)
            .onGloballyPositioned { cardTopInRoot.floatValue = it.positionInRoot().y }
            .arrivalCard(date, block.lane, if (block.lane == Lane.Actual) block.actualBlockId else block.id)
            .answerDestination(date, block)
            .testTag("day-block-${block.id}")
            // The Day column draws a held block; its cards stay laid out so the gesture lives on.
            .graphicsLayer { alpha = if (held) 0f else 1f }
            .blockEmphasis(block.id, spaceAbove = top, planned = block.lane == Lane.Planned)
            .clipInPlace(shape)
            .background(blockFill(colors, block.lane, raised = selected, sliver = height < 22.dp))
            .semantics {
                contentDescription = "${block.primaryIdentity()}, ${clockLabel?.range ?: continuation?.range ?: "${hhmm(startMinute)} to ${hhmm(endMinute)}"}, ${durationShort(durationMinutes)}" + clockLabel?.explanation?.let { ", $it" }.orEmpty()
                customActions = onDrag?.let { drag ->
                    listOf(
                        CustomAccessibilityAction("Move 5 minutes earlier") {
                            drag(BlockDragEvent.Nudge(block.id, -BLOCK_INTERACTION_STEP_MINUTES))
                            true
                        },
                        CustomAccessibilityAction("Move 5 minutes later") {
                            drag(BlockDragEvent.Nudge(block.id, BLOCK_INTERACTION_STEP_MINUTES))
                            true
                        },
                    )
                } ?: emptyList()
            }
            // Tap, move and both resizes start with a press on the same card, so one
            // handler owns all of them. Edge presses resize immediately; a body press
            // still arms movement with a long press. Movement before body arming remains
            // available to the surrounding timeline scroll and day pager.
            .pointerInput(block.id, block.startMinute, block.endMinute, editable, startEdge, endEdge, slotHeight) {
                var dragging = false
                fun report(event: BlockDragEvent) = currentDrag?.invoke(event)
                try {
                    detectLongPressArmedDragGestures(
                        onLongPress = {
                            haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                        },
                        onTap = { currentTap() },
                        gestureEnabled = { editable },
                        armImmediately = { down -> dragModeForPress(down.y, startEdge, endEdge) != DragMode.Move },
                        onDragStart = { down ->
                            dragging = true
                            report(BlockDragEvent.Start(block.id, dragModeForPress(down.y, startEdge, endEdge), cardTopInRoot.floatValue + down.y))
                        },
                        onDrag = { change, _ -> report(BlockDragEvent.Move(cardTopInRoot.floatValue + change.position.y)) },
                        onDragEnd = {
                            dragging = false
                            report(BlockDragEvent.End)
                        },
                        onDragCancel = {
                            dragging = false
                            report(BlockDragEvent.Cancel)
                        },
                    )
                } finally {
                    // A recomposition can restart this handler mid-drag; the column must not keep holding the block.
                    if (dragging) report(BlockDragEvent.Cancel)
                }
            },
    ) {
        BlockFace(
            block = block,
            height = height,
            startGroove = startEdge,
            endGroove = endEdge,
            selected = selected,
            durationMinutes = durationMinutes,
            secondary = clockLabel?.range ?: continuation?.range ?: block.secondaryIdentity(),
            clockChange = clockLabel?.change,
            showDetails = showDetails,
        )
    }
}

/** A block's paint inside its card: the lane edge, grooves on real edges, then its title, duration, one secondary line and its note. */
@Composable
internal fun BlockFace(
    block: TimeBlock,
    height: Dp,
    startGroove: Boolean,
    endGroove: Boolean,
    selected: Boolean,
    durationMinutes: Int?,
    clockChange: String?,
    secondary: String?,
    showDetails: Boolean = true,
) {
    val colors = TimeboxTheme.colors
    val innerHeight = height - TimeboxDimens.grooveHeight * ((if (startGroove) 1 else 0) + (if (endGroove) 1 else 0))
    val laneColor = if (block.lane == Lane.Planned) colors.planned else colors.actual
    // The lane-colored edge says which lane a block belongs to at any size and in either theme.
    Box(Modifier.width(3.dp).fillMaxHeight().background(laneColor))
    Column(modifier = Modifier.fillMaxSize()) {
        if (startGroove) Groove()
        Column(
            modifier = Modifier
                .weight(1f)
                .fillMaxWidth()
                .padding(start = 9.dp, end = 6.dp, top = if (startGroove) 0.dp else 3.dp),
            verticalArrangement = if (innerHeight < 30.dp) Arrangement.Center else Arrangement.Top,
        ) details@{
            if (!showDetails) return@details
            if (innerHeight >= 22.dp) Row(verticalAlignment = Alignment.Top) {
                Text(
                    text = buildString {
                        append(block.primaryIdentity())
                        block.task?.let { append(if (it.status == com.timebox.android.data.TaskStatus.Completed) " · Task ✓" else " · Task ○") }
                    },
                    style = if (selected) TimeboxTheme.type.blockTitleSelected else TimeboxTheme.type.blockTitle,
                    color = colors.on,
                    maxLines = blockTitleLines(innerHeight.value),
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f).padding(end = 6.dp),
                )
                if (durationMinutes != null) Text(
                    durationShort(durationMinutes),
                    style = TimeboxTheme.type.bodySmall.copy(fontSize = 11.sp, lineHeight = 15.sp),
                    color = laneColor,
                    maxLines = 1,
                    modifier = Modifier.clearAndSetSemantics {},
                )
            }
            if (clockChange != null && innerHeight >= 36.dp) {
                Text(clockChange, style = TimeboxTheme.type.bodySmall.copy(fontSize = 11.sp, lineHeight = 15.sp), color = laneColor)
            }
            if (secondary != null && innerHeight >= (if (clockChange == null) 36.dp else 52.dp)) {
                Text(
                    text = secondary,
                    style = TimeboxTheme.type.bodySmall.copy(fontSize = 11.sp, lineHeight = 15.sp),
                    color = colors.onVariant,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
            val note = block.note
            if (!note.isNullOrBlank() && innerHeight >= 52.dp) {
                Text(
                    text = "“$note”",
                    style = TimeboxTheme.type.bodySmall.copy(fontSize = 11.sp, lineHeight = 15.sp),
                    color = colors.onVariant,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }
        if (endGroove) Groove()
    }
}

/** A card that meets midnight is square where it meets it, so the two dates' cards read as one block. */
private fun blockShape(continuation: MidnightContinuation): androidx.compose.ui.graphics.Shape = with(TimeboxShapes.block) {
    val flat = androidx.compose.foundation.shape.CornerSize(0)
    copy(
        topStart = if (continuation.fromPrevious) flat else topStart,
        topEnd = if (continuation.fromPrevious) flat else topEnd,
        bottomEnd = if (continuation.intoNext) flat else bottomEnd,
        bottomStart = if (continuation.intoNext) flat else bottomStart,
    )
}

/** A block's fill: its lane's tint, stronger while selected or dragged, and solid when too short for text. */
internal fun blockFill(colors: com.timebox.android.ui.theme.TimeboxColors, lane: Lane, raised: Boolean, sliver: Boolean): androidx.compose.ui.graphics.Color = when {
    sliver -> (if (lane == Lane.Planned) colors.planned else colors.actual).copy(alpha = 0.65f)
    lane == Lane.Planned -> if (raised) colors.plannedBlockRaised else colors.plannedBlock
    else -> if (raised) colors.actualBlockRaised else colors.actualBlock
}

/** How many lines a block title may wrap to before the block runs out of height. */
internal fun blockTitleLines(innerHeightDp: Float): Int = when {
    innerHeightDp >= 66f -> 3
    innerHeightDp >= 44f -> 2
    else -> 1
}

/**
 * The ruled resize grip at the top and bottom of every block. Purely paint: the
 * gesture that goes with it lives in the card's single pointer handler.
 */
@Composable
private fun Groove() {
    val colors = TimeboxTheme.colors
    Box(
        modifier = Modifier
            .fillMaxWidth()
            .height(TimeboxDimens.grooveHeight)
            .background(colors.groove),
        contentAlignment = Alignment.Center,
    ) {
        Column(verticalArrangement = Arrangement.spacedBy(1.5.dp)) {
            repeat(2) {
                Box(
                    Modifier
                        .width(30.dp)
                        .height(1.dp)
                        .background(colors.rule),
                )
            }
        }
    }
}
