package com.timebox.android.ui.focus

import com.timebox.android.data.SubtaskChangedMessage
import com.timebox.android.data.TimeboxRepository
import com.timebox.android.data.remote.BattleTaskDto
import com.timebox.android.data.remote.BattleTaskListDto
import com.timebox.android.data.remote.SubtaskCheckDto
import com.timebox.android.data.remote.SubtaskDto
import com.timebox.android.data.remote.TimeboxApi
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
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

@OptIn(ExperimentalCoroutinesApi::class)
class FocusTaskStateTest {
    private val at = "2026-09-11T10:00:00Z"
    private val server = Server()

    @Test fun `a refresh shows renamed instructions and remote checks`() = runTest {
        val focus = focus()
        focus.load()
        assertEquals("Check brief", focus.task!!.subtasks.single().title)
        server.rename()
        server.checked = true
        focus.load()
        assertEquals("Send final quote", focus.task!!.title)
        assertEquals("Send signed quote", focus.task!!.subtasks.single().title)
        assertTrue(focus.task!!.subtasks.single().checked)
    }

    @Test fun `checking an outdated label changes nothing and shows the new one`() = runTest {
        val focus = focus()
        focus.load()
        server.rename()
        focus.check(focus.task!!.subtasks.single(), true)
        assertEquals(listOf<String?>("Check brief"), server.expected)
        assertFalse(server.checked)
        assertEquals(SubtaskChangedMessage, focus.error)
        assertEquals("Send signed quote", focus.task!!.subtasks.single().title)
        focus.check(focus.task!!.subtasks.single(), true)
        assertTrue(server.checked)
        assertTrue(focus.task!!.subtasks.single().checked)
        assertNull(focus.error)
        assertFalse(focus.busy)
    }

    @Test fun `a read started before a check cannot replace it`() = runTest {
        val focus = focus()
        focus.load()
        val reply = CompletableDeferred<Unit>()
        server.beforeListReply = { reply.await() }
        val late = launch { focus.load() }
        runCurrent()
        focus.check(focus.task!!.subtasks.single(), true)
        reply.complete(Unit)
        late.join()
        assertTrue(focus.task!!.subtasks.single().checked)
    }

    @Test fun `a failed refresh keeps the last instructions`() = runTest {
        val focus = focus()
        focus.load()
        server.beforeListReply = { throw IOException("Offline") }
        focus.load()
        assertEquals("Draft quote", focus.task!!.title)
        assertNull(focus.error)
    }

    private fun TestScope.focus() = FocusTaskState(18,
        TimeboxRepository(server, StandardTestDispatcher(testScheduler), dayElapsedRealtime = { 0L }))

    private inner class Server : TimeboxApi by unusedApi() {
        var title = "Draft quote"
        var label = "Check brief"
        var checked = false
        val expected = mutableListOf<String?>()
        var beforeListReply: suspend () -> Unit = {}

        fun rename() { title = "Send final quote"; label = "Send signed quote" }
        private fun subtask() = SubtaskDto(19, 18, label, checked, false, 0, at, at)

        override suspend fun listBattleTasks(state: String, planningDate: String?): BattleTaskListDto {
            val saved = BattleTaskListDto(listOf(BattleTaskDto(18, title = title, description = "", readyToPlan = false,
                status = "in_progress", position = 0, createdAt = at, updatedAt = at, subtasks = listOf(subtask()))), "UTC", at)
            beforeListReply()
            return saved
        }
        override suspend fun checkSubtask(subtaskId: Int, body: SubtaskCheckDto) = set(true, body)
        override suspend fun uncheckSubtask(subtaskId: Int, body: SubtaskCheckDto) = set(false, body)
        private fun set(next: Boolean, body: SubtaskCheckDto): SubtaskDto {
            expected += body.expectedTitle
            if (body.expectedTitle != null && body.expectedTitle != label)
                throw HttpException(Response.error<Any>(409, "{}".toResponseBody()))
            checked = next
            return subtask()
        }
    }
}

private fun unusedApi(): TimeboxApi = Proxy.newProxyInstance(
    TimeboxApi::class.java.classLoader, arrayOf(TimeboxApi::class.java),
) { _, method, _ -> error("Unexpected API request: ${method.name}") } as TimeboxApi
