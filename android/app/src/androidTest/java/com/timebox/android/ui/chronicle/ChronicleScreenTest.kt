package com.timebox.android.ui.chronicle

import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsSelected
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.test.swipe
import androidx.compose.ui.test.swipeLeft
import androidx.compose.ui.test.swipeRight
import androidx.compose.ui.unit.dp
import com.timebox.android.ui.theme.TimeboxTheme
import com.timebox.android.data.ActualBlock
import com.timebox.android.data.ArchivedDay
import com.timebox.android.data.LinkedTask
import com.timebox.android.data.TaskStatus
import com.timebox.android.data.TimeboxRepository
import com.timebox.android.data.remote.ChronicleMonthDto
import com.timebox.android.data.remote.TimeboxApi
import com.timebox.android.data.remote.TrendNodeDto
import com.timebox.android.data.remote.TrendsDto
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import java.lang.reflect.Proxy
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import java.time.LocalDate
import java.time.Instant

class ChronicleScreenTest {
    @get:Rule val compose = createComposeRule()

    @Test
    fun committedLeftSwipePreviewsAndAdvancesExactlyOneMonth() {
        val shifts = mutableListOf<Long>()
        compose.mainClock.autoAdvance = false
        showChronicle(
            onPrevMonth = { shifts += -1L },
            onNextMonth = { shifts += 1L },
        )

        compose.onNodeWithContentDescription("Chronicle month content")
            .performTouchInput { swipeLeft() }

        compose.onNodeWithContentDescription("Chronicle September 2026")
            .assertIsDisplayed()
        compose.runOnIdle { assertTrue(shifts.isEmpty()) }

        compose.mainClock.advanceTimeBy(1_000)
        compose.runOnIdle { assertEquals(listOf(1L), shifts) }
    }

    @Test
    fun committedRightSwipePreviewsAndReturnsExactlyOneMonth() {
        val shifts = mutableListOf<Long>()
        compose.mainClock.autoAdvance = false
        showChronicle(
            onPrevMonth = { shifts += -1L },
            onNextMonth = { shifts += 1L },
        )

        compose.onNodeWithContentDescription("Chronicle month content")
            .performTouchInput { swipeRight() }

        compose.onNodeWithContentDescription("Chronicle July 2026")
            .assertIsDisplayed()
        compose.runOnIdle { assertTrue(shifts.isEmpty()) }

        compose.mainClock.advanceTimeBy(1_000)
        compose.runOnIdle { assertEquals(listOf(-1L), shifts) }
    }

    @Test
    fun belowThresholdDragSnapsBackWithoutChangingMonth() {
        val shifts = mutableListOf<Long>()
        val dragDistance = with(compose.density) { 40.dp.toPx() }
        compose.mainClock.autoAdvance = false
        showChronicle(
            onPrevMonth = { shifts += -1L },
            onNextMonth = { shifts += 1L },
        )

        compose.onNodeWithContentDescription("Chronicle month content")
            .performTouchInput {
                swipe(
                    start = center,
                    end = center + Offset(-dragDistance, 0f),
                    durationMillis = 200,
                )
            }

        compose.mainClock.advanceTimeBy(1_000)
        compose.runOnIdle { assertTrue(shifts.isEmpty()) }
        compose.onNodeWithContentDescription("Chronicle August 2026")
            .assertIsDisplayed()
    }

    @Test
    fun currentMonthDoesNotSwipeIntoFuture() {
        val shifts = mutableListOf<Long>()
        showChronicle(onPrevMonth = {}, onNextMonth = { shifts += 1L }, today = LocalDate.of(2026, 8, 25))

        compose.onNodeWithContentDescription("Chronicle month content")
            .performTouchInput { swipeLeft() }

        compose.runOnIdle { assertTrue(shifts.isEmpty()) }
        compose.onNodeWithContentDescription("Chronicle August 2026").assertIsDisplayed()
    }

    @Test
    fun standaloneRecordingShowsDotWithoutActivityText() {
        compose.setContent {
            TimeboxTheme(darkTheme = false) {
                ChronicleScreen(
                    state = ChronicleUiState(
                        monthStart = LocalDate.of(2026, 8, 1),
                        today = LocalDate.of(2026, 8, 25),
                        archived = mapOf(
                            LocalDate.of(2026, 8, 20) to ArchivedDay(
                                date = LocalDate.of(2026, 8, 20),
                                plannedCount = 0,
                                actualCount = 1,
                                hasCompletion = false,
                                actualBlocks = listOf(
                                    ActualBlock(
                                        id = 4,
                                        taskTypeId = 3,
                                        taskTypeName = "unspecified",
                                        taskId = null,
                                        task = null,
                                        note = null,
                                        plannedBlockId = null,
                                        startAt = Instant.parse("2026-08-20T10:00:00Z"),
                                        endAt = Instant.parse("2026-08-20T11:00:00Z"),
                                        name = "Evening walk",
                                    )
                                ),
                            )
                        ),
                        loading = false,
                    ),
                    onPrevMonth = {},
                    onNextMonth = {},
                    onThisMonth = {},
                    onOpenDay = {},
                    onRetry = {},
                )
            }
        }

        compose.onNodeWithTag("chronicle-recorded-2026-08-20", useUnmergedTree = true).assertIsDisplayed()
        assertTrue(compose.onAllNodesWithText("Evening walk").fetchSemanticsNodes().isEmpty())
        assertTrue(compose.onAllNodesWithText("unspecified").fetchSemanticsNodes().isEmpty())
    }

    @Test
    fun taskBackedRecordingShowsDotWithoutActivityText() {
        val task = LinkedTask(
            id = 9,
            title = "Prepare launch",
            status = TaskStatus.InProgress,
            taskTypeId = 3,
            archivedAt = null,
            deletedAt = null,
        )
        compose.setContent {
            TimeboxTheme(darkTheme = false) {
                ChronicleScreen(
                    state = ChronicleUiState(
                        monthStart = LocalDate.of(2026, 8, 1),
                        today = LocalDate.of(2026, 8, 25),
                        archived = mapOf(
                            LocalDate.of(2026, 8, 22) to ArchivedDay(
                                date = LocalDate.of(2026, 8, 22),
                                plannedCount = 12,
                                actualCount = 0,
                                hasCompletion = true,
                            ),
                            LocalDate.of(2026, 8, 21) to ArchivedDay(
                                date = LocalDate.of(2026, 8, 21),
                                plannedCount = 0,
                                actualCount = 1,
                                hasCompletion = false,
                                actualBlocks = listOf(
                                    ActualBlock(
                                        id = 5,
                                        taskTypeId = 3,
                                        taskTypeName = "Deep work",
                                        taskId = task.id,
                                        task = task,
                                        note = null,
                                        plannedBlockId = null,
                                        startAt = Instant.parse("2026-08-21T10:00:00Z"),
                                        endAt = Instant.parse("2026-08-21T11:00:00Z"),
                                        name = "Outline session",
                                    )
                                ),
                            )
                        ),
                        loading = false,
                    ),
                    onPrevMonth = {},
                    onNextMonth = {},
                    onThisMonth = {},
                    onOpenDay = {},
                    onRetry = {},
                )
            }
        }

        compose.onNodeWithTag("chronicle-recorded-2026-08-21", useUnmergedTree = true).assertIsDisplayed()
        assertTrue(compose.onAllNodesWithText("Outline session").fetchSemanticsNodes().isEmpty())
        assertTrue(compose.onAllNodesWithText("Prepare launch").fetchSemanticsNodes().isEmpty())
        compose.onNodeWithTag("chronicle-recorded-2026-08-22", useUnmergedTree = true).assertDoesNotExist()
        compose.onNodeWithContentDescription("2026-08-22, no time recorded").assertIsDisplayed()
    }

    @Test
    fun calendarHasNoDuplicateDestinationTabs() {
        showChronicle(onPrevMonth = {}, onNextMonth = {})
        compose.onNodeWithContentDescription("Chronicle month content").assertIsDisplayed()
        compose.onNodeWithTag("chronicle-view-calendar").assertDoesNotExist()
        compose.onNodeWithTag("chronicle-view-trends").assertDoesNotExist()
    }

    @Test
    fun trendsViewShowsItsContentInsteadOfTheCalendar() {
        showChronicle(onPrevMonth = {}, onNextMonth = {}, view = ChronicleView.Trends)

        compose.onNodeWithTag("chronicle-view-trends").assertDoesNotExist()
        compose.onNodeWithText("Recorded time content").assertIsDisplayed()
        compose.onNodeWithContentDescription("Chronicle month content").assertDoesNotExist()
    }

    @Test
    fun directTimeKeepsItsParentPathInTheHighlight() {
        val days = mapOf("2026-09-18" to 1800.0)
        val both = mapOf("2026-09-18" to 3600.0)
        val fiction = TrendNodeDto("home/reading/fiction", "fiction", 1800.0, 1800.0, days, days)
        val reading = TrendNodeDto("home/reading", "reading", 3600.0, 1800.0, both, days, listOf(fiction))
        val home = TrendNodeDto("home", "home", 3600.0, 0.0, both, emptyMap(), listOf(reading))
        val api = Proxy.newProxyInstance(TimeboxApi::class.java.classLoader, arrayOf(TimeboxApi::class.java)) { _, method, _ ->
            when (method.name) {
                "trends" -> TrendsDto("2026-09-14", "2026-09-20", "2026-09-19", "UTC", "2026-09-19T05:00:00Z", 3600.0, listOf(home))
                "chronicleMonth" -> ChronicleMonthDto("2026-09", "2026-09-19", emptyList())
                else -> error("Unexpected ${method.name}")
            }
        } as TimeboxApi
        val viewModel = ChronicleViewModel(TimeboxRepository(api))
        compose.setContent {
            val state by viewModel.state.collectAsState()
            TimeboxTheme(darkTheme = false) { TrendsScreen(state, viewModel, {}, {}, {}) }
        }
        compose.runOnIdle { viewModel.selectView(ChronicleView.Trends) }
        compose.waitUntil(5_000) { viewModel.state.value.trends != null }
        compose.onNodeWithText("home").performClick()
        compose.onNodeWithText("reading").performClick()
        compose.onNodeWithText("(direct)").performClick()
        compose.runOnIdle { assertEquals("Directly under home/reading", viewModel.state.value.highlightedType) }
    }

    private fun showChronicle(
        onPrevMonth: () -> Unit,
        onNextMonth: () -> Unit,
        view: ChronicleView = ChronicleView.Calendar,
        onSelectView: (ChronicleView) -> Unit = {},
        today: LocalDate = LocalDate.of(2026, 9, 25),
    ) {
        compose.setContent {
            TimeboxTheme(darkTheme = false) {
                ChronicleScreen(
                    onSelectView = onSelectView,
                    trendsContent = { androidx.compose.material3.Text("Recorded time content") },
                    state = ChronicleUiState(
                        view = view,
                        monthStart = LocalDate.of(2026, 8, 1),
                        today = today,
                        loading = false,
                    ),
                    onPrevMonth = onPrevMonth,
                    onNextMonth = onNextMonth,
                    onThisMonth = {},
                    onOpenDay = {},
                    onRetry = {},
                )
            }
        }
    }
}
