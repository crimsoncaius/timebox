package com.timebox.android.ui.day

import androidx.compose.ui.geometry.Rect
import com.timebox.android.data.Lane
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import org.junit.Assert.*
import org.junit.Test
import java.time.LocalDate

class AssistantArrivalTest {
    private val viewport = Rect(0f, 100f, 600f, 900f)

    @Test fun visibilityUsesTheUnobscuredPartOfTheTimeline() {
        val above = Rect(10f, 50f, 200f, 100f)
        val below = Rect(10f, 900f, 200f, 1000f)
        assertEquals(ArrivalPlace.Above, arrivalPlace(false, above, viewport))
        assertEquals(ArrivalPlace.Below, arrivalPlace(false, below, viewport))
        assertEquals(ArrivalPlace.Visible, arrivalPlace(false, above.copy(bottom = 101f), viewport))
        assertEquals(ArrivalPlace.Visible, arrivalPlace(false, below.copy(top = 899f), viewport))
        assertEquals(ArrivalPlace.Date, arrivalPlace(true, above, viewport))
    }

    @Test fun partiallyObscuredDraftNeedsEnoughSpaceForADrag() {
        assertEquals(ArrivalPlace.Above, draftPlace(false, Rect(10f, 40f, 200f, 118f), viewport, 40f))
        assertEquals(ArrivalPlace.Below, draftPlace(false, Rect(10f, 888f, 200f, 970f), viewport, 40f))
        assertEquals(ArrivalPlace.Visible, draftPlace(false, Rect(10f, 880f, 200f, 900f), viewport, 40f))
        assertEquals(ArrivalPlace.Visible, draftPlace(false, Rect(10f, 850f, 200f, 970f), viewport, 40f))
    }

    @Test fun fadeIsIncludedInTheHoldTimeAndReducedMotionSkipsIt() {
        assertEquals(2000L, ArrivalPlace.Visible.duration)
        assertEquals(4000L, ArrivalPlace.Above.duration)
        assertEquals(4000L, ArrivalPlace.Below.duration)
        assertEquals(5000L, ArrivalPlace.Date.duration)
        for (duration in listOf(2000L, 4000L, 5000L, 6000L)) {
            assertEquals(0f, arrivalAlpha(-1, duration, false))
            assertEquals(1f, arrivalAlpha(duration - 500, duration, false))
            assertEquals(.5f, arrivalAlpha(duration - 250, duration, false))
            assertEquals(1f, arrivalAlpha(duration - 1, duration, true))
            assertEquals(0f, arrivalAlpha(duration, duration, false))
        }
    }

    @Test fun targetsAreBoundToSavedReceipts() {
        val receipt = """{"status":"recorded","block_targets":[{"id":9,"lane":"actual","name":"Walk",
            "date":"2026-12-19","start_minute":480,"end_minute":510},{"lane":"unknown"}]}"""
        fun parse(value: String) = Json.parseToJsonElement(value).jsonObject.arrivalTargets()
        assertEquals(ArrivalTarget(9, Lane.Actual, LocalDate.of(2026, 12, 19), 480, 510, "Walk"), parse(receipt).single())
        assertTrue(parse(receipt.replace("recorded", "undone")).isEmpty())
        assertTrue(parse("""{"status":"recorded"}""").isEmpty())
    }
}
