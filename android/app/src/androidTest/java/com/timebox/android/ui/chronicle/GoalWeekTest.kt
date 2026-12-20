package com.timebox.android.ui.chronicle

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.width
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.text.TextLayoutResult
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.dp
import com.timebox.android.data.GoalBlock
import com.timebox.android.data.GoalPeriod
import com.timebox.android.data.TimeGoal
import com.timebox.android.data.TimeGoalsWeek
import com.timebox.android.ui.theme.TimeboxTheme
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test

class GoalWeekTest {
    @get:Rule val compose = createComposeRule()

    @Test fun narrowWeekFitsOneRow() = checkWeek(1f)
    @Test fun enlargedWeekKeepsDurationsReadable() = checkWeek(2f)

    private fun checkWeek(scale: Float) {
        val start = LocalDate.of(2026, 12, 14)
        val end = start.plusDays(6)
        val minutes = listOf(0, 0, 0, 0, 0, 95, 839)
        val blocks = listOf(
            GoalBlock(1, "Reading", "Book club", Instant.parse("2026-12-19T09:00:00Z"),
                Instant.parse("2026-12-19T10:35:00Z"), 95 * 60.0),
            GoalBlock(2, "Reading", "Novel", Instant.parse("2026-12-20T00:00:00Z"),
                Instant.parse("2026-12-20T13:59:00Z"), 839 * 60.0),
        )
        val goal = TimeGoal(1, 2, "Reading", "week", 1, start, null, 240, null, end.plusDays(1),
            GoalPeriod(start, end, 240, minutes.sum() * 60.0, "met", blocks),
            minutes.mapIndexed { i, value -> start.plusDays(i.toLong()) to value * 60.0 }.toMap())
        val report = TimeGoalsWeek(end, start, start, ZoneId.of("UTC"), Instant.parse("2026-12-20T15:00:00Z"), listOf(goal))
        val selected = mutableStateOf<LocalDate?>(null)
        compose.setContent {
            CompositionLocalProvider(LocalDensity provides Density(LocalDensity.current.density, scale)) {
                TimeboxTheme {
                    // 320dp screen less the two 12dp page margins.
                    Box(Modifier.width(296.dp).testTag("card")) {
                        GoalWeek(goal, report, selected.value, true) { selected.value = it }
                    }
                }
            }
        }
        val card = compose.onNodeWithTag("card").fetchSemanticsNode().boundsInRoot
        val days = minutes.mapIndexed { i, value ->
            compose.onNodeWithContentDescription("${14 + i} Dec 2026, ${goalDuration(value)}")
        }
        val cells = days.map { it.assertIsDisplayed().fetchSemanticsNode().boundsInRoot }
        assertTrue(cells.maxOf { it.width } - cells.minOf { it.width } <= 1f)
        assertEquals(1, cells.map { it.top }.distinct().size)
        assertTrue(cells.first().left > card.left)
        assertEquals(cells.first().left - card.left, card.right - cells.last().right, 1f)
        cells.zipWithNext().forEach { (a, b) -> assertTrue(a.right < b.left) }
        days.last().assertIsSelected()
        compose.onNodeWithText("Novel").assertIsDisplayed()
        compose.onAllNodesWithText("13h 59m", useUnmergedTree = true).apply {
            assertCountEquals(2)
            for (i in 0..1) {
                val results = mutableListOf<TextLayoutResult>()
                get(i).performSemanticsAction(SemanticsActions.GetTextLayoutResult) { it(results) }
                val layout = results.single()
                assertFalse(layout.didOverflowHeight)
                assertEquals(1, layout.lineCount)
                assertTrue(layout.getLineRight(0) <= layout.size.width + 1f)
            }
        }
        days.first().performClick()
        compose.onNodeWithText("No time recorded on this day.").assertIsDisplayed()
        days[5].performClick()
        compose.onNodeWithText("Book club").assertIsDisplayed()
        compose.onNodeWithText("Novel").assertDoesNotExist()
        compose.onNodeWithText("All period blocks", substring = true).assertDoesNotExist()
        compose.onNodeWithContentDescription("Help: Goal progress").assertDoesNotExist()
        days.last().performClick()
        compose.onNodeWithText("Novel").assertIsDisplayed()
        compose.onNodeWithText("Book club").assertDoesNotExist()
        compose.runOnIdle { assertEquals(end, selected.value) }
    }
}
