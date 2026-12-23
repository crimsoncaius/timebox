package com.timebox.android.quicktracking

import androidx.test.platform.app.InstrumentationRegistry
import com.timebox.android.ui.assistant.ByteBpe
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.*
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class PhoneQuickOwnerTest {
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
        for ((text, label) in listOf("Only for the next forty minutes" to "clarify", "Track a run now" to "continue")) {
            // Test model output independently of emulator speed. Exercise the deadline below.
            val result = PhoneQuickOwner.predict(app, text, budgetMs = 5_000)
            assertEquals(result.toString(), label, result["choice"]?.jsonPrimitive?.content)
            assertTrue(result.getValue("confidence").jsonPrimitive.double >= 0.99)
        }
        assertEquals("unsupported", PhoneQuickOwner.predict(app, "Café", budgetMs = 5_000).getValue("reason").jsonPrimitive.content)
        val late = PhoneQuickOwner.predict(app, "Track a run now", budgetMs = 0)
        assertEquals("timeout", late.getValue("reason").jsonPrimitive.content)
        assertFalse(late.containsKey("choice"))
    }
}
