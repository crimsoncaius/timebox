package com.timebox.android.ui.assistant

import androidx.activity.compose.BackHandler
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.tween
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.ArrowUpward
import androidx.compose.material.icons.outlined.AutoAwesome
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.Stop
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.timebox.android.ui.theme.TimeboxTheme
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull

internal fun AssistantExchange.savedPlanIds(): Set<Int> {
    if (!isDayChange || (trackingResult?.get("status") as? JsonPrimitive)?.contentOrNull != "recorded") return emptySet()
    val ids = trackingResult["planned_block_ids"] as? JsonArray ?: return emptySet()
    return ids.mapNotNullTo(mutableSetOf()) { (it as? JsonPrimitive)?.intOrNull }
}

@Composable
internal fun AssistantTextDock(
    enabled: Boolean,
    onClose: () -> Unit,
    replying: Boolean,
    onSend: (String) -> Unit,
) {
    val colors = TimeboxTheme.colors
    var text by rememberSaveable { mutableStateOf("") }
    val focus = remember { FocusRequester() }
    val ready = enabled && text.isNotBlank()
    BackHandler(onBack = onClose)
    Surface(
        modifier = Modifier.widthIn(max = 600.dp).imePadding().navigationBarsPadding().padding(horizontal = 12.dp, vertical = 8.dp),
        shape = CircleShape, color = colors.raised, contentColor = colors.on, shadowElevation = 6.dp,
    ) {
        Row(Modifier.heightIn(min = 60.dp).padding(horizontal = 6.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onClose) { Icon(Icons.Outlined.Close, "Cancel") }
            BasicTextField(text, { if (it.length <= 4000) text = it }, Modifier.weight(1f).focusRequester(focus),
                textStyle = TimeboxTheme.type.body.copy(color = colors.on), cursorBrush = SolidColor(colors.accent),
                singleLine = true, keyboardOptions = KeyboardOptions(imeAction = ImeAction.Send),
                keyboardActions = KeyboardActions(onSend = { if (ready) onSend(text.trim()) }),
                decorationBox = { field ->
                    Box {
                        if (text.isEmpty()) Text(if (replying) "Your answer" else "Ask Timebox…", style = TimeboxTheme.type.body, color = colors.onVariant)
                        field()
                    }
                })
            FilledIconButton(onClick = { onSend(text.trim()) }, enabled = ready,
                colors = IconButtonDefaults.filledIconButtonColors(containerColor = colors.neutralStrong, contentColor = colors.onNeutralStrong)) {
                Icon(Icons.Outlined.ArrowUpward, "Send")
            }
            LaunchedEffect(Unit) { focus.requestFocus() }
        }
    }
}

@Composable
internal fun AssistantReplyDock(
    message: String,
    reducedMotion: Boolean,
    action: String? = null,
    onAction: () -> Unit = {},
    onDismiss: (() -> Unit)? = null,
    onStop: (() -> Unit)? = null,
) {
    val colors = TimeboxTheme.colors
    val reveal = remember { Animatable(if (reducedMotion) 1f else 0f) }
    LaunchedEffect(reducedMotion) {
        if (reducedMotion) reveal.snapTo(1f) else reveal.animateTo(1f, tween(220))
    }
    Surface(
        modifier = Modifier.widthIn(max = 560.dp).navigationBarsPadding().padding(horizontal = 12.dp, vertical = 8.dp)
            .graphicsLayer {
                alpha = reveal.value
                translationY = (1 - reveal.value) * 10.dp.toPx()
            }.semantics { if (onStop == null) liveRegion = LiveRegionMode.Polite },
        shape = CircleShape, color = colors.raised, contentColor = colors.on, shadowElevation = 6.dp,
    ) {
        Row(Modifier.heightIn(min = 60.dp).padding(start = 16.dp, end = 6.dp), verticalAlignment = Alignment.CenterVertically) {
            if (onStop != null && !reducedMotion) CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp, color = colors.accent)
            else Icon(Icons.Outlined.AutoAwesome, "Timebox Assistant", Modifier.size(20.dp), tint = colors.accent)
            Text(message, Modifier.weight(1f, fill = false).padding(horizontal = 10.dp, vertical = 6.dp),
                style = TimeboxTheme.type.body, maxLines = 2, overflow = TextOverflow.Ellipsis)
            if (action != null) TextButton(onClick = onAction) { Text(action, color = colors.accent) }
            if (onStop != null) IconButton(onClick = onStop) { Icon(Icons.Outlined.Stop, "Stop Assistant") }
            if (onDismiss != null) IconButton(onClick = onDismiss) { Icon(Icons.Outlined.Close, "Dismiss") }
        }
    }
}
