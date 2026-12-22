package com.timebox.android.data

import com.timebox.android.auth.AccountBearer
import com.timebox.android.auth.AccountLease
import com.timebox.android.data.remote.ApiFactory
import java.util.UUID
import kotlinx.coroutines.runBlocking
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.Assert.assertEquals
import org.junit.Test

class AnalyticsPlatformTest {
    @Test fun dayViewUsesTheActiveAccountAndAndroidPlatform() = runBlocking {
        val origin = "https://api.example.invalid/".toHttpUrl()
        val lease = AccountLease(UUID.randomUUID(), origin, AccountBearer("alice", Long.MAX_VALUE),
            { 0L }, { error("Unexpected refresh") }, { error("Unexpected denial") })
        val client = lease.client.newBuilder().addInterceptor { chain ->
            val request = chain.request()
            assertEquals("POST", request.method)
            assertEquals("/analytics/screen", request.url.encodedPath)
            assertEquals("day", request.url.queryParameter("page"))
            assertEquals("android", request.header("X-Timebox-Platform"))
            assertEquals("Bearer alice", request.header("Authorization"))
            Response.Builder().request(request).protocol(Protocol.HTTP_1_1).code(200)
                .message("OK").body("{}".toResponseBody()).build()
        }.build()
        try {
            ApiFactory.forAccount(origin.toString(), client).screenViewed("day")
        } finally {
            lease.close()
        }
    }
}
