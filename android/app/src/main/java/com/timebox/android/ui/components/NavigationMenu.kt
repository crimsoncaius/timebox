package com.timebox.android.ui.components

import androidx.activity.compose.BackHandler
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.TransformOrigin
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.semantics.*
import androidx.compose.ui.unit.dp
import com.timebox.android.ui.theme.TimeboxTheme

@Composable
internal fun NavigationMenu(
    route: String, name: String, layout: NavigationLayout, onClose: () -> Unit, onSelect: (String) -> Unit,
    onEdit: () -> Unit, reducedMotion: Boolean, assistant: (@Composable () -> Unit)?,
) {
    var closing by remember { mutableStateOf(false) }
    val dismissMenu = { if (reducedMotion) onClose() else closing = true }
    BackHandler(onBack = dismissMenu)
    val colors = TimeboxTheme.colors
    val shape = RoundedCornerShape(30.dp)
    val progress = remember { Animatable(if (reducedMotion) 1f else 0f) }
    LaunchedEffect(closing) {
        if (closing) {
            progress.animateTo(0f, tween(120))
            onClose()
        } else {
            progress.animateTo(1f, tween(190))
        }
    }
    Box(Modifier.fillMaxSize()) {
        Box(Modifier.matchParentSize()
            .graphicsLayer { alpha = progress.value }
            .background(Color.Black.copy(alpha = .17f))
            .clickable(interactionSource = null, indication = null, onClick = dismissMenu)
            .semantics { contentDescription = "Close navigation" })
        Row(Modifier.align(Alignment.BottomCenter).statusBarsPadding().navigationBarsPadding()
            .padding(start = 12.dp, end = 12.dp, bottom = 8.dp, top = 12.dp),
            horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.Bottom) {
            Box(Modifier.weight(1f, fill = false).widthIn(max = 252.dp).graphicsLayer {
                transformOrigin = TransformOrigin(.85f, 1f)
                scaleY = .86f + .14f * progress.value
                scaleX = .96f + .04f * progress.value
                alpha = progress.value
            }.shadow(12.dp, shape).clip(shape).navigationGlass().border(1.dp, colors.hairline, shape)
                .semantics { dismiss { dismissMenu(); true } }) {
                NavigationDirectory(route, onSelect, onEdit, layout, name)
            }
            assistant?.invoke()
        }
    }
}
