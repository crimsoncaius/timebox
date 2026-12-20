package com.timebox.android.ui.components

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.layout.layout
import androidx.compose.ui.semantics.*
import androidx.compose.ui.unit.dp
import androidx.compose.ui.util.lerp
import com.timebox.android.ui.theme.TimeboxTheme

@Composable
internal fun NavigationMenu(
    route: String, name: String, layout: NavigationLayout, onClose: () -> Unit, onSelect: (String) -> Unit,
    onEdit: () -> Unit, open: Boolean, progress: State<Float>, assistant: (@Composable () -> Unit)?,
) {
    BackHandler(enabled = open, onBack = onClose)
    val colors = TimeboxTheme.colors
    val shape = RoundedCornerShape(30.dp)
    val closedWidth = dockWidth(layout.pinned.size)
    Box(Modifier.fillMaxSize().then(if (open) Modifier else Modifier.clearAndSetSemantics {})) {
        Box(Modifier.matchParentSize()
            .clickable(remember { MutableInteractionSource() }, indication = null, onClick = onClose)
            .semantics { contentDescription = "Close navigation" })
        Row(Modifier.align(Alignment.BottomCenter).statusBarsPadding().navigationBarsPadding()
            .padding(start = 12.dp, end = 12.dp, bottom = 8.dp, top = 12.dp),
            horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.Bottom) {
            Box(Modifier.weight(1f, fill = false).widthIn(max = dockWidth(3))
                .shadow(12.dp, shape).clip(shape).navigationGlass().border(1.dp, colors.hairline, shape)
                .semantics { dismiss { onClose(); true } }) {
                // Measure the directory at full size. Reveal it from the dock without stretching text.
                Box(Modifier.layout { measurable, constraints ->
                    val page = measurable.measure(constraints)
                    val width = lerp(minOf(closedWidth.roundToPx(), page.width), page.width, progress.value)
                    val height = lerp(minOf(dockSlotSize.roundToPx(), page.height), page.height, progress.value)
                    layout(width, height) { page.placeRelative(0, 0) }
                }.graphicsLayer { alpha = ((progress.value - .3f) / .7f).coerceIn(0f, 1f) }) {
                    NavigationDirectory(route, { if (open) onSelect(it) }, { if (open) onEdit() }, layout, name)
                }
                if (progress.value < .35f) {
                    ShortcutStrip(layout.pinned, route, {}, {}, Modifier.align(Alignment.BottomCenter)
                        .width(closedWidth).clearAndSetSemantics {}
                        .graphicsLayer { alpha = 1f - progress.value / .35f })
                }
            }
            assistant?.invoke()
        }
    }
}
