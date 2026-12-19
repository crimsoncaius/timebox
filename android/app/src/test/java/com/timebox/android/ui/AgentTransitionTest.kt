package com.timebox.android.ui

import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class AgentTransitionTest {
    @Test fun automaticNavigationOnlyMatchesTheOriginalForwardEntries() {
        val transition = requireNotNull(agentTransitionFor(true, "day-1", "day-2"))
        assertTrue(transition.matches("day-1", "day-2"))
        assertFalse(transition.matches("day-2", "day-1"))
        assertFalse(transition.matches("day-1", "day-3"))
        assertFalse(transition.matches("settings", "day-2"))
    }

    @Test fun manualOpenAndUnchangedEntriesUseNormalMotion() {
        assertNull(agentTransitionFor(false, "day", "habits"))
        assertNull(agentTransitionFor(true, "day", "day"))
    }
}
