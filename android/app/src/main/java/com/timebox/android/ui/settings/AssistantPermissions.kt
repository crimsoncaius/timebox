package com.timebox.android.ui.settings

import androidx.compose.material3.*
import androidx.compose.runtime.*
import com.timebox.android.ui.assistant.AssistantController
import com.timebox.android.ui.assistant.field
import com.timebox.android.ui.components.SettingRow
import com.timebox.android.ui.components.TimeboxSwitch
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.json.*

private val modes = linkedMapOf("ask" to "Always ask", "automatic" to "Automatic", "custom" to "Custom")
private val categories = linkedMapOf(
    "create" to "Create tasks", "edit" to "Edit tasks", "complete" to "Complete tasks",
    "trash" to "Move tasks to Trash", "schedule" to "Schedule blocks", "recording" to "Change recorded time",
    "tracking" to "Start or stop tracking", "habits" to "Update habits",
)

internal val LocalAssistantPermissions = compositionLocalOf<AssistantPermissions?> { null }

internal class AssistantPermissions(private val controller: AssistantController, private val server: String) {
    var value by mutableStateOf<JsonObject?>(null)
        private set
    var issue by mutableStateOf<String?>(null)
    var saving by mutableStateOf(false)
    val label get() = value?.field("mode")?.let(modes::get).orEmpty()
    val automatic get() = value?.field("expanded") == "true" && value?.field("mode") != "ask" &&
        value?.field("paused_until") == null
    private fun receive(row: JsonObject) {
        if (row.getValue("version").jsonPrimitive.long >= (value?.field("version")?.toLong() ?: 0)) value = row
    }

    suspend fun refresh(restricted: Boolean = false) {
        try {
            val api = controller.commandTransport(server)
            val current = api.reviewRequest("preferences")
            receive(if (restricted && current.field("version") == "0") api.reviewRequest("preferences",
                buildJsonObject { put("version", 0); put("mode", "ask") }) else current)
            issue = null
        } catch (e: CancellationException) { throw e }
        catch (_: Exception) { issue = "Could not load Assistant settings." }
    }

    suspend fun save(update: JsonObjectBuilder.() -> Unit) {
        if (saving) return
        val before = value ?: return
        saving = true
        try {
            receive(controller.commandTransport(server).reviewRequest("preferences", buildJsonObject {
                put("version", before.getValue("version")); update()
            }))
            issue = null
        } catch (e: CancellationException) { throw e }
        catch (_: Exception) {
            refresh()
            issue = "Could not save. Check the latest settings and try again."
        } finally { saving = false }
    }
}

@Composable
internal fun ConfirmationControls() {
    val model = LocalAssistantPermissions.current ?: return
    val scope = rememberCoroutineScope()
    LaunchedEffect(model) {
        while (true) { model.refresh(); delay(15000) }
    }
    model.issue?.let { Text(it, color = MaterialTheme.colorScheme.error) }
    val row = model.value ?: return
    val allow = row.getValue("categories").jsonArray.map { it.jsonPrimitive.content }.toSet()
    val mode = row.field("mode")
    val paused = row.field("paused_until") != null
    var menu by remember { mutableStateOf(false) }
    val detail = when {
        mode == "ask" -> "Review every change before it is saved."
        row.field("expanded") == "true" -> "Automatically save clear, reversible requests affecting up to five items."
        else -> "Automatic changes are limited to the actions available on this server."
    }
    SettingRow("Confirm changes", detail) {
        androidx.compose.foundation.layout.Box {
            TextButton({ menu = true }, enabled = !model.saving) { Text(model.label + " ▾") }
            DropdownMenu(menu, { menu = false }) {
                modes.forEach { (key, name) ->
                    DropdownMenuItem(text = { Text(name) }, onClick = {
                        menu = false
                        scope.launch { model.save { put("mode", key) } }
                    })
                }
            }
        }
    }
    if (mode == "custom") categories.forEach { (key, label) ->
        SettingRow(label, "") {
            TimeboxSwitch(key in allow, { enabled ->
                val next = if (enabled) allow + key else allow - key
                scope.launch { model.save { put("categories", JsonArray(next.map(::JsonPrimitive))) } }
            }, label, enabled = !model.saving)
        }
    }
    if (mode != "ask" || paused) {
        val until = row.field("paused_until")?.let { java.time.Instant.parse(it).atZone(java.time.ZoneId.systemDefault())
            .format(java.time.format.DateTimeFormatter.ofLocalizedTime(java.time.format.FormatStyle.SHORT)) }
        SettingRow("Pause automatic changes", if (paused) "Paused until $until" else "For one hour, prepare changes for review.") {
            TimeboxSwitch(paused, { pause -> scope.launch { model.save { put("pause", pause) } } },
                "Pause automatic changes", enabled = !model.saving)
        }
    }
}
