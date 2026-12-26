package com.timebox.android.ui.types

import androidx.lifecycle.viewModelScope
import com.timebox.android.data.TimeboxRepository
import com.timebox.android.data.remote.TaskTypeDeletePreview
import com.timebox.android.data.remote.TaskTypeDto
import com.timebox.android.data.remote.TimeboxApi
import com.timebox.android.data.toModel
import java.lang.reflect.Proxy
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.Job
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.Assert.*
import org.junit.Test
import retrofit2.HttpException
import retrofit2.Response

@OptIn(ExperimentalCoroutinesApi::class)
class TaskTypeDeletionTest {
    private val notes = TaskTypeDto(1, "notes", timeGoalUsageCount = 1, createdAt = "original")
    private val other = TaskTypeDto(2, "other")

    private class Server(var review: TaskTypeDeletePreview, val destination: TaskTypeDto) {
        val requests = mutableListOf<List<Any?>>()
        var deleted = false
        var offline = false
        val api = Proxy.newProxyInstance(TimeboxApi::class.java.classLoader, arrayOf(TimeboxApi::class.java)) { _, method, args ->
            when (method.name) {
                "listTaskTypes" -> if (deleted) listOf(destination) else listOf(review.taskType, destination)
                "previewTaskTypeDeletion" -> {
                    if (offline) throw java.io.IOException("Offline")
                    review
                }
                "deleteTaskType" -> {
                    val request = args!!.dropLast(1) // Kotlin continuation
                    requests.add(request)
                    if (request[1] != review.previewToken) throw HttpException(Response.error<Any>(412, "changed".toResponseBody()))
                    deleted = true
                    Unit
                }
                else -> error(method.name)
            }
        } as TimeboxApi
    }

    private fun withModel(test: (Server, TypesViewModel) -> Unit) = runTest {
        val dispatcher = UnconfinedTestDispatcher(testScheduler)
        Dispatchers.setMain(dispatcher)
        val server = Server(TaskTypeDeletePreview(notes, listOf("1 h per week"), "before"), other)
        val model = TypesViewModel(TimeboxRepository(server.api, dispatcher))
        try {
            model.load()
            test(server, model)
        } finally {
            model.viewModelScope.coroutineContext[Job]?.cancelAndJoin()
            Dispatchers.resetMain()
        }
    }

    @Test fun `new goals and a rename require approval of the refreshed details`() = withModel { server, model ->
        model.deleteType(notes.toModel())
        assertEquals("before", model.state.value.pendingCascade?.previewToken)
        assertTrue(server.requests.isEmpty())
        model.setMigrateBlocksTo(other.id)
        server.review = TaskTypeDeletePreview(notes.copy(name = "journal", timeGoalUsageCount = 2),
            listOf("1 h per week", "20 min per day"), "after")
        model.confirmDelete("before", null)
        assertEquals(listOf(1, "before", null, null, false, null, true), server.requests.single())
        assertEquals(server.review, model.state.value.pendingCascade)
        assertTrue(model.state.value.deletionChanged)
        assertNull(model.state.value.migrateBlocksTo)
        model.confirmDelete("before", null)
        model.confirmDelete("after", other.id)
        assertEquals(1, server.requests.size)
        model.confirmDelete("after", null)
        assertEquals(listOf(1, "after", null, null, false, null, true), server.requests.last())
        assertNull(model.state.value.pendingCascade)
        assertTrue(server.deleted)
    }

    @Test fun `an identical replacement cannot silently reuse a retarget decision`() = withModel { server, model ->
        model.deleteType(notes.toModel())
        model.setMigrateBlocksTo(other.id)
        server.review = server.review.copy(previewToken = "replacement")
        model.confirmDelete("before", other.id)
        assertEquals(listOf(1, "before", null, null, false, 2, false), server.requests.single())
        assertEquals("replacement", model.state.value.pendingCascade?.previewToken)
        model.dismissCascadePrompt()
        model.confirmDelete("replacement", null)
        assertEquals(1, server.requests.size)
        assertFalse(server.deleted)
    }

    @Test fun `target changes refresh the history and an incomplete review cannot be approved`() = withModel { server, model ->
        model.deleteType(notes.toModel())
        server.review = server.review.copy(previewToken = "edited", goalSummaries = listOf("45 min per week"))
        model.confirmDelete("before", null)
        assertEquals(listOf("45 min per week"), model.state.value.pendingCascade?.goalSummaries)
        assertTrue(model.state.value.deletionChanged)
        assertEquals(1, server.requests.size)
        server.review = server.review.copy(previewToken = "incomplete", goalSummaries = emptyList())
        model.confirmDelete("edited", null)
        assertNull(model.state.value.pendingCascade)
        model.confirmDelete("incomplete", null)
        assertEquals(2, server.requests.size)
        assertFalse(server.deleted)
    }

    @Test fun `a replaced type or failed refresh removes the old approval`() = withModel { server, model ->
        model.deleteType(notes.toModel())
        server.review = server.review.copy(taskType = notes.copy(createdAt = "new"), previewToken = "other")
        model.confirmDelete("before", null)
        assertNull(model.state.value.pendingCascade)
        assertTrue(model.state.value.message!!.contains("replaced"))
        model.deleteType(server.review.taskType.toModel())
        server.review = server.review.copy(previewToken = "again")
        server.offline = true
        model.confirmDelete("other", null)
        assertNull(model.state.value.pendingCascade)
        model.confirmDelete("again", null)
        assertEquals(2, server.requests.size)
        assertFalse(server.deleted)
    }
}
