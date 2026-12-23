package com.timebox.android.quicktracking

import androidx.test.platform.app.InstrumentationRegistry
import com.timebox.android.ui.assistant.ByteBpe
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.*
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class PhoneQuickOwnerTest {
    @Test fun timeoutObservesOnlyWorkBeforeFallback() {
        val timing = OwnerTiming()
        assertNull(timing.milliseconds(150, includePartial = true))
        timing.start(120)
        assertNull(timing.milliseconds(150))
        assertEquals(30L, timing.milliseconds(150, includePartial = true))
        timing.finish(175)
        assertNull(timing.milliseconds(150))
        assertEquals(30L, timing.milliseconds(150, includePartial = true))
        assertEquals(55L, timing.milliseconds(200))
    }

    @Test fun bundledModelAndTokenizer() = runBlocking {
        val app = InstrumentationRegistry.getInstrumentation().targetContext
        requireNotNull(PhoneQuickOwner.warm(app).await())
        val tokenizer = app.assets.open("QuickOwner/tokenizer.json").bufferedReader().use {
            ByteBpe(JSONObject(it.readText()))
        }
        val ids = requireNotNull(tokenizer.encode("What's on my calendar at 10:15?"))
        assertEquals(64, ids.size)
        assertArrayEquals(longArrayOf(50281, 1276, 434, 327, 619, 16832, 387, 884, 27, 1010, 32, 50282, 50283),
            ids.copyOfRange(0, 13))
        assertNull(tokenizer.encode("go ".repeat(24)))
        assertNull(tokenizer.encode("[PAD]"))
        var setup: Long? = null
        for ((text, label) in listOf("Only for the next forty minutes" to "clarify", "Track a run now" to "continue")) {
            // Test model output independently of emulator speed. Exercise the deadline below.
            val result = PhoneQuickOwner.predict(app, text, budgetMs = 5_000)
            assertEquals(result.toString(), label, result["choice"]?.jsonPrimitive?.content)
            assertTrue(result.getValue("confidence").jsonPrimitive.double >= 0.99)
            assertTrue(result.getValue("model_was_warm").jsonPrimitive.boolean)
            val initMs = result.getValue("model_init_ms").jsonPrimitive.long
            assertTrue(initMs in 1..60000)
            if (setup != null) assertEquals(setup, initMs)
            setup = initMs
            val elapsed = result.getValue("elapsed_ms").jsonPrimitive.long
            assertTrue(result.getValue("inference_ms").jsonPrimitive.long in 0..elapsed)
        }
        val unsupported = PhoneQuickOwner.predict(app, "Café", budgetMs = 5_000)
        assertEquals("unsupported", unsupported.getValue("reason").jsonPrimitive.content)
        assertFalse(unsupported.containsKey("inference_ms"))
        val late = PhoneQuickOwner.predict(app, "Track a run now", budgetMs = 0)
        assertEquals("timeout", late.getValue("reason").jsonPrimitive.content)
        assertFalse(late.containsKey("choice"))
        assertTrue(late.getValue("model_was_warm").jsonPrimitive.boolean)
        assertFalse(late.containsKey("inference_ms"))
    }
}
