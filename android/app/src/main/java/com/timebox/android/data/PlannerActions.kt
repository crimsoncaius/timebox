package com.timebox.android.data

import com.timebox.android.data.remote.*
import kotlinx.serialization.json.*

internal val plannerJson = Json { encodeDefaults = true; ignoreUnknownKeys = true }
internal inline fun <reified T> T.fields() = plannerJson.encodeToJsonElement(this).jsonObject
private inline fun <reified T> T.patch(fields: JsonObject): T =
    plannerJson.decodeFromJsonElement(JsonObject(fields() + fields))

internal fun JsonObject.resolveIds(ids: Map<Int,Int>): JsonObject {
    fun resolve(key: String, item: JsonElement): JsonElement = when(item) {
        is JsonObject -> JsonObject(item.mapValues { resolve(it.key, it.value) })
        is JsonArray -> JsonArray(item.map { resolve(key,it) })
        else -> if (key == "target" || key.endsWith("_id") || key == "ids")
            item.jsonPrimitive.intOrNull?.let { ids[it] }?.let(::JsonPrimitive) ?: item else item
    }
    return resolve("",this).jsonObject
}

/** Build this from the Task as it was before completion. The server restores its own record. */
internal fun BattleTask.localUndoToken(operation: String) = "local:" + buildJsonObject {
    put("operation", operation); put("previous", status.wire)
    putJsonObject("restored") {
        put("is_blocked", isBlocked); put("blocking_reason", blockingReason)
        put("ready_to_plan", readyToPlan); put("reminder_at", reminderAt?.toString())
    }
}

internal fun JsonObject.number(key: String) = get(key)?.jsonPrimitive?.intOrNull
internal fun JsonObject.text(key: String) = get(key)?.jsonPrimitive?.contentOrNull
internal fun JsonObject.previous(keys: Set<String>) = JsonObject(keys.associateWith { get(it) ?: JsonNull })

internal class PlannerProjection(state: BattlePlanDiskState) {
    val rows = state.tasks?.items.orEmpty().associateByTo(linkedMapOf()) { it.id }
    val projects = state.projects.toMutableList()
    val days = state.days.associateByTo(linkedMapOf()) { it.date }
    val recurring = state.recurring.toMutableMap()
    val types = state.taskTypes.toMutableList()
    private val aliases = state.localIds.filterKeys { it !in state.otherIds }.entries.associate { it.value to it.key }
    init {
        val drafts = state.operations.filter { it.pending && it.expectedTitle == null && it.action == null }.map { it.localId }
        val visibleIds = state.localIds - drafts.toSet()
        val pending = state.operations.filter { it.pending }
        val undone = pending.filter { it.action?.text("kind") in setOf("undo", "undo_trash") }
            .map { it.action!!.getValue("values").jsonObject.text("operation") }.toSet()
        for (op in pending) {
            if (op.operationId in undone) continue
            if (op.action == null && op.expectedTitle != null) {
                val id = visibleIds[op.localId] ?: op.localId
                rows[id]?.let { rows[id] = it.copy(title = op.title) }
                continue
            }
            val action = op.action?.resolveIds(visibleIds)
            val kind = action?.text("kind") ?: "create"
            val values = action?.get("values")?.jsonObject ?: buildJsonObject { put("title",op.title) }
            val id = action?.number("target") ?: visibleIds[op.localId] ?: op.localId
            val at = op.acceptedAt
            val row = rows[id]
            val parentId = values.number("parent_id")
            when(kind) {
                "create" -> if (parentId != null) {
                    rows[parentId]?.let { parent ->
                        val child = SubtaskDto(id,parent.id,op.title,false,false,parent.subtasks.size,at,at)
                        rows[parent.id] = parent.copy(subtasks = parent.subtasks + child)
                    }
                } else if (row == null) {
                    rows[id] = BattleTaskDto(id=id,title=op.title,description="",readyToPlan=false,completionGeneration=0,
                        status="open",position=(rows.values.filter { it.status == (values.text("status") ?: "open") }.maxOfOrNull { it.position } ?: 0)+1,createdAt=at,updatedAt=at)
                        .patch(JsonObject(values + op.receipt?.created(0).orEmpty()))
                }
                "edit","check" -> if (row != null) {
                    // The latest explicit choice replaces a path queued with the new Task.
                    val current = if ("task_type_id" in values) row.copy(taskTypePath = null) else row
                    rows[id] = current.patch(values)
                } else {
                    rows.values.firstOrNull { parent -> parent.subtasks.any { it.id == id } }?.let { parent ->
                        rows[parent.id] = parent.copy(subtasks=parent.subtasks.map {
                            if (it.id != id) it else it.patch(values).let { s -> s.copy(effectivelyResolved=s.checked) }
                        })
                    }
                }
                "type_create", "type_edit" -> {
                    if (kind == "type_edit") {
                        val old = checkNotNull(action).getValue("expected").jsonObject.text("name")!!
                        types.replaceAll { type ->
                            if (type.id == id || type.name.startsWith("$old/"))
                                type.copy(name = op.title + type.name.removePrefix(old)) else type
                        }
                    }
                    values.getValue("paths").jsonArray.forEachIndexed { index, path ->
                        val local = op.createdIds[index]
                        val key = visibleIds[local] ?: local
                        if (types.none { it.id == key }) types.add(TaskTypeDto(key, path.jsonPrimitive.content))
                    }
                    types.sortBy { it.name }
                    days.replaceAll { _, day -> day.copy(timeBlocks = day.timeBlocks.map { block ->
                        types.find { it.id == block.taskTypeId }?.let { block.copy(taskType = it) } ?: block
                    }) }
                }
                "project_create" -> projects.add(ProjectDto(id,op.title,at,at))
                "project_edit" -> projects.replaceAll { if (it.id == id) it.patch(values) else it }
                "project_order" -> {
                    val order = values.getValue("ids").jsonArray.map { it.jsonPrimitive.int }
                    projects.sortBy { order.indexOf(it.id) }
                }
                "trash" -> if (rows.remove(id) == null) {
                    rows.values.find { t -> t.subtasks.any { it.id == id } }?.let { parent ->
                        rows[parent.id] = parent.copy(subtasks = parent.subtasks.filterNot { it.id == id })
                    }
                }
                "archive" -> values.getValue("placements").jsonArray.forEach { item ->
                    rows.remove(item.jsonObject.number("task_id"))
                }
                "order" -> values.getValue("placements").jsonArray.forEach { item ->
                    rows[item.jsonObject.number("task_id")]?.let { rows[it.id] = it.patch(item.jsonObject) }
                }
                "complete","reopen","undo" -> if (row != null) {
                    val done = kind == "complete"
                    val generation = row.completionGeneration?.let { if (done) it else it + 1 }
                    if (kind == "undo" && pending.any { it.operationId == values.text("operation") }) {
                        // Both commands still run, even though their visible effects cancel.
                        rows[id] = row.copy(completionGeneration = generation)
                        continue
                    }
                    if (done) {
                        val captured = java.time.Instant.parse(values.text("captured_at"))
                        days.replaceAll { _, day ->
                            val blocks = day.timeBlocks.filterNot { block ->
                                if (block.taskId != id || block.lane != "planned" || block.id == values.number("keep_id")) false
                                else {
                                    val start = block.startAt?.let(java.time.Instant::parse) ?: java.time.LocalDate.parse(day.date)
                                        .atStartOfDay().plusMinutes(block.startMinute.toLong()).atZone(java.time.ZoneId.of(day.meta.timezone)).toInstant()
                                    start > captured
                                }
                            }
                            day.copy(timeBlocks=blocks,plannedMinutes=blocks.sumOf { it.endMinute-it.startMinute })
                        }
                    }
                    rows[id] = row.copy(completionGeneration=generation, status=if (done) "completed" else values.text("previous") ?: "open",
                        readyToPlan=false,isBlocked=false,blockingReason=null,reminderAt=null,
                        completedAt=values.text("captured_at"),subtasks=row.subtasks.map { it.copy(effectivelyResolved=done || it.checked) })
                        // Show what the server will restore. Undo queued by an older version lacks it.
                        .let { task -> (values["restored"] as? JsonObject)?.let { task.patch(it) } ?: task }
                }
                else -> {
                    val placements = values["placements"]?.jsonArray ?: listOf(values)
                    placements.forEachIndexed { i, item ->
                        val p = JsonObject(item.jsonObject + op.receipt?.created(i).orEmpty())
                        val local = op.createdIds.getOrNull(i) ?: id
                        val date = action?.text("date") ?: p.text("date") ?: return@forEachIndexed
                        block(date,state.serverId(local) ?: local,kind,p)
                    }
                }
            }
        }
    }

    private fun block(date: String, id: Int, kind: String, data: JsonObject) {
        val day = days[date] ?: return
        val old = day.timeBlocks.find { it.id == id }
        val blocks = day.timeBlocks.filterNot { it.id == id }.toMutableList()
        if (kind != "block_delete") {
            val taskId = if ("task_id" in data) data.number("task_id") else old?.taskId
            val task = rows[taskId] ?: recurring[date]?.find { it.id == taskId }
            val path = data.text("task_type_path")
            val typeId = data.number("task_type_id") ?: old?.taskTypeId ?: task?.taskTypeId.takeIf { path == null }
            val unspecified = types.find { it.name == "unspecified" } ?: TaskTypeDto(0,"unspecified")
            // The server adds a new path with the block. Show its name without adding it to the catalog.
            val type = if (data.number("task_type_id") == null && old != null) old.taskType
                else types.find { it.id == typeId } ?: path?.let { name ->
                    types.find { it.name == name } ?: TaskTypeDto(typeId ?: unspecified.id,name)
                } ?: unspecified
            val block = (old ?: TimeBlockDto(id,lane="planned",taskTypeId=type.id,taskType=type,
                startMinute=0,endMinute=0)).patch(JsonObject(data.filterNot { it.key == "task_type_id" }))
            blocks.add(block.copy(taskType=type,taskTypeId=type.id,
                task=task?.let { LinkedTaskDto(it.id,it.title,it.status,it.taskTypeId) },
                startAt=null,endAt=null,startPosition=null,endPosition=null,preciseDurationMinutes=null))
            if (task != null && old == null) {
                val updated = task.copy(readyToPlan=false,plannedDates=(task.plannedDates+date).distinct())
                if (task.id in rows) rows[task.id] = updated
                recurring.replaceAll { _, list -> list.map { if (it.id == task.id) updated else it } }
            }
        }
        days[date] = day.copy(timeBlocks=blocks.sortedBy { it.startMinute },
            plannedMinutes=blocks.filter { it.lane == "planned" }.sumOf { it.endMinute-it.startMinute })
    }
    fun task(row: BattleTaskDto, original: BattleTask?): BattleTask {
        val project = row.projectId?.let { id -> projects.find { it.id == id } }
        val type = row.taskTypeId?.let { id -> types.find { it.id == id } }
            ?: row.taskTypePath?.let { path -> types.find { it.name == path } ?: TaskTypeDto(row.taskTypeId ?: 0, path) }
        val model = if (original != null && row.project == project && row.taskType == type) original
            else row.copy(project = project, taskType = type).toModel()
        return aliases[row.id]?.let { model.copy(localId = it) } ?: model
    }
}
