package com.timebox.android.auth

import com.timebox.android.BuildConfig
import java.net.URI
import java.net.URISyntaxException
import java.net.URLDecoder
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.Base64

internal sealed interface AccountCallback {
    data object Ignored : AccountCallback
    data object Expired : AccountCallback
    data object ProviderError : AccountCallback
    class Code(val value: String) : AccountCallback
}

internal object AccountSignIn {
    private val scheme = if (BuildConfig.CALLBACK_HOST.isEmpty()) "com.timebox.authproof" else "https"
    private val authority = BuildConfig.CALLBACK_HOST.ifEmpty { "oauth" }
    private const val lifetimeMillis = 10 * 60 * 1000L
    private val codePattern = Regex("[A-Za-z0-9_-]{1,512}")
    private val errorFields = setOf("error", "error_code", "error_description")
    private val random = SecureRandom()
    private val base64Url = Base64.getUrlEncoder().withoutPadding()

    fun start(now: Long) = StoredAccountAuth.BrowserAttempt(randomValue(16), randomValue(32), now)

    fun redirect(attempt: StoredAccountAuth.BrowserAttempt) = "$scheme://$authority/callback/${attempt.nonce}"

    fun challenge(attempt: StoredAccountAuth.BrowserAttempt): String = base64Url.encodeToString(
        MessageDigest.getInstance("SHA-256").digest(attempt.verifier.toByteArray(Charsets.UTF_8)),
    )

    fun expired(attempt: StoredAccountAuth.BrowserAttempt, now: Long): Boolean =
        now < attempt.startedAt || now - attempt.startedAt >= lifetimeMillis

    fun receive(attempt: StoredAccountAuth.BrowserAttempt, rawUrl: String, now: Long): AccountCallback {
        if (rawUrl.length > 4096) return AccountCallback.Ignored
        val uri = try {
            URI(rawUrl)
        } catch (_: URISyntaxException) {
            return AccountCallback.Ignored
        }
        if (uri.scheme != scheme || uri.rawAuthority != authority || uri.rawPath != "/callback/${attempt.nonce}"
        ) return AccountCallback.Ignored

        if (expired(attempt, now)) return AccountCallback.Expired
        val params = readQuery(uri.rawQuery ?: return AccountCallback.Ignored) ?: return AccountCallback.Ignored
        val code = params["code"]
        // A browser redirect can end in a bare #. Only an empty fragment is safe to ignore.
        if (uri.rawFragment.isNullOrEmpty() && params.size == 1 && code != null && code.matches(codePattern)) {
            return AccountCallback.Code(code)
        }
        if (!params["error"].isNullOrBlank() && errorFields.containsAll(params.keys)) return AccountCallback.ProviderError
        return AccountCallback.Ignored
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

    private fun randomValue(size: Int) = base64Url.encodeToString(ByteArray(size).also(random::nextBytes))

    private fun decode(value: String) = URLDecoder.decode(value, Charsets.UTF_8.name())
}
