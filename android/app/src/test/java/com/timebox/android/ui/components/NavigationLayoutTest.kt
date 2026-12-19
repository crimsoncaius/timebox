package com.timebox.android.ui.components

import com.timebox.android.ui.AppRoutes
import org.junit.Assert.*
import org.junit.Test

class NavigationLayoutTest {
    @Test fun defaultsAndExplicitEmptyAreDistinct() {
        assertEquals(listOf(AppRoutes.DayPattern, AppRoutes.BattlePlan, AppRoutes.Chronicle),
            NavigationLayout.decode(null).pinned)
        assertTrue(NavigationLayout.decode(emptyList()).pinned.isEmpty())
    }

    @Test fun legacyOverflowKeepsItsOrderAndSettingsStaysAccessible() {
        val routes = listOf(AppRoutes.Habits, AppRoutes.DayPattern, AppRoutes.Trends, AppRoutes.Types, AppRoutes.BattlePlan)
        val layout = NavigationLayout.decode(listOf("obsolete", AppRoutes.Settings) + routes + routes)
        assertEquals(routes.take(3), layout.pinned)
        assertEquals(routes.drop(3), layout.more.take(2))
        assertFalse(AppRoutes.Settings in layout.sections.flatten())
    }

    @Test fun reorderHideAndReplaceRoundTrip() {
        val layout = NavigationLayout.decode(null).move(AppRoutes.Habits, 0)
            .move(AppRoutes.DayPattern, 0, 2).move(AppRoutes.Trends, 2)
        assertEquals(listOf(AppRoutes.Habits, AppRoutes.BattlePlan, AppRoutes.DayPattern), layout.pinned)
        assertEquals(AppRoutes.Chronicle, layout.more.first())
        assertEquals(listOf(AppRoutes.Trends), layout.hidden)
        assertEquals(layout, NavigationLayout.decode(layout.encode()))
    }
}
