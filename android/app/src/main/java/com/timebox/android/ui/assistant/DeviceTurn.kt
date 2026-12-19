package com.timebox.android.ui.assistant

import com.timebox.android.auth.ChatGPTConnection
import com.timebox.android.auth.chatGPTApi
import com.timebox.android.auth.string
import kotlinx.coroutines.*
import kotlinx.coroutines.channels.Channel
import kotlinx.serialization.json.*
import okhttp3.*
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.IOException

/** Only accept Timebox tool definitions. Never forward arbitrary URLs, headers or hosted tools. */
internal fun devicePayload(input: JsonObject, model: String) = buildJsonObject {
    put("model", model)
    put("store", false)
    put("stream", true)
    put("input", input.getValue("input").jsonArray)
    input["tools"]?.jsonArray?.let { tools ->
        for (group in tools) {
            require(group.jsonObject.string("type") == "namespace" && group.jsonObject.string("name") == "timebox")
            require(group.jsonObject.getValue("tools").jsonArray.all { it.jsonObject.string("type") == "function" })
        }
        put("tools", tools)
    }
    if (input["tool_choice"]?.jsonPrimitive?.content == "required") put("tool_choice", "required")
}

private fun WebSocket.write(frame: JsonObject) {
    if (!send(frame.toString())) throw IOException("Timebox connection closed.")
}

private suspend fun ChatGPTConnection.infer(socket: WebSocket, frame: JsonObject, model: String) {
    val callId = frame.string("call")
    fun emit(type: String, fields: JsonObjectBuilder.() -> Unit = {}) = socket.write(buildJsonObject {
        put("call", callId); put("type", type); fields()
    })
    val payload = devicePayload(frame.getValue("payload").jsonObject, model)
    val bearer = try { token() } catch (e: CancellationException) { throw e } catch (_: Exception) {
        return emit("reconnect")
    }
    val call = http.newCall(Request.Builder().url("$chatGPTApi/responses")
        .header("Authorization", "Bearer $bearer")
        .post(payload.toString().toRequestBody("application/json".toMediaType())).build())
    coroutineScope {
        val cancellation = launch(start = CoroutineStart.UNDISPATCHED) {
            try { awaitCancellation() } finally { call.cancel() }
        }
        try {
            call.execute().use { response ->
                if (!response.isSuccessful) return@coroutineScope emit(when (response.code) {
                    401, 403 -> "reconnect"
                    402, 429 -> "limit"
                    else -> "failed"
                })
                val source = response.body!!.source()
                while (!source.exhausted()) {
                    ensureActive()
                    val line = source.readUtf8Line() ?: break
                    if (!line.startsWith("data: ")) continue
                    val event = Json.parseToJsonElement(line.substring(6)).jsonObject
                    when (val type = event.string("type")) {
                        "response.output_text.delta" -> emit(type) { put("delta", event.string("delta")) }
                        "response.output_item.done" -> {
                            val item = event.getValue("item").jsonObject
                            if (item.string("type") == "function_call") emit(type) {
                                putJsonObject("item") {
                                    for (key in listOf("type", "name", "arguments", "call_id")) put(key, item.string(key))
                                }
                            }
                        }
                        "response.completed" -> return@coroutineScope emit(type)
                        "response.failed", "response.incomplete", "error" -> return@coroutineScope emit("failed")
                    }
                }
                emit("failed")
            }
        } finally { cancellation.cancel() }
    }
}

internal suspend fun ChatGPTConnection.turn(
    client: OkHttpClient, request: Request, model: String, body: JsonObject, conversation: String?,
    deliver: suspend (AssistantEvent) -> Unit,
) = withContext(Dispatchers.IO) {
    val frames = Channel<String>(256)
    val initial = buildJsonObject {
        put("model", model); put("body", body)
        conversation?.let { put("conversation", it) }
    }
    val socket = client.newWebSocket(request, object : WebSocketListener() {
        override fun onOpen(webSocket: WebSocket, response: Response) {
            if (!webSocket.send(initial.toString())) frames.close()
        }
        override fun onMessage(webSocket: WebSocket, text: String) {
            if (!frames.trySend(text).isSuccess) webSocket.cancel()
        }
        override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
            frames.close(IOException(if (response?.code == 404) "Update the Timebox server for ChatGPT on Android."
                else "Could not connect to Timebox for ChatGPT."))
        }
        override fun onClosing(webSocket: WebSocket, code: Int, reason: String) { frames.close() }
    })
    try {
        withTimeout(140_000) {
            var count = 0
            for (text in frames) {
                val frame = Json.parseToJsonElement(text).jsonObject
                when (val kind = frame.string("kind")) {
                    "end" -> return@withTimeout
                    "error" -> throw IOException(frame.string("message"))
                    "infer" -> {
                        check(++count <= 16)
                        infer(socket, frame, model)
                    }
                    else -> deliver(AssistantEvent(kind, frame.getValue("data").jsonObject))
                }
            }
            throw IOException("Timebox disconnected before completing the request.")
        }
    } finally {
        socket.close(1000, null)
        frames.cancel()
    }
}
