package com.timebox.authproof

import kotlinx.serialization.SerializationException
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.Call
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.IOException
import java.util.concurrent.TimeUnit

internal data class GoogleIdentity(val supabaseUserId: String, val googleSubject: String)

internal class ProofFailure(message: String) : Exception(message)

internal class SupabaseAuth(
    projectRef: String,
    private val publishableKey: String,
    private val transport: Call.Factory = http,
) {
    init {
        require(projectRef.matches(projectRefPattern) && publishableKey.matches(publishableKeyPattern))
    }

    private val base = "https://$projectRef.supabase.co/auth/v1/".toHttpUrl()

    fun authorizeUrl(redirect: String, challenge: String): HttpUrl = endpoint("authorize")
        .addQueryParameter("provider", "google")
        .addQueryParameter("scopes", "openid")
        .addQueryParameter("prompt", "select_account")
        .addQueryParameter("redirect_to", redirect)
        .addQueryParameter("code_challenge", challenge)
        .addQueryParameter("code_challenge_method", "s256")
        .build()

    fun verifySession(code: Callback.Code): GoogleIdentity {
        val body = buildJsonObject {
            put("auth_code", code.value)
            put("code_verifier", code.verifier)
        }.toString().toRequestBody("application/json".toMediaType())
        val tokenUrl = endpoint("token").addQueryParameter("grant_type", "pkce").build()
        val exchange = requestJson("Code exchange", request(tokenUrl).post(body).build())
        val accessToken = exchange.string("access_token")
        if (exchange.string("token_type")?.equals("bearer", ignoreCase = true) != true ||
            accessToken == null || !accessToken.matches(bearerPattern)
        ) {
            throw ProofFailure("Code exchange did not return a bearer session.")
        }

        val expected = identity(exchange["user"] as? JsonObject)
        val userUrl = endpoint("user").build()
        val userRequest = request(userUrl).header("Authorization", "Bearer $accessToken").build()
        val actual = identity(requestJson("Session lookup", userRequest))
        if (actual != expected) throw ProofFailure("The session identity did not match the code exchange.")
        return actual
    }

    private fun endpoint(name: String) = base.newBuilder().addPathSegment(name)

    private fun request(url: HttpUrl): Request.Builder =
        Request.Builder().url(url).header("apikey", publishableKey)

    private fun requestJson(step: String, request: Request): JsonObject {
        val body = try {
            transport.newCall(request).execute().use { response ->
                if (!response.isSuccessful) throw ProofFailure("$step failed (HTTP ${response.code}).")
                response.body?.string().orEmpty()
            }
        } catch (_: IOException) {
            throw ProofFailure("$step could not reach Supabase.")
        }
        val json = try {
            Json.parseToJsonElement(body) as? JsonObject
        } catch (_: SerializationException) {
            null
        }
        return json ?: throw ProofFailure("$step returned an invalid response.")
    }

    private fun identity(user: JsonObject?): GoogleIdentity {
        val userId = user?.string("id")
        val google = (user?.get("identities") as? JsonArray)
            ?.filterIsInstance<JsonObject>()
            ?.singleOrNull { it.string("provider") == "google" }
        val subject = google?.string("id")
        val claims = google?.get("identity_data") as? JsonObject
        if (userId == null || subject == null || google.string("user_id") != userId ||
            claims?.string("sub") != subject
        ) {
            throw ProofFailure("Supabase did not return a single Google subject bound to the user.")
        }
        return GoogleIdentity(userId, subject)
    }

    private fun JsonObject.string(name: String): String? = (get(name) as? JsonPrimitive)
        ?.takeIf { it.isString }?.content?.takeIf { it.isNotBlank() }

    private companion object {
        val projectRefPattern = Regex("[a-z0-9]{20}")
        val publishableKeyPattern = Regex("sb_publishable_[A-Za-z0-9_-]+")
        val bearerPattern = Regex("[A-Za-z0-9._~-]+")
        val http = OkHttpClient.Builder()
            .followRedirects(false)
            .followSslRedirects(false)
            .retryOnConnectionFailure(false)
            .callTimeout(20, TimeUnit.SECONDS)
            .build()
    }
}
