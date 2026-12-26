package com.timebox.android.data

import androidx.lifecycle.viewModelScope
import com.timebox.android.data.remote.BattlePlanReceiptDto
import com.timebox.android.data.remote.BattlePlanSnapshotDto
import com.timebox.android.data.remote.BattleTaskDto
import com.timebox.android.data.remote.BattleTaskListDto
import com.timebox.android.data.remote.DayDto
import com.timebox.android.data.remote.DayMetaDto
import com.timebox.android.data.remote.PlannerDeltaDto
import com.timebox.android.data.remote.ProjectDto
import com.timebox.android.data.remote.SubtaskDto
import com.timebox.android.data.remote.TimeboxApi
import com.timebox.android.ui.battleplan.TaskDetailViewModel
import com.timebox.android.ui.day.DayViewModel
import com.timebox.android.ui.planning.PlanningSession
import com.timebox.android.ui.planning.RepositoryPlanningSessionTransport
import com.timebox.android.ui.readiness.ReadyToPlanCoordinator
import com.timebox.android.ui.readiness.ReadyToPlanTransport
import java.time.LocalDate
import com.timebox.android.ui.taskcompletion.RepositoryTaskCompletionTransport
import com.timebox.android.ui.taskcompletion.TaskCompletion
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.longOrNull
import kotlinx.serialization.json.put
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import retrofit2.HttpException
import retrofit2.Response
import java.io.IOException
import java.lang.reflect.Proxy
import java.time.Instant
import java.util.UUID
import javax.crypto.KeyGenerator

@OptIn(ExperimentalCoroutinesApi::class)
class BattlePlanSyncTest {
    @Test fun `scrolling tomorrow and back needs no loading frame or day request`() = runTest {
        val meta = DayMetaDto("UTC", "2026-12-07", at.toString())
        val today = LocalDate.parse(meta.today)
        val server = Server()
        server.days = (-1L..6L).map {
            DayDto(date = today.plusDays(it).toString(), timeBlocks = emptyList(), meta = meta)
        }
        server.remoteTask(1, "Original")
        val sync = sync(server)
        val repository = TimeboxRepository(unusedApi(), StandardTestDispatcher(testScheduler), dayElapsedRealtime = { 0L })
        repository.battlePlanSync = sync
        val coordinator = ReadyToPlanCoordinator(object : ReadyToPlanTransport {
            override suspend fun setReady(taskId: Int, ready: Boolean) = error("Unused")
        }, backgroundScope)
        val model = DayViewModel(repository, TaskCompletion(RepositoryTaskCompletionTransport(repository)),
            PlanningSession(RepositoryPlanningSessionTransport(repository, coordinator)), injectedScope = backgroundScope,
            readinessCoordinator = coordinator)
        backgroundScope.launch { sync.foreground(MutableStateFlow(true)) }
        runCurrent()
        model.load(today)
        for (date in listOf(today.plusDays(1), today)) {
            assertEquals(date, model.state.value.page(date).day?.date)
            model.showDate(date)
            assertFalse(model.state.value.loading)
            assertEquals(date, model.state.value.day?.date)
            assertEquals(today.plusDays(2), model.state.value.page(today.plusDays(2)).day?.date)
        }
        assertNull(model.state.value.page(today.minusDays(2)).day)
        runCurrent()
    }

    @Test fun retryHidesOnlyTheReadFailure() {
        val failed = BattlePlanSyncHealth(readError = true)
        assertTrue(failed.message != null)
        val retry = failed.copy(retryingRead = true)
        assertNull(retry.message)
        assertEquals(BattlePlanSyncHealth(sendError = true).message, retry.copy(sendError = true).message)
        assertEquals(BattlePlanSyncHealth(storageError = true).message, retry.copy(storageError = true).message)
    }

    private val at = Instant.parse("2026-12-07T10:00:00Z")
    private val alice = UUID.randomUUID()
    private val files = mutableMapOf<String, ByteArray>()
    private val key = KeyGenerator.getInstance("AES").apply { init(256) }.generateKey()
    private val fileAccesses = mutableListOf<String>()
    private var failWrite = false
    private var failWriteFor: String? = null

    @Test fun `appending a rename matches a complete replay for existing local and mapped rows`() {
        val server = Server()
        (1..3).forEach { server.remoteTask(it, "Task $it") }
        val tasks = BattleTaskListDto(server.tasks.values.toList(), "UTC", at.toString())
        val initial = BattlePlanDiskState(revision = 3, tasks = tasks, capturedAt = at.toString())
        val create = BattlePlanRecord("create", -1, "Local", null, at.toString())
        for ((before, id) in listOf(
            initial to 1,
            initial.copy(operations = listOf(create)) to -1,
            initial.copy(localIds = mapOf(-1 to 1)) to -1,
        )) {
            val view = before.project(at)
            val rename = BattlePlanRecord("rename", id, "Changed", "Observed", at.toString())
            val next = before.copy(operations = before.operations + rename, acceptedRename = rename.operationId)
            val actual = view.withRename(next, rename, at.plusSeconds(1))
            assertEquals(next.project(at.plusSeconds(1)), actual)
            assertTrue(view.tasks!!.items.last { it.id == 3 } === actual.tasks!!.items.last { it.id == 3 })
        }
    }

    @Test fun `delta replaces changed rows and uses authoritative membership before projecting queued work`() {
        val server = Server()
        (1..3).forEach { server.remoteTask(it, "Task $it") }
        val list = BattleTaskListDto(server.tasks.values.toList(), "UTC", at.toString())
        val meta = DayMetaDto("UTC", "2026-12-11", at.toString())
        val days = (10..17).map { DayDto(date = "2026-12-$it", timeBlocks = emptyList(), meta = meta) }
        val local = BattlePlanDiskState(revision = 5, tasks = list, days = days, capturedAt = at.toString(),
            recurring = days.associate { it.date to emptyList<BattleTaskDto>() },
            operations = listOf(BattlePlanRecord("rename", 3, "Local", "Task 3", at.toString())))
        val now = at.plusSeconds(1).toString()
        val patch = PlannerDeltaDto("base", 5, listOf(3, 2, 4), days.associate { it.date to now })
        val changed = list.items.first().copy(id = 2, title = "Changed")
        val reply = BattlePlanSnapshotDto(7, list.copy(items = listOf(changed, changed.copy(id = 4))),
            emptyList(), emptyList(), emptyList(), days = listOf(days.first().copy(id = 10)),
            recurring = mapOf(days.first().date to listOf(changed)), delta = patch, token = "new")
        val merged = reply.expand(local, "base")
        assertEquals(listOf(3, 2, 4), merged.tasks!!.items.map { it.id })
        assertEquals("Task 3", merged.tasks.items.first().title)
        assertEquals("Local", local.copy(tasks = merged.tasks).project(at).tasks!!.items.first().title)
        assertEquals(10, merged.days.first().id)
        assertEquals(now, merged.days.last().meta.serverNowIso)
        assertEquals(8, merged.recurring.size)
        assertEquals(changed, merged.recurring.getValue(days.first().date).single())
        assertTrue(runCatching { reply.expand(local, "other") }.isFailure)
        assertTrue(runCatching { reply.expand(local.copy(revision = 6), "base") }.isFailure)
        for (ids in listOf(listOf(2, 2, 4), listOf(4, 9, 2))) {
            assertTrue(runCatching { reply.copy(delta = patch.copy(taskIds = ids)).expand(local, "base") }.isFailure)
        }
        assertTrue(runCatching { reply.copy(recurring = emptyMap()).expand(local, "base") }.isFailure)
    }

    @Test fun `reuse only unchanged confirmed rows and reapply aliases and project changes`() {
        val time = at.toString()
        val project = ProjectDto(7, "First", time, time)
        val server = Server()
        server.remoteTask(1, "One")
        server.remoteTask(2, "Two")
        val one = server.tasks.getValue(1).copy(projectId = 7, project = project)
        val two = server.tasks.getValue(2)
        val list = BattleTaskListDto(listOf(one, two), "UTC", time)
        val initial = BattlePlanDiskState(tasks = list, projects = listOf(project), capturedAt = time)
        val first = initial.project(at)
        val pending = initial.copy(
            localIds = mapOf(-1 to 1),
            operations = listOf(BattlePlanRecord("rename", -1, "Draft", "One", time)),
        )
        val overlay = pending.project(at, initial, first)
        assertTrue(first.confirmed === overlay.confirmed)
        assertTrue(overlay.tasks!!.items.last() === first.confirmed.last())
        assertEquals("Draft", overlay.tasks.items.first().title)
        assertEquals("One", overlay.confirmed.first().title)
        val child = SubtaskDto(3, 2, "Child", false, false, 0, time, time)
        val next = pending.copy(
            tasks = list.copy(items = listOf(one.copy(), two.copy(subtasks = listOf(child)))),
            projects = listOf(project.copy(name = "Second")),
            operations = emptyList(),
        )
        val updated = next.project(at, pending, overlay)
        assertTrue(first.confirmed.first() === updated.confirmed.first())
        assertEquals("Child", updated.confirmed.last().subtasks.single().title)
        val visible = updated.tasks!!.items.first()
        assertEquals("One", visible.title)
        assertEquals("Second", visible.project?.name)
        assertEquals(-1, visible.navigationId)
        assertEquals(next.project(at), updated)
        val reordered = next.copy(tasks = list.copy(items = listOf(two, one)))
        assertEquals(reordered.project(at), reordered.project(at, next, updated))
    }

    @Test fun `resume and restart probe a recent window and reconcile a burst of titles once`() = runTest {
        val server = Server()
        val meta = DayMetaDto("UTC", "2026-12-07", at.toString())
        server.days = listOf(DayDto(date = meta.today, timeBlocks = emptyList(), meta = meta))
        server.remoteTask(1, "Original")
        val sync = sync(server)
        val resumed = MutableStateFlow(true)
        val running = backgroundScope.launch { sync.foreground(resumed) }
        runCurrent()
        resumed.value = false
        runCurrent()
        resumed.value = true
        runCurrent()
        assertEquals(listOf(null, 1L), server.checkpoints)
        sync.renameOnlyRow("Second")
        runCurrent()
        sync.renameOnlyRow("Third")
        runCurrent()
        assertEquals("Third", server.tasks.getValue(1).title)
        assertEquals(2, sync.view.value.pending)
        advanceTimeBy(401)
        assertEquals(0, sync.view.value.pending)
        assertEquals(listOf(null, 1L, 1L), server.checkpoints)
        running.cancel()
        val restarted = sync(server)
        restarted.restore().getOrThrow()
        assertEquals("Third", restarted.row().title)
        assertEquals(3, server.checkpoints.size)
        backgroundScope.launch { restarted.foreground() }
        runCurrent()
        assertEquals(3L, server.checkpoints.last())
        assertEquals("Third", restarted.row().title)
        assertTrue(meta.today in restarted.view.value.days)
    }

    @Test fun `reopen and undo advance the next completion even before upload`() = runTest {
        val server = Server()
        val meta = DayMetaDto("UTC", "2026-12-07", at.toString())
        server.days = listOf(DayDto(date = meta.today, timeBlocks = emptyList(), meta = meta))
        server.remoteTask(1, "Draft")
        server.tasks[1] = server.tasks.getValue(1).copy(completionGeneration = 3)
        val sync = sync(server)
        val foreground = backgroundScope.launch { sync.foreground() }
        runCurrent()
        foreground.cancel()
        val data = buildJsonObject { put("captured_at", at.toString()) }
        val operation = UUID.randomUUID().toString()
        sync.action("complete", data, 1).getOrThrow()
        sync.action("reopen", JsonObject(emptyMap()), 1).getOrThrow()
        sync.action("complete", data, 1, operation = operation).getOrThrow()
        sync.action("undo", buildJsonObject { put("operation", operation); put("previous", "open") }, 1).getOrThrow()
        sync.action("complete", data, 1).getOrThrow()
        val disk = Json.decodeFromString<BattlePlanDiskState>(checkNotNull(storage(alice).battlePlan.load()))
        assertEquals(listOf(3, 3, 4, null, 5), disk.operations.map {
            it.action?.get("expected")?.jsonObject?.number("completion_generation")
        })
        assertEquals(3, disk.tasks!!.items.single().completionGeneration)

        // Restart over a new server window. A conflict must retain the original
        // command for review and uncover the newly scheduled reminder.
        val reminder = at.plusSeconds(3600)
        server.tasks[1] = server.tasks.getValue(1).copy(completionGeneration = 4, reminderAt = reminder.toString())
        server.revision++
        server.beforeCommand = { throw httpFailure(409) }
        val restarted = sync(server)
        backgroundScope.launch { restarted.foreground() }
        runCurrent()
        assertEquals(3, server.commands.single().getValue("expected").jsonObject.number("completion_generation"))
        assertEquals(TaskStatus.Open, restarted.row().status)
        assertEquals(reminder, restarted.row().reminderAt)
        val review = restarted.view.value.conflicts.single().title
        assertTrue(review.startsWith("Draft\nYour change: Complete Task · To Do → Done\nIn Tasks: To Do"))
        assertEquals(0, restarted.view.value.pending)
    }

    @Test fun `Undo is not queued after the Task was reopened`() = runTest {
        val server = Server()
        val meta = DayMetaDto("UTC", "2026-12-07", at.toString())
        server.days = listOf(DayDto(date = meta.today, timeBlocks = emptyList(), meta = meta))
        server.remoteTask(1, "Draft")
        val sync = sync(server)
        val foreground = backgroundScope.launch { sync.foreground() }
        runCurrent()
        foreground.cancel()
        val operation = UUID.randomUUID().toString()
        sync.action("complete", buildJsonObject { put("captured_at", at.toString()) }, 1, operation = operation).getOrThrow()
        sync.action("reopen", JsonObject(emptyMap()), 1).getOrThrow()
        val undo = sync.action("undo", buildJsonObject { put("operation", operation); put("previous", "open") }, 1)
        assertEquals("This Task is no longer completed.", undo.exceptionOrNull()?.message)
        assertEquals(2, sync.view.value.pending)
    }

    @Test fun `queued Focus check keeps the title seen and a remote rename needs review`() = runTest {
        val server = Server()
        val meta = DayMetaDto("UTC", "2026-12-07", at.toString())
        server.days = listOf(DayDto(date = meta.today, timeBlocks = emptyList(), meta = meta))
        fun child(title: String) = SubtaskDto(19, 1, title, false, false, 0, at.toString(), at.toString())
        server.remoteTask(1, "Draft quote")
        server.tasks[1] = server.tasks.getValue(1).copy(subtasks = listOf(child("Check brief")))
        val sync = sync(server)
        val foreground = backgroundScope.launch { sync.foreground() }
        runCurrent()
        foreground.cancel()
        val checked = buildJsonObject { put("checked", true) }
        val stale = sync.action("check", checked, 19, expectedTitle = "Old label")
        assertEquals(SubtaskChangedMessage, stale.exceptionOrNull()?.message)
        assertEquals(0, sync.view.value.pending)
        sync.action("check", checked, 19, expectedTitle = "Check brief").getOrThrow()
        assertTrue(sync.row().subtasks.single().checked)
        // Task detail checks keep the original request.
        sync.action("check", buildJsonObject { put("checked", false) }, 19).getOrThrow()
        val disk = Json.decodeFromString<BattlePlanDiskState>(checkNotNull(storage(alice).battlePlan.load()))
        val expected = disk.operations.map { it.action!!.getValue("expected").jsonObject }
        assertEquals("Check brief", expected.first().text("title"))
        assertEquals(setOf("checked"), expected.last().keys)

        server.tasks[1] = server.tasks.getValue(1).copy(subtasks = listOf(child("Send signed quote")))
        server.revision++
        server.beforeCommand = { throw httpFailure(409) }
        val restarted = sync(server)
        backgroundScope.launch { restarted.foreground() }
        runCurrent()
        assertEquals("Check brief", server.commands.first().getValue("expected").jsonObject.text("title"))
        assertFalse(restarted.row().subtasks.single().checked)
        assertEquals("Send signed quote", restarted.row().subtasks.single().title)
        assertEquals(19, restarted.view.value.conflicts.single().checkedSubtask)
    }

    @Test fun `unchanged snapshot can pause new writes and resume without dropping the queue`() = runTest {
        val server = Server()
        val sync = sync(server)
        backgroundScope.launch { sync.foreground() }
        runCurrent()
        server.admissions = false
        sync.requestSnapshot()
        runCurrent()
        assertTrue(sync.enqueueCreate("Paused").isFailure)
        assertTrue(server.commands.isEmpty())
        server.admissions = true
        sync.requestSnapshot()
        runCurrent()
        sync.enqueueCreate("Resumed").getOrThrow()
        runCurrent()
        assertEquals("Resumed", server.tasks.values.single().title)
    }

    @Test fun `echo before reply preserves one row and serializes consecutive names`() = runTest {
        val server = Server()
        val sync = sync(server)
        backgroundScope.launch { sync.foreground() }
        runCurrent()
        val releaseReply = CompletableDeferred<Unit>()
        server.afterCommit = { if (it.taskId() == null) releaseReply.await() }

        val id = sync.enqueueCreate("First").getOrThrow()
        sync.renameOnlyRow("Second")
        sync.renameOnlyRow("Third")
        runCurrent()
        assertEquals(listOf("First"), server.commands.map { it.text("title") })
        assertEquals("Third", sync.row().title)
        assertEquals(id, sync.row().id)

        advanceTimeBy(1_001)
        assertEquals(1, sync.view.value.tasks!!.items.size)
        assertEquals(id, sync.row().navigationId)
        assertEquals(1, sync.row().id)
        assertEquals("Third", sync.row().title)
        assertTrue(sync.blocksLegacy(listOf(1)))

        releaseReply.complete(Unit)
        runCurrent()
        assertEquals(listOf(null, 1, 1), server.commands.map { it.taskId() })
        assertEquals(listOf(null, "First", "Second"), server.commands.map { it.text("expected_title") })
        assertEquals("Third", server.tasks.values.single().title)
        advanceTimeBy(401)
        assertEquals(id, sync.row().navigationId)
        assertFalse(sync.blocksLegacy(listOf(1)))
    }

    @Test fun `pause retains a slow snapshot as the next base without starting another read`() = runTest {
        val server = Server()
        server.remoteTask(1, "Original")
        val meta = DayMetaDto("UTC", "2026-12-07", at.toString())
        server.days = listOf(DayDto(date = meta.today, timeBlocks = emptyList(), meta = meta))
        val reply = CompletableDeferred<Unit>()
        server.beforeSnapshot = { reply.await() }
        val sync = sync(server)
        val resumed = MutableStateFlow(true)
        backgroundScope.launch { sync.foreground(resumed) }
        runCurrent()
        resumed.value = false
        runCurrent()
        reply.complete(Unit)
        advanceTimeBy(3_001)
        assertEquals("Original", sync.row().title)
        assertEquals(1, server.requestedBases.size)
        resumed.value = true
        runCurrent()
        assertEquals(listOf(null, "base-1"), server.requestedBases)
    }

    @Test fun `pausing preserves a slow reply but starts no new work until resume`() = runTest {
        val server = Server()
        val sync = sync(server)
        val resumed = MutableStateFlow(false)
        backgroundScope.launch { sync.foreground(resumed) }
        runCurrent()
        assertTrue(server.checkpoints.isEmpty())
        resumed.value = true
        runCurrent()
        val reply = CompletableDeferred<Unit>()
        server.afterCommit = { reply.await() }
        sync.enqueueCreate("First").getOrThrow()
        sync.renameOnlyRow("Second")
        runCurrent()
        resumed.value = false
        runCurrent()
        reply.complete(Unit)
        advanceTimeBy(3_001)
        assertEquals(listOf("First"), server.commands.map { it.text("title") })
        assertEquals(1, server.checkpoints.size)
        assertEquals(setOf(1), sync.view.value.pendingTaskIds)
        resumed.value = true
        runCurrent()
        assertNull(server.checkpoints[1])
        assertEquals(listOf("First", "Second"), server.commands.map { it.text("title") })
        assertEquals(0, sync.view.value.pending)
    }

    @Test fun `relaunch in drain mode restores accepted drafts and reply before echo retains identity`() = runTest {
        val server = Server()
        val before = sync(server)
        val bootstrap = backgroundScope.launch { before.foreground() }
        runCurrent()
        bootstrap.cancel()
        val draftOperation = UUID.randomUUID().toString()
        val id = before.enqueueCreate("Original", draftOperation).getOrThrow()
        before.renameOnlyRow("Latest")
        assertTrue(server.commands.isEmpty())

        val serverSnapshot = CompletableDeferred<Unit>()
        server.beforeSnapshot = { serverSnapshot.await() }
        val after = sync(server, writes = false)
        backgroundScope.launch { after.foreground() }
        runCurrent()
        assertEquals(id, after.row().navigationId)
        assertEquals(id, after.row().id)
        assertEquals("Latest", after.row().title)
        assertEquals(listOf(null, 1), server.commands.map { it.taskId() })
        assertEquals("Latest", server.tasks.values.single().title)
        assertTrue(after.enqueueCreate("New draft").isFailure)
        assertEquals(id, after.enqueueCreate("Original", draftOperation).getOrThrow())

        serverSnapshot.complete(Unit)
        runCurrent()
        assertEquals(id, after.row().navigationId)
        assertEquals(1, after.row().id)
        assertEquals(0, after.view.value.pending)
        assertEquals(2, server.receipts.size)
    }

    @Test fun `lost reply retries frozen intent even when receipt has not arrived through snapshot`() = runTest {
        val server = Server()
        val sync = sync(server)
        backgroundScope.launch { sync.foreground() }
        runCurrent()
        val releaseSnapshot = CompletableDeferred<Unit>()
        server.beforeSnapshot = { releaseSnapshot.await() }
        server.afterCommit = { throw IOException("Connection closed after commit") }
        fileAccesses.clear()
        val id = sync.enqueueCreate("Once").getOrThrow()
        runCurrent()
        assertEquals(listOf("write battle-plan-sync-v1"), fileAccesses)
        advanceTimeBy(3_001)
        assertEquals(2, server.commands.size)
        assertEquals(server.commands[0], server.commands[1])
        assertTrue("task_id" in server.commands[0] && "expected_title" in server.commands[0])
        assertEquals(1, server.tasks.size)
        assertEquals(id, sync.row().navigationId)

        releaseSnapshot.complete(Unit)
        runCurrent()
        assertEquals(0, sync.view.value.pending)
        assertEquals(id, sync.row().navigationId)
        assertEquals("Once", sync.row().title)
    }

    @Test fun `a snapshot started before admission cannot show an uncorrelated create`() = runTest {
        val server = Server()
        val sync = sync(server)
        backgroundScope.launch { sync.foreground() }
        runCurrent()
        val first = CompletableDeferred<Unit>()
        val second = CompletableDeferred<Unit>()
        server.beforeSnapshot = { first.await() }
        sync.requestSnapshot()
        runCurrent()
        val reply = CompletableDeferred<Unit>()
        server.afterCommit = { reply.await() }
        val id = sync.enqueueCreate("Once").getOrThrow()
        runCurrent()
        assertEquals(1, server.tasks.size)
        server.beforeSnapshot = { second.await() }
        first.complete(Unit)
        runCurrent()
        assertEquals(id, sync.row().id)
        assertEquals("base-${server.revision}", server.requestedBases.last())
        second.complete(Unit)
        // This unchanged reply supplies the missing receipt for the staged window.
        runCurrent()
        assertEquals(server.revision, server.checkpoints.last())
        assertEquals(id, sync.row().navigationId)
        assertEquals(1, sync.row().id)
        reply.complete(Unit)
    }

    @Test fun `disk failure accepts nothing and deleting a pending target preserves only its attempted title`() = runTest {
        val server = Server()
        server.remoteTask(7, "Existing")
        val sync = sync(server)
        val bootstrap = backgroundScope.launch { sync.foreground() }
        runCurrent()
        bootstrap.cancel()

        failWrite = true
        assertTrue(sync.enqueueCreate("Failed write").isFailure)
        assertEquals("Existing", sync.row().title)
        assertTrue(server.commands.isEmpty())
        failWrite = false

        sync.renameOnlyRow("Attempted")
        sync.enqueueCreate("Unrelated").getOrThrow()
        server.tasks.remove(7)
        server.revision += 1
        backgroundScope.launch { sync.foreground() }
        runCurrent()
        assertEquals("Unrelated", sync.row().title)
        assertEquals("Attempted", sync.view.value.conflicts.single().title)
        assertEquals(listOf(7, null), server.commands.map { it.taskId() })
        assertEquals("Unrelated", server.tasks.values.single().title)
        assertEquals(0, sync.view.value.pending)
    }

    @Test fun `interrupted receipt and snapshot installation recover the same create and its rename`() = runTest {
        val server = Server()
        val before = sync(server)
        val foreground = backgroundScope.launch { before.foreground() }
        runCurrent()
        val committed = CompletableDeferred<Unit>()
        server.afterCommit = { committed.await() }
        val local = before.enqueueCreate("Draft").getOrThrow()
        before.renameOnlyRow("Final")
        failWrite = true
        committed.complete(Unit)
        runCurrent()
        assertTrue(before.health.value.storageError)
        assertEquals(2, before.view.value.pending)
        assertEquals("Final", before.row().title)
        assertEquals("Draft", server.tasks.values.single().title)
        foreground.cancel()

        failWrite = false
        val after = sync(server)
        backgroundScope.launch { after.foreground() }
        runCurrent()
        assertEquals(0, after.view.value.pending)
        assertEquals(local, after.row().navigationId)
        assertEquals("Final", after.row().title)
        assertEquals("Final", server.tasks.values.single().title)
        assertEquals(2, server.receipts.size)
    }

    @Test fun `manual writes and Assistant reservations exclude overlapping local edits in both directions`() = runTest {
        val server = Server()
        server.remoteTask(7, "Original")
        lateinit var journal: AssistantTaskJournal
        lateinit var identity: String
        val sync = sync(server, observeJournal = { active, partition -> journal = active; identity = partition })
        val foreground = backgroundScope.launch { sync.foreground() }
        runCurrent()
        foreground.cancel()
        val submission = TaskSubmission(identity, "conversation", "proposal", "op", "submission",
            affectedTaskIds = listOf(7), affectedFields = listOf("title"), affectsTracking = false, submittedAt = at.toString())
        journal.reserve(submission)
        assertTrue(sync.enqueueRename(sync.row(), "Original", "Blocked").isFailure)
        journal.release(submission.submissionId)
        journal.write(identity, listOf(7)) {
            assertTrue(sync.enqueueRename(sync.row(), "Original", "Blocked").isFailure)
        }
        sync.renameOnlyRow("Queued")
        assertTrue(runCatching { journal.reserve(submission) }.isFailure)
        assertTrue(runCatching { journal.write(identity, listOf(7)) { Unit } }.isFailure)
        assertEquals("Allowed", journal.write(identity, listOf(8)) { "Allowed" })
        assertEquals("Queued", sync.row().title)
    }

    @Test fun `retired lease cannot apply a late reply and new account starts with its own snapshot`() = runTest {
        val server = Server()
        var admitted = true
        val old = sync(server, lease = { admitted })
        backgroundScope.launch { old.foreground() }
        runCurrent()
        val reply = CompletableDeferred<Unit>()
        server.afterCommit = { reply.await() }
        old.enqueueCreate("Alice draft").getOrThrow()
        runCurrent()
        admitted = false
        reply.complete(Unit)
        runCurrent()
        assertEquals(1, old.view.value.pending)
        assertEquals(-1, old.row().id)

        val bob = sync(Server(), account = UUID.randomUUID())
        backgroundScope.launch { bob.foreground() }
        runCurrent()
        assertTrue(bob.view.value.tasks!!.items.isEmpty())
        assertEquals(0, bob.view.value.pending)
        assertTrue(files.values.none { it.decodeToString().contains("Alice draft") })

        val recovered = sync(server)
        backgroundScope.launch { recovered.foreground() }
        runCurrent()
        assertEquals("Alice draft", recovered.row().title)
        assertEquals(-1, recovered.row().navigationId)
        assertEquals(0, recovered.view.value.pending)
        assertEquals(1, server.receipts.size)
    }

    @Test fun `poll catches remote writes and an expired checkpoint requests a full snapshot`() = runTest {
        val server = Server()
        server.remoteTask(1, "Remote original")
        val sync = sync(server)
        backgroundScope.launch { sync.foreground() }
        runCurrent()
        assertEquals("Remote original", sync.row().title)

        server.remoteTask(1, "Remote rename")
        server.expiredCheckpoint = true
        advanceTimeBy(1_001)
        assertEquals("Remote rename", sync.row().title)
        assertEquals(listOf(null, 1L, null), server.checkpoints)
    }

    @Test fun `sign out requires explicit discard while saved work remains`() = runTest {
        val server = Server()
        val sync = sync(server)
        val foreground = backgroundScope.launch { sync.foreground() }
        runCurrent()
        foreground.cancel()
        sync.enqueueCreate("Private pending title").getOrThrow()

        assertTrue(sync.eraseForSignOut(discard = false).isFailure)
        assertEquals("Private pending title", sync.row().title)
        assertTrue(sync.eraseForSignOut(discard = true).isSuccess)
        assertNull(sync.view.value.tasks)
        assertTrue(sync.enqueueCreate("Stale").isFailure)

        val signedBackIn = sync(server)
        backgroundScope.launch { signedBackIn.foreground() }
        runCurrent()
        assertTrue(signedBackIn.view.value.tasks!!.items.isEmpty())
        assertTrue(server.commands.isEmpty())
    }

    @Test fun `unchanged revision still refreshes time context at reporting midnight`() = runTest {
        val server = Server()
        server.serverNow = Instant.parse("2026-12-07T23:59:59.500Z")
        val sync = sync(server)
        backgroundScope.launch { sync.foreground() }
        runCurrent()
        server.serverNow = server.serverNow.plusSeconds(1)
        advanceTimeBy(1_001)
        assertEquals(listOf(null, null), server.checkpoints)
        assertEquals(server.serverNow, sync.view.value.tasks?.serverNow)
    }

    @Test fun `clean title save writes once before delivery and replays the accepted rename after restart`() = runTest {
        val server = Server()
        server.remoteTask(7, "Original")
        val sync = sync(server)
        val foreground = backgroundScope.launch { sync.foreground() }
        runCurrent()
        val reply = CompletableDeferred<Unit>()
        server.afterCommit = { reply.await() }
        val drafts = storage(alice).taskDetailDraft
        Dispatchers.setMain(StandardTestDispatcher(testScheduler))
        val details = taskDetail(server, sync, drafts)
        try {
            details.load(7)
            runCurrent()
            fileAccesses.clear()

            details.saveTitle("Renamed", "Original")
            assertTrue(details.state.value.saving)
            assertEquals("Original", sync.row().title)
            assertTrue(fileAccesses.isEmpty())
            runCurrent()

            assertEquals(listOf("write battle-plan-sync-v1"), fileAccesses)
            assertFalse(details.state.value.saving)
            assertFalse(details.state.value.dirty)
            assertEquals("Renamed", details.state.value.title)
            assertEquals(1, sync.view.value.pending)
            val command = server.commands.single()
            assertEquals(7, command.taskId())
            assertEquals("Original", command.text("expected_title"))
            assertEquals("Renamed", command.text("title"))
            foreground.cancel()

            val snapshot = CompletableDeferred<Unit>()
            server.beforeSnapshot = { snapshot.await() }
            val restarted = sync(server)
            backgroundScope.launch { restarted.foreground() }
            runCurrent()
            assertEquals("Renamed", restarted.row().title)
            assertEquals(listOf(command, command), server.commands)
            snapshot.complete(Unit)
            runCurrent()
            assertEquals(0, restarted.view.value.pending)
            assertEquals(1, server.receipts.size)
        } finally {
            details.viewModelScope.cancel()
            Dispatchers.resetMain()
        }
    }

    @Test fun `a failed clean rename restores its draft and a successful retry clears it`() = runTest {
        val server = Server()
        server.remoteTask(7, "Original")
        val sync = sync(server)
        val foreground = backgroundScope.launch { sync.foreground() }
        runCurrent()
        foreground.cancel()
        val drafts = storage(alice).taskDetailDraft
        Dispatchers.setMain(StandardTestDispatcher(testScheduler))
        val details = taskDetail(server, sync, drafts)
        val recovered = taskDetail(server, sync, drafts)
        try {
            details.load(7)
            failWriteFor = "battle-plan-sync-v1"
            details.saveTitle("Keep this draft", "Original")
            runCurrent()
            assertFalse(details.state.value.saving)
            assertTrue(details.state.value.dirty)
            assertEquals("Could not save or read task changes on this device.", details.state.value.saveError)
            assertNull(sync.view.value.acceptedRename)
            assertEquals("Original", sync.row().title)
            assertTrue(server.commands.isEmpty())
            details.viewModelScope.cancel()

            recovered.load(7)
            assertTrue(recovered.state.value.dirty)
            assertEquals("Keep this draft", recovered.state.value.title)
            assertEquals("Original", recovered.state.value.observedTitle)
            val operationId = checkNotNull(recovered.state.value.draftOperationId)
            assertEquals(details.state.value.draftOperationId, operationId)

            failWriteFor = null
            recovered.save()
            runCurrent()
            assertEquals(operationId, sync.view.value.acceptedRename)
            assertEquals("Keep this draft", recovered.state.value.title)
            assertFalse(recovered.state.value.dirty)
            assertNull(drafts.load())
        } finally {
            details.viewModelScope.cancel()
            recovered.viewModelScope.cancel()
            Dispatchers.resetMain()
        }
    }

    @Test fun `ordinary edits after create use the server ID but retire the local route draft`() = runTest {
        val server = Server()
        val sync = sync(server)
        backgroundScope.launch { sync.foreground() }
        runCurrent()
        val local = sync.enqueueCreate("Created here").getOrThrow()
        runCurrent()
        val drafts = storage(alice).taskDetailDraft
        Dispatchers.setMain(StandardTestDispatcher(testScheduler))
        val details = taskDetail(server, sync, drafts)
        try {
            details.load(local)
            runCurrent()
            assertFalse(details.state.value.legacyActionsBlocked)
            details.saveField(details.state.value.baselineDraft!!.copy(description = "Added later"))
            runCurrent()
            assertEquals("Added later", server.tasks.getValue(1).description)
            assertNull(drafts.load())
        } finally {
            details.viewModelScope.cancel()
            Dispatchers.resetMain()
        }
    }

    private fun TestScope.taskDetail(server: Server, sync: BattlePlanSync, drafts: DraftStorage): TaskDetailViewModel {
        val repository = TimeboxRepository(server, StandardTestDispatcher(testScheduler)).also { it.battlePlanSync = sync }
        return TaskDetailViewModel(repository, TaskCompletion(RepositoryTaskCompletionTransport(repository)), draftStorage = drafts)
    }

    private fun storage(account: UUID) = AccountStorage("test", account, { path ->
        val name = path.substringAfterLast('/')
        object : AccountFile {
            override fun read(): ByteArray? {
                fileAccesses += "read $name"
                return files[path]
            }
            override fun write(value: ByteArray) {
                fileAccesses += "write $name"
                if (failWrite || failWriteFor == name) throw IOException("Disk unavailable")
                files[path] = value
            }
            override fun clear() {
                fileAccesses += "clear $name"
                files.remove(path)
            }
        }
    }, { key })

    private fun TestScope.sync(
        server: Server,
        account: UUID = alice,
        writes: Boolean = true,
        lease: () -> Boolean = { true },
        observeJournal: (AssistantTaskJournal, String) -> Unit = { _, _ -> },
    ): BattlePlanSync {
        val storage = storage(account)
        val journal = AssistantTaskJournal(storage.assistantTasks)
        observeJournal(journal, storage.partition)
        return BattlePlanSync(storage.battlePlan, server, journal, storage.partition, lease, writes,
            StandardTestDispatcher(testScheduler), { at.plusMillis(testScheduler.currentTime) })
            .also { journal.localBattlePlanBlocked = it::blocksLegacy }
    }

    private fun BattlePlanSync.row() = view.value.tasks!!.items.single()

    private suspend fun BattlePlanSync.renameOnlyRow(title: String) {
        val current = row()
        enqueueRename(current, current.title, title).getOrThrow()
    }

    private inner class Server : TimeboxApi by unusedApi() {
        var days = emptyList<DayDto>()
        var admissions = true
        val tasks = linkedMapOf<Int, BattleTaskDto>()
        val commands = mutableListOf<JsonObject>()
        val receipts = linkedMapOf<String, BattlePlanReceiptDto>()
        val checkpoints = mutableListOf<Long?>()
        val requestedBases = mutableListOf<String?>()
        var revision = 0L
        var serverNow = at
        var expiredCheckpoint = false
        var beforeSnapshot: suspend () -> Unit = {}
        var beforeCommand: (JsonObject) -> Unit = {}
        var afterCommit: suspend (JsonObject) -> Unit = {}

        override suspend fun battlePlanChanges(revision: Long): Boolean {
            kotlinx.coroutines.delay(1000)
            return true
        }

        override suspend fun battlePlanSnapshot(body: JsonObject, base: String?): BattlePlanSnapshotDto {
            requestedBases += base
            beforeSnapshot()
            assertTrue("revision" in body)
            val previous = body["revision"]?.jsonPrimitive?.longOrNull
            checkpoints += previous
            if (previous != null && expiredCheckpoint) {
                expiredCheckpoint = false
                throw httpFailure(410)
            }
            val list = BattleTaskListDto(tasks.values.toList(), "UTC", serverNow.toString())
            val covered = body.getValue("operations").jsonArray.mapNotNull { receipts[it.jsonPrimitive.content] }
            return BattlePlanSnapshotDto(revision, list.takeIf { previous != revision }, emptyList(), emptyList(), covered, days = days, writesEnabled = admissions,
                token = "base-$revision".takeIf { previous != revision })
        }

        override suspend fun patchBattleTask(taskId: Int, body: JsonObject): BattleTaskDto {
            val saved = tasks.getValue(taskId).copy(description = checkNotNull(body.text("description")))
            tasks[taskId] = saved
            revision++
            return saved
        }

        override suspend fun battlePlanCommand(body: JsonObject): BattlePlanReceiptDto {
            commands += body
            beforeCommand(body)
            val operation = checkNotNull(body.text("operation_id"))
            UUID.fromString(operation)
            receipts[operation]?.let { return it }
            val title = checkNotNull(body.text("title"))
            val id = body.taskId()
            if (id == null) assertNull(body.text("expected_title"))
            else if (tasks[id]?.title != body.text("expected_title")) throw httpFailure(409)
            val target = id ?: (tasks.keys.maxOrNull() ?: 0) + 1
            remoteTask(target, title)
            val receipt = BattlePlanReceiptDto(operation, target, revision)
            receipts[operation] = receipt
            afterCommit(body)
            return receipt
        }

        fun remoteTask(id: Int, title: String) {
            tasks[id] = BattleTaskDto(id, title = title, description = "", readyToPlan = false,
                status = "open", position = 0, createdAt = at.toString(), updatedAt = at.toString())
            revision += 1
        }
    }
}

private fun JsonObject.taskId() = getValue("task_id").jsonPrimitive.intOrNull
private fun JsonObject.text(key: String) = getValue(key).jsonPrimitive.contentOrNull
private fun httpFailure(code: Int) = HttpException(Response.error<Any>(code, "{}".toResponseBody()))
private fun unusedApi(): TimeboxApi = Proxy.newProxyInstance(
    TimeboxApi::class.java.classLoader, arrayOf(TimeboxApi::class.java),
) { _, method, _ -> error("Unexpected API request: ${method.name}") } as TimeboxApi
