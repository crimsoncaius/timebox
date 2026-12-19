package com.timebox.android.ui.planning

import com.timebox.android.data.ApiError
import com.timebox.android.data.ApiErrorException
import com.timebox.android.data.BattleTask
import com.timebox.android.data.Day
import com.timebox.android.data.Lane
import com.timebox.android.data.PlanningCommitPlacement
import com.timebox.android.data.TimeBlock
import com.timebox.android.ui.battleplan.task
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.LocalDate

class PlanningSessionTest {
    @Test
    fun `Active is suggested and To Do remains searchable without an explicit queue flag`() {
        val active = task(1).copy(status = com.timebox.android.data.TaskStatus.InProgress)
        val candidates = listOf(active, task(2), active.copy(id = 3, isBlocked = true),
            active.copy(id = 4, status = com.timebox.android.data.TaskStatus.Completed)).planningCandidates()
        assertEquals(listOf(1, 2), candidates.map { it.id })
        assertEquals(listOf(active), candidates.filter { it.suggestedForPlanning })
    }

    @Test
    fun `queue load flattens Ready to Plan session Tasks and keeps failure retryable`() = runTest {
        val nested = task(2, ready = true)
        val transport = InMemoryPlanningSessionTransport(
            readyTasks = listOf(task(1, sessionTasks = listOf(nested)), task(3, ready = true)),
        )
        val session = PlanningSession(transport)

        session.refreshQueue()

        assertEquals(listOf(2, 3), session.state.value.readyTasks.map { it.id })
        assertFalse(session.state.value.queueLoading)
        assertNull(session.state.value.queueError)

        transport.loadFailure = ApiErrorException(ApiError("Offline"))
        session.refreshQueue()

        assertEquals(listOf(2, 3), session.state.value.readyTasks.map { it.id })
        assertEquals("Offline", session.state.value.queueError)
        assertFalse(session.state.value.queueLoading)
    }

    @Test
    fun `drafting owns block and session overlap policy`() = runTest {
        val transport = InMemoryPlanningSessionTransport(
            readyTasks = listOf(task(1, ready = true), task(2, ready = true)),
        )
        val session = PlanningSession(transport)
        val day = day(blocks = arrayOf(block(41, 10 * 60, 11 * 60)))
        session.refreshQueue()
        session.begin()

        assertEquals(PlanningEditResult.Accepted, session.place(1, day, 10 * 60))
        assertEquals(570, session.state.value.drafts.getValue(1).startMinute)
        assertNull(session.state.value.selectedTaskId)
        assertEquals(PlanningEditResult.Accepted, session.place(2, day, 10 * 60 + 30))
        assertEquals(660, session.state.value.drafts.getValue(2).startMinute)
        assertEquals(
            PlanningEditResult.Rejected("That time is already planned"),
            session.update(2, 10 * 60, 11 * 60),
        )
        session.returnTask(1)
        assertEquals(setOf(2), session.state.value.drafts.keys)
        assertEquals(PlanningEditResult.Accepted, session.update(2, 9 * 60, 10 * 60))
    }

    @Test
    fun `tap rejects a full day and preserves selection`() = runTest {
        val session = PlanningSession(InMemoryPlanningSessionTransport(listOf(task(1, ready = true))))
        session.refreshQueue()
        session.begin()
        session.toggleSelection(1)
        val occupied = day(blocks = arrayOf(block(99, 0, 1440)))
        assertEquals(PlanningEditResult.Rejected("No available space in this day"),
            session.place(1, occupied, 600))
        assertTrue(session.state.value.drafts.isEmpty())
        assertEquals(1, session.state.value.selectedTaskId)
        assertEquals(PlanningEditResult.Accepted, session.place(1, day(blocks = arrayOf(block(99, 0, 631))), 600))
        assertEquals(631, session.state.value.drafts.getValue(1).startMinute)
    }

    @Test
    fun `pending Ready to Plan addition is visible but cannot be selected or planned`() = runTest {
        val session = PlanningSession(InMemoryPlanningSessionTransport(listOf(task(7, ready = false))))
        val pendingAddition = task(7, ready = true).copy(readinessPending = true)
        session.refreshQueue()
        session.begin()

        session.applyReadinessProjection { tasks ->
            tasks.map { task -> if (task.id == pendingAddition.id) pendingAddition else task }
        }
        session.toggleSelection(7)

        assertEquals(listOf(7), session.state.value.readyTasks.map { it.id })
        assertNull(session.state.value.selectedTaskId)
        assertEquals(
            PlanningEditResult.Rejected("That Task is still saving"),
            session.place(7, day(), 9 * 60),
        )
    }

    @Test
    fun `blocking clears matching selection and unsubmitted planning draft`() = runTest {
        val session = PlanningSession(InMemoryPlanningSessionTransport(listOf(task(8, ready = true))))
        session.refreshQueue()
        session.begin()
        session.toggleSelection(8)
        assertEquals(8, session.state.value.selectedTaskId)

        session.applyReadinessProjection { tasks ->
            tasks.map { task -> if (task.id == 8) task.copy(isBlocked = true) else task }
        }

        assertNull(session.state.value.selectedTaskId)
        session.applyReadinessProjection { tasks ->
            tasks.map { task -> if (task.id == 8) task.copy(isBlocked = false) else task }
        }
        assertEquals(PlanningEditResult.Accepted, session.place(8, day(), 9 * 60))

        session.applyReadinessProjection { tasks ->
            tasks.map { task -> if (task.id == 8) task.copy(isBlocked = true) else task }
        }

        assertTrue(session.state.value.drafts.isEmpty())
        assertTrue(session.state.value.readyTasks.isEmpty())
    }

    @Test
    fun `drag release rejects a previewed range that became occupied`() = runTest {
        val session = PlanningSession(InMemoryPlanningSessionTransport(listOf(task(1, ready = true), task(2, ready = true))))
        session.refreshQueue()
        session.begin()
        val originalDay = day()
        session.place(1, originalDay, 540)

        // A saved Planned Block arrives after the UI showed 10:00 as available.
        val refreshedDay = day(blocks = arrayOf(block(99, 600, 630)))
        val rejected = PlanningEditResult.Rejected("That time is no longer available")
        assertEquals(rejected, session.drop(1, refreshedDay, 600, 630))
        assertEquals(540, session.state.value.drafts.getValue(1).startMinute)
        assertEquals(rejected, session.drop(2, refreshedDay, 600, 630))
        assertFalse(2 in session.state.value.drafts)
        assertEquals(PlanningEditResult.Accepted, session.drop(1, refreshedDay, 630, 660))
        assertEquals(630, session.state.value.drafts.getValue(1).startMinute)
    }

    @Test
    fun `resize validates fresh saved blocks and preserves the original draft on conflict`() = runTest {
        val session = PlanningSession(InMemoryPlanningSessionTransport(listOf(task(1, ready = true))))
        session.refreshQueue()
        session.begin()
        session.place(1, day(), 540)
        val refreshed = day(blocks = arrayOf(block(99, 587, 630)))
        assertEquals(PlanningEditResult.Rejected("That time is already planned"),
            session.update(1, 540, 600, refreshed))
        assertEquals(570, session.state.value.drafts.getValue(1).endMinute)
        assertEquals(PlanningEditResult.Accepted, session.update(1, 540, 587, refreshed))
    }

    @Test
    fun `cancel discards the whole session but preserves the reusable queue`() = runTest {
        val transport = InMemoryPlanningSessionTransport(listOf(task(1, ready = true)))
        val session = PlanningSession(transport)
        val day = day()
        session.refreshQueue()
        session.begin()
        session.toggleSelection(1)
        assertEquals(1, session.state.value.selectedTaskId)
        session.toggleSelection(1)
        assertNull(session.state.value.selectedTaskId)
        session.toggleSelection(1)
        session.place(1, day, 9 * 60)

        session.cancel()

        assertFalse(session.state.value.active)
        assertTrue(session.state.value.drafts.isEmpty())
        assertNull(session.state.value.selectedTaskId)
        assertEquals(listOf(1), session.state.value.readyTasks.map { it.id })
    }

    @Test
    fun `successful commit is one atomic transport call and refreshes the queue`() = runTest {
        val transport = InMemoryPlanningSessionTransport(
            readyTasks = listOf(task(1, ready = true), task(2, ready = true)),
        )
        val session = PlanningSession(transport)
        val today = day()
        val tomorrow = day(today.date.plusDays(1))
        transport.committedDays = listOf(today, tomorrow)
        session.refreshQueue()
        session.begin()
        session.place(1, today, 9 * 60)
        session.place(2, tomorrow, 9 * 60)

        val outcome = session.commit()

        assertTrue(outcome is PlanningCommitOutcome.Saved)
        assertEquals(
            listOf(
                PlanningCommitPlacement(today.date, 1, 9 * 60, 9 * 60 + 30),
                PlanningCommitPlacement(tomorrow.date, 2, 9 * 60, 9 * 60 + 30),
            ),
            transport.commits.single(),
        )
        assertEquals(listOf("load", "commit", "load"), transport.calls)
        assertFalse(session.state.value.active)
        assertFalse(session.state.value.saving)
        assertTrue(session.state.value.drafts.isEmpty())
        assertTrue(session.state.value.readyTasks.isEmpty())
    }

    @Test
    fun `failed commit preserves drafts and can be retried without rebuilding the session`() = runTest {
        val transport = InMemoryPlanningSessionTransport(listOf(task(1, ready = true)))
        val session = PlanningSession(transport)
        val day = day()
        session.refreshQueue()
        session.begin()
        session.place(1, day, 9 * 60)
        transport.commitFailure = ApiErrorException(ApiError("Plan could not be saved"))

        val failed = session.commit()

        assertEquals(PlanningCommitOutcome.Failed("Plan could not be saved"), failed)
        assertTrue(session.state.value.active)
        assertEquals(setOf(1), session.state.value.drafts.keys)
        assertEquals("Plan could not be saved", session.state.value.failure)
        assertFalse(session.state.value.saving)

        transport.commitFailure = null
        transport.committedDays = listOf(day)
        assertTrue(session.commit() is PlanningCommitOutcome.Saved)
        assertFalse(session.state.value.active)
        assertTrue(session.state.value.drafts.isEmpty())
    }
}

private class InMemoryPlanningSessionTransport(
    var readyTasks: List<BattleTask>,
) : PlanningSessionTransport {
    val calls = mutableListOf<String>()
    val commits = mutableListOf<List<PlanningCommitPlacement>>()
    var loadFailure: Throwable? = null
    var commitFailure: Throwable? = null
    var committedDays: List<Day> = emptyList()

    override suspend fun loadScopedTasks(planningDate: LocalDate?): Result<List<BattleTask>> {
        calls += "load"
        return loadFailure?.let(Result.Companion::failure) ?: Result.success(readyTasks)
    }

    override suspend fun commit(placements: List<PlanningCommitPlacement>): Result<List<Day>> {
        calls += "commit"
        commits += placements
        commitFailure?.let { return Result.failure(it) }
        val planned = placements.mapTo(mutableSetOf()) { it.taskId }
        readyTasks = readyTasks.filterNot { it.id in planned }
        return Result.success(committedDays)
    }
}

private fun day(
    date: LocalDate = LocalDate.of(2026, 8, 31),
    blocks: Array<out TimeBlock> = emptyArray(),
) = Day(
    date = date,
    blocks = blocks.toList(),
    timezone = "Asia/Singapore",
    today = LocalDate.of(2026, 8, 31),
    elapsedRealtime = { 0L }, serverNowMinute = 9 * 60,
)

private fun block(id: Int, start: Int, end: Int) = TimeBlock(
    id = id,
    lane = Lane.Planned,
    taskTypeId = 1,
    taskTypeName = "work",
    taskId = null,
    task = null,
    note = null,
    plannedBlockId = null,
    startMinute = start,
    endMinute = end,
)
