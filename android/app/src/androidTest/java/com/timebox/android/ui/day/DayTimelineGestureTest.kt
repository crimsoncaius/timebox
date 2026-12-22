package com.timebox.android.ui.day

import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.test.assertCountEquals
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.click
import androidx.compose.ui.test.getUnclippedBoundsInRoot
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.test.swipe
import androidx.compose.ui.semantics.SemanticsActions
import com.timebox.android.data.Day
import com.timebox.android.data.Lane
import com.timebox.android.data.TimeBlock
import com.timebox.android.ui.theme.TimeboxTheme
import org.junit.Rule
import org.junit.Test
import java.time.LocalDate

class DayTimelineGestureTest {
    @get:Rule val compose = createComposeRule()

    @Test
    fun overnightBlockShowsOneTitleAcrossMidnight() {
        val date = LocalDate.of(2026, 8, 20)
        val next = date.plusDays(1)
        val base = stateWithBlock(date, startMinute = 1380, endMinute = 1440, serverNowMinute = 1410)
        val day = base.day!!
        val start = date.atTime(23, 0).atZone(java.time.ZoneId.of(day.timezone)).toInstant()
        val block = day.blocks.single().copy(planStartAt = start, planEndAt = start.plusSeconds(150 * 60L))
        val first = day.copy(blocks = listOf(block))
        val second = day.copy(date = next, blocks = listOf(block.copy(startMinute = 0, endMinute = 90)))
        val state = base.copy(pages = mapOf(
            date to base.page(date).copy(day = first),
            next to base.page(date).copy(day = second),
        ))
        setDayContent(state, RecordingHaptics())

        compose.onNodeWithContentDescription("Friday 21 August").assertIsDisplayed()
        compose.onNodeWithText("23:00 – Fri 01:30").assertIsDisplayed()
        compose.onAllNodesWithText("Focused work", useUnmergedTree = true).assertCountEquals(1)
    }

    @Test
    fun droppingBlockCannotJumpViewportDuringBackgroundRefresh() {
        val date = LocalDate.of(2026, 8, 20)
        val base = stateWithBlock(date, startMinute = 1320, endMinute = 1350, serverNowMinute = 1380)
        val moving = base.day!!.blocks.single()
        val loaded = base.copy(pages = base.pages + (date to base.page(date).copy(
            day = base.day!!.copy(blocks = listOf(moving, moving.copy(id = 8, startMinute = 1350, endMinute = 1380))))))
        val state = androidx.compose.runtime.mutableStateOf(loaded)
        var committed = false
        setDayContent(loaded, RecordingHaptics(), stateProvider = { state.value }, onCommitMove = { id, start, end ->
            committed = true
            state.value = loaded.copy(saving = true, pages = loaded.pages +
                (date to loaded.page(date).copy(day = loaded.day!!.copy(blocks = loaded.day!!.blocks.map {
                    if (it.id == id) it.copy(startMinute = start, endMinute = end) else it
                }))) + (date.plusDays(1) to DayPageState(
                    day = base.day!!.copy(date = date.plusDays(1)), loading = false)))
        })
        compose.onNodeWithTag("day-block-7").performTouchInput {
            down(center)
            advanceEventTime(1_000)
            moveTo(center + Offset(0f, height * 1.5f))
        }
        val before = compose.onNodeWithTag("day-now-line").fetchSemanticsNode().boundsInRoot.top
        compose.mainClock.autoAdvance = false
        compose.onRoot().performTouchInput { up() }
        val positions = mutableListOf<Float>()
        repeat(12) {
            compose.mainClock.advanceTimeByFrame()
            positions += compose.onNodeWithTag("day-now-line").fetchSemanticsNode().boundsInRoot.top
        }
        compose.runOnUiThread { state.value = state.value.copy(saving = false) }
        repeat(12) {
            compose.mainClock.advanceTimeByFrame()
            positions += compose.onNodeWithTag("day-now-line").fetchSemanticsNode().boundsInRoot.top
        }
        compose.mainClock.autoAdvance = true
        check(committed)
        check(positions.all { kotlin.math.abs(it - before) < 2f }) { "Viewport jumped: before=$before frames=$positions" }
    }

    @Test
    fun droppingIntoOccupiedTimeKeepsTimelineStable() {
        val date = LocalDate.of(2026, 8, 20)
        val base = stateWithBlock(date, serverNowMinute = 600)
        val moving = base.day!!.blocks.single()
        val blocker = moving.copy(id = 8, startMinute = 600, endMinute = 660)
        val state = androidx.compose.runtime.mutableStateOf(base.copy(pages = base.pages +
            (date to base.page(date).copy(day = base.day!!.copy(blocks = listOf(moving, blocker))))))
        setDayContent(base, RecordingHaptics(), stateProvider = { state.value }, onCommitMove = { id, start, end ->
            val current = state.value
            state.value = current.copy(saving = true, pages = current.pages + (date to current.page(date).copy(
                day = current.day!!.copy(blocks = current.day!!.blocks.map {
                    if (it.id == id) it.copy(startMinute = start, endMinute = end) else it
                }))))
        })
        val laneTop = compose.onNodeWithTag("day-lane-planned").fetchSemanticsNode().boundsInRoot.top
        compose.onNodeWithTag("day-block-7").performTouchInput {
            down(center)
            advanceEventTime(1_000)
            moveTo(center + Offset(0f, height * 1.5f))
        }
        val destination = compose.onNodeWithTag("saved-planned-move-preview").fetchSemanticsNode().boundsInRoot.top
        compose.onRoot().performTouchInput { up() }
        val released = compose.onNodeWithTag("day-block-7").fetchSemanticsNode().boundsInRoot.top
        check(kotlin.math.abs(released - destination) < 2f) { "Drop jumped from preview $destination to $released" }
        check(kotlin.math.abs(compose.onNodeWithTag("day-lane-planned").fetchSemanticsNode().boundsInRoot.top - laneTop) < 2f) { "Timeline jumped on release" }
        compose.runOnIdle { state.value = state.value.copy(saving = false) }
        check(kotlin.math.abs(compose.onNodeWithTag("day-block-7").fetchSemanticsNode().boundsInRoot.top - released) < 2f) { "Block jumped after save" }
    }

    @Test
    fun savedActualBlockDragCommitsNearestAvailableRange() {
        val date = LocalDate.of(2026, 8, 20)
        val base = stateWithBlock(date, lane = Lane.Actual, serverNowMinute = 1200)
        val moving = base.day!!.blocks.single()
        val blocker = moving.copy(id = 8, startMinute = 10 * 60, endMinute = 11 * 60)
        var committedMove: Triple<Int, Int, Int>? = null
        setDayContent(
            state = base.copy(
                pages = base.pages + (date to base.page(date).copy(day = base.day!!.copy(blocks = listOf(moving, blocker)))),
            ),
            haptics = RecordingHaptics(),
            onCommitMove = { id, start, end -> committedMove = Triple(id, start, end) },
        )

        compose.onNodeWithTag("day-block-7").performTouchInput {
            down(center)
            advanceEventTime(1_000)
            moveTo(center + Offset(0f, height * 1.5f))
        }
        compose.onNodeWithTag("saved-actual-move-preview").assertIsDisplayed()
        compose.onNodeWithText("11:00 – 12:00").assertIsDisplayed()
        compose.onRoot().performTouchInput { up() }

        compose.runOnIdle {
            check(committedMove == Triple(7, 11 * 60, 12 * 60)) { "Committed $committedMove" }
        }
    }

    @Test
    fun savedActualBlockAcceptsDistantGap() {
        val date = LocalDate.of(2026, 8, 20)
        val base = stateWithBlock(date, lane = Lane.Actual, serverNowMinute = 1200)
        val moving = base.day!!.blocks.single()
        val blocker = moving.copy(id = 8, startMinute = 600, endMinute = 660)
        var committed: Triple<Int, Int, Int>? = null
        setDayContent(base.copy(pages = base.pages + (date to base.page(date).copy(
            day = base.day!!.copy(blocks = listOf(moving, blocker))))), RecordingHaptics(),
            onCommitMove = { id, start, end -> committed = Triple(id, start, end) })
        compose.onNodeWithTag("day-block-7").performTouchInput {
            down(center)
            advanceEventTime(1_000)
            moveTo(center + Offset(0f, height.toFloat()))
        }
        compose.onNodeWithTag("saved-actual-move-preview").assertIsDisplayed()
        compose.onRoot().performTouchInput { up() }
        compose.runOnIdle { check(committed == Triple(7, 660, 720)) }
    }

    @Test
    fun actualResizeStopsAtExactNeighborBoundaries() {
        val date = LocalDate.of(2026, 8, 20)
        val base = stateWithBlock(date, lane = Lane.Actual, serverNowMinute = 1200)
        val moving = base.day!!.blocks.single()
        val before = moving.copy(id = 8, startMinute = 480, endMinute = 527)
        val after = moving.copy(id = 9, startMinute = 613, endMinute = 660)
        var committed: Triple<Int, Int, Int>? = null
        setDayContent(base.copy(pages = base.pages + (date to base.page(date).copy(
            day = base.day!!.copy(blocks = listOf(before, moving, after))))), RecordingHaptics(),
            onCommitMove = { id, start, end -> committed = Triple(id, start, end) })
        compose.onNodeWithTag("day-block-7").performTouchInput {
            down(Offset(center.x, 2f))
            moveTo(Offset(center.x, -height.toFloat()))
            up()
        }
        compose.runOnIdle { check(committed == Triple(7, 527, 600)) { "$committed" } }
        compose.onNodeWithTag("day-block-7").performTouchInput {
            down(Offset(center.x, height - 2f))
            moveTo(Offset(center.x, height * 2f))
            up()
        }
        compose.runOnIdle { check(committed == Triple(7, 540, 613)) { "$committed" } }
    }

    @Test
    fun todayInitiallyScrollsTheCurrentTimeLineIntoView() {
        val date = LocalDate.of(2026, 8, 20)
        setDayContent(
            state = stateWithBlock(date, serverNowMinute = 17 * 60),
            haptics = RecordingHaptics(),
        )

        compose.onNodeWithTag("day-now-line").assertIsDisplayed()
    }

    @Test
    fun plannedBlockMoveUsesFiveMinuteDeltaWithoutNormalizing() {
        val date = LocalDate.of(2026, 8, 20)
        var committedMove: Triple<Int, Int, Int>? = null
        val haptics = RecordingHaptics()

        setDayContent(
            state = stateWithBlock(date, startMinute = 9 * 60 + 7, endMinute = 10 * 60 + 7),
            haptics = haptics,
            onCommitMove = { id, start, end -> committedMove = Triple(id, start, end) },
        )

        compose.onNodeWithTag("day-block-7").performTouchInput {
            down(center)
            advanceEventTime(1_000)
            moveTo(center + Offset(0f, height / 12f))
            up()
        }

        compose.runOnIdle {
            check(committedMove == Triple(7, 9 * 60 + 12, 10 * 60 + 12))
        }
    }

    @Test
    fun savedPlannedBlockDragCommitsNearestAvailableRange() {
        val date = LocalDate.of(2026, 8, 20)
        val base = stateWithBlock(date)
        val moving = base.day!!.blocks.single()
        val blocker = moving.copy(id = 8, startMinute = 10 * 60, endMinute = 11 * 60)
        var committedMove: Triple<Int, Int, Int>? = null
        setDayContent(
            state = base.copy(
                pages = base.pages + (date to base.page(date).copy(day = base.day!!.copy(blocks = listOf(moving, blocker)))),
            ),
            haptics = RecordingHaptics(),
            onCommitMove = { id, start, end -> committedMove = Triple(id, start, end) },
        )

        compose.onNodeWithTag("day-block-7").performTouchInput {
            down(center)
            advanceEventTime(1_000)
            moveTo(center + Offset(0f, height * 1.5f))
        }
        compose.onNodeWithTag("saved-planned-move-preview").assertIsDisplayed()
        compose.onNodeWithText("11:00 – 12:00").assertIsDisplayed()
        compose.onRoot().performTouchInput { up() }

        compose.runOnIdle {
            check(committedMove == Triple(7, 11 * 60, 12 * 60)) { "Committed $committedMove" }
        }
    }

    @Test
    fun savedPlannedBlockAcceptsDistantGap() {
        val date = LocalDate.of(2026, 8, 20)
        val base = stateWithBlock(date)
        val moving = base.day!!.blocks.single()
        val blocker = moving.copy(id = 8, startMinute = 600, endMinute = 660)
        var committed: Triple<Int, Int, Int>? = null
        setDayContent(base.copy(pages = base.pages + (date to base.page(date).copy(
            day = base.day!!.copy(blocks = listOf(moving, blocker))))), RecordingHaptics(),
            onCommitMove = { id, start, end -> committed = Triple(id, start, end) })
        compose.onNodeWithTag("day-block-7").performTouchInput {
            down(center)
            advanceEventTime(1_000)
            moveTo(center + Offset(0f, height.toFloat()))
        }
        compose.onNodeWithTag("saved-planned-move-preview").assertIsDisplayed()
        compose.onRoot().performTouchInput { up() }
        compose.runOnIdle { check(committed == Triple(7, 660, 720)) }
    }

    @Test
    fun plannedResizeStopsAtExactNeighborBoundaries() {
        val date = LocalDate.of(2026, 8, 20)
        val base = stateWithBlock(date)
        val moving = base.day!!.blocks.single()
        val before = moving.copy(id = 8, startMinute = 480, endMinute = 527)
        val after = moving.copy(id = 9, startMinute = 613, endMinute = 660)
        var committed: Triple<Int, Int, Int>? = null
        setDayContent(base.copy(pages = base.pages + (date to base.page(date).copy(
            day = base.day!!.copy(blocks = listOf(before, moving, after))))), RecordingHaptics(),
            onCommitMove = { id, start, end -> committed = Triple(id, start, end) })
        compose.onNodeWithTag("day-block-7").performTouchInput {
            down(Offset(center.x, 2f))
            moveTo(Offset(center.x, -height.toFloat()))
            up()
        }
        compose.runOnIdle { check(committed == Triple(7, 527, 600)) { "$committed" } }
        compose.onNodeWithTag("day-block-7").performTouchInput {
            down(Offset(center.x, height - 2f))
            moveTo(Offset(center.x, height * 2f))
            up()
        }
        compose.runOnIdle { check(committed == Triple(7, 540, 613)) { "$committed" } }
    }

    @Test
    fun savedPlannedBlockAccessibleMoveUsesNearestAvailableRange() {
        val date = LocalDate.of(2026, 8, 20)
        val base = stateWithBlock(date)
        val moving = base.day!!.blocks.single()
        val blocker = moving.copy(id = 8, startMinute = 10 * 60, endMinute = 11 * 60)
        var committedMove: Triple<Int, Int, Int>? = null
        setDayContent(
            state = base.copy(
                pages = base.pages + (date to base.page(date).copy(day = base.day!!.copy(blocks = listOf(moving, blocker)))),
            ),
            haptics = RecordingHaptics(),
            onCommitMove = { id, start, end -> committedMove = Triple(id, start, end) },
        )

        val moveLater = compose.onNodeWithTag("day-block-7")
            .fetchSemanticsNode().config[SemanticsActions.CustomActions]
            .first { it.label == "Move 5 minutes later" }
        check(moveLater.action())

        compose.runOnIdle {
            check(committedMove == Triple(7, 9 * 60, 10 * 60)) { "Committed $committedMove" }
        }
    }

    @Test
    fun tappingEitherLaneCreatesAtContainingHalfHour() {
        val date = LocalDate.of(2026, 8, 20)
        var tapped: Pair<Lane, Int>? = null

        setDayContent(
            state = stateWithBlock(date, includeBlock = false),
            haptics = RecordingHaptics(),
            onTapSlot = { lane, minute -> tapped = lane to minute },
        )

        for ((tag, lane) in listOf("planned" to Lane.Planned, "actual" to Lane.Actual)) {
            for ((offset, expected) in listOf(80f to 540, 90f to 570, 119f to 570)) {
                compose.onNodeWithTag("day-lane-$tag").performTouchInput {
                    click(Offset(center.x, height * offset / 120f))
                }
                compose.runOnIdle {
                    check(tapped == lane to expected) { "Tapped $tapped; expected $lane at $expected" }
                }
            }
        }
    }

    @Test
    fun scrollingKeepsBlocksLockedToHourGutter() {
        val date = LocalDate.of(2026, 8, 20)
        val planned = stateWithBlock(date, serverNowMinute = 8 * 60).day!!.blocks.single()
        val state = stateWithBlock(date, serverNowMinute = 8 * 60).let { base ->
            base.copy(
                today = date.minusDays(1),
                pages = base.pages + (date to base.page(date).copy(
                    day = base.day!!.copy(
                        blocks = listOf(
                            planned,
                            planned.copy(id = 8, lane = Lane.Actual, taskTypeName = "Logged work"),
                        ),
                    ),
                )),
            )
        }
        setDayContent(state, RecordingHaptics())
        compose.waitForIdle()

        // Clipped semantics bounds collapse to zero once a row scrolls off screen.
        fun top(tag: String) = with(compose.density) {
            compose.onNodeWithTag(tag).getUnclippedBoundsInRoot().top.toPx()
        }
        val hourBefore = top("day-hour-540")
        val plannedBefore = top("day-block-7")
        val actualBefore = top("day-block-8")
        val plannedGap = plannedBefore - hourBefore
        val actualGap = actualBefore - hourBefore

        compose.onNodeWithTag("day-lane-planned").performTouchInput {
            swipe(center, center - Offset(0f, 420f), durationMillis = 250)
        }
        compose.waitForIdle()

        val hourAfter = top("day-hour-540")
        val plannedAfter = top("day-block-7")
        val actualAfter = top("day-block-8")
        check(hourAfter < hourBefore - 80f) { "Hour gutter did not scroll: before=$hourBefore after=$hourAfter" }
        check(kotlin.math.abs((plannedAfter - hourAfter) - plannedGap) < 2f) {
            "Planned Block left the hour gutter: hour $hourBefore->$hourAfter block $plannedBefore->$plannedAfter"
        }
        check(kotlin.math.abs((actualAfter - hourAfter) - actualGap) < 2f) {
            "Actual Block left the hour gutter: hour $hourBefore->$hourAfter block $actualBefore->$actualAfter"
        }
    }

    @Test
    fun plannedBlockRequiresLongPressBeforeMove() {
        val date = LocalDate.of(2026, 8, 20)
        var committedMove: Triple<Int, Int, Int>? = null
        val haptics = RecordingHaptics()
        val state = stateWithBlock(date)

        setDayContent(
            state = state,
            haptics = haptics,
            onCommitMove = { id, start, end -> committedMove = Triple(id, start, end) },
        )

        val beforeScroll = compose.onNodeWithTag("day-block-7").fetchSemanticsNode().boundsInRoot.top
        compose.onNodeWithTag("day-block-7").performTouchInput {
            swipe(center, center + Offset(0f, -160f), durationMillis = 200)
        }
        compose.runOnIdle {
            check(committedMove == null)
            check(haptics.events.isEmpty())
        }
        val afterScroll = compose.onNodeWithTag("day-block-7").fetchSemanticsNode().boundsInRoot.top
        check(afterScroll < beforeScroll)

        compose.onNodeWithTag("day-block-7").performTouchInput {
            down(center)
            advanceEventTime(1_000)
            moveTo(center + Offset(0f, height / 4f))
            up()
        }
        compose.runOnIdle {
            check(committedMove == Triple(7, 9 * 60 + 15, 10 * 60 + 15))
            check(haptics.events == listOf(HapticFeedbackType.LongPress))
        }
    }

    @Test
    fun plannedBlockQuickTapSelectsButStationaryLongPressDoesNot() {
        val date = LocalDate.of(2026, 8, 20)
        var selections = 0
        var commits = 0
        val haptics = RecordingHaptics()
        setDayContent(
            state = stateWithBlock(date),
            haptics = haptics,
            onSelectBlock = { selections += 1 },
            onCommitMove = { _, _, _ -> commits += 1 },
        )

        compose.onNodeWithTag("day-block-7").performTouchInput {
            down(center)
            up()
        }
        compose.runOnIdle {
            check(selections == 1)
            check(commits == 0)
            check(haptics.events.isEmpty())
        }

        compose.onNodeWithTag("day-block-7").performTouchInput {
            down(center)
            advanceEventTime(1_000)
            up()
        }
        compose.runOnIdle {
            check(selections == 1)
            check(commits == 0)
            check(haptics.events == listOf(HapticFeedbackType.LongPress))
        }
    }

    @Test
    fun plannedBlockResizeGroovesAreImmediate() {
        val date = LocalDate.of(2026, 8, 20)
        var committedMove: Triple<Int, Int, Int>? = null
        val haptics = RecordingHaptics()
        setDayContent(
            state = stateWithBlock(date),
            haptics = haptics,
            onCommitMove = { id, start, end -> committedMove = Triple(id, start, end) },
        )

        val block = compose.onNodeWithTag("day-block-7")
        block.performTouchInput {
            val topGroove = Offset(center.x, 2f)
            down(topGroove)
            moveTo(topGroove - Offset(0f, height / 12f))
            up()
        }
        compose.runOnIdle {
            check(committedMove == Triple(7, 9 * 60 - 5, 10 * 60))
            check(haptics.events.isEmpty())
            committedMove = null
            haptics.events.clear()
        }

        block.performTouchInput {
            val bottomGroove = Offset(center.x, height - 2f)
            down(bottomGroove)
            moveTo(bottomGroove + Offset(0f, height / 12f))
            up()
        }
        compose.runOnIdle {
            check(committedMove == Triple(7, 9 * 60, 10 * 60 + 5))
            check(haptics.events.isEmpty())
        }
    }

    @Test
    fun earlyHorizontalMovementNavigatesDayWithoutSelectingOrMovingBlock() {
        val date = LocalDate.of(2026, 8, 20)
        var settledDate: LocalDate? = null
        var selected = false
        var moved = false
        val haptics = RecordingHaptics()
        setDayContent(
            state = stateWithBlock(date),
            haptics = haptics,
            onShownDateChange = { settledDate = it },
            onSelectBlock = { selected = true },
            onCommitMove = { _, _, _ -> moved = true },
        )

        compose.onNodeWithTag("day-block-7").performTouchInput {
            swipe(center, center + Offset(-500f, 0f), durationMillis = 200)
        }
        compose.runOnIdle {
            check(settledDate == date.plusDays(1))
            check(!selected)
            check(!moved)
            check(haptics.events.isEmpty())
        }
    }

    @Test
    fun leftSwipePreviewsTomorrowAtTheSameHeightBeforeCommitting() {
        val date = LocalDate.of(2026, 8, 20)
        val state = stateWithBlock(date)
        val today = requireNotNull(state.day)
        val tomorrow = today.copy(date = date.plusDays(1), blocks = listOf(today.blocks.single().copy(id = 8)))
        val pages = state.pages + (tomorrow.date to DayPageState(day = tomorrow, loading = false, materialized = true))
        val navigated = mutableListOf<LocalDate>()
        setDayContent(state.copy(pages = pages), RecordingHaptics(), navigated::add)
        val before = compose.onNodeWithTag("day-block-7").fetchSemanticsNode().boundsInRoot
        val column = compose.onNodeWithTag("day-column")
        column.performTouchInput {
            down(Offset(width * .9f, center.y))
            moveTo(Offset(width * .15f, center.y))
        }
        val incoming = compose.onNodeWithTag("day-block-8").assertIsDisplayed()
        val preview = incoming.fetchSemanticsNode().boundsInRoot
        check(preview.left > before.left && kotlin.math.abs(preview.top - before.top) < 2f)
        compose.runOnIdle { check(navigated.isEmpty()) }
        column.performTouchInput { up() }
        compose.waitForIdle()
        check(kotlin.math.abs(incoming.fetchSemanticsNode().boundsInRoot.top - before.top) < 2f)
        compose.runOnIdle { check(navigated == listOf(tomorrow.date)) }
        column.performTouchInput {
            down(Offset(width * .1f, center.y))
            moveTo(Offset(width * .85f, center.y))
        }
        compose.onNodeWithTag("day-block-7").assertIsDisplayed()
        column.performTouchInput { up() }
        compose.waitForIdle()
        compose.onNodeWithTag("day-block-7").assertIsDisplayed()
    }

    @Test
    fun cancelledDaySwipeKeepsCurrentHeaderAndDoesNotNavigate() {
        val thursday = LocalDate.of(2026, 8, 20)
        val navigated = mutableListOf<LocalDate>()
        setDayContent(
            state = stateWithBlock(thursday),
            haptics = RecordingHaptics(),
            onShownDateChange = navigated::add,
        )
        compose.waitForIdle()
        compose.mainClock.autoAdvance = false

        compose.onNodeWithTag("day-column").performTouchInput {
            down(center)
            moveTo(center + Offset(-500f, 0f))
            cancel()
        }
        compose.mainClock.advanceTimeBy(16L)

        compose.onNodeWithText("Thu, Aug 20").assertIsDisplayed()
        compose.runOnIdle { check(navigated.isEmpty()) }
    }

    @Test
    fun actualBlockResizeCanRemainShorterThanThirtyMinutes() {
        val date = LocalDate.of(2026, 8, 20)
        var committedMove: Triple<Int, Int, Int>? = null

        // Now at 09:30 opens the column with the block in view.
        val state = stateWithBlock(date, Lane.Actual, startMinute = 540, endMinute = 550, serverNowMinute = 9 * 60 + 30)
        compose.setContent {
            TimeboxTheme {
                // A ten-minute block needs zoom before it exposes resize handles.
                CompositionLocalProvider(LocalTimelineZoom provides TimelineZoom(3f)) {
                    DayColumn(state, landing = null, onReadingDateChange = {}, onRetry = {}, onTapSlot = { _, _, _ -> },
                        onSelectBlock = {}, onLogGap = null,
                        onCommitMove = { ref, span -> committedMove = Triple(ref.id, span.start - columnMinute(ref.date, 0), span.end - columnMinute(ref.date, 0)) })
                }
            }
        }

        val fiveMinutes = with(compose.density) {
            (com.timebox.android.ui.theme.TimeboxDimens.slotHeight * 3f * (5f / com.timebox.android.data.SLOT_MINUTES)).toPx()
        }
        compose.onNodeWithTag("day-block-7").performTouchInput {
            val bottomGroove = Offset(center.x, height - 2f)
            down(bottomGroove)
            moveTo(bottomGroove - Offset(0f, fiveMinutes))
            up()
        }

        compose.runOnIdle {
            check(committedMove == Triple(7, 9 * 60, 9 * 60 + 5)) { "Committed $committedMove" }
        }
    }

    @Test
    fun canceledArmedDragDoesNotCommitPartialMove() {
        val date = LocalDate.of(2026, 8, 20)
        var moved = false
        val haptics = RecordingHaptics()
        setDayContent(
            state = stateWithBlock(date),
            haptics = haptics,
            onCommitMove = { _, _, _ -> moved = true },
        )

        compose.onNodeWithTag("day-block-7").performTouchInput {
            down(center)
            advanceEventTime(1_000)
            moveTo(center + Offset(0f, 150f))
            cancel()
        }
        compose.runOnIdle {
            check(!moved)
            check(haptics.events == listOf(HapticFeedbackType.LongPress))
        }
    }

    private fun setDayContent(
        state: DayUiState,
        haptics: RecordingHaptics,
        onShownDateChange: (LocalDate) -> Unit = {},
        onTapSlot: (Lane, Int) -> Unit = { _, _ -> },
        onSelectBlock: (Int) -> Unit = {},
        onCommitMove: (Int, Int, Int) -> Unit = { _, _, _ -> },
        stateProvider: () -> DayUiState = { state },
    ) {
        compose.setContent {
            TimeboxTheme(darkTheme = false) {
                CompositionLocalProvider(LocalHapticFeedback provides haptics) {
                    DayScreen(
                        state = stateProvider(),
                        onDateSettled = {},
                        // The view model ignores a report of the date it already shows.
                        onReadingDateChange = { if (it != state.date) onShownDateChange(it) },
                        onRetry = {}, onTapSlot = { _, lane, minute -> onTapSlot(lane, minute) },
                        onSelectBlock = { onSelectBlock(it.id) },
                        onCommitMove = { ref, span ->
                            val midnight = columnMinute(ref.date, 0)
                            onCommitMove(ref.id, span.start - midnight, span.end - midnight)
                        },
                        onDismissSheet = {}, onChooseType = {}, onTypeQueryChange = {},
                        onCreateType = {}, onNoteChange = {}, onDeleteSelected = {},
                        onConfirmSelectedTaskCompletion = {}, onReopenSelectedTask = {},
                        onOpenLinkedTask = {}, onSetPlanningMode = {}, onPlanTask = { _, _ -> },
                        onArmAccessibleTask = {}, onRetryReadyTasks = {},
                    )
                }
            }
        }
    }

    private fun stateWithBlock(
        date: LocalDate,
        lane: Lane = Lane.Planned,
        startMinute: Int = 9 * 60,
        endMinute: Int = 10 * 60,
        includeBlock: Boolean = true,
        serverNowMinute: Int = 9 * 60,
    ): DayUiState {
        val day = Day(
            date = date,
            blocks = if (includeBlock) listOf(
                TimeBlock(
                    id = 7,
                    lane = lane,
                    taskTypeId = 1,
                    taskTypeName = "Focused work",
                    taskId = null,
                    task = null,
                    note = null,
                    plannedBlockId = null,
                    startMinute = startMinute,
                    endMinute = endMinute,
                ),
            ) else emptyList(),
            timezone = "Asia/Singapore",
            today = date,
            serverNowMinute = serverNowMinute,
        )
        return DayUiState(
            date = date,
            pages = mapOf(date to DayPageState(day = day, loading = false, materialized = true)),
            today = date,
        )
    }
}
