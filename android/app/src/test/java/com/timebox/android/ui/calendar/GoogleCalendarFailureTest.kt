package com.timebox.android.ui.calendar

import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Test
import java.io.IOException
import okhttp3.ResponseBody.Companion.toResponseBody
import retrofit2.HttpException
import retrofit2.Response

class GoogleCalendarFailureTest {
    @Test fun coldConnectionCanRecoverBeforeShowingAnError() = runTest {
        var attempts = 0
        val calendar = JsonObject(emptyMap())
        val result = readDayCalendar {
            if (++attempts == 1) throw IOException()
            calendar
        }
        assertEquals(calendar, result)
        assertEquals(2, attempts)
    }

    @Test fun persistentConnectionFailureStopsAfterOneRetry() = runTest {
        var attempts = 0
        val failure = IOException()
        val result = runCatching { readDayCalendar { attempts++; throw failure } }
        assertEquals(failure, result.exceptionOrNull())
        assertEquals(2, attempts)
    }

    @Test fun deniedRequestIsNotRetried() = runTest {
        var attempts = 0
        val denied = HttpException(Response.error<Any>(403, "".toResponseBody()))
        val result = runCatching { readDayCalendar { attempts++; throw denied } }
        assertEquals(denied, result.exceptionOrNull())
        assertEquals(1, attempts)
    }

    @Test fun failuresOfferRecoveryWithoutExposingTransportDetails() {
        assertEquals("Cannot reach Timebox. Check your connection and try again.", calendarFailure(IOException("internal host:8001")))
        val denied = HttpException(Response.error<Any>(401, "secret diagnostic".toResponseBody()))
        val message = if (com.timebox.android.BuildConfig.MULTI_USER) "Sign in to Timebox again."
            else "Timebox could not verify this device. Check the API key under Advanced in Settings."
        assertEquals(message, calendarFailure(denied))
        val stale = HttpException(Response.error<Any>(428, "secret diagnostic".toResponseBody()))
        assertEquals("Sign out and sign in again before changing your Calendar connection.", calendarFailure(stale))
        assertFalse(calendarFailure(IllegalStateException("raw parser output")).contains("raw parser"))
    }
}
