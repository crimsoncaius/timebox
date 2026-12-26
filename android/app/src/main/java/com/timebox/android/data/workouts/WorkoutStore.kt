package com.timebox.android.data.workouts

import com.timebox.android.data.ActivityStorage
import java.io.IOException
import java.time.Instant
import java.util.UUID
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.serialization.Serializable
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonObject
import retrofit2.HttpException

@Serializable
internal data class WorkoutRest(val deadline: Long, val exercise: String, val setId: String? = null)

@Serializable
private data class PendingWorkoutAction(
    val command: JsonObject,
    val scope: String,
    val attempted: Int? = null,
    val issue: String? = null,
    // The workout a person saw when confirming a deletion, so a later review can point out newer work.
    val before: Workout? = null,
)

/**
 * The exact saved version a person reviews before retrying a held change.
 * A later sync never replaces [seen], so Retry approves only what was on screen.
 */
internal data class WorkoutReview(val command: JsonObject, val seen: WorkoutSnapshot, val before: Workout? = null) {
    val action get() = command.text("action")
    val canRetry get() = seen.enabled || action == "configure"

    fun outdatedBy(latest: WorkoutSnapshot): Boolean =
        seen.enabled != latest.enabled || seen.conflictScope(command) != latest.conflictScope(command)
}

@Serializable
private data class WorkoutJournal(
    val saved: WorkoutSnapshot? = null,
    val pending: List<PendingWorkoutAction> = emptyList(),
    val rest: WorkoutRest? = null,
)

internal data class WorkoutState(
    val snapshot: WorkoutSnapshot? = null,
    val pending: Int = 0,
    val issue: String? = null,
    val offline: Boolean = false,
    val rest: WorkoutRest? = null,
    val storageError: String? = null,
    /** The held change beside the latest saved version. */
    val review: WorkoutReview? = null,
)

internal class WorkoutStore(
    private val read: suspend () -> JsonObject,
    private val write: suspend (JsonObject) -> JsonObject,
    private val storage: ActivityStorage,
    private val legacy: ActivityStorage? = null,
    private val now: () -> Instant = Instant::now,
) {
    private val lock = Mutex()
    private val network = Mutex()
    private var restored = false
    private var journal = WorkoutJournal()
    private val _state = MutableStateFlow(WorkoutState())
    val state = _state.asStateFlow()

    private fun WorkoutJournal.projected() = pending.fold(saved) { snapshot, queued -> snapshot?.project(queued.command) }

    private fun show(offline: Boolean = _state.value.offline) {
        val first = journal.pending.firstOrNull()
        val saved = journal.saved
        _state.value = WorkoutState(journal.projected(), journal.pending.size, first?.issue, offline, journal.rest,
            review = if (first?.issue != null && saved != null) WorkoutReview(first.command, saved, first.before) else null)
    }

    private suspend fun save(value: WorkoutJournal) = withContext(NonCancellable) {
        try {
            withContext(Dispatchers.IO) { storage.save(workoutJson.encodeToString(value)) }
        } catch (error: Exception) {
            _state.value = _state.value.copy(storageError = "Could not save workouts on this device.")
            throw error
        }
        journal = value
        show()
    }

    private suspend fun <T> localChange(fallback: T, change: suspend () -> T): T = try {
        change()
    } catch (error: Exception) {
        if (error is CancellationException) throw error
        _state.value = _state.value.copy(storageError = "Could not save workouts on this device.")
        fallback
    }

    private suspend fun restore() {
        if (restored) return
        try {
            val previous = withContext(Dispatchers.IO) { storage.load() }
            journal = previous?.let { workoutJson.decodeFromString<WorkoutJournal>(it) } ?: WorkoutJournal()
            if (previous == null) {
                val draft = withContext(Dispatchers.IO) { legacy?.load() }?.takeIf { it.isNotBlank() }
                if (draft != null) {
                    val command = workoutJson.parseToJsonElement(draft).jsonObject
                    save(journal.copy(pending = listOf(PendingWorkoutAction(command - "revision", "",
                        attempted = command.number("revision")))))
                }
            }
        } catch (error: Exception) {
            if (error is CancellationException) throw error
            _state.value = _state.value.copy(storageError = "Could not read saved workouts on this device.")
            throw error
        }
        restored = true
        show()
    }

    suspend fun hasPendingChanges(): Boolean = lock.withLock {
        try {
            restore()
            journal.pending.isNotEmpty()
        } catch (error: Exception) {
            if (error is CancellationException) throw error
            true
        }
    }

    /** Pass the snapshot a person confirmed in [seen] when the screen could have gone stale since. */
    suspend fun enqueue(action: String, fields: Map<String, kotlinx.serialization.json.JsonElement>, autoRest: String? = null,
        seen: WorkoutSnapshot? = null): String? {
        val id = UUID.randomUUID().toString()
        val at = now()
        try {
            lock.withLock {
                restore()
                val snapshot = journal.projected() ?: return null
                val command = JsonObject(fields + mapOf("operation_id" to JsonPrimitive(id), "action" to JsonPrimitive(action), "at" to JsonPrimitive(at.toString())))
                val priorTimer = journal.rest?.takeUnless {
                    action == "delete" && it.setId != null && it.setId == command.text("set_id")
                }
                val timer = autoRest?.takeIf { snapshot.settings.autoRest }?.let { exercise ->
                    val duration = snapshot.settings.restOverrides[exercise] ?: snapshot.settings.restSeconds
                    val setId = command.text("set_id") ?: ((command["sets"] as? JsonArray)?.lastOrNull() as? JsonObject)?.text("id")
                    WorkoutRest(at.epochSecond + duration, exercise, setId)
                } ?: priorTimer
                val enable = action == "configure" && (fields["settings"] as? JsonObject)?.flag("enabled") == true
                val disabled = journal.saved?.takeUnless { it.enabled }
                val blocked = journal.pending.firstOrNull()?.issue != null
                val pending = if (enable && disabled != null && blocked) {
                    listOf(PendingWorkoutAction(command, disabled.conflictScope(command))) + journal.pending
                } else journal.pending + pendingAction(command, seen ?: snapshot)
                save(journal.copy(pending = pending,
                    rest = if (action == "configure" && (fields["settings"] as? JsonObject)?.flag("enabled") == false) null else timer))
            }
        } catch (error: Exception) {
            if (error is CancellationException) throw error
            _state.value = _state.value.copy(storageError = "Could not save the workout change on this device.")
            return null
        }
        return id
    }

    suspend fun refresh() {
        if (!network.tryLock()) return
        try {
            lock.withLock { restore() }
            if (lock.withLock { journal.saved == null || journal.pending.firstOrNull()?.let { it.issue != null } != false }) {
                val snapshot = workoutJson.decodeFromJsonElement(WorkoutSnapshot.serializer(), read())
                lock.withLock {
                    if (journal.saved != snapshot) save(journal.copy(saved = snapshot, rest = journal.rest.takeIf { snapshot.enabled }))
                    show(offline = false)
                }
            }
            while (true) {
                if (lock.withLock { journal.pending.firstOrNull()?.let {
                        it.issue == null && it.attempted == null && it.command.text("action") == "discard"
                    } == true }) {
                    // Editing recorded time in Day leaves the Workouts revision alone, so the server can't catch it.
                    val latest = workoutJson.decodeFromJsonElement(WorkoutSnapshot.serializer(), read())
                    lock.withLock { if (journal.saved != latest) save(journal.copy(saved = latest)) }
                }
                val item = lock.withLock {
                    val first = journal.pending.firstOrNull()?.takeIf { it.issue == null } ?: return
                    val snapshot = journal.saved ?: return
                    if (first.attempted == null && !snapshot.matches(first)) {
                        markIssue(first, "The selected workout data changed on another device.")
                        return
                    }
                    if (first.attempted == null) {
                        val expected = snapshot.previousSet(first.command)
                        val command = if (expected == null || !first.command.containsKey("expected_set")) first.command else
                            JsonObject(first.command + ("expected_set" to workoutJson.encodeToJsonElement(WorkoutSet.serializer(), expected)))
                        first.copy(command = command, attempted = snapshot.revision).also { replaceHead(it) }
                    } else first
                }
                val response = try {
                    write(JsonObject(item.command + ("revision" to JsonPrimitive(checkNotNull(item.attempted)))))
                } catch (error: HttpException) {
                    when (error.code()) {
                        409 -> {
                            val latest = workoutJson.decodeFromJsonElement(WorkoutSnapshot.serializer(), read())
                            lock.withLock {
                                val canRebase = latest.revision != item.attempted && latest.matches(item)
                                val next = if (canRebase) item.copy(attempted = null)
                                    else item.copy(issue = error.workoutMessage("Review the pending change before sending it again."))
                                save(journal.copy(saved = latest, pending = listOf(next) + journal.pending.drop(1)))
                                show(offline = false)
                            }
                            continue
                        }
                        in 400..499 -> {
                            if (error.code() == 401 || error.code() == 429) throw error
                            lock.withLock { markIssue(item, error.workoutMessage("The server could not save this workout change.")) }
                            return
                        }
                        else -> throw error
                    }
                }
                val snapshot = workoutJson.decodeFromJsonElement(WorkoutSnapshot.serializer(), response)
                lock.withLock {
                    save(journal.copy(saved = snapshot, pending = journal.pending.drop(1)))
                    show(offline = false)
                }
            }
        } catch (error: Exception) {
            if (error is CancellationException) throw error
            if (_state.value.storageError == null) {
                _state.value = _state.value.copy(offline = true)
            }
        } finally {
            network.unlock()
        }
    }

    private suspend fun markIssue(item: PendingWorkoutAction, reason: String) {
        replaceHead(item.copy(issue = reason))
        show(offline = false)
    }

    private suspend fun replaceHead(item: PendingWorkoutAction) =
        save(journal.copy(pending = listOf(item) + journal.pending.drop(1)))

    /** Sends the change only while the saved work still matches [reviewed]. Otherwise it is held for another review. */
    suspend fun resolve(reviewed: WorkoutReview, retry: Boolean) {
        val resolved = localChange(false) {
            lock.withLock {
                val first = journal.pending.firstOrNull()?.takeIf {
                    it.issue != null && it.command.text("operation_id") == reviewed.command.text("operation_id")
                } ?: return@withLock false
                val snapshot = reviewed.seen
                if (retry) {
                    val expected = snapshot.previousSet(first.command)
                    val parts = first.command.toMutableMap()
                    if (expected != null) parts["expected_set"] = workoutJson.encodeToJsonElement(WorkoutSet.serializer(), expected)
                    else parts.remove("expected_set")
                    // Review authors a new delete after the conflicting Day edit.
                    if (first.command.text("action") == "discard" && first.command.flag("delete_time") == true) {
                        parts["at"] = JsonPrimitive(now().toString())
                    }
                    if (first.command.text("action") == "start") {
                        parts["expected_current"] = snapshot.current?.let(::JsonPrimitive) ?: kotlinx.serialization.json.JsonNull
                    }
                    val command = JsonObject(parts)
                    replaceHead(pendingAction(command, snapshot))
                } else save(journal.copy(pending = journal.pending.drop(1)))
                true
            }
        }
        if (resolved) refresh()
    }

    suspend fun rest(exercise: String, offset: Int? = null) = localChange(Unit) {
        lock.withLock {
            restore()
            val snapshot = journal.projected()?.takeIf { it.enabled } ?: return@withLock
            val current = journal.rest
            val at = now().epochSecond
            val updated = if (offset != null && current != null) {
                current.copy(deadline = (current.deadline + offset).coerceAtLeast(at))
            } else WorkoutRest(at + (snapshot.settings.restOverrides[exercise] ?: snapshot.settings.restSeconds), exercise)
            save(journal.copy(rest = updated))
        }
    }

    suspend fun clearRest(expected: WorkoutRest? = null): Boolean = localChange(false) {
        lock.withLock {
            restore()
            if (journal.rest == null || (expected != null && journal.rest != expected)) return@withLock false
            save(journal.copy(rest = null))
            true
        }
    }
}

private fun pendingAction(command: JsonObject, seen: WorkoutSnapshot) = PendingWorkoutAction(command, seen.observedScope(command),
    before = seen.workouts[command.text("workout")].takeIf { command.text("action") in setOf("discard", "remove") })

private fun WorkoutSnapshot.matches(action: PendingWorkoutAction): Boolean =
    action.scope == conflictScope(action.command) ||
        action.scope == conflictScope(action.command, canonicalCompletion = false)

private operator fun JsonObject.minus(key: String): JsonObject = JsonObject(toMap() - key)

private fun HttpException.workoutMessage(fallback: String): String = try {
    val detail = response()?.errorBody()?.string()?.let { workoutJson.parseToJsonElement(it).jsonObject["detail"] }
    when (detail) {
        is JsonPrimitive -> detail.content
        is JsonObject -> detail.text("message") ?: fallback
        else -> fallback
    }
} catch (_: IOException) { fallback }
  catch (_: IllegalArgumentException) { fallback }
