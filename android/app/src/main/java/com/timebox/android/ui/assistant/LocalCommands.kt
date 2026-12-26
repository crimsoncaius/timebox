package com.timebox.android.ui.assistant

import java.util.Base64
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.timebox.android.data.DraftStorage
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.UUID
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch
import kotlinx.serialization.json.*

internal const val savedLocally = "Saved on this device · Waiting for connection. Open Notifications to edit or cancel."
internal const val voicePending = "Saved on this device · Pending transcription. Open Notifications to retry."

/** AccountStorage binds this encrypted, atomic file to the planner and deployment. */
internal class LocalCommands(private val file: DraftStorage, private val serverSelected: () -> Boolean = { true }, private val remote: suspend (ByteArray) -> String) {
    var issue by mutableStateOf<String?>(null)
    private var blocked = false
    private var data by mutableStateOf(try {
        file.load()?.let { Json.parseToJsonElement(it).jsonObject } ?: buildJsonObject {}
    } catch (_: Exception) {
        blocked = true
        issue = "Unlock this device to recover saved commands."
        buildJsonObject {}
    })
    private val busy = mutableStateMapOf<String, Boolean>()
    val pending get() = blocked || data.keys.any { it != "anchor" }
    val rows get() = data.filterKeys { it != "anchor" && it !in busy }.mapValues { it.value.jsonObject }

    private fun write(key: String, value: JsonObject?): Boolean {
        if (blocked) return false
        val updated = JsonObject(if (value == null) data - key else data + (key to value))
        return try {
            file.save(updated.toString())
            data = updated
            true
        } catch (_: Exception) {
            issue = "Could not update protected storage. Check device space and try again."
            false
        }
    }

    fun discard(): Boolean = try {
        file.clear()
        data = buildJsonObject {}
        busy.clear()
        true
    } catch (_: Exception) { false }

    private fun capture(reviewed: Boolean = false) = buildJsonObject {
        put("version", 1)
        data["anchor"]?.let { put("anchor", it) }
        put("captured_at", Instant.now().toString())
        put("reviewed", reviewed)
    }

    fun quick(id: String, text: String, at: String): Boolean {
        if (!serverSelected()) return false
        return write(id, buildJsonObject {
            put("body", queuedBody(null, id, text, null, false, false))
            put("capture", JsonObject(capture() + mapOf("quick" to JsonPrimitive(true), "captured_at" to JsonPrimitive(at))))
        })
    }
    fun stage(body: JsonObject) {
        if (!serverSelected()) return
        val id = body.field("run_id") ?: return
        if (write(id, buildJsonObject { put("body", body); put("capture", capture()) })) busy[id] = true
    }
    fun thread(id: String, conversation: String) {
        val row = data[id]?.jsonObject ?: return
        val body = row.getValue("body").jsonObject
        write(id, JsonObject(row + ("body" to JsonObject(body + ("conversation_id" to JsonPrimitive(conversation))))))
    }
    fun wait(id: String): Boolean = busy.remove(id) != null && id in data
    fun remove(id: String) {
        if (id in data) write(id, null)
        busy.remove(id)
    }

    fun audio(pcm: ByteArray, screen: AssistantScreenContext?): Boolean {
        val id = UUID.randomUUID().toString()
        return write(id, buildJsonObject {
            put("body", queuedBody(null, id, "", screen, true, screen != null))
            put("capture", capture())
            put("audio", Base64.getEncoder().encodeToString(pcm))
        })
    }
    suspend fun transcribe(id: String) {
        val row = rows[id] ?: return
        val encoded = row.field("audio") ?: return
        busy[id] = true
        try {
            val text = remote(Base64.getDecoder().decode(encoded))
            require(text.isNotBlank() && text.length <= 4000)
            if (data[id] == row) edit(id, text, transcript = true)
        } catch (cancelled: CancellationException) { throw cancelled }
        catch (_: Exception) { issue = "Check your connection and speech settings, or cancel and record again." }
        finally { busy.remove(id) }
    }
    fun edit(id: String, text: String, transcript: Boolean = false) {
        val row = data[id]?.jsonObject ?: return
        val body = row.getValue("body").jsonObject
        write(id, buildJsonObject {
            put("body", JsonObject(body + ("message" to JsonPrimitive(text))))
            put("capture", if (row.containsKey("state")) capture(true) else row.getValue("capture"))
            if (transcript) put("reason", "Check the transcript before sending.")
        })
    }
    suspend fun reconcile(anchor: JsonObject, api: AssistantTransport) {
        if (data["anchor"]?.jsonObject?.let { old ->
            (old - "server_time") == (anchor - "server_time")
        } != true) write("anchor", anchor)
        if (rows.isEmpty()) return
        if (!serverSelected()) {
            issue = "Reconnect to the original AI provider before sending saved commands."
            return
        }
        for ((id, row) in rows) {
            if (data[id] != row || id in busy || row.containsKey("reason") || row.containsKey("audio")) continue
            busy[id] = true
            try {
                val capture = row.getValue("capture").jsonObject
                val result = if (capture["anchor"] == null || capture.field("version") != "1") buildJsonObject {
                    put("state", "review"); put("reason", "Check the saved time and account before sending.")
                } else api.reviewRequest("commands/reconcile", buildJsonObject {
                    put("body", row.getValue("body"))
                    put("capture", JsonObject(capture + ("checked_at" to JsonPrimitive(Instant.now().toString()))))
                })
                if (data[id] == row) {
                    if (result.field("state") == "accepted") remove(id) else write(id, JsonObject(row + result))
                }
            } catch (cancelled: CancellationException) { throw cancelled }
            catch (e: ReviewRejectedException) {
                if (e.status == 422 && data[id] == row) write(id, JsonObject(row + buildJsonObject {
                    put("state", "review"); put("reason", "This version needs review. Edit the command to continue.")
                })) else return
            } finally { busy.remove(id) }
        }
    }
}

private val commandDate = DateTimeFormatter.ofPattern("d MMM yyyy, HH:mm")

internal fun capturedTime(capture: JsonObject): String {
    val stamp = capture.field("captured_at") ?: return ""
    val id = (capture["anchor"] as? JsonObject)?.field("timezone")
    return runCatching {
        val zone = id?.let { ZoneId.of(it) } ?: ZoneId.systemDefault()
        Instant.parse(stamp).atZone(zone).format(commandDate) + " · " + zone.id
    }.getOrDefault(stamp)
}

@Composable
internal fun LocalCommandRows(queue: LocalCommands) {
    val scope = rememberCoroutineScope()
    queue.issue?.let { Text(it) }
    if (queue.rows.isNotEmpty()) Text("Saved on this device", style = MaterialTheme.typography.titleMedium)
    queue.rows.forEach { (id, row) -> key(id) {
        val audio = row.containsKey("audio")
        val original = row.getValue("body").jsonObject.field("message").orEmpty()
        var text by remember(original) { mutableStateOf(original) }
        Column(Modifier.padding(vertical = 10.dp)) {
            Text(when {
                audio -> "Pending transcription"
                row.field("state") == "expired" -> "Expired"
                row["reason"] != null -> "Review"
                else -> "Waiting for connection"
            })
            row.field("reason")?.let { Text(it) }
            Text(capturedTime(row.getValue("capture").jsonObject), style = MaterialTheme.typography.bodySmall)
            if (!audio) OutlinedTextField(text, { if (it.length <= 4000) text = it }, label = { Text("Command") })
            Row {
                if (audio) TextButton({ scope.launch { queue.transcribe(id) } }) { Text("Retry cloud transcription") }
                else TextButton({ queue.edit(id, text.trim()) }, enabled = text.isNotBlank()) {
                    Text(if (row["reason"] != null) "Review and send" else "Save edit")
                }
                TextButton({ queue.remove(id) }) { Text("Cancel") }
            }
        }
    } }
}
