package com.timebox.android.auth

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.AtomicFile
import kotlinx.serialization.Serializable
import kotlinx.serialization.SerializationException
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import java.io.File
import java.io.FileNotFoundException
import java.io.IOException
import java.security.GeneralSecurityException
import java.security.KeyStore
import java.security.ProviderException
import java.util.UUID
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

@Serializable
internal sealed interface StoredAccountAuth {
    @Serializable
    class BrowserAttempt(val nonce: String, val verifier: String, val startedAt: Long) : StoredAccountAuth

    @Serializable
    class Credential(val refreshToken: String, private val expectedAccount: String?) : StoredAccountAuth {
        val accountId: UUID? get() = expectedAccount?.let(UUID::fromString)
    }
}

internal interface AccountAuthStore {
    fun read(): StoredAccountAuth?
    fun write(value: StoredAccountAuth)
    fun clear()
}

internal class KeystoreAccountAuthStore(context: Context, project: String, plannerBaseUrl: String) : AccountAuthStore {
    private val file = AtomicFile(File(context.noBackupFilesDir, "account-auth.v1"))
    private val audience = "$project\n$plannerBaseUrl".toByteArray(Charsets.UTF_8)

    override fun read(): StoredAccountAuth? {
        val sealed = try {
            file.readFully()
        } catch (error: FileNotFoundException) {
            if (file.baseFile.exists()) throw error
            return null
        }
        return try {
            val key = keyStore().getKey(alias, null) as? SecretKey ?: throw GeneralSecurityException()
            if (sealed.size < ivSize + tagSize / 8) throw GeneralSecurityException()
            val cipher = Cipher.getInstance(transformation)
            cipher.init(Cipher.DECRYPT_MODE, key, GCMParameterSpec(tagSize, sealed.copyOfRange(0, ivSize)))
            cipher.updateAAD(audience)
            val plaintext = cipher.doFinal(sealed, ivSize, sealed.size - ivSize)
            Json.decodeFromString<StoredAccountAuth>(plaintext.toString(Charsets.UTF_8))
        } catch (_: GeneralSecurityException) {
            clear()
            null
        } catch (_: SerializationException) {
            clear()
            null
        } catch (_: ProviderException) {
            clear()
            null
        }
    }

    override fun write(value: StoredAccountAuth) {
        val sealed = try {
            val key = keyStore().getKey(alias, null) as? SecretKey ?: createKey()
            val cipher = Cipher.getInstance(transformation)
            cipher.init(Cipher.ENCRYPT_MODE, key)
            check(cipher.iv.size == ivSize)
            cipher.updateAAD(audience)
            cipher.iv + cipher.doFinal(Json.encodeToString<StoredAccountAuth>(value).toByteArray(Charsets.UTF_8))
        } catch (_: GeneralSecurityException) {
            throw IOException("Could not protect account sign-in.")
        } catch (_: ProviderException) {
            throw IOException("Could not protect account sign-in.")
        }
        val output = file.startWrite()
        try {
            output.write(sealed)
            output.fd.sync()
            file.finishWrite(output)
        } catch (error: IOException) {
            file.failWrite(output)
            throw error
        }
        if (!file.readFully().contentEquals(sealed)) throw IOException("Could not save account sign-in.")
    }

    override fun clear() {
        file.delete()
        if (file.baseFile.exists() || File("${file.baseFile.path}.bak").exists() || File("${file.baseFile.path}.new").exists()) {
            try {
                keyStore().deleteEntry(alias)
            } catch (_: GeneralSecurityException) {
                throw IOException("Could not clear account sign-in.")
            } catch (_: ProviderException) {
                throw IOException("Could not clear account sign-in.")
            }
        }
    }

    private fun keyStore() = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }

    private fun createKey(): SecretKey {
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        generator.init(
            KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .build(),
        )
        return generator.generateKey()
    }

    private companion object {
        const val alias = "timebox.account-auth.v1"
        const val transformation = "AES/GCM/NoPadding"
        const val ivSize = 12
        const val tagSize = 128
    }
}
