package com.timebox.android.ui.components

import com.timebox.android.ui.AppRoutes
import org.junit.Assert.*
import org.junit.Test

class NavigationLayoutTest {
    @Test fun defaultsFillEmptyLayouts() {
        assertEquals(listOf(AppRoutes.DayPattern, AppRoutes.BattlePlan, AppRoutes.Chronicle),
            NavigationLayout.decode(null).pinned)
        assertEquals(NavigationLayout.decode(null), NavigationLayout.decode(emptyList()))
    }

    @Test fun workoutsAppearOnlyWhenEnabledAndKeepDefaultPins() {
        val disabled = NavigationLayout.decode(null)
        val enabled = NavigationLayout.decode(null, workoutsEnabled = true)
        assertEquals(disabled.pinned, enabled.pinned)
        assertFalse(AppRoutes.Workouts in disabled.sections.flatten())
        assertTrue(AppRoutes.Workouts in enabled.more)
        val pinned = enabled.move(AppRoutes.Workouts, 0).encode()
        assertTrue(AppRoutes.Workouts in NavigationLayout.decode(pinned, workoutsEnabled = true).pinned)
        assertFalse(AppRoutes.Workouts in NavigationLayout.decode(pinned).sections.flatten())
        val hidden = enabled.move(AppRoutes.Workouts, 2).encode()
        assertTrue(AppRoutes.Workouts in NavigationLayout.decode(hidden, workoutsEnabled = true).hidden)
    }

    @Test fun appActivityIsDiscoverableAndPreservesExistingShortcuts() {
        val layout = NavigationLayout.decode(null)
        assertEquals(listOf(AppRoutes.Trends, AppRoutes.AppActivity), layout.more.take(2))
        val old = layout.move(AppRoutes.Habits, 0).encode() - AppRoutes.AppActivity
        val upgraded = NavigationLayout.decode(old)
        assertEquals(old, upgraded.encode() - AppRoutes.AppActivity)
        assertTrue(AppRoutes.AppActivity in upgraded.more)
        val pinned = upgraded.move(AppRoutes.AppActivity, 0)
        assertEquals(AppRoutes.AppActivity, NavigationLayout.decode(pinned.encode()).pinned.first())
        val hidden = pinned.move(AppRoutes.AppActivity, 2)
        assertEquals(listOf(AppRoutes.AppActivity), NavigationLayout.decode(hidden.encode()).hidden)
    }

    @Test fun enablingWorkoutsKeepsTheAppActivityPin() {
        val pinned = NavigationLayout.decode(null).move(AppRoutes.AppActivity, 0)
        val enabled = NavigationLayout.decode(pinned.encode(), workoutsEnabled = true)
        assertEquals(pinned.pinned, enabled.pinned)
        assertTrue(AppRoutes.Workouts in enabled.more)
        assertEquals(pinned, NavigationLayout.decode(enabled.encode()))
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

    @Test fun previewOpensGapAndRestoresOriginalOrderWhenDraggedBack() {
        val layout = NavigationLayout(listOf("a", "b", "c"), listOf("d", "e"), emptyList())
        val heights = layout.sections.flatten().associateWith { 50 } + (0..2).associate { "header$it" to 40 }
        val drag = ShortcutDrag(layout, "d", heights, 56)
        val pinned = drag.at(-140f)
        assertEquals(listOf("a", "d", "b"), pinned.layout.pinned)
        assertEquals(listOf("c", "e"), pinned.layout.more)
        assertEquals(drag.start.top["d"], pinned.top["c"])
        assertEquals(layout, drag.at(0f).layout)
        assertEquals(listOf("e", "d"), drag.at(50f).layout.more)
        assertEquals(listOf("d"), drag.at(90f).layout.hidden)
    }

    @Test fun previewAccountsForTallRowsAndAppendSlots() {
        val layout = NavigationLayout(listOf("a", "b", "c"), listOf("d", "e"), emptyList())
        val heights = mapOf("a" to 50, "b" to 90, "c" to 50, "d" to 50, "e" to 50) + (0..2).associate { "header$it" to 40 }
        val drag = ShortcutDrag(layout, "a", heights, 56)
        assertEquals(layout, drag.at(44f).layout)
        assertEquals(listOf("b", "a", "c"), drag.at(46f).layout.pinned)
        assertEquals(listOf("e", "a"), drag.at(280f).layout.more)
    }

    @Test fun droppingAPinOnTheFirstMoreRowKeepsItFirst() {
        val layout = NavigationLayout(listOf("a", "b", "c"), listOf("d", "e", "f"), emptyList())
        val heights = layout.sections.flatten().associateWith { 50 } + (0..2).associate { "header$it" to 40 }
        val drag = ShortcutDrag(layout, "c", heights, 56)
        val start = drag.start.top.getValue("c")
        for ((target, more) in listOf("d" to listOf("c", "e", "f"), "e" to listOf("e", "c", "f"))) {
            val dropped = drag.at((drag.start.top.getValue(target) - start).toFloat()).layout
            assertEquals(listOf("a", "b", "d"), dropped.pinned)
            assertEquals(more, dropped.more)
        }
    }

    private fun onlyPinsVisible(index: Int): NavigationLayout {
        val layout = NavigationLayout.decode(null, workoutsEnabled = true).move(AppRoutes.Workouts, 0, index)
        return layout.more.reversed().fold(layout) { result, route -> result.move(route, 2) }
    }

    @Test fun savingWhileWorkoutsIsOffReturnsItsSubstituteToHidden() {
        for (index in 0..2) {
            val saved = onlyPinsVisible(index)
            val disabled = NavigationLayout.decode(saved.encode())
            assertEquals(saved.hidden.first(), disabled.pinned.last())
            assertEquals(saved, disabled.retainDisabledWorkout(saved.encode()))
            val restored = disabled.move(AppRoutes.Habits, 1).retainDisabledWorkout(saved.encode())
            assertEquals(saved.pinned, restored.pinned)
            assertEquals(listOf(AppRoutes.Habits), restored.more)
            assertEquals(saved.hidden - AppRoutes.Habits, restored.hidden)
        }
    }

    @Test fun movingTheWorkoutSubstituteKeepsTheChosenPlacement() {
        val saved = onlyPinsVisible(0)
        val disabled = NavigationLayout.decode(saved.encode())
        val substitute = saved.hidden.first()
        assertEquals(listOf(AppRoutes.Workouts, substitute, saved.pinned[1]),
            disabled.move(substitute, 0).retainDisabledWorkout(saved.encode()).pinned)
        val shown = disabled.move(AppRoutes.Habits, 1).move(substitute, 1)
        assertTrue(substitute in shown.retainDisabledWorkout(saved.encode()).more)
        // Restoring defaults deliberately shows every destination.
        assertEquals(NavigationLayout.decode(null).pinned.last(), substitute)
        assertTrue(NavigationLayout.decode(null).retainDisabledWorkout(saved.encode()).hidden.isEmpty())
    }

    @Test fun movingAPinPromotesFirstMoreAndKeepsTheDropPosition() {
        val layout = NavigationLayout.decode(null)
        val route = layout.pinned.first()
        val moved = layout.move(route, 1, 1)
        assertEquals(layout.pinned.drop(1) + layout.more.first(), moved.pinned)
        assertEquals(route, moved.more[1])
        assertEquals(moved, NavigationLayout.decode(moved.encode()))
        assertEquals(moved.pinned, layout.move(route, 2).pinned)
    }

    @Test fun legacyLayoutsFillFromMoreBeforeHiddenAndKeepThreeVisible() {
        val initial = NavigationLayout.decode(null)
        val old = NavigationLayout(initial.pinned.take(1), initial.more.take(1), initial.pinned.drop(1) + initial.more.drop(1))
        val filled = NavigationLayout.decode(old.encode())
        assertEquals(old.pinned + old.more + old.hidden.first(), filled.pinned)
        assertEquals(old.hidden.drop(1), filled.hidden)
        assertEquals(filled, filled.move(filled.pinned.first(), 2))
        assertEquals(filled, filled.move(filled.pinned.first(), 1))
    }
}
