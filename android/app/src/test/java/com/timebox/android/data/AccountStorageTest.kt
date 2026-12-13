package com.timebox.android.data

import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.ViewModelStore
import com.timebox.android.data.remote.ActivityAcknowledgementDto
import com.timebox.android.data.remote.ActivityCommandDto
import com.timebox.android.data.remote.ActivityKind
import com.timebox.android.data.remote.ActivityOutcome
import com.timebox.android.data.remote.ActivitySnapshotDto
import com.timebox.android.data.remote.BattleTaskDto
import com.timebox.android.data.remote.BattleTaskListDto
import com.timebox.android.data.remote.ProjectDto
import com.timebox.android.data.remote.TaskTypeDto
import com.timebox.android.data.remote.TimeboxApi
import com.timebox.android.ui.battleplan.BattlePlanViewModel
import com.timebox.android.ui.battleplan.TaskComposerDraft
import com.timebox.android.ui.battleplan.TaskDetailViewModel
import com.timebox.android.ui.readiness.createReadyToPlanCoordinator
import com.timebox.android.ui.taskcompletion.RepositoryTaskCompletionTransport
import com.timebox.android.ui.taskcompletion.TaskCompletion
import java.io.IOException
import java.lang.reflect.Proxy
import java.time.Instant
import java.util.UUID
import javax.crypto.AEADBadTagException
import javax.crypto.KeyGenerator
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class AccountStorageTest {
    private val owner = UUID.fromString("12345678-1234-1234-1234-123456789abc")
    private val other = UUID.fromString("87654321-1234-1234-1234-123456789abc")
    private val at = "2026-09-11T10:00:00Z"
    private val files = mutableMapOf<String, ByteArray>()
    private val key = KeyGenerator.getInstance("AES").apply { init(256) }.generateKey()

    private fun storage(account: UUID = owner, deployment: String = "test") = AccountStorage(
        deployment,
        account,
        { path ->
            object : AccountFile {
                override fun read() = files[path]
                override fun write(value: ByteArray) { files[path] = value }
                override fun clear() { files.remove(path) }
            }
        },
        { key },
    )

    @Test fun ciphertextCannotBeReadUnderAnotherAccountOrRecordType() {
        val privateDraft = "Private draft with a new due date"
        storage().composerDraft.save(privateDraft)
        val ciphertext = files.values.single()

        assertFalse(ciphertext.decodeToString().contains(privateDraft))
        assertEquals(privateDraft, storage().composerDraft.load())
        assertNull(storage(other).composerDraft.load())
        assertNull(storage(deployment = "another deployment").composerDraft.load())

        val previousFiles = files.keys.toSet()
        storage(other).composerDraft.save("Other account's draft")
        val otherAccountFile = (files.keys - previousFiles).single()
        storage().taskDetailDraft.save("Task detail draft")
        val detailFile = (files.keys - previousFiles - otherAccountFile).single()
        files[otherAccountFile] = ciphertext
        files[detailFile] = ciphertext

        assertThrows(AEADBadTagException::class.java) { storage(other).composerDraft.load() }
        assertThrows(AEADBadTagException::class.java) { storage().taskDetailDraft.load() }
        assertEquals(privateDraft, storage().composerDraft.load())
    }

    @Test fun assistantAndQuickRecoveryArePrivateToOneDeploymentAndAccount() {
        val active = storage()
        active.quickFailures.save("Private voice command")
        active.assistantTasks.write("Private assistant operation")
        assertTrue(files.values.none { it.decodeToString().contains("Private") })
        listOf(storage(other), storage(deployment = "other")).forEach {
            assertNull(it.quickFailures.load())
            assertNull(it.assistantTasks.read())
        }
        active.close()
        assertThrows(IllegalStateException::class.java) { active.quickFailures.save("stale") }
        assertThrows(IllegalStateException::class.java) { active.assistantTasks.read() }
        assertEquals("Private voice command", storage().quickFailures.load())
        assertEquals("Private assistant operation", storage().assistantTasks.read())
    }

    @Test fun closingStorageRevokesExistingHandlesAndRetainsTheOriginalDraft() {
        val signedIn = storage()
        val draft = signedIn.composerDraft
        draft.save("Keep this draft")
        signedIn.close()

        assertThrows(IllegalStateException::class.java) { draft.load() }
        assertThrows(IllegalStateException::class.java) { draft.save("Stale write") }
        assertThrows(IllegalStateException::class.java) { draft.clear() }
        assertThrows(IllegalStateException::class.java) { signedIn.activity.save("Stale command") }
        assertEquals("Keep this draft", storage().composerDraft.load())
    }

    @Test fun offlineCommandReplaysOnceForItsOriginalAccountAndDeployment() = runTest {
        val originalTransport = TestActivityTransport(at)
        val original = activity(originalTransport, storage())
        original.refresh()
        originalTransport.online = false

        assertTrue(original.command(ActivityKind.Start, name = "Offline appointment"))
        assertTrue(original.state.value.pending)
        val queued = originalTransport.attempts.single()

        val foreignTransport = TestActivityTransport(at)
        val otherAccount = activity(foreignTransport, storage(other))
        val otherDeployment = activity(foreignTransport, storage(deployment = "another deployment"))
        assertNull(otherAccount.state.value.snapshot)
        assertNull(otherDeployment.state.value.snapshot)
        otherAccount.refresh()
        otherDeployment.refresh()
        assertTrue(foreignTransport.attempts.isEmpty())

        val returningTransport = TestActivityTransport(at)
        val returning = activity(returningTransport, storage())
        assertTrue(returning.state.value.pending)
        assertNull(returning.state.value.snapshot)
        returning.refresh()
        activity(returningTransport, storage()).refresh()

        assertEquals(listOf(queued), returningTransport.attempts)
        assertFalse(returning.state.value.pending)
    }

    @Test fun savedDraftsReturnForTheOriginalOwnerAndIgnoreLegacySavedState() = runTest {
        val dispatcher = StandardTestDispatcher(testScheduler)
        Dispatchers.setMain(dispatcher)
        val viewModels = ViewModelStore()
        try {
            val repository = TimeboxRepository(plannerApi(), dispatcher)
            val completion = TaskCompletion(RepositoryTaskCompletionTransport(repository))
            val readiness = createReadyToPlanCoordinator(repository, backgroundScope)
            val legacyComposer = SavedStateHandle(mapOf(
                "battlePlan.composer.visible" to true,
                "battlePlan.composer.title" to "Legacy Composer",
            ))
            val legacyDetail = SavedStateHandle(mapOf(
                "taskDetail.draft.editing" to true,
                "taskDetail.draft.taskId" to 10,
                "taskDetail.draft.baselineVersion" to 1,
                "taskDetail.draft.title" to "Legacy Task Detail",
            ))
            fun composer(accountStorage: AccountStorage) = BattlePlanViewModel(
                repository, completion, legacyComposer, readinessCoordinator = readiness,
                draftStorage = accountStorage.composerDraft,
            ).also { viewModels.put("composer", it) }
            fun detail(accountStorage: AccountStorage) = TaskDetailViewModel(
                repository, completion, legacyDetail, draftStorage = accountStorage.taskDetailDraft,
            ).also { viewModels.put("detail", it); it.load(10); runCurrent() }

            composer(storage()).run {
                assertFalse(state.value.showComposer)
                setComposerVisible(true)
                updateComposerDraft(TaskComposerDraft(title = "Account Composer", subtasks = listOf("Subtask")))
            }
            detail(storage()).run {
                assertEquals("Server task", state.value.title)
                startEditing()
                setTitle("Account Task Detail")
            }
            viewModels.clear()

            assertFalse(composer(storage(other)).state.value.showComposer)
            assertEquals("Server task", detail(storage(other)).state.value.title)
            viewModels.clear()

            composer(storage()).run {
                assertTrue(state.value.showComposer)
                assertEquals("Account Composer", state.value.composerDraft.title)
                assertEquals(listOf("Subtask"), state.value.composerDraft.subtasks)
                discardComposer()
            }
            detail(storage()).run {
                assertTrue(state.value.editing)
                assertTrue(state.value.dirty)
                assertEquals("Account Task Detail", state.value.title)
                discardChanges()
            }
            assertNull(storage().composerDraft.load())
            assertNull(storage().taskDetailDraft.load())
            assertEquals("Legacy Composer", legacyComposer.get<String>("battlePlan.composer.title"))
            assertEquals("Legacy Task Detail", legacyDetail.get<String>("taskDetail.draft.title"))
        } finally {
            viewModels.clear()
            Dispatchers.resetMain()
        }
    }

    private fun activity(transport: ActivityTransport, storage: AccountStorage) = ActivityRepository(
        transport, storage.activity, wallTime = { Instant.parse(at).toEpochMilli() }, monotonicTime = { 0 }, retainSnapshot = false,
    )

    private fun plannerApi(): TimeboxApi {
        val task = BattleTaskDto(
            id = 10, title = "Server task", description = "", readyToPlan = false, status = "open", position = 0,
            createdAt = at, updatedAt = at, version = 1,
        )
        return Proxy.newProxyInstance(TimeboxApi::class.java.classLoader, arrayOf(TimeboxApi::class.java)) { _, method, _ ->
            when (method.name) {
                "listBattleTasks" -> BattleTaskListDto(listOf(task), "UTC", at)
                "listProjects" -> emptyList<ProjectDto>()
                "listTaskTypes" -> emptyList<TaskTypeDto>()
                else -> error("Unexpected request ${method.name}")
            }
        } as TimeboxApi
    }

    private class TestActivityTransport(at: String) : ActivityTransport {
        var online = true
        val attempts = mutableListOf<ActivityCommandDto>()
        private var snapshot = ActivitySnapshotDto(
            offlineReady = true, cursor = 0, serverAt = at, reportingTimezone = "UTC",
            current = null, records = emptyList(), taskTypes = listOf(TaskTypeDto(1, "Activity")),
        )

        override suspend fun read() = snapshot

        override suspend fun execute(command: ActivityCommandDto): ActivitySnapshotDto {
            attempts += command
            if (!online) throw IOException("Offline")
            snapshot = snapshot.copy(cursor = snapshot.cursor + 1)
            return snapshot.copy(acknowledgement = ActivityAcknowledgementDto(command.operationId, ActivityOutcome.Applied))
        }
    }
}
