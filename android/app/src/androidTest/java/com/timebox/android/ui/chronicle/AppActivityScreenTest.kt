package com.timebox.android.ui.chronicle

import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsOff
import androidx.compose.ui.test.assertIsOn
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTextInput
import com.timebox.android.ui.day.UntrackedGap
import com.timebox.android.ui.theme.TimeboxTheme
import java.time.LocalDate
import java.time.ZoneOffset
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test

class AppActivityScreenTest {
    @get:Rule val compose = createComposeRule()

    private val date = LocalDate.of(2026, 12, 23)
    private val start = date.atTime(14, 35).toInstant(ZoneOffset.UTC).toEpochMilli()
    private val session = AppSession("maps", start, start + 600_000)
    private val timebox = AppSession("com.timebox.android", start - 60_000, start)
    private val settings = AppSession("com.android.settings", session.endMillis, session.endMillis + 60_000)
    private val report = UsageReport(
        date, ZoneOffset.UTC, mapOf(date to usageForDay(date, ZoneOffset.UTC, listOf(timebox, session, settings), true)),
        mapOf("maps" to AppIdentity("Maps", null)),
    )

    @Test fun excludedAppsRetainSelectionsAcrossSearchUntilSaved() {
        var result: Set<String>? = null
        val choices = listOf(AppChoice("clock", "Clock"), AppChoice("maps", "Maps"))
        compose.setContent {
            TimeboxTheme {
                ExcludedAppsPicker(choices, setOf("clock"), false, false, { error("Unexpected cancellation") }) {
                    result = it
                }
            }
        }
        compose.onNodeWithText("Clock").assertIsOn()
        compose.onNode(hasSetTextAction()).performTextInput("MAP")
        compose.onNodeWithText("Clock").assertDoesNotExist()
        compose.onNodeWithText("Maps").assertIsOff().performClick()
        compose.runOnIdle { assertNull(result) }
        compose.onNodeWithText("Save").performClick()
        compose.runOnIdle { assertEquals(setOf("clock", "maps"), result) }
    }

    @Test fun clearingExcludedAppsCanBeCancelledOrSaved() {
        var cancelled = false
        var result: Set<String>? = null
        val showing = mutableStateOf(true)
        compose.setContent {
            TimeboxTheme {
                if (showing.value) ExcludedAppsPicker(listOf(AppChoice("maps", "Maps")), setOf("maps"), false, false,
                    onCancel = { cancelled = true; showing.value = false }, onSave = { result = it })
            }
        }
        compose.onNodeWithText("Clear all").performClick()
        compose.onNodeWithText("Maps").assertIsOff()
        compose.onNodeWithText("Cancel").performClick()
        compose.runOnIdle { assertTrue(cancelled); assertNull(result); showing.value = true }
        compose.onNodeWithText("Maps").assertIsOn().performClick()
        compose.onNodeWithText("Save").performClick()
        compose.runOnIdle { assertEquals(emptySet<String>(), result) }
    }

    @Test fun browsingAppRankingsDoesNotOpenThePlanner() {
        val tab = mutableStateOf(UsageTab.Overview)
        var app: String? = null
        compose.setContent {
            TimeboxTheme {
                UsageContent(report, tab.value, emptyMap(), { app = it },
                    { _, _ -> error("Unexpected Day link") }, { tab.value = UsageTab.Apps }, {})
            }
        }
        compose.onNodeWithText("APP USAGE").assertIsDisplayed()
        compose.onNodeWithText("Most used").assertIsDisplayed()
        compose.onNodeWithText("All apps").performClick()
        compose.onNodeWithText("Sessions").performClick()
        compose.onNodeWithText("1 session").assertIsDisplayed()
        compose.onNodeWithText("Maps").performClick()
        compose.runOnIdle { assertEquals("maps", app) }
    }

    @Test fun savedSummaryShowsOtherAppsWithoutUnreliableHourlyBreakdown() {
        val saved = report.copy(week = mapOf(date to UsageTotals(emptyList(), mapOf("maps" to session.durationMillis))))
        compose.setContent {
            TimeboxTheme {
                UsageContent(saved, UsageTab.Overview, emptyMap(), {}, { _, _ -> }, {}, {})
            }
        }
        compose.onNodeWithText("This saved summary only has daily totals for other apps.").assertIsDisplayed()
        compose.onNodeWithText("Maps").assertIsDisplayed()
    }

    @Test fun sessionPreviewAndGapReviewAreDistinctDayActions() {
        val visits = mutableListOf<Pair<Int, Boolean>>()
        compose.setContent {
            TimeboxTheme {
                UsageContent(report, UsageTab.Timeline, mapOf(session to listOf(UntrackedGap(870, 900))),
                    {}, { minute, review -> visits.add(minute to review) }, {}, {})
            }
        }
        compose.onNodeWithText("Maps").performClick()
        compose.onNodeWithText("14:35:00–14:45:00").assertIsDisplayed()
        compose.runOnIdle { assertTrue(visits.isEmpty()) }
        compose.onNodeWithText("Show in Day").performClick()
        compose.onNodeWithText("Review").performClick()
        compose.runOnIdle { assertEquals(listOf(875 to false, 875 to true), visits) }
    }
}
