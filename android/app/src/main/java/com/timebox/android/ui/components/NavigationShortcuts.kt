package com.timebox.android.ui.components

import androidx.activity.compose.BackHandler
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.animateDp
import androidx.compose.animation.core.tween
import androidx.compose.animation.core.updateTransition
import androidx.compose.animation.expandHorizontally
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.shrinkHorizontally
import androidx.compose.foundation.ScrollState
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.gestures.detectDragGesturesAfterLongPress
import androidx.compose.foundation.gestures.scrollBy
import androidx.compose.foundation.gestures.snapping.SnapLayoutInfoProvider
import androidx.compose.foundation.gestures.snapping.rememberSnapFlingBehavior
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.material.icons.automirrored.outlined.ArrowBack
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.*
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.zIndex
import com.timebox.android.ui.AppRoutes
import com.timebox.android.ui.theme.TimeboxTheme
import java.io.IOException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch
import kotlin.math.roundToInt
import kotlin.math.abs

internal fun navigationShortcutRoutes(saved: List<String>?): List<String> =
    (saved ?: listOf(AppRoutes.DayPattern, AppRoutes.BattlePlan))
        .filter { route -> navigationDestinations.any { it.route == route } }.distinct()

// Clearance belongs inside scrolling content so it can move behind the floating dock.
internal val LocalNavigationDockInset = compositionLocalOf { 0.dp }

@Composable
internal fun NavigationDock(
    shortcuts: List<String>, currentRoute: String, onSelect: (String) -> Unit,
    modifier: Modifier = Modifier,
    resetScroll: Boolean = false,
    minShortcutWidth: Dp = 0.dp,
    trailingAction: (@Composable () -> Unit)? = null,
) {
    if (shortcuts.isEmpty() && trailingAction == null) return
    Row(
        modifier.fillMaxWidth().navigationBarsPadding().padding(start = 12.dp, end = 12.dp, bottom = 8.dp),
        horizontalArrangement = if (shortcuts.isEmpty()) Arrangement.End
            else Arrangement.spacedBy(12.dp, Alignment.CenterHorizontally),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (shortcuts.isNotEmpty()) {
            ShortcutDockItems(shortcuts, currentRoute, onSelect, resetScroll, minShortcutWidth, Modifier.weight(1f, fill = false))
        }
        trailingAction?.invoke()
    }
}

private fun ScrollState.shortcutTarget(itemWidth: Float): Int {
    val boundary = ((value / itemWidth).roundToInt() * itemWidth).roundToInt().coerceIn(0, maxValue)
    return if (maxValue - value < abs(boundary - value)) maxValue else boundary
}

@Composable
private fun rememberShortcutFlingBehavior(scroll: ScrollState, itemWidth: Float) =
    rememberSnapFlingBehavior(remember(scroll, itemWidth) {
        object : SnapLayoutInfoProvider {
            override fun calculateApproachOffset(velocity: Float, decayOffset: Float) = decayOffset

            override fun calculateSnapOffset(velocity: Float) =
                (scroll.shortcutTarget(itemWidth) - scroll.value).toFloat()
        }
    })

@Composable
private fun ShortcutDockItems(
    shortcuts: List<String>, currentRoute: String, onSelect: (String) -> Unit, resetScroll: Boolean,
    minShortcutWidth: Dp, modifier: Modifier,
) {
    val colors = TimeboxTheme.colors
    val entries = navigationShortcutRoutes(shortcuts).map { route -> navigationDestinations.first { it.route == route } }
    val density = LocalDensity.current
    BoxWithConstraints(modifier.padding(vertical = 6.dp)) {
        if (entries.isEmpty()) return@BoxWithConstraints
        val scroll = rememberScrollState()
        val availableWidth = (maxWidth - 12.dp).coerceAtLeast(1.dp)
        // Four destinations fit before the strip scrolls; small selections stay compact.
        val visibleItems = 4
        val itemWidthDp = (availableWidth / visibleItems).coerceIn(minShortcutWidth, 88.dp)
        val itemWidth = with(density) { itemWidthDp.toPx() }
        val flingBehavior = rememberShortcutFlingBehavior(scroll, itemWidth)
        LaunchedEffect(currentRoute, resetScroll) { scroll.scrollTo(0) }
        Row(Modifier.width(itemWidthDp * minOf(entries.size, visibleItems) + 12.dp)
            .shadow(6.dp, RoundedCornerShape(20.dp)).clip(RoundedCornerShape(20.dp))
            .background(colors.low).border(1.dp, colors.hairline, RoundedCornerShape(20.dp)).padding(6.dp)
            .horizontalScroll(scroll, flingBehavior = flingBehavior).testTag("shortcut-strip")
            .semantics { isTraversalGroup = true },
            verticalAlignment = Alignment.CenterVertically) {
            entries.forEach { destination ->
                ShortcutDockItem(destination, currentRoute == destination.route, Modifier.width(itemWidthDp)) {
                    if (currentRoute != destination.route) onSelect(destination.route)
                }
            }
        }
    }
}

@Composable
private fun ShortcutDockItem(destination: NavigationDestination, current: Boolean, modifier: Modifier, onClick: () -> Unit) {
    val colors = TimeboxTheme.colors
    val tint = if (current) colors.onSelected else colors.onVariant
    Column(modifier.padding(horizontal = 2.dp).clip(RoundedCornerShape(14.dp))
        .background(if (current) colors.selected else Color.Transparent)
        .semantics { selected = current }
        .clickable(role = Role.Button, onClickLabel = "Open ${destination.label}", onClick = onClick)
        .heightIn(min = 64.dp).padding(horizontal = 2.dp, vertical = 6.dp),
        horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.Center) {
        Icon(destination.icon, null, Modifier.padding(vertical = 3.dp).size(22.dp), tint = tint)
        Text(destination.label, color = tint, style = TimeboxTheme.type.bodySmall.copy(fontSize = 11.sp), textAlign = TextAlign.Center)
    }
}

@Composable
private fun EditableShortcutBar(shortcuts: List<String>, onChange: (List<String>) -> Unit) {
    val colors = TimeboxTheme.colors
    val scroll = rememberScrollState()
    val latestShortcuts by rememberUpdatedState(shortcuts)
    val change by rememberUpdatedState(onChange)
    var dragged by remember { mutableStateOf<String?>(null) }
    var pointerX by remember { mutableFloatStateOf(0f) }
    var grabOffset by remember { mutableFloatStateOf(0f) }
    val density = LocalDensity.current
    BoxWithConstraints(Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 6.dp),
        contentAlignment = Alignment.Center) {
        val itemWidthDp = 88.dp.coerceAtMost((maxWidth - 12.dp) / 4)
        val itemWidth = with(density) { itemWidthDp.toPx() }
        val flingBehavior = rememberShortcutFlingBehavior(scroll, itemWidth)
        val scope = rememberCoroutineScope()
        fun finishDrag() {
            dragged = null
            // Edge scrolling during a reorder bypasses the normal fling.
            scope.launch { scroll.animateScrollTo(scroll.shortcutTarget(itemWidth)) }
        }
        val viewportWidth = itemWidth * minOf(shortcuts.size, 4)
        fun move(route: String, target: Int) {
            val items = latestShortcuts
            val from = items.indexOf(route)
            if (from >= 0 && target in items.indices && from != target) {
                change(items.toMutableList().apply { add(target, removeAt(from)) })
            }
        }
        fun reorder() {
            dragged?.let { route ->
                val center = pointerX + scroll.value - grabOffset + itemWidth / 2
                if (route in latestShortcuts) {
                    move(route, (center / itemWidth).toInt().coerceIn(0, latestShortcuts.lastIndex))
                } else dragged = null
            }
        }
        // Keep scrolling even while the finger is held still at either edge.
        LaunchedEffect(dragged) {
            if (dragged != null) {
                var previousFrame = withFrameNanos { it }
                while (dragged != null) {
                    val frame = withFrameNanos { it }
                    val seconds = ((frame - previousFrame) / 1_000_000_000f).coerceAtMost(0.05f)
                    previousFrame = frame
                    val edge = itemWidth / 2
                    val direction = when {
                        pointerX < edge -> -((edge - pointerX) / edge).coerceAtMost(1f)
                        pointerX > viewportWidth - edge -> ((pointerX - viewportWidth + edge) / edge).coerceAtMost(1f)
                        else -> 0f
                    }
                    scroll.scrollBy(direction * itemWidth * 4 * seconds)
                    reorder()
                }
            }
        }
        val selection = updateTransition(shortcuts, label = "Edit shortcuts")
        // Keep removed items in their old slots only until their exit finishes.
        val routes = shortcuts.toMutableList()
        selection.currentState.forEachIndexed { index, route ->
            if (route !in shortcuts) routes.add(index.coerceAtMost(routes.size), route)
        }
        val barWidth by selection.animateDp(transitionSpec = { tween(180) }, label = "Bar width") {
            itemWidthDp * (if (it.isEmpty()) 4 else minOf(it.size, 4)) + 12.dp
        }
        // Follow an appended shortcut as its slot opens beyond the visible four.
        if (shortcuts.size > 4 && shortcuts.size > selection.currentState.size) {
            LaunchedEffect(scroll.maxValue) { scroll.scrollTo(scroll.maxValue) }
        }
        Box(Modifier.width(barWidth)
            .clip(RoundedCornerShape(20.dp)).background(colors.low)
            .border(1.dp, colors.hairline, RoundedCornerShape(20.dp)).padding(6.dp),
            contentAlignment = Alignment.Center) {
            selection.AnimatedVisibility({ it.isEmpty() }, enter = fadeIn(tween(160)), exit = fadeOut(tween(100))) {
                Text("No shortcuts selected", Modifier.requiredWidth(itemWidthDp * 4).padding(vertical = 28.dp),
                    textAlign = TextAlign.Center, style = TimeboxTheme.type.bodySmall, color = colors.onVariant)
            }
            if (routes.isNotEmpty()) {
                Box(Modifier.pointerInput(itemWidth) {
                    detectDragGesturesAfterLongPress(
                        onDragStart = { position ->
                            val index = ((position.x + scroll.value) / itemWidth).toInt()
                            latestShortcuts.getOrNull(index)?.let {
                                pointerX = position.x
                                grabOffset = position.x + scroll.value - index * itemWidth
                                dragged = it
                            }
                        },
                        onDragEnd = ::finishDrag,
                        onDragCancel = ::finishDrag,
                        onDrag = { event, amount ->
                            event.consume()
                            pointerX += amount.x
                            reorder()
                        },
                    )
                }) {
                    Row(Modifier.horizontalScroll(scroll, enabled = dragged == null, flingBehavior = flingBehavior)
                        .testTag("editable-shortcut-strip").semantics { isTraversalGroup = true }) {
                        routes.forEach { route ->
                            key(route) {
                                selection.AnimatedVisibility(
                                    visible = { route in it },
                                    enter = fadeIn(tween(180)) + expandHorizontally(tween(180), Alignment.CenterHorizontally),
                                    exit = fadeOut(tween(120)) + shrinkHorizontally(tween(160), Alignment.CenterHorizontally),
                                    modifier = if (route in shortcuts) Modifier else Modifier.clearAndSetSemantics {},
                                ) {
                                    val index = shortcuts.indexOf(route)
                                    val destination = navigationDestinations.first { it.route == route }
                                    val active = dragged == route
                                    Column(Modifier.width(itemWidthDp).zIndex(if (active) 1f else 0f)
                                        .graphicsLayer {
                                            translationX = if (active) pointerX + scroll.value - grabOffset - index * itemWidth else 0f
                                            scaleX = if (active) 1.05f else 1f
                                            scaleY = if (active) 1.05f else 1f
                                        }
                                        .clip(RoundedCornerShape(14.dp)).background(if (active) colors.high else Color.Transparent)
                                        .testTag("edit-shortcut-$route")
                                        .semantics(mergeDescendants = true) {
                                            contentDescription = destination.label
                                            stateDescription = "${index + 1} of ${shortcuts.size}"
                                            customActions = buildList {
                                                if (index > 0) add(CustomAccessibilityAction("Move left") { move(route, index - 1); true })
                                                if (index < shortcuts.lastIndex) add(CustomAccessibilityAction("Move right") { move(route, index + 1); true })
                                                add(CustomAccessibilityAction("Remove") { change(latestShortcuts - route); true })
                                            }
                                        }, horizontalAlignment = Alignment.CenterHorizontally) {
                                        IconButton(enabled = index >= 0, onClick = { change(latestShortcuts - route) },
                                            modifier = Modifier.size(48.dp)) {
                                            Icon(Icons.Outlined.RemoveCircleOutline, "Remove ${destination.label}",
                                                Modifier.size(20.dp), tint = colors.onVariant)
                                        }
                                        Icon(destination.icon, null, Modifier.size(22.dp), tint = colors.onVariant)
                                        Text(destination.label, Modifier.padding(horizontal = 4.dp, vertical = 6.dp),
                                            style = TimeboxTheme.type.bodySmall.copy(fontSize = 11.sp),
                                            color = colors.onVariant, textAlign = TextAlign.Center)
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

// Keep writes alive across editor dismissal. Only the newest full order needs to follow an in-flight write.
internal class ShortcutChanges(
    private val scope: CoroutineScope,
    private val persist: suspend (List<String>) -> Unit,
    private val onFailure: () -> Unit,
) {
    var pending by mutableStateOf<List<String>?>(null)
        private set

    fun update(routes: List<String>) {
        val writing = pending != null
        pending = routes
        if (writing) return
        scope.launch {
            while (true) {
                val order = pending ?: break
                try {
                    persist(order)
                } catch (_: IOException) {
                    if (pending == order) onFailure()
                }
                if (pending == order) pending = null
            }
        }
    }
}

@Composable
internal fun NavigationShortcutEditor(
    shortcuts: List<String>,
    onBack: () -> Unit,
    onChange: (List<String>) -> Unit,
    reducedMotion: Boolean = false,
) {
    val colors = TimeboxTheme.colors
    val scroll = rememberScrollState()
    val collapseDistance = with(LocalDensity.current) { 56.dp.toPx() }
    val collapsed by remember(scroll, collapseDistance) {
        derivedStateOf { scroll.value >= collapseDistance * .45f }
    }
    BackHandler(onBack = onBack)
    Column(Modifier.fillMaxSize().background(colors.bg).pointerInput(Unit) { detectTapGestures { } }.statusBarsPadding().navigationBarsPadding()
        .semantics { paneTitle = "Shortcuts" }) {
        Box(Modifier.fillMaxWidth().padding(horizontal = 8.dp), contentAlignment = Alignment.CenterStart) {
            IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Outlined.ArrowBack, "Back", tint = colors.on) }
            if (collapsed) {
                Text("Shortcuts", Modifier.align(Alignment.Center).graphicsLayer {
                    if (!reducedMotion) {
                        val progress = (scroll.value / collapseDistance).coerceAtMost(1f)
                        alpha = (progress - .45f) / .55f
                        translationY = (1f - progress) * 18.dp.toPx()
                    }
                }.semantics { heading() }, style = TimeboxTheme.type.sectionTitle, color = colors.on)
            }
        }
        Column(Modifier.weight(1f).verticalScroll(scroll).padding(horizontal = 20.dp)) {
            Text("Shortcuts", style = TimeboxTheme.type.display, color = colors.on,
                modifier = Modifier.padding(top = 16.dp).graphicsLayer {
                    val progress = (scroll.value / collapseDistance).coerceAtMost(.5f)
                    alpha = if (reducedMotion) { if (collapsed) 0f else 1f } else 1f - progress * 2
                    scaleX = if (reducedMotion) 1f else 1f - .4f * progress
                    scaleY = scaleX
                }.then(if (collapsed) Modifier.clearAndSetSemantics {} else Modifier.semantics { heading() }))
            Text("This device",
                style = TimeboxTheme.type.body, color = colors.onVariant, modifier = Modifier.padding(top = 8.dp, bottom = 20.dp))
            Text("Choose screens", style = TimeboxTheme.type.sectionTitle, color = colors.on,
                modifier = Modifier.padding(bottom = 4.dp).semantics { heading() })
            navigationDestinations.groupBy { it.group }.forEach { (group, destinations) ->
                Text(group, style = TimeboxTheme.type.bodySmall, color = colors.onVariant,
                    modifier = Modifier.padding(top = 16.dp, bottom = 4.dp).semantics { heading() })
                Column(Modifier.fillMaxWidth().clip(RoundedCornerShape(16.dp)).background(colors.low).padding(8.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    destinations.forEach { destination ->
                        val chosen = destination.route in shortcuts
                        Row(Modifier.fillMaxWidth().heightIn(min = 56.dp).clip(RoundedCornerShape(12.dp))
                            .background(if (chosen) colors.high else Color.Transparent)
                            .toggleable(value = chosen, role = Role.Checkbox) {
                                onChange(if (chosen) shortcuts - destination.route else shortcuts + destination.route)
                            }.padding(start = 12.dp, end = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                            Icon(destination.icon, null, Modifier.size(20.dp), tint = colors.onVariant)
                            Text(destination.label, Modifier.weight(1f).padding(start = 12.dp), style = TimeboxTheme.type.body,
                                color = colors.on)
                            Checkbox(checked = chosen, onCheckedChange = null)
                        }
                    }
                }
            }
            Spacer(Modifier.height(24.dp))
        }
        Hairline()
        Row(Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 8.dp)) {
            Text("Your shortcut bar", Modifier.weight(1f), style = TimeboxTheme.type.bodySmall, color = colors.onVariant)
            Text("${shortcuts.size} selected", style = TimeboxTheme.type.bodySmall, color = colors.onVariant,
                modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite })
        }
        EditableShortcutBar(shortcuts, onChange)
    }
}
