package com.timebox.android.ui

import androidx.compose.ui.test.onFirst
import androidx.compose.ui.test.onLast
import androidx.compose.ui.test.getUnclippedBoundsInRoot

import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onAllNodesWithContentDescription
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performSemanticsAction
import androidx.compose.ui.test.performTextReplacement
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.test.swipeLeft
import androidx.compose.ui.test.click
import androidx.compose.ui.semantics.SemanticsActions
import androidx.test.core.app.ApplicationProvider
import com.timebox.android.TimeboxApplication
import com.timebox.android.data.TimeboxRepository
import com.timebox.android.data.remote.BattleTaskDto
import com.timebox.android.data.remote.BattleTaskListDto
import com.timebox.android.data.remote.DayDto
import com.timebox.android.data.remote.DayMetaDto
import com.timebox.android.data.remote.DayPreviewDto
import com.timebox.android.data.remote.DaySummaryDto
import com.timebox.android.data.remote.TaskTypeDto
import com.timebox.android.data.remote.TimeboxApi
import com.timebox.android.ui.readiness.createReadyToPlanCoordinator
import com.timebox.android.ui.taskcompletion.RepositoryTaskCompletionTransport
import com.timebox.android.ui.taskcompletion.TaskCompletion
import java.lang.reflect.Proxy
import kotlin.coroutines.Continuation
import kotlin.coroutines.intrinsics.COROUTINE_SUSPENDED
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.jsonPrimitive
import org.junit.After
import org.junit.Assert.assertSame
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test

class TimeboxAppReadyToPlanTest {
    @get:Rule val compose = createComposeRule()
    private val readinessScopes = mutableListOf<CoroutineScope>()

    @Test
    fun launchesOnDayAndSidebarButtonOpensShelf() {
        setAppContent(ControllableTimeboxApi())
        compose.onNodeWithTag("day-column").assertIsDisplayed()
        compose.onNodeWithText("Navigation").assertDoesNotExist()
        compose.onNodeWithContentDescription("Open navigation shelf").performClick()
        compose.onNodeWithText("Navigation").assertIsDisplayed()
        compose.onNodeWithTag("shortcut-strip").assertDoesNotExist()
        compose.onNodeWithContentDescription("Close navigation shelf").performClick()
        compose.onNodeWithTag("day-column").assertIsDisplayed()
    }

    @Test
    fun shelfSwipeAndSystemBackPreserveSelectedDay() {
        setAppContent(ControllableTimeboxApi())
        compose.onNodeWithContentDescription("Monday, September 7, 2026").performClick()
        compose.onNodeWithContentDescription("Open navigation shelf").performClick()
        compose.onNodeWithTag("navigation-shelf").performTouchInput { swipeLeft() }
        compose.onNodeWithContentDescription("Selected date, Monday, September 7, 2026").assertIsDisplayed()
        compose.onNodeWithContentDescription("Open navigation shelf").performClick()
        androidx.test.espresso.Espresso.pressBack()
        compose.onNodeWithContentDescription("Selected date, Monday, September 7, 2026").assertIsDisplayed()
    }

    @Test
    fun shelfPreservesCalendarMonthAndContextualReturn() {
        setAppContent(ControllableTimeboxApi())
        navigate("Calendar")
        compose.onNodeWithContentDescription("Previous month").performClick()
        compose.onNodeWithContentDescription("2026-08-21, no time recorded").performClick()
        androidx.test.espresso.Espresso.pressBack()
        compose.onNodeWithText("August 2026").assertIsDisplayed()
        compose.onNodeWithContentDescription("Open navigation shelf").performClick()
        navigate("Calendar")
        compose.onNodeWithText("August 2026").assertIsDisplayed()
    }

    @Test
    fun shelfShortcutEditorBackReturnsToDay() {
        setAppContent(ControllableTimeboxApi())
        compose.onNodeWithContentDescription("Open navigation shelf").performClick()
        compose.onNodeWithText("Edit shortcuts").performScrollTo().performClick()
        compose.onNodeWithContentDescription("Back").performClick()
        compose.onNodeWithTag("day-column").assertIsDisplayed()
        compose.onNodeWithTag("shortcut-strip").assertIsDisplayed()
    }

    @Test
    fun dayContentExtendsBehindFloatingNavigation() {
        setAppContent(ControllableTimeboxApi())
        val day = compose.onNodeWithTag("day-column").getUnclippedBoundsInRoot()
        val navigation = compose.onNodeWithTag("shortcut-strip").getUnclippedBoundsInRoot()
        assertTrue("Day must extend below the floating navigation", day.bottom > navigation.bottom)
    }

    @Test
    fun shortcutMovesThePageHeadingWhileDockStaysFixed() {
        setAppContent(ControllableTimeboxApi())
        val dock = compose.onNodeWithContentDescription("Battle Plan")
        val dockLeft = dock.getUnclippedBoundsInRoot().left
        compose.mainClock.autoAdvance = false
        dock.performClick()
        compose.mainClock.advanceTimeBy(96)
        val movingLeft = compose.onAllNodesWithText("Battle Plan").onFirst().getUnclippedBoundsInRoot().left
        assertEquals(dockLeft, compose.onNodeWithContentDescription("Battle Plan").getUnclippedBoundsInRoot().left)
        compose.mainClock.advanceTimeBy(400)
        val settledLeft = compose.onAllNodesWithText("Battle Plan").onFirst().getUnclippedBoundsInRoot().left
        assertTrue("Page heading must move left as the right-hand shortcut enters", movingLeft > settledLeft)
        compose.mainClock.autoAdvance = true
    }

    @Test
    fun assistantShowsNavigationOnlyWhileKeyboardIsHidden() {
        val transport = ControllableTimeboxApi()
        val repository = TimeboxRepository(transport.proxy())
        val readinessCoordinator = testReadyToPlanCoordinator(repository)
        val imeVisible = mutableStateOf(false)
        compose.setContent {
            TimeboxApp(
                isDark = false,
                onToggleDark = {},
                notificationsAllowed = true,
                onRequestNotificationPermission = {},
                onOpenNotificationSettings = {},
                repository = repository,
                taskCompletion = TaskCompletion(RepositoryTaskCompletionTransport(repository)),
                readinessCoordinator = readinessCoordinator,
                imeVisibleOverride = imeVisible.value,
            )
        }
        navigate("Conversation")
        compose.onNodeWithContentDescription("Message Assistant").assertIsDisplayed()
        compose.onNodeWithTag("shortcut-strip").assertIsDisplayed()
        compose.runOnIdle { imeVisible.value = true }
        compose.onNodeWithTag("shortcut-strip").assertDoesNotExist()
        compose.onNodeWithContentDescription("Send").assertIsDisplayed()
        compose.runOnIdle { imeVisible.value = false }
        navigate("Day")
        compose.onNodeWithTag("shortcut-strip").assertIsDisplayed()

    }

    @After
    fun cancelReadinessScopes() {
        readinessScopes.forEach(CoroutineScope::cancel)
    }

    @Test
    fun applicationOwnsOneStableReadyToPlanCoordinator() {
        val application = ApplicationProvider.getApplicationContext<TimeboxApplication>()

        assertSame(application.readinessCoordinator, application.readinessCoordinator)
    }

    @Test
    fun activeTaskAppearsInPlanningWithoutAReadinessWrite() {
        val transport = ControllableTimeboxApi()
        transport.setServerTask(ready = false, version = 2, status = "in_progress")
        setAppContent(transport)
        enterPlanningMode()
        compose.waitUntil(5_000) {
            compose.onAllNodesWithContentDescription("Schedule App projection Task").fetchSemanticsNodes().isNotEmpty()
        }
        compose.onNodeWithContentDescription("Schedule App projection Task").assertIsEnabled()
        compose.runOnIdle { check(transport.readinessCalls.isEmpty()) }
    }

    @Test
    fun taskDetailSavesFieldsInPlaceWithoutAPlanningSwitch() {
        val transport = ControllableTimeboxApi()
        setAppContent(transport)
        navigate("Battle Plan")
        compose.waitUntil(5_000) {
            compose.onAllNodesWithTag("battle-plan-task-10").fetchSemanticsNodes().isNotEmpty()
        }
        compose.onNodeWithTag("battle-plan-task-10").performTouchInput { click(center.copy(y = center.y / 3f)) }
        compose.waitUntil(5_000) { compose.onAllNodesWithContentDescription("Close task").fetchSemanticsNodes().isNotEmpty() }
        compose.onNodeWithText("Description").performClick()
        compose.onNodeWithContentDescription("Task description").performTextReplacement("Saved notes")
        compose.onNodeWithText("Save").performClick()
        awaitNonReadinessPatchRequest(transport)
        compose.runOnIdle {
            assertEquals(setOf("description"), transport.patchBodies.single().keys)
            transport.completePatch(ready = false, version = 2)
        }
        compose.waitUntil(5_000) { compose.onAllNodesWithText("Edit task").fetchSemanticsNodes().isEmpty() }
        compose.onNodeWithContentDescription("Ready to Plan").assertDoesNotExist()
        compose.runOnIdle { check(transport.readinessCalls.isEmpty()) }
    }

    private var resumePlanning = false

    private fun navigate(label: String) {
        val onDay = compose.onAllNodesWithTag("planning-mode-action").fetchSemanticsNodes().isNotEmpty()
        if (label == "Day" && onDay) return
        if (compose.onAllNodesWithTag("shortcut-strip").fetchSemanticsNodes().isEmpty() && onDay) {
            // The redesign requires leaving the planning editor before navigating.
            resumePlanning = true
            androidx.test.espresso.Espresso.pressBack()
        }
        if (compose.onAllNodesWithText("Navigation").fetchSemanticsNodes().isEmpty()) {
            compose.waitUntil(15_000) { compose.onAllNodesWithContentDescription("Open navigation shelf").fetchSemanticsNodes().isNotEmpty() }
            compose.onNodeWithContentDescription("Open navigation shelf").performClick()
        }
        compose.onAllNodesWithText(label).onFirst().performScrollTo().performClick()
        if (label == "Day" && resumePlanning) compose.onNodeWithTag("planning-mode-action").performClick()
    }

    @Test
    fun shelfRestoresConversationDraft() {
        setAppContent(ControllableTimeboxApi())
        navigate("Conversation")
        compose.onNodeWithContentDescription("Message Assistant").performTextReplacement("Keep this draft")
        compose.onNodeWithContentDescription("Open navigation shelf").performClick()
        navigate("Conversation")
        compose.onNodeWithText("Keep this draft").assertIsDisplayed()
        navigate("Battle Plan")
        navigate("Conversation")
        compose.onNodeWithText("Keep this draft").assertIsDisplayed()
        compose.onNodeWithText("Review").assertDoesNotExist()
        compose.onNodeWithContentDescription("Open navigation shelf").performClick()
        androidx.test.espresso.Espresso.pressBack()
        navigate("Conversation")
        compose.onNodeWithText("Keep this draft").assertIsDisplayed()
    }

    @Test
    fun systemBackClosesShelfAndKeepsDestination() {
        setAppContent(ControllableTimeboxApi())
        navigate("Battle Plan")
        compose.onNodeWithContentDescription("Open navigation shelf").performClick()
        androidx.test.espresso.Espresso.pressBack()
        compose.onNodeWithText("Navigation").assertDoesNotExist()
        navigate("Battle Plan")
        compose.onAllNodesWithText("Battle Plan").onFirst().assertIsDisplayed()
    }

    @Test
    fun calendarMonthAndContextualReturnSurviveDirectorySwitches() {
        setAppContent(ControllableTimeboxApi())
        navigate("Calendar")
        compose.onNodeWithContentDescription("Previous month").performClick()
        compose.onNodeWithText("August 2026").assertIsDisplayed()
        navigate("Battle Plan")
        navigate("Calendar")
        compose.onNodeWithText("August 2026").assertIsDisplayed()
        compose.onNodeWithContentDescription("2026-08-21, no time recorded").performClick()
        compose.onNodeWithTag("planning-mode-action").assertIsDisplayed()
        androidx.test.espresso.Espresso.pressBack()
        compose.onNodeWithText("August 2026").assertIsDisplayed()
        // Leaving a contextual Day must not save it above Calendar's directory entry.
        compose.onNodeWithContentDescription("2026-08-21, no time recorded").performClick()
        navigate("Battle Plan")
        navigate("Calendar")
        compose.onNodeWithText("August 2026").assertIsDisplayed()
    }

    @Test
    fun taskDetailHidesNavigationAndBackReturnsToList() {
        setAppContent(ControllableTimeboxApi())
        navigate("Battle Plan")
        compose.onNodeWithText("App projection Task").performClick()
        compose.onNodeWithTag("shortcut-strip").assertDoesNotExist()
        androidx.test.espresso.Espresso.pressBack()
        compose.onAllNodesWithText("Battle Plan").onFirst().assertIsDisplayed()
        compose.onNodeWithText("App projection Task").assertIsDisplayed()
        compose.onNodeWithTag("shortcut-strip").assertIsDisplayed()
    }

    private fun setAppContent(transport: ControllableTimeboxApi, openDay: Boolean = true) {
        val repository = TimeboxRepository(transport.proxy())
        val readinessCoordinator = testReadyToPlanCoordinator(repository)
        compose.setContent {
            TimeboxApp(
                isDark = false,
                onToggleDark = {},
                notificationsAllowed = true,
                onRequestNotificationPermission = {},
                onOpenNotificationSettings = {},
                repository = repository,
                taskCompletion = TaskCompletion(RepositoryTaskCompletionTransport(repository)),
                readinessCoordinator = readinessCoordinator,
                imeVisibleOverride = false,
            )
        }
        compose.waitUntil(15_000) {
            compose.onAllNodesWithTag("shortcut-strip").fetchSemanticsNodes().isNotEmpty()
        }
        if (openDay) navigate("Day")
    }

    private fun testReadyToPlanCoordinator(repository: TimeboxRepository) =
        createReadyToPlanCoordinator(
            repository,
            CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate).also(readinessScopes::add),
        )

    private fun enterPlanningMode() {
        navigate("Day")
        compose.onNodeWithTag("planning-mode-action").performClick()
    }

    private fun awaitReadinessRequest(transport: ControllableTimeboxApi) {
        compose.waitUntil(5_000) { transport.hasPendingReadinessRequest() }
    }

    private fun awaitNonReadinessPatchRequest(transport: ControllableTimeboxApi) {
        compose.waitUntil(5_000) { transport.hasPendingNonReadinessPatchRequest() }
    }
}

private class ControllableTimeboxApi(initialReady: Boolean = false) {
    private data class PendingPatch(
        val body: JsonObject,
        val continuation: Continuation<Any?>,
    )

    private val meta = DayMetaDto(
        timezone = "Asia/Singapore",
        today = "2026-09-08",
        serverNowIso = "2026-09-08T12:00:00+08:00",
    )
    private var task = taskDto(ready = initialReady, version = 1)
    private val patchLock = Any()
    private val pendingPatches = ArrayDeque<PendingPatch>()
    private val observedReadinessCalls = mutableListOf<Boolean>()
    private val observedPatchBodies = mutableListOf<JsonObject>()
    val readinessCalls: List<Boolean>
        get() = synchronized(patchLock) { observedReadinessCalls.toList() }
    val patchBodies: List<JsonObject>
        get() = synchronized(patchLock) { observedPatchBodies.toList() }
    var failNextBattleTaskRead = false

    fun proxy(): TimeboxApi = Proxy.newProxyInstance(
        TimeboxApi::class.java.classLoader,
        arrayOf(TimeboxApi::class.java),
    ) { _, method, args ->
        if (method.name == "patchBattleTask") {
            val body = args?.getOrNull(1) as JsonObject
            @Suppress("UNCHECKED_CAST")
            val continuation = args?.lastOrNull() as Continuation<Any?>
            synchronized(patchLock) {
                observedPatchBodies += body
                body["ready_to_plan"]?.jsonPrimitive?.boolean?.let(observedReadinessCalls::add)
                pendingPatches.addLast(PendingPatch(body, continuation))
            }
            COROUTINE_SUSPENDED
        } else {
            val value: Any? = when (method.name) {
                "chronicleMonth" -> com.timebox.android.data.remote.ChronicleMonthDto(
                    args?.firstOrNull() as? String ?: "2026-09", meta.today, emptyList())
                "getDay" -> day(args?.firstOrNull() as? String ?: meta.today)
                "getDayPreview" -> preview(args?.firstOrNull() as? String ?: meta.today)
                "getDaySummary" -> DaySummaryDto(meta.today, 0, 0, emptyList(), meta)
                "getActiveActualBlock" -> null
                "listTaskTypes" -> listOf(TaskTypeDto(1, "Work"))
                "listProjects" -> emptyList<Any>()
                "listBattleTasks" -> if (failNextBattleTaskRead) {
                    failNextBattleTaskRead = false
                    throw IllegalStateException("task reconciliation unavailable")
                } else {
                    BattleTaskListDto(listOf(task), meta.timezone, meta.serverNowIso)
                }
                else -> Unit
            }
            @Suppress("UNCHECKED_CAST")
            val continuation = args?.lastOrNull() as? Continuation<Any?>
            if (continuation == null) value else {
                continuation.resumeWith(Result.success(value))
                COROUTINE_SUSPENDED
            }
        }
    } as TimeboxApi

    fun hasPendingReadinessRequest(): Boolean = synchronized(patchLock) {
        pendingPatches.any { "ready_to_plan" in it.body }
    }

    fun hasPendingNonReadinessPatchRequest(): Boolean = synchronized(patchLock) {
        pendingPatches.any { "ready_to_plan" !in it.body }
    }

    fun completeReadiness(ready: Boolean, version: Int, status: String = "open") {
        val response = taskDto(ready, version, status)
        val continuation = synchronized(patchLock) {
            task = response
            removePendingPatch { "ready_to_plan" in it.body }.continuation
        }
        continuation.resumeWith(Result.success(response))
    }

    fun completePatch(ready: Boolean, version: Int, status: String = "open") {
        val response = taskDto(ready, version, status)
        val continuation = synchronized(patchLock) {
            task = response
            removePendingPatch { "ready_to_plan" !in it.body }.continuation
        }
        continuation.resumeWith(Result.success(response))
    }

    fun setServerTask(ready: Boolean, version: Int, status: String = "open") {
        task = taskDto(ready, version, status)
    }

    fun failReadiness() {
        val continuation = synchronized(patchLock) {
            removePendingPatch { "ready_to_plan" in it.body }.continuation
        }
        continuation.resumeWith(
            Result.failure(IllegalStateException("readiness write failed")),
        )
    }

    private fun removePendingPatch(predicate: (PendingPatch) -> Boolean): PendingPatch {
        val index = pendingPatches.indexOfFirst(predicate)
        check(index >= 0) { "Expected a matching queued patch request" }
        return pendingPatches.removeAt(index)
    }

    private fun day(date: String) = DayDto(
        id = 1,
        date = date,
        timeBlocks = emptyList(),
        meta = meta.copy(today = meta.today),
    )

    private fun preview(date: String) = DayPreviewDto(
        date = date,
        timeBlocks = emptyList(),
        meta = meta,
    )

    private fun taskDto(ready: Boolean, version: Int, status: String = "open") = BattleTaskDto(
        id = 10,
        title = "App projection Task",
        description = "",
        readyToPlan = ready,
        status = status,
        version = version,
        position = 0,
        createdAt = "2026-09-08T00:00:00Z",
        updatedAt = "2026-09-08T00:00:00Z",
    )
}
