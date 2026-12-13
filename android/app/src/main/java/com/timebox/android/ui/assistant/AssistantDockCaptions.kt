package com.timebox.android.ui.assistant

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.AutoAwesome
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.GraphicEq
import androidx.compose.material.icons.outlined.Mic
import androidx.compose.material.icons.outlined.Stop
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.timebox.android.ui.theme.TimeboxTheme
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonPrimitive

internal data class DockCaption(
    val transcript: String,
    val reply: String,
    val action: String? = null,
    val capturing: Boolean = false,
    val error: Boolean = false,
    val streaming: Boolean = false,
)

internal fun AssistantExchange.trackingFeedback(): String? {
    val result = trackingResult ?: return null
    result["message"]?.jsonPrimitive?.contentOrNull?.let { return it }
    if (result["status"]?.jsonPrimitive?.contentOrNull == "undone") return "Activity change undone."
    if (result["status"]?.jsonPrimitive?.contentOrNull != "recorded") return null
    val name = result["name"]?.jsonPrimitive?.contentOrNull ?: return "Activity updated."
    return when (result["action"]?.jsonPrimitive?.contentOrNull) {
        "start" -> "Started tracking $name."
        "switch" -> "Switched to $name."
        "stop" -> "Stopped tracking $name."
        else -> "Recorded $name."
    }
}

internal fun AssistantExchange.dockCaption(): DockCaption {
    val review = status == "Complete" && hasProposal
    val reply = when (status) {
        "Interrupted" -> error ?: "Assistant response interrupted."
        "Stopped" -> "Assistant stopped."
        else -> {
            val line = answer.lineSequence().firstOrNull { it.isNotBlank() }?.trim().orEmpty()
            when {
                line.isNotEmpty() -> markdownInline(parseAssistantMarkdown(line.take(256)), Color.Unspecified)
                    .text.ifBlank { line.take(256) }
                review -> "Review the proposed changes."
                status == "Complete" -> "Response ready."
                else -> "Assistant is working…"
            }
        }
    }
    return DockCaption(question, reply, if (review) "Review" else "Open",
        error = status == "Interrupted", streaming = status.isEmpty())
}

@Composable
internal fun AssistantDockCaptions(caption: DockCaption, onOpen: () -> Unit, onDismiss: () -> Unit, onStop: (() -> Unit)? = null) {
    val colors = TimeboxTheme.colors
    val type = TimeboxTheme.type
    Surface(
        modifier = Modifier.widthIn(max = 600.dp).fillMaxWidth().padding(horizontal = 12.dp, vertical = 4.dp),
        shape = RoundedCornerShape(20.dp), color = colors.raised,
        border = BorderStroke(1.dp, colors.hairline), shadowElevation = 2.dp,
    ) {
        Column(Modifier.padding(start = 14.dp, end = 6.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Icon(Icons.Outlined.Mic, "You", Modifier.size(16.dp), tint = colors.onVariant)
                if (caption.capturing && caption.transcript.isNotEmpty()) {
                    val scroll = rememberScrollState()
                    LaunchedEffect(scroll.maxValue) { scroll.scrollTo(scroll.maxValue) }
                    Text(caption.transcript, Modifier.weight(1f).horizontalScroll(scroll),
                        style = type.label, color = colors.on, maxLines = 1)
                } else {
                    Text(caption.transcript.ifEmpty { "Voice input" }, Modifier.weight(1f),
                        style = type.body, color = colors.onVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
                if (onStop != null) IconButton(onClick = onStop) {
                    Icon(Icons.Outlined.Stop, "Stop Ambient Assistant", Modifier.size(18.dp), tint = colors.onVariant)
                }
                IconButton(onClick = onDismiss) {
                    Icon(Icons.Outlined.Close, if (caption.capturing) "Cancel voice input" else "Dismiss captions",
                        Modifier.size(18.dp), tint = colors.onVariant)
                }
            }
            Row(Modifier.heightIn(min = 44.dp).padding(end = 6.dp, bottom = 4.dp),
                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Icon(if (caption.capturing) Icons.Outlined.GraphicEq else Icons.Outlined.AutoAwesome,
                    if (caption.capturing) null else "Assistant", Modifier.size(16.dp),
                    tint = if (caption.error) colors.error else colors.accent)
                Text(caption.reply, Modifier.weight(1f).semantics {
                    if (!caption.streaming) liveRegion = if (caption.error) LiveRegionMode.Assertive else LiveRegionMode.Polite
                }, style = type.button, maxLines = 2, overflow = TextOverflow.Ellipsis,
                    color = when {
                        caption.error -> colors.error
                        caption.capturing -> colors.accent
                        else -> colors.on
                    })
                caption.action?.let { label ->
                    TextButton(onClick = onOpen, colors = ButtonDefaults.textButtonColors(
                        containerColor = colors.accentTint, contentColor = colors.accent),
                        contentPadding = PaddingValues(horizontal = 14.dp, vertical = 4.dp)) {
                        Text(label, style = type.label)
                    }
                }
            }
        }
    }
}
