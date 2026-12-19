package com.timebox.android.ui.components

import com.timebox.android.ui.AppRoutes

internal data class NavigationLayout(val pinned: List<String>, val more: List<String>, val hidden: List<String>) {
    val sections get() = listOf(pinned, more, hidden)

    fun move(route: String, section: Int, index: Int = 0): NavigationLayout {
        val lists = sections.map { (it - route).toMutableList() }
        val target = lists[section]
        target.add(index.coerceIn(0, target.size), route)
        if (lists[0].size > 3) lists[1].add(0, lists[0].removeAt(3))
        return NavigationLayout(lists[0], lists[1], lists[2])
    }

    // Section boundaries in the existing ordered, device-local shortcut preference.
    fun encode() = pinned + MORE + more + HIDDEN + hidden

    companion object {
        private const val MORE = ":more"
        private const val HIDDEN = ":hidden"

        fun decode(saved: List<String>?): NavigationLayout {
            val available = navigationDestinations.map { it.route } - AppRoutes.Settings
            val order = saved ?: listOf(AppRoutes.DayPattern, AppRoutes.BattlePlan, AppRoutes.Chronicle)
            val pinned = order.takeWhile { it != MORE }.filter { it in available }.distinct().take(3)
            val hidden = order.dropWhile { it != HIDDEN }.filter { it in available && it !in pinned }.distinct()
            val remaining = available - pinned.toSet() - hidden.toSet()
            return NavigationLayout(pinned, (order + remaining).filter { it in remaining }.distinct(), hidden)
        }
    }
}
