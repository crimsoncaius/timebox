package com.timebox.android.ui.calendar

import androidx.compose.foundation.layout.Row
import androidx.compose.material3.Button
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import com.timebox.android.TimeboxApplication
import com.timebox.android.data.TimeBlock
import com.timebox.android.data.apiError
import com.timebox.android.data.toApiErrorException
import com.timebox.android.ui.day.ActivityTimeField
import com.timebox.android.ui.day.ActivityTimeValue
import com.timebox.android.ui.theme.TimeboxTheme
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import retrofit2.HttpException
import java.time.ZoneId

@Composable
internal fun GoogleEventMove(
    block: TimeBlock,
    zone: ZoneId,
    enabled: Boolean,
    onOpenSettings: () -> Unit,
    onChanged: (String?) -> Unit,
) {
    if (block.googleCalendar?.move == "needs_consent") {
        TextButton(onClick = onOpenSettings, enabled = enabled) { Text("Enable Google event moves in Settings") }
        return
    }
    if (block.googleCalendar?.move != "ready") return
    val original = block.planStartAt ?: return
    val app = LocalContext.current.applicationContext as? TimeboxApplication ?: return
    val repository = com.timebox.android.ui.LocalAccountPlanner.current?.repository ?: app.repository
    val scope = rememberCoroutineScope()
    var open by remember(block.id) { mutableStateOf(false) }
    var start by remember(block.id) { mutableStateOf(ActivityTimeValue.from(original, zone)) }
    var review by remember(block.id) { mutableStateOf<JsonObject?>(null) }
    var busy by remember(block.id) { mutableStateOf(false) }
    var error by remember(block.id) { mutableStateOf<String?>(null) }

    fun submit() {
        if (busy) return
        val confirmation = review
        scope.launch {
            busy = true
            error = null
            try {
                val reply = repository.googleCalendarAction("move", buildJsonObject {
                    put("block_id", block.id)
                    put("start_at", start.resolve(zone).toString())
                    confirmation?.s("preview")?.let { put("preview", it) }
                })
                if (confirmation == null) {
                    check(reply.s("preview") != null) { "Couldn’t review the Google event move." }
                    review = reply
                } else {
                    open = false
                    review = null
                    onChanged(reply.s("message"))
                }
            } catch (cause: CancellationException) {
                throw cause
            } catch (cause: Exception) {
                val message = when {
                    cause is HttpException -> cause.toApiErrorException().apiError.message
                    confirmation != null -> "Couldn’t verify the move in Google Calendar. Refresh before trying again."
                    else -> cause.apiError.message
                }
                error = message
                if (confirmation != null) {
                    review = null
                    onChanged(message)
                }
            } finally {
                busy = false
            }
        }
    }

    TextButton(enabled = enabled, onClick = {
        start = ActivityTimeValue.from(original, zone)
        open = true
    }) { Text("Move in Google Calendar") }
    if (open) CalendarDialog(onDismiss = {
        if (!busy) {
            open = false
            review = null
            error = null
        }
    }) {
        Text("Move ${block.name ?: "event"}", style = TimeboxTheme.type.sectionTitle)
        val current = review
        if (current == null) {
            ActivityTimeField("New start", start, zone, compact = true, enabled = !busy) { start = it }
        } else {
            current.strings("details").forEach { Text(it, style = TimeboxTheme.type.bodySmall) }
        }
        error?.let { Text(it, color = TimeboxTheme.colors.error, style = TimeboxTheme.type.bodySmall) }
        Row {
            TextButton(enabled = !busy, onClick = {
                error = null
                if (current != null) review = null else open = false
            }) { Text(if (current != null) "Back" else "Cancel") }
            Button(enabled = !busy, onClick = ::submit) {
                Text(if (busy) "Checking Google…" else if (current == null) "Review move" else "Move in Google Calendar")
            }
        }
    }
}
