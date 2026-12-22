package android.os

/** JVM stand-in for the Android clock. Tests can advance sleep time independently of uptime. */
object SystemClock {
    val simulatedElapsedNanos = ThreadLocal<Long>()

    @JvmStatic fun elapsedRealtimeNanos(): Long = simulatedElapsedNanos.get() ?: System.nanoTime()
    @JvmStatic fun elapsedRealtime(): Long = elapsedRealtimeNanos() / 1_000_000
    @JvmStatic fun uptimeMillis(): Long = System.nanoTime() / 1_000_000
}
