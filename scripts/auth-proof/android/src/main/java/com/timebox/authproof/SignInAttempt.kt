package com.timebox.authproof

import okhttp3.HttpUrl
import java.net.URI
import java.net.URISyntaxException
import java.net.URLDecoder
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.Base64

internal sealed interface Callback {
    data object Ignored : Callback
    data object Expired : Callback
    data object ProviderError : Callback
    class Code(val value: String, val verifier: String) : Callback
}

internal class SignInAttempt(val auth: SupabaseAuth, private val startedAt: Long) {
    private val state = randomValue(16)
    private val callbackPath = "/callback/$state"
    private var verifier: String? = randomValue(32)

    val authorizeUrl: HttpUrl = auth.authorizeUrl(
        "$scheme://$authority$callbackPath",
        base64Url.encodeToString(sha256(checkNotNull(verifier))),
    )

    fun receive(rawUrl: String?, now: Long): Callback {
        val currentVerifier = verifier ?: return Callback.Ignored
        if (now - startedAt >= lifetimeMillis) {
            verifier = null
            return Callback.Expired
        }
        if (rawUrl == null || rawUrl.length > 4096) return Callback.Ignored
        val uri = try {
            URI(rawUrl)
        } catch (_: URISyntaxException) {
            return Callback.Ignored
        }
        if (uri.scheme != scheme || uri.rawAuthority != authority || uri.rawPath != callbackPath) {
            return Callback.Ignored
        }

        val params = readQuery(uri.rawQuery ?: return Callback.Ignored) ?: return Callback.Ignored
        val code = params["code"]
        if (params.size == 1 && uri.rawFragment == null && code != null && code.matches(codePattern)) {
            verifier = null
            return Callback.Code(code, currentVerifier)
        }
        if (!params["error"].isNullOrBlank() && errorFields.containsAll(params.keys)) {
            verifier = null
            return Callback.ProviderError
        }
        return Callback.Ignored
    }

    private fun readQuery(query: String): Map<String, String>? {
        val params = mutableMapOf<String, String>()
        for (part in query.split('&')) {
            val key = decode(part.substringBefore('='))
            val value = decode(part.substringAfter('=', ""))
            if (params.put(key, value) != null) return null
        }
        return params
    }

    private companion object {
        const val scheme = "com.timebox.authproof"
        const val authority = "oauth"
        const val lifetimeMillis = 10 * 60 * 1000L
        val codePattern = Regex("[A-Za-z0-9_-]{1,512}")
        val errorFields = setOf("error", "error_code", "error_description")
        val rng = SecureRandom()
        val base64Url = Base64.getUrlEncoder().withoutPadding()

        fun randomValue(size: Int): String = base64Url.encodeToString(ByteArray(size).also(rng::nextBytes))
        fun decode(value: String): String = URLDecoder.decode(value, Charsets.UTF_8.name())
    }
}

internal fun sha256(value: String): ByteArray =
    MessageDigest.getInstance("SHA-256").digest(value.toByteArray(Charsets.UTF_8))
