package com.timebox.android.ui.components

import androidx.activity.compose.BackHandler
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.layout.boundsInRoot
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.zIndex
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.*
import androidx.compose.ui.unit.dp
import com.timebox.android.ui.AppRoutes
import com.timebox.android.ui.theme.TimeboxTheme
import java.io.IOException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch

// Clearance belongs inside scrolling content so it can move behind the floating dock.
internal val LocalNavigationDockInset = compositionLocalOf { 0.dp }

internal val dockSlotSize = 60.dp
internal val dockIconSize = 24.dp
private val dockPadding = 6.dp
internal fun dockWidth(pins: Int) = 72.dp * (pins.coerceAtMost(3) + 1) + dockPadding * 2

@Composable
internal fun Modifier.dockSurface(): Modifier = shadow(6.dp, CircleShape)
    .navigationGlass()
    .border(1.dp, TimeboxTheme.colors.hairline, CircleShape)

@Composable
internal fun NavigationDock(
    shortcuts: List<String>, currentRoute: String, onSelect: (String) -> Unit,
    modifier: Modifier = Modifier,
    onOpenMenu: () -> Unit = {},
    trailingAction: (@Composable () -> Unit)? = null,
) {
    Row(modifier.fillMaxWidth().navigationBarsPadding().padding(start = 12.dp, end = 12.dp, bottom = 8.dp),
        horizontalArrangement = Arrangement.spacedBy(12.dp, Alignment.CenterHorizontally),
        verticalAlignment = Alignment.CenterVertically) {
        ShortcutStrip(shortcuts, currentRoute, onSelect, onOpenMenu,
            Modifier.weight(1f, fill = false).widthIn(max = dockWidth(shortcuts.size)).dockSurface())
        trailingAction?.invoke()
    }
}

@Composable
internal fun ShortcutStrip(
    shortcuts: List<String>, currentRoute: String, onSelect: (String) -> Unit,
    onOpenMenu: () -> Unit, modifier: Modifier,
) {
    val entries = shortcuts.take(3).map { route -> navigationDestinations.first { it.route == route } }
    val other = navigationDestinations.find { it.route == currentRoute && currentRoute !in shortcuts }
    val colors = TimeboxTheme.colors
    val selectedIndex = entries.indexOfFirst { it.route == currentRoute }
    val selection = animateFloatAsState(
        selectedIndex.takeIf { it >= 0 }?.toFloat() ?: entries.size.toFloat(),
        tween(220), label = "Shortcut selection",
    )
    Row(modifier.padding(dockPadding)
            .drawBehind {
                if (selectedIndex < 0 && other == null) return@drawBehind
                val width = size.width / (entries.size + 1)
                val index = if (layoutDirection == androidx.compose.ui.unit.LayoutDirection.Rtl)
                    entries.size - selection.value else selection.value
                drawRoundRect(colors.selected, Offset(width * index, 0f), Size(width, size.height),
                    CornerRadius(size.height / 2))
            }.testTag("shortcut-strip").semantics { isTraversalGroup = true }) {
        entries.forEach { destination ->
            ShortcutDockItem(destination, currentRoute == destination.route, Modifier.weight(1f)) {
                if (currentRoute != destination.route) onSelect(destination.route)
            }
        }
        Row(Modifier.weight(1f).height(48.dp).clip(CircleShape)
            .clickable(role = Role.Button, onClick = onOpenMenu)
            .semantics { contentDescription = "More"; other?.let { stateDescription = it.label } },
            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.Center) {
            val tint = if (other != null) colors.onSelected else colors.on
            if (other != null) Icon(other.icon, null, Modifier.size(dockIconSize), tint)
            Icon(Icons.Outlined.UnfoldMore, null, Modifier.size(if (other == null) dockIconSize else 12.dp), tint)
        }
    }
}

@Composable
private fun ShortcutDockItem(destination: NavigationDestination, current: Boolean, modifier: Modifier, onClick: () -> Unit) {
    val colors = TimeboxTheme.colors
    Box(modifier.height(dockSlotSize - dockPadding * 2).clip(CircleShape)
        .semantics { selected = current }
        .clickable(role = Role.Button, onClick = onClick),
        contentAlignment = Alignment.Center) {
        Icon(destination.icon, destination.label, Modifier.size(dockIconSize),
            tint = if (current) colors.onSelected else colors.on)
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
    shortcuts: NavigationLayout, onBack: () -> Unit, onChange: (NavigationLayout) -> Unit,
) {
    BackHandler(onBack = onBack)
    val colors = TimeboxTheme.colors
    var draft by remember { mutableStateOf(shortcuts) }
    val bounds = remember { mutableMapOf<String, Rect>() }
    var dragging by remember { mutableStateOf<String?>(null) }
    var offset by remember { mutableFloatStateOf(0f) }
    var target by remember { mutableStateOf<String?>(null) }
    fun reset() {
        dragging = null
        target = null
        offset = 0f
    }
    Column(Modifier.fillMaxSize().background(colors.bg).pointerInput(Unit) { detectTapGestures {} }
        .statusBarsPadding().navigationBarsPadding().padding(horizontal = 16.dp)
        .semantics { paneTitle = "Customize" }) {
        Box(Modifier.fillMaxWidth().padding(vertical = 10.dp), contentAlignment = Alignment.Center) {
            TextButton(onClick = onBack, modifier = Modifier.align(Alignment.CenterStart)) {
                Text("Cancel", color = colors.on)
            }
            Text("Customize", style = TimeboxTheme.type.sectionTitle, color = colors.on)
            IconButton(onClick = { onChange(draft) }, modifier = Modifier.align(Alignment.CenterEnd)
                .background(colors.on, CircleShape)) {
                Icon(Icons.Outlined.Check, "Save", tint = colors.bg)
            }
        }
        Column(Modifier.verticalScroll(rememberScrollState())) {
            draft.sections.forEachIndexed { section, routes ->
                val label = listOf("Pinned · ${routes.size} of 3", "More", "Hidden")[section]
                Text(label, Modifier.padding(start = 6.dp, top = 16.dp, bottom = 8.dp).semantics { heading() },
                    style = TimeboxTheme.type.bodySmall, color = colors.onVariant)
                Column(Modifier.fillMaxWidth().zIndex(if (dragging in routes) 1f else 0f)
                    .background(colors.low, RoundedCornerShape(22.dp))) {
                    if (routes.isEmpty()) {
                        Box(Modifier.fillMaxWidth().height(56.dp).onGloballyPositioned { bounds["empty$section"] = it.boundsInRoot() }
                            .background(if (target == "empty$section") colors.high else Color.Transparent, CircleShape),
                            contentAlignment = Alignment.Center) {
                            Text("Drop here", style = TimeboxTheme.type.bodySmall, color = colors.onVariant)
                        }
                    }
                    routes.forEachIndexed { index, route ->
                        val entry = navigationDestinations.first { it.route == route }
                        val moving = dragging == route
                        Row(Modifier.fillMaxWidth().heightIn(min = 52.dp)
                            .onGloballyPositioned { bounds[route] = it.boundsInRoot() }
                            .zIndex(if (moving) 1f else 0f)
                            .graphicsLayer { translationY = if (moving) offset else 0f }
                            .background(when { moving -> colors.highest; target == route -> colors.high; else -> Color.Transparent }, CircleShape)
                            .padding(start = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                            Icon(entry.icon, null, Modifier.size(21.dp), tint = colors.onVariant)
                            Text(entry.label, Modifier.weight(1f).padding(start = 12.dp), style = TimeboxTheme.type.body, color = colors.on)
                            IconButton(onClick = { draft = draft.move(route, if (section == 1) 0 else 1) }) {
                                Icon(when (section) {
                                    0 -> Icons.Outlined.Remove
                                    1 -> Icons.Outlined.Add
                                    else -> Icons.Outlined.Visibility
                                }, "${listOf("Unpin", "Pin", "Show")[section]} ${entry.label}", tint = colors.onVariant)
                            }
                            if (section == 1) IconButton(onClick = { draft = draft.move(route, 2) }) {
                                Icon(Icons.Outlined.Close, "Hide ${entry.label}", tint = colors.onVariant)
                            }
                            Box(Modifier.size(48.dp).semantics {
                                contentDescription = "Reorder ${entry.label}"
                                customActions = buildList {
                                    if (index > 0) add(CustomAccessibilityAction("Move up") {
                                        draft = draft.move(route, section, index - 1); true
                                    })
                                    if (index < routes.lastIndex) add(CustomAccessibilityAction("Move down") {
                                        draft = draft.move(route, section, index + 1); true
                                    })
                                }
                            }.pointerInput(route, draft) {
                                detectDragGestures(
                                    onDragStart = { dragging = route },
                                    onDragCancel = { reset() },
                                    onDragEnd = {
                                        draft.sections.forEachIndexed { group, items ->
                                            val slot = items.indexOf(target)
                                            if (slot >= 0 || target == "empty$group") draft = draft.move(route, group, slot)
                                        }
                                        reset()
                                    },
                                ) { change, delta ->
                                    change.consume()
                                    offset += delta.y
                                    val y = bounds.getValue(route).center.y + offset
                                    target = draft.sections.flatMapIndexed { group, items ->
                                        items.ifEmpty { listOf("empty$group") }
                                    }.minByOrNull { kotlin.math.abs((bounds[it]?.center?.y ?: Float.MAX_VALUE) - y) }
                                }
                            }, contentAlignment = Alignment.Center) {
                                Icon(Icons.Outlined.DragIndicator, null, tint = colors.onVariant)
                            }
                        }
                    }
                }
            }
            TextButton(onClick = { draft = NavigationLayout.decode(null) }, modifier = Modifier.padding(vertical = 12.dp)) {
                Text("Restore defaults", color = colors.on)
            }
        }
    }
}
