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

// The caller can stop waiting while the native worker is still running.
internal class OwnerTiming {
    @Volatile private var started: Long? = null
    @Volatile private var finished: Long? = null

    fun start(at: Long = SystemClock.elapsedRealtime()) { started = at }
    fun finish(at: Long = SystemClock.elapsedRealtime()) { finished = at }

    fun milliseconds(at: Long, includePartial: Boolean = false): Long? {
        val start = started ?: return null
        if (start > at) return null
        val end = finished?.takeIf { it <= at } ?: if (includePartial) at else return null
        return (end - start).coerceAtMost(60000)
    }
}

internal object PhoneQuickOwner {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private val running = AtomicBoolean()
    private val initialization = OwnerTiming()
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
                initialization.start()
                OwnerModel(app).also {
                    requireNotNull(it.score("Track reading"))
                    initialization.finish()
                }
            } catch (_: Exception) { null }
            catch (_: LinkageError) { null }
            catch (_: OutOfMemoryError) { null }
        }.also { loading = it }
    }

    suspend fun predict(context: Context, message: String, budgetMs: Long = 150): JsonObject {
        val start = SystemClock.elapsedRealtime()
        val wasWarm = initialization.milliseconds(start) != null
        val inference = OwnerTiming()
        fun result(reason: String? = null, winner: Pair<String, Float>? = null) = buildJsonObject {
            val now = SystemClock.elapsedRealtime()
            put("elapsed_ms", (now - start).coerceIn(0, 60000))
            put("model_was_warm", wasWarm)
            initialization.milliseconds(now)?.let { put("model_init_ms", it) }
            inference.milliseconds(now, includePartial = true)?.let { put("inference_ms", it) }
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
                val winner = runtime.score(message, inference) ?: return@async result("unsupported")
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

    fun score(message: String, inference: OwnerTiming? = null): Pair<String, Float>? {
        val ids = tokenizer.encode(message) ?: return null
        val mask = BooleanArray(ids.size) { ids[it] != 50283L }
        OnnxTensor.createTensor(env, arrayOf(ids)).use { tokens ->
            OnnxTensor.createTensor(env, arrayOf(mask)).use { padding ->
                val inputs = mapOf("ids" to tokens, "pad_mask" to padding)
                inference?.start()
                val result = try { session.run(inputs) } finally { inference?.finish() }
                result.use { output ->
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
