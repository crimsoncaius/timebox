package com.timebox.android.ui.components

import android.os.Build
import androidx.compose.foundation.background
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.BlurEffect
import androidx.compose.ui.graphics.TileMode
import androidx.compose.ui.graphics.drawscope.translate
import androidx.compose.ui.graphics.layer.GraphicsLayer
import androidx.compose.ui.graphics.layer.drawLayer
import androidx.compose.ui.graphics.rememberGraphicsLayer
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.layout.positionInRoot
import androidx.compose.ui.unit.dp
import com.timebox.android.ui.theme.TimeboxTheme

internal val LocalNavigationBackdrop = compositionLocalOf<GraphicsLayer?> { null }

// Record the page once. The dock and menu are siblings, never part of the captured layer.
@Composable
internal fun rememberNavigationBackdrop(): GraphicsLayer? =
    if (Build.VERSION.SDK_INT >= 31) rememberGraphicsLayer() else null

internal fun Modifier.navigationSource(page: GraphicsLayer?): Modifier =
    if (page == null) this else drawWithContent {
        page.record { this@drawWithContent.drawContent() }
        drawLayer(page)
    }

@Composable
internal fun Modifier.navigationGlass(): Modifier {
    val colors = TimeboxTheme.colors
    val page = LocalNavigationBackdrop.current
        ?: return background(colors.low.copy(alpha = .94f))
    val blurred = rememberGraphicsLayer()
    var origin by remember { mutableStateOf(Offset.Zero) }
    val tint = colors.low.copy(alpha = if (colors.isDark) .66f else .77f)
    return onGloballyPositioned { origin = it.positionInRoot() }.drawBehind {
        // Blur only the part behind this surface. Draw labels and controls afterwards.
        val radius = 12.dp.toPx()
        blurred.renderEffect = BlurEffect(radius, radius, TileMode.Clamp)
        blurred.record {
            translate(-origin.x, -origin.y) { drawLayer(page) }
        }
        drawLayer(blurred)
        drawRect(tint)
    }
}
