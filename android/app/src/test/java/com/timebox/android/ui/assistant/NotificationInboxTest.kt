package com.timebox.android.ui.assistant

import kotlinx.serialization.json.*
import kotlinx.coroutines.test.runTest
import org.junit.Assert.*
import org.junit.Test
import java.util.UUID

class NotificationInboxTest {
    @Test fun capturedCommandUsesTheOriginalReportingDay() {
        val capture = buildJsonObject {
            put("captured_at", "2026-12-25T19:04:20.494743Z")
            putJsonObject("anchor") { put("timezone", "Asia/Singapore") }
        }
        val label = capturedTime(capture)
        assertTrue(label, label.startsWith("26 ") && label.endsWith("03:04 · Asia/Singapore"))
    }

    private val key = UUID.randomUUID().toString()
    private val run = UUID.randomUUID().toString()
    private fun snapshot(revision: Int, section: String, unread: Boolean, version: Int = 2) = buildJsonObject {
        put("enabled", true)
        put("revision", revision)
        putJsonArray("items") {
            addJsonObject {
                put("id", key)
                put("run_id", run)
                put("version", version)
                put("unread", unread)
                put("section", section)
            }
        }
    }

    @Test fun backgroundAlertsRequirePermissionMatchingLoginAndFreshRevision() {
        val packet = buildJsonObject { put("binding", "alice"); put("revision", 4) }
        assertTrue(acceptAlert(packet, "alice", true, 4, false))
        assertFalse(acceptAlert(packet, "bob", true, 4, false))
        assertFalse(acceptAlert(packet, "alice", false, 4, false))
        assertFalse(acceptAlert(packet, "alice", true, 5, false))
        assertFalse(acceptAlert(packet, "alice", true, 4, true))
        val removal = JsonObject(packet + ("withdraw" to JsonPrimitive(true)))
        assertTrue(acceptAlert(removal, "alice", true, 4, true))
        assertFalse(acceptAlert(removal, null, true, 4, true))
    }

    @Test fun systemActionsRequireTheOriginalLoginAndLiveVersion() {
        val row = PlannerNotice(buildJsonObject {
            put("id", key); put("run_id", run); put("version", 2); put("unread", true)
            putJsonArray("actions") { add("undo") }
        })
        val tap = PushTap("alice", key, 2, "undo")
        assertTrue(tap.allowed("alice", row))
        assertFalse(tap.allowed("bob", row))
        assertFalse(tap.copy(version = 1).allowed("alice", row))
        assertFalse(tap.copy(action = "apply_group").allowed("alice", row))
        assertFalse(tap.allowed("alice", null))
    }

    @Test fun tappingACompletedPushRefreshesTheRunningRowBeforeOpening() = runTest {
        val inbox = NotificationInbox()
        inbox.receive(snapshot(1, "running", false, version = 1))
        var opened = false
        inbox.open = { opened = true }
        inbox.refresh = {
            assertFalse(opened)
            inbox.receive(snapshot(2, "recent", true))
        }
        val index = inbox.openPush(PushTap("alice", key, 2, "view")) { "alice" }
        assertTrue(opened)
        assertEquals(1, index)
        assertTrue(inbox.expanded[key] == true)
        assertNull(inbox.error)
    }

    @Test fun aChangedRowStillWarnsAndCannotPerformTheOldAction() = runTest {
        val inbox = NotificationInbox()
        inbox.receive(snapshot(2, "attention", true))
        inbox.refresh = { inbox.receive(snapshot(3, "attention", true, version = 3)) }
        inbox.openPush(PushTap("alice", key, 2, "retry")) { "alice" }
        assertNotNull(inbox.error)
        assertNull(inbox.requestedAction)
    }

    @Test fun switchedAccountOrSupersededTapCannotOpenAfterRefresh() = runTest {
        val inbox = NotificationInbox()
        inbox.refresh = { inbox.receive(snapshot(2, "recent", true)) }
        inbox.open = { fail("The original tap is no longer active") }
        val tap = PushTap("alice", key, 2, "view")
        assertNull(inbox.openPush(tap) { "bob" })
        assertNull(inbox.openPush(tap) { null })
        assertTrue(inbox.expanded.isEmpty())
    }

    @Test fun failedRefreshShowsOfflineWithoutTreatingCachedDataAsCurrent() = runTest {
        val inbox = NotificationInbox()
        inbox.receive(snapshot(1, "running", false, version = 1))
        inbox.refresh = { inbox.offline = true }
        var opened = false
        inbox.open = { opened = true }
        assertNull(inbox.openPush(PushTap("alice", key, 2, "view")) { "alice" })
        assertTrue(opened && inbox.offline)
        assertTrue(inbox.expanded.isEmpty())
        assertNull(inbox.error)
    }

    @Test fun readIsIndependentOfResolutionAndLateCallbacksCannotRewind() {
        val inbox = NotificationInbox()
        inbox.receive(snapshot(1, "running", false))
        assertTrue(inbox.unread.isEmpty())
        inbox.receive(snapshot(2, "attention", true))
        inbox.drafts[run] = "My answer"
        assertEquals(key, inbox.unread.single().id)
        inbox.receive(snapshot(3, "attention", false))
        inbox.receive(snapshot(2, "attention", true))
        assertTrue(inbox.attention && inbox.unread.isEmpty())
        assertEquals("My answer", inbox.drafts[run])
        assertEquals(buildJsonObject { put("id", key); put("version", 2) }, inbox.items.single().ref)
        inbox.receive(snapshot(4, "recent", true))
        assertTrue(inbox.unread.single().complete && !inbox.attention)
        assertTrue(NotificationInbox().items.isEmpty())
    }
}
