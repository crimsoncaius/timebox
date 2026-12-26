package com.timebox.android.ui.day

import com.timebox.android.data.remote.ActivityPlanDto
import java.time.Instant
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class PlanToAdjustTest {
    private val now = Instant.parse("2026-10-04T12:00:00Z")
    private val study = plan(1, "Study", "10:00", "10:30")
    private fun plan(id: Int, name: String, start: String, end: String) = ActivityPlanDto(
        id, 1, name = name, startAt = "2026-10-04T$start:00Z", endAt = "2026-10-04T$end:00Z",
    )
    private fun adjusted(vararg plans: ActivityPlanDto, ended: Int? = 1) =
        planToAdjust(plans.toList(), 1, "Study", null, ended, now)?.id

    @Test fun endedPlanIsNotExtendedOverOneThatBeganSince() {
        assertNull(adjusted(study, plan(2, "Jog", "10:40", "11:20")))
        assertNull(adjusted(study, plan(2, "Jog", "10:40", "12:40")))
    }

    @Test fun endedPlanIsExtendedOverFreeTimeOnlyForTheKeptActivity() {
        val around = arrayOf(plan(2, "Before", "09:00", "10:00"), study, plan(3, "Next", "12:00", "12:30"))
        assertEquals(1, adjusted(*around))
        assertNull(adjusted(*around, ended = null))
    }

    @Test fun matchingPlanThatCoversNowIsAdjustedInstead() {
        assertEquals(2, adjusted(study, plan(2, "Study", "11:50", "12:10")))
    }
}
