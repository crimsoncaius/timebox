package com.timebox.android.ui.assistant

import java.time.Instant
import kotlinx.serialization.json.*
import org.junit.Assert.*
import org.junit.Test

class AssistantDockCaptionsTest {
    private val request = AssistantExchange("When am I free?", voice = true)

    @Test fun retryRequiresAStandaloneInterruptionWithNoPossibleSave() {
        val failed = request.copy(status = "Interrupted", standalone = true, reviewLater = true)
        assertFalse(failed.canRetryResponse)
        assertTrue(failed.copy(reviewLater = false).canRetryResponse)
        for (status in listOf("pending", "recorded", "not_recorded", "undone")) {
            val checked = failed.copy(trackingResult = buildJsonObject { put("status", status) })
            assertEquals(status == "not_recorded", checked.canRetryResponse)
            assertFalse(checked.copy(standalone = false).canRetryResponse)
            assertFalse(checked.copy(status = "Complete").canRetryResponse)
        }
    }

    @Test fun summaryOnlyClaimsVerifiedWork() {
        val step = AssistantStep("a", "Checked tasks", true, "read_tasks")
        assertEquals("Checked tasks", listOf(step).summary())
        assertEquals("This step only read your data. It made no changes.", step.explanation)
        assertNull(step.copy(ok = false).explanation)
        assertEquals("1 step", listOf(step.copy(ok = false)).summary())
        assertEquals("2 steps", listOf(step, step.copy(ok = null)).summary())
    }

    @Test fun inlineAnswersPreserveChoicesAndOnlySuggestDefaultsForDurations() {
        val duration = AssistantQuestion("duration", emptyList(), null)
        assertEquals(listOf("15 min", "30 min", "1 hour"), duration.inlineOptions)
        val choices = listOf("45 minutes", "90 minutes")
        assertEquals(choices, duration.copy(options = choices).inlineOptions)
        assertTrue(duration.copy(kind = "text").inlineOptions.isEmpty())
        assertEquals(choices, AssistantQuestion("single", choices, choices.last()).inlineOptions)
    }

    @Test fun onlyFinishedFollowUpsStayAboveTheShortcuts() {
        val plain = request.copy(answer = "What time should I schedule it?", status = "Complete")
        assertTrue(plain.awaitingAnswer)
        assertTrue(plain.copy(answer = "Choose a time", askUser = AssistantQuestion("time", emptyList(), null)).awaitingAnswer)
        assertFalse(plain.copy(status = "").awaitingAnswer)
        assertFalse(plain.copy(status = "Interrupted").awaitingAnswer)
        assertFalse(plain.copy(answer = "Scheduled.").awaitingAnswer)
        assertFalse(plain.copy(internalConversationId = "other").awaitingAnswer)
    }

    @Test fun transcriptStaysWhileAnswerStreamsAndCompletes() {
        val waiting = request.dockCaption()
        assertEquals(request.question, waiting.transcript)
        assertTrue(waiting.streaming)
        assertEquals("Assistant is working…", waiting.reply)
        val response = request.copy(answer = "\n **4–5 PM** is free.\nMore details.")
        val streaming = response.dockCaption()
        assertEquals("4–5 PM is free.", streaming.reply)
        assertEquals(waiting.transcript, streaming.transcript)
        assertEquals(streaming.copy(streaming = false), response.copy(status = "Complete").dockCaption())
        assertEquals("Open", streaming.action)
    }

    @Test fun onlyCompletedProposalsOfferReview() {
        val proposal = TrackingProposal("id", true, emptyList(), null, null, Instant.EPOCH, Instant.EPOCH.plusSeconds(60))
        val change = request.copy(question = "Stop tracking", proposal = proposal)
        assertEquals("Open", change.dockCaption().action)
        val completed = change.copy(status = "Complete").dockCaption()
        assertFalse(change.copy(answer = "Confirm?", status = "Complete").awaitingAnswer)
        assertEquals("Review", completed.action)
        assertEquals("Review the proposed changes.", completed.reply)
        assertEquals("Response ready.", request.copy(status = "Complete").dockCaption().reply)
    }

    @Test fun unfinishedAnswersNeverLookLikeSuccessfulResults() {
        val partial = request.copy(answer = "You are free")
        val interrupted = partial.copy(status = "Interrupted", error = "Connection lost").dockCaption()
        assertEquals("Connection lost", interrupted.reply)
        assertTrue(interrupted.error)
        assertFalse(interrupted.streaming)
        assertEquals("Assistant stopped.", partial.copy(status = "Stopped").dockCaption().reply)
    }
}
