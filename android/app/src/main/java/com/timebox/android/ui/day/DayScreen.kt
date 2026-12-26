package com.timebox.android.ui.day


import androidx.activity.compose.BackHandler
import androidx.compose.foundation.ScrollState
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.height
import androidx.compose.material.icons.outlined.Tune
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.dp
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import com.timebox.android.data.Day
import com.timebox.android.data.Lane
import com.timebox.android.data.TaskType
import com.timebox.android.ui.components.ErrorState
import com.timebox.android.ui.components.EmptyStateCard
import com.timebox.android.ui.components.LoadingState
import com.timebox.android.ui.planning.PlanningDraftPlacement
import com.timebox.android.ui.planning.PlanningEditResult
import com.timebox.android.ui.theme.TimeboxDimens
import com.timebox.android.ui.theme.TimeboxTheme
import kotlinx.coroutines.launch
import java.time.LocalDate
import kotlin.math.roundToInt

@Composable
fun DayScreen(
    state: DayUiState,
    onDateSettled: (LocalDate) -> Unit,
    onReadingDateChange: (LocalDate) -> Unit = {},
    onRetry: (LocalDate) -> Unit,
    onTapSlot: (LocalDate, Lane, Int) -> Unit,
    onSelectBlock: (BlockRef) -> Unit,
    onCommitMove: (BlockRef, ColumnSpan) -> Unit,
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
    onLogGap: (LocalDate, Int, Int) -> Unit = { _, _, _ -> },
    onAppActivityOpened: () -> Unit = {},
) {
    val accountReview = com.timebox.android.BuildConfig.MULTI_USER
    val preferences = com.timebox.android.ui.rememberPlannerPreferences()
    val visibility by preferences.dayViewPreferences.collectAsState(initial = com.timebox.android.data.DayViewPreferences())
    val preferenceScope = rememberCoroutineScope()
    fun setVisible(section: com.timebox.android.data.DayViewSection, value: Boolean) {
        preferenceScope.launch { preferences.setDaySectionVisible(section, value) }
    }
    // Show in Day previews the lane for just this visit, without changing Display settings.
    var previewApps by remember(state.date) { mutableStateOf(false) }
    val appsVisible = (visibility.appActivity || previewApps) && hasAppLaneAccess()
    val appLane = if (appsVisible && !state.isPlanningMode) {
        state.day?.let { rememberDayUsage(it) }
    } else null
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
    val inbox = com.timebox.android.ui.assistant.LocalInbox.current
    val notified = inbox?.block?.takeIf { it.date == state.date }
    val emphasis = notified?.let { BlockEmphasis(it.id, it.name) } ?: landingRecord?.let { BlockEmphasis(it.id, landing!!.label) }
    // A running block is found at the Now Line; a finished one is scrolled to.
    val landingTarget = notified?.let { LandingTarget(it.run, it.date, it.minute) } ?: landingRecord?.takeIf { it.endAt != null }?.let { record ->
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
    var sessionLanding by remember(state.date, state.scrollToNowRequest, arrivalLanding?.key, landingTarget?.key) {
        mutableStateOf<LandingTarget?>(null)
    }
    val request = state.appActivityRequest
    androidx.compose.runtime.LaunchedEffect(request, state.date, state.currentPage.materialized, state.error) {
        if (request == null) return@LaunchedEffect
        if (request.date == state.date) {
            previewApps = !request.reviewGap
            sessionLanding = LandingTarget("usage-${request.id}", request.date, request.minute)
            if (!state.currentPage.materialized && state.error == null) return@LaunchedEffect
        }
        onAppActivityOpened()
    }
    val zoom = rememberSaveable(saver = TimelineZoom.Saver) { TimelineZoom() }
    if (viewOpen) DayViewOptionsDialog(
        calendar = calendarVisible, tracking = trackingVisible, untrackedGaps = visibility.untrackedGaps,
        appActivity = appsVisible,
        onAppActivity = rememberAppLaneToggle {
            previewApps = false
            setVisible(com.timebox.android.data.DayViewSection.AppActivity, it)
        },
        zoomScale = zoom.scale, onResetZoom = { zoom.reset() },
        onCalendar = { setVisible(com.timebox.android.data.DayViewSection.Calendar, it) }, onTracking = { setVisible(com.timebox.android.data.DayViewSection.Tracking, it) },
        onUntrackedGaps = { setVisible(com.timebox.android.data.DayViewSection.UntrackedGaps, it) },
        onDismiss = { viewOpen = false },
    )
    BackHandler(enabled = state.isPlanningMode) {
        if (!state.saving && !state.planning.saving) onCancelPlanningMode()
    }

    CompositionLocalProvider(LocalTimelineZoom provides zoom, LocalBlockEmphasis provides emphasis) {
        Column(Modifier.fillMaxSize().answerPageMotion().pointerInput(landing?.id, notified) {
            val id = landing?.id
            if (id == null && notified == null) return@pointerInput
            // The first touch anywhere in Day ends the landing mark; the touch still reaches Day.
            awaitPointerEventScope {
                while (true) {
                    val event = awaitPointerEvent(androidx.compose.ui.input.pointer.PointerEventPass.Initial)
                    if (event.changes.any { it.pressed }) {
                        if (notified != null) inbox?.block = null
                        if (id != null) handoff.clearLanding(id)
                        break
                    }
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
                selectedDate = state.date,
                today = state.today,
                isPlanningMode = state.isPlanningMode,
                planningActionEnabled = state.planningActionEnabled,
                onSetPlanningMode = { enabled ->
                    if (enabled) onSetPlanningMode(true) else onCommitPlanningMode()
                },
                onSelectDate = onDateSettled,
                onNavigateToday = onNavigateToday,
            )

            com.timebox.android.ui.calendar.GoogleCalendarPanel(
                date = state.date.toString(),
                dayLoading = state.loading || (trackingVisible && statusConnecting(activityState.statusFlags())),
                onChanged = { onRetry(state.date) },
            )
            if (trackingVisible) Spacer(Modifier.height(8.dp))
            ActivityTracking(controlsVisible = trackingVisible, taskTypes = state.taskTypes, onChanged = { onRetry(state.date) }, onEnterFocus = onEnterFocus, planning = state.focusPlanningBlocked)
            if (trackingVisible) Spacer(Modifier.height(9.dp))
            if (!state.isPlanningMode) DayLaneHeader(state, onRetry, appLane)
            Box(Modifier.weight(1f)) {
                if (state.isPlanningMode) {
                    PlanningDayPage(
                        state = state,
                        onRetry = onRetry,
                        onSelectBlock = { onSelectBlock(BlockRef(state.date, it)) },
                        onPlanTask = onPlanTask,
                        onDropPlanningTask = onDropPlanningTask,
                        onUpdatePlanningDraft = onUpdatePlanningDraft,
                        onReturnPlanningDraft = onReturnPlanningDraft,
                        onArmAccessibleTask = onArmAccessibleTask,
                        onRetryReadyTasks = onRetryReadyTasks,
                    )
                } else {
                    DayColumn(
                        state = state,
                        landing = sessionLanding ?: arrivalLanding ?: landingTarget,
                        appLane = appLane,
                        onReadingDateChange = onReadingDateChange,
                        onRetry = onRetry,
                        onTapSlot = onTapSlot,
                        onSelectBlock = onSelectBlock,
                        onCommitMove = onCommitMove,
                        onLogGap = if (visibility.untrackedGaps) onLogGap else null,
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
            onOpenActual = { onSelectBlock(BlockRef(state.sheetDate, it)) },
            onUndoRecording = onUndoRecording,
        )
    }
    state.recordingPreview?.let { (planId, preview) ->
        RecordingPreview(preview, state.sheetDay?.timezone ?: "UTC", state.saving, onRecordPlanned, onCancelRecording, state.recordingError, state.sheetDay?.blocks?.find { it.id == planId && it.lane == Lane.Planned })
    }
}

@Composable
private fun PlanningDayPage(
    state: DayUiState,
    onRetry: (LocalDate) -> Unit,
    onSelectBlock: (Int) -> Unit,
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
                description = "Open Tasks to add a task or unblock an existing one.",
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
