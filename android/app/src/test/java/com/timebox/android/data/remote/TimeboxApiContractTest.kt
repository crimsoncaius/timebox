package com.timebox.android.data.remote

import org.junit.Assert.assertEquals
import org.junit.Test
import retrofit2.http.DELETE
import retrofit2.http.GET
import retrofit2.http.PATCH
import retrofit2.http.POST
import retrofit2.http.Body
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue

class TimeboxApiContractTest {
    @Test
    fun `Battle Plan and recurring methods retain backend paths and verbs`() {
        val expected = mapOf(
            "commitPlan" to "POST days/plan",
            "listProjects" to "GET projects",
            "createProject" to "POST projects",
            "patchProject" to "PATCH projects/{projectId}",
            "deleteProject" to "DELETE projects/{projectId}",
            "listBattleTasks" to "GET tasks",
            "createBattleTask" to "POST tasks",
            "patchBattleTask" to "PATCH tasks/{taskId}",
            "checkSubtask" to "POST subtasks/{subtaskId}/check",
            "uncheckSubtask" to "POST subtasks/{subtaskId}/uncheck",
            "completeBattleTask" to "POST tasks/{taskId}/complete",
            "reopenBattleTask" to "POST tasks/{taskId}/reopen",
            "undoBattleTaskCompletion" to "POST tasks/{taskId}/undo-completion",
            "startActualBlock" to "POST actual-blocks/start",
            "createActualBlock" to "POST actual-blocks",
            "getActualBlock" to "GET actual-blocks/{actualBlockId}",
            "getActiveActualBlock" to "GET actual-blocks/active",
            "patchActualBlock" to "PATCH actual-blocks/{actualBlockId}",
            "finishActualBlock" to "POST actual-blocks/{actualBlockId}/finish",
            "deleteActualBlock" to "DELETE actual-blocks/{actualBlockId}",
            "reorderBattleTasks" to "POST tasks/reorder",
            "archiveCompletedBattleTasks" to "POST tasks/archive-completed",
            "unarchiveBattleTask" to "POST tasks/{taskId}/unarchive",
            "trashBattleTask" to "DELETE tasks/{taskId}",
            "restoreBattleTask" to "POST tasks/{taskId}/restore",
            "permanentlyDeleteBattleTask" to "DELETE tasks/{taskId}/permanent",
            "listDueReminders" to "GET reminders/due",
            "claimReminder" to "POST reminders/{taskId}/claim",
            "acknowledgeReminder" to "POST reminders/{taskId}/delivered",
            "releaseReminder" to "POST reminders/{taskId}/release",
            "previewRecurrence" to "POST recurring-templates/preview",
            "listRecurringTemplates" to "GET recurring-templates",
            "createRecurringTemplate" to "POST recurring-templates",
            "getRecurringTemplate" to "GET recurring-templates/{templateId}",
            "patchRecurringTemplate" to "PATCH recurring-templates/{templateId}",
            "pauseRecurringTemplate" to "POST recurring-templates/{templateId}/pause",
            "resumeRecurringTemplate" to "POST recurring-templates/{templateId}/resume",
            "endRecurringTemplate" to "POST recurring-templates/{templateId}/end",
            "deleteRecurringTemplate" to "DELETE recurring-templates/{templateId}",
        )
        val actual = TimeboxApi::class.java.declaredMethods.mapNotNull { method ->
            val contract = method.getAnnotation(GET::class.java)?.let { "GET ${it.value}" }
                ?: method.getAnnotation(POST::class.java)?.let { "POST ${it.value}" }
                ?: method.getAnnotation(PATCH::class.java)?.let { "PATCH ${it.value}" }
                ?: method.getAnnotation(DELETE::class.java)?.let { "DELETE ${it.value}" }
            contract?.let { method.name to it }
        }.toMap().filterKeys(expected::containsKey)

        assertEquals(expected, actual)

        val completion = TimeboxApi::class.java.declaredMethods.single { it.name == "completeBattleTask" }
        assertFalse(completion.parameterAnnotations.flatten().any { it is Body })
        for (name in listOf("checkSubtask", "uncheckSubtask")) {
            val check = TimeboxApi::class.java.declaredMethods.single { it.name == name }
            assertEquals(1, check.parameterAnnotations.flatten().count { it is Body })
        }
        assertEquals("""{"expected_title":"Check brief"}""",
            ApiFactory.json.encodeToString(SubtaskCheckDto.serializer(), SubtaskCheckDto("Check brief")))
        assertTrue(actual.values.none { "complete-as-planned" in it || it.endsWith("/completion") })
    }
}
