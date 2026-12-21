package com.timebox.android.ui.components

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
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
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.CustomAccessibilityAction
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.customActions
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import com.timebox.android.ui.theme.TimeboxShapes
import com.timebox.android.ui.theme.TimeboxTheme
import java.time.DayOfWeek
import java.time.LocalDate
import java.time.Month
import java.time.format.DateTimeFormatter
import java.time.format.FormatStyle
import java.time.format.TextStyle
import java.time.temporal.ChronoUnit
import java.time.temporal.TemporalAdjusters
import java.util.Locale
import kotlin.math.abs
import kotlin.math.roundToInt

private const val DefaultMinYear = 1900
private const val DefaultMaxYear = 2100

/** Year wheel bounds, covering 1900–2100 and expanding if any referenced date falls outside. */
internal fun wheelYearRange(initialDate: LocalDate, today: LocalDate, minimumDate: LocalDate? = null): IntRange {
    val years = listOfNotNull(DefaultMinYear, initialDate.year, today.year, minimumDate?.year)
    val maxYears = listOfNotNull(DefaultMaxYear, initialDate.year, today.year, minimumDate?.year)
    return years.min()..maxYears.max()
}

/** Quick-jump presets above the date wheels: relative to [minimumDate] when bounded, otherwise [today]. */
internal fun wheelDatePresets(today: LocalDate, minimumDate: LocalDate? = null): List<DatePick> =
    if (minimumDate != null) listOf(
        DatePick("Same as start", minimumDate),
        DatePick("+1 week", minimumDate.plusDays(7)),
        DatePick("+1 month", minimumDate.plusMonths(1)),
        DatePick("+3 months", minimumDate.plusMonths(3)),
    ) else listOf(
        DatePick("Today", today),
        DatePick("Tomorrow", today.plusDays(1)),
        DatePick("Next Mon", today.with(TemporalAdjusters.next(DayOfWeek.MONDAY))),
    )

/** Compact relative distance from [today]: "today", "in 5 days", "3 weeks ago", "in 3 months". */
internal fun wheelRelativeDateLabel(date: LocalDate, today: LocalDate): String {
    val days = ChronoUnit.DAYS.between(today, date)
    if (days == 0L) return "today"
    if (days == 1L) return "tomorrow"
    if (days == -1L) return "yesterday"
    val distance = abs(days)
    val span = when {
        distance < 14L -> "$distance days"
        distance < 63L -> "${(distance / 7.0).roundToInt()} weeks"
        distance < 350L -> "${(distance / 30.4).roundToInt().coerceAtLeast(2)} months"
        else -> {
            val years = (distance / 365.25).roundToInt().coerceAtLeast(1)
            if (years == 1) "1 year" else "$years years"
        }
    }
    return if (days > 0L) "in $span" else "$span ago"
}

internal fun wheelTitleLabel(date: LocalDate, locale: Locale = Locale.getDefault()): String =
    date.format(DateTimeFormatter.ofPattern("EEE d MMM", locale))

internal fun wheelActionDateLabel(date: LocalDate, locale: Locale = Locale.getDefault()): String =
    date.format(DateTimeFormatter.ofPattern("d MMM", locale))

internal fun wheelInvalidButtonLabel(selected: LocalDate, minimumDate: LocalDate, locale: Locale = Locale.getDefault()): String {
    val pattern = if (minimumDate.year == selected.year) "d MMM" else "d MMM yyyy"
    return "Before ${minimumDate.format(DateTimeFormatter.ofPattern(pattern, locale))}"
}

internal fun wheelInvalidErrorLabel(minimumDate: LocalDate, locale: Locale = Locale.getDefault()): String =
    "Choose ${minimumDate.format(DateTimeFormatter.ofPattern("EEE d MMM yyyy", locale))} or later."

internal fun wheelWithDay(date: LocalDate, day: Int): LocalDate =
    date.withDayOfMonth(day.coerceIn(1, date.lengthOfMonth()))

internal fun wheelWithMonth(date: LocalDate, month: Int): LocalDate =
    date.withMonth(month.coerceIn(1, 12))

internal fun wheelWithYear(date: LocalDate, year: Int): LocalDate =
    date.withYear(year)

/**
 * Editorial wheel date picker sheet, twin of [TimeboxTimePicker]: neutral kicker, weekday title
 * with year and relative distance, quick-jump presets, snapping Day / Month / Year wheels over an
 * accent centre band, and a pinned footer that names the chosen date or why it cannot be set.
 * Scrolling never commits; Set does, and Cancel, Back, swipe or the scrim leave the caller unchanged.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun WheelDatePicker(
    title: String,
    initialDate: LocalDate,
    onConfirm: (LocalDate) -> Unit,
    onDismiss: () -> Unit,
    minimumDate: LocalDate? = null,
    today: LocalDate = LocalDate.now(),
) {
    val colors = TimeboxTheme.colors
    var epochDay by rememberSaveable(initialDate) { mutableLongStateOf(initialDate.toEpochDay()) }
    var jumpToken by remember { mutableIntStateOf(0) }
    val selected = LocalDate.ofEpochDay(epochDay)
    val blockedBy = minimumDate?.takeIf { selected < it }
    val valid = blockedBy == null
    val locale = Locale.getDefault()
    val spokenFormat = remember(locale) { DateTimeFormatter.ofLocalizedDate(FormatStyle.FULL).withLocale(locale) }
    val shortMonths = remember(locale) { Month.entries.map { it.getDisplayName(TextStyle.SHORT, locale) } }
    val fullMonths = remember(locale) { Month.entries.map { it.getDisplayName(TextStyle.FULL, locale) } }
    val yearRange = remember(initialDate, today, minimumDate) { wheelYearRange(initialDate, today, minimumDate) }
    val yearLabels = remember(yearRange) { yearRange.map { it.toString() } }
    val presets = remember(today, minimumDate) { wheelDatePresets(today, minimumDate) }
    val monthLength = selected.lengthOfMonth()
    val dayLabels = remember(monthLength) { (1..monthLength).map { "%02d".format(it) } }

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
                .testTag("wheelDatePicker")
                .semantics { customActions = listOf(CustomAccessibilityAction("Close") { onDismiss(); true }) },
        ) {
            Column(
                Modifier.weight(1f, fill = false).verticalScroll(rememberScrollState())
                    .padding(horizontal = PickerGutter).padding(top = 4.dp, bottom = 12.dp),
            ) {
                PickerKicker(title, lane = null)
                Row(Modifier.fillMaxWidth().padding(top = 4.dp), verticalAlignment = Alignment.Bottom) {
                    Text(
                        wheelTitleLabel(selected, locale),
                        Modifier.weight(1f).testTag("wheelDatePicker.value").semantics {
                            heading()
                            liveRegion = LiveRegionMode.Polite
                            contentDescription = selected.format(spokenFormat)
                        },
                        style = PickerTitleStyle,
                        color = colors.on,
                        maxLines = 1,
                    )
                    Text(
                        "${selected.year} · ${wheelRelativeDateLabel(selected, today)}",
                        Modifier.padding(start = 10.dp, bottom = 7.dp).testTag("wheelDatePicker.meta"),
                        style = TimeboxTheme.type.bodySmall.merge(PickerTabular),
                        color = colors.onVariant,
                        maxLines = 1,
                    )
                }
                Row(
                    Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(top = 14.dp),
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    presets.forEach { preset ->
                        PickerPill(preset.label, selected = preset.date == selected, outlined = true) {
                            epochDay = preset.date.toEpochDay()
                            jumpToken++
                        }
                    }
                }
                Box(
                    Modifier.fillMaxWidth().padding(top = 14.dp).height(PickerWheelRow * PickerWheelVisible),
                    contentAlignment = Alignment.Center,
                ) {
                    Box(
                        Modifier.fillMaxWidth().height(PickerWheelRow).clip(TimeboxShapes.field)
                            .background(colors.accentTint).border(1.dp, colors.accentBorder, TimeboxShapes.field),
                    )
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                        key(monthLength) {
                            TimeboxWheel(
                                label = "Day",
                                items = dayLabels,
                                selectedIndex = selected.dayOfMonth - 1,
                                tag = "wheelDatePicker.day",
                                modifier = Modifier.weight(1f),
                                wrap = true,
                                invalid = !valid,
                                jumpToken = jumpToken,
                                spokenValue = { "${it + 1}" },
                            ) { epochDay = wheelWithDay(selected, it + 1).toEpochDay() }
                        }
                        TimeboxWheel(
                            label = "Month",
                            items = shortMonths,
                            selectedIndex = selected.monthValue - 1,
                            tag = "wheelDatePicker.month",
                            modifier = Modifier.weight(1.25f),
                            wrap = true,
                            invalid = !valid,
                            jumpToken = jumpToken,
                            spokenValue = { fullMonths[it] },
                        ) { epochDay = wheelWithMonth(selected, it + 1).toEpochDay() }
                        TimeboxWheel(
                            label = "Year",
                            items = yearLabels,
                            selectedIndex = selected.year - yearRange.first,
                            tag = "wheelDatePicker.year",
                            modifier = Modifier.weight(1.2f),
                            wrap = false,
                            invalid = !valid,
                            jumpToken = jumpToken,
                        ) { epochDay = wheelWithYear(selected, yearRange.first + it).toEpochDay() }
                    }
                }
                Row(
                    Modifier.fillMaxWidth().padding(top = 6.dp).clearAndSetSemantics {},
                    horizontalArrangement = Arrangement.spacedBy(4.dp),
                ) {
                    Text("DAY", Modifier.weight(1f), style = TimeboxTheme.type.laneLabel, color = colors.onVariant, textAlign = TextAlign.Center)
                    Text("MONTH", Modifier.weight(1.25f), style = TimeboxTheme.type.laneLabel, color = colors.onVariant, textAlign = TextAlign.Center)
                    Text("YEAR", Modifier.weight(1.2f), style = TimeboxTheme.type.laneLabel, color = colors.onVariant, textAlign = TextAlign.Center)
                }
                if (blockedBy != null) {
                    Row(
                        Modifier.fillMaxWidth().padding(top = 10.dp).testTag("wheelDatePicker.error"),
                        horizontalArrangement = Arrangement.spacedBy(7.dp),
                        verticalAlignment = Alignment.Top,
                    ) {
                        Box(
                            Modifier.padding(top = 1.dp).size(15.dp).clip(CircleShape)
                                .border(1.3.dp, colors.error, CircleShape),
                            contentAlignment = Alignment.Center,
                        ) {
                            Text(
                                "!",
                                style = TimeboxTheme.type.monoSmall.copy(fontWeight = FontWeight.SemiBold),
                                color = colors.error,
                            )
                        }
                        Text(
                            wheelInvalidErrorLabel(blockedBy, locale),
                            style = TimeboxTheme.type.bodySmall,
                            color = colors.error,
                        )
                    }
                }
            }
            SheetFooter(
                lane = null,
                primary = if (blockedBy != null) {
                    SheetPrimary.Disabled(wheelInvalidButtonLabel(selected, blockedBy, locale))
                } else {
                    SheetPrimary.Action("Set ${wheelActionDateLabel(selected, locale)}") { onConfirm(selected) }
                },
                secondary = SheetSecondary.Cancel,
                onCancel = onDismiss,
                busy = false,
            )
        }
    }
}
