package com.timebox.android.auth

import com.nimbusds.jose.JWSAlgorithm
import com.nimbusds.jose.crypto.RSASSAVerifier
import com.nimbusds.jose.jwk.JWKSet
import com.nimbusds.jwt.SignedJWT
import com.timebox.android.data.DraftStorage
import com.timebox.android.data.remote.ChatGPTModel
import com.timebox.android.data.remote.ChatGPTPlan
import kotlinx.coroutines.*
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.serialization.json.*
import okhttp3.*
import okhttp3.HttpUrl.Companion.toHttpUrl
import java.io.IOException
import java.net.InetAddress
import java.net.ServerSocket
import java.net.SocketTimeoutException
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.Base64
import java.util.UUID

internal class ConnectionProblem(message: String) : IOException(message)

private const val issuer = "https://auth.openai.com"
internal const val chatGPTApi = "https://api.openai.com/v1"
private const val planScope = "chatgpt.tokens.use.direct"
private fun encoded(bytes: ByteArray) = Base64.getUrlEncoder().withoutPadding().encodeToString(bytes)
private fun randomValue() = encoded(ByteArray(32).also { SecureRandom().nextBytes(it) })
internal fun JsonObject.string(key: String) = getValue(key).jsonPrimitive.content

/** AccountStorage encrypts this record with Android Keystore and binds it to the planner account. */
internal class ChatGPTConnection(
    private val storage: DraftStorage,
    client: OkHttpClient = OkHttpClient(),
    private val active: () -> Boolean,
) {
    private val lock = Mutex()
    // Never use the Timebox account client for OpenAI requests or vice versa.
    internal val http = client.newBuilder().followRedirects(false).followSslRedirects(false)
        .retryOnConnectionFailure(false).readTimeout(100, java.util.concurrent.TimeUnit.SECONDS)
        .callTimeout(110, java.util.concurrent.TimeUnit.SECONDS).build()

    private fun read(): JsonObject {
        check(active())
        return storage.load()?.let { Json.parseToJsonElement(it).jsonObject } ?: JsonObject(emptyMap())
    }

    private fun save(data: JsonObject) {
        check(active())
        storage.save(data.toString())
    }

    fun status(): ChatGPTPlan {
        val data = read()
        return ChatGPTPlan(true, data["model"]?.jsonPrimitive?.content,
            data["models"]?.let { Json.decodeFromJsonElement<List<ChatGPTModel>>(it) }.orEmpty())
    }

    suspend fun select(slug: String) = withContext(Dispatchers.IO) {
        lock.withLock {
            require(status().models.any { it.slug == slug })
            save(JsonObject(read() + ("model" to JsonPrimitive(slug))))
        }
    }

    private fun request(builder: Request.Builder): JsonObject =
        http.newCall(builder.build()).execute().use {
            if (!it.isSuccessful) {
                val stage = when (it.request.url.encodedPath) {
                    "/v1/models" -> "Model list"
                    "/.well-known/jwks.json" -> "Identity keys"
                    else -> "Authorization"
                }
                throw ConnectionProblem("$stage request failed (HTTP ${it.code}). Try connecting again.")
            }
            Json.parseToJsonElement(it.body!!.string()).jsonObject
        }

    private fun exchange(previous: JsonObject, vararg fields: Pair<String, String>): JsonObject {
        val form = FormBody.Builder().add("client_id", previous.string("client_id")).add("resource", chatGPTApi)
        fields.forEach { (name, value) -> form.add(name, value) }
        val result = request(Request.Builder().url("$issuer/api/accounts/oauth/token").post(form.build()))
        val scope = result["scope"] ?: previous.getValue("scope")
        if (planScope !in scope.jsonPrimitive.content.split(" ")) {
            throw ConnectionProblem("Allow ChatGPT plan usage for Timebox, then reconnect.")
        }
        return buildJsonObject {
            previous.forEach { (k, v) -> put(k, v) }
            put("scope", scope)
            for (key in listOf("refresh_token", "access_token")) {
                put(key, result.getValue(key).jsonPrimitive.contentOrNull?.takeIf { it.isNotBlank() } ?: error("Missing token"))
            }
            put("expires", System.currentTimeMillis() + result.getValue("expires_in").jsonPrimitive.long * 1000)
            result["id_token"]?.let { put("id_token", it) }
        }
    }

    suspend fun token(): String = withContext(Dispatchers.IO) {
        lock.withLock {
            var data = read()
            if (data.getValue("expires").jsonPrimitive.long < System.currentTimeMillis() + 90_000) {
                data = exchange(data, "grant_type" to "refresh_token", "refresh_token" to data.string("refresh_token"))
                save(data)
            }
            data.string("access_token")
        }
    }

    suspend fun disconnect() = withContext(Dispatchers.IO) {
        val previous = lock.withLock {
            val data = read()
            save(buildJsonObject { put("host", data.string("host")) })
            data
        }
        val form = FormBody.Builder().add("token", previous.string("refresh_token"))
            .add("client_id", previous.string("client_id")).add("token_type_hint", "refresh_token").build()
        http.newCall(Request.Builder().url("$issuer/api/accounts/oauth/revoke").post(form).build()).execute().use {
            if (!it.isSuccessful) throw IOException("Review access in ChatGPT settings.")
        }
    }

    suspend fun connect(resume: suspend () -> Unit = {}, open: (String) -> Unit) {
        try {
            authorize(resume, open)
        } catch (e: CancellationException) {
            throw e
        } catch (e: ConnectionProblem) {
            throw e
        } catch (e: Exception) {
            throw ConnectionProblem(when (e) {
                is java.net.UnknownHostException -> "Android could not resolve OpenAI’s address. Check your network and try again."
                is IOException -> "Could not reach OpenAI. Check your connection and try again."
                else -> "Could not verify the ChatGPT connection. Try signing in again."
            })
        }
    }

    private suspend fun authorize(resume: suspend () -> Unit, open: (String) -> Unit) = withContext(Dispatchers.IO) {
        lock.withLock {
            val previous = read()
            check("access_token" !in previous)
            val host = previous["host"]?.jsonPrimitive?.content ?: "urn:uuid:${UUID.randomUUID()}"
            save(buildJsonObject { put("host", host) })
            // Check connectivity before asking the user to authorize a new connection.
            val keys = JWKSet.parse(request(Request.Builder().url("$issuer/.well-known/jwks.json")).toString())
            val verifier = randomValue()
            val state = randomValue()
            val nonce = randomValue()
            val (callback, redirect) = ServerSocket(0, 4, InetAddress.getByName("127.0.0.1")).use { server ->
                val redirect = "http://127.0.0.1:${server.localPort}/auth/callback"
                val url = "$issuer/api/accounts/authorize".toHttpUrl().newBuilder().apply {
                    addQueryParameter("client_id", "dynamic_agent_client")
                    addQueryParameter("agent_name_hint", "Timebox")
                    addQueryParameter("ext_agent_host_id", host)
                    addQueryParameter("response_type", "code")
                    addQueryParameter("redirect_uri", redirect)
                    addQueryParameter("scope", "openid profile email offline_access resource.invoke $planScope")
                    addQueryParameter("resource", chatGPTApi)
                    addQueryParameter("nonce", nonce)
                    addQueryParameter("state", state)
                    addQueryParameter("code_challenge_method", "S256")
                    addQueryParameter("code_challenge", encoded(MessageDigest.getInstance("SHA-256").digest(verifier.toByteArray())))
                }.build()
                withContext(Dispatchers.Main) { open(url.toString()) }
                withTimeout(300_000) { awaitCallback(server, state) } to redirect
            }
            // Android may suspend background networking while Chrome owns the screen.
            withTimeout(120_000) { resume() }
            val clientId = requireNotNull(callback.queryParameter("client_id"))
            require(clientId.matches(Regex("[a-zA-Z0-9_-]{1,200}")) && clientId != "dynamic_agent_client")
            val data = exchange(buildJsonObject { put("host", host); put("client_id", clientId) },
                "grant_type" to "authorization_code", "code" to requireNotNull(callback.queryParameter("code")),
                "code_verifier" to verifier, "redirect_uri" to redirect)
            val jwt = SignedJWT.parse(data.string("id_token"))
            require(jwt.header.algorithm == JWSAlgorithm.RS256)
            require(jwt.verify(RSASSAVerifier(keys.getKeyByKeyId(jwt.header.keyID).toRSAKey())))
            val claims = jwt.jwtClaimsSet
            require(claims.issuer == issuer && clientId in claims.audience && claims.expirationTime.time > System.currentTimeMillis())
            require(claims.getStringClaim("nonce") == nonce && !claims.subject.isNullOrBlank())
            val catalog = request(Request.Builder().url("$chatGPTApi/models")
                .header("Authorization", "Bearer ${data.string("access_token")}"))
            val models = catalog.getValue("models").jsonArray.map { it.jsonObject }
                .filter { it["visibility"]?.jsonPrimitive?.content == "list" }
                .map { ChatGPTModel(it.string("slug"), it.string("display_name")) }
            if (models.isEmpty()) throw ConnectionProblem("This ChatGPT account has no available models.")
            ensureActive()
            save(buildJsonObject {
                data.forEach { (k, v) -> put(k, v) }
                put("subject", claims.subject)
                put("models", Json.encodeToJsonElement(models))
                put("model", models.first().slug)
            })
        }
    }

    private suspend fun awaitCallback(server: ServerSocket, state: String): HttpUrl {
        server.soTimeout = 750
        while (true) {
            currentCoroutineContext().ensureActive()
            val socket = try { server.accept() } catch (_: SocketTimeoutException) { continue }
            socket.use {
                it.soTimeout = 2000
                val url = try {
                    val input = okio.Buffer()
                    val stream = it.getInputStream()
                    while (input.size < 16384) {
                        val b = stream.read()
                        if (b < 0 || b == 10) break
                        input.writeByte(b)
                    }
                    val path = input.readUtf8().substringAfter("GET ", "").substringBefore(' ')
                    if (!path.startsWith("/auth/callback?")) return@use
                    "http://127.0.0.1$path".toHttpUrl()
                } catch (_: IOException) { return@use }
                if (url.queryParameterValues("state") != listOf(state)) return@use
                val valid = url.queryParameter("error") == null && url.queryParameterValues("code").size == 1 &&
                    url.queryParameterValues("client_id").size == 1
                val message = "Return to Timebox to finish connecting. You can close this tab."
                val response = "HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nCache-Control: no-store\r\nContent-Length: ${message.length}\r\nConnection: close\r\n\r\n$message"
                it.getOutputStream().write(response.toByteArray())
                if (!valid) throw ConnectionProblem("ChatGPT did not authorize plan usage. Check permissions and try again.")
                return url
            }
        }
    }
}
