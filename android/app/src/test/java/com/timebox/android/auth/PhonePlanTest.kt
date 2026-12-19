package com.timebox.android.auth

import com.nimbusds.jose.*
import com.nimbusds.jose.crypto.RSASSASigner
import com.nimbusds.jose.jwk.JWKSet
import com.nimbusds.jose.jwk.gen.RSAKeyGenerator
import com.nimbusds.jwt.JWTClaimsSet
import com.nimbusds.jwt.SignedJWT
import com.timebox.android.data.AppSettings
import com.timebox.android.data.DraftStorage
import com.timebox.android.ui.assistant.HttpAssistantTransport
import com.timebox.android.ui.assistant.devicePayload
import java.util.UUID
import java.util.concurrent.ConcurrentLinkedQueue
import kotlinx.coroutines.flow.toList
import java.util.Date
import kotlinx.coroutines.*
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.setMain
import okhttp3.HttpUrl.Companion.toHttpUrl
import kotlinx.serialization.json.*
import okhttp3.*
import okhttp3.ResponseBody.Companion.toResponseBody
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.Assert.*
import org.junit.Test

class PhonePlanTest {
    @OptIn(ExperimentalCoroutinesApi::class)
    @Test fun signInVerifiesIdentityAndRotatesCredentials() = runBlocking {
        val rsa = RSAKeyGenerator(2048).keyID("test").generate()
        val storage = object : DraftStorage {
            var raw: String? = null
            override fun load() = raw
            override fun save(value: String) { raw = value }
            override fun clear() { raw = null }
        }
        var nonce = ""
        var exchanges = 0
        val mock = OkHttpClient.Builder().addInterceptor { chain ->
            val request = chain.request()
            val content = when (request.url.encodedPath) {
                "/api/accounts/oauth/token" -> {
                    val form = request.body as FormBody
                    val fields = (0 until form.size).associate { form.name(it) to form.value(it) }
                    assertEquals("issued", fields["client_id"])
                    if (++exchanges == 1) {
                        assertEquals("auth-code", fields["code"])
                        assertNotNull(fields["code_verifier"])
                        val claims = JWTClaimsSet.Builder().issuer("https://auth.openai.com").audience("issued")
                            .subject("person").claim("nonce", nonce).expirationTime(Date(System.currentTimeMillis()+60000)).build()
                        val id = SignedJWT(JWSHeader.Builder(JWSAlgorithm.RS256).keyID("test").build(), claims)
                        id.sign(RSASSASigner(rsa))
                        """{"id_token":"${id.serialize()}","access_token":"first","refresh_token":"r1","scope":"chatgpt.tokens.use.direct","expires_in":30}"""
                    } else {
                        assertEquals("r1", fields["refresh_token"])
                        """{"access_token":"new","refresh_token":"r2","expires_in":3600}"""
                    }
                }
                "/.well-known/jwks.json" -> JWKSet(rsa.toPublicJWK()).toString()
                "/v1/models" -> {
                    assertEquals("Bearer first", request.header("Authorization"))
                    """{"models":[{"visibility":"list","slug":"device","display_name":"Device"}]}"""
                }
                "/api/accounts/oauth/revoke" -> "{}"
                else -> error("Unexpected destination")
            }
            Response.Builder().request(request).protocol(Protocol.HTTP_1_1).code(200)
                .message("ok").body(content.toResponseBody()).build()
        }.build()
        val connection = ChatGPTConnection(storage, mock) { true }
        Dispatchers.setMain(Dispatchers.IO)
        try {
            withTimeout(10000) {
                val callback = CompletableDeferred<HttpUrl>()
                val signIn = async { connection.connect { link ->
                    val url = link.toHttpUrl()
                    nonce = url.queryParameter("nonce")!!
                    callback.complete(url.queryParameter("redirect_uri")!!.toHttpUrl().newBuilder()
                        .addQueryParameter("code", "auth-code").addQueryParameter("client_id", "issued")
                        .addQueryParameter("state", url.queryParameter("state")).build())
                } }
                val url = callback.await()
                OkHttpClient().newCall(Request.Builder().url(url).build()).execute().use {
                    assertTrue(it.isSuccessful)
                    assertEquals("no-store", it.header("Cache-Control"))
                    assertEquals("no-referrer", it.header("Referrer-Policy"))
                    assertEquals("text/html; charset=utf-8", it.header("Content-Type"))
                    val page = it.body!!.string()
                    assertTrue(page.contains("package=${com.timebox.android.BuildConfig.APPLICATION_ID};end"))
                    assertTrue(page.contains("Open Timebox"))
                    assertFalse(page.contains("auth-code"))
                    assertFalse(page.contains(url.queryParameter("state")!!))
                }
                signIn.await()
                assertEquals("device", connection.status().model)
                assertEquals("new", connection.token())
                assertEquals("new", connection.token())
                assertEquals(2, exchanges)
                connection.disconnect()
                assertNull(connection.status().model)
                assertEquals(setOf("host"), Json.parseToJsonElement(storage.raw!!).jsonObject.keys)
            }
        } finally { Dispatchers.resetMain() }
    }

    @Test fun deniedCallbackOffersReturnWithoutClaimingSuccess() {
        val page = planCallbackResponse(false).decodeToString()
        assertTrue(page.contains("Access not granted"))
        assertTrue(page.contains("Open Timebox"))
        assertFalse(page.contains("Finish connecting"))
    }

    @Test fun phoneSeparatesPlannerAndChatGPTBearers() = runBlocking {
        val seen = ConcurrentLinkedQueue<Request>()
        val frames = ConcurrentLinkedQueue<String>()
        val storage = object : DraftStorage {
            var raw = """{"model":"device","access_token":"openai-only","expires":9000000000000}"""
            override fun load() = raw
            override fun save(value: String) { raw = value }
            override fun clear() { raw = "" }
        }
        val openai = OkHttpClient.Builder().addInterceptor {
            seen.add(it.request())
            val text = """data: {"type":"response.output_text.delta","delta":"Hi"}

data: {"type":"response.completed"}

"""
            Response.Builder().request(it.request()).protocol(Protocol.HTTP_1_1).code(200)
                .message("ok").body(text.toResponseBody()).build()
        }.build()
        MockWebServer().use { server ->
            server.enqueue(MockResponse().withWebSocketUpgrade(object : WebSocketListener() {
                override fun onClosing(webSocket: WebSocket, code: Int, reason: String) { webSocket.close(code, reason) }
                override fun onMessage(webSocket: WebSocket, text: String) {
                    frames.add(text)
                    when (frames.size) {
                        1 -> webSocket.send("""{"kind":"infer","call":"a","payload":{"input":[{"role":"user","content":"Hello"}]}}""")
                        3 -> {
                            webSocket.send("""{"kind":"text_delta","data":{"text":"Hi"}}""")
                            webSocket.send("""{"kind":"end"}""")
                        }
                    }
                }
            }))
            val url = server.url("/")
            val lease = AccountLease(UUID.randomUUID(), url, AccountBearer("timebox-only", Long.MAX_VALUE),
                { 0L }, { error("Unexpected refresh") }, { error("Unexpected denial") })
            val transport = HttpAssistantTransport(AppSettings(url.toString(), "", null, "alice"), accountClient = lease.client)
            transport.plan = ChatGPTConnection(storage, openai) { lease.active }
            val result = transport.stream("conversation", "run", "Hello").toList()
            assertEquals("Hi", result.single().data.string("text"))
            val handshake = server.takeRequest()
            assertEquals("/assistant/device-turn", handshake.path)
            assertEquals("Bearer timebox-only", handshake.getHeader("Authorization"))
            assertEquals("Bearer openai-only", seen.single().header("Authorization"))
            assertEquals("https://api.openai.com/v1/responses", seen.single().url.toString())
            assertFalse(frames.any { "openai-only" in it || "timebox-only" in it })
            lease.close()
        }
    }

    @Test fun onlyLocalModelAndTimeboxTools() {
        val safe = devicePayload(Json.parseToJsonElement("""{"input":[],"store":true,"model":"other","headers":{"x":"bad"}}""").jsonObject, "selected")
        assertEquals("selected", safe.string("model"))
        assertEquals(false, safe.getValue("store").jsonPrimitive.boolean)
        assertFalse("headers" in safe)
        assertThrows(IllegalArgumentException::class.java) {
            devicePayload(Json.parseToJsonElement("""{"input":[],"tools":[{"type":"web_search"}]}""").jsonObject, "selected")
        }
    }
}
