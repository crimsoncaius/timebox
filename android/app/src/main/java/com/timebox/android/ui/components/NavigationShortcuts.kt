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
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalDensity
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
internal fun OpenAssistantButton(onOpen: () -> Unit) {
    IconButton(onClick = onOpen, modifier = Modifier.size(dockSlotSize).dockSurface()) {
        Icon(Icons.Outlined.Mic, "Open Assistant", Modifier.size(dockIconSize), tint = TimeboxTheme.colors.on)
    }
}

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
    private val onFailure: (List<String>) -> Unit,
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
                var failed = false
                try {
                    persist(order)
                } catch (_: IOException) {
                    failed = true
                }
                if (pending == order) {
                    pending = null
                    if (failed) onFailure(order)
                }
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
    val heights = remember { mutableMapOf<String, Int>() }
    val emptyHeight = with(LocalDensity.current) { 56.dp.roundToPx() }
    var drag by remember { mutableStateOf<ShortcutDrag?>(null) }
    var offset by remember { mutableFloatStateOf(0f) }
    var preview by remember { mutableStateOf<ShortcutPositions?>(null) }
    fun reset() {
        drag = null
        preview = null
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
            val display = preview?.layout ?: draft
            draft.sections.forEachIndexed { section, routes ->
                val proposed = display.sections[section]
                val label = listOf("Pinned", "More", "Hidden")[section]
                val shift = previewShift("header$section", drag, preview)
                Text(label, Modifier.onSizeChanged { heights["header$section"] = it.height }
                    .graphicsLayer { translationY = shift }
                    .padding(start = 6.dp, top = 16.dp, bottom = 8.dp).semantics { heading() },
                    style = TimeboxTheme.type.bodySmall, color = colors.onVariant)
                Column(Modifier.fillMaxWidth().zIndex(if (drag?.route in routes) 1f else 0f)) {
                    if (routes.isEmpty()) {
                        Box(Modifier.fillMaxWidth().height(56.dp).graphicsLayer { translationY = shift }
                            .background(if (proposed.isEmpty()) colors.low else Color.Transparent, RoundedCornerShape(22.dp)),
                            contentAlignment = Alignment.Center) {
                            if (proposed.isEmpty()) Text("Drop here", style = TimeboxTheme.type.bodySmall, color = colors.onVariant)
                        }
                    }
                    routes.forEachIndexed { index, route ->
                        val entry = navigationDestinations.first { it.route == route }
                        val moving = drag?.route == route
                        val rowShift = previewShift(route, drag, preview)
                        var expanded by remember(route) { mutableStateOf(false) }
                        val actions = when (section) {
                            0 -> if (draft.more.isEmpty()) emptyList() else listOf("Unpin" to 1)
                            1 -> listOf("Pin" to 0, "Hide" to 2)
                            else -> listOf("Show" to 1)
                        }
                        fun moveTo(destination: Int) {
                            expanded = false
                            draft = draft.move(route, destination)
                        }
                        val group = display.sections.first { route in it }
                        val top = if (route == group.first()) 22.dp else 0.dp
                        val bottom = if (route == group.last()) 22.dp else 0.dp
                        val card = if (moving) CircleShape else RoundedCornerShape(top, top, bottom, bottom)
                        Row(Modifier.fillMaxWidth().heightIn(min = 52.dp)
                            .onSizeChanged { heights[route] = it.height }
                            .zIndex(if (moving) 1f else 0f)
                            .graphicsLayer {
                                translationY = if (moving) offset else rowShift
                                shape = card
                                shadowElevation = if (moving) 8.dp.toPx() else 0f
                            }
                            .padding(bottom = 1.dp)
                            .clip(card)
                            .background(if (moving) colors.highest else colors.low)
                            .then(if (section == 0) Modifier else Modifier.clickable(onClickLabel = "Show options") { expanded = true })
                            .semantics(mergeDescendants = true) {
                                customActions = buildList {
                                    actions.forEach { (label, destination) ->
                                        add(CustomAccessibilityAction(label) { moveTo(destination); true })
                                    }
                                    if (index > 0) add(CustomAccessibilityAction("Move up") {
                                        draft = draft.move(route, section, index - 1); true
                                    })
                                    if (index < routes.lastIndex) add(CustomAccessibilityAction("Move down") {
                                        draft = draft.move(route, section, index + 1); true
                                    })
                                }
                            }
                            .padding(start = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                            Icon(entry.icon, null, Modifier.size(21.dp), tint = colors.onVariant)
                            Text(entry.label, Modifier.weight(1f).padding(start = 12.dp), style = TimeboxTheme.type.body, color = colors.on)
                            DropdownMenu(expanded = expanded, onDismissRequest = { expanded = false }) {
                                actions.forEach { (label, destination) ->
                                    DropdownMenuItem(text = { Text(label) }, onClick = { moveTo(destination) })
                                }
                            }
                            Box(Modifier.size(48.dp).pointerInput(route, draft) {
                                detectDragGestures(
                                    onDragStart = { drag = ShortcutDrag(draft, route, heights, emptyHeight) },
                                    onDragCancel = { reset() },
                                    onDragEnd = {
                                        preview?.let { draft = it.layout }
                                        reset()
                                    },
                                ) { change, delta ->
                                    change.consume()
                                    offset += delta.y
                                    preview = drag?.at(offset)
                                }
                            }, contentAlignment = Alignment.Center) {
                                Icon(Icons.Outlined.DragIndicator, null, tint = colors.onVariant)
                            }
                        }
                    }
                }
            }
            val footerShift = previewShift("end2", drag, preview)
            TextButton(onClick = { draft = NavigationLayout.decode(null) },
                modifier = Modifier.graphicsLayer { translationY = footerShift }.padding(vertical = 12.dp)) {
                Text("Restore defaults", color = colors.on)
            }
        }
    }
}

@Composable
private fun previewShift(id: String, drag: ShortcutDrag?, preview: ShortcutPositions?): Float {
    val shift = if (drag == null || preview == null) 0 else preview.top.getValue(id) - drag.start.top.getValue(id)
    val animated by animateFloatAsState(shift.toFloat(), tween(160), label = "Shortcut position")
    return if (drag == null) 0f else animated
}
