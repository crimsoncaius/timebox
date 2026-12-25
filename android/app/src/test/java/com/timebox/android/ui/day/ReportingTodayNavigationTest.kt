package com.timebox.android.ui.day

import com.timebox.android.data.TimeboxRepository
import com.timebox.android.data.remote.*
import com.timebox.android.ui.AppRoutes
import com.timebox.android.ui.planning.*
import com.timebox.android.ui.readiness.*
import com.timebox.android.ui.taskcompletion.*
import java.lang.reflect.Proxy
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.*
import org.junit.Assert.*
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class ReportingTodayNavigationTest {
    @Test fun trackTaskUsesReportingDateAcrossMidnight() {
        val now = Instant.parse("2026-11-06T17:00:00Z")
        assertEquals(LocalDate.parse("2026-11-07"), now.atZone(ZoneId.of("Asia/Singapore")).toLocalDate())
        assertEquals("day/2026-11-06", AppRoutes.today(now, "UTC"))
        assertEquals("day/2026-11-07", AppRoutes.today(now, "Asia/Singapore"))
        assertEquals("timebox://day/today", AppRoutes.TodayDeepLink)
    }

    private fun TestScope.dayModel(actuals: List<ActualBlockDayProjectionDto> = emptyList()): DayViewModel {
        val meta = DayMetaDto("UTC", "2026-11-06", "2026-11-06T17:00:00Z")
        val api = Proxy.newProxyInstance(TimeboxApi::class.java.classLoader, arrayOf(TimeboxApi::class.java)) { _, method, args ->
            when (method.name) {
                "getDaySummary" -> DaySummaryDto(args!![0] as String, 0, 0, emptyList(), meta)
                "getDay" -> DayDto(date = args!![0] as String, timeBlocks = emptyList(), actualBlocks = actuals, meta = meta)
                "getDayPreview" -> DayPreviewDto(date = args!![0] as String, timeBlocks = emptyList(), meta = meta)
                "getActiveActualBlock" -> null
                "listTaskTypes" -> emptyList<TaskTypeDto>()
                else -> error("Unexpected ${method.name}")
            }
        } as TimeboxApi
        val repository = TimeboxRepository(api, StandardTestDispatcher(testScheduler), dayElapsedRealtime = { 0L })
        val coordinator = ReadyToPlanCoordinator(object : ReadyToPlanTransport {
            override suspend fun setReady(taskId: Int, ready: Boolean) = error("Unused")
        }, backgroundScope)
        return DayViewModel(repository, TaskCompletion(RepositoryTaskCompletionTransport(repository)),
            PlanningSession(RepositoryPlanningSessionTransport(repository, coordinator)), injectedScope = backgroundScope,
            readinessCoordinator = coordinator)
    }

    @Test fun appActivityCanReviewAGapBeforeTheFirstDayVisitWithoutWriting() = runTest {
        val date = LocalDate.parse("2026-11-01")
        fun block(id: Int, start: Int, end: Int): ActualBlockDayProjectionDto {
            val at = date.atStartOfDay().plusMinutes(start.toLong()).toString() + ":00Z"
            val until = date.atStartOfDay().plusMinutes(end.toLong()).toString() + ":00Z"
            return ActualBlockDayProjectionDto(
                ActualBlockDto(id, 1, TaskTypeDto(1, "Work"), startAt = at, endAt = until, createdAt = at, updatedAt = at),
                date.toString(), start, end, end - start,
            )
        }
        val model = dayModel(listOf(block(1, 840, 870), block(2, 900, 945), block(3, 1020, 1050)))
        model.openAppActivity(date, 883, reviewGap = true)
        model.start()
        runCurrent()
        assertEquals(date, model.state.value.date)
        assertEquals(883, model.state.value.appActivityRequest?.minute)
        model.consumeAppActivityRequest()
        val draft = model.state.value.draft!!
        assertEquals(870 to 900, draft.startMinute to draft.endMinute)
        assertTrue(draft.fromAppActivity)
        assertNull(model.state.value.appActivityRequest)
        assertEquals(3, model.state.value.day!!.actualBlocks.size)
        model.closeSheet()
        model.consumeAppActivityRequest()
        assertFalse(model.state.value.sheetOpen)

        model.openAppActivity(date, 958, reviewGap = true)
        model.consumeAppActivityRequest()
        val longGapDraft = model.state.value.draft!!
        assertEquals(955 to 985, longGapDraft.startMinute to longGapDraft.endMinute)
        model.closeSheet()

        model.openAppActivity(date, 1019, reviewGap = true)
        model.consumeAppActivityRequest()
        val lastMinute = model.state.value.draft!!
        assertEquals(990 to 1020, lastMinute.startMinute to lastMinute.endMinute)
        model.closeSheet()

        model.openAppActivity(date, 850, reviewGap = true)
        model.consumeAppActivityRequest()
        assertNull(model.state.value.appActivityRequest)
        assertNull(model.state.value.draft)
        assertEquals("This time is no longer untracked.", model.state.value.message)

        model.openAppActivity(date, 883)
        model.consumeAppActivityRequest()
        assertNull(model.state.value.appActivityRequest)
        assertNull(model.state.value.draft)
        model.start()
        runCurrent()
        assertEquals(date, model.state.value.date)
    }

    @Test fun aSessionJumpSupersedesAStillLoadingTodayAndExpiresIfTheUserMovesOn() = runTest {
        val model = dayModel()
        val date = LocalDate.parse("2026-11-03")
        model.start()
        model.openAppActivity(date, 120, reviewGap = true)
        runCurrent()
        assertEquals(date, model.state.value.date)
        model.goToDate(date.plusDays(1))
        runCurrent()
        model.consumeAppActivityRequest()
        assertNull(model.state.value.appActivityRequest)
        assertFalse(model.state.value.sheetOpen)
        assertNull(model.state.value.message)
    }

    @Test fun reminderTodayRequestReplacesPreviouslySelectedDayWithServerToday() = runTest {
        val model = dayModel()
        model.goToDate(LocalDate.parse("2026-11-01")); runCurrent()
        model.openToday(); runCurrent()
        assertEquals(LocalDate.parse("2026-11-06"), model.state.value.date)
        assertEquals(LocalDate.parse("2026-11-06"), model.state.value.today)
        assertEquals(LocalDate.parse("2026-11-06"), model.state.value.day?.date)
    }
}
