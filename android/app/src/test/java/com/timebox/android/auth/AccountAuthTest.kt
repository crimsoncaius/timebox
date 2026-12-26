package com.timebox.android.auth

import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.Protocol
import okhttp3.Request
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import okio.Buffer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.IOException
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.net.SocketException
import java.security.MessageDigest
import java.util.Base64
import java.util.UUID
import java.util.concurrent.ConcurrentLinkedQueue
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit.SECONDS
import java.util.concurrent.atomic.AtomicInteger

@OptIn(ExperimentalCoroutinesApi::class)
class AccountAuthTest {
    @Test fun `the review server requires a configured Google provider`() {
        assertThrows(IllegalArgumentException::class.java) { AccountAuthHttp(reviewOrigin, null, null) }
    }

    @Test fun `only the exact persisted callback exchanges the code once`() = checkPersistedCallback("")

    @Test fun `a bare trailing hash also exchanges the code once`() = checkPersistedCallback("#")

    private fun checkPersistedCallback(fragment: String) = runTest {
        val fixture = Fixture(this)
        val original = fixture.auth()
        original.restore()
        runCurrent()
        val authorize = authorize(original)
        assertEquals("https://$project.supabase.co/auth/v1/authorize", authorize.toString().substringBefore('?'))
        assertEquals("google", authorize.queryParameter("provider"))
        assertEquals("s256", authorize.queryParameter("code_challenge_method"))
        val redirect = checkNotNull(authorize.queryParameter("redirect_to"))
        val host = com.timebox.android.BuildConfig.CALLBACK_HOST
        val origin = if (host.isEmpty()) "com.timebox.authproof://oauth" else "https://$host"
        assertTrue(redirect.matches(Regex("${Regex.escape(origin)}/callback/[A-Za-z0-9_-]{22}")))

        val restarted = fixture.auth()
        restarted.restore()
        listOf(
            "com.timebox.authproof://another@oauth/callback/${redirect.substringAfterLast('/')}?code=good-code",
            "https://wrong.example/callback/${redirect.substringAfterLast('/')}?code=good-code",
            "http://$host/callback/${redirect.substringAfterLast('/')}?code=good-code",
            "$redirect/other?code=good-code",
            "$redirect?code=good-code&code=duplicate$fragment",
            "$redirect?code=good-code#fragment",
            "$redirect?code=good-code#%20",
            "$redirect?code=good-code%23",
            "${redirect.substringBeforeLast('/')}/another-attempt?code=good-code$fragment",
        ).forEach(restarted::receiveCallback)
        runCurrent()
        assertEquals(AccountAuthState.WaitingForBrowser, restarted.state.value)

        fixture.token("pkce", "auth_code", "good-code", "first") { body ->
            val verifier = body.getValue("code_verifier").jsonPrimitive.content
            assertTrue(verifier.matches(Regex("[A-Za-z0-9_-]{43}")))
            val hash = MessageDigest.getInstance("SHA-256").digest(verifier.toByteArray())
            assertEquals(authorize.queryParameter("code_challenge"), Base64.getUrlEncoder().withoutPadding().encodeToString(hash))
        }
        fixture.admit("first", analytics = true)
        restarted.receiveCallback("$redirect?code=good-code$fragment")
        restarted.receiveCallback("$redirect?code=good-code$fragment")
        runCurrent()
        assertEquals(account, restarted.lease().accountId)
        assertTrue(restarted.lease().analytics)
        assertEquals("refresh-first", fixture.saved().refreshToken)
        assertEquals(account, fixture.saved().accountId)

        fixture.logout("first")
        val lease = restarted.lease()
        restarted.signOut()
        assertFalse(lease.active)
        runCurrent()
        assertEquals(AccountAuthState.SignedOut(), restarted.state.value)
        assertNull(fixture.store.value)
        val afterLogout = fixture.auth()
        afterLogout.receiveCallback("$redirect?code=good-code$fragment")
        runCurrent()
        assertEquals(AccountAuthState.SignedOut(), afterLogout.state.value)
        fixture.assertFinished()
    }

    @Test fun `provider denial with mirrored fragment ends the attempt without an exchange`() = runTest {
        val fixture = Fixture(this)
        val auth = fixture.auth()
        auth.restore()
        runCurrent()
        val redirect = authorize(auth).queryParameter("redirect_to")
        auth.receiveCallback("$redirect?error=access_denied&error_description=Declined#error=access_denied&sb=")
        runCurrent()
        assertEquals(AccountAuthState.SignedOut(AccountAuthFailure.SIGN_IN_FAILED.text), auth.state.value)
        assertNull(fixture.store.value)
        auth.receiveCallback("$redirect?code=late")
        runCurrent()
        fixture.assertFinished()
    }

    @Test fun `browser callback expires after ten minutes even after a restart`() = runTest {
        val fixture = Fixture(this)
        val original = fixture.auth()
        original.restore()
        runCurrent()
        val redirect = authorize(original).queryParameter("redirect_to")
        fixture.now += 10 * 60 * 1000L
        val restarted = fixture.auth()
        restarted.receiveCallback("$redirect?code=expired-code")
        runCurrent()
        assertTrue(restarted.state.value is AccountAuthState.SignedOut)
        assertNull(fixture.store.value)
        fixture.assertFinished()
    }

    @Test fun `temporary admission responses preserve the rotated credential through retry and restart`() = runTest {
        val fixture = Fixture(this)
        fixture.remember()
        fixture.token("refresh_token", "refresh_token", "refresh-old", "rotated")
        fixture.admit("rotated", 401)
        val original = fixture.auth()
        original.restore()
        runCurrent()
        assertTrue(original.state.value is AccountAuthState.Retry)
        assertEquals("refresh-rotated", fixture.saved().refreshToken)
        assertEquals(account, fixture.saved().accountId)

        fixture.admit("rotated", 503)
        original.retry()
        original.retry()
        runCurrent()
        assertTrue(original.state.value is AccountAuthState.Retry)

        fixture.token("refresh_token", "refresh_token", "refresh-rotated", "after-restart")
        fixture.admit("after-restart")
        val restarted = fixture.auth()
        restarted.restore()
        runCurrent()
        assertEquals(account, restarted.lease().accountId)
        assertEquals("refresh-after-restart", fixture.saved().refreshToken)
        fixture.assertFinished()
    }

    @Test fun `uninvited and mismatched accounts or invalid refresh are discarded`() = runTest {
        val fixture = Fixture(this)
        val denied = fixture.auth()
        denied.restore()
        runCurrent()
        val redirect = authorize(denied).queryParameter("redirect_to")
        fixture.token("pkce", "auth_code", "denied-code", "denied")
        fixture.admit("denied", 403)
        denied.receiveCallback("$redirect?code=denied-code")
        runCurrent()
        assertTrue(denied.state.value is AccountAuthState.SignedOut)
        assertNull(fixture.store.value)

        fixture.remember()
        fixture.token("refresh_token", "refresh_token", "refresh-old", "mismatched")
        fixture.admit("mismatched", admittedAccount = UUID.fromString("1a1a1a1a-1a1a-4a1a-8a1a-1a1a1a1a1a1a"))
        val mismatched = fixture.auth()
        mismatched.restore()
        runCurrent()
        assertTrue(mismatched.state.value is AccountAuthState.SignedOut)
        assertNull(fixture.store.value)

        fixture.remember()
        fixture.reply { request ->
            assertEquals("refresh_token", request.url.queryParameter("grant_type"))
            Reply(400, """{"error_code":"refresh_token_not_found"}""")
        }
        val invalid = fixture.auth()
        invalid.restore()
        runCurrent()
        assertTrue(invalid.state.value is AccountAuthState.SignedOut)
        assertNull(fixture.store.value)
        fixture.assertFinished()
    }

    @Test fun `pending deletion cannot open a planner until explicit recovery and readmission`() = runTest {
        val fixture = Fixture(this)
        fixture.remember()
        fixture.token("refresh_token", "refresh_token", "refresh-old", "first")
        fixture.reply { Reply(403, """{"detail":"Account pending deletion"}""") }
        val auth = fixture.auth()
        auth.restore()
        runCurrent()
        assertEquals(AccountAuthState.PendingDeletion, auth.state.value)
        assertNull(auth.state.value.lease)
        fixture.reply { request ->
            assertEquals("/account/recover", request.url.encodedPath)
            assertEquals("POST", request.method)
            assertEquals("Bearer access-first", request.header("Authorization"))
            assertNull(request.header("X-API-Key"))
            Reply(204)
        }
        fixture.admit("first")
        auth.recover()
        auth.recover()
        runCurrent()
        assertEquals(account, auth.lease().accountId)
        fixture.assertFinished()
    }

    @Test fun `stale recovery requires a fresh sign in and clears credentials`() = runTest {
        val fixture = Fixture(this)
        fixture.remember()
        fixture.token("refresh_token", "refresh_token", "refresh-old", "first")
        fixture.reply { Reply(403, """{"detail":"Account pending deletion"}""") }
        fixture.reply { Reply(428) }
        val auth = fixture.auth()
        auth.restore()
        runCurrent()
        auth.recover()
        runCurrent()
        assertEquals(AccountAuthState.SignedOut(AccountAuthFailure.RECENT_SIGN_IN.text), auth.state.value)
        assertNull(fixture.store.value)
        fixture.assertFinished()
    }

    @Test fun `concurrent planner 401 responses admit a single replacement before retry`() = runTest {
        val firstRequests = CountDownLatch(2)
        val received = ConcurrentLinkedQueue<String>()
        PlannerServer { _, authorization ->
            received.add(authorization)
            if (authorization == "Bearer access-first") {
                firstRequests.countDown()
                check(firstRequests.await(5, SECONDS))
                401
            } else 200
        }.use { planner ->
            val fixture = Fixture(this, planner.origin)
            val auth = fixture.restoreActive()
            fixture.token("refresh_token", "refresh_token", "refresh-first", "rotated")
            fixture.admit("rotated")
            val lease = auth.lease()
            val callers = Executors.newFixedThreadPool(2)
            try {
                val requests = List(2) { callers.submit<Int> { lease.get(planner.origin) } }
                requests.forEach { assertEquals(200, it.get(5, SECONDS).toInt()) }
            } finally {
                callers.shutdownNow()
            }
            assertEquals(listOf("Bearer access-first", "Bearer access-first", "Bearer access-rotated", "Bearer access-rotated"), received.toList())
            assertTrue(auth.lease() === lease)
            assertEquals("refresh-rotated", fixture.saved().refreshToken)
            fixture.assertFinished()
        }
    }

    @Test fun `planner refusal closes the active session without waiting for token expiry`() = runTest {
        PlannerServer { _, _ -> 403 }.use { planner ->
            val fixture = Fixture(this, planner.origin)
            val auth = fixture.restoreActive()
            val lease = auth.lease()
            assertThrows(IOException::class.java) { lease.get(planner.origin) }
            assertFalse(lease.active)
            assertTrue(auth.state.value is AccountAuthState.SignedOut)
            assertNull(fixture.store.value)
            fixture.assertFinished()
        }
    }

    @Test fun `expired bearer stays off the wire while admission is unavailable`() = runTest {
        val received = ConcurrentLinkedQueue<String>()
        PlannerServer { _, authorization ->
            received.add(authorization)
            200
        }.use { planner ->
            val fixture = Fixture(this, planner.origin)
            val auth = fixture.restoreActive()
            val oldLease = auth.lease()
            fixture.now += 3600 * 1000L
            fixture.token("refresh_token", "refresh_token", "refresh-first", "rotated")
            fixture.admit("rotated", 503)
            assertThrows(IOException::class.java) { oldLease.get(planner.origin) }
            assertTrue(auth.state.value is AccountAuthState.Retry)
            assertTrue(auth.state.value.lease === oldLease)
            assertFalse(oldLease.active)
            assertThrows(IOException::class.java) { oldLease.get(planner.origin) }
            assertTrue(received.isEmpty())

            fixture.admit("rotated")
            auth.retry()
            assertTrue(auth.state.value.lease === oldLease)
            assertThrows(IOException::class.java) { oldLease.get(planner.origin) }
            runCurrent()
            assertTrue(auth.lease() === oldLease)
            assertEquals(200, auth.lease().get(planner.origin))
            assertEquals(listOf("Bearer access-rotated"), received.toList())
            fixture.assertFinished()
        }
    }

    @Test fun `a paused planner is discarded if retry admits a different account`() = runTest {
        val fixture = Fixture(this)
        val auth = fixture.restoreActive()
        val lease = auth.lease()
        fixture.now += 3600 * 1000L
        fixture.token("refresh_token", "refresh_token", "refresh-first", "rotated")
        fixture.admit("rotated", 503)
        assertThrows(IOException::class.java) { lease.get(reviewOrigin) }
        assertTrue(auth.state.value.lease === lease)
        fixture.admit("rotated", admittedAccount = UUID.randomUUID())
        auth.retry()
        runCurrent()
        assertTrue(auth.state.value is AccountAuthState.SignedOut)
        assertNull(auth.state.value.lease)
        assertNull(fixture.store.value)
        assertFalse(lease.active)
        fixture.assertFinished()
    }

    @Test fun `sign out cancels a running planner request and rejects the closed client`() = runTest {
        val started = CountDownLatch(1)
        val release = CountDownLatch(1)
        val plannerCalls = AtomicInteger()
        PlannerServer { _, _ ->
            plannerCalls.incrementAndGet()
            started.countDown()
            check(release.await(5, SECONDS))
            200
        }.use { planner ->
            val fixture = Fixture(this, planner.origin)
            val auth = fixture.restoreActive()
            val lease = auth.lease()
            val callers = Executors.newSingleThreadExecutor()
            try {
                val request = callers.submit<IOException> { assertThrows(IOException::class.java) { lease.get(planner.origin) } }
                assertTrue(started.await(5, SECONDS))
                fixture.logout("first")
                auth.signOut()
                assertFalse(lease.active)
                request.get(5, SECONDS)
                assertThrows(IOException::class.java) { lease.get(planner.origin) }
                runCurrent()
                assertNull(fixture.store.value)
                assertEquals(1, plannerCalls.get())
                fixture.assertFinished()
            } finally {
                release.countDown()
                callers.shutdownNow()
            }
        }
    }

    @Test fun `late refresh after sign out cannot restore the credential or send a planner request`() = runTest {
        val fixture = Fixture(this)
        val auth = fixture.restoreActive()
        val oldLease = auth.lease()
        val started = CountDownLatch(1)
        val release = CountDownLatch(1)
        fixture.now += 3600 * 1000L
        fixture.token("refresh_token", "refresh_token", "refresh-first", "late") {
            started.countDown()
            check(release.await(5, SECONDS))
        }
        val callers = Executors.newSingleThreadExecutor()
        try {
            val request = callers.submit<IOException> { assertThrows(IOException::class.java) { oldLease.get(reviewOrigin) } }
            assertTrue(started.await(5, SECONDS))
            fixture.logout("first")
            auth.signOut()
            runCurrent()
            release.countDown()
            request.get(5, SECONDS)
            assertEquals(AccountAuthState.SignedOut(), auth.state.value)
            assertNull(fixture.store.value)
            fixture.assertFinished()
        } finally {
            release.countDown()
            callers.shutdownNow()
        }
    }

    @Test fun `planner bearer stays on its origin and redirects are returned unfollowed`() = runTest {
        val paths = ConcurrentLinkedQueue<String>()
        PlannerServer("/redirect-target") { path, authorization ->
            paths.add(path)
            assertEquals("Bearer access-first", authorization)
            307
        }.use { planner ->
            val fixture = Fixture(this, planner.origin)
            val lease = fixture.restoreActive().lease()
            val otherOrigin = planner.origin.newBuilder().host("localhost").build()
            assertThrows(IOException::class.java) { lease.get(otherOrigin) }
            val urls = listOf(planner.origin, planner.origin.newBuilder().addPathSegment("test").build())
            urls.forEach { assertEquals(307, lease.get(it)) }
            assertEquals(listOf("/", "/test"), paths.toList())
            fixture.assertFinished()
        }
    }

    private fun AccountAuth.lease() = (state.value as AccountAuthState.Active).lease

    private fun AccountLease.get(url: HttpUrl): Int = client.newCall(Request.Builder().url(url).build()).execute().use { it.code }

    private fun TestScope.authorize(auth: AccountAuth): HttpUrl {
        var url: String? = null
        auth.beginSignIn { url = it }
        runCurrent()
        return checkNotNull(url).toHttpUrl()
    }

    private class Fixture(private val scope: TestScope, private val planner: HttpUrl = reviewOrigin) {
        val store = MemoryStore()
        var now = 50_000L
        private val replies = ConcurrentLinkedQueue<(Request) -> Reply>()
        private val dispatcher = StandardTestDispatcher(scope.testScheduler)
        private val server = accountHttpClient().addInterceptor { chain ->
            val request = chain.request()
            val response = checkNotNull(replies.poll()) { "Unexpected auth request ${request.url.encodedPath}" }(request)
            Response.Builder().request(request).protocol(Protocol.HTTP_1_1).code(response.code).message("Test response")
                .body(response.body.toResponseBody()).build()
        }.build()

        fun auth() = AccountAuth(scope, store, AccountAuthHttp(planner, project, publishableKey, server), dispatcher, dispatcher, { now }, { "Asia/Singapore" })

        fun restoreActive(): AccountAuth {
            remember()
            token("refresh_token", "refresh_token", "refresh-old", "first")
            admit("first")
            return auth().also { auth ->
                auth.restore()
                scope.runCurrent()
            }
        }

        fun remember() = store.write(StoredAccountAuth.Credential("refresh-old", account.toString()))

        fun saved() = store.value as StoredAccountAuth.Credential

        fun reply(action: (Request) -> Reply) {
            replies.add(action)
        }

        fun token(grant: String, field: String, value: String, label: String, check: (JsonObject) -> Unit = {}) {
            reply { request ->
                assertEquals("https://$project.supabase.co/auth/v1/token?grant_type=$grant", request.url.toString())
                assertEquals(publishableKey, request.header("apikey"))
                assertNull(request.header("Authorization"))
                val json = Json.parseToJsonElement(request.bodyText()).jsonObject
                assertEquals(value, json.getValue(field).jsonPrimitive.content)
                check(json)
                Reply(200, """{"access_token":"access-$label","refresh_token":"refresh-$label","expires_in":3600,"token_type":"bearer"}""")
            }
        }

        fun admit(label: String, status: Int = 200, admittedAccount: UUID = account, analytics: Boolean = false) {
            reply { request ->
                assertEquals(planner.newBuilder().addPathSegments("auth/session").build(), request.url)
                assertEquals("POST", request.method)
                assertEquals("Bearer access-$label", request.header("Authorization"))
                assertNull(request.header("apikey"))
                assertEquals("Asia/Singapore", Json.parseToJsonElement(request.bodyText()).jsonObject.getValue("timezone").jsonPrimitive.content)
                if (status == 200) Reply(status, """{"account_id":"$admittedAccount","analytics":$analytics}""") else Reply(status)
            }
        }

        fun logout(label: String) {
            reply { request ->
                assertEquals("https://$project.supabase.co/auth/v1/logout?scope=local", request.url.toString())
                assertEquals("POST", request.method)
                assertEquals("Bearer access-$label", request.header("Authorization"))
                Reply(204)
            }
        }

        fun assertFinished() = assertTrue(replies.isEmpty())

        private fun Request.bodyText(): String = Buffer().also { checkNotNull(body).writeTo(it) }.readUtf8()
    }

    private class MemoryStore : AccountAuthStore {
        @Volatile var value: StoredAccountAuth? = null
        override fun read() = value
        override fun write(value: StoredAccountAuth) {
            this.value = value
        }
        override fun clear() {
            value = null
        }
    }

    private class Reply(val code: Int, val body: String = "{}")

    private class PlannerServer(redirect: String? = null, respond: (String, String) -> Int) : AutoCloseable {
        private val executor = Executors.newCachedThreadPool()
        private val server = ServerSocket().apply { bind(InetSocketAddress("127.0.0.1", 0)) }
        val origin = "http://127.0.0.1:${server.localPort}/".toHttpUrl()

        init {
            executor.execute {
                while (!server.isClosed) {
                    val socket = try {
                        server.accept()
                    } catch (_: SocketException) {
                        break
                    }
                    executor.execute {
                        socket.use { connection ->
                            connection.soTimeout = 5000
                            val reader = connection.getInputStream().bufferedReader()
                            val path = reader.readLine().split(' ')[1]
                            val authorization = generateSequence(reader::readLine).takeWhile(String::isNotEmpty).toList()
                                .firstOrNull { it.startsWith("Authorization:", ignoreCase = true) }
                                ?.substringAfter(':')?.trim().orEmpty()
                            val status = respond(path, authorization)
                            val location = redirect?.let { "Location: $it\r\n" }.orEmpty()
                            val reply = "HTTP/1.1 $status Test response\r\nContent-Length: 0\r\nConnection: close\r\n$location\r\n"
                            connection.getOutputStream().apply { write(reply.toByteArray()); flush() }
                        }
                    }
                }
            }
        }

        override fun close() {
            server.close()
            executor.shutdownNow()
        }
    }

    private companion object {
        const val project = "abcdefghijklmnopqrst"
        const val publishableKey = "sb_publishable_fake"
        val reviewOrigin = "http://10.0.2.2:18053/".toHttpUrl()
        val account = UUID.fromString("66374fce-0764-4084-94e4-4342581caf2b")
    }
}
