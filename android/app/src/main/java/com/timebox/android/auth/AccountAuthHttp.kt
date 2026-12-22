package com.timebox.android.auth

import com.timebox.android.BuildConfig
import kotlinx.serialization.SerializationException
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.put
import okhttp3.Call
import okhttp3.ConnectionPool
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import java.io.IOException
import java.util.UUID
import java.util.concurrent.TimeUnit

internal class AccountBearer(val token: String, val expiresAt: Long)

internal class AccountGrant(val bearer: AccountBearer, val refreshToken: String)

internal enum class AccountAuthFailure(val text: String, val discard: Boolean) {
    UNAVAILABLE(AccountProvider.unavailable, false),
    DENIED(AccountProvider.denied, true),
    PENDING_DELETION("This account is scheduled for deletion. Recover it within 30 days of the deletion request to reopen your planner.", false),
    RECENT_SIGN_IN("Sign in again to confirm this change.", true),
    INVALID_SESSION("Your session has expired. Sign in again.", true),
    ACCOUNT_CHANGED("Your Timebox account could not be confirmed. Sign in again.", true),
    SIGN_IN_FAILED("Google sign-in did not complete. Try again.", true),
}

internal class AccountAuthException(val failure: AccountAuthFailure) : IOException(failure.text)

internal class AccountAuthHttp(
    val planner: HttpUrl,
    project: String?,
    private val publishableKey: String?,
    private val client: Call.Factory = accountAuthClient(),
) {
    private val authBase: HttpUrl

    init {
        require(planner.username.isEmpty() && planner.password.isEmpty() && planner.query == null && planner.fragment == null)
        authBase = if (project == null && publishableKey == null) {
            require(BuildConfig.BUILD_TYPE == "dev" && planner.toString() == BuildConfig.DEFAULT_BASE_URL)
            planner.newBuilder().addPathSegments("auth/v1/").build()
        } else {
            require(project != null && project.matches(Regex("[a-z0-9]{20}")))
            require(publishableKey != null && publishableKey.matches(Regex("sb_publishable_[A-Za-z0-9_-]+")))
            "https://$project.supabase.co/auth/v1/".toHttpUrl()
        }
    }

    fun authorize(attempt: StoredAccountAuth.BrowserAttempt): String = authBase.newBuilder()
        .addPathSegment("authorize")
        .addQueryParameter("provider", "google")
        .addQueryParameter("scopes", "openid")
        .addQueryParameter("prompt", "select_account")
        .addQueryParameter("redirect_to", AccountSignIn.redirect(attempt))
        .addQueryParameter("code_challenge", AccountSignIn.challenge(attempt))
        .addQueryParameter("code_challenge_method", "s256")
        .build().toString()

    fun exchange(calls: AccountAuthCalls, code: String, verifier: String, now: () -> Long): AccountGrant =
        token(calls, "pkce", buildJsonObject {
            put("auth_code", code)
            put("code_verifier", verifier)
        }, now)

    fun refresh(calls: AccountAuthCalls, refreshToken: String, now: () -> Long): AccountGrant =
        token(calls, "refresh_token", buildJsonObject {
            put("refresh_token", refreshToken)
        }, now)

    fun admit(calls: AccountAuthCalls, grant: AccountGrant, timezone: String): Pair<UUID, Boolean> {
        val request = Request.Builder().url(planner.newBuilder().addPathSegments("auth/session").build())
            .header("X-Timebox-Platform", "android")
            .header("Authorization", "Bearer ${grant.bearer.token}")
            .post(buildJsonObject { put("timezone", timezone) }.toString().toRequestBody(jsonMediaType))
            .build()
        return execute(calls, request) { response ->
            if (response.code == 403) {
                if (response.json()?.string("detail") == "Account pending deletion") {
                    throw AccountAuthException(AccountAuthFailure.PENDING_DELETION)
                }
                throw AccountAuthException(AccountAuthFailure.DENIED)
            }
            if (!response.isSuccessful) throw AccountAuthException(AccountAuthFailure.UNAVAILABLE)
            val body = response.json()
            val id = body?.string("account_id")
            val account = id?.let { runCatching { UUID.fromString(it) }.getOrNull() }
            if (account == null || !account.toString().equals(id, ignoreCase = true) || account == UUID(0, 0)) {
                throw AccountAuthException(AccountAuthFailure.ACCOUNT_CHANGED)
            }
            account to (body?.get("analytics") == JsonPrimitive(true))
        }
    }

    fun recover(calls: AccountAuthCalls, grant: AccountGrant) {
        val request = Request.Builder().url(planner.newBuilder().addPathSegments("account/recover").build())
            .header("Authorization", "Bearer ${grant.bearer.token}")
            .post("".toRequestBody()).build()
        execute(calls, request) { response ->
            when (response.code) {
                401, 428 -> throw AccountAuthException(AccountAuthFailure.RECENT_SIGN_IN)
                403 -> throw AccountAuthException(AccountAuthFailure.DENIED)
                !in 200..299 -> throw AccountAuthException(AccountAuthFailure.UNAVAILABLE)
            }
        }
    }

    fun signOut(accessToken: String) {
        val request = Request.Builder()
            .url(authBase.newBuilder().addPathSegment("logout").addQueryParameter("scope", "local").build())
            .apply { publishableKey?.let { header("apikey", it) } }
            .header("Authorization", "Bearer $accessToken")
            .post("".toRequestBody())
            .build()
        execute(AccountAuthCalls(), request) { }
    }

    fun token(calls: AccountAuthCalls, grant: String, body: JsonObject, now: () -> Long): AccountGrant {
        val request = Request.Builder()
            .url(authBase.newBuilder().addPathSegment("token").addQueryParameter("grant_type", grant).build())
            .apply { publishableKey?.let { header("apikey", it) } }
            .post(body.toString().toRequestBody(jsonMediaType))
            .build()
        return execute(calls, request) { response ->
            val json = response.json()
            if (!response.isSuccessful) {
                val failure = when {
                    grant == "pkce" -> AccountAuthFailure.SIGN_IN_FAILED
                    response.code in 400..499 && isInvalidRefresh(json) -> AccountAuthFailure.INVALID_SESSION
                    else -> AccountAuthFailure.UNAVAILABLE
                }
                throw AccountAuthException(failure)
            }
            val accessToken = json?.string("access_token")?.takeIf(bearerPattern::matches)
            val refreshToken = json?.string("refresh_token")?.takeIf(bearerPattern::matches)
            val lifetime = (json?.get("expires_in") as? JsonPrimitive)?.intOrNull
            if (json?.string("token_type")?.equals("bearer", ignoreCase = true) != true ||
                accessToken == null || refreshToken == null || lifetime == null || lifetime <= 0
            ) throw AccountAuthException(AccountAuthFailure.UNAVAILABLE)
            AccountGrant(AccountBearer(accessToken, now() + lifetime * 1000L), refreshToken)
        }
    }

    private fun isInvalidRefresh(json: JsonObject?): Boolean =
        json?.string("error_code") in invalidRefreshCodes || json?.string("error") == "invalid_grant"

    private fun <Value> execute(calls: AccountAuthCalls, request: Request, read: (Response) -> Value): Value =
        calls.execute(client.newCall(request), read)

    private fun Response.json(): JsonObject? = try {
        body?.string()?.let { Json.parseToJsonElement(it) as? JsonObject }
    } catch (_: SerializationException) {
        null
    }

    private fun JsonObject.string(name: String): String? = (get(name) as? JsonPrimitive)?.takeIf { it.isString }?.content

    private companion object {
        val jsonMediaType = "application/json".toMediaType()
        val bearerPattern = Regex("[A-Za-z0-9._~-]+")
        val invalidRefreshCodes = setOf("invalid_grant", "refresh_token_not_found", "refresh_token_already_used", "session_not_found", "session_expired")
    }
}

internal class AccountAuthCalls {
    private var closed = false
    private var inFlight: Call? = null

    fun <Value> execute(call: Call, read: (Response) -> Value): Value {
        synchronized(this) {
            if (closed) throw closedAccountLease()
            inFlight = call
        }
        return try {
            call.execute().use(read)
        } finally {
            synchronized(this) { inFlight = null }
        }
    }

    fun close() {
        synchronized(this) {
            closed = true
            inFlight?.cancel()
        }
    }
}

internal fun accountAuthClient(): Call.Factory = accountHttpClient().callTimeout(20, TimeUnit.SECONDS).build()

internal fun accountHttpClient(): OkHttpClient.Builder = OkHttpClient.Builder()
    .connectionPool(ConnectionPool(5, 3, TimeUnit.SECONDS))
    .followRedirects(false)
    .followSslRedirects(false)
    .retryOnConnectionFailure(false)
    .connectTimeout(10, TimeUnit.SECONDS)
    .readTimeout(20, TimeUnit.SECONDS)

internal fun closedAccountLease() = IOException("The Timebox account session is closed.")
