package com.timebox.android.ui.day


import com.timebox.android.ui.components.LocalNavigationDockInset
import androidx.activity.compose.BackHandler
import androidx.compose.animation.core.animate
import androidx.compose.animation.core.tween
import androidx.compose.animation.core.LinearOutSlowInEasing
import androidx.compose.foundation.ScrollState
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
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.outlined.Tune
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.boundsInRoot
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.dp
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import com.timebox.android.data.Day
import com.timebox.android.data.Lane
import com.timebox.android.data.TaskType
import com.timebox.android.ui.components.ErrorState
import com.timebox.android.ui.components.EmptyStateCard
import com.timebox.android.ui.components.Kicker
import com.timebox.android.ui.components.LoadingState
import com.timebox.android.ui.planning.PlanningDraftPlacement
import com.timebox.android.ui.planning.PlanningEditResult
import com.timebox.android.ui.theme.TimeboxDimens
import com.timebox.android.ui.theme.TimeboxTheme
import kotlinx.coroutines.launch
import com.timebox.android.ui.components.TransientFeedback
import kotlinx.coroutines.delay
import java.time.LocalDate
import kotlin.math.roundToInt

@Composable
fun DayScreen(
    state: DayUiState,
    onDateSettled: (LocalDate) -> Unit,
    onRetry: (LocalDate) -> Unit,
    onTapSlot: (Lane, Int) -> Unit,
    onSelectBlock: (Int) -> Unit,
    onCommitMove: (Int, Int, Int) -> Unit,
    onDismissSheet: () -> Unit,
    onChooseType: (TaskType) -> Unit,
    onTypeQueryChange: (String) -> Unit,
    onCreateType: (String) -> Unit,
    onNameChange: (String) -> Unit = {},
    onNoteChange: (String) -> Unit,
    onCreateDraft: () -> Unit = {},
    onPlannedTimesInput: (Int, Int) -> Unit = { _, _ -> },
    onSavePlanned: () -> Unit = {},
    onOpenGoogleSettings: () -> Unit = {},
    onGoogleMoveChanged: (String?) -> Unit = {},
    onDeleteSelected: () -> Unit,
    onConfirmSelectedTaskCompletion: () -> Unit,
    onReopenSelectedTask: () -> Unit,
    onOpenLinkedTask: (Int) -> Unit,
    onSetPlanningMode: (Boolean) -> Unit,
    onCommitPlanningMode: () -> Unit = {},
    onCancelPlanningMode: () -> Unit = {},
    onPlanTask: (Int, Int) -> Unit,
    onDropPlanningTask: ((PlanningDraftPlacement) -> PlanningEditResult)? = null,
    onUpdatePlanningDraft: (Int, Int, Int) -> Unit = { _, _, _ -> },
    onReturnPlanningDraft: (Int) -> Unit = {},
    onArmAccessibleTask: (Int?) -> Unit,
    onRetryReadyTasks: () -> Unit,
    onNavigateToday: (LocalDate) -> Unit = {},
    onEnterFocus: () -> Unit = {},
    onRecordPlanned: () -> Unit = {},
    onCancelRecording: () -> Unit = {},
    onUndoRecording: () -> Unit = {},
    onLogGap: (Int, Int) -> Unit = { _, _ -> },
) {
    val accountReview = com.timebox.android.BuildConfig.MULTI_USER
    val preferences = com.timebox.android.ui.rememberPlannerPreferences()
    val visibility by preferences.dayViewPreferences.collectAsState(initial = com.timebox.android.data.DayViewPreferences())
    val preferenceScope = rememberCoroutineScope()
    fun setVisible(section: com.timebox.android.data.DayViewSection, value: Boolean) {
        preferenceScope.launch { preferences.setDaySectionVisible(section, value) }
    }
    val calendarVisible = visibility.calendar
    val trackingVisible = visibility.tracking
    var viewOpen by remember { mutableStateOf(false) }
    val activityRepository = com.timebox.android.ui.plannerActivityRepository()
    val activityState by activityRepository.state.collectAsState()
    val trackingAttention = when {
        activityState.pending -> "Change not confirmed"
        !activityState.refreshing && activityState.error != null -> "Activity needs attention"
        !activityState.refreshing && activityState.offline -> "Offline"
        !accountReview && activityState.snapshot?.checkIn?.question != null -> "Check-in waiting"
        activityState.rejectedRecovery != null || activityState.legacyRecovery != null -> "Recovery available"
        else -> null
    }
    val handoff = checkNotNull(com.timebox.android.ui.plannerTrackingHandoff())
    val landing by handoff.landing.collectAsState()
    val landingRecord = landing?.let { l -> activityState.snapshot?.let(l.record::find) }
    val emphasis = landingRecord?.let { BlockEmphasis(it.id, landing!!.label) }
    // A running block is found at the Now Line; a finished one is scrolled to.
    val landingTarget = landingRecord?.takeIf { it.endAt != null }?.let { record ->
        val zone = java.time.ZoneId.of(activityState.snapshot!!.reportingTimezone)
        val start = com.timebox.android.data.parseActivityInstant(record.startAt).atZone(zone)
        LandingTarget(landing!!.id, start.toLocalDate(), start.hour * 60 + start.minute)
    }
    val arrival = LocalArrivalLayout.current
    androidx.compose.runtime.LaunchedEffect(state.scrollToNowRequest) {
        if (state.scrollToNowRequest > 0 && arrival?.landing?.date == state.today) arrival?.landing = null
    }
    val arrivalLanding = arrival?.landing?.takeIf { it.date == state.date }
    androidx.compose.runtime.LaunchedEffect(state.date) {
        if (arrival?.landing?.date != state.date) arrival?.landing = null
    }
    val zoom = rememberSaveable(saver = TimelineZoom.Saver) { TimelineZoom() }
    if (viewOpen) DayViewOptionsDialog(
        calendar = calendarVisible, tracking = trackingVisible, untrackedGaps = visibility.untrackedGaps,
        zoomScale = zoom.scale, onResetZoom = { zoom.reset() },
        onCalendar = { setVisible(com.timebox.android.data.DayViewSection.Calendar, it) }, onTracking = { setVisible(com.timebox.android.data.DayViewSection.Tracking, it) },
        onUntrackedGaps = { setVisible(com.timebox.android.data.DayViewSection.UntrackedGaps, it) },
        onDismiss = { viewOpen = false },
    )
    var displayedDate by remember(state.date) { mutableStateOf(state.date) }

    BackHandler(enabled = state.isPlanningMode) {
        if (!state.saving && !state.planning.saving) onCancelPlanningMode()
    }

    CompositionLocalProvider(LocalTimelineZoom provides zoom, LocalBlockEmphasis provides emphasis) {
        Column(Modifier.fillMaxSize().pointerInput(landing?.id) {
            val id = landing?.id ?: return@pointerInput
            // The first touch anywhere in Day ends the landing mark; the touch still reaches Day.
            awaitPointerEventScope {
                while (true) {
                    val event = awaitPointerEvent(androidx.compose.ui.input.pointer.PointerEventPass.Initial)
                    if (event.changes.any { it.pressed }) { handoff.clearLanding(id); break }
                }
            }
        }) {
            DayCalendarHeader(
                showCalendar = calendarVisible,
                viewAction = {
                    com.timebox.android.ui.LocalDayPlanningAssistant.current?.invoke()
                    androidx.compose.material3.IconButton(onClick = { viewOpen = true }) {
                        androidx.compose.material3.Icon(androidx.compose.material.icons.Icons.Outlined.Tune, contentDescription = "Display settings", tint = TimeboxTheme.colors.onVariant)
                    }
                },
                hiddenTrackingAction = {
                    if (!trackingVisible) androidx.compose.material3.TextButton(border = androidx.compose.foundation.BorderStroke(1.dp, TimeboxTheme.colors.actualBorder), modifier = Modifier.semantics { stateDescription = trackingAttention ?: if (activityState.snapshot?.current != null) "Recording" else "Tracking stopped" }, onClick = { setVisible(com.timebox.android.data.DayViewSection.Tracking, true) }) {
                        androidx.compose.material3.Text((if (activityState.snapshot?.current != null) "● Tracking" else "Tracking") + (if (trackingAttention != null) " !" else ""), color = TimeboxTheme.colors.actual)
                    }
                },
                selectedDate = displayedDate,
                today = state.today,
                isPlanningMode = state.isPlanningMode,
                planningActionEnabled = state.planningActionEnabled,
                onSetPlanningMode = { enabled ->
                    if (enabled) onSetPlanningMode(true) else onCommitPlanningMode()
                },
                onSelectDate = onDateSettled,
                onNavigateToday = onNavigateToday,
            )

            com.timebox.android.ui.calendar.GoogleCalendarPanel(date = state.date.toString(), onChanged = { onRetry(state.date) })
            if (trackingVisible) Spacer(Modifier.height(8.dp))
            ActivityTracking(controlsVisible = trackingVisible, taskTypes = state.taskTypes, onChanged = { onRetry(state.date) }, onEnterFocus = onEnterFocus, planning = state.focusPlanningBlocked)
            // The same rule as under the week strip separates tracking from the lanes.
            if (trackingVisible) {
                Spacer(Modifier.height(8.dp))
                com.timebox.android.ui.components.Hairline()
            }
            Box(Modifier.weight(1f)) {
                if (state.isPlanningMode) {
                    PlanningDayPage(
                        state = state,
                        onRetry = onRetry,
                        onSelectBlock = onSelectBlock,
                        onCommitMove = onCommitMove,
                        onPlanTask = onPlanTask,
                        onDropPlanningTask = onDropPlanningTask,
                        onUpdatePlanningDraft = onUpdatePlanningDraft,
                        onReturnPlanningDraft = onReturnPlanningDraft,
                        onArmAccessibleTask = onArmAccessibleTask,
                        onRetryReadyTasks = onRetryReadyTasks,
                    )
                } else {
                    InteractiveDayPager(
                        state = state,
                        onDateSettled = onDateSettled,
                        onDisplayedDateChange = { displayedDate = it },
                        onRetry = onRetry,
                        onTapSlot = onTapSlot,
                        onSelectBlock = onSelectBlock,
                        onCommitMove = onCommitMove,
                        onLogGap = if (visibility.untrackedGaps) onLogGap else null,
                        landingTarget = arrivalLanding ?: landingTarget,
                    )
                }
            }

        }

    }

    if (state.sheetOpen) {
        BlockSheet(
            state = state,
            onDismiss = onDismissSheet,
            onChooseType = onChooseType,
            onTypeQueryChange = onTypeQueryChange,
            onCreateType = onCreateType,
            onNameChange = onNameChange,
            onNoteChange = onNoteChange,
            onCreateDraft = onCreateDraft,
            onDelete = onDeleteSelected,
            onConfirmTaskCompletion = onConfirmSelectedTaskCompletion,
            onReopenTask = onReopenSelectedTask,
            onOpenLinkedTask = onOpenLinkedTask,
            allowComplete = !state.isPlanningMode,
            onChangeTimes = { _, start, end -> onPlannedTimesInput(start, end) },
            onSave = onSavePlanned,
            onOpenGoogleSettings = onOpenGoogleSettings,
            onGoogleMoveChanged = onGoogleMoveChanged,
            onRecordPlanned = onRecordPlanned,
            onOpenActual = onSelectBlock,
            onUndoRecording = onUndoRecording,
        )
    }
    state.recordingPreview?.let { (planId, preview) ->
        RecordingPreview(preview, state.day?.timezone ?: "UTC", state.saving, onRecordPlanned, onCancelRecording, state.recordingError, state.day?.blocks?.find { it.id == planId && it.lane == Lane.Planned })
    }
}

@Composable
private fun PlanningDayPage(
    state: DayUiState,
    onRetry: (LocalDate) -> Unit,
    onSelectBlock: (Int) -> Unit,
    onCommitMove: (Int, Int, Int) -> Unit,
    onPlanTask: (Int, Int) -> Unit,
    onDropPlanningTask: ((PlanningDraftPlacement) -> PlanningEditResult)?,
    onUpdatePlanningDraft: (Int, Int, Int) -> Unit,
    onReturnPlanningDraft: (Int) -> Unit,
    onArmAccessibleTask: (Int?) -> Unit,
    onRetryReadyTasks: () -> Unit,
) {
    val page = state.currentPage
    val showTaskRail = state.hasPlanningRailContent(state.date)
    Column(Modifier.fillMaxSize()) {
        PlanningModeHeaders(showTaskRail, Modifier.padding(bottom = 8.dp))
        if (!showTaskRail) {
            EmptyStateCard(
                title = "Your planning queue is clear",
                description = "Add a task in Battle Plan or unblock an existing task.",
                modifier = Modifier.padding(horizontal = TimeboxDimens.screenPadding, vertical = 4.dp),
            )
        }
        val day = page.day
        when {
            page.loading && day == null -> LoadingState(Modifier.weight(1f))
            page.error != null && day == null -> ErrorState(
                message = page.error,
                onRetry = { onRetry(state.date) },
                modifier = Modifier.weight(1f),
            )
            day != null -> PlanningWorkspace(
                state = state,
                day = day,
                onSelectBlock = onSelectBlock,
                onCommitMove = onCommitMove,
                onPlanTask = onPlanTask,
                onDropPlanningTask = onDropPlanningTask,
                onUpdatePlanningDraft = onUpdatePlanningDraft,
                onReturnPlanningDraft = onReturnPlanningDraft,
                onArmAccessibleTask = onArmAccessibleTask,
                onRetryReadyTasks = onRetryReadyTasks,
                modifier = Modifier.weight(1f),
            )
        }
    }
}

/** A lane header with its total, e.g. "Planned 8h 15m"; the total is left off when it is zero. */
internal fun laneHeader(label: String, minutes: Int): String =
    if (minutes > 0) "$label ${com.timebox.android.ui.durationShort(minutes)}" else label

/** How far sideways a drag must travel before it counts as changing the day. */
private val DAY_SWIPE_THRESHOLD = 55.dp
private val SAVED_BLOCK_DRAG_EDGE_ZONE = 48.dp
private const val SAVED_BLOCK_DRAG_SCROLL_STEP_PX = 18f
private const val SAVED_BLOCK_DRAG_SCROLL_FRAME_MILLIS = 16L

/**
 * A clipped three-page track. The track follows the finger directly, then settles to
 * the adjacent page or returns home. A committed target is exposed immediately for
 * the header; durable navigation still waits for the animation to finish.
 */
@Composable
private fun InteractiveDayPager(
    state: DayUiState,
    onDateSettled: (LocalDate) -> Unit,
    onDisplayedDateChange: (LocalDate) -> Unit,
    onRetry: (LocalDate) -> Unit,
    onTapSlot: (Lane, Int) -> Unit,
    onSelectBlock: (Int) -> Unit,
    onCommitMove: (Int, Int, Int) -> Unit,
    onLogGap: ((Int, Int) -> Unit)?,
    landingTarget: LandingTarget? = null,
) {
    var dragOffsetPx by remember { mutableFloatStateOf(0f) }
    var settling by remember { mutableStateOf(false) }
    val isSettling = rememberUpdatedState(settling)
    val settleDate = rememberUpdatedState(onDateSettled)
    val scope = rememberCoroutineScope()
    // Only the visible page owns this state. Offscreen pages mirror its position
    // using independent states, so their measurements cannot clamp the visible page.
    val timelineScroll = rememberScrollState()
    val density = LocalDensity.current

    BoxWithConstraints(Modifier.fillMaxSize().clipToBounds().testTag("day-pager")) {
        val pageWidthPx = constraints.maxWidth.toFloat()
        val thresholdPx = with(density) { DAY_SWIPE_THRESHOLD.toPx() }

        fun settle(dayDelta: Long?) {
            if (settling || pageWidthPx <= 0f) return
            val baseDate = state.date
            val targetDate = dayDelta?.let(baseDate::plusDays) ?: baseDate
            settling = true
            onDisplayedDateChange(targetDate)
            scope.launch {
                val target = dayDelta?.let { -it * pageWidthPx } ?: 0f
                // The finger already covered most of a long swipe. Only
                // animate the remaining fraction of a page after release.
                val remaining = kotlin.math.abs(target - dragOffsetPx) / pageWidthPx
                animate(
                    initialValue = dragOffsetPx,
                    targetValue = target,
                    animationSpec = tween((65 * remaining).toInt().coerceIn(16, 65), easing = LinearOutSlowInEasing),
                ) { value, _ ->
                    dragOffsetPx = value
                }
                if (dayDelta != null) settleDate.value(targetDate)
                dragOffsetPx = 0f
                settling = false
            }
        }

        Box(
            modifier = Modifier
                .fillMaxSize()
                // This remains outside the vertical scroll and block handlers. Compose's
                // gesture arbitration therefore preserves their existing priority.
                .pointerInput(state.date, pageWidthPx) {
                    detectHorizontalDragGestures(
                        onDragStart = {
                            if (!isSettling.value) dragOffsetPx = 0f
                        },
                        onDragCancel = { settle(null) },
                        onDragEnd = {
                            settle(committedDayDelta(dragOffsetPx, thresholdPx))
                        },
                        onHorizontalDrag = { change, amount ->
                            if (!isSettling.value) {
                                change.consume()
                                dragOffsetPx = (dragOffsetPx + amount)
                                    .coerceIn(-pageWidthPx, pageWidthPx)
                            }
                        },
                    )
                },
        ) {
            (-1..1).forEach { pagePosition ->
                val date: LocalDate = state.date.plusDays(pagePosition.toLong())
                val interactive = pagePosition == 0 && !settling
                key(date) {
                    val previewScroll = rememberScrollState(timelineScroll.value)
                    androidx.compose.runtime.LaunchedEffect(pagePosition, timelineScroll.value, previewScroll.maxValue) {
                        if (pagePosition != 0) previewScroll.scrollTo(timelineScroll.value)
                    }
                    Box(
                        modifier = Modifier
                            .fillMaxSize()
                            .offset {
                                IntOffset(
                                    x = (pagePosition * pageWidthPx + dragOffsetPx).roundToInt(),
                                    y = 0,
                                )
                            },
                    ) {
                        DayPage(
                            date = date,
                            page = state.page(date),
                            scrollState = if (pagePosition == 0) timelineScroll else previewScroll,
                            active = pagePosition == 0,
                            autoScrollToNow = pagePosition == 0 && !state.skipScrollToNow,
                            scrollToNowRequest = state.scrollToNowRequest,
                            landing = landingTarget?.takeIf { pagePosition == 0 && it.date == date },
                            selectedBlockId = if (interactive) state.selectedBlockId else null,
                            draft = if (interactive) state.draft else null,
                            onRetry = { onRetry(date) },
                            onTapSlot = if (interactive) onTapSlot else ({ _, _ -> }),
                            onSelectBlock = if (interactive) onSelectBlock else ({ }),
                            onCommitMove = if (interactive) onCommitMove else ({ _, _, _ -> }),
                            onLogGap = if (interactive) onLogGap else null,
                        )
                    }
                }
            }
        }
    }
}

/** The date change represented by a released drag, or null when it should snap back. */
internal fun committedDayDelta(dragPx: Float, thresholdPx: Float): Long? = when {
    dragPx < -thresholdPx -> 1L
    dragPx > thresholdPx -> -1L
    else -> null
}

@Composable
private fun DayPage(
    date: LocalDate,
    page: DayPageState,
    scrollState: ScrollState,
    active: Boolean,
    autoScrollToNow: Boolean,
    scrollToNowRequest: Int,
    landing: LandingTarget?,
    selectedBlockId: Int?,
    draft: Draft?,
    onRetry: () -> Unit,
    onTapSlot: (Lane, Int) -> Unit,
    onSelectBlock: (Int) -> Unit,
    onCommitMove: (Int, Int, Int) -> Unit,
    onLogGap: ((Int, Int) -> Unit)? = null,
) {
    val colors = TimeboxTheme.colors
    var viewportHeightPx by remember(date) { mutableIntStateOf(0) }
    var viewportBounds by remember(date) { mutableStateOf(Rect.Zero) }
    var savedBlockDragPointerY by remember(date) { mutableStateOf<Float?>(null) }
    var placementFailure by remember(date) { mutableStateOf<String?>(null) }
    androidx.compose.runtime.LaunchedEffect(placementFailure) {
        if (placementFailure != null) { delay(4_000); placementFailure = null }
    }
    Column(Modifier.fillMaxSize().then(
        if (active && page.day != null) Modifier.testTag("loaded-day-$date") else Modifier
    )) {
        val day = page.day
        // A Day that never loaded draws no lanes, so it cannot pass for an empty one.
        if (day != null) Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = TimeboxDimens.screenPadding)
                .padding(vertical = 16.dp)
                .testTag("day-lane-headers"),
            horizontalArrangement = Arrangement.spacedBy(TimeboxDimens.laneGap),
        ) {
            Spacer(Modifier.width(TimeboxDimens.gutterWidth))
            Kicker(laneHeader("Planned", day.lane(Lane.Planned).sumOf { it.endMinute - it.startMinute }), colors.planned, Modifier.weight(1f))
            Kicker(laneHeader("Actual", day.actualBlocks.sumOf { it.durationMinutes }), colors.actual, Modifier.weight(1f))
        }

        if (day != null && page.problem != null) StaleDayStatus(page.problem, onRetry)
        when {
            page.loading && day == null -> LoadingState(Modifier.weight(1f))
            day == null && (page.problem != null || page.error != null) -> DayCouldNotLoad(
                date = date,
                problem = page.problem ?: LoadProblem.Other,
                onRetry = onRetry,
                modifier = Modifier.weight(1f),
            )
            day != null -> Box(
                modifier = Modifier
                    .weight(1f)
                    .onSizeChanged { viewportHeightPx = it.height }
                    .onGloballyPositioned { viewportBounds = it.boundsInRoot() }
                    .timelinePinch(scrollState, active = active)
                    .verticalScroll(scrollState)
                    .padding(horizontal = TimeboxDimens.screenPadding)
                    .padding(bottom = LocalNavigationDockInset.current),
            ) {
                val elapsedDay = day.actualBlocks.any { it.dayLengthMinutes != 1440 }
                Column {
                if (elapsedDay) ReportingDayActuals(day, onSelectBlock)
                val layout = LocalArrivalLayout.current
                DayTimeline(
                    modifier = if (active && layout != null) Modifier.onGloballyPositioned(layout::measure) else Modifier,
                    day = if (elapsedDay) day.copy(blocks = day.blocks.filter { it.lane != com.timebox.android.data.Lane.Actual }) else day,
                    selectedBlockId = selectedBlockId,
                    draft = draft,
                    onTapSlot = onTapSlot,
                    onSelectBlock = onSelectBlock,
                    onCommitMove = onCommitMove,
                    onSavedPlannedBlockDragPointer = { savedBlockDragPointerY = it },
                    onPlacementError = { placementFailure = it },
                    onLogGap = onLogGap,
                )
                }
                SavedPlannedBlockDragEdgeScroll(
                    pointerY = savedBlockDragPointerY,
                    viewportBounds = viewportBounds,
                    scrollState = scrollState,
                )
                AutoScrollTimelineToNowOnce(
                    day = day,
                    enabled = autoScrollToNow,
                    scrollState = scrollState,
                    viewportHeightPx = viewportHeightPx,
                    scrollToNowRequest = scrollToNowRequest,
                    landing = landing,
                )
            }
        }
        placementFailure?.let { message ->
            TransientFeedback(message, Modifier.padding(8.dp), isError = true)
        }
    }
}

/** Keeps the ordinary Day timeline moving while a saved Planned Block is held at an edge. */
@Composable
private fun SavedPlannedBlockDragEdgeScroll(
    pointerY: Float?,
    viewportBounds: Rect,
    scrollState: ScrollState,
) {
    val edgeZonePx = with(LocalDensity.current) { SAVED_BLOCK_DRAG_EDGE_ZONE.toPx() }
    val latestPointerY by rememberUpdatedState(pointerY)
    androidx.compose.runtime.LaunchedEffect(pointerY != null, viewportBounds, scrollState.maxValue) {
        while (latestPointerY != null) {
            val pointer = latestPointerY ?: break
            val delta = when {
                pointer < viewportBounds.top + edgeZonePx -> -SAVED_BLOCK_DRAG_SCROLL_STEP_PX
                pointer > viewportBounds.bottom - edgeZonePx -> SAVED_BLOCK_DRAG_SCROLL_STEP_PX
                else -> 0f
            }
            if (delta != 0f) scrollState.scrollBy(delta)
            delay(SAVED_BLOCK_DRAG_SCROLL_FRAME_MILLIS)
        }
    }
}

/** A finished block Day was opened on, placed where the Now Line would be. */
internal data class LandingTarget(val key: String, val date: LocalDate, val minute: Int, val draft: Boolean = false)

/** Where a Day opens, and whether that minute sits one-third down the viewport or just below its top. */
internal data class InitialScroll(val minute: Int, val oneThirdDown: Boolean)

/** Dates other than Today open at their first block, or here when they have none. */
internal const val DEFAULT_SCROLL_MINUTE = 8 * 60

/** Today opens at the Now Line (or a landing); other dates at their first block (ADR 0020). */
internal fun initialScroll(day: Day, landingMinute: Int?): InitialScroll? {
    landingMinute?.let { return InitialScroll(it, oneThirdDown = true) }
    if (day.date == day.today) return day.nowMinuteAt()?.let { InitialScroll(it, oneThirdDown = true) }
    val first = day.blocks.minOfOrNull { it.startMinute }
    return InitialScroll(first ?: DEFAULT_SCROLL_MINUTE, oneThirdDown = false)
}

/** Scroll once per date (or landing) to where [initialScroll] says the Day opens. */
@Composable
internal fun AutoScrollTimelineToNowOnce(
    day: Day,
    enabled: Boolean,
    scrollState: ScrollState,
    viewportHeightPx: Int,
    scrollToNowRequest: Int = 0,
    landing: LandingTarget? = null,
) {
    var completed by rememberSaveable(day.date, scrollToNowRequest, landing?.key) { mutableStateOf(false) }
    val slotHeight = timelineSlotHeight()
    val slotHeightPx = with(LocalDensity.current) { slotHeight.toPx() }
    val headroomPx = with(LocalDensity.current) { 24.dp.toPx() }
    val maxScroll = scrollState.maxValue

    androidx.compose.runtime.LaunchedEffect(
        enabled,
        day.date,
        viewportHeightPx,
        maxScroll,
        scrollToNowRequest,
        landing?.key,
    ) {
        if (!(enabled || landing != null) || completed || viewportHeightPx <= 0) return@LaunchedEffect
        val target = initialScroll(day, landing?.minute)
        if (target == null || target.minute !in day.visibleStart until day.visibleEnd) {
            completed = true
            return@LaunchedEffect
        }
        val lineOffsetPx = slotHeightPx *
            (target.minute - day.visibleStart).toFloat() /
            com.timebox.android.data.SLOT_MINUTES
        // A zero maximum can be transient during first layout. Wait if the line is
        // demonstrably below the viewport; maxValue changing will restart this effect.
        if (maxScroll == 0 && lineOffsetPx > viewportHeightPx) return@LaunchedEffect
        scrollState.scrollTo(
            if (landing?.draft == true) (lineOffsetPx - minOf(viewportHeightPx / 6f, slotHeightPx * 1.5f))
                .roundToInt().coerceIn(0, maxScroll)
            else if (target.oneThirdDown) initialNowScrollOffset(lineOffsetPx, viewportHeightPx, maxScroll)
            else (lineOffsetPx - headroomPx).roundToInt().coerceIn(0, maxScroll),
        )
        completed = true
    }
}

internal fun initialNowScrollOffset(
    lineOffsetPx: Float,
    viewportHeightPx: Int,
    maxScroll: Int,
): Int = (lineOffsetPx - viewportHeightPx / 3f)
    .roundToInt()
    .coerceIn(0, maxScroll)
