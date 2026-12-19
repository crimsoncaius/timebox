package com.timebox.android.data

import android.database.DatabaseUtils
import android.database.sqlite.SQLiteDatabase
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import java.io.ByteArrayOutputStream
import java.io.File

/** Snapshot and outbox commit together. Local edits never re-encrypt the Task list. */
internal class BattlePlanDatabase(
    private val path: File,
    private val legacy: DraftStorage,
    private val encrypted: (AccountFile, String) -> DraftStorage,
) : DraftStorage, AutoCloseable {
    private val snapshotFields = setOf("tasks", "projects", "taskTypes", "capturedAt", "days", "recurring", "onlineBlocks")
    private var connection: SQLiteDatabase? = null
    private fun open(): SQLiteDatabase {
        connection?.let { return it }
        path.parentFile!!.mkdirs()
        // The platform's default corruption handler deletes the database, including unsent edits.
        val db = SQLiteDatabase.openDatabase(path.path, null, SQLiteDatabase.CREATE_IF_NECESSARY,
            { throw IllegalStateException("Battle Plan storage is damaged.") })
        try {
            // WAL appends each commit and syncs one file instead of a rollback
            // journal and the database. FULL still syncs the WAL on every commit,
            // so an acknowledged local save survives power loss. Enabling WAL
            // reconfigures the writer connection, so assert FULL afterwards.
            db.enableWriteAheadLogging()
            db.execSQL("PRAGMA synchronous=FULL")
            db.beginTransaction()
            try {
                // A transaction pins the writer connection, which executes every commit.
                check(DatabaseUtils.stringForQuery(db, "PRAGMA journal_mode", null).equals("wal", ignoreCase = true) &&
                    DatabaseUtils.longForQuery(db, "PRAGMA synchronous", null) == 2L) { "Battle Plan storage is not durable." }
                if (db.version == 0) {
                    db.execSQL("CREATE TABLE records(name TEXT PRIMARY KEY, value BLOB NOT NULL)")
                    legacy.load()?.let {
                        val fields = Json.parseToJsonElement(it).jsonObject
                        record(db, "snapshot").save(JsonObject(fields.filterKeys { key -> key in snapshotFields }).toString())
                        record(db, "queue").save(JsonObject(fields.filterKeys { key -> key !in snapshotFields }).toString())
                    }
                    db.version = 1
                }
                check(db.version == 1)
                db.setTransactionSuccessful()
            } finally {
                db.endTransaction()
            }
            legacy.clear()
            connection = db
            return db
        } catch (failure: Throwable) {
            db.close()
            throw failure
        }
    }

    private fun record(db: SQLiteDatabase, name: String) = encrypted(object : AccountFile {
        // Ciphertext can exceed Android's CursorWindow. Read it in bounded slices.
        override fun read(): ByteArray? {
            val output = ByteArrayOutputStream()
            do {
                val chunk = db.rawQuery(
                    "SELECT substr(value, ?, 262144) FROM records WHERE name=?",
                    arrayOf((output.size() + 1).toString(), name)
                ).use { if (it.moveToFirst()) it.getBlob(0) else return null }
                output.write(chunk)
            } while (chunk.size == 262144)
            return output.toByteArray()
        }

        override fun write(value: ByteArray) =
            db.execSQL("INSERT OR REPLACE INTO records VALUES (?,?)", arrayOf(name, value))

        override fun clear() { db.delete("records", "name=?", arrayOf(name)) }
    }, name)

    override fun load(): String? = readRecords()?.let { (snapshot, queue) ->
        val base = Json.parseToJsonElement(snapshot).jsonObject.filterKeys { it in snapshotFields }
        JsonObject(base + Json.parseToJsonElement(queue).jsonObject).toString()
    }

    // Decode directly from each encrypted record without materializing the
    // entire Task graph as an intermediate JSON tree.
    fun loadState(): BattlePlanDiskState? = readRecords()?.let { (snapshot, queue) ->
        val base = Json.decodeFromString<BattlePlanDiskState>(snapshot)
        Json.decodeFromString<BattlePlanDiskState>(queue).copy(
            tasks = base.tasks, projects = base.projects, taskTypes = base.taskTypes,
            capturedAt = base.capturedAt, days = base.days, recurring = base.recurring,
            onlineBlocks = base.onlineBlocks,
        )
    }

    @Synchronized private fun readRecords(): Pair<String, String>? {
        val db = open()
        val snapshot = record(db, "snapshot").load()
        val queue = record(db, "queue").load()
        if (snapshot == null && queue == null) return null
        check(snapshot != null && queue != null) { "Incomplete Battle Plan storage." }
        return snapshot to queue
    }

    /** Encrypts a confirmed window without holding the database or the store lock. */
    fun prepareSnapshot(snapshot: String): PreparedSnapshot {
        var ciphertext: ByteArray? = null
        encrypted(object : AccountFile {
            override fun read(): ByteArray? = error("Write only")
            override fun write(value: ByteArray) { ciphertext = value }
            override fun clear() = error("Write only")
        }, "snapshot").save(snapshot)
        return PreparedSnapshot(checkNotNull(ciphertext))
    }

    class PreparedSnapshot internal constructor(internal val ciphertext: ByteArray)

    @Synchronized fun commit(snapshot: String?, queue: String) = commit(snapshot, null, queue)

    @Synchronized fun commit(snapshot: String?, prepared: PreparedSnapshot?, queue: String) {
        val db = open()
        db.beginTransaction()
        try {
            if (prepared != null) {
                db.execSQL("INSERT OR REPLACE INTO records VALUES (?,?)", arrayOf("snapshot", prepared.ciphertext))
            } else if (snapshot != null) record(db, "snapshot").save(snapshot)
            record(db, "queue").save(queue)
            db.setTransactionSuccessful()
        } finally {
            db.endTransaction()
        }
    }

    override fun save(value: String) = commit(value, value)

    @Synchronized override fun clear() {
        close()
        legacy.clear()
        if (path.exists()) check(SQLiteDatabase.deleteDatabase(path))
    }

    @Synchronized override fun close() {
        connection?.close()
        connection = null
    }
}
