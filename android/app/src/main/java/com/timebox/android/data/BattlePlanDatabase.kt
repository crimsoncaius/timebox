package com.timebox.android.data

import android.database.sqlite.SQLiteDatabase
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.decodeFromJsonElement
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
            db.execSQL("PRAGMA synchronous=FULL")
            db.beginTransaction()
            try {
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

    override fun load(): String? = readRecords()?.toString()

    fun loadState(): BattlePlanDiskState? =
        readRecords()?.let { Json.decodeFromJsonElement<BattlePlanDiskState>(it) }

    @Synchronized private fun readRecords(): JsonObject? {
        val db = open()
        val snapshot = record(db, "snapshot").load()
        val queue = record(db, "queue").load()
        if (snapshot == null && queue == null) return null
        check(snapshot != null && queue != null) { "Incomplete Battle Plan storage." }
        val base = Json.parseToJsonElement(snapshot).jsonObject.filterKeys {
            it in snapshotFields
        }
        return JsonObject(base + Json.parseToJsonElement(queue).jsonObject)
    }

    @Synchronized fun commit(snapshot: String?, queue: String) {
        val db = open()
        db.beginTransaction()
        try {
            if (snapshot != null) record(db, "snapshot").save(snapshot)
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
