package com.timebox.android.auth

import com.timebox.android.BuildConfig
import com.timebox.android.auth.AccountProvider.Profile
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import okio.Buffer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Test
import java.util.UUID

@OptIn(ExperimentalCoroutinesApi::class)
class AccountProviderTest {
    @Test fun `local profiles use real admission and cannot switch an active lease`() = runTest {
        assertEquals("com.timebox.android.issue353.dev", BuildConfig.APPLICATION_ID)
        assertEquals(listOf("alice", "bob", "new"), Profile.entries.map { it.id })
        val account = UUID.randomUUID()
        val requests = mutableListOf<String>()
        val server = accountHttpClient().addInterceptor { chain ->
            val request = chain.request()
            assertEquals("POST", request.method)
            assertEquals(BuildConfig.DEFAULT_BASE_URL.trimEnd('/'), request.url.toString().substringBefore("/auth/"))
            assertNull(request.header("apikey"))
            val route = request.url.toString().substringAfter("/auth/")
            requests.add(route)
            val body = Buffer().also { checkNotNull(request.body).writeTo(it) }.readUtf8()
            val response = when (route) {
                "v1/token?grant_type=dev" -> {
                    assertEquals("""{"profile":"alice"}""", body)
                    token("initial")
                }
                "v1/token?grant_type=refresh_token" -> {
                    assertEquals("""{"refresh_token":"refresh-initial"}""", body)
                    token("rotated")
                }
                "session" -> {
                    assertEquals("""{"timezone":"Asia/Singapore"}""", body)
                    assertEquals(if (requests.size == 2) "Bearer initial" else "Bearer rotated", request.header("Authorization"))
                    """{"account_id":"$account"}"""
                }
                "v1/logout?scope=local" -> {
                    assertEquals("Bearer rotated", request.header("Authorization"))
                    ""
                }
                else -> error("Unexpected request: $route")
            }
            Response.Builder().request(request).protocol(Protocol.HTTP_1_1).code(200).message("OK")
                .body(response.toResponseBody()).build()
        }.build()
        val store = object : AccountAuthStore {
            var saved: StoredAccountAuth? = null
            override fun read() = saved
            override fun write(value: StoredAccountAuth) { saved = value }
            override fun clear() { saved = null }
        }
        val dispatcher = StandardTestDispatcher(testScheduler)
        fun launch() = AccountAuth(this, store, AccountProvider.configuredHttp(server), dispatcher, dispatcher,
            { 0L }, { "Asia/Singapore" }).also { it.restore(); runCurrent() }

        val original = launch()
        AccountProvider.signIn(original, Profile.Alice)
        AccountProvider.signIn(original, Profile.Bob)
        runCurrent()
        assertEquals(account, (original.state.value as AccountAuthState.Active).lease.accountId)
        val restarted = launch()
        val lease = (restarted.state.value as AccountAuthState.Active).lease
        assertEquals(account, lease.accountId)
        AccountProvider.signIn(restarted, Profile.NewUser)
        runCurrent()
        restarted.signOut()
        runCurrent()
        assertFalse(lease.active)
        assertNull(store.saved)
        assertEquals(AccountAuthState.SignedOut(), restarted.state.value)
        assertEquals(listOf("v1/token?grant_type=dev", "session", "v1/token?grant_type=refresh_token", "session",
            "v1/logout?scope=local"), requests)
    }

    private fun token(label: String) =
        """{"access_token":"$label","refresh_token":"refresh-$label","expires_in":3600,"token_type":"bearer"}"""
}
