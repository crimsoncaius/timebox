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
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.timebox.android.ui.theme.TimeboxTheme
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonPrimitive

internal data class Reschedule(val title: String, val previous: String, val current: String)

private fun JsonObject.reschedule(): Reschedule? {
    val change = get("reschedule") as? JsonObject ?: return null
    fun field(key: String) = (change[key] as? JsonPrimitive)?.contentOrNull?.takeIf { it.isNotBlank() }
    return Reschedule(field("title") ?: return null, field("previous") ?: return null, field("current") ?: return null)
}

internal data class DockCaption(
    val transcript: String,
    val reply: String,
    val action: String? = null,
    val capturing: Boolean = false,
    val error: Boolean = false,
    val streaming: Boolean = false,
    val steps: List<AssistantStep> = emptyList(),
    val reschedule: Reschedule? = null,
    val saved: Boolean = false,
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
    val saved = status == "Complete" && trackingResult?.get("status")?.jsonPrimitive?.contentOrNull == "recorded"
    return DockCaption(question, reply, if (review) "Review" else "Open",
        error = status == "Interrupted", streaming = status.isEmpty(), steps = steps, saved = saved,
        reschedule = if (saved) trackingResult?.reschedule() else null)
}

@Composable
internal fun AssistantDockCaptions(caption: DockCaption, onOpen: () -> Unit, onDismiss: () -> Unit, onStop: (() -> Unit)? = null,
                                   onUndo: (() -> Unit)? = null, onExpand: (Boolean) -> Unit = {},
                                   recovery: (@Composable () -> Unit)? = null) {
    val colors = TimeboxTheme.colors
    val type = TimeboxTheme.type
    if (!caption.capturing && (caption.streaming || caption.steps.isNotEmpty() || caption.saved || caption.error)) {
        LiveActionPanel(caption, onOpen, onDismiss, onStop, onUndo, onExpand, recovery)
        return
    }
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

@Composable
private fun LiveActionPanel(caption: DockCaption, onOpen: () -> Unit, onDismiss: () -> Unit,
                            onStop: (() -> Unit)?, onUndo: (() -> Unit)?, onExpand: (Boolean) -> Unit,
                            recovery: (@Composable () -> Unit)?) {
    val colors = TimeboxTheme.colors
    val type = TimeboxTheme.type
    Surface(
        Modifier.widthIn(max = 600.dp).fillMaxWidth().padding(horizontal = 10.dp, vertical = 4.dp),
        shape = RoundedCornerShape(24.dp), color = colors.raised, contentColor = colors.on,
        border = BorderStroke(1.dp, colors.hairline), shadowElevation = 3.dp,
    ) {
        Column(Modifier.padding(start = 16.dp, end = 12.dp, bottom = 8.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Outlined.GraphicEq, null, Modifier.size(20.dp))
                Text(if (caption.saved) "Change saved" else "Assistant", Modifier.weight(1f).padding(start = 8.dp),
                    style = type.sectionTitle)
                IconButton(onClick = onDismiss) { Icon(Icons.Outlined.Close, "Dismiss captions") }
            }
            if (!caption.saved) Text(caption.transcript, Modifier.padding(bottom = 8.dp),
                style = type.body, maxLines = 2, overflow = TextOverflow.Ellipsis)
            if (caption.saved) {
                Surface(shape = RoundedCornerShape(14.dp), color = colors.plannedBlock, contentColor = colors.planned) {
                    Column(Modifier.fillMaxWidth().padding(12.dp).semantics { liveRegion = LiveRegionMode.Polite }) {
                        val change = caption.reschedule
                        if (change != null) {
                            Text(change.title, style = type.sectionTitle, maxLines = 2,
                                overflow = TextOverflow.Ellipsis)
                            Text(change.previous, style = type.bodySmall,
                                textDecoration = TextDecoration.LineThrough)
                            Text(change.current, style = type.body)
                        } else Text(caption.reply, style = type.body, maxLines = 3, overflow = TextOverflow.Ellipsis)
                    }
                }
            }
            if (caption.streaming) AssistantSteps(caption.steps, running = true)
            if (!caption.saved && (!caption.streaming || caption.steps.none { it.ok == null })) {
                Row(Modifier.heightIn(min = 36.dp), verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    if (caption.streaming) CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
                    Text(caption.reply, Modifier.semantics { liveRegion = LiveRegionMode.Polite }, style = type.button,
                        color = if (caption.error) colors.error else colors.on, maxLines = 3, overflow = TextOverflow.Ellipsis)
                }
            }
            if (caption.error) AssistantSteps(caption.steps, running = false, onExpand = onExpand)
            HorizontalDivider(Modifier.padding(vertical = 6.dp), color = colors.hairline)
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                if (onUndo != null) TextButton(onClick = onUndo) { Text("Undo") }
                Spacer(Modifier.weight(1f))
                TextButton(onClick = onOpen) { Text(caption.action ?: "Open") }
                recovery?.invoke()
                if (onStop != null) FilledTonalButton(onClick = onStop) {
                    Icon(Icons.Outlined.Stop, "Stop Ambient Assistant", Modifier.size(18.dp))
                    Text("Stop")
                } else if (caption.saved) Button(onClick = onDismiss) { Text("Done") }
            }
        }
    }
}
