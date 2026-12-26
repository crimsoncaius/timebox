package com.timebox.android.data

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.AtomicFile
import com.timebox.android.BuildConfig
import java.io.File
import java.io.FileNotFoundException
import java.security.KeyStore
import java.security.MessageDigest
import java.util.UUID
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

internal interface DraftStorage : ActivityStorage {
    fun clear()
}

internal fun Context.plannerAccountStorage(accountId: UUID) =
    AccountStorage(this, "${BuildConfig.SUPABASE_PROJECT}:${BuildConfig.DEFAULT_BASE_URL}", accountId)

internal class AccountStorage(
    deployment: String,
    accountId: UUID,
    private val openFile: (String) -> AccountFile,
    loadKey: () -> SecretKey,
) : AutoCloseable {
    constructor(context: Context, deployment: String, accountId: UUID) : this(
        deployment,
        accountId,
        { path -> AndroidAccountFile(AtomicFile(File(context.noBackupFilesDir, path))) },
        ::accountStorageKey,
    ) {
        directory = context.noBackupFilesDir
    }

    private var directory: File? = null
    val partition = MessageDigest.getInstance("SHA-256")
        .digest("$deployment\n$accountId".toByteArray())
        .joinToString("") { "%02x".format(it) }
    private val key by lazy(loadKey)
    private val lock = Any()
    private var closed = false

    val workouts: ActivityStorage = encryptedFile("workouts")
    val legacyWorkoutCommand: ActivityStorage = encryptedFile("gym-command")
    val activity: ActivityStorage = encryptedFile("activity")
    val composerDraft: DraftStorage = encryptedFile("task-composer")
    val taskDetailDraft: DraftStorage = encryptedFile("task-detail")
    val chatGPT: DraftStorage = encryptedFile("chatgpt-plan")
    val localCommands: DraftStorage = encryptedFile("local-commands-v1")
    val quickFailures: ActivityStorage = encryptedFile("quick-failures")
    val assistantTasks: TaskJournalStorage = encryptedFile("assistant-tasks")
    internal val legacyBattlePlan: DraftStorage = encryptedFile("battle-plan-sync-v1")
    private val database = lazy {
        directory?.let { root ->
            BattlePlanDatabase(File(root, "timebox-accounts-v1/$partition/battle.db"),
                legacyBattlePlan) { file, name ->
                EncryptedAccountFile(file, "$partition/battle-v2/$name".toByteArray())
            }
        }
    }
    val battlePlan: DraftStorage get() = database.value ?: legacyBattlePlan

    override fun close() {
        synchronized(lock) { closed = true }
        if (database.isInitialized()) database.value?.close()
    }

    private fun encryptedFile(name: String): EncryptedAccountFile {
        val path = "timebox-accounts-v1/$partition/$name"
        return EncryptedAccountFile(openFile(path), path.toByteArray())
    }

    private fun <Result> access(operation: () -> Result): Result = synchronized(lock) {
        check(!closed) { "This account's local storage is closed." }
        operation()
    }

    private inner class EncryptedAccountFile(
        private val file: AccountFile,
        private val associatedData: ByteArray,
    ) : DraftStorage, TaskJournalStorage {
        override fun read() = load()
        override fun write(value: String) = save(value)

        override fun load(): String? = access {
            val encrypted = file.read() ?: return@access null
            check(encrypted.size >= IV_BYTES + TAG_BITS / Byte.SIZE_BITS) { "Incomplete encrypted account data." }
            val cipher = Cipher.getInstance(TRANSFORMATION)
            cipher.init(Cipher.DECRYPT_MODE, key, GCMParameterSpec(TAG_BITS, encrypted, 0, IV_BYTES))
            cipher.updateAAD(associatedData)
            cipher.doFinal(encrypted, IV_BYTES, encrypted.size - IV_BYTES).decodeToString()
        }

        override fun save(value: String) = access {
            val cipher = Cipher.getInstance(TRANSFORMATION)
            cipher.init(Cipher.ENCRYPT_MODE, key)
            check(cipher.iv.size == IV_BYTES) { "Unexpected account encryption nonce size." }
            cipher.updateAAD(associatedData)
            file.write(cipher.iv + cipher.doFinal(value.encodeToByteArray()))
        }

        override fun clear() = access { file.clear() }
    }

    private companion object {
        const val TRANSFORMATION = "AES/GCM/NoPadding"
        const val IV_BYTES = 12
        const val TAG_BITS = 128
    }
}

internal interface AccountFile {
    fun read(): ByteArray?
    fun write(value: ByteArray)
    fun clear()
}

private class AndroidAccountFile(private val file: AtomicFile) : AccountFile {
    override fun read(): ByteArray? = try {
        file.readFully()
    } catch (missing: FileNotFoundException) {
        if (file.baseFile.exists() || File(file.baseFile.path + ".bak").exists()) throw missing
        null
    }

    override fun write(value: ByteArray) {
        val output = file.startWrite()
        try {
            output.write(value)
            output.fd.sync()
            file.finishWrite(output)
        } catch (failure: Throwable) {
            file.failWrite(output)
            throw failure
        }
        check(file.readFully().contentEquals(value)) { "Could not save encrypted account data." }
    }

    override fun clear() {
        file.delete()
        check(listOf("", ".bak", ".new").none { File(file.baseFile.path + it).exists() }) {
            "Could not clear encrypted account data."
        }
    }
}

private val accountStorageKeyLock = Any()

private fun accountStorageKey(): SecretKey = synchronized(accountStorageKeyLock) {
    val alias = "timebox.account-data.v1"
    val keyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
    (keyStore.getKey(alias, null) as? SecretKey) ?: KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        .apply {
            init(KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .build())
        }
        .generateKey()
}
