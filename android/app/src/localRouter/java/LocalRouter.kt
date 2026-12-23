package com.timebox.android.ui.assistant

import ai.onnxruntime.OnnxTensor
import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtSession
import java.io.File
import java.security.MessageDigest
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject

// Output columns in the training generator's insertion order.
private val pages = listOf("day", "habits", "battle_plan", "chronicle", "trends", "goals",
    "recurring", "task_types", "settings", "change_history")

private var model: LocalRouter? = null

internal suspend fun localRouteLogit(directory: File, screen: AssistantScreenContext, message: String): Float? {
    val column = pages.indexOf(screen.page.name)
    if (column < 0 || screen.selected_ids.isNotEmpty() || screen.end_date != null ||
        message.isBlank() || message.length > 256 || message.any { it !in ' '..'~' }) return null
    return withContext(Dispatchers.IO) {
        try {
            synchronized(pages) {
                val router = model ?: LocalRouter(directory).also { model = it }
                router.score(message, column)?.takeIf { it.isFinite() }
            }
        } catch (_: Exception) {
            null
        } catch (_: LinkageError) {
            null
        }
    }
}

private fun File.verified(hash: String): File {
    val digest = MessageDigest.getInstance("SHA-256")
    inputStream().buffered().use { input ->
        val buffer = ByteArray(65536)
        while (true) {
            val count = input.read(buffer)
            if (count < 0) break
            digest.update(buffer, 0, count)
        }
    }
    require(digest.digest().joinToString("") { "%02x".format(it) } == hash)
    return this
}

private class LocalRouter(directory: File) {
    private val path = File(directory, "ts150-dense.onnx")
        .verified("1cf14344f31e19edea8c4395ec5e3465f066ac6e29a20bf2feb052bcaf424e86")
    private val tokenizer = ByteBpe(JSONObject(File(directory, "ts150-tokenizer.json")
        .verified("858fe1cd418807d6c71c01e24b6d3239a224a1e3c995472fef20841e09eab056").readText()))
    private val env = OrtEnvironment.getEnvironment()
    private val session = OrtSession.SessionOptions().use {
        it.setIntraOpNumThreads(1)
        it.setInterOpNumThreads(1)
        env.createSession(path.absolutePath, it)
    }

    fun score(message: String, column: Int): Float? {
        val ids = tokenizer.encode(message) ?: return null
        val mask = BooleanArray(ids.size) { ids[it] != 50283L }
        OnnxTensor.createTensor(env, arrayOf(ids)).use { tokens ->
            OnnxTensor.createTensor(env, arrayOf(mask)).use { padding ->
                session.run(mapOf("ids" to tokens, "pad_mask" to padding)).use {
                    return (it[0] as OnnxTensor).floatBuffer.get(column)
                }
            }
        }
    }
}
