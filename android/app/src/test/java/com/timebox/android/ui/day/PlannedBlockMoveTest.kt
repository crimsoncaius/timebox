package com.timebox.android.ui.day

import com.timebox.android.data.*
import com.timebox.android.data.remote.*
import com.timebox.android.ui.planning.*
import com.timebox.android.ui.readiness.*
import com.timebox.android.ui.taskcompletion.*
import java.lang.reflect.Proxy
import java.time.Instant
import java.time.LocalDate
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.test.*
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.*
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class PlannedBlockMoveTest {
    private val friday = LocalDate.parse("2026-12-18")
    private val saturday = friday.plusDays(1)
    private val meta = DayMetaDto("Asia/Singapore", "2026-12-18", "2026-12-18T01:00:00Z")

    /** A Singapore plan: [start] and [end] are minutes on Friday's grid, with the instants a Day read carries. */
    private fun plan(start: Int, end: Int) = TimeBlock(
        id = 8, lane = Lane.Planned, taskTypeId = 1, taskTypeName = "Writing", taskId = null, task = null,
        note = null, plannedBlockId = null, startMinute = start, endMinute = end,
        planStartAt = Instant.parse("2026-12-17T16:00:00Z").plusSeconds(start * 60L),
        planEndAt = Instant.parse("2026-12-17T16:00:00Z").plusSeconds(end * 60L),
    )

    private fun dto(date: LocalDate, start: Int, end: Int, startAt: String, endAt: String) = DayDto(
        date = date.toString(), meta = meta, timeBlocks = listOf(TimeBlockDto(
            id = 8, lane = "planned", taskTypeId = 1, taskType = TaskTypeDto(1, "Writing"),
            startMinute = start, endMinute = end, startAt = startAt, endAt = endAt,
        )),
    )

    private class Patch(val date: String, val id: Int, val body: JsonObject)

    private fun TestScope.model(block: TimeBlock = plan(1320, 1380), onPatch: (Patch) -> DayDto, onRead: (String) -> DayDto): Pair<DayViewModel, MutableStateFlow<DayUiState>> {
        val api = Proxy.newProxyInstance(TimeboxApi::class.java.classLoader, arrayOf(TimeboxApi::class.java)) { _, method, args ->
            when (method.name) {
                "patchBlock" -> onPatch(Patch(args!![0] as String, args[1] as Int, args[2] as JsonObject))
                "getDay" -> onRead(args!![0] as String)
                else -> error("Unused ${method.name}")
            }
        } as TimeboxApi
        val repository = TimeboxRepository(api, ioDispatcher = StandardTestDispatcher(testScheduler), dayElapsedRealtime = { 0L })
        val readiness = ReadyToPlanCoordinator(object : ReadyToPlanTransport {
            override suspend fun setReady(taskId: Int, ready: Boolean) = error("Unused")
        }, backgroundScope)
        val model = DayViewModel(repository, TaskCompletion(RepositoryTaskCompletionTransport(repository)),
            PlanningSession(RepositoryPlanningSessionTransport(repository, readiness)),
            injectedScope = backgroundScope, readinessCoordinator = readiness)
        @Suppress("UNCHECKED_CAST")
        val state = DayViewModel::class.java.getDeclaredField("_state").apply { isAccessible = true }.get(model) as MutableStateFlow<DayUiState>
        fun day(date: LocalDate, vararg blocks: TimeBlock) = Day(date, blocks.toList(), timezone = "Asia/Singapore",
            today = friday, serverNowMinute = 540, elapsedRealtime = { 0L })
        state.value = DayUiState(date = friday, pages = mapOf(
            friday to DayPageState(day = day(friday, block)),
            saturday to DayPageState(day = day(saturday)),
        ))
        return model to state
    }

    private fun DayUiState.card(date: LocalDate) = page(date).day?.blocks?.singleOrNull { it.id == 8 }?.let { it.startMinute to it.endMinute }

    @Test
    fun futureGooglePlanSavesOnlyLocalEditsAndBecomesRecordableAfterStart() = runTest {
        val source = GoogleBlockDto("fixture", url = "https://example.invalid/event")
        val event = plan(750, 900).copy(name = "Studio session", googleCalendar = source)
        val saved = dto(friday, 750, 900, event.planStartAt.toString(), event.planEndAt.toString())
        var patch: Patch? = null
        val (model, state) = model(event, onPatch = {
            patch = it
            saved.copy(timeBlocks = listOf(saved.timeBlocks.single().copy(
                googleCalendar = source, name = event.name, note = "Bring sketches",
                taskTypeId = 2, taskType = TaskTypeDto(2, "Design"),
            )))
        }, onRead = { error("No extra read expected") })
        val ref = BlockRef(friday, event.id)
        model.selectBlock(ref)
        val start = checkNotNull(event.planStartAt)
        assertFalse(plannedRecordingState(event, state.value.sheetDay, start.minusSeconds(60)).available)
        model.chooseTaskType(TaskType(2, "Design", 0))
        model.onNoteChange("Bring sketches")
        model.saveSelected()
        runCurrent()

        val body = checkNotNull(patch).body
        assertEquals(setOf("task_type_id", "note"), body.keys)
        assertEquals("2", body.getValue("task_type_id").jsonPrimitive.content)
        assertEquals("Bring sketches", body.getValue("note").jsonPrimitive.content)
        assertNull(state.value.selected)
        model.selectBlock(ref)
        val reopened = checkNotNull(state.value.selectedBlock)
        assertEquals(source, reopened.googleCalendar)
        assertEquals(event.name, reopened.name)
        assertEquals(2, reopened.taskTypeId)
        assertEquals("Bring sketches", state.value.noteInput)
        assertTrue(plannedRecordingState(reopened, state.value.sheetDay, start.plusSeconds(60)).available)
    }

    @Test
    fun aMoveAcrossMidnightSavesOneExactIntervalAndShowsTheBlockOnBothDates() = runTest {
        var patch: Patch? = null
        val reads = mutableListOf<String>()
        val (model, state) = model(
            onPatch = { patch = it; dto(friday, 1410, 1440, "2026-12-18T15:30:00Z", "2026-12-18T16:30:00Z") },
            onRead = { reads += it; dto(saturday, 0, 30, "2026-12-18T15:30:00Z", "2026-12-18T16:30:00Z") },
        )
        model.moveBlock(BlockRef(friday, 8), ColumnSpan(columnMinute(friday, 1410), columnMinute(saturday, 30)))
        assertEquals(1410 to 1440, state.value.card(friday))
        assertEquals(0 to 30, state.value.card(saturday))

        runCurrent()
        val sent = checkNotNull(patch)
        assertEquals("2026-12-18", sent.date)
        assertEquals(8, sent.id)
        assertEquals(setOf("start_at", "end_at"), sent.body.keys)
        assertEquals(Instant.parse("2026-12-18T15:30:00Z"), Instant.parse(sent.body.getValue("start_at").jsonPrimitive.content))
        assertEquals(Instant.parse("2026-12-18T16:30:00Z"), Instant.parse(sent.body.getValue("end_at").jsonPrimitive.content))
        // Without a planner store, the other date is read again from the server.
        assertEquals(listOf("2026-12-19"), reads)
        assertEquals(Instant.parse("2026-12-18T15:30:00Z"), state.value.page(saturday).day?.blocks?.single()?.planStartAt)
        assertFalse(state.value.saving)
    }

    @Test
    fun aMoveThatStaysOnItsDateKeepsTheGridPatch() = runTest {
        var patch: Patch? = null
        val (model, _) = model(
            onPatch = { patch = it; dto(friday, 600, 660, "2026-12-18T02:00:00Z", "2026-12-18T03:00:00Z") },
            onRead = { error("No other date is touched") },
        )
        model.moveBlock(BlockRef(friday, 8), ColumnSpan(columnMinute(friday, 1260), columnMinute(friday, 1320)))
        runCurrent()
        val body = checkNotNull(patch).body
        assertEquals(setOf("start_minute", "end_minute"), body.keys)
        assertEquals(listOf("1260", "1320"), listOf(body.getValue("start_minute").jsonPrimitive.content, body.getValue("end_minute").jsonPrimitive.content))
    }

    @Test
    fun aRefusedExactSavePutsTheBlockBackOnEveryDate() = runTest {
        val (model, state) = model(
            onPatch = { error("Offline") },
            onRead = { error("Offline") },
        )
        model.moveBlock(BlockRef(friday, 8), ColumnSpan(columnMinute(friday, 1410), columnMinute(saturday, 30)))
        runCurrent()
        assertEquals(1320 to 1380, state.value.card(friday))
        assertNull(state.value.card(saturday))
        assertNotNull(state.value.message)
        assertFalse(state.value.saving)
    }

    @Test
    fun aSpanOverAnotherPlanIsRefusedBeforeSaving() = runTest {
        val (model, state) = model(onPatch = { error("Must not save") }, onRead = { dto(friday, 1320, 1380, "2026-12-18T14:00:00Z", "2026-12-18T15:00:00Z") })
        state.value = state.value.copy(pages = state.value.pages + (saturday to DayPageState(day = Day(saturday,
            listOf(plan(0, 60).copy(id = 9, startMinute = 0, endMinute = 60, planStartAt = Instant.parse("2026-12-18T16:00:00Z"), planEndAt = Instant.parse("2026-12-18T17:00:00Z"))),
            timezone = "Asia/Singapore", today = friday, serverNowMinute = 540, elapsedRealtime = { 0L }))))
        model.moveBlock(BlockRef(friday, 8), ColumnSpan(columnMinute(friday, 1410), columnMinute(saturday, 30)))
        runCurrent()
        assertEquals("That time is no longer available", state.value.message)
        assertEquals(1320 to 1380, state.value.card(friday))
    }
}
