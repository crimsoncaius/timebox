package com.timebox.android.ui.components

import com.timebox.android.data.Lane
import com.timebox.android.ui.theme.DarkTimeboxColors
import com.timebox.android.ui.theme.LightTimeboxColors
import org.junit.Assert.assertEquals
import org.junit.Test

/** A confirmation's primary is colored by what it changes (DESIGN.md, Color and meaning). */
class DialogToneTest {
    @Test fun discardingUnsavedInputIsGraphiteNotRed() {
        for (colors in listOf(LightTimeboxColors, DarkTimeboxColors)) {
            assertEquals(colors.neutralStrong to colors.onNeutralStrong, primaryColors(colors, true, DialogTone.Neutral, null))
        }
    }

    @Test fun onlyDestructiveUsesError() {
        for (colors in listOf(LightTimeboxColors, DarkTimeboxColors)) {
            assertEquals(colors.error to colors.onError, primaryColors(colors, true, DialogTone.Destructive, null))
            assertEquals(colors.error to colors.onError, primaryColors(colors, true, DialogTone.Destructive, Lane.Actual))
            DialogTone.entries.filter { it != DialogTone.Destructive }.forEach { tone ->
                Lane.entries.map { it as Lane? }.plus(null).forEach { lane ->
                    val (fill, _) = primaryColors(colors, true, tone, lane)
                    assert(fill != colors.error) { "$tone/$lane must not be red" }
                }
            }
        }
    }

    @Test fun signalsAndRealTimeKeepTheirMeaning() {
        val colors = LightTimeboxColors
        assertEquals(colors.warn to colors.onWarn, primaryColors(colors, true, DialogTone.Warn, null))
        assertEquals(colors.done to colors.onDone, primaryColors(colors, true, DialogTone.Done, null))
    }

    @Test fun accentFollowsTheDayLaneWhenThereIsOne() {
        val colors = DarkTimeboxColors
        assertEquals(colors.accent to colors.onAccent, primaryColors(colors, true, DialogTone.Accent, null))
        assertEquals(colors.planned to colors.onPlanned, primaryColors(colors, true, DialogTone.Accent, Lane.Planned))
        assertEquals(colors.actual to colors.onActual, primaryColors(colors, true, DialogTone.Accent, Lane.Actual))
    }

    @Test fun disabledOverridesEveryTone() {
        val colors = LightTimeboxColors
        DialogTone.entries.forEach { tone ->
            assertEquals(colors.disabledContainer to colors.disabledContent, primaryColors(colors, false, tone, null))
        }
    }
}
