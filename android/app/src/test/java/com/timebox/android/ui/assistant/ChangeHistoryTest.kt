package com.timebox.android.ui.assistant

import com.timebox.android.auth.AccountBearer
import com.timebox.android.auth.AccountLease
import com.timebox.android.data.TimeboxRepository
import com.timebox.android.data.remote.ApiFactory
import com.timebox.android.data.remote.ChangeHistoryEntry
import com.timebox.android.data.remote.ChangeSource
import java.time.ZoneId
import java.util.UUID
import kotlinx.coroutines.flow.emptyFlow
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Request
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.Assert.*
import org.junit.Test

class ChangeHistoryTest {
    private val origin = "https://timebox.example/".toHttpUrl()

    @Test fun `scoped history sends task and cursor and decodes the receipt link`() = runTest {
        val repository = repository { request ->
            assertEquals("GET", request.method)
            assertEquals("/change-history", request.url.encodedPath)
            assertEquals("25", request.url.queryParameter("before"))
            assertEquals("50", request.url.queryParameter("limit"))
            assertEquals("4", request.url.queryParameter("task_id"))
            assertNull(request.url.queryParameter("needs_review"))
            request.reply(page(entry(24, "quick_tracking", "Recorded a call", needsReview = true, reviewId = "7"), "24"))
        }

        val result = repository.changeHistory(before = 25, taskId = 4).getOrThrow()
        val entry = result.items.single()
        assertEquals(24L, result.nextBefore)
        assertEquals(ChangeSource.QuickTracking, entry.source)
        assertEquals("Recorded a call", entry.summary)
        assertEquals(listOf("Changed the title"), entry.details)
        assertEquals(7L, entry.reviewId)
        assertTrue(entry.needsReview)
        assertFalse(entry.canAcknowledge)
    }

    @Test fun `pending changes can be acknowledged through the account client with an empty post`() = runTest {
        var pending = true
        val alice = AccountLease(UUID.randomUUID(), origin, AccountBearer("alice", 60), { 0 }, {}, {})
        val bob = AccountLease(UUID.randomUUID(), origin, AccountBearer("bob", 60), { 0 }, {}, {})
        fun account(lease: AccountLease) = repository(lease.client) { request ->
            when (request.method) {
                "POST" -> {
                    assertEquals("Bearer alice", request.header("Authorization"))
                    assertEquals("/change-history/12/acknowledge", request.url.encodedPath)
                    assertEquals(0L, request.body?.contentLength())
                    pending = false
                    request.reply("", 204)
                }
                else -> when (request.header("Authorization")) {
                    "Bearer alice" -> {
                        val pendingOnly = request.url.queryParameter("needs_review") == "true"
                        request.reply(page(if (pending || !pendingOnly) entry(12, "mcp", "Alice task", pending) else ""))
                    }
                    "Bearer bob" -> request.reply(page(entry(12, "manual", "Bob task")))
                    else -> error("Expected an account bearer")
                }
            }
        }
        try {
            val aliceRepository = account(alice)
            assertTrue(aliceRepository.changeHistory(needsReview = true).getOrThrow().items.single().canAcknowledge)
            aliceRepository.acknowledgeChange(12).getOrThrow()
            assertTrue(aliceRepository.changeHistory(needsReview = true).getOrThrow().items.isEmpty())
            val acknowledged = aliceRepository.changeHistory().getOrThrow().items.single()
            assertEquals("Alice task", acknowledged.summary)
            assertFalse(acknowledged.needsReview)
            alice.close()
            assertTrue(aliceRepository.changeHistory().isFailure)
            assertEquals("Bob task", account(bob).changeHistory().getOrThrow().items.single().summary)
        } finally {
            alice.close()
            bob.close()
        }
    }

    @Test fun `ledger filters reset the cursor and paginate in the selected order`() = runTest {
        val repository = repository { request ->
            if (request.url.queryParameter("source") == null) {
                request.reply(page(entry(12, "manual", "Moved a task"), "12"))
            } else {
                assertEquals("quick_tracking", request.url.queryParameter("source"))
                assertEquals("oldest", request.url.queryParameter("order"))
                assertEquals("4", request.url.queryParameter("task_id"))
                when (request.url.queryParameter("before")) {
                    null -> request.reply(page(entry(1, "quick_tracking", "Started"), "1"))
                    "1" -> request.reply(page(entry(8, "quick_tracking", "Stopped")))
                    else -> error("Unexpected cursor")
                }
            }
        }
        val feed = ChangeHistoryFeed()
        feed.load(repository, 4, false)
        feed.select(HistoryFilter(ChangeSource.QuickTracking, oldestFirst = true))
        assertNull(feed.page)
        feed.load(repository, 4, false)
        feed.load(repository, 4, false, more = true)
        assertEquals(listOf("Started", "Stopped"), feed.page?.items?.map { it.summary })
        assertNull(feed.page?.nextBefore)
    }

    @Test fun `status is sent with each cursor and hides unmatched rows from older servers`() = runTest {
        val repository = repository { request ->
            assertEquals("reviewed", request.url.queryParameter("status"))
            if (request.url.queryParameter("before") == null) {
                request.reply(page(entry(8, "manual", "Task") + "," + entry(7, "mcp", "Reviewed block"), "7"))
            } else {
                assertEquals("7", request.url.queryParameter("before"))
                request.reply(page(entry(6, "assistant", "Recording", reviewId = "5")))
            }
        }
        val feed = ChangeHistoryFeed()
        feed.select(HistoryFilter(status = HistoryStatus.Reviewed))
        feed.load(repository, null, false)
        feed.load(repository, null, false, more = true)
        assertEquals(listOf(7L, 6L), feed.page?.items?.map { it.id })
    }

    @Test fun `acknowledging a filtered change removes it from pending results`() = runTest {
        val repository = repository { request ->
            assertEquals("needs_review", request.url.queryParameter("status"))
            assertNull(request.url.queryParameter("needs_review"))
            request.reply(page(entry(2, "mcp", "Pending block", needsReview = true)))
        }
        val feed = ChangeHistoryFeed()
        feed.select(HistoryFilter(status = HistoryStatus.Pending))
        feed.load(repository, null, false)
        assertEquals(1, feed.page?.items?.size)
        feed.markReviewed(2L, pendingOnly = false)
        assertTrue(feed.page!!.items.isEmpty())
    }

    @Test fun `earlier pages remain visible if loading later changes fails`() = runTest {
        var unavailable = false
        val repository = repository { request ->
            when {
                unavailable -> request.reply("{}", 503)
                request.url.queryParameter("before") == "12" -> request.reply(page(entry(8, "system", "Archived a task")))
                else -> request.reply(page(entry(12, "mcp", "Moved a task", needsReview = true), "12"))
            }
        }
        val feed = ChangeHistoryFeed()
        feed.load(repository, taskId = null, pendingOnly = false)
        feed.load(repository, taskId = null, pendingOnly = false, more = true)
        assertEquals(listOf("Moved a task", "Archived a task"), feed.page?.items?.map { it.summary })

        unavailable = true
        feed.load(repository, taskId = null, pendingOnly = false)
        assertNotNull(feed.error)
        assertEquals(listOf("Moved a task", "Archived a task"), feed.page?.items?.map { it.summary })
    }

    @Test fun `old linked receipt opens after it is reviewed on another device`() = runTest {
        val transport = object : AssistantTransport {
            override suspend fun create() = "unused"
            override suspend fun delete(conversation: String) {}
            override suspend fun stop(conversation: String, run: String) {}
            override suspend fun acknowledge(conversation: String, run: String) {}
            override fun stream(conversation: String, run: String, message: String) = emptyFlow<AssistantEvent>()
            override suspend fun reviewRequest(path: String, body: JsonObject?) = buildJsonObject {
                put("timezone", "Asia/Singapore")
                putJsonArray("items") {
                    if (path == "reviews?reviewed=true&before=9") add(buildJsonObject {
                        put("id", 8)
                        put("reviewed", true)
                    })
                }
            }
        }
        val controller = AssistantController(backgroundScope) { transport }
        val entry = ChangeHistoryEntry(14, "2026-10-23T01:00:00Z", ChangeSource.Assistant, "Stopped tracking", emptyList(), true, 8)

        val review = checkNotNull(controller.findReview(entry, ZoneId.of("UTC")))
        assertEquals("8", review.row["id"].toString())
        assertEquals("true", review.row["reviewed"].toString())
        assertEquals(ZoneId.of("Asia/Singapore"), review.zone)
    }

    private fun repository(client: OkHttpClient = OkHttpClient(), handler: (Request) -> Response) = TimeboxRepository(
        ApiFactory.forAccount(origin.toString(), client.newBuilder().addInterceptor { handler(it.request()) }.build()),
    )

    private fun Request.reply(body: String, code: Int = 200) = Response.Builder()
        .request(this).protocol(Protocol.HTTP_1_1).code(code).message("Test response")
        .body(body.toResponseBody("application/json".toMediaType())).build()

    private fun page(item: String, next: String = "null") = """{"items":[$item],"next_before":$next}"""

    private fun entry(id: Long, source: String, summary: String, needsReview: Boolean = false, reviewId: String = "null") = """
        {"id":$id,"occurred_at":"2026-10-23T01:00:00Z","source":"$source","summary":"$summary",
        "details":["Changed the title"],"needs_review":$needsReview,"review_id":$reviewId}
    """.trimIndent()
}
