package com.timebox.android.ui.assistant

import kotlinx.serialization.json.*
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.util.UUID

internal fun JsonObject.text(key: String): String = getValue(key).jsonPrimitive.let { check(it.isString); it.content }
internal fun JsonObject.optionalText(key: String): String? = get(key)?.takeUnless { it == JsonNull }?.jsonPrimitive?.let { check(it.isString); it.content }
internal fun JsonObject.uuid(key: String): String = text(key).also { check(UUID.fromString(it).toString() == it) }
internal fun JsonObject.integer(key: String): Int = getValue(key).jsonPrimitive.let { check(!it.isString); it.int }
internal fun JsonObject.flag(key: String): Boolean = getValue(key).jsonPrimitive.let { check(!it.isString); it.boolean }
internal fun JsonObject.bounded(bytes: Int) { check(toString().toByteArray(Charsets.UTF_8).size <= bytes) { "Task payload exceeds its bound" } }
internal fun JsonObject.only(vararg keys: String) { check(this.keys.all { it in keys }) { "Unsupported task payload field" } }
private val taskKinds = setOf("ordinary", "occurrence", "quota_tracker", "session")
private val proposalKinds = setOf("ordinary", "subtask", "occurrence", "session", "series")
private val lifecycleActions = setOf("trash_task", "delete_task", "restore_task", "archive_task", "unarchive_task")
private val seriesActions = setOf("pause_series", "end_series", "patch_series")
private val reviewTransitions = lifecycleActions + seriesActions +
    setOf("complete_now", "complete_at", "reopen_task", "remove_subtask", "move_subtask")
private val seriesFields = setOf("frequency", "interval", "weekdays", "month_day", "quota_count", "start_date",
    "end_date", "cycle_limit", "checklist_titles", "keep_unfinished_overdue", "preplanning_mode",
    "preplanning_schedule", "generation_start_date")
internal val taskLifecycles = setOf("draft", "pending", "applied", "stale", "cancelled", "replaced", "expired", "invalid", "suspended")
private val reviewFields = setOf("title", "description", "project_id", "task_type_id", "urgency", "importance", "deadline", "reminder_at", "blocked", "blocking_reason", "ready_to_plan", "status", "completed_at", "completion_precision", "completion_local_date", "completion_timezone", "completion", "checked")
private val proposalFields = reviewFields + seriesFields + setOf("state", "position", "parent_id", "quota_tracker_status")

private fun JsonElement.descriptionMarker() = jsonObject.apply {
    only("sha256", "characters", "bytes", "separate_review")
    check(flag("separate_review") && integer("characters") >= 0 && integer("bytes") >= 0)
    check(text("sha256").matches(Regex("[0-9a-f]{64}")))
}

private fun JsonElement.preplanningSchedule() = jsonObject.apply {
    only("slots")
    getValue("slots").jsonArray.forEach { value ->
        val slot = value.jsonObject
        slot.only("key", "weekday", "start_minute", "end_minute")
        slot.optionalText("key")
        slot["weekday"]?.takeUnless { it == JsonNull }?.let { check(slot.integer("weekday") in 0..6) }
        val start = slot.integer("start_minute")
        val end = slot.integer("end_minute")
        check(start in 0..1440 && end in 0..1440 && end - start >= 30)
    }
}

/** A public projection: private text and internal guards cannot enter this model. */
data class AssistantTaskRow(val id: Int, val kind: String, val availability: String, val values: JsonObject) {
    val title get() = values.optionalText("title") ?: "Task #$id"
    companion object {
        fun parse(row: JsonObject): AssistantTaskRow {
            row.only("id", "kind", "availability", "title", "lifecycle", "relevance", "state", "position", "project", "task_type", "ready_to_plan", "blocked", "blocking_reason", "urgency", "importance", "deadline", "reminder_at", "completed_at", "completion_precision", "completion_local_date", "completion_timezone", "parent_id", "series_id", "period", "quota", "subtasks", "subtasks_count", "subtasks_next_cursor", "sessions", "sessions_next_cursor", "matched_subtask_ids", "planned_dates", "planned_dates_complete")
            val id = row.integer("id").also { check(it > 0) }
            val kind = row.text("kind").also { check(it in taskKinds) }
            val available = row.text("availability").also { check(it in setOf("available", "unavailable", "unverified")) }
            if (available != "available") check(row.keys == setOf("id", "kind", "availability"))
            row["title"]?.let { check(row.text("title").isNotBlank()) }
            row.optionalText("lifecycle")?.let { check(it in setOf("incomplete", "completed", "skipped")) }
            row.optionalText("state")?.let { check(it in setOf("active", "archived", "trash")) }
            if ("position" in row) row.integer("position")
            listOf("ready_to_plan", "blocked", "planned_dates_complete").forEach { if (it in row) row.flag(it) }
            row["subtasks"]?.jsonArray?.also { check(it.size <= 20) }?.forEach {
                it.jsonObject.apply {
                    only("id", "title", "checked", "position", "availability"); check(integer("id") > 0)
                    if (optionalText("availability") == "unavailable") check(keys == setOf("id", "availability"))
                    else { check(optionalText("availability") in listOf(null, "available")); text("title"); flag("checked"); if ("position" in this) integer("position") }
                }
            }
            row["sessions"]?.jsonArray?.also { check(it.size <= 20) }?.forEach { parse(it.jsonObject) }
            row["project"]?.takeUnless { it == JsonNull }?.jsonObject?.apply { only("id", "name"); check(integer("id") > 0); text("name") }
            row["task_type"]?.takeUnless { it == JsonNull }?.jsonObject?.apply { only("id", "path"); check(integer("id") > 0); text("path") }
            listOf("reminder_at", "completed_at").forEach { row.optionalText(it)?.let(Instant::parse) }
            row.optionalText("completion_precision")?.let { check(it in setOf("date", "instant", "unknown")) }
            if (row.optionalText("completion_precision") == "date") { LocalDate.parse(row.text("completion_local_date")); ZoneId.of(row.text("completion_timezone")) }
            row["planned_dates"]?.jsonArray?.forEach { LocalDate.parse(it.jsonPrimitive.content) }
            row["deadline"]?.takeUnless { it == JsonNull }?.jsonObject?.apply {
                only("kind", "date", "instant")
                when (text("kind")) { "date" -> { LocalDate.parse(text("date")); check(optionalText("instant") == null) }; "instant" -> { Instant.parse(text("instant")); check(optionalText("date") == null) }; else -> error("Invalid deadline") }
            }
            row["period"]?.jsonObject?.apply { only("start", "end"); check(!LocalDate.parse(text("end")).isBefore(LocalDate.parse(text("start")))) }
            row["quota"]?.jsonObject?.apply { only("required", "completed", "saved_session_count"); keys.forEach { check(integer(it) >= 0) } }
            return AssistantTaskRow(id, kind, available, row)
        }
    }
}

data class AssistantTaskCard(val id: String, val readAt: Instant, val zone: ZoneId, val rows: List<AssistantTaskRow>,
    val count: Int?, val countRelation: String, val partial: Boolean, val limitations: List<String>, val queryAt: Instant?, val hasMore: Boolean) {
    companion object {
        fun parse(data: JsonObject): AssistantTaskCard {
            data.bounded(32 * 1024)
            data.only("run_id", "sequence", "schema_version", "kind", "snapshot_id", "read_at", "reporting_timezone", "query_id", "query_at", "matching_count", "count_relation", "next_cursor", "completeness", "limitations", "rows")
            check(data.integer("schema_version") == 4 && data.text("kind") == "tasks")
            val rows = data.getValue("rows").jsonArray.also { check(it.size <= 20) }.map { AssistantTaskRow.parse(it.jsonObject) }
            check(rows.map { it.id }.distinct().size == rows.size)
            val relation = data.text("count_relation").also { check(it in setOf("exact", "at_least", "unknown")) }
            val count = data["matching_count"]?.takeUnless { it == JsonNull }?.let { data.integer("matching_count").also { check(it >= 0) } }
            check(relation == "unknown" || count != null)
            val completeness = data.text("completeness").also { check(it in setOf("complete", "partial")) }
            val limitations = data.getValue("limitations").jsonArray.map { it.jsonPrimitive.content.also { v -> check(v in setOf("saved_only", "query_limit", "payload_limit", "unverified_readiness", "unavailable")) } }
            return AssistantTaskCard(data.uuid("snapshot_id"), Instant.parse(data.text("read_at")), ZoneId.of(data.text("reporting_timezone")), rows,
                count, relation, completeness == "partial", limitations, data.optionalText("query_at")?.let(Instant::parse), data.optionalText("next_cursor") != null)
        }
    }
}

data class TaskReviewTarget(val target: JsonObject, val kind: String, val title: String, val parent: JsonElement?, val before: JsonObject?, val after: JsonObject, val transitions: List<String>) {
    val id: Int? get() = target["id"]?.jsonPrimitive?.int
    val seriesId: Int? get() = target["series_id"]?.jsonPrimitive?.int
    val identity: String get() = seriesId?.let { "Recurring Task Series #$it" } ?: id?.let { "#$it" } ?: "New ${target.text("ref")}"
    val effectKey: String get() = seriesId?.let { "series:$it" } ?: id?.toString() ?: target.text("ref")
}

/** Immutable reviewed content, separate from lifecycle and execution results. */
data class TaskChangeProposal(val id: String, val operationId: String, val conversationId: String, val runId: String,
    val contentHash: String, val expiresAt: Instant, val zone: ZoneId, val targets: List<TaskReviewTarget>, val effects: JsonObject,
    val references: JsonObject, val descriptionReview: Boolean, val status: String, val sourceCompleted: Boolean,
    val raw: JsonObject) {
    val creationOnly: Boolean get() = targets.all { it.before == null } && targets.any { it.kind == "ordinary" } && targets.all { it.transitions.isEmpty() }

    companion object {
        fun parse(data: JsonObject, fullDescription: Boolean = false): TaskChangeProposal {
            data.bounded(64 * 1024)
            data.only("run_id", "sequence", "schema_version", "proposal_id", "revision", "operation_id", "conversation_id", "originating_run_id", "created_at", "expires_at", "request_anchor", "operations", "review_targets", "side_effects", "references", "description_review_available", "parent_ids", "content_hash", "status", "source_completed_at", "supersedes_proposal_id", "request_intent", "creation_fields")
            check(fullDescription || "request_intent" !in data)
            check(data.integer("schema_version") == 1 && data.integer("revision") == 1)
            val status = data.text("status").also { check(it in taskLifecycles) }
            val hash = data.text("content_hash").also { check(it.matches(Regex("[0-9a-f]{64}"))) }
            Instant.parse(data.text("created_at"))
            val anchor = data.getValue("request_anchor").jsonObject
            Instant.parse(anchor.text("received_at"))
            val operations = data.getValue("operations").jsonArray.also { check(it.size in 1..20) }
            fun identity(value: JsonElement) = value.jsonObject.apply {
                check(keys == setOf("id") || keys == setOf("ref"))
                if ("id" in this) check(integer("id") > 0) else check(text("ref").isNotBlank())
            }
            operations.forEach { value ->
                val op = value.jsonObject
                when (op.text("op")) {
                    "create_task" -> { check(op.keys.all { it in reviewFields || it in setOf("op", "ref") }); check(op.text("ref").isNotBlank()); check(op.text("title").isNotBlank()) }
                    "patch_task" -> { op.only("op", "target", "set"); identity(op.getValue("target")); check(op.getValue("set").jsonObject.isNotEmpty()); check(op.getValue("set").jsonObject.keys.all { it in reviewFields }) }
                    "add_subtask" -> { op.only("op", "parent", "ref", "title"); identity(op.getValue("parent")); check(op.text("ref").isNotBlank()); check(op.text("title").isNotBlank()) }
                    "rename_subtask" -> { op.only("op", "subtask_id", "parent_id", "title"); check(op.integer("subtask_id") > 0 && op.integer("parent_id") > 0); check(op.text("title").isNotBlank()) }
                    "set_subtask_checked" -> { op.only("op", "target", "parent", "checked"); identity(op.getValue("target")); identity(op.getValue("parent")); op.flag("checked") }
                    "complete_at" -> { op.only("op", "target", "completion"); identity(op.getValue("target")); val completion = op.getValue("completion").jsonObject; check(completion.text("precision") in setOf("date", "instant")); Instant.parse(completion.text("instant")); ZoneId.of(completion.text("reporting_timezone")); if (completion.text("precision") == "date") LocalDate.parse(completion.text("local_date")) }
                    "complete_now", "reopen_task" -> { op.only("op", "target"); identity(op.getValue("target")) }
                    in lifecycleActions -> { op.only("op", "target"); check(identity(op.getValue("target")).integer("id") > 0) }
                    "set_task_position" -> { op.only("op", "target", "position"); check(identity(op.getValue("target")).integer("id") > 0); check(op.integer("position") >= 0) }
                    "remove_subtask" -> { op.only("op", "subtask_id", "parent_id"); check(op.integer("subtask_id") > 0 && op.integer("parent_id") > 0) }
                    "move_subtask" -> {
                        op.only("op", "subtask_id", "parent_id", "destination_parent_id", "position")
                        check(listOf("subtask_id", "parent_id", "destination_parent_id").all { op.integer(it) > 0 })
                        check(op.integer("position") >= 0)
                    }
                    "pause_series", "end_series" -> { op.only("op", "series_id"); check(op.integer("series_id") > 0) }
                    "patch_series" -> {
                        op.only("op", "series_id", "set"); check(op.integer("series_id") > 0)
                        val fields = op.getValue("set").jsonObject.keys
                        check(fields.isNotEmpty() && fields.all { it in seriesFields && it != "generation_start_date" })
                    }
                    else -> error("Unsupported Task operation")
                }
                val fields = op["set"]?.jsonObject ?: op
                if (!fullDescription) fields["description"]?.descriptionMarker()
            }
            val targets = data.getValue("review_targets").jsonArray.also { check(it.size in 1..25) }.map {
                val row = it.jsonObject
                row.only("target", "kind", "title", "parent", "before", "after", "transitions")
                val target = row.getValue("target").jsonObject
                val kind = row.text("kind").also { check(it in proposalKinds) }
                if (kind == "series") {
                    check(target.keys == setOf("series_id") && target.integer("series_id") > 0)
                } else identity(target)
                val before = row["before"]?.takeUnless { v -> v == JsonNull }?.jsonObject
                val after = row.getValue("after").jsonObject
                listOfNotNull(before, after).forEach { fields ->
                    check(fields.keys.all { field -> field in proposalFields })
                    fields["preplanning_schedule"]?.takeUnless { it == JsonNull }?.preplanningSchedule()
                    fields["description"]?.let { description ->
                        if (!fullDescription || fields === before && description is JsonObject) description.descriptionMarker()
                        else check(description == JsonNull || description.jsonPrimitive.isString)
                    }
                }
                val transitions = row.getValue("transitions").jsonArray.map { v -> v.jsonPrimitive.content.also { t -> check(t in reviewTransitions) } }
                TaskReviewTarget(target, kind, row.text("title"), row["parent"], before, after, transitions)
            }
            data["creation_fields"]?.jsonObject?.forEach { (ref, fields) ->
                check(targets.any { it.target.optionalText("ref") == ref && it.before == null })
                fields.jsonArray.forEach { check(it.jsonPrimitive.content in reviewFields) }
            }
            check(targets.count { it.kind == "ordinary" } <= 5)
            check(targets.map { it.target }.distinct().size == targets.size)
            val effects = data.getValue("side_effects").jsonObject
            effects.values.forEach { value ->
                value.jsonObject.apply {
                    only("running_actual", "tracking", "removed_plans", "removed_plan_count", "detached_actual_ids", "cleared_fields", "restores_prior_state", "restarts_tracking", "quota_progress", "affected_subtask_ids", "removed_occurrences", "unlinked_checklist_items", "rebuild_checklist_occurrences")
                    get("running_actual")?.takeUnless { it == JsonNull }?.jsonObject?.apply { only("id", "task_id", "task_type_id", "start_at", "planned_block_id"); check(integer("id") > 0); Instant.parse(text("start_at")) }
                    get("removed_plans")?.jsonArray?.forEach { plan -> plan.jsonObject.apply { only("id", "day_id", "task_type_id", "task_id", "name", "start_minute", "end_minute", "start_at", "end_at", "day_date"); check(integer("id") > 0); LocalDate.parse(text("day_date")) } }
                    get("removed_plan_count")?.let { check(integer("removed_plan_count") == getValue("removed_plans").jsonArray.size) }
                    optionalText("tracking")?.let { check(it in setOf("stop", "unchanged")) }
                    get("quota_progress")?.jsonObject?.apply {
                        only("required", "before", "after"); check(listOf("required", "before", "after").all { integer(it) >= 0 })
                    }
                    get("affected_subtask_ids")?.jsonArray?.forEach { check(it.jsonPrimitive.int > 0) }
                    listOf("removed_occurrences", "rebuild_checklist_occurrences").forEach { field ->
                        get(field)?.jsonArray?.forEach { occurrence -> occurrence.jsonObject.apply {
                            only("task_id", "date", "title"); check(integer("task_id") > 0); LocalDate.parse(text("date")); text("title")
                        } }
                    }
                    get("unlinked_checklist_items")?.jsonArray?.forEach { item -> item.jsonObject.apply {
                        only("id", "title", "linked_subtask_count"); check(integer("id") > 0 && integer("linked_subtask_count") >= 0); text("title")
                    } }
                }
            }
            val references = data.getValue("references").jsonObject
            references.forEach { (key, value) -> value.jsonObject.apply {
                only("id", "name", "path"); check(integer("id") > 0)
                check(key == "project_id:${integer("id")}" || key == "task_type_id:${integer("id")}")
                text(if (key.startsWith("project_id:")) "name" else "path")
            } }
            check(data.flag("description_review_available") == targets.any { "description" in it.after })
            return TaskChangeProposal(data.uuid("proposal_id"), data.uuid("operation_id"), data.uuid("conversation_id"), data.uuid("originating_run_id"), hash,
                Instant.parse(data.text("expires_at")), ZoneId.of(anchor.text("reporting_timezone")), targets, data.getValue("side_effects").jsonObject,
                data.getValue("references").jsonObject, data.flag("description_review_available"), status, data.optionalText("source_completed_at")?.let { Instant.parse(it); true } ?: false, data)
        }
    }
}

data class TaskOperationResult(val operationId: String, val proposalId: String, val status: String, val receipt: JsonObject?,
    val submission: JsonObject?, val undo: JsonObject?, val events: JsonArray, val raw: JsonObject? = null) {
    companion object {
        fun parse(data: JsonObject): TaskOperationResult {
            data.bounded(64 * 1024)
            data.only("operation_id", "proposal_id", "status", "receipt", "submission", "status_events", "older_status_events", "undo_result")
            val operationId = data.uuid("operation_id")
            val proposalId = data.uuid("proposal_id")
            val status = data.text("status").also { check(it in taskLifecycles || it == "checking") }
            val receipt = data["receipt"]?.takeUnless { it == JsonNull }?.jsonObject
            receipt?.apply {
                bounded(64 * 1024)
                only("schema_version", "operation_id", "proposal_id", "revision", "content_hash", "conversation_id", "originating_run_id", "committed_at", "outcome", "created", "changes", "effects", "undo", "status_events", "original_operation_id", "target_id", "target_ids", "tracking_restarted")
                check(integer("schema_version") == 1 && uuid("operation_id") == operationId && uuid("proposal_id") == proposalId)
                check(text("outcome") in setOf("applied", "undone")); Instant.parse(text("committed_at"))
                get("changes")?.jsonArray?.forEach { item ->
                    item.jsonObject.apply { only("target_id", "kind", "changed_fields", "approved_after_values"); check(integer("target_id") > 0); check(text("kind") in proposalKinds) }
                    val fields = item.jsonObject.getValue("approved_after_values").jsonObject
                    check(fields.keys.all { it in proposalFields })
                    fields["preplanning_schedule"]?.takeUnless { it == JsonNull }?.preplanningSchedule()
                    fields["description"]?.descriptionMarker()
                }
                get("target_ids")?.jsonArray?.forEach { check(it.jsonPrimitive.int > 0) }
            }
            receipt?.get("effects")?.jsonObject?.only("completion_instants", "stopped_actual_ids", "removed_plan_ids", "detached_actual_links", "cleared_fields", "removed_occurrence_ids", "affected_subtask_ids", "rebuilt_checklist_task_ids", "removed_checklist_item_ids")
            data["undo_result"]?.takeUnless { it == JsonNull }?.jsonObject?.apply {
                only("operation_id", "status", "receipt"); uuid("operation_id"); check(text("status") in setOf("available", "applied", "conflict"))
                if (text("status") == "applied") {
                    val saved = getValue("receipt").jsonObject
                    check(saved.uuid("operation_id") == uuid("operation_id") && saved.uuid("original_operation_id") == operationId)
                    Instant.parse(saved.text("committed_at")); check(saved.text("outcome") == "applied")
                }
            }
            check(status != "applied" || receipt != null)
            val submission = data["submission"]?.takeUnless { it == JsonNull }?.jsonObject
            submission?.apply { uuid("submission_id"); check(uuid("operation_id") == operationId); check(text("state") in setOf("not_seen", "executing", "rolled_back", "rejected", "applied")) }
            return TaskOperationResult(operationId, proposalId, status, receipt, submission,
                data["undo_result"]?.takeUnless { it == JsonNull }?.jsonObject, data.getValue("status_events").jsonArray, data)
        }
    }
}

/** Read-only fixtures omit the production recovery coordinator and keep confirmation disabled. */
const val TaskConfirmationGate = "Confirmation is unavailable in this read-only preview."
data class TaskChangeState(val status: String = "draft", val sourceCompleted: Boolean = false, val result: TaskOperationResult? = null, val busy: Boolean = false, val error: String? = null)

internal fun taskFieldLabel(field: String): String = when (field) {
    "ready_to_plan" -> "Ready to Plan"; "task_type_id" -> "Task Type"; "project_id" -> "Project"; "reminder_at" -> "Reminder"
    "parent_id" -> "Parent Task"; "series" -> "Recurring Task Series"
    "preplanning_mode" -> "Recurring Pre-planning"; "preplanning_schedule" -> "Recurring Pre-planning Schedule"
    "checklist_titles" -> "Checklist Items"
    "quota_tracker_status" -> "Quota Tracker status"
    "completed_at" -> "Completed"; "completion" -> "Completion"; else -> field.replace('_', ' ').replaceFirstChar { it.titlecase() }
}

/** Literal text. Date precision never exposes the storage-only noon instant. */
internal fun taskValue(value: JsonElement?, field: String = "", references: JsonObject = JsonObject(emptyMap())): String {
    if (field == "description") return "Description changed · separate review"
    if (value == null || value == JsonNull) return "None"
    if (field == "status" || field == "quota_tracker_status") {
        if (value == JsonPrimitive("in_progress")) return "Active"
        if (value == JsonPrimitive("open")) return "To Do"
        if (value == JsonPrimitive("completed")) return "Done"
    }
    if (field == "parent_id") return "Task #${value.jsonPrimitive.content}"
    if (field in setOf("project_id", "task_type_id")) {
        val ref = references["$field:${value.jsonPrimitive.content}"]?.jsonObject
        return ref?.optionalText(if (field == "project_id") "name" else "path")?.let { "$it (#${value.jsonPrimitive.content})" } ?: "#${value.jsonPrimitive.content}"
    }
    return when (value) {
        is JsonPrimitive -> if (value.booleanOrNull != null) if (value.boolean) "Yes" else "No" else value.content
        is JsonArray -> value.joinToString("\n") { taskValue(it) }.ifEmpty { "None" }
        is JsonObject -> when {
            value.optionalText("precision") == "date" -> value.text("local_date") + " · " + value.text("reporting_timezone")
            value.optionalText("kind") == "date" -> value.text("date")
            else -> value.entries.joinToString("\n") { (k, v) -> "${taskFieldLabel(k)}: ${taskValue(v, k, references)}" }
        }
    }
}


/** Full reviewed values stay immutable; only the collapsed creation presentation is sparse. */
internal fun creationVisibleFields(proposal: TaskChangeProposal, target: TaskReviewTarget, fields: JsonObject = target.after): Set<String> {
    val ref = target.target.optionalText("ref")
    val explicit = proposal.raw["creation_fields"]?.jsonObject?.get(ref)?.jsonArray?.map { it.jsonPrimitive.content }?.toSet()
        ?: proposal.raw["operations"]?.jsonArray?.map { it.jsonObject }?.firstOrNull { it.optionalText("ref") == ref }?.keys.orEmpty()
    return fields.keys.filterTo(mutableSetOf()) { field ->
        field in explicit || when (field) {
            "status" -> fields[field] != JsonPrimitive("open")
            "blocked", "ready_to_plan", "checked" -> fields[field] == JsonPrimitive(true)
            "description" -> when (val value = fields[field]) {
                is JsonObject -> (value["characters"]?.jsonPrimitive?.intOrNull ?: 0) > 0
                else -> value != null && value != JsonNull && value != JsonPrimitive("")
            }
            else -> fields[field] != JsonNull && fields[field] != null
        }
    }
}
