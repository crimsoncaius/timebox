package com.timebox.android.auth

import com.timebox.android.data.AppSettings
import com.timebox.android.data.remote.ApiFactory
import com.timebox.android.ui.assistant.HttpAssistantTransport
import java.util.UUID
import java.util.concurrent.ConcurrentLinkedQueue
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonObject
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.Protocol
import okhttp3.Request
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import retrofit2.HttpException

class AccountApiTest {
    @Test fun plannerCalendarQuickTrackingAndAccountControlsUseTheSameLease() = runBlocking {
        val origin = "https://api.example.com/".toHttpUrl()
        val lease = AccountLease(UUID.randomUUID(), origin, AccountBearer("session", Long.MAX_VALUE),
            { 0L }, { error("Unexpected refresh") }, { error("Unexpected denial") })
        val requests = ConcurrentLinkedQueue<Request>()
        val client = lease.client.newBuilder().addInterceptor { chain ->
            val request = chain.request()
            requests.add(request)
            val (status, json) = when ("${request.method} ${request.url.encodedPath}") {
                "GET /planner/health" -> 200 to """{"today":"2026-12-11","timezone":"America/New_York"}"""
                "GET /account" -> 200 to """{"email":"alice@example.com","admin":false,"status":"active","timezone":"America/New_York"}"""
                "GET /account/grants" -> 200 to """[{"client":"Test","assistant_id":"test","write_paused":true,"id":"one","permissions":["read"],"created_at":"2026-12-12T00:00:00Z"}]"""
                "PATCH /account/assistants/test", "DELETE /account/assistants/test" -> 204 to ""
                "DELETE /account/grants/one" -> 204 to ""
                "GET /account/export" -> 200 to """{"records":{}}"""
                "POST /account/sign-out-all" -> 200 to """{"status":"signed_out"}"""
                "POST /account/delete" -> 428 to "{}"
                "GET /google-calendar" -> 200 to """{"connected":false}"""
                "POST /assistant/quick-tracking" -> 200 to """{"request_id":"one","source":"tile","question":"track","received_at":"2026-12-12T00:00:00Z","timezone":"America/New_York","message":"OK"}"""
                else -> 404 to "{}"
            }
            Response.Builder().request(request).code(status).protocol(Protocol.HTTP_1_1)
                .message("fixture").body(json.toResponseBody()).build()
        }.build()
        val api = ApiFactory.forAccount(origin.toString(), client)
        val quick = HttpAssistantTransport(AppSettings(origin.toString(), "ignored", null, "alice"), accountClient = client)
        assertEquals("2026-12-11", api.plannerHealth().today)
        assertFalse(api.account().admin)
        assertEquals("false", api.googleCalendar()["connected"].toString())
        assertEquals("one", quick.interpretQuick(JsonObject(emptyMap())).requestId)
        val grant = api.grants().single()
        assertEquals(listOf("read"), grant.permissions)
        assertTrue(grant.writePaused)
        api.setAssistantAccess(requireNotNull(grant.assistantId), mapOf("allow_changes" to true))
        api.disconnectAssistant(grant.assistantId, listOf(grant.id, "two"))
        api.revokeGrant(grant.id)
        api.exportAccount().use { assertEquals("""{"records":{}}""", it.string()) }
        val failure = runCatching { api.deleteAccount() }.exceptionOrNull() as HttpException
        assertEquals(428, failure.code())
        assertTrue(lease.active)
        api.signOutAll()
        lease.close()
        assertTrue(runCatching { api.account() }.isFailure)
        assertEquals(11, requests.size)
        val disconnect = requests.single { it.method == "DELETE" && "assistants" in it.url.pathSegments }
        assertEquals(listOf("one", "two"), disconnect.url.queryParameterValues("grant"))
        requests.forEach { request ->
            assertEquals("android", request.header("X-Timebox-Platform"))
            assertEquals("Bearer session", request.header("Authorization"))
            assertNull(request.header("X-API-Key"))
            assertNull(request.header("apikey"))
        }
    }
}
