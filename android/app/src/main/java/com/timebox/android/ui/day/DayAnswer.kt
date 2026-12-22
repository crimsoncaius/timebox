package com.timebox.android.ui.day

import androidx.activity.compose.BackHandler
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.tween
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.ArrowBack
import androidx.compose.material.icons.automirrored.outlined.KeyboardArrowRight
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.composed
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.geometry.lerp
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.layout.boundsInRoot
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.*
import com.timebox.android.data.Lane
import com.timebox.android.data.TimeBlock
import com.timebox.android.ui.assistant.*
import com.timebox.android.ui.durationShort
import com.timebox.android.ui.hhmm
import com.timebox.android.ui.theme.TimeboxTheme
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.util.Locale
import java.util.UUID
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.coroutines.flow.first
import kotlin.math.roundToInt

internal data class AnswerRow(val target: ArrivalTarget, val range: String, val duration: String)

internal data class DayAnswer(
    val rows: List<AnswerRow>,
    val taskType: String? = null,
    val recurringNotMaterialized: Boolean = false,
) {
    val notes: List<String>
        get() = listOfNotNull(
            taskType?.trim()?.takeIf { it.isNotEmpty() }?.let { "Task Type: $it" },
            "Future recurring work isn’t included.".takeIf { recurringNotMaterialized },
        )

    val countLabel: String?
        get() = if (rows.size > 3) "${rows.size} blocks" else null
}

internal fun AssistantExchange.dayAnswer(): DayAnswer? {
    if (status != "Complete" || hasProposal || trackingResult != null || awaitingAnswer ||
        internalConversationId != null || taskCards.isNotEmpty() || selectedRange != null) return null
    val card = cards.singleOrNull() ?: return null
    if (card.blocks.isEmpty() || card.actualUnavailable != null || dayColumnDate(dayColumnIndex(card.date)) != card.date) return null
    val rows = card.blocks.map { block ->
        val start = block.start.atZone(card.zone)
        val end = block.end.atZone(card.zone)
        val minute = if (start.toLocalDate() < card.date) 0 else start.hour * 60 + start.minute
        val finish = if (end.toLocalDate() > card.date) 1440 else end.hour * 60 + end.minute
        val lane = if (block.lane == "planned") Lane.Planned else Lane.Actual
        val target = ArrivalTarget(block.blockId ?: return null, lane, card.date, minute, finish, block.title)
        val range = hhmm(minute) + "–" + if (block.running) "Now" else hhmm(finish)
        AnswerRow(target, range, durationShort(block.minutesInDate))
    }
    return DayAnswer(rows, card.filter?.trim()?.takeIf { it.isNotEmpty() }, card.future)
}

internal class AnswerVisit {
    var selected by mutableStateOf<AnswerRow?>(null)
    var origin: LandingTarget? = null
    var readingMinute: (() -> Int)? = null
    var blockBounds by mutableStateOf(Rect.Zero)
    var flight by mutableStateOf<Flight?>(null)
    class Flight(val row: AnswerRow, val from: Rect, val back: Boolean) {
        val progress = Animatable(0f)
    }
    var rowBounds by mutableStateOf(Rect.Zero)
}

internal val LocalAnswerVisit = compositionLocalOf<AnswerVisit?> { null }

internal fun Modifier.answerPageMotion() = composed {
    val visit = LocalAnswerVisit.current
    val flight = visit?.flight ?: return@composed this
    val origin = visit.origin ?: return@composed this
    val forward = flight.row.target.date.isAfter(origin.date) != flight.back
    graphicsLayer {
        val remaining = 1f - flight.progress.value
        translationX = (if (forward) 18.dp else (-18).dp).toPx() * remaining
        alpha = 1f - .45f * remaining
    }
}

internal fun Modifier.answerDestination(date: LocalDate, block: TimeBlock) = composed {
    val visit = LocalAnswerVisit.current ?: return@composed this
    val target = visit.selected?.target ?: return@composed this
    if (target.date != date || target.id != block.id || target.lane != block.lane ||
        target.start != block.startMinute) return@composed this
    onGloballyPositioned { visit.blockBounds = it.boundsInRoot() }
        .graphicsLayer { alpha = if (visit.flight != null) 0f else 1f }
        .border(2.dp, if (target.lane == Lane.Planned) TimeboxTheme.colors.planned else TimeboxTheme.colors.actual,
            RoundedCornerShape(8.dp))
}

private fun LocalDate.answerDate() = format(DateTimeFormatter.ofPattern("EEEE · d MMMM", Locale.ENGLISH))

@Composable
internal fun DayAnswerDock(
    exchange: AssistantExchange, answer: DayAnswer, visit: AnswerVisit, layout: ArrivalLayout,
    state: DayUiState, reduced: Boolean, onDate: (LocalDate) -> Unit, onDismiss: () -> Unit,
) {
    val colors = TimeboxTheme.colors
    val type = TimeboxTheme.type
    val rows = answer.rows
    val selected = visit.selected
    val date = rows.first().target.date
    val scroll = rememberScrollState()
    val origin = visit.origin?.date
    val crossDay = origin != null && origin != date
    fun land(target: LandingTarget) {
        layout.landing = target
        onDate(target.date)
    }
    fun back() {
        if (selected == null) return
        if (crossDay && !reduced && !visit.blockBounds.isEmpty && state.date == date && visit.flight == null) {
            visit.rowBounds = Rect.Zero
            visit.flight = AnswerVisit.Flight(selected, visit.blockBounds, true)
        } else visit.flight = null
        visit.selected = null
        visit.origin?.let { land(it) }
    }
    BackHandler(enabled = selected != null) { back() }
    if (selected != null) {
        LaunchedEffect(state.date) {
            if (state.date != date) onDismiss()
        }
        val label = if (origin != null && origin != date) {
            val weekday = origin.dayOfWeek.getDisplayName(java.time.format.TextStyle.FULL, Locale.ENGLISH)
            "Back to $weekday"
        } else "View answer"
        Surface(
            modifier = Modifier.padding(horizontal = 12.dp, vertical = 6.dp),
            shape = RoundedCornerShape(28.dp), color = colors.raised,
            border = BorderStroke(1.dp, colors.hairline), shadowElevation = 3.dp,
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                TextButton(
                    onClick = ::back, modifier = Modifier.weight(1f, fill = false).heightIn(min = 48.dp),
                    contentPadding = PaddingValues(horizontal = 16.dp, vertical = 8.dp),
                    colors = ButtonDefaults.textButtonColors(contentColor = colors.on),
                ) {
                    Icon(Icons.AutoMirrored.Outlined.ArrowBack, null, Modifier.size(18.dp))
                    Spacer(Modifier.width(8.dp))
                    Text(label, style = type.button)
                }
                VerticalDivider(Modifier.height(20.dp), color = colors.hairline)
                IconButton(onClick = onDismiss) {
                    Icon(Icons.Outlined.Close, "Dismiss answer", Modifier.size(18.dp), tint = colors.onVariant)
                }
            }
        }
        return
    }
    Surface(Modifier.widthIn(max = 560.dp).fillMaxWidth().padding(horizontal = 10.dp, vertical = 4.dp),
        shape = RoundedCornerShape(24.dp), color = colors.raised, contentColor = colors.on,
        border = BorderStroke(1.dp, colors.hairline), shadowElevation = 3.dp) {
        Column(Modifier.padding(horizontal = 16.dp).padding(bottom = 14.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(exchange.question, Modifier.weight(1f), style = type.bodySmall,
                    color = colors.onVariant, maxLines = 2, overflow = TextOverflow.Ellipsis)
                IconButton(onClick = onDismiss) { Icon(Icons.Outlined.Close, "Dismiss answer") }
            }
            val heading = when {
                date != state.date || date != state.today -> date.answerDate()
                rows.all { (it.target.end ?: 1440) <= 720 } -> "This morning"
                else -> "Today"
            }
            val notes = answer.notes
            Row(Modifier.fillMaxWidth().padding(bottom = if (notes.isEmpty()) 8.dp else 4.dp),
                verticalAlignment = Alignment.CenterVertically) {
                Text(heading, Modifier.weight(1f), style = type.sectionTitle)
                answer.countLabel?.let {
                    Text(it, style = type.bodySmall, color = colors.onVariant)
                }
            }
            if (notes.isNotEmpty()) {
                Column(Modifier.padding(bottom = 8.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                    notes.forEach { note ->
                        Text(note, style = type.bodySmall, color = colors.onVariant)
                    }
                }
            }
            Box(Modifier.fillMaxWidth()) {
                Column(Modifier.fillMaxWidth()
                    .heightIn(max = minOf(198.dp, LocalConfiguration.current.screenHeightDp.dp * .32f))
                    .verticalScroll(scroll), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    rows.forEach { row ->
                        val target = row.target
                        val planned = target.lane == Lane.Planned
                        var bounds by remember(row) { mutableStateOf(Rect.Zero) }
                        Surface(onClick = {
                            if (visit.flight != null) return@Surface
                            val minute = visit.readingMinute?.invoke() ?: 0
                            visit.origin = LandingTarget(UUID.randomUUID().toString(), state.date, minute)
                            visit.blockBounds = Rect.Zero
                            visit.selected = row
                            if (!reduced && date != state.date && !bounds.isEmpty)
                                visit.flight = AnswerVisit.Flight(row, bounds, false)
                            land(LandingTarget(UUID.randomUUID().toString(), date, target.start))
                        }, modifier = Modifier.fillMaxWidth().onGloballyPositioned {
                            bounds = it.boundsInRoot()
                            if (visit.flight?.row == row) visit.rowBounds = bounds
                        }.graphicsLayer { alpha = if (visit.flight?.row == row) 0f else 1f },
                            shape = RoundedCornerShape(12.dp),
                            color = if (planned) colors.plannedBlock else colors.actualBlock,
                            contentColor = if (planned) colors.planned else colors.actual,
                            border = BorderStroke(1.dp, if (planned) colors.plannedBorder else colors.actualBorder)) {
                            Row(Modifier.heightIn(min = 48.dp).padding(horizontal = 10.dp, vertical = 8.dp),
                                horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                                Text(row.range, style = type.bodySmall)
                                Text(target.name, Modifier.weight(1f), style = type.button, maxLines = 2, overflow = TextOverflow.Ellipsis)
                                Text(row.duration, style = type.label)
                                Icon(Icons.AutoMirrored.Outlined.KeyboardArrowRight, null, Modifier.size(16.dp))
                            }
                        }
                    }
                    if (exchange.answer.isNotBlank()) AssistantMarkdown(exchange.answer)
                }
                if (scroll.canScrollForward) {
                    Box(Modifier.align(Alignment.BottomCenter).fillMaxWidth().height(28.dp)
                        .background(Brush.verticalGradient(listOf(Color.Transparent, colors.raised))))
                }
            }
        }
    }
}

/** Draw above the dock and the scrolling column. Wait for the new day to lay out before moving. */
@Composable
internal fun AnswerFlight(visit: AnswerVisit) {
    val flight = visit.flight ?: return
    val progress = flight.progress
    fun destination() = if (flight.back) visit.rowBounds else visit.blockBounds
    LaunchedEffect(flight) {
        val ready = withTimeoutOrNull(650) { snapshotFlow { destination() }.first { !it.isEmpty } }
        if (ready != null) {
            withFrameNanos { }
            progress.animateTo(1f, tween(410))
        }
        if (visit.flight === flight) visit.flight = null
    }
    val colors = TimeboxTheme.colors
    val planned = flight.row.target.lane == Lane.Planned
    val rect = lerp(flight.from, destination().takeUnless { it.isEmpty } ?: flight.from, progress.value)
    val density = LocalDensity.current
    Surface(Modifier.offset { IntOffset(rect.left.roundToInt(), rect.top.roundToInt()) }
        .size(with(density) { rect.width.toDp() }, with(density) { rect.height.toDp() })
        .clearAndSetSemantics {}, shape = RoundedCornerShape(10.dp),
        color = if (planned) colors.plannedBlock else colors.actualBlock,
        contentColor = if (planned) colors.planned else colors.actual,
        border = BorderStroke(1.dp, if (planned) colors.plannedBorder else colors.actualBorder),
        shadowElevation = 4.dp) {
        Box(Modifier.padding(horizontal = 10.dp), contentAlignment = Alignment.CenterStart) {
            Text(flight.row.target.name, style = TimeboxTheme.type.button, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
    }
}
