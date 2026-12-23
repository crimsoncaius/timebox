package com.timebox.android.ui.assistant

import org.json.JSONObject

// Printable ASCII subset of the pinned ByteLevel tokenizer. Reject added tokens,
// including repeated spaces. Never truncate a request to fit the classifier.
internal class ByteBpe(json: JSONObject) {
    private val vocab: JSONObject
    private val ranks = HashMap<Pair<String, String>, Int>()
    private val added: List<String>

    init {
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
        if (text.isBlank() || text.length > 256 || text.any { it !in ' '..'~' } || added.any { it in text }) return null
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
