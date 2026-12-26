package com.timebox.android.ui.components

import com.timebox.android.ui.AppRoutes

internal data class NavigationLayout(val pinned: List<String>, val more: List<String>, val hidden: List<String>) {
    val sections get() = listOf(pinned, more, hidden)

    fun move(route: String, section: Int, index: Int = 0): NavigationLayout {
        val lists = sections.map { (it - route).toMutableList() }
        if (section != 0 && route in pinned) {
            if (more.isEmpty()) return this
            lists[0].add(lists[1].removeAt(0))
        }
        val target = lists[section]
        target.add(index.coerceIn(0, target.size), route)
        if (lists[0].size > 3) lists[1].add(0, lists[0].removeAt(3))
        return NavigationLayout(lists[0], lists[1], lists[2])
    }

    fun retainDisabledWorkout(saved: List<String>?): NavigationLayout {
        if (AppRoutes.Workouts !in saved.orEmpty()) return this
        val previous = decode(saved, workoutsEnabled = true)
        val section = previous.sections.indexOfFirst { AppRoutes.Workouts in it }
        val restored = move(AppRoutes.Workouts, section, previous.sections[section].indexOf(AppRoutes.Workouts))
        // With More empty, a hidden destination stands in for the disabled Workouts pin.
        // Hide it again unless the user moved it or restored defaults.
        val substitute = decode(saved).pinned.last()
        return if (section == 0 && substitute in previous.hidden && pinned.last() == substitute && this != decode(null)) {
            restored.move(substitute, 2)
        } else restored
    }

    // Section boundaries in the existing ordered, device-local shortcut preference.
    fun encode() = pinned + MORE + more + HIDDEN + hidden

    companion object {
        private const val MORE = ":more"
        private const val HIDDEN = ":hidden"

        fun decode(saved: List<String>?, workoutsEnabled: Boolean = false): NavigationLayout {
            val available = navigationDestinations.map { it.route }.filter {
                it != AppRoutes.Settings && (workoutsEnabled || it != AppRoutes.Workouts)
            }
            val order = saved ?: listOf(AppRoutes.DayPattern, AppRoutes.BattlePlan, AppRoutes.Chronicle)
            val pinned = order.takeWhile { it != MORE }.filter { it in available }.distinct().take(3)
            val hidden = order.dropWhile { it != HIDDEN }.filter { it in available && it !in pinned }.distinct()
            val remaining = available - pinned.toSet() - hidden.toSet()
            val overflow = (order + remaining).filter { it in remaining }.distinct().toMutableList()
            if (workoutsEnabled && AppRoutes.Workouts !in order && AppRoutes.Habits in overflow) {
                overflow.remove(AppRoutes.Workouts)
                overflow.add(overflow.indexOf(AppRoutes.Habits) + 1, AppRoutes.Workouts)
            }
            val visible = pinned + overflow
            // Older layouts could have fewer than three visible destinations.
            val filled = (visible + hidden).take(3)
            return NavigationLayout(filled, visible.drop(3), hidden - filled.toSet())
        }
    }
}

// Keep the gesture attached to its original row. Measure each possible drop once so moving
// neighbors never change the hit targets, including when a full Pinned section spills into More.
internal class ShortcutPositions(val layout: NavigationLayout, heights: Map<String, Int>, emptyHeight: Int) {
    val top = buildMap {
        var y = 0
        layout.sections.forEachIndexed { section, routes ->
            put("header$section", y)
            y += heights.getValue("header$section")
            if (routes.isEmpty()) y += emptyHeight
            for (route in routes) {
                put(route, y)
                y += heights.getValue(route)
            }
            put("end$section", y)
        }
    }
}

internal class ShortcutDrag(layout: NavigationLayout, val route: String, heights: Map<String, Int>, emptyHeight: Int) {
    val start = ShortcutPositions(layout, heights, emptyHeight)
    private val slots = layout.sections.flatMapIndexed { section, routes ->
        if (section != 0 && route in layout.pinned && layout.more.isEmpty()) return@flatMapIndexed emptyList()
        val last = when (section) {
            0 -> 2
            1 -> (routes - route).size - if (route in layout.pinned) 1 else 0
            else -> (routes - route).size
        }
        (0..last).map { index -> ShortcutPositions(layout.move(route, section, index), heights, emptyHeight) }
    }

    fun at(offset: Float): ShortcutPositions {
        val y = start.top.getValue(route) + offset
        return slots.minBy { kotlin.math.abs(it.top.getValue(route) - y) }
    }
}
