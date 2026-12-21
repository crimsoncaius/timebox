package com.timebox.android.ui.components

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.test.runTest
import org.junit.Assert.*
import org.junit.Test
import java.io.IOException

class ShortcutChangesTest {
    @Test fun rapidEditsKeepTheLatestOrderEvenWhenTheFirstWriteFails() = runTest {
        val started = CompletableDeferred<Unit>()
        val resume = CompletableDeferred<Unit>()
        val writes = mutableListOf<List<String>>()
        val changes = ShortcutChanges(this, { routes ->
            writes.add(routes)
            if (writes.size == 1) {
                started.complete(Unit)
                resume.await()
                throw IOException()
            }
        }, { fail("A newer edit superseded the failed write") })

        changes.update(listOf("day"))
        started.await()
        changes.update(listOf("day", "habits"))
        changes.update(emptyList())
        assertEquals(emptyList<String>(), changes.pending)
        resume.complete(Unit)
        testScheduler.advanceUntilIdle()
        assertEquals(listOf(listOf("day"), emptyList()), writes)
        assertNull(changes.pending)
    }

    @Test fun failedWriteDeliversFailedOrderAndAllowsImmediateRetry() = runTest {
        val writes = mutableListOf<List<String>>()
        var failedOrder: List<String>? = null
        val changes = ShortcutChanges(this, { routes ->
            writes.add(routes)
            if (writes.size == 1) throw IOException("disk full")
        }, { order -> failedOrder = order })

        val target = listOf("habits", "day", "battle_plan")
        changes.update(target)
        testScheduler.advanceUntilIdle()
        assertNull(changes.pending)
        assertEquals(target, failedOrder)

        changes.update(failedOrder!!)
        testScheduler.advanceUntilIdle()
        assertNull(changes.pending)
        assertEquals(listOf(target, target), writes)
    }
}
