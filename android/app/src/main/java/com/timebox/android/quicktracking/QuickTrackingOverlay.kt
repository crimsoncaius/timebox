package com.timebox.android.quicktracking

import androidx.compose.animation.Crossfade
import androidx.compose.animation.animateContentSize
import androidx.compose.animation.core.*
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import com.timebox.android.data.remote.TaskTypeDto
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.GraphicEq
import androidx.compose.material.icons.outlined.Keyboard
import androidx.compose.material.icons.outlined.Mic
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.semantics.*
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import com.timebox.android.ui.theme.TimeboxShapes
import com.timebox.android.ui.assistant.AssistantSteps
import com.timebox.android.ui.theme.TimeboxTheme
import kotlin.math.PI
import kotlin.math.sin

/** Only the level affects the bars. Never display partial or final voice input over other apps. */
@Composable
private fun ListeningWaveform(level: Float) {
    val color = TimeboxTheme.colors.done
    val amplitude by animateFloatAsState(level, tween(100), label = "Voice level")
    val phase by rememberInfiniteTransition(label = "Listening").animateFloat(
        0f, (2 * PI).toFloat(), infiniteRepeatable(tween(1600, easing = LinearEasing)), label = "Wave motion",
    )
    Canvas(Modifier.width(252.dp).height(44.dp)) {
        val spacing = size.width / 35
        val stroke = minOf(3.dp.toPx(), spacing * .55f)
        for (i in 0 until 35) {
            val x = (i + .5f) * spacing
            val envelope = sin(PI.toFloat() * x / size.width)
            val pulse = .5f + .5f * sin(i * 2.4f + phase)
            val half = (size.height - stroke) / 2 * envelope * (.12f + .88f * pulse) * (.48f + .52f * amplitude)
            drawLine(color, Offset(x, center.y - half), Offset(x, center.y + half), stroke, StrokeCap.Round)
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun QuickTrackingOverlay(
    capture: QuickCaptureState,
    listening: Boolean,
    speechStatus: String?,
    hasSettings: Boolean,
    onClose: () -> Unit,
    onRetry: () -> Unit,
    onSettings: () -> Unit,
    onSpeakAgain: () -> Unit = onRetry,
    typing: Boolean = false,
    onType: () -> Unit = {},
    onSpeak: () -> Unit = {},
    onSubmitText: (String) -> Unit = {},
    onUndo: () -> Unit = {},
    onChangeType: () -> Unit = {},
    onAssistant: () -> Unit = {},
    onStop: () -> Unit = {},
    onReview: (() -> Unit)? = null,
    onExpand: (Boolean) -> Unit = {},
    level: Float = 0f,
    finishing: Boolean = false,
    voiceNotice: String? = null,
) {
    var draft by if (com.timebox.android.BuildConfig.MULTI_USER) remember { mutableStateOf("") }
        else rememberSaveable { mutableStateOf("") }
    val assistantReady = capture.assistantRequest != null
    val idle = !capture.busy && !capture.saved && !assistantReady && onReview == null
    val showEditor = typing && idle
    val error = if (idle && !listening) speechStatus ?: capture.message else null
    val reviewing = capture.failureId != null && capture.text.isNotBlank()
    val colors = TimeboxTheme.colors
    val type = TimeboxTheme.type
    val keyboard = LocalSoftwareKeyboardController.current
    val status = when {
        onReview != null -> "Unlock to review this change."
        assistantReady -> "Assistant request ready"
        capture.saved -> capture.message ?: "Activity recorded"
        capture.busy -> capture.message ?: "Checking request"
        listening -> speechStatus ?: "Listening…"
        error != null -> error
        else -> "Preparing microphone…"
    }
    Box(Modifier.fillMaxSize()) {
        Box(Modifier.fillMaxWidth().windowInsetsTopHeight(WindowInsets.statusBars).background(Color.Black.copy(alpha = .6f)))
        Box(Modifier.align(Alignment.BottomCenter).fillMaxWidth()
            .background(Brush.verticalGradient(0f to Color.Transparent, 1f to Color.Black.copy(alpha = .85f)))
            .navigationBarsPadding().imePadding().verticalScroll(rememberScrollState())
            .padding(top = 32.dp, bottom = 24.dp), contentAlignment = Alignment.BottomCenter) {
            Surface(Modifier.widthIn(max = 600.dp).fillMaxWidth().padding(horizontal = 12.dp),
                color = colors.raised, contentColor = colors.on, shape = RoundedCornerShape(24.dp)) {
                Column(Modifier.animateContentSize(tween(220)).padding(horizontal = 16.dp, vertical = 6.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Icon(Icons.Outlined.GraphicEq, null, Modifier.size(22.dp), tint = colors.done)
                        Text("Assistant", Modifier.weight(1f).padding(start = 8.dp), style = type.sectionTitle)
                        IconButton(onClick = onClose) {
                            Icon(Icons.Outlined.Close, if (showEditor) "Close Quick Tracking" else "Close voice tracking")
                        }
                    }
                    Box(Modifier.fillMaxWidth().heightIn(min = 108.dp), contentAlignment = Alignment.Center) {
                        if (showEditor) {
                            val focus = remember { FocusRequester() }
                            LaunchedEffect(focus) { focus.requestFocus(); keyboard?.show() }
                            Column(Modifier.padding(vertical = 8.dp)) {
                                OutlinedTextField(draft, { if (it.length <= 4000) draft = it },
                                    modifier = Modifier.fillMaxWidth().focusRequester(focus),
                                    label = { Text("Activity to record") }, maxLines = 3)
                                error?.let { Text(it, color = colors.error, modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite }) }
                                if (reviewing) TextButton(onClick = onRetry) { Text("Review command") }
                            }
                        } else Crossfade(listening && !finishing, animationSpec = tween(180), label = "Voice capture") { recording ->
                            if (recording) {
                                Column(Modifier.fillMaxWidth(), horizontalAlignment = Alignment.CenterHorizontally,
                                    verticalArrangement = Arrangement.spacedBy(8.dp)) {
                                    Text("Listening…", style = type.sectionTitle, modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite })
                                    ListeningWaveform(level)
                                }
                            } else Column(Modifier.fillMaxWidth(), horizontalAlignment = Alignment.CenterHorizontally) {
                                if (capture.saved || capture.steps.isEmpty()) {
                                    Text(status, Modifier.fillMaxWidth().semantics {
                                        if (capture.message == null && (capture.busy || capture.saved)) contentDescription = status
                                        liveRegion = LiveRegionMode.Polite
                                    }.background(if (capture.saved) colors.doneTint else Color.Transparent, RoundedCornerShape(14.dp))
                                        .padding(10.dp), textAlign = if (capture.saved) TextAlign.Start else TextAlign.Center,
                                        style = type.body, color = if (error != null) colors.error else colors.on)
                                }
                                AssistantSteps(capture.steps, capture.busy, onExpand)
                            }
                        }
                    }
                    if (!showEditor && voiceNotice != null) com.timebox.android.ui.VoiceNotice(voiceNotice)
                    HorizontalDivider(color = colors.hairline)
                    FlowRow(Modifier.fillMaxWidth().heightIn(min = 56.dp).padding(vertical = 4.dp),
                        horizontalArrangement = Arrangement.spacedBy(4.dp, Alignment.End),
                        verticalArrangement = Arrangement.Center) {
                        when {
                            showEditor -> {
                                TextButton(onClick = { keyboard?.hide(); onSpeak() }) {
                                    Icon(Icons.Outlined.Mic, null, Modifier.size(18.dp))
                                    Text("Use mic", Modifier.padding(start = 6.dp))
                                }
                                Spacer(Modifier.weight(1f))
                                Button(onClick = { keyboard?.hide(); onSubmitText(draft.trim()) },
                                    enabled = draft.isNotBlank()) { Text("Record") }
                            }
                            capture.busy -> if (capture.canStop) FilledTonalButton(onClick = onStop) { Text("Stop") }
                            capture.saved -> {
                                capture.typeOffer?.let { TextButton(onClick = onChangeType) { Text(it.action) } }
                                if (capture.undoId != null) TextButton(onClick = onUndo) { Text("Undo") }
                                Spacer(Modifier.weight(1f))
                                Button(onClick = onClose) { Text("Done") }
                            }
                            onReview != null -> Button(onClick = onReview) { Text("Review change") }
                            assistantReady -> Button(onClick = onAssistant) { Text("Open Assistant") }
                            else -> {
                                TextButton(onClick = onType) {
                                    Icon(Icons.Outlined.Keyboard, null, Modifier.size(18.dp))
                                    Text("Type activity", Modifier.padding(start = 6.dp))
                                }
                                Spacer(Modifier.weight(1f))
                                if (error == null) {
                                    FilledTonalButton(onClick = onClose) { Text("Cancel") }
                                } else {
                                    if (capture.failureId != null || capture.text.isBlank()) {
                                        FilledTonalButton(onClick = onRetry) {
                                            Text(if (speechStatus == null && reviewing) "Review command" else "Retry")
                                        }
                                    }
                                    if (hasSettings) TextButton(onClick = onSettings) { Text("Settings") }
                                    else if (speechStatus == null && capture.text.isNotBlank()) {
                                        TextButton(onClick = onSpeakAgain) { Text("Speak again") }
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

@Composable
internal fun QuickTypePicker(
    offer: QuickTypeOffer, busy: Boolean, error: String?, close: () -> Unit, choose: (TaskTypeDto) -> Unit,
) {
    var search by remember { mutableStateOf("") }
    val matches = offer.choices.filter { it.quickLabel().contains(search.trim(), ignoreCase = true) }
    Dialog(onDismissRequest = { if (!busy) close() }) {
        Surface(shape = TimeboxShapes.group, color = TimeboxTheme.colors.raised, contentColor = TimeboxTheme.colors.on) {
            Column(Modifier.fillMaxWidth().padding(20.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(offer.action, style = TimeboxTheme.type.sectionTitle)
                OutlinedTextField(search, { search = it }, enabled = !busy, singleLine = true,
                    modifier = Modifier.fillMaxWidth(), label = { Text("Search Task Types") })
                if (busy) LinearProgressIndicator(Modifier.fillMaxWidth())
                if (error != null) Text(error, color = TimeboxTheme.colors.error)
                if (matches.isEmpty()) Text("No matching Task Types")
                LazyColumn(Modifier.weight(1f, fill = false).heightIn(max = 340.dp)) {
                    items(matches, key = { it.id }) { item ->
                        TextButton(onClick = { choose(item) }, enabled = !busy && item.id != offer.selected.id,
                            modifier = Modifier.fillMaxWidth()) {
                            Text(item.quickLabel(), Modifier.weight(1f))
                            if (item.id == offer.selected.id) Text("Selected")
                        }
                    }
                }
                TextButton(onClick = close, enabled = !busy) { Text("Cancel") }
            }
        }
    }
}
