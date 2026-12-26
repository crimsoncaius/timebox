package com.timebox.android.ui.settings

import com.timebox.android.data.remote.ApiFactory
import com.timebox.android.data.remote.AssistantGrant
import kotlinx.coroutines.runBlocking
import okhttp3.OkHttpClient
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import retrofit2.HttpException

class AssistantConnectionsTest {
    private fun grant(id: String, second: Int, assistant: String? = "example") = AssistantGrant(
        id, "Example", "2026-12-26T01:03:$second.123456Z", listOf("read", "write"), assistant,
    )

    @Test fun connectionsApprovedInTheSameMinuteStayDistinguishable() {
        val first = grant("one", 36)
        val second = grant("two", 50)
        assertEquals("2026-12-26 01:03:36 UTC", first.connected)
        assertEquals("2026-12-26 01:03:50 UTC", second.connected)
        assertEquals("Remove only this connection for Example. Read and write, connected 2026-12-26 01:03:50 UTC.",
            revokeExplanation(second, listOf(first, second)))
        val sameSecond = listOf(first, grant("two", 36))
        assertFalse(first.connectionLabel(sameSecond) == sameSecond[1].connectionLabel(sameSecond))
        assertTrue(revokeExplanation(first, sameSecond).contains(first.connectionLabel(sameSecond)))
    }

    @Test fun disconnectReportsANewerConnectionOfTheSameAssistant() {
        val listed = listOf(grant("one", 36))
        assertNull(stillConnected(listed, emptyList()))
        assertNull(stillConnected(listed, listOf(grant("two", 50, assistant = "other"))))
        assertEquals("Removed the listed connections. Example has a newer connection that still has access.",
            stillConnected(listed, listOf(grant("two", 50))))
    }

    @Test fun disconnectNamesTheListedConnectionsAndRecognizesOnesAlreadyRemoved() = runBlocking {
        MockWebServer().use { server ->
            server.start()
            for (status in listOf(204, 404, 503, 204)) server.enqueue(MockResponse().setResponseCode(status))
            val api = ApiFactory.forAccount(server.url("/").toString(), OkHttpClient())
            val listed = listOf(grant("one", 36), grant("two", 50))
            assertTrue(removedNow { api.disconnect(listed) })
            assertFalse(removedNow { api.disconnect(listed) })
            val failure = runCatching { removedNow { api.disconnect(listed) } }.exceptionOrNull()
            assertEquals(503, (failure as HttpException).code())
            repeat(3) { assertEquals("/account/assistants/example?grant=one&grant=two", server.takeRequest().path) }
            assertTrue(removedNow { api.disconnect(listOf(grant("old", 36, assistant = null))) })
            assertEquals("/account/grants/old", server.takeRequest().path)
        }
    }
}
