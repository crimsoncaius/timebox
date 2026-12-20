package com.timebox.android.ui.components

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectHorizontalDragGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBars
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.KeyboardArrowLeft
import androidx.compose.material.icons.automirrored.outlined.KeyboardArrowRight
import androidx.compose.material.icons.outlined.KeyboardArrowDown
import androidx.compose.material.icons.outlined.KeyboardArrowUp
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.CustomAccessibilityAction
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.customActions
import androidx.compose.ui.semantics.disabled
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp
import com.timebox.android.ui.theme.TimeboxShapes
import com.timebox.android.ui.theme.TimeboxTheme
import java.time.DayOfWeek
import java.time.LocalDate
import java.time.YearMonth
import java.time.format.DateTimeFormatter
import java.time.temporal.ChronoUnit
import java.time.temporal.TemporalAdjusters
import java.util.Locale

/** A named shortcut above the month grid, such as "Tomorrow". */
data class DatePick(val label: String, val date: LocalDate)

/** Today, Tomorrow and next Monday: the near dates a deadline or plan usually wants. */
fun upcomingDatePicks(today: LocalDate): List<DatePick> = listOf(
    DatePick("Today", today),
    DatePick("Tomorrow", today.plusDays(1)),
    DatePick("Next Monday", today.with(TemporalAdjusters.next(DayOfWeek.MONDAY))),
)

/** Today and the two days before it: the dates recorded time usually needs. */
fun recentDatePicks(today: LocalDate): List<DatePick> = listOf(
    DatePick("Today", today),
    DatePick("Yesterday", today.minusDays(1)),
    DatePick(today.minusDays(2).format(DateTimeFormatter.ofPattern("EEEE", Locale.getDefault())), today.minusDays(2)),
)

/**
 * The month's weeks, always Monday to Sunday whatever the device locale. Days outside the
 * month are null so the grid stays aligned without showing neighbouring months.
 */
internal fun mondayFirstWeeks(month: YearMonth): List<List<LocalDate?>> {
    val lead = month.atDay(1).dayOfWeek.value - DayOfWeek.MONDAY.value
    val cells: List<LocalDate?> = List(lead) { null } + (1..month.lengthOfMonth()).map(month::atDay)
    return cells.chunked(7).map { week -> week + List(7 - week.size) { null } }
}

internal fun dateAllowed(date: LocalDate, minDate: LocalDate?, maxDate: LocalDate?): Boolean =
    (minDate == null || date >= minDate) && (maxDate == null || date <= maxDate)

internal fun clampDate(date: LocalDate, minDate: LocalDate?, maxDate: LocalDate?): LocalDate = when {
    minDate != null && date < minDate -> minDate
    maxDate != null && date > maxDate -> maxDate
    else -> date
}

/** Whether any day of [month] can be chosen. */
internal fun monthAllowed(month: YearMonth, minDate: LocalDate?, maxDate: LocalDate?): Boolean =
    (minDate == null || month.atEndOfMonth() >= minDate) && (maxDate == null || month.atDay(1) <= maxDate)

/** "Today", "Tomorrow", "In 3 days", "2 days ago": how far the choice is from today. */
internal fun relativeDayLabel(date: LocalDate, today: LocalDate): String {
    val days = ChronoUnit.DAYS.between(today, date)
    return when {
        days == 0L -> "Today"
        days == 1L -> "Tomorrow"
        days == -1L -> "Yesterday"
        days > 0 -> "In $days days"
        else -> "${-days} days ago"
    }
}

private val WeekdayLetters = listOf("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")
private val TitleFormat = DateTimeFormatter.ofPattern("EEEE d MMMM", Locale.getDefault())
private val SpokenFormat = DateTimeFormatter.ofPattern("EEEE d MMMM yyyy", Locale.getDefault())
private val ActionFormat = DateTimeFormatter.ofPattern("d MMM", Locale.getDefault())
private val MonthFormat = DateTimeFormatter.ofPattern("MMMM", Locale.getDefault())
private val ShortMonthFormat = DateTimeFormatter.ofPattern("MMM", Locale.getDefault())

/**
 * Timebox's calendar date picker: a bottom sheet with the chosen date as its title, quick
 * picks, and a Monday-first month grid. Today carries an accent ring and the chosen day the
 * accent fill. Days outside [minDate]..[maxDate] cannot be chosen. Tap the month name to jump
 * by month and year; swipe the grid or use the arrows to page. Nothing is saved until "Set".
 */
@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
fun TimeboxDatePickerSheet(
    kicker: String,
    initial: LocalDate,
    onConfirm: (LocalDate) -> Unit,
    onDismiss: () -> Unit,
    today: LocalDate = LocalDate.now(),
    minDate: LocalDate? = null,
    maxDate: LocalDate? = null,
    picks: List<DatePick> = upcomingDatePicks(today),
) {
    val colors = TimeboxTheme.colors
    val type = TimeboxTheme.type
    val start = clampDate(initial, minDate, maxDate)
    var selectedDay by rememberSaveable { mutableLongStateOf(start.toEpochDay()) }
    var shownMonth by rememberSaveable { mutableIntStateOf(YearMonth.from(start).let { it.year * 12 + it.monthValue - 1 }) }
    var choosingMonth by rememberSaveable { mutableStateOf(false) }
    val selected = LocalDate.ofEpochDay(selectedDay)
    val month = YearMonth.of(Math.floorDiv(shownMonth, 12), Math.floorMod(shownMonth, 12) + 1)
    val canGoBack = monthAllowed(month.minusMonths(1), minDate, maxDate)
    val canGoForward = monthAllowed(month.plusMonths(1), minDate, maxDate)
    fun choose(date: LocalDate) {
        selectedDay = date.toEpochDay()
        shownMonth = date.year * 12 + date.monthValue - 1
    }
    val page by rememberUpdatedState { step: Int ->
        if ((step < 0 && canGoBack) || (step > 0 && canGoForward)) shownMonth += step
    }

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
            Modifier.fillMaxWidth().windowInsetsPadding(WindowInsets.navigationBars).testTag("timeboxDatePicker")
                .semantics { customActions = listOf(CustomAccessibilityAction("Close") { onDismiss(); true }) },
        ) {
            Column(
                Modifier.weight(1f, fill = false).verticalScroll(rememberScrollState()).padding(horizontal = 22.dp).padding(bottom = 8.dp),
            ) {
                Text(kicker.uppercase(), style = type.kicker, color = colors.onVariant)
                Text(
                    selected.format(TitleFormat),
                    Modifier.padding(top = 6.dp).semantics {
                        heading()
                        liveRegion = LiveRegionMode.Polite
                        contentDescription = selected.format(SpokenFormat)
                    },
                    style = type.screenTitle, color = colors.on,
                )
                Text("${selected.year} · ${relativeDayLabel(selected, today)}", Modifier.padding(top = 4.dp),
                    style = type.bodySmall, color = colors.onVariant)
                val usable = picks.filter { dateAllowed(it.date, minDate, maxDate) }
                if (usable.isNotEmpty()) FlowRow(
                    Modifier.padding(top = 14.dp),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    usable.forEach { pick -> TimeboxChip(pick.label, selected = pick.date == selected, onClick = { choose(pick.date) }) }
                }
                Row(Modifier.fillMaxWidth().padding(top = 14.dp), verticalAlignment = Alignment.CenterVertically) {
                    Row(
                        Modifier.clip(TimeboxShapes.chip)
                            .clickable(role = Role.Button, onClickLabel = if (choosingMonth) "Show days" else "Choose month and year") { choosingMonth = !choosingMonth }
                            .heightIn(min = 44.dp).padding(start = 2.dp, end = 8.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text(month.format(MonthFormat), style = type.sectionTitle.copy(fontSize = 19.sp), color = colors.on)
                        Text(" ${month.year}", style = type.sectionTitle.copy(fontSize = 19.sp), color = colors.onVariant)
                        Icon(if (choosingMonth) Icons.Outlined.KeyboardArrowUp else Icons.Outlined.KeyboardArrowDown, null,
                            Modifier.padding(start = 2.dp).size(20.dp), tint = colors.onVariant)
                    }
                    Spacer(Modifier.weight(1f))
                    if (choosingMonth) {
                        IconButton(onClick = { shownMonth -= 12 }, enabled = monthAllowed(month.minusYears(1).withMonth(12), minDate, maxDate)) {
                            Icon(Icons.AutoMirrored.Outlined.KeyboardArrowLeft, "Previous year", tint = colors.onVariant)
                        }
                        IconButton(onClick = { shownMonth += 12 }, enabled = monthAllowed(month.plusYears(1).withMonth(1), minDate, maxDate)) {
                            Icon(Icons.AutoMirrored.Outlined.KeyboardArrowRight, "Next year", tint = colors.onVariant)
                        }
                    } else {
                        IconButton(onClick = { page(-1) }, enabled = canGoBack) {
                            Icon(Icons.AutoMirrored.Outlined.KeyboardArrowLeft, "Previous month", tint = if (canGoBack) colors.onVariant else colors.outlineVariant)
                        }
                        IconButton(onClick = { page(1) }, enabled = canGoForward) {
                            Icon(Icons.AutoMirrored.Outlined.KeyboardArrowRight, "Next month", tint = if (canGoForward) colors.onVariant else colors.outlineVariant)
                        }
                    }
                }
                if (choosingMonth) {
                    MonthChooser(month, selected, today, minDate, maxDate) { chosen ->
                        shownMonth = chosen.year * 12 + chosen.monthValue - 1
                        choosingMonth = false
                    }
                } else {
                    Row(Modifier.fillMaxWidth().padding(top = 6.dp, bottom = 4.dp)) {
                        WeekdayLetters.forEachIndexed { index, day ->
                            Text(day, Modifier.weight(1f), style = type.laneLabel.copy(fontSize = 9.5.sp, letterSpacing = 0.14.em),
                                color = if (index >= 5) colors.outline else colors.onVariant, textAlign = TextAlign.Center)
                        }
                    }
                    Column(
                        Modifier.fillMaxWidth().heightIn(min = 276.dp).pointerInput(Unit) {
                            var drag = 0f
                            detectHorizontalDragGestures(
                                onDragStart = { drag = 0f },
                                onDragEnd = { if (drag < -60f) page(1) else if (drag > 60f) page(-1) },
                            ) { _, amount -> drag += amount }
                        },
                        verticalArrangement = Arrangement.spacedBy(2.dp),
                    ) {
                        mondayFirstWeeks(month).forEach { week ->
                            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(2.dp)) {
                                week.forEachIndexed { index, date ->
                                    Box(Modifier.weight(1f).height(44.dp)) {
                                        if (date != null) DayCell(date, date == selected, date == today, index >= 5,
                                            dateAllowed(date, minDate, maxDate)) { choose(date) }
                                    }
                                }
                            }
                        }
                    }
                }
            }
            EditorFooter(onCancel = onDismiss, busy = false, action = "Set ${selected.format(ActionFormat)}", onSave = { onConfirm(selected) })
        }
    }
}

@Composable
private fun DayCell(date: LocalDate, selected: Boolean, today: Boolean, weekend: Boolean, enabled: Boolean, onClick: () -> Unit) {
    val colors = TimeboxTheme.colors
    val shape = TimeboxShapes.cell
    val content = when {
        selected -> colors.onAccent
        !enabled -> colors.onVariant.copy(alpha = .4f)
        today -> colors.accent
        weekend -> colors.onVariant
        else -> colors.on
    }
    var modifier = Modifier.fillMaxWidth().height(44.dp).clip(shape)
    if (selected) modifier = modifier.background(colors.accent)
    if (today) modifier = modifier.border(1.5.dp, colors.accent, shape)
    if (selected && today) modifier = modifier.padding(1.5.dp).border(2.dp, colors.onAccent, shape)
    Box(
        modifier
            .clickable(enabled = enabled, role = Role.Button, onClick = onClick)
            .semantics {
                this.selected = selected
                contentDescription = date.format(SpokenFormat) + if (today) ", today" else ""
                if (!enabled) disabled()
            },
        contentAlignment = Alignment.Center,
    ) {
        Text(
            date.dayOfMonth.toString(),
            style = TimeboxTheme.type.label.copy(
                fontSize = 14.sp,
                fontWeight = if (selected || today) FontWeight.SemiBold else FontWeight.Medium,
                fontFeatureSettings = "tnum",
                textDecoration = if (enabled) null else TextDecoration.LineThrough,
            ),
            color = content,
        )
    }
}

@Composable
private fun MonthChooser(shown: YearMonth, selected: LocalDate, today: LocalDate, minDate: LocalDate?, maxDate: LocalDate?, onChoose: (YearMonth) -> Unit) {
    val colors = TimeboxTheme.colors
    Column(Modifier.fillMaxWidth().padding(top = 8.dp).heightIn(min = 276.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        (1..12).chunked(3).forEach { row ->
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                row.forEach { value ->
                    val month = YearMonth.of(shown.year, value)
                    val isSelected = YearMonth.from(selected) == month
                    val isCurrent = YearMonth.from(today) == month
                    val enabled = monthAllowed(month, minDate, maxDate)
                    Box(
                        Modifier.weight(1f).height(48.dp).clip(TimeboxShapes.chip)
                            .then(if (isSelected) Modifier.background(colors.accent) else Modifier)
                            .border(1.dp, if (isCurrent && !isSelected) colors.accent else colors.hairline, TimeboxShapes.chip)
                            .clickable(enabled = enabled, role = Role.Button) { onChoose(month) }
                            .semantics { this.selected = isSelected; contentDescription = "${month.format(MonthFormat)} ${month.year}" },
                        contentAlignment = Alignment.Center,
                    ) {
                        Text(
                            month.format(ShortMonthFormat), style = TimeboxTheme.type.label,
                            color = when {
                                isSelected -> colors.onAccent
                                !enabled -> colors.disabledContent.copy(alpha = .5f)
                                isCurrent -> colors.accent
                                else -> colors.on
                            },
                        )
                    }
                }
            }
        }
    }
}
