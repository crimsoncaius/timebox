package com.timebox.android.data

import com.timebox.android.data.remote.BattlePlanReceiptDto
import com.timebox.android.data.remote.BattleTaskDto
import com.timebox.android.data.remote.BattleTaskListDto
import com.timebox.android.data.remote.DayDto
import com.timebox.android.data.remote.DayMetaDto
import com.timebox.android.data.remote.TaskTypeDto
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.jsonObject
import org.junit.Assert.assertEquals
import org.junit.Test

/** Follow-ups to a record created offline, and edits queued beside a conflict. */
class PlannerReplayTest {
    private val at = "2026-04-05T02:00:00Z"
    private val date = "2026-04-05"

    private fun data(text: String) = Json.parseToJsonElement(text).jsonObject

    private fun op(id: String, local: Int, action: String, vararg created: Int) =
        BattlePlanRecord(id, local, id, null, at, action = data(action), createdIds = created.toList())

    private fun placement(id: Int, position: Int, status: String = "open") =
        """{"task_id":$id,"status":"$status","position":$position,"is_blocked":false}"""

    private fun order(id: String, local: Int, next: List<String>, previous: List<String>) = op(id, local,
        """{"kind":"order","values":{"placements":$next},"expected":{"placements":$previous}}""")

    private fun relaunch(state: BattlePlanDiskState): BattlePlanDiskState =
        Json.decodeFromString(Json.encodeToString(state))

    private fun BattlePlanDiskState.rejected() = operations.filter { it.rejected }.map { it.operationId }
    private fun BattlePlanDiskState.sent(id: String) =
        operations.single { it.operationId == id }.action!!.resolveIds(localIds)
    private fun BattlePlanDiskState.block() = PlannerProjection(this).days.getValue(date).timeBlocks.single()

    @Test fun `Undo of a saved completion shows the state it will restore`() {
        val before = BattleTaskDto(5, title = "Submit expenses", description = "", readyToPlan = true, isBlocked = true,
            blockingReason = "Need receipt: March", status = "in_progress", reminderAt = "2026-04-06T02:00:00Z",
            position = 0, createdAt = at, updatedAt = at, completionGeneration = 3)
        val undo = data(before.toModel().localUndoToken("saved").removePrefix("local:"))
        // The completion already left the queue, so only the Undo can say what it restores.
        val done = before.copy(status = "completed", completedAt = at, readyToPlan = false, isBlocked = false,
            blockingReason = null, reminderAt = null)
        fun row(values: kotlinx.serialization.json.JsonObject) = PlannerProjection(relaunch(BattlePlanDiskState(
            tasks = BattleTaskListDto(listOf(done), "UTC", at),
            operations = listOf(op("undo", 5, """{"kind":"undo","target":5,"values":$values}""")),
        ))).rows.getValue(5)
        assertEquals(before.copy(completionGeneration = 4), row(undo))
        // An Undo queued by an older version has no restored state.
        assertEquals(false, row(kotlinx.serialization.json.JsonObject(undo - "restored")).isBlocked)
    }

    @Test fun `rejected Task changes name the Task with its saved and current state`() {
        val task = BattleTaskDto(5, title = "Final report", description = "", readyToPlan = false, isBlocked = true,
            blockingReason = "Need receipt", status = "open", position = 0, createdAt = at, updatedAt = at)
        fun review(kind: String, values: String = "{}", expected: String = "{}", tasks: List<BattleTaskDto> = listOf(task)) =
            op("Write report", 5, """{"kind":"$kind","target":5,"values":$values,"expected":$expected}""").review(5, tasks)
        val current = "In Tasks: To Do · Blocked: Need receipt"
        assertEquals("Final report\nYour change: Complete Task · Active → Done\n$current",
            review("complete", expected = """{"status":"in_progress"}"""))
        assertEquals("Final report\nYour change: Reopen Task · Done → To Do\n$current",
            review("reopen", expected = """{"status":"completed"}"""))
        assertEquals("Final report\nYour change: Undo completion · Done → Active\n$current",
            review("undo", """{"operation":"saved","previous":"in_progress"}"""))
        assertEquals("Write report\nYour change: Uncheck Subtask · Unchecked\nIn Tasks: No longer in Tasks",
            review("check", """{"checked":false}""", tasks = emptyList()))
        assertEquals(null, review("edit", """{"title":"New"}"""))
    }

    @Test fun `stale Project move keeps other work in that Project`() {
        for (project in listOf(8, -1)) {
            val state = relaunch(BattlePlanDiskState(operations = listOfNotNull(
                op("project", -1, """{"kind":"project_create","values":{"name":"Prep"}}""", -1).takeIf { project < 0 },
                op("move", 1, """{"kind":"edit","target":1,"values":{"project_id":$project},"expected":{"project_id":null}}"""),
                op("again", 1, """{"kind":"edit","target":1,"values":{"project_id":null},"expected":{"project_id":$project}}"""),
                op("badges", -2, """{"kind":"create","values":{"title":"Order guest badges","project_id":$project}}""", -2),
                op("other", 2, """{"kind":"edit","target":2,"values":{"project_id":$project},"expected":{"project_id":null}}"""),
                op("child", -3, """{"kind":"create","values":{"title":"Print","parent_id":-2}}""", -3),
            )).reject("move"))
            assertEquals(listOf("move", "again"), state.rejected())
        }
    }

    @Test fun `rejected Project still rejects work that needs it`() {
        val state = BattlePlanDiskState(operations = listOf(
            op("project", -1, """{"kind":"project_create","values":{"name":"Prep"}}""", -1),
            op("task", -2, """{"kind":"create","values":{"title":"Badges","project_id":-1}}""", -2),
            order("order", -3, listOf(placement(-2, 0)), listOf(placement(-2, 1))),
            op("block", -4, """{"kind":"block_create","date":"$date","values":{"task_id":-2}}""", -4),
            op("free", 4, """{"kind":"edit","target":4,"values":{"title":"Free"}}"""),
        ))
        assertEquals(listOf("project", "task", "order", "block"), state.reject("project").rejected())
    }

    @Test fun `stale order leaves a rename and the rename leaves the order`() {
        val state = BattlePlanDiskState(operations = listOf(
            order("first", -1, listOf(placement(2, 0), placement(1, 1)), listOf(placement(2, 1), placement(1, 0))),
            BattlePlanRecord("rename", 1, "AA", "A", at),
            order("second", -2, listOf(placement(1, 0), placement(2, 1)), listOf(placement(1, 1), placement(2, 0))),
            order("elsewhere", -3, listOf(placement(9, 0)), listOf(placement(9, 3))),
        ))
        assertEquals(listOf("first", "second"), state.reject("first").rejected())
        assertEquals(listOf("rename"), state.reject("rename").rejected())
    }

    @Test fun `order of a new Task expects its assigned position`() {
        val row = BattleTaskDto(1, title = "A", description = "", readyToPlan = false, status = "open",
            position = 3, createdAt = at, updatedAt = at)
        val base = BattlePlanDiskState(revision = 1, tasks = BattleTaskListDto(listOf(row), "UTC", at), capturedAt = at)
        for (create in listOf(op("create", -1, """{"kind":"create","values":{"title":"Call supplier"}}""", -1),
            BattlePlanRecord("create", -1, "Call supplier", null, at))) {
            val offline = base.copy(operations = listOf(create))
            assertEquals(4, PlannerProjection(offline).rows.getValue(-1).position)
            val queued = relaunch(offline.copy(operations = offline.operations + listOf(
                order("active", -2, listOf(placement(1, 0), placement(-1, 0, "in_progress")), listOf(placement(1, 3), placement(-1, 4))),
                order("back", -3, listOf(placement(-1, 0)), listOf(placement(-1, 0, "in_progress"))),
                BattlePlanRecord("rename", 1, "AA", "A", at),
            )))
            val receipt = BattlePlanReceiptDto("create", 7, 2, data("""{"created":[{"position":5,"task_type_id":null}]}"""))
            val saved = relaunch(queued.mergeReceipts(listOf(receipt)))
            assertEquals(data("""{"placements":[${placement(1, 3)},${placement(7, 5)}]}"""), saved.sent("active")["expected"])
            assertEquals(data("""{"placements":[${placement(1, 0)},${placement(7, 0, "in_progress")}]}"""), saved.sent("active")["values"])
            assertEquals(data("""{"placements":[${placement(7, 0, "in_progress")}]}"""), saved.sent("back")["expected"])
            // Until the matching snapshot arrives, another edit starts from the assigned position too.
            assertEquals(5, PlannerProjection(offline.mergeReceipts(listOf(receipt))).rows.values.last().position)
            assertEquals(saved, saved.mergeReceipts(listOf(receipt)))
        }
    }

    @Test fun `a queued type path shows until an explicit choice replaces it`() {
        val base = BattlePlanDiskState(revision = 1, tasks = BattleTaskListDto(emptyList(), "UTC", at), capturedAt = at)
        val create = op("create", -1, """{"kind":"create","values":{"title":"Call supplier","task_type_path":"studio/prep"}}""", -1)
        val offline = relaunch(base.copy(operations = listOf(create)))
        fun shown(state: BattlePlanDiskState) = PlannerProjection(state).let { it.task(it.rows.values.single(), null) }
        assertEquals("studio/prep", shown(offline).taskType?.name)
        assertEquals(null, shown(offline).taskTypeId)
        val receipt = BattlePlanReceiptDto("create", 7, 2, data("""{"created":[{"position":1,"task_type_id":30}]}"""))
        for (choice in listOf("null", "2")) {
            val edited = relaunch(offline.copy(taskTypes = listOf(TaskTypeDto(2, "writing")), operations = listOf(create,
                op("edit", -1, """{"kind":"edit","target":-1,"values":{"task_type_id":$choice},"expected":{"task_type_id":null}}"""))))
            assertEquals(if (choice == "2") "writing" else null, shown(edited).taskType?.name)
            val sent = edited.mergeReceipts(listOf(receipt)).sent("edit")
            assertEquals(30, sent.getValue("expected").jsonObject.number("task_type_id"))
            assertEquals(data("""{"task_type_id":$choice}"""), sent["values"])
        }
        assertEquals("studio/prep", shown(offline.mergeReceipts(listOf(receipt))).taskType?.name)
    }

    @Test fun `follow-ups to a block expect its assigned type`() {
        val day = DayDto(date = date, timeBlocks = emptyList(), meta = DayMetaDto("UTC", date, at))
        val base = BattlePlanDiskState(revision = 1, days = listOf(day), taskTypes = listOf(TaskTypeDto(2, "unspecified")))
        val keys = setOf("start_minute", "end_minute", "task_type_id", "task_id", "name", "note")
        val create = op("create", -1, """{"kind":"block_create","date":"$date","values":{"name":"Review footage",
            "task_type_id":null,"task_type_path":"studio prep","start_minute":60,"end_minute":90}}""", -1)
        val receipt = BattlePlanReceiptDto("create", 11, 2, data("""{"created":[{"task_type_id":30}]}"""))
        for (kind in listOf("block_edit", "block_delete")) {
            var state = base.copy(operations = listOf(create))
            assertEquals("studio prep", state.block().taskType.name)
            fun queue(id: String, kind: String, values: String) {
                val expected = state.block().fields().previous(keys)
                state = state.copy(operations = state.operations +
                    op(id, -1, """{"kind":"$kind","date":"$date","target":-1,"values":$values,"expected":$expected}"""))
            }
            queue("note", "block_edit", """{"note":"Bring cards"}""")
            assertEquals("studio prep", state.block().taskType.name)
            queue("type", "block_edit", """{"task_type_id":2}""")
            assertEquals("unspecified", state.block().taskType.name)
            queue("last", kind, "{}")
            val saved = relaunch(relaunch(state).mergeReceipts(listOf(receipt)))
            val sent = listOf("note", "type", "last").map { saved.sent(it) }
            assertEquals(listOf(11, 11, 11), sent.map { it.number("target") })
            assertEquals(listOf(30, 30, 2), sent.map { it.getValue("expected").jsonObject.number("task_type_id") })
            assertEquals(data("""{"note":"Bring cards"}"""), sent[0]["values"])
        }
        val acknowledged = base.copy(operations = listOf(create)).mergeReceipts(listOf(receipt)).block()
        assertEquals(listOf(11, 30, "studio prep"), listOf(acknowledged.id, acknowledged.taskTypeId, acknowledged.taskType.name))
    }

    @Test fun `assigned values reach only their own record and old receipts change nothing`() {
        fun delete(id: String, target: Int) = op(id, target,
            """{"kind":"block_delete","date":"$date","target":$target,"values":{},"expected":{"task_type_id":null}}""")
        val state = BattlePlanDiskState(revision = 1, operations = listOf(
            op("plan", -1, """{"kind":"plan","values":{"placements":[{"task_id":1},{"task_id":3}]}}""", -1, -2),
            delete("a", -1), delete("b", -2), delete("c", 21)))
        fun types(result: String) = state.mergeReceipts(listOf(BattlePlanReceiptDto("plan", 21, 2, data(result)))).let { next ->
            listOf("a", "b", "c").map { next.sent(it).getValue("expected").jsonObject["task_type_id"] }
        }
        assertEquals("[5, 6, null]", types("""{"ids":[21,22],"created":[{"task_type_id":5},{"task_type_id":6}]}""").toString())
        assertEquals(List(3) { JsonNull }, types("""{"ids":[21,22]}"""))
    }
}
