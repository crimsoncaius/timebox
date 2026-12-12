package com.timebox.android.ui.assistant

import java.time.Instant
import org.junit.Assert.*
import org.junit.Test

class AssistantDockCaptionsTest {
    private val request = AssistantExchange("When am I free?", voice = true)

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
