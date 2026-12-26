package com.timebox.android.ui.day

import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.onClick
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.timebox.android.data.Day
import com.timebox.android.data.Lane
import com.timebox.android.data.SLOT_MINUTES
import com.timebox.android.ui.durationShort
import com.timebox.android.ui.hhmm
import com.timebox.android.ui.theme.TimeboxTheme

/** Shorter stretches without an Actual Block are not worth an invitation to record time. */
internal const val MIN_UNTRACKED_GAP_MINUTES = 15

/** A stretch of a Day with no Actual Block, as minutes past midnight. */
internal data class UntrackedGap(val startMinute: Int, val endMinute: Int) {
    val minutes: Int get() = endMinute - startMinute
}

/**
 * The Day's Untracked Gaps: stretches of at least [MIN_UNTRACKED_GAP_MINUTES] after its first
 * Actual Block and before the latest Actual Block's end or, on Today, [nowMinute]. Future dates,
 * and the time before the first Actual Block, never have one.
 */
internal fun untrackedGaps(day: Day, nowMinute: Int?): List<UntrackedGap> {
    if (day.date > day.today) return emptyList()
    val blocks = day.lane(Lane.Actual)
        .map { it.startMinute to displayedBlockEndMinute(it, day, nowMinute) }
        .sortedBy { it.first }
    if (blocks.isEmpty()) return emptyList()
    val gaps = mutableListOf<UntrackedGap>()
    var cursor = blocks.first().first
    for ((start, end) in blocks) {
        if (start - cursor >= MIN_UNTRACKED_GAP_MINUTES) gaps += UntrackedGap(cursor, start)
        cursor = maxOf(cursor, end)
    }
    if (day.date == day.today && nowMinute != null && nowMinute - cursor >= MIN_UNTRACKED_GAP_MINUTES) {
        gaps += UntrackedGap(cursor, minOf(nowMinute, day.visibleEnd))
    }
    return gaps
}

/** Keep short gaps intact and cap longer drafts at the next block or now. */
internal fun UntrackedGap.draftAt(offsetMinutes: Float): UntrackedGap {
    val offset = if (minutes <= SLOT_MINUTES) 0 else {
        snapToBlockInteractionStep(offsetMinutes).coerceIn(0, minutes - BLOCK_INTERACTION_STEP_MINUTES)
    }
    val start = startMinute + offset
    return UntrackedGap(start, minOf(start + SLOT_MINUTES, endMinute))
}

@Composable
internal fun UntrackedGapRegion(
    gap: UntrackedGap,
    visibleStart: Int,
    slotHeight: Dp,
    onLog: (Int, Int) -> Unit,
    compact: Boolean,
) {
    val colors = TimeboxTheme.colors
    val top = slotHeight * ((gap.startMinute - visibleStart).toFloat() / SLOT_MINUTES)
    val height = slotHeight * (gap.minutes.toFloat() / SLOT_MINUTES)
    val callback = rememberUpdatedState(onLog)
    fun open(offset: Float) {
        val draft = gap.draftAt(offset)
        callback.value(draft.startMinute, draft.endMinute)
    }
    val short = gap.minutes <= SLOT_MINUTES
    Row(
        Modifier.offset(y = top).fillMaxWidth().height(height)
            .pointerInput(gap) {
                detectTapGestures { open(it.y / size.height * gap.minutes) }
            }
            .semantics(mergeDescendants = true) {
                role = Role.Button
                contentDescription = "Untracked, ${hhmm(gap.startMinute)} to ${hhmm(gap.endMinute)}"
                onClick("Log time") { open(0f); true }
            }
            .testTag("untracked-gap-${gap.startMinute}")
            .padding(horizontal = if (compact) 5.dp else 8.dp, vertical = if (short) 0.dp else 5.dp),
        verticalAlignment = if (short) Alignment.CenterVertically else Alignment.Top,
    ) {
        Text("${durationShort(gap.minutes)} untracked", color = colors.onVariant,
            fontSize = 11.sp, lineHeight = 15.sp, maxLines = if (compact && height >= 32.dp) 2 else 1,
            overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
        if (short) Text("Log", color = colors.actual, fontSize = 12.sp, fontWeight = FontWeight.SemiBold)
    }
}
