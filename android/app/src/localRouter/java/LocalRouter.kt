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
    private val tokenizer = ByteBpe(File(directory, "ts150-tokenizer.json")
        .verified("858fe1cd418807d6c71c01e24b6d3239a224a1e3c995472fef20841e09eab056"))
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

// Printable ASCII subset of the pinned ByteLevel tokenizer. Reject added tokens,
// including repeated spaces. Never truncate a request to fit the classifier.
internal class ByteBpe(file: File) {
    private val vocab: JSONObject
    private val ranks = HashMap<Pair<String, String>, Int>()
    private val added: List<String>

    init {
        val json = JSONObject(file.readText())
        val tokens = json.getJSONArray("added_tokens")
        added = List(tokens.length()) { tokens.getJSONObject(it).getString("content") }
        val bpe = json.getJSONObject("model")
        vocab = bpe.getJSONObject("vocab")
        val merges = bpe.getJSONArray("merges")
        for (i in 0 until merges.length()) {
            val pair = merges.getJSONArray(i)
            ranks[pair.getString(0) to pair.getString(1)] = i
        }
    }

    private val contractions = listOf("'s", "'t", "'re", "'ve", "'m", "'ll", "'d")

    fun encode(text: String): LongArray? {
        if (added.any { it in text }) return null
        val ids = LongArray(64) { 50283 }
        ids[0] = 50281
        var size = 1
        var start = 0
        while (start < text.length) {
            val contraction = contractions.firstOrNull { text.startsWith(it, start) }
            var end = start
            if (contraction != null) end += contraction.length
            else {
                if (text[end] == ' ') end++
                if (end < text.length) {
                    val type = text[end]
                    while (end < text.length && text[end] != ' ' &&
                        text[end].isLetter() == type.isLetter() && text[end].isDigit() == type.isDigit()) end++
                }
            }
            val pieces = text.substring(start, end).replace(' ', 'Ġ').map { it.toString() }.toMutableList()
            while (pieces.size > 1) {
                val index = (0 until pieces.lastIndex).mapNotNull { i ->
                    ranks[pieces[i] to pieces[i + 1]]?.let { it to i }
                }.minByOrNull { it.first }?.second ?: break
                pieces[index] += pieces.removeAt(index + 1)
            }
            for (piece in pieces) {
                if (size > 22) return null
                ids[size++] = vocab.getLong(piece)
            }
            start = end
        }
        ids[size] = 50282
        return ids
    }
}
