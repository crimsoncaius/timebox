package com.timebox.android.data

import com.timebox.android.data.remote.BattleTaskDto
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive

/**
 * What a rejected Task change asked for and how the Task is now. iPhone and web use the same wording.
 * Returns null for changes without a before-and-after state.
 */
internal fun BattlePlanRecord.review(target: Int, tasks: Collection<BattleTaskDto>): String? {
    fun status(value: String?) = when (value) { "completed" -> "Done"; "in_progress" -> "Active"; else -> "To Do" }
    fun checked(value: Boolean) = if (value) "Checked" else "Unchecked"

    val action = action ?: return null
    val values = action["values"]?.jsonObject ?: return null
    val before = (action["expected"] as? JsonObject)?.get("status")?.takeUnless { it == JsonNull }?.jsonPrimitive?.content
    val from = before?.let { "${status(it)} → " }.orEmpty()
    val change = when (action.text("kind")) {
        "complete" -> "Complete Task · ${from}Done"
        "reopen" -> "Reopen Task · ${from}To Do"
        "undo" -> "Undo completion · Done → ${status(values.text("previous"))}"
        "check" -> (values["checked"]?.jsonPrimitive?.booleanOrNull == true).let {
            "${if (it) "Check" else "Uncheck"} Subtask · ${checked(it)}"
        }
        "trash" -> "Move to Trash · In Trash"
        "undo_trash" -> "Restore from Trash · In Tasks"
        else -> return null
    }
    val task = tasks.find { it.id == target }
    val child = tasks.firstNotNullOfOrNull { row -> row.subtasks.find { it.id == target } }
    val current = when {
        task != null -> status(task.status) + if (task.isBlocked)
            " · Blocked" + task.blockingReason?.takeIf(String::isNotEmpty)?.let { ": $it" }.orEmpty() else ""
        child != null -> checked(child.checked)
        else -> "No longer in Tasks"
    }
    return "${task?.title ?: child?.title ?: title}\nYour change: $change\nIn Tasks: $current"
}
