package com.timebox.authproof

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import okio.Buffer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertSame
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test
import java.security.MessageDigest
import java.util.Base64

class AndroidAuthProofTest {
    @Test
    fun googleAuthorizationUsesFreshS256AndConsumesTheCallbackOnce() {
        val attempt = SignInAttempt(auth(), 0)
        val url = attempt.authorizeUrl
        assertEquals("https://$projectRef.supabase.co/auth/v1/authorize", url.toString().substringBefore('?'))
        assertEquals("google", url.queryParameter("provider"))
        assertEquals("openid", url.queryParameter("scopes"))
        assertEquals("s256", url.queryParameter("code_challenge_method"))
        assertTrue(redirect(attempt).matches(Regex("com\\.timebox\\.authproof://oauth/callback/[A-Za-z0-9_-]{22}")))

        val next = SignInAttempt(auth(), 0)
        assertNotEquals(redirect(next), redirect(attempt))
        assertNotEquals(next.authorizeUrl.queryParameter("code_challenge"), url.queryParameter("code_challenge"))

        val callback = "${redirect(attempt)}?code=one-use-code"
        val code = attempt.receive(callback, 1) as Callback.Code
        assertEquals("one-use-code", code.value)
        assertTrue(code.verifier.matches(Regex("[A-Za-z0-9_-]{43}")))
        val digest = MessageDigest.getInstance("SHA-256").digest(code.verifier.toByteArray(Charsets.US_ASCII))
        assertEquals(Base64.getUrlEncoder().withoutPadding().encodeToString(digest), url.queryParameter("code_challenge"))
        assertSame(Callback.Ignored, attempt.receive(callback, 2))
        assertSame(Callback.Ignored, next.receive(callback, 2))
    }

    @Test
    fun invalidCallbacksDoNotExchangeOrConsumeTheCurrentAttempt() {
        val attempt = SignInAttempt(auth(), 0)
        val redirect = redirect(attempt)
        val invalid = listOf(
            "${redirect.replace("com.timebox.authproof", "foreign.app")}?code=x",
            "${redirect.replace("//oauth/", "//foreign/")}?code=x",
            "${redirect.replace("//oauth/", "//oauth:443/")}?code=x",
            "${redirect.replace("//oauth/", "//user@oauth/")}?code=x",
            "${redirect.replace("/callback/", "/other/")}?code=x",
            "${redirect.substringBeforeLast('/')}/wrong-state?code=x",
            "$redirect/extra?code=x",
            "$redirect?code=",
            "$redirect?code=x&co%64e=y",
            "$redirect?code=%ZZ",
            "$redirect?code=x&access_token=y",
            "$redirect?code=x&error=access_denied",
            "$redirect?code=x#access_token=y",
            "$redirect#access_token=y",
            "$redirect?error_description=missing-error",
        )
        for (callback in invalid) assertSame(callback, Callback.Ignored, attempt.receive(callback, 1))
        assertEquals("ok", (attempt.receive("$redirect?code=ok", 2) as Callback.Code).value)
    }

    @Test
    fun expiredAndDeniedAttemptsCannotExchangeLater() {
        val expired = SignInAttempt(auth(), 0)
        val expiredCode = "${redirect(expired)}?code=old"
        assertSame(Callback.Expired, expired.receive(expiredCode, 600_000))
        assertSame(Callback.Ignored, expired.receive(expiredCode, 600_001))

        val denied = SignInAttempt(auth(), 0)
        val redirect = redirect(denied)
        val denial = "$redirect?error=access_denied&error_description=Declined#error=access_denied&sb="
        assertSame(Callback.ProviderError, denied.receive(denial, 1))
        assertSame(Callback.Ignored, denied.receive("$redirect?code=too-late", 2))
    }

    @Test
    fun exchangesTheCodeAndVerifiesTheGoogleSubjectWithTheReturnedBearer() {
        val auth = auth(user(), user())
        assertEquals(GoogleIdentity("user-a", "subject123"), auth.verifySession(callback(auth)))
    }

    @Test
    fun failsWhenTheUserEndpointRejectsTheSessionOrReturnsADifferentIdentity() {
        for (auth in listOf(
            auth(user(), user(), userStatus = 401),
            auth(user(), user(), userStatus = 302),
            auth(user(), user(subject = "another-subject")),
            auth(user(), user(userId = "user-b")),
        )) {
            assertThrows(ProofFailure::class.java) { auth.verifySession(callback(auth)) }
        }
    }

    @Test
    fun rejectsEmailOnlyAmbiguousAndInconsistentGoogleIdentities() {
        val invalidUsers = listOf(
            user().replace("\"google\"", "\"email\""),
            user().replace("\"sub\":\"subject123\"", "\"sub\":\"different\""),
            user().replace("\"user_id\":\"user-a\"", "\"user_id\":\"user-b\""),
            user(extraIdentity = ",{" +
                "\"provider\":\"google\",\"id\":\"other\",\"user_id\":\"user-a\"," +
                "\"identity_data\":{\"sub\":\"other\"}}"),
        )
        for (invalid in invalidUsers) {
            val auth = auth(user(), invalid)
            assertThrows(ProofFailure::class.java) { auth.verifySession(callback(auth)) }
        }
    }

    @Test
    fun rejectsServerKeysAndCustomHosts() {
        assertThrows(IllegalArgumentException::class.java) { SupabaseAuth(projectRef, "sb_secret_fake") }
        assertThrows(IllegalArgumentException::class.java) { SupabaseAuth("$projectRef.example", testKey) }
    }

    private fun auth(
        exchangeUser: String = user(),
        sessionUser: String = user(),
        userStatus: Int = 200,
    ): SupabaseAuth {
        val transport = OkHttpClient.Builder().addInterceptor { chain ->
            val request = chain.request()
            assertEquals("$projectRef.supabase.co", request.url.host)
            assertEquals("https", request.url.scheme)
            assertEquals(testKey, request.header("apikey"))
            val (status, body) = when (request.url.encodedPath) {
                "/auth/v1/token" -> {
                    assertEquals("POST", request.method)
                    assertEquals("pkce", request.url.queryParameter("grant_type"))
                    assertEquals(null, request.header("Authorization"))
                    val buffer = Buffer()
                    requireNotNull(request.body).writeTo(buffer)
                    val body = Json.parseToJsonElement(buffer.readUtf8()).jsonObject
                    assertEquals("test-code", body.getValue("auth_code").jsonPrimitive.content)
                    assertTrue(body.getValue("code_verifier").jsonPrimitive.content.matches(Regex("[A-Za-z0-9_-]{43}")))
                    200 to """{"token_type":"bearer","access_token":"supabase.test.token","user":$exchangeUser}"""
                }
                "/auth/v1/user" -> {
                    assertEquals("GET", request.method)
                    assertEquals("Bearer supabase.test.token", request.header("Authorization"))
                    userStatus to sessionUser
                }
                else -> error("Unexpected API endpoint")
            }
            Response.Builder().request(request).protocol(Protocol.HTTP_1_1)
                .code(status).message("Test response").body(body.toResponseBody()).build()
        }.build()
        return SupabaseAuth(projectRef, testKey, transport)
    }

    private fun redirect(attempt: SignInAttempt): String =
        requireNotNull(attempt.authorizeUrl.queryParameter("redirect_to"))

    private fun callback(auth: SupabaseAuth): Callback.Code {
        val attempt = SignInAttempt(auth, 0)
        return attempt.receive("${redirect(attempt)}?code=test-code", 1) as Callback.Code
    }

    private fun user(userId: String = "user-a", subject: String = "subject123", extraIdentity: String = "") = """
        {"id":"$userId","email":"same@example.test","identities":[
          {"provider":"google","id":"$subject","user_id":"$userId","identity_data":{"sub":"$subject"}}
          $extraIdentity
        ]}
    """.trimIndent()

    private companion object {
        const val projectRef = "abcdefghijklmnopqrst"
        const val testKey = "sb_publishable_fake"
    }
}
