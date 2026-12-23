package com.timebox.android.quicktracking

import ai.onnxruntime.OnnxTensor
import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtSession
import android.app.ActivityManager
import android.content.Context
import android.os.Process
import android.os.SystemClock
import com.timebox.android.ui.assistant.ByteBpe
import java.nio.channels.FileChannel
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.math.abs
import kotlinx.coroutines.*
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.json.JSONObject

internal object PhoneQuickOwner {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private val running = AtomicBoolean()
    private var loading: Deferred<OwnerModel?>? = null

    @Synchronized
    fun warm(context: Context): Deferred<OwnerModel?> {
        val app = context.applicationContext
        return loading ?: scope.async {
            try {
                val memory = ActivityManager.MemoryInfo()
                val manager = app.getSystemService(ActivityManager::class.java)
                manager.getMemoryInfo(memory)
                if (!Process.is64Bit() || manager.isLowRamDevice || memory.lowMemory ||
                    memory.availMem - memory.threshold < 300L * 1024 * 1024
                ) return@async null
                OwnerModel(app).also { requireNotNull(it.score("Track reading")) }
            } catch (_: Exception) { null }
            catch (_: LinkageError) { null }
            catch (_: OutOfMemoryError) { null }
        }.also { loading = it }
    }

    suspend fun predict(context: Context, message: String, budgetMs: Long = 150): JsonObject {
        val start = SystemClock.elapsedRealtime()
        fun result(reason: String? = null, winner: Pair<String, Float>? = null) = buildJsonObject {
            put("elapsed_ms", (SystemClock.elapsedRealtime() - start).coerceIn(0, 60000))
            if (reason != null) put("reason", reason)
            if (winner != null) {
                put("choice", winner.first)
                put("confidence", winner.second)
            }
        }
        if (!running.compareAndSet(false, true)) return result("busy")
        // Native inference can't be interrupted. The worker retains its slot after a timeout.
        val model = warm(context)
        val work = scope.async {
            try {
                val runtime = model.await() ?: return@async result("unavailable")
                if (SystemClock.elapsedRealtime() - start >= budgetMs) return@async result("timeout")
                val winner = runtime.score(message) ?: return@async result("unsupported")
                result(winner = winner)
            } catch (_: Exception) { result("error") }
            catch (_: LinkageError) { result("unavailable") }
            catch (_: OutOfMemoryError) { result("unavailable") }
            finally { running.set(false) }
        }
        return withTimeoutOrNull(budgetMs) { work.await() } ?: result("timeout")
    }
}

internal class OwnerModel(context: Context) {
    private val labels = listOf("battle_plan", "change_history", "chronicle", "clarify", "continue",
        "day", "goals", "habits", "internal", "recurring", "settings", "task_types", "trends")
    private val tokenizer = context.assets.open("QuickOwner/tokenizer.json").bufferedReader().use {
        ByteBpe(JSONObject(it.readText()))
    }
    private val env = OrtEnvironment.getEnvironment()
    private val session = context.assets.openFd("QuickOwner/owner.onnx").use { fd ->
        fd.createInputStream().channel.use { channel ->
            val graph = channel.map(FileChannel.MapMode.READ_ONLY, fd.startOffset, fd.length)
            OrtSession.SessionOptions().use { opts ->
                opts.setIntraOpNumThreads(2)
                opts.setInterOpNumThreads(1)
                env.createSession(graph, opts)
            }
        }
    }

    fun score(message: String): Pair<String, Float>? {
        val ids = tokenizer.encode(message) ?: return null
        val mask = BooleanArray(ids.size) { ids[it] != 50283L }
        OnnxTensor.createTensor(env, arrayOf(ids)).use { tokens ->
            OnnxTensor.createTensor(env, arrayOf(mask)).use { padding ->
                session.run(mapOf("ids" to tokens, "pad_mask" to padding)).use { output ->
                    val buffer = (output[0] as OnnxTensor).floatBuffer
                    require(buffer.remaining() == labels.size)
                    val scores = FloatArray(labels.size)
                    buffer.get(scores)
                    require(scores.all { it in 0f..1f } && abs(scores.sum() - 1f) < 1e-5f)
                    val best = scores.indices.maxBy { scores[it] }
                    return labels[best] to scores[best]
                }
            }
        }
    }
}
