package com.timebox.android.ui.components

import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.snapping.SnapPosition
import androidx.compose.foundation.gestures.snapping.rememberSnapFlingBehavior
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBars
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.CustomAccessibilityAction
import androidx.compose.ui.semantics.ProgressBarRangeInfo
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.customActions
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.progressBarRangeInfo
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.setProgress
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp
import com.timebox.android.data.Lane
import com.timebox.android.ui.theme.BodyFamily
import com.timebox.android.ui.theme.HeadlineFamily
import com.timebox.android.ui.theme.TimeboxShapes
import com.timebox.android.ui.theme.TimeboxTheme
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.drop
import kotlinx.coroutines.launch
import java.time.LocalTime
import kotlin.math.roundToInt

/**
 * A preset offered above the wheels, such as "1h" after a block's start or "Now". [current] reads the
 * time again on tap, for presets that move with the clock while the sheet stays open.
 */
class TimeChip(val label: String, val time: LocalTime, val current: () -> LocalTime = { time })

/** Shown instead of Set for a time that clocks skip on the chosen date. */
internal const val SkippedTimeProblem = "That time doesn’t exist on this date"

/** Minute steps offered under the wheels. */
internal val TimePickerSteps = listOf(1, 5, 15)

/** The step the picker opens with: the caller's preference unless the value is off that grid. */
internal fun initialTimeStep(time: LocalTime, preferred: Int): Int =
    if (preferred in TimePickerSteps && time.minute % preferred == 0) preferred else 1

/** The minute wheel's values for [step]. */
internal fun minuteOptions(step: Int): List<Int> = (0 until 60 step step).toList()

/** Moves [time] onto the nearest minute of [step] within the same hour. */
internal fun snapToStep(time: LocalTime, step: Int): LocalTime {
    val minute = ((time.minute / step.toFloat()).roundToInt() * step).coerceAtMost(60 - step)
    return LocalTime.of(time.hour, minute)
}

/** Always 24-hour: Timebox shows `HH:mm` everywhere. */
internal fun pickerLabel(time: LocalTime): String = "%02d:%02d".format(time.hour, time.minute)

/** Compact chip duration: `30m`, `1h`, `1h 30m`. */
fun shortDuration(minutes: Long): String {
    val h = minutes / 60
    val m = minutes % 60
    return listOfNotNull(h.takeIf { it > 0 }?.let { "${it}h" }, m.takeIf { it > 0 || h == 0L }?.let { "${it}m" }).joinToString(" ")
}

/**
 * Timebox's one time picker: a bottom sheet with a kicker, the chosen time as the title, optional
 * presets, hour and minute wheels and a minute step. Scrolling never commits; Set does, and Cancel,
 * Back, swipe or the scrim leave the caller unchanged. [problem] names why a time cannot be set, and
 * the primary button shows it instead of Set. [lane] colors the kicker only; selection and Set use
 * the accent, because choosing a time records nothing until the caller saves.
 */
@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
fun TimeboxTimePicker(
    kicker: String,
    initial: LocalTime,
    onConfirm: (LocalTime) -> Unit,
    onDismiss: () -> Unit,
    lane: Lane? = null,
    subtitle: String? = null,
    meta: (LocalTime) -> String? = { null },
    chips: List<TimeChip> = emptyList(),
    preferredStep: Int = 5,
    problem: (LocalTime) -> String? = { null },
    confirmVerb: String = "Set",
) {
    val colors = TimeboxTheme.colors
    val opening = remember(initial) { LocalTime.of(initial.hour, initial.minute) }
    var time by rememberSaveable { mutableStateOf(opening) }
    var step by rememberSaveable { mutableIntStateOf(initialTimeStep(opening, preferredStep)) }
    ModalBottomSheet(
        onDismissRequest = onDismiss,
        sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true),
        containerColor = colors.sheet.copy(alpha = 1f),
        contentColor = colors.on,
        scrimColor = colors.scrim,
        shape = TimeboxShapes.sheet,
        dragHandle = {
            Box(Modifier.padding(top = 10.dp, bottom = 8.dp).size(34.dp, 4.dp)
                .clip(CircleShape).background(colors.outlineVariant.copy(alpha = .6f)))
        },
    ) {
        Column(
            Modifier.fillMaxWidth().windowInsetsPadding(WindowInsets.navigationBars)
                .heightIn(max = (LocalConfiguration.current.screenHeightDp * .9f).dp)
                .testTag("timePicker")
                .semantics { customActions = listOf(CustomAccessibilityAction("Close") { onDismiss(); true }) },
        ) {
                Column(
                    Modifier.weight(1f, fill = false).verticalScroll(rememberScrollState())
                        .padding(horizontal = PickerGutter).padding(top = 4.dp, bottom = 12.dp),
                ) {
                    PickerKicker(kicker, lane)
                    Row(Modifier.fillMaxWidth().padding(top = 4.dp), verticalAlignment = Alignment.Bottom) {
                        Text(
                            pickerLabel(time),
                            Modifier.weight(1f).testTag("timePicker.value")
                                .semantics { heading(); liveRegion = LiveRegionMode.Polite },
                            style = PickerTitleStyle, color = colors.on,
                        )
                        meta(time)?.let {
                            Text(it, Modifier.padding(bottom = 7.dp), style = TimeboxTheme.type.bodySmall.merge(PickerTabular), color = colors.onVariant, maxLines = 1)
                        }
                    }
                    subtitle?.let { Text(it, Modifier.padding(top = 2.dp), style = TimeboxTheme.type.bodySmall, color = colors.onVariant) }
                    if (chips.isNotEmpty()) FlowRow(
                        Modifier.fillMaxWidth().padding(top = 14.dp),
                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                        verticalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        chips.forEach { chip ->
                            val target = LocalTime.of(chip.time.hour, chip.time.minute)
                            PickerPill(chip.label, selected = target == time, outlined = true) {
                                val chosen = chip.current()
                                time = LocalTime.of(chosen.hour, chosen.minute)
                                if (chosen.minute % step != 0) step = 1
                            }
                        }
                    }
                    Box(Modifier.fillMaxWidth().padding(top = 14.dp).height(PickerWheelRow * PickerWheelVisible), contentAlignment = Alignment.Center) {
                        Box(
                            Modifier.fillMaxWidth().height(PickerWheelRow).clip(TimeboxShapes.field)
                                .background(colors.accentTint).border(1.dp, colors.accentBorder, TimeboxShapes.field),
                        )
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            TimeboxWheel("Hour", HourLabels, Hours.indexOf(time.hour), "timePicker.hour", Modifier.width(76.dp)) { time = time.withHour(Hours[it]) }
                            Text(":", Modifier.padding(horizontal = 6.dp), style = PickerWheelStyle, color = colors.onVariant)
                            val minutes = minuteOptions(step)
                            val minuteLabels = remember(step) { minutes.map { "%02d".format(it) } }
                            key(step) {
                                TimeboxWheel("Minute", minuteLabels, minutes.indexOf(time.minute).coerceAtLeast(0), "timePicker.minute", Modifier.width(76.dp)) { time = time.withMinute(minutes[it]) }
                            }
                        }
                    }
                    Row(Modifier.fillMaxWidth().padding(top = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                        Text("Minute step", Modifier.weight(1f), style = TimeboxTheme.type.bodySmall, color = colors.onVariant)
                        Row(Modifier.clip(TimeboxShapes.chip).background(colors.low).padding(2.dp), horizontalArrangement = Arrangement.spacedBy(2.dp)) {
                            TimePickerSteps.forEach { option ->
                                PickerPill("$option min", selected = option == step, outlined = false) {
                                    step = option
                                    time = snapToStep(time, option)
                                }
                            }
                        }
                    }
                }
            val reason = problem(time)
            SheetFooter(
                lane = null,
                primary = if (reason != null) SheetPrimary.Disabled(reason.removeSuffix("."))
                else SheetPrimary.Action("$confirmVerb ${pickerLabel(time)}") { onConfirm(time) },
                secondary = SheetSecondary.Cancel,
                onCancel = onDismiss,
                busy = false,
            )
        }
    }
}

@Composable
internal fun PickerKicker(text: String, lane: Lane?) {
    val colors = TimeboxTheme.colors
    if (lane != null) return SheetKicker(text, lane)
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(7.dp)) {
        Box(Modifier.size(7.dp).clip(CircleShape).background(colors.outline))
        Text(text.uppercase(), style = PickerKickerStyle, color = colors.onVariant, maxLines = 1)
    }
}

@Composable
internal fun PickerPill(label: String, selected: Boolean, outlined: Boolean, onClick: () -> Unit) {
    val colors = TimeboxTheme.colors
    Box(
        Modifier.heightIn(min = if (outlined) 40.dp else 36.dp).clip(TimeboxShapes.chip)
            .background(if (selected) colors.accentTint else androidx.compose.ui.graphics.Color.Transparent)
            .border(1.dp, when {
                selected -> colors.accentBorder
                outlined -> colors.outlineVariant
                else -> androidx.compose.ui.graphics.Color.Transparent
            }, TimeboxShapes.chip)
            .clickable(role = Role.RadioButton, onClick = onClick)
            .semantics { this.selected = selected }
            .padding(horizontal = 12.dp),
        contentAlignment = Alignment.Center,
    ) {
        Text(label, style = TimeboxTheme.type.bodySmall.merge(PickerTabular).copy(fontWeight = FontWeight.Medium),
            color = if (selected) colors.accent else if (outlined) colors.on else colors.onVariant)
    }
}

/**
 * One snapping wheel shared by [TimeboxTimePicker] and [WheelDatePicker]. It reports the centred
 * value while it moves, so the title follows the finger, and jumps when [selectedIndex] changes
 * from outside (a preset or a step change). TalkBack reads it as an adjustable control with Next
 * and Previous actions.
 */
@OptIn(ExperimentalFoundationApi::class)
@Composable
internal fun TimeboxWheel(
    label: String,
    items: List<String>,
    selectedIndex: Int,
    tag: String,
    modifier: Modifier = Modifier,
    wrap: Boolean = false,
    invalid: Boolean = false,
    jumpToken: Int = 0,
    spokenValue: (Int) -> String = { items[it] },
    onSelect: (Int) -> Unit,
) {
    if (items.isEmpty()) return
    val colors = TimeboxTheme.colors
    val count = items.size
    val totalCount = if (wrap) count * WrapCycles else count
    val middleBase = if (wrap) (WrapCycles / 2) * count else 0
    val safeSelected = selectedIndex.coerceIn(0, count - 1)
    val state = rememberLazyListState(initialFirstVisibleItemIndex = middleBase + safeSelected)
    val scope = rememberCoroutineScope()
    val rowPx = with(LocalDensity.current) { PickerWheelRow.toPx() }
    val centredRaw by remember(totalCount, rowPx) { derivedStateOf {
        val offset = if (rowPx > 0f && state.firstVisibleItemScrollOffset > rowPx / 2f) 1 else 0
        (state.firstVisibleItemIndex + offset).coerceIn(0, totalCount - 1)
    } }
    val centredIndex by remember(count, wrap) { derivedStateOf {
        if (wrap) centredRaw % count else centredRaw
    } }
    val report by rememberUpdatedState(onSelect)
    LaunchedEffect(state, count, wrap) {
        snapshotFlow { centredIndex }.distinctUntilChanged().drop(1).collect { report(it) }
    }
    var lastJump by remember { mutableIntStateOf(jumpToken) }
    LaunchedEffect(safeSelected, jumpToken) {
        val forced = jumpToken != lastJump
        lastJump = jumpToken
        if (centredIndex != safeSelected && (forced || !state.isScrollInProgress)) {
            state.scrollToItem(middleBase + safeSelected)
        }
    }
    fun moveRaw(to: Int) {
        scope.launch { state.animateScrollToItem(to.coerceIn(0, totalCount - 1)) }
    }
    LazyColumn(
        state = state,
        flingBehavior = rememberSnapFlingBehavior(state, SnapPosition.Center),
        contentPadding = PaddingValues(vertical = PickerWheelRow * (PickerWheelVisible / 2)),
        horizontalAlignment = Alignment.CenterHorizontally,
        modifier = modifier.height(PickerWheelRow * PickerWheelVisible).testTag(tag)
            .clearAndSetSemantics {
                contentDescription = label
                stateDescription = spokenValue(centredIndex)
                progressBarRangeInfo = ProgressBarRangeInfo(centredIndex.toFloat(), 0f..(count - 1).toFloat(), (count - 2).coerceAtLeast(0))
                setProgress { target ->
                    scope.launch { state.scrollToItem(middleBase + target.roundToInt().coerceIn(0, count - 1)) }
                    true
                }
                customActions = listOf(
                    CustomAccessibilityAction("Next ${label.lowercase()}") { moveRaw(centredRaw + 1); true },
                    CustomAccessibilityAction("Previous ${label.lowercase()}") { moveRaw(centredRaw - 1); true },
                )
            },
    ) {
        items(totalCount) { rawIndex ->
            val logicalIndex = if (wrap) rawIndex % count else rawIndex
            val distance = kotlin.math.abs(rawIndex - centredRaw)
            Box(
                Modifier.height(PickerWheelRow).fillMaxWidth().alpha(when (distance) { 0 -> 1f; 1 -> .7f; else -> .35f })
                    .clickable { moveRaw(rawIndex) },
                contentAlignment = Alignment.Center,
            ) {
                Text(
                    items[logicalIndex],
                    style = PickerWheelStyle.copy(fontWeight = if (distance == 0) FontWeight.Medium else FontWeight.Light),
                    color = when {
                        distance != 0 -> colors.onVariant
                        invalid -> colors.error
                        else -> colors.accent
                    },
                    maxLines = 1,
                    softWrap = false,
                )
            }
        }
    }
}

private const val WrapCycles = 400
private val Hours = (0..23).toList()
private val HourLabels = Hours.map { "%02d".format(it) }
internal val PickerWheelRow = 40.dp
internal const val PickerWheelVisible = 5
internal val PickerGutter = 22.dp
internal val PickerTabular = TextStyle(fontFeatureSettings = "tnum")
private val PickerKickerStyle = TextStyle(fontFamily = BodyFamily, fontWeight = FontWeight.SemiBold, fontSize = 11.5.sp, letterSpacing = 0.14.em)
internal val PickerTitleStyle = TextStyle(
    fontFamily = HeadlineFamily, fontWeight = FontWeight.ExtraLight, fontSize = 36.sp, lineHeight = 42.sp,
    letterSpacing = (-0.03).em, fontFeatureSettings = "tnum",
)
internal val PickerWheelStyle = TextStyle(fontFamily = HeadlineFamily, fontSize = 24.sp, fontFeatureSettings = "tnum")
