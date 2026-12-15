package com.timebox.android.ui.assistant

import androidx.test.platform.app.InstrumentationRegistry
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class LocalRouterTest {
    @Test fun pinnedExportMatchesTransferLogits() = runBlocking {
        val directory = InstrumentationRegistry.getInstrumentation().targetContext.noBackupFilesDir
        val day = AssistantScreenContext(AssistantPage.day)
        assertNull(localRouteLogit(directory.resolve("missing"), day, "Track Reading"))
        assertNull(localRouteLogit(directory, day.copy(page = AssistantPage.quick), "Track Reading"))
        assertNull(localRouteLogit(directory, day, "Track café"))
        assertNull(localRouteLogit(directory, day, "Track ".repeat(24)))
        assertNull(localRouteLogit(directory, day, "[PAD]"))
        val samples = listOf(
            Triple(AssistantPage.day, "Show me Time Goals", 4.15289f),
            Triple(AssistantPage.day, "What's next?", -2.57333f),
            Triple(AssistantPage.habits, "Tick Reading yesterday", -2.07324f),
            Triple(AssistantPage.settings, "Start tracking lunch", 4.146f),
            Triple(AssistantPage.change_history, "Which changes still need review?", -6.19232f),
        )
        for ((page, message, expected) in samples) {
            val actual = localRouteLogit(directory, AssistantScreenContext(page), message)
            assertEquals(message, expected, requireNotNull(actual), 0.001f)
        }
    }

    @Test fun replayEvaluatorPredictions() = runBlocking {
        val directory = InstrumentationRegistry.getInstrumentation().targetContext.noBackupFilesDir
        val file = directory.resolve("ts150-dense-predictions.json")
        org.junit.Assume.assumeTrue(file.exists())
        val predictions = org.json.JSONObject(file.readText())
        for (split in listOf("transfer", "test")) {
            val rows = predictions.getJSONArray(split)
            val timings = mutableListOf<Long>()
            for (i in 0 until rows.length()) {
                val row = rows.getJSONArray(i)
                val screen = AssistantScreenContext(AssistantPage.valueOf(row.getString(0)))
                val message = row.getString(1)
                if (message.any { it !in ' '..'~' }) continue
                val start = System.nanoTime()
                val z = requireNotNull(localRouteLogit(directory, screen, message)) { "$split $i" }
                timings.add((System.nanoTime() - start) / 1000)
                val probability = 1 / (1 + kotlin.math.exp(-z / 1.1050137103527577))
                assertEquals("$split $i", row.getDouble(4), probability, 0.0001)
                assertEquals(row.getBoolean(5), maxOf(probability, 1 - probability) >= 0.953414046019884)
            }
            timings.sort()
            android.util.Log.i("LocalRouterTest", "$split n=${timings.size} median=${timings[timings.size / 2]} " +
                "p95=${timings[timings.size * 95 / 100]} us")
        }
    }
}
