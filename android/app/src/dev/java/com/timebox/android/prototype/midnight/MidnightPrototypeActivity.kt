package com.timebox.android.prototype.midnight

// PROTOTYPE (#142), throwaway, Dev flavor only. Launch with
//   agent-device open com.timebox.android.issue353.dev --activity com.timebox.android.prototype.midnight.MidnightPrototypeActivity
// or from the launcher icon "Timebox #142". Three ways for Day to cross midnight, switched with the bottom pill:
//   A  Continuous: one vertical scroll of real time across three dates; the date header follows the scroll.
//   B  Pages + peeks: today's swipe pager, each page shows 3h of the neighbouring dates; pulling past an edge
//      turns the page and keeps the same instant under your finger.
//   C  Night-owl: each Day page runs 04:00 → 04:00.
// "One block / Split" changes how a block that crosses midnight is drawn. Tap a block to see its whole record.
// In A: long-press a Planned Block to move it, or tap it and drag its top/bottom handle to resize; the timeline
// auto-scrolls at the edges so a block can be carried across midnight. Swipe sideways to jump 24h (same clock time).

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutVertically
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.ScrollState
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.foundation.gestures.detectDragGesturesAfterLongPress
import androidx.compose.foundation.gestures.scrollBy
import androidx.compose.foundation.gestures.detectHorizontalDragGestures
import androidx.compose.foundation.gestures.detectVerticalDragGestures
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.tween
import kotlinx.coroutines.delay
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.ui.input.pointer.PointerEventPass
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.timebox.android.ui.theme.TimeboxDimens
import com.timebox.android.ui.theme.TimeboxShapes
import com.timebox.android.ui.theme.TimeboxTheme
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import java.time.Instant
import java.time.LocalDate
import java.time.temporal.ChronoUnit
import kotlin.math.abs

class MidnightPrototypeActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val variant = intent.getStringExtra("variant")?.takeIf { it in listOf("A", "B", "C") } ?: "A"
        val scenario = intent.getStringExtra("scenario")?.takeIf { k -> scenarios.any { it.key == k } } ?: "ordinary"
        val split = intent.getStringExtra("blocks") == "split"
        val shift = intent.getIntExtra("shift", 0)
        setContent { TimeboxTheme { MidnightPrototype(variant, scenario, split, shift) } }
    }
}

private const val DPM = 1.6f // dp per minute: production's 48dp per 30-minute slot
private val GUTTER = TimeboxDimens.gutterWidth
private val VARIANTS = listOf("A" to "Continuous timeline", "B" to "Day pages + edge peeks", "C" to "Night-owl Day 04:00→04:00")

private data class Mark(val y: Float, val label: String, val strong: Boolean = false)
private enum class BandKind { Peek, Tail, Gap, Repeat }
private data class Band(val y1: Float, val y2: Float, val kind: BandKind, val label: String, val atEnd: Boolean = false, val action: (() -> Unit)? = null)
private data class ViewArgs(val sc: Scenario, val now: Instant, val split: Boolean, val selected: String?, val onSelect: (String) -> Unit, val editor: Editor? = null)

private enum class DragMode { Move, Start, End }
private data class Drag(val block: Block, val mode: DragMode, val deltaPx: Float, val pointerY: Float)
private fun snap(t: Instant): Instant = Instant.ofEpochSecond(Math.round(t.epochSecond / 900.0) * 900)

/** In-memory editing for concept A. Writes go to the prototype's block list only. */
private class Editor(val pxPerMin: Float) {
    val drag = mutableStateOf<Drag?>(null)
    var blocks: List<Block> = emptyList()
    var onCommit: (Block) -> Unit = {}
    var onReject: (String) -> Unit = {}
    val draggingId get() = drag.value?.block?.id
    fun start(b: Block, mode: DragMode, pointerY: Float) { drag.value = Drag(b, mode, 0f, pointerY) }
    fun move(dy: Float) { drag.value = drag.value?.let { it.copy(deltaPx = it.deltaPx + dy, pointerY = it.pointerY + dy) } }
    fun preview(): Block? = drag.value?.let { d ->
        val b = d.block; val end = b.end ?: return@let null
        val shift = (d.deltaPx / pxPerMin * 60).toLong()
        val min = 15L * 60
        when (d.mode) {
            DragMode.Move -> snap(b.start.plusSeconds(shift)).let { s -> b.copy(start = s, end = s.plusSeconds(end.epochSecond - b.start.epochSecond)) }
            DragMode.End -> b.copy(end = maxOf(snap(end.plusSeconds(shift)), b.start.plusSeconds(min)))
            DragMode.Start -> b.copy(start = minOf(snap(b.start.plusSeconds(shift)), end.minusSeconds(min)))
        }
    }
    fun conflict(p: Block): Block? = blocks.firstOrNull { it.lane == PLane.Planned && it.id != p.id && it.end != null && it.start < p.end!! && it.end > p.start }
    fun end() {
        val p = preview(); drag.value = null
        if (p == null) return
        conflict(p)?.let { onReject("Overlaps ${it.name} · not saved"); return }
        onCommit(p)
    }
    fun cancel() { drag.value = null }
}

// ---------------- shared lanes: each variant owns its axis, window and navigation ----------------
@Composable
private fun Lanes(
    args: ViewArgs, from: Instant, to: Instant, y: (Instant) -> Float, height: Float, marks: List<Mark>, cuts: List<Instant>,
    refDate: LocalDate, bands: List<Band> = emptyList(), dstLines: List<Pair<Float, String>> = emptyList(),
    divider: @Composable (Instant) -> Unit,
) {
    val c = TimeboxTheme.colors
    Box(Modifier.fillMaxWidth().height(height.dp)) {
        marks.forEach { m ->
            Text(m.label, style = TimeboxTheme.type.gutter, color = if (m.strong) c.on else c.timelineLabel,
                fontWeight = if (m.strong) FontWeight.SemiBold else null, textAlign = TextAlign.End, maxLines = 1,
                modifier = Modifier.width(GUTTER - TimeboxDimens.gutterLabelGap).offset(y = (m.y - 7).dp))
        }
        Row(Modifier.fillMaxSize().padding(start = GUTTER), horizontalArrangement = Arrangement.spacedBy(TimeboxDimens.laneGap)) {
            PLane.entries.forEach { lane ->
                Box(Modifier.weight(1f).fillMaxHeight().background(if (lane == PLane.Planned) c.plannedSurface else c.actualSurface)) {
                    marks.forEach { m -> Box(Modifier.fillMaxWidth().offset(y = m.y.dp).height(1.dp).background(if (m.strong) c.on else c.gridSoft)) }
                    args.sc.blocks.filter { it.lane == lane }.forEach { b -> BlockSegments(args, b, from, to, y, cuts, refDate) }
                    if (lane == PLane.Planned) args.editor?.let { ed -> ed.preview()?.let { GhostBlock(it, ed.conflict(it), y, refDate) } }
                }
            }
        }
        bands.forEach { band -> BandView(band) }
        cuts.filter { it > from && it < to }.forEach { m ->
            Box(Modifier.fillMaxWidth().offset(y = y(m).dp - 1.dp).height(2.dp).background(c.on))
            Box(Modifier.offset(x = GUTTER + 4.dp, y = y(m).dp + 4.dp)) { divider(m) }
        }
        dstLines.forEach { (ly, label) ->
            Box(Modifier.fillMaxWidth().padding(start = GUTTER).offset(y = ly.dp).height(1.dp).drawBehind {
                drawLine(c.warn, Offset(0f, 0f), Offset(size.width, 0f), 2f, pathEffect = PathEffect.dashPathEffect(floatArrayOf(10f, 8f)))
            })
            Text(label, style = TimeboxTheme.type.bodySmall.copy(fontSize = 10.sp), color = c.warn, modifier = Modifier.align(Alignment.TopEnd)
                .offset(y = ly.dp + 3.dp).background(c.bg, RoundedCornerShape(6.dp)).border(1.dp, c.warn, RoundedCornerShape(6.dp)).padding(horizontal = 6.dp, vertical = 2.dp))
        }
        if (args.now in from..to) {
            val ny = y(args.now)
            Box(Modifier.fillMaxWidth().padding(start = GUTTER).offset(y = ny.dp - 1.dp).height(2.dp).background(c.now))
            Box(Modifier.offset(x = GUTTER - 5.dp, y = ny.dp - 5.dp).size(10.dp).background(c.now, CircleShape))
            Text(clock(args.now), style = TimeboxTheme.type.bodySmall.copy(fontSize = 10.sp), color = c.now,
                modifier = Modifier.align(Alignment.TopEnd).offset(y = ny.dp - 16.dp).background(c.bg).padding(horizontal = 4.dp))
        }
    }
}

@Composable
private fun BlockSegments(args: ViewArgs, b: Block, from: Instant, to: Instant, y: (Instant) -> Float, cuts: List<Instant>, refDate: LocalDate) {
    val c = TimeboxTheme.colors
    val s = b.start; val e = endOf(b, args.now)
    if (e <= from || s >= to) return
    val crossing = midnightsBetween(s, e).isNotEmpty()
    val edges = if (args.split) listOf(s) + cuts.filter { it > s && it < e } + listOf(e) else listOf(s, e)
    val whole = minutesBetween(s, e)
    val laneColor = if (b.lane == PLane.Planned) c.planned else c.actual
    val selected = args.selected == b.id
    val editor = args.editor?.takeIf { b.lane == PLane.Planned && b.end != null }
    val density = LocalDensity.current
    for (i in 0 until edges.size - 1) {
        val segS = edges[i]; val segE = edges[i + 1]
        if (segE <= from || segS >= to) continue
        val first = i == 0; val last = i == edges.size - 2
        val top = y(maxOf(segS, from)) + if (args.split && !first) 2f else 0f
        val bottom = y(minOf(segE, to)) - if (args.split && !last) 2f else 0f
        val h = maxOf(bottom - top, 4f)
        val shape = RoundedCornerShape(
            topStart = if (args.split && !first) 0.dp else 6.dp, topEnd = if (args.split && !first) 0.dp else 6.dp,
            bottomStart = if (args.split && !last) 0.dp else 6.dp, bottomEnd = if (args.split && !last) 0.dp else 6.dp,
        )
        Row(
            Modifier.fillMaxWidth().offset(y = top.dp).height(h.dp).padding(horizontal = 2.dp).clip(shape)
                .background(if (b.lane == PLane.Planned) c.plannedBlock else c.actualBlock)
                .border(if (selected) 2.dp else 1.dp, if (selected) laneColor else if (b.lane == PLane.Planned) c.plannedBorder else c.actualBorder, shape)
                .drawBehind {
                    if (args.split && !first) drawLine(laneColor, Offset(0f, 0f), Offset(size.width, 0f), 3f, pathEffect = PathEffect.dashPathEffect(floatArrayOf(8f, 6f)))
                    if (args.split && !last) drawLine(laneColor, Offset(0f, size.height), Offset(size.width, size.height), 3f, pathEffect = PathEffect.dashPathEffect(floatArrayOf(8f, 6f)))
                }
                .clickable { args.onSelect(b.id) }
                .then(if (editor == null) Modifier else Modifier.pointerInput(b.id, b.start, b.end, i) {
                    val topPx = with(density) { top.dp.toPx() }
                    detectDragGesturesAfterLongPress(
                        onDragStart = { o -> editor.start(b, DragMode.Move, topPx + o.y) },
                        onDrag = { change, amount -> change.consume(); editor.move(amount.y) },
                        onDragEnd = { editor.end() }, onDragCancel = { editor.cancel() },
                    )
                })
                .alpha(if (editor?.draggingId == b.id) 0.3f else 1f),
        ) {
            Box(Modifier.width(3.dp).fillMaxHeight().background(laneColor))
            if (h >= 22f) Column(Modifier.padding(start = 7.dp, end = 4.dp, top = 3.dp).fillMaxSize()) {
                val small = TimeboxTheme.type.bodySmall.copy(fontSize = 11.sp, lineHeight = 14.sp)
                if (args.split && !first && h > 56f) Text("↑ from ${s.date().weekday()} ${clock(s)}", style = small.copy(fontSize = 10.sp), color = c.onVariant, maxLines = 1)
                Row(verticalAlignment = Alignment.Top) {
                    Text(b.name, style = TimeboxTheme.type.blockTitle, color = c.on, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
                    Text(dur(if (args.split && crossing) minutesBetween(segS, segE) else whole), style = small, color = laneColor, maxLines = 1)
                }
                if (h >= 38f) Text(
                    when {
                        b.end == null -> "● Recording since ${stamp(s, refDate)}"
                        else -> "${stamp(s, refDate)} – ${if (e.date() == s.date()) clock(e) else stamp(e, refDate)}"
                    } + if (args.split && crossing && !(first && last)) " · of ${dur(whole)}" else "",
                    style = small, color = if (b.end == null) c.actual else c.onVariant, maxLines = 1, overflow = TextOverflow.Ellipsis,
                )
                if (!args.split && crossing && h >= 56f) Text(
                    (listOf(s.date()) + midnightsBetween(s, e).map { it.date() }).joinToString(" · ") { d -> "${dur(overlap(b, midnight(d), midnight(d.plusDays(1)), args.now))} ${d.weekday()}" },
                    style = small, color = c.onVariant, maxLines = 1,
                )
                val change = if (b.end == null) null else clockChange(if (args.split) segS else s, if (args.split) segE else e, short = true)
                if (change != null && h >= 70f) Text("⚠ $change", style = small, color = c.warn, maxLines = 1, overflow = TextOverflow.Ellipsis)
                if (args.split && !last && h > 56f) {
                    Spacer(Modifier.weight(1f))
                    Text("continues ↓ ${if (b.end == null) "now" else stamp(e, refDate)}", style = small.copy(fontSize = 10.sp), color = c.onVariant, maxLines = 1, modifier = Modifier.padding(bottom = 3.dp))
                }
            }
        }
        // Resize handles appear on the selected block's outer ends, like production's grooves.
        // Stay composed while dragging: removing the node would cancel the gesture without an end callback.
        if (editor != null && selected) {
            listOfNotNull(if (first) DragMode.Start to top else null, if (last) DragMode.End to (bottom - 22f) else null).forEach { (mode, hy) ->
                Box(Modifier.fillMaxWidth().offset(y = hy.dp).height(22.dp).pointerInput(b.id, b.start, b.end, mode) {
                    val hPx = with(density) { hy.dp.toPx() }
                    detectVerticalDragGestures(
                        onDragStart = { o -> editor.start(b, mode, hPx + o.y) },
                        onVerticalDrag = { change, dy -> change.consume(); editor.move(dy) },
                        onDragEnd = { editor.end() }, onDragCancel = { editor.cancel() },
                    )
                }, contentAlignment = if (mode == DragMode.Start) Alignment.TopCenter else Alignment.BottomCenter) {
                    if (editor.draggingId != b.id) Box(Modifier.padding(vertical = 4.dp).size(width = 28.dp, height = 4.dp).background(laneColor, TimeboxShapes.chip))
                }
            }
        }
    }
}

@Composable
private fun GhostBlock(p: Block, conflict: Block?, y: (Instant) -> Float, refDate: LocalDate) {
    val c = TimeboxTheme.colors
    val e = p.end ?: return
    val edge = if (conflict != null) c.error else c.accent
    val dates = listOf(p.start.date()) + midnightsBetween(p.start, e).map { it.date() }
    Column(
        Modifier.fillMaxWidth().offset(y = y(p.start).dp).height(maxOf(y(e) - y(p.start), 20f).dp).padding(horizontal = 2.dp)
            .background(c.plannedBlock.copy(alpha = 0.92f), TimeboxShapes.block).border(2.dp, edge, TimeboxShapes.block).padding(horizontal = 8.dp, vertical = 3.dp),
    ) {
        val small = TimeboxTheme.type.bodySmall.copy(fontSize = 11.sp, lineHeight = 14.sp)
        Text(p.name, style = TimeboxTheme.type.blockTitle, color = c.on, maxLines = 1)
        Text("${stamp(p.start, refDate)} → ${stamp(e, refDate)} · ${span(p.start, e, short = true)}", style = small, color = edge, maxLines = 1)
        if (dates.size > 1) Text(dates.joinToString(" · ") { d -> "${dur(overlap(p, midnight(d), midnight(d.plusDays(1)), e))} ${d.weekday()}" }, style = small, color = c.onVariant, maxLines = 1)
        if (conflict != null) Text("Overlaps ${conflict.name}", style = small, color = c.error, maxLines = 1)
    }
}

@Composable
private fun BandView(band: Band) {
    val c = TimeboxTheme.colors
    val top = minOf(band.y1, band.y2); val h = maxOf(abs(band.y2 - band.y1), 2f)
    Box(
        Modifier.fillMaxWidth().padding(start = GUTTER).offset(y = top.dp).height(h.dp).clipToBounds().then(
            when (band.kind) {
                BandKind.Peek -> Modifier.background(c.bg.copy(alpha = 0.6f))
                BandKind.Tail -> Modifier.hatch(c.onVariant.copy(alpha = 0.12f), 24f)
                BandKind.Gap, BandKind.Repeat -> Modifier.hatch(c.warn.copy(alpha = 0.28f), 14f)
            },
        ),
    ) {
        val align = if (band.atEnd) Alignment.BottomEnd else Alignment.TopEnd
        if (band.action != null) {
            OutlinedButton(onClick = band.action, modifier = Modifier.align(align).padding(8.dp), shape = TimeboxShapes.chip,
                colors = ButtonDefaults.outlinedButtonColors(containerColor = c.bg)) { Text(band.label, style = TimeboxTheme.type.label) }
        } else {
            val warn = band.kind == BandKind.Gap || band.kind == BandKind.Repeat
            Text(band.label, style = TimeboxTheme.type.bodySmall.copy(fontSize = 10.sp, lineHeight = 13.sp), color = if (warn) c.warn else c.onVariant,
                modifier = Modifier.align(align).padding(start = 40.dp, top = if (warn) 0.dp else 28.dp).background(c.bg, RoundedCornerShape(6.dp))
                    .then(if (warn) Modifier.border(1.dp, c.warn, RoundedCornerShape(6.dp)) else Modifier).padding(horizontal = 6.dp, vertical = 2.dp))
        }
    }
}

private fun Modifier.hatch(color: Color, gap: Float) = drawBehind {
    var x = -size.height
    while (x < size.width) { drawLine(color, Offset(x, size.height), Offset(x + size.height, 0f), 2f); x += gap }
}

@Composable
private fun Chip(text: String, dark: Boolean = true) {
    val c = TimeboxTheme.colors
    Text(text, style = TimeboxTheme.type.label.copy(fontSize = 11.sp), fontWeight = FontWeight.SemiBold, maxLines = 1,
        color = if (dark) c.bg else c.onVariant,
        modifier = Modifier.background(if (dark) c.on else c.bg, TimeboxShapes.chip).padding(horizontal = 8.dp, vertical = 2.dp))
}

@Composable
private fun LaneHeads(planned: Double, actual: Double) {
    val c = TimeboxTheme.colors
    Row(Modifier.fillMaxWidth().padding(start = GUTTER, top = 6.dp, bottom = 4.dp), horizontalArrangement = Arrangement.spacedBy(TimeboxDimens.laneGap)) {
        Text("PLANNED" + if (planned > 0) " ${dur(planned).uppercase()}" else "", style = TimeboxTheme.type.laneLabel, color = c.planned, modifier = Modifier.weight(1f))
        Text("ACTUAL" + if (actual > 0) " ${dur(actual).uppercase()}" else "", style = TimeboxTheme.type.laneLabel, color = c.actual, modifier = Modifier.weight(1f))
    }
}

@Composable
private fun DayHeader(kicker: (LocalDate) -> String, date: LocalDate, actions: @Composable RowScope.() -> Unit) {
    val c = TimeboxTheme.colors
    Row(Modifier.fillMaxWidth().padding(top = 8.dp), verticalAlignment = Alignment.Bottom) {
        AnimatedContent(date, label = "date", transitionSpec = {
            val dir = if (targetState > initialState) 1 else -1
            (slideInVertically { it * dir / 2 } + fadeIn()) togetherWith (slideOutVertically { -it * dir / 2 } + fadeOut())
        }, modifier = Modifier.weight(1f)) { d ->
            Column {
                Text(kicker(d).uppercase(), style = TimeboxTheme.type.kicker, color = c.onVariant, maxLines = 1)
                Text(d.long(), style = TimeboxTheme.type.screenTitle, color = c.on, maxLines = 1)
            }
        }
        actions()
    }
}

private fun elapsedMarks(from: Instant, to: Instant, y: (Instant) -> Float): List<Mark> {
    val out = mutableListOf<Mark>()
    var t = from.truncatedTo(ChronoUnit.HOURS).let { if (it < from) it.plusSeconds(3600) else it }
    while (t <= to) {
        val label = clock(t)
        out += Mark(y(t), label, label == "00:00")
        t = t.plusSeconds(3600)
    }
    return out
}

private suspend fun ScrollState.center(px: Float, viewport: Int) = scrollTo((px - viewport / 2f).toInt().coerceIn(0, maxValue))

// ---------------- A: continuous timeline ----------------
@Composable
private fun ContinuousView(base: ViewArgs, onCommit: (Block) -> Unit, onReject: (String) -> Unit) {
    val sc = base.sc; val now = base.now; val c = TimeboxTheme.colors
    val from = midnight(sc.focus.minusDays(3)); val to = midnight(sc.focus.plusDays(4))
    val y = { t: Instant -> (minutesBetween(from, t) * DPM).toFloat() }
    val density = LocalDensity.current
    val pxPerMin = with(density) { DPM.dp.toPx() }
    val scroll = rememberScrollState()
    val scope = rememberCoroutineScope()
    val haptic = LocalHapticFeedback.current
    var viewport by remember { mutableIntStateOf(0) }
    val editor = remember { Editor(pxPerMin) }
    editor.blocks = sc.blocks; editor.onCommit = onCommit; editor.onReject = onReject
    val args = base.copy(editor = editor)
    LaunchedEffect(sc.key, viewport > 0) { if (viewport > 0) scroll.center(y(now) * density.density, viewport) }
    fun instantAt(px: Float): Instant = from.plusSeconds((px / pxPerMin * 60).toLong())
    // The reading line sits 30% down the viewport. The header, lane totals and the sideways swipe all use it,
    // so "next day" lands with the header on the date you asked for.
    val readingLine = 0.3f
    val anchor = instantAt(scroll.value + viewport * readingLine).coerceIn(from, to.minusSeconds(60))
    val current = anchor.date()
    val totals = dateTotals(sc.blocks, current, now)

    // Carrying a block near the top or bottom edge scrolls the timeline, and the block moves with it.
    val dragging = editor.drag.value != null
    LaunchedEffect(dragging) {
        val edge = with(density) { 88.dp.toPx() }; val max = with(density) { 14.dp.toPx() }
        while (editor.drag.value != null) {
            val vy = editor.drag.value!!.pointerY - scroll.value
            val speed = when {
                vy < edge -> -max * (1f - vy / edge).coerceIn(0f, 1f)
                vy > viewport - edge -> max * (1f - (viewport - vy) / edge).coerceIn(0f, 1f)
                else -> 0f
            }
            if (speed != 0f) { val used = scroll.scrollBy(speed); if (used != 0f) editor.move(used) }
            delay(16)
        }
    }
    // A tick each time the carried block starts or stops crossing a midnight.
    val preview = editor.preview()
    val crossing = preview?.let { p -> midnightsBetween(p.start, p.end!!).map { it.epochSecond } }
    LaunchedEffect(crossing) { if (dragging) haptic.performHapticFeedback(HapticFeedbackType.TextHandleMove) }

    // Sideways swipe = same clock time on the neighbouring date. The timeline scrolls; nothing pages.
    var swipeDx by remember { mutableFloatStateOf(0f) }
    val jumpThreshold = with(density) { 96.dp.toPx() }
    fun jumpTarget(dir: Long): SameClock = sameClock(anchor, dir)
    fun jump(dir: Long) {
        val target = jumpTarget(dir)
        if (target.skipped || target.repeated) onReject(target.label())
        val t = target.at.coerceIn(from, to)
        scope.launch { scroll.animateScrollTo((y(t) * density.density - viewport * readingLine).toInt(), tween(420, easing = FastOutSlowInEasing)) }
    }
    Column(Modifier.fillMaxSize()) {
        DayHeader({ d -> "${relative(d, now.date())} · at ${clock(anchor)}" }, current) {
            TextButton(onClick = { jump(-1) }) { Text("‹", fontSize = 22.sp) }
            TextButton(onClick = { scope.launch { scroll.animateScrollTo((y(now) * density.density - viewport / 2f).toInt()) } }) { Text("Now") }
            TextButton(onClick = { jump(1) }) { Text("›", fontSize = 22.sp) }
        }
        LaneHeads(totals.planned, totals.actual)
        HorizontalDivider(color = c.hairline)
        Box(Modifier.weight(1f).onSizeChanged { viewport = it.height }.pointerInput(sc.key) {
            detectHorizontalDragGestures(
                onDragEnd = { if (swipeDx < -jumpThreshold) jump(1) else if (swipeDx > jumpThreshold) jump(-1); swipeDx = 0f },
                onDragCancel = { swipeDx = 0f },
            ) { change, dx -> change.consume(); swipeDx += dx }
        }) {
            Column(Modifier.graphicsLayer { translationX = swipeDx * 0.3f }.verticalScroll(scroll, enabled = !dragging)) {
                Lanes(args, from, to, y, y(to), elapsedMarks(from, to, y), midnightsBetween(from, to), current,
                    dstLines = transitions(from, to).map { y(it.at) to dstLabel(it) }) { m ->
                    val ended = m.date().minusDays(1); val t = dateTotals(sc.blocks, ended, now)
                    Column(verticalArrangement = Arrangement.spacedBy(3.dp)) {
                        Chip(m.date().long() + if (m.date() == now.date()) " · Today" else "")
                        Chip("${ended.weekday()} total · P ${dur(t.planned)} · A ${dur(t.actual)}", dark = false)
                    }
                }
                Spacer(Modifier.height(120.dp))
            }
            // Readout beside the finger: the time being set stays visible however tall the block is.
            editor.drag.value?.let { d ->
                val p = preview ?: return@let
                val pe = p.end!!
                val conflict = editor.conflict(p)
                val dates = listOf(p.start.date()) + midnightsBetween(p.start, pe).map { it.date() }
                val head = when (d.mode) {
                    DragMode.End -> "Ends ${pe.date().weekday()} ${clock(pe)}"
                    DragMode.Start -> "Starts ${p.start.date().weekday()} ${clock(p.start)}"
                    DragMode.Move -> "${p.start.date().weekday()} ${clock(p.start)} → ${if (pe.date() == p.start.date()) "" else pe.date().weekday() + " "}${clock(pe)}"
                }
                val detail = conflict?.let { "Overlaps ${it.name}" } ?: (dur(minutesBetween(p.start, pe)) +
                    if (dates.size > 1) " · " + dates.joinToString(" · ") { dd -> "${dd.weekday()} ${dur(overlap(p, midnight(dd), midnight(dd.plusDays(1)), pe))}" } else "")
                val vy = with(density) { (d.pointerY - scroll.value).toDp() }
                Column(Modifier.align(Alignment.TopEnd).offset(y = (vy - 76.dp).coerceIn(0.dp, with(density) { viewport.toDp() } - 64.dp))
                    .background(c.inverseSurface, RoundedCornerShape(12.dp)).padding(horizontal = 12.dp, vertical = 6.dp)) {
                    Text(head, style = TimeboxTheme.type.sectionTitle.copy(fontSize = 17.sp), color = c.inverseOnSurface, maxLines = 1)
                    Text(detail, style = TimeboxTheme.type.label, color = if (conflict != null) c.errorContainer else c.inverseOnSurface.copy(alpha = 0.8f), maxLines = 1)
                    if (conflict == null) clockChange(p.start, pe)?.let { Text("${it.replaceFirstChar { ch -> ch.uppercase() }} · length is real time", style = TimeboxTheme.type.label, color = Color(0xFFF0B86B) /* dark-theme warn, on the inverse pill */, maxLines = 1) }
                }
            }
            if (viewport > 0) Box(Modifier.offset(x = 2.dp, y = with(density) { (viewport * readingLine).toDp() } - 4.dp).size(width = 6.dp, height = 8.dp)
                .background(c.onVariant.copy(alpha = 0.55f), RoundedCornerShape(topEnd = 4.dp, bottomEnd = 4.dp)))
            if (abs(swipeDx) > 16f) {
                val t = jumpTarget(if (swipeDx < 0) 1 else -1)
                Text((if (abs(swipeDx) > jumpThreshold) "Release: " else "") + t.label(),
                    style = TimeboxTheme.type.label, color = c.inverseOnSurface,
                    modifier = Modifier.align(if (swipeDx < 0) Alignment.CenterEnd else Alignment.CenterStart)
                        .background(c.inverseSurface, TimeboxShapes.chip).padding(horizontal = 12.dp, vertical = 8.dp))
            }
        }
    }
}

// ---------------- B: Day pages with edge peeks (wall-clock grid, like production) ----------------
private const val PEEK = 180
@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun PagedView(args: ViewArgs) {
    val sc = args.sc; val now = args.now; val c = TimeboxTheme.colors
    val dates = remember(sc.key) { (-3..3).map { sc.focus.plusDays(it.toLong()) } }
    val pager = rememberPagerState(initialPage = 3) { dates.size }
    val scrolls = remember(sc.key) { List(dates.size) { ScrollState(0) } }
    val density = LocalDensity.current
    val pxPerMin = with(density) { DPM.dp.toPx() }
    val scope = rememberCoroutineScope()
    var viewport by remember { mutableIntStateOf(0) }
    var anchoring by remember { mutableStateOf(false) }
    var pull by remember { mutableFloatStateOf(0f) }
    fun wall(d: LocalDate, t: Instant): Double {
        val z = t.atZone(ZONE)
        return ChronoUnit.DAYS.between(d, z.toLocalDate()) * 1440.0 + z.hour * 60 + z.minute + z.second / 60.0
    }
    fun yOf(d: LocalDate) = { t: Instant -> ((wall(d, t) + PEEK) * DPM).toFloat() }
    LaunchedEffect(sc.key, viewport > 0) {
        if (viewport == 0) return@LaunchedEffect
        val target = yOf(sc.focus)(now) * density.density - viewport / 2f
        scrolls.forEach { it.scrollTo(target.toInt().coerceIn(0, it.maxValue)) }
    }
    // Production mirrors the vertical position onto neighbouring pages so a swipe keeps the same wall-clock time.
    LaunchedEffect(pager.currentPage, sc.key) {
        snapshotFlow { scrolls[pager.currentPage].value }.collect { v ->
            if (!anchoring) listOf(pager.currentPage - 1, pager.currentPage + 1).filter { it in dates.indices }.forEach { scrolls[it].scrollTo(v) }
        }
    }
    fun turn(to: Int) {
        if (to !in dates.indices) return
        scope.launch {
            val cur = pager.currentPage
            anchoring = true
            val offset = viewport * 0.35f
            val instant = zoned(dates[cur], ((scrolls[cur].value + offset) / pxPerMin - PEEK).toDouble())
            scrolls[to].scrollTo((yOf(dates[to])(instant) * density.density - offset).toInt())
            pull = 0f
            // Let the pager finish settling from the lifted finger, or it cancels this animation.
            kotlinx.coroutines.delay(32)
            snapshotFlow { pager.isScrollInProgress }.first { !it }
            pager.animateScrollToPage(to)
            anchoring = false
        }
    }
    val date = dates[pager.currentPage]
    val today = now.date()
    val totals = dateTotals(sc.blocks, date, now)
    val pullThreshold = with(density) { 140.dp.toPx() }
    Column(Modifier.fillMaxSize()) {
        DayHeader({ relative(date, today) + if (totals.length != 1440.0) " · ${dur(totals.length)} day" else "" }, date) {
            TextButton(onClick = { scope.launch { pager.animateScrollToPage(pager.currentPage - 1) } }) { Text("‹", fontSize = 22.sp) }
            TextButton(onClick = { scope.launch { pager.animateScrollToPage(pager.currentPage + 1) } }) { Text("›", fontSize = 22.sp) }
        }
        if (date != today && today in dates) Text(
            "Now is ${today.weekday()} ${clock(now)} · Go to Today", style = TimeboxTheme.type.label, color = c.accent,
            modifier = Modifier.padding(top = 2.dp).clickable { scope.launch { pager.animateScrollToPage(dates.indexOf(today)) } },
        )
        LaneHeads(totals.planned, totals.actual)
        HorizontalDivider(color = c.hairline)
        Box(Modifier.weight(1f).onSizeChanged { viewport = it.height }) {
            HorizontalPager(pager, beyondViewportPageCount = 1, modifier = Modifier.fillMaxSize()) { page ->
                val d = dates[page]; val prev = d.minusDays(1); val next = d.plusDays(1)
                val y = yOf(d)
                val from = zoned(prev, 1440.0 - PEEK); val to = zoned(next, PEEK.toDouble())
                val height = (1440 + 2 * PEEK) * DPM
                val marks = (-PEEK..1440 + PEEK step 60).map { m -> Mark((m + PEEK) * DPM, "%02d:00".format(((m % 1440) + 1440) % 1440 / 60), m == 0 || m == 1440) }
                val bands = listOf(
                    Band(0f, PEEK * DPM, BandKind.Peek, "↑ ${prev.short()}") { turn(page - 1) },
                    Band((1440 + PEEK) * DPM, height, BandKind.Peek, "Continue into ${next.short()} ↓", atEnd = true) { turn(page + 1) },
                ) + transitions(from, to).map { tr ->
                    if (tr.forward) Band(y(tr.at.minusSeconds(60)) + DPM, y(tr.at), BandKind.Gap, "01:00–02:00 never happens · grid keeps an empty hour, blocks look 1h longer")
                    else Band(y(tr.at), y(tr.at) + 60 * DPM, BandKind.Repeat, "01:00–02:00 happens twice · grid shows it once, blocks look 1h shorter")
                }
                Column(Modifier.fillMaxSize().pointerInput(page, sc.key) {
                    // Watch the finger without consuming it: dragging on past the page's end is a pull.
                    awaitEachGesture {
                        awaitFirstDown(requireUnconsumed = false, pass = PointerEventPass.Initial)
                        var acc = 0f
                        while (true) {
                            val event = awaitPointerEvent(PointerEventPass.Initial)
                            val change = event.changes.firstOrNull() ?: break
                            val dy = change.position.y - change.previousPosition.y
                            val st = scrolls[page]
                            acc = when {
                                dy < 0 && !st.canScrollForward -> maxOf(acc, 0f) - dy
                                dy > 0 && !st.canScrollBackward -> minOf(acc, 0f) - dy
                                dy == 0f -> acc
                                else -> 0f
                            }
                            pull = acc
                            if (event.changes.none { it.pressed }) break
                        }
                        if (acc > pullThreshold) turn(page + 1) else if (acc < -pullThreshold) turn(page - 1) else pull = 0f
                    }
                }.verticalScroll(scrolls[page])) {
                    Lanes(args, from, to, y, height, marks, listOf(midnight(d), midnight(next)), d, bands) { m ->
                        Chip(if (m == midnight(d)) "${d.long()} starts" else "${next.long()} starts")
                    }
                    Spacer(Modifier.height(120.dp))
                }
            }
            if (abs(pull) > 8f) {
                val target = if (pull > 0) date.plusDays(1) else date.minusDays(1)
                Box(Modifier.align(if (pull > 0) Alignment.BottomCenter else Alignment.TopCenter).padding(vertical = 76.dp)
                    .background(c.inverseSurface, TimeboxShapes.chip).padding(horizontal = 14.dp, vertical = 8.dp)) {
                    Text(if (abs(pull) > pullThreshold) "Release to open ${target.short()}" else "Keep pulling to open ${target.short()}",
                        color = c.inverseOnSurface, style = TimeboxTheme.type.label)
                }
            }
        }
    }
}

// ---------------- C: night-owl Day, 04:00 → 04:00 ----------------
private const val ROLLOVER = 240.0
@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun NightOwlView(args: ViewArgs) {
    val sc = args.sc; val now = args.now; val c = TimeboxTheme.colors
    val dates = remember(sc.key) { (-3..3).map { sc.focus.plusDays(it.toLong()) } }
    val pager = rememberPagerState(initialPage = 3) { dates.size }
    val density = LocalDensity.current
    val scope = rememberCoroutineScope()
    var viewport by remember { mutableIntStateOf(0) }
    val logicalToday = if (now < zoned(now.date(), ROLLOVER)) now.date().minusDays(1) else now.date()
    val date = dates[pager.currentPage]; val next = date.plusDays(1)
    val from = zoned(date, ROLLOVER); val to = zoned(next, ROLLOVER)
    val own = dateTotals(sc.blocks, date, now); val after = dateTotals(sc.blocks, next, now)
    Column(Modifier.fillMaxSize()) {
        DayHeader({ "${relative(date, logicalToday)} · 04:00 ${date.weekday()} → 04:00 ${next.weekday()}" }, date) {
            TextButton(onClick = { scope.launch { pager.animateScrollToPage(pager.currentPage - 1) } }) { Text("‹", fontSize = 22.sp) }
            TextButton(onClick = { scope.launch { pager.animateScrollToPage(pager.currentPage + 1) } }) { Text("›", fontSize = 22.sp) }
        }
        LaneHeads(total(sc.blocks, PLane.Planned, from, to, now), total(sc.blocks, PLane.Actual, from, to, now))
        Text(
            "Reports still split at midnight: ${date.weekday()} ${dur(own.actual)} · ${next.weekday()} ${dur(after.actual)} actual" +
                if (logicalToday != now.date()) " · Reporting Today is already ${now.date().weekday()}" else "",
            style = TimeboxTheme.type.bodySmall.copy(fontSize = 11.sp), color = if (logicalToday != now.date()) c.now else c.onVariant,
            modifier = Modifier.padding(start = GUTTER, bottom = 4.dp),
        )
        HorizontalDivider(color = c.hairline)
        Box(Modifier.weight(1f).onSizeChanged { viewport = it.height }) {
            HorizontalPager(pager, beyondViewportPageCount = 1, modifier = Modifier.fillMaxSize()) { page ->
                val d = dates[page]; val n = d.plusDays(1)
                val f = zoned(d, ROLLOVER); val t = zoned(n, ROLLOVER)
                val y = { i: Instant -> (minutesBetween(f, i) * DPM).toFloat() }
                val scroll = rememberScrollState()
                LaunchedEffect(viewport > 0) {
                    if (viewport > 0) scroll.center(y(if (now in f..t) now else zoned(d, 1080.0)) * density.density, viewport)
                }
                Column(Modifier.fillMaxSize().verticalScroll(scroll)) {
                    Lanes(args, f, t, y, y(t), elapsedMarks(f, t, y), listOf(midnight(n)), d,
                        bands = listOf(Band(y(midnight(n)), y(t), BandKind.Tail, "After midnight · ${n.short()} on the calendar")),
                        dstLines = transitions(f, t).map { y(it.at) to dstLabel(it) }) { Chip("Midnight · ${n.long()}") }
                    Spacer(Modifier.height(120.dp))
                }
            }
        }
    }
}

// ---------------- review chrome ----------------
private val NOTES = mapOf(
    "A" to listOf(
        "Data: none for display. Exact plans and Actual Blocks already span midnight. Grid plans (start/end minute ≤ 1440 on one Day) can't, so dragging a plan across the divider needs every new plan to be exact (ADR 0019).",
        "Sync: needs ±1 date loaded together and must re-anchor at Reporting Time Zone midnight.",
        "Totals: per calendar date, in the header and at each divider. Reporting unchanged.",
        "Axis is elapsed time: DST dates really are 23h/25h tall (01:00 skipped or repeated).",
        "Android cost: replaces InteractiveDayPager with a LazyColumn/stickyHeader timeline; drag, resize, pinch zoom, gap logging and landing targets all move to a multi-date coordinate space.",
        "Try it: long-press a Planned Block and carry it past midnight (edge auto-scroll, a tick at each midnight); tap one and drag its bottom handle across midnight; swipe sideways to jump 24h at the same clock time.",
        "Moves snap to 15 minutes of real time, so on DST nights 01:00–02:00 is skipped or passed twice. Overlapping another plan is refused like production.",
    ),
    "B" to listOf(
        "Data: none. Peeks are read-only projections of neighbouring dates; halves link by id.",
        "Sync: ±1 date, which the 3-page pager already composes and the rolling Day window will hold.",
        "Totals: unchanged; lane headers count only the page's date. Peeks are dimmed and excluded.",
        "Keeps production's wall-clock grid, so DST blocks still look 1h too long/short (hatched bands).",
        "Android cost: smallest. Pages grow 3h top and bottom; overscroll past an edge turns the page with the same instant under the finger. Interactions inside peeks (drag a block into tomorrow) are the open question.",
    ),
    "C" to listOf(
        "Data: a stored rollover-hour setting; every Day query moves from midnight bounds to rollover bounds.",
        "Conflicts with CONTEXT (Day, Today, Reporting Time Zone are calendar dates) and ADR 0020 (Day spans midnight to midnight).",
        "Totals: header (this 04:00 Day) disagrees with reports, Chronicle, Trends, Time Goals and Habits unless all move.",
        "Sync: window keys change from dates to logical days; Today flips at 04:00.",
        "Android: fits the pager, but every consumer of date bounds changes.",
    ),
)

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun MidnightPrototype(initialVariant: String, initialScenario: String, initialSplit: Boolean, initialShift: Int) {
    val c = TimeboxTheme.colors
    var variant by rememberSaveable { mutableStateOf(initialVariant) }
    var scenarioKey by rememberSaveable { mutableStateOf(initialScenario) }
    var split by rememberSaveable { mutableStateOf(initialSplit) }
    var shift by rememberSaveable { mutableFloatStateOf(initialShift.toFloat()) }
    var controls by rememberSaveable { mutableStateOf(false) }
    var notes by remember { mutableStateOf(false) }
    var selected by remember { mutableStateOf<String?>(null) }
    var toast by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(toast) { if (toast != null) { delay(2800); toast = null } }
    val original = scenarios.first { it.key == scenarioKey }
    var edits by remember(scenarioKey) { mutableStateOf(original.blocks) }
    val sc = original.copy(blocks = edits)
    val now = sc.now.plusSeconds(shift.toLong() * 60)
    val args = ViewArgs(sc, now, split, selected, onSelect = { id -> selected = if (selected == id) null else id })
    Box(Modifier.fillMaxSize().background(c.bg).safeDrawingPadding()) {
        Column(Modifier.fillMaxSize().padding(horizontal = TimeboxDimens.screenPadding)) {
            // Review bar: visibly not part of the design being evaluated.
            Column(Modifier.fillMaxWidth().padding(top = 4.dp).border(1.dp, c.outlineVariant, RoundedCornerShape(10.dp)).padding(horizontal = 10.dp, vertical = 6.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth().clickable { controls = !controls }) {
                    Text("#142 · ${sc.short} · ${now.date().weekday()} ${clock(now)} · ${if (split) "Split" else "One block"}",
                        style = TimeboxTheme.type.label, color = c.onVariant, modifier = Modifier.weight(1f), maxLines = 1)
                    Text("Notes", style = TimeboxTheme.type.label, color = c.accent, modifier = Modifier.clickable { notes = true }.padding(horizontal = 8.dp))
                    Text(if (controls) "▴" else "▾", color = c.onVariant)
                }
                if (controls) {
                    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        scenarios.forEach { s -> FilterChip(scenarioKey == s.key, { scenarioKey = s.key; shift = 0f; selected = null }, { Text(s.short) }) }
                    }
                    Text(sc.label + " · " + sc.note, style = TimeboxTheme.type.bodySmall.copy(fontSize = 11.sp), color = c.onVariant)
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text("Now ${now.date().weekday()} ${clock(now)}", style = TimeboxTheme.type.label, modifier = Modifier.width(96.dp))
                        Slider(shift, { shift = it }, valueRange = -40f..70f, steps = 21, modifier = Modifier.weight(1f))
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
                        FilterChip(!split, { split = false }, { Text("One block") })
                        FilterChip(split, { split = true }, { Text("Split + linked") })
                        TextButton(onClick = { edits = original.blocks; selected = null }) { Text("Reset edits") }
                    }
                    (-1..1).map { sc.focus.plusDays(it.toLong()) }.forEach { d ->
                        val t = dateTotals(sc.blocks, d, now)
                        Text("${d.short()}: ${dur(t.length)} day · P ${dur(t.planned)} · A ${dur(t.actual)}", style = TimeboxTheme.type.bodySmall.copy(fontSize = 11.sp), color = c.onVariant)
                    }
                }
            }
            Box(Modifier.weight(1f)) {
                key(variant, scenarioKey) {
                    when (variant) {
                        "A" -> ContinuousView(args, onCommit = { p -> edits = edits.map { if (it.id == p.id) p else it }; selected = p.id; toast = "Saved ${p.name} · one record" },
                            onReject = { toast = it })
                        "B" -> PagedView(args)
                        else -> NightOwlView(args)
                    }
                }
            }
        }
        Column(Modifier.align(Alignment.BottomCenter).padding(bottom = 12.dp, start = 12.dp, end = 12.dp), horizontalAlignment = Alignment.CenterHorizontally) {
            selected?.let { id -> sc.blocks.firstOrNull { it.id == id } }?.let { b ->
                val s = b.start; val e = endOf(b, now)
                val days = (listOf(s.date()) + midnightsBetween(s, e).map { it.date() })
                Column(Modifier.padding(bottom = 8.dp).fillMaxWidth().background(c.raised, TimeboxShapes.card).border(1.dp, c.outlineVariant, TimeboxShapes.card).padding(12.dp)) {
                    Text("${if (b.lane == PLane.Planned) "Planned" else "Actual"} · ${b.name}", style = TimeboxTheme.type.sectionTitle, color = c.on)
                    Text("${s.date().weekday()} ${clock(s)} → ${if (b.end == null) "now (${e.date().weekday()} ${clock(e)})" else "${e.date().weekday()} ${clock(e)}"} · ${dur(minutesBetween(s, e))} · one record",
                        style = TimeboxTheme.type.bodySmall, color = c.onVariant)
                    clockChange(s, e)?.let { change ->
                        Text("${change.replaceFirstChar { it.uppercase() }}, so ${dur(minutesBetween(s, e))} is real time, not the clock difference.",
                            style = TimeboxTheme.type.bodySmall, color = c.warn)
                    }
                    if (b.lane == PLane.Planned && days.size > 1) {
                        val endWall = ChronoUnit.DAYS.between(s.date(), e.date()) * 1440 + e.atZone(ZONE).let { it.hour * 60 + it.minute }
                        Text("Stored as one exact plan (start_at → end_at). A grid plan can't: its end minute would be $endWall, past 1440.",
                            style = TimeboxTheme.type.bodySmall, color = c.onVariant)
                    }
                    if (days.size > 1) Text("Counts: " + days.joinToString(" · ") { d -> "${d.short()} ${dur(overlap(b, midnight(d), midnight(d.plusDays(1)), now))}" },
                        style = TimeboxTheme.type.bodySmall, color = c.onVariant)
                }
            }
            toast?.let { Text(it, color = c.inverseOnSurface, style = TimeboxTheme.type.label,
                modifier = Modifier.padding(bottom = 8.dp).background(c.inverseSurface, TimeboxShapes.chip).padding(horizontal = 14.dp, vertical = 8.dp)) }
            val idx = VARIANTS.indexOfFirst { it.first == variant }
            Row(Modifier.background(Color(0xFF111111), TimeboxShapes.chip).padding(horizontal = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                TextButton(onClick = { variant = VARIANTS[(idx + VARIANTS.size - 1) % VARIANTS.size].first; selected = null }) { Text("←", color = Color.White, fontSize = 18.sp) }
                Text("${VARIANTS[idx].first} · ${VARIANTS[idx].second}", color = Color.White, style = TimeboxTheme.type.label, fontWeight = FontWeight.SemiBold,
                    modifier = Modifier.widthIn(min = 200.dp), textAlign = TextAlign.Center)
                TextButton(onClick = { variant = VARIANTS[(idx + 1) % VARIANTS.size].first; selected = null }) { Text("→", color = Color.White, fontSize = 18.sp) }
            }
        }
        if (notes) AlertDialog(
            onDismissRequest = { notes = false }, confirmButton = { TextButton(onClick = { notes = false }) { Text("Close") } },
            title = { Text("${variant} · ${VARIANTS.first { it.first == variant }.second}") },
            text = { Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) { NOTES.getValue(variant).forEach { Text("• $it", style = TimeboxTheme.type.bodySmall) } } },
        )
    }
}

