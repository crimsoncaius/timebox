package com.timebox.android

import android.content.Intent
import android.os.Bundle
import android.os.SystemClock
import android.view.Choreographer
import android.view.MotionEvent
import android.view.inspector.WindowInspector
import androidx.compose.ui.platform.ViewRootForTest
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsNode
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.semantics.getOrNull
import androidx.compose.ui.text.AnnotatedString
import androidx.core.view.allViews
import androidx.lifecycle.Lifecycle
import androidx.test.platform.app.InstrumentationRegistry
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.*
import com.timebox.android.data.*
import com.timebox.android.data.remote.PatchField
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import org.junit.Test
import java.util.concurrent.CompletableFuture
import java.util.concurrent.TimeUnit

abstract class BattlePlanHarness {
    protected val runner = InstrumentationRegistry.getInstrumentation()
    protected val args = InstrumentationRegistry.getArguments()
    protected val samples = args.getString("samples", "50").toInt()
    private val timings = mutableMapOf<String, MutableList<Long>>()
    private val profile = args.getString("profile") == "true"

    private fun SemanticsNode.flatten(): List<SemanticsNode> = listOf(this) + children.flatMap { it.flatten() }

    protected fun nodes() = WindowInspector.getGlobalWindowViews().asReversed().flatMap { window ->
        window.allViews.filterIsInstance<ViewRootForTest>().filter { it.view.isShown }
            .flatMap { it.semanticsOwner.rootSemanticsNode.flatten() }.filter { !it.boundsInWindow.isEmpty }
    }

    protected fun SemanticsNode.matches(label: String) =
        config.getOrNull(SemanticsProperties.Text)?.any { it.text == label } == true ||
            config.getOrNull(SemanticsProperties.ContentDescription)?.contains(label) == true

    protected fun List<SemanticsNode>.button(label: String) = firstOrNull {
        it.matches(label) && SemanticsActions.OnClick in it.config && SemanticsProperties.Disabled !in it.config
    }

    protected fun await(condition: List<SemanticsNode>.() -> Boolean): Long =
        observeFrames(condition).get(20, TimeUnit.SECONDS)

    protected fun observeFrames(condition: List<SemanticsNode>.() -> Boolean): CompletableFuture<Long> {
        val result = CompletableFuture<Long>()
        runner.runOnMainSync {
            val clock = Choreographer.getInstance()
            val deadline = SystemClock.elapsedRealtime() + 15_000
            clock.postFrameCallback(object : Choreographer.FrameCallback {
                override fun doFrame(frameTimeNanos: Long) {
                    val frameStart = if (profile) SystemClock.elapsedRealtimeNanos() else 0L
                    val current = nodes()
                    if (profile) android.util.Log.i("PlannerFrames", "frame ${frameStart / 1000000} windows=${WindowInspector.getGlobalWindowViews().size} scanUs=${(SystemClock.elapsedRealtimeNanos() - frameStart) / 1000}")
                    when {
                        current.condition() -> result.complete(SystemClock.elapsedRealtimeNanos())
                        SystemClock.elapsedRealtime() > deadline -> result.completeExceptionally(
                            AssertionError("Timed out: ${current.flatMap { it.config.getOrNull(SemanticsProperties.Text).orEmpty() }}"),
                        )
                        else -> clock.postFrameCallback(this)
                    }
                }
            })
        }
        return result
    }

    protected fun action(label: String, text: String? = null): Long {
        fun List<SemanticsNode>.target() = if (text == null) button(label) else firstOrNull {
            it.matches(label) && SemanticsActions.SetText in it.config && SemanticsProperties.Disabled !in it.config
        }
        repeat(3) {
            await { target() != null }
            var start = 0L
            runner.runOnMainSync {
                val node = nodes().target() ?: return@runOnMainSync
                start = SystemClock.elapsedRealtimeNanos()
                if (profile) android.util.Log.i("PlannerFrames", "action ${start / 1000000} ${if (text == null) "click" else "type"}")
                if (text == null) check(node.config[SemanticsActions.OnClick].action!!.invoke())
                else check(node.config[SemanticsActions.SetText].action!!.invoke(AnnotatedString(text)))
                if (profile) {
                    val dispatchUs = (SystemClock.elapsedRealtimeNanos() - start) / 1000
                    val bounds = WindowInspector.getGlobalWindowViews().map { window ->
                        val roots = window.allViews.filterIsInstance<ViewRootForTest>().map { it.view.height }.toList()
                        "${window.height}/$roots"
                    }
                    android.util.Log.i("PlannerFrames", "dispatchUs=$dispatchUs decor/compose=$bounds")
                }
            }
            if (start != 0L) return start
        }
        error("Could not act on $label")
    }

    protected fun measure(name: String, start: Long, condition: List<SemanticsNode>.() -> Boolean) {
        val duration = (await(condition) - start) / 1_000
        if (profile) android.util.Log.i("PlannerFrames", "$name ${start / 1000000} elapsedUs=$duration")
        timings.getOrPut(name) { mutableListOf() }.add(duration)
    }

    /**
     * Pauses before the next step so any keyboard show animation and its
     * synchronized inset frames finish first. Traces show them within 300 ms.
     */
    protected fun settle() {
        SystemClock.sleep(600)
        runner.waitForIdleSync()
    }

    protected fun planner(test: (MainActivity, Intent) -> Unit) {
        check(BuildConfig.APPLICATION_ID == "com.timebox.android.issue353.dev")
        val intent = Intent(runner.targetContext, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        val start = SystemClock.elapsedRealtimeNanos()
        val activity = runner.startActivitySync(intent) as MainActivity
        try {
            val admitted = await { (activity.application as TimeboxApplication).accountPlanner.value != null }
            action("Battle Plan")
            // The Active lane is composed off-screen with empty window bounds; wait for a visible To Do row.
            val ready = await { button("Filter tasks") != null && any { it.matches("Draft weekly plan") } }
            timings["launch"] = mutableListOf((ready - start) / 1_000)
            timings["restore"] = mutableListOf((ready - admitted) / 1_000)
            test(activity, intent)
        } finally {
            timings.forEach { (name, values) ->
                runner.sendStatus(0, Bundle().apply { putString("stream", "$name us=${values.joinToString(",")}\n") })
            }
            val bytes = runner.targetContext.noBackupFilesDir.walkTopDown()
                .filter { it.isFile && (it.name.contains("battle-plan-sync-v1") || it.name.startsWith("battle.db")) }.sumOf { it.length() }
            runner.sendStatus(0, Bundle().apply { putString("stream", "sync bytes=$bytes\n") })
            runner.runOnMainSync { activity.finish() }
        }
    }

}

class BattlePlanRecovery : BattlePlanHarness() {
    @Test
    fun migrateEncryptedQueue() {
        val id = java.util.UUID.randomUUID()
        val root = runner.targetContext
        val legacy = """{"revision":7,"operations":[{"title":"offline","localId":-1}],"tasks":{"large":"${"x".repeat(2500000)}"}}"""
        fun account() = com.timebox.android.data.AccountStorage(root, "migration-test", id)
        account().use { it.legacyBattlePlan.save(legacy) }
        account().use {
            val restored = JSONObject(checkNotNull(it.battlePlan.load()))
            check(restored.getJSONArray("operations").getJSONObject(0).getString("title") == "offline")
            check(restored.getJSONObject("tasks").getString("large").length == 2500000)
            check(it.legacyBattlePlan.load() == null)
            (it.battlePlan as com.timebox.android.data.BattlePlanDatabase).commit(null, """{"revision":7,"operations":[]}""")
        }
        account().use {
            val restored = JSONObject(checkNotNull(it.battlePlan.load()))
            check(restored.getJSONArray("operations").length() == 0)
            check(restored.getJSONObject("tasks").getString("large").length == 2500000)
            it.battlePlan.clear()
        }
        account().use { check(it.battlePlan.load() == null); it.battlePlan.clear() }
    }

    @Test
    fun rejectedRename() = planner { activity, _ ->
        val sync = checkNotNull((activity.application as TimeboxApplication).accountPlanner.value?.battlePlanSync)
        check(!sync.writesEnabled)
        val original = "Draft weekly plan"
        action(original)
        await { button("Close task") != null && count { it.matches(original) } >= 2 }
        action(original)
        action("Task title", "Unsaved local title")
        action("Save")
        await {
            any { it.matches("Local Battle Plan edits are paused while saved changes sync.") } &&
                any { it.config.getOrNull(SemanticsProperties.EditableText)?.text == "Unsaved local title" }
        }
        action("Back to task")
        action("Keep editing")
        action("Back to task")
        action("Discard field edit")
        await { button("Close task") != null && count { it.matches(original) } >= 2 }
        check(!sync.view.value.hasUnresolvedWork)
    }

    @Test
    fun drain() = planner { activity, _ ->
        val sync = checkNotNull((activity.application as TimeboxApplication).accountPlanner.value?.battlePlanSync)
        val title = args.getString("title")
        await { sync.view.value.tasks != null && sync.view.value.pending == 0 && (title == null || button(title) != null) }
        if (args.getString("large") == "true") {
            await {
                val rows = sync.view.value.confirmed
                rows.size == 500 && rows.sumOf { it.subtasks.size } == 1_000
            }
        }
        if (args.getString("conflict") == "true") {
            action("Review")
            await { any { it.matches("Attempted rename") } }
            action("Discard attempted title")
            await { !sync.view.value.hasUnresolvedWork }
        } else check(!sync.view.value.hasUnresolvedWork)
        if (args.getString("disabled") == "true") {
            check(!sync.writesEnabled)
            action("New task")
            action("Task title", "Must not send")
            action("Add task")
            await { any { it.matches("Local Battle Plan edits are paused while saved changes sync.") } }
            check(!sync.view.value.hasUnresolvedWork)
        }
    }

    @Test
    fun queueRename() = planner { _, _ ->
        val original = requireNotNull(args.getString("title"))
        action(original)
        await { button("Close task") != null && count { it.matches(original) } >= 2 }
        action(original)
        action("Task title", "Attempted rename")
        action("Save")
        await { button("Attempted rename") != null && none { it.matches("Edit task") } }
    }

    @Test
    fun taskLifecycle() = planner { activity, _ ->
        val account = checkNotNull((activity.application as TimeboxApplication).accountPlanner.value)
        val sync = checkNotNull(account.battlePlanSync)
        val title = checkNotNull(args.getString("title"))
        await { sync.view.value.days.isNotEmpty() }
        val repository = account.repository
        runBlocking {
            val id = sync.action("create", buildJsonObject { put("title", title) }).getOrThrow()
            val operation = checkNotNull(repository.trashBattleTask(id).getOrThrow())
            check(repository.listBattleTasks().getOrThrow().items.none { it.title == title })
            repository.undoTrash(id, operation).getOrThrow()
        }
        await { !sync.view.value.hasUnresolvedWork }
        val restored = sync.view.value.tasks!!.items.single { it.title == title }
        runBlocking {
            repository.completeBattleTask(restored.id).getOrThrow()
            repository.archiveCompletedBattleTasks(listOf(restored.id)).getOrThrow()
        }
        await { !sync.view.value.hasUnresolvedWork }
        check(sync.view.value.tasks!!.items.none { it.title == title })
    }

    @Test
    fun typePaths() = planner { activity, _ ->
        val account = checkNotNull((activity.application as TimeboxApplication).accountPlanner.value)
        val sync = checkNotNull(account.battlePlanSync)
        val root = checkNotNull(args.getString("title"))
        val renamed = root + "new"
        await { sync.view.value.days.isNotEmpty() }
        if (args.getString("verify") != "true") runBlocking {
            val leaf = account.repository.createTaskType("$root/planning").getOrThrow()
            val parent = account.repository.listTaskTypes().getOrThrow().single { it.name == root }
            account.repository.renameTaskType(parent.id, renamed, root).getOrThrow()
            sync.action("create", buildJsonObject {
                put("title", renamed)
                put("task_type_id", leaf.id)
            }).getOrThrow()
        }
        if (args.getString("settle") == "true") await { !sync.view.value.hasUnresolvedWork }
        val view = sync.view.value
        val leaf = view.taskTypes.single { it.name == "$renamed/planning" }
        check(view.taskTypes.any { it.name == renamed })
        check(view.tasks!!.items.single { it.title == renamed }.taskTypeId == leaf.id)
    }

    @Test
    fun multiDay() = planner { activity, _ ->
        val account = checkNotNull((activity.application as TimeboxApplication).accountPlanner.value)
        val sync = checkNotNull(account.battlePlanSync)
        val repository = account.repository
        val title = checkNotNull(args.getString("title"))
        await { sync.view.value.days.isNotEmpty() }
        val dates = sync.view.value.days.keys.sorted().takeLast(2).map(java.time.LocalDate::parse)
        val start = args.getString("minute","765").toInt()
        if (args.getString("verify") != "true") runBlocking {
            val placements = dates.mapIndexed { index,date ->
                val id = sync.action("create",buildJsonObject { put("title","$title $index"); put("ready_to_plan",true) }).getOrThrow()
                PlanningCommitPlacement(date,id,start,start+30)
            }
            val days = repository.commitPlan(placements).getOrThrow()
            check(days.size == 2)
            val id = placements.first().taskId
            val completion = repository.completeBattleTask(id).getOrThrow()
            check(completion.task.status == TaskStatus.Completed)
            repository.undoBattleTaskCompletion(id,completion.undoToken).getOrThrow()
        }
        if (args.getString("settle") == "true") await { !sync.view.value.hasUnresolvedWork }
        dates.forEachIndexed { i,date ->
            val row = sync.view.value.tasks!!.items.single { it.title == "$title $i" }
            check(!row.readyToPlan && row.status == TaskStatus.Open)
            check(sync.view.value.days.getValue(date.toString()).timeBlocks.any { it.taskId == row.id && it.startMinute == start })
        }
    }

    @Test
    fun planning() = planner { activity, _ ->
        val account = checkNotNull((activity.application as TimeboxApplication).accountPlanner.value)
        val sync = checkNotNull(account.battlePlanSync)
        val repository = account.repository
        val title = checkNotNull(args.getString("title"))
        await { sync.view.value.days.isNotEmpty() }
        val date = java.time.LocalDate.parse(sync.view.value.days.keys.sorted()[5])
        if (args.getString("verify") != "true") runBlocking {
            val id = sync.enqueueCreate(title).getOrThrow()
            val task = sync.view.value.tasks!!.items.single { it.title == title }
            sync.enqueueRename(task,title,"$title final").getOrThrow()
            val project = repository.createProject(ProjectCreate(title)).getOrThrow()
            val child = sync.action("create",buildJsonObject { put("parent_id",id); put("title","Passport") }).getOrThrow()
            sync.action("check",buildJsonObject { put("checked",true) },child).getOrThrow()
            repository.patchBattleTask(id,BattleTaskPatch(description=PatchField.of("Trip"),projectId=PatchField.of(project.id),
                readyToPlan=PatchField.of(true))).getOrThrow()
            val day = repository.createBlock(date,Lane.Planned,null,555,585,null,id).getOrThrow()
            val block = day.blocks.single { it.startMinute == 555 }
            repository.patchBlock(date,block.id,endMinute=590).getOrThrow()
        }
        if (args.getString("settle") == "true") await { !sync.view.value.hasUnresolvedWork }
        val task = sync.view.value.tasks!!.items.single { it.title == "$title final" }
        check(task.description == "Trip" && task.project?.name == title && task.subtasks.single().checked && !task.readyToPlan)
        check(sync.view.value.days.getValue(date.toString()).timeBlocks.single { it.taskId == task.id }.endMinute == 590)
    }

    @Test
    fun chain() = planner { activity, _ ->
        val prefix = requireNotNull(args.getString("title"))
        val final = "$prefix final"
        // Newly created Tasks are at the end of the Open lane. Larger
        // fixtures may not compose that row until we scroll to it.
        var lastScroll = 0L
        fun List<SemanticsNode>.createdRow(title: String): Boolean {
            if (button(title) != null) return true
            val now = SystemClock.elapsedRealtime()
            if (button("New task") != null && now - lastScroll >= 500) {
                val lane = firstOrNull { SemanticsProperties.VerticalScrollAxisRange in it.config && SemanticsActions.ScrollBy in it.config }
                lane?.config?.getOrNull(SemanticsActions.ScrollBy)?.action?.invoke(0f, 10_000f)
                lastScroll = now
            }
            return false
        }
        if (args.getString("verify") != "true") {
            action("New task")
            action("Task title", prefix)
            measure("create", action("Add task")) { createdRow(prefix) }
            action(prefix)
            await { button("Close task") != null && count { it.matches(prefix) } >= 2 }
            var previous = prefix
            for (title in listOf("$prefix second", final)) {
                action(previous)
                action("Task title", title)
                measure("save", action("Save")) { button(title) != null && none { it.matches("Edit task") } }
                previous = title
            }
            action("Close task")
        }
        await { button("Close task") == null && createdRow(final) }
        runner.runOnMainSync {
            check(nodes().count { it.matches(final) || it.matches(prefix) || it.matches("$prefix second") } == 1)
        }
        action(final)
        await { button("Close task") != null && count { it.matches(final) } >= 2 }
        action(final)
        await { any { it.config.getOrNull(SemanticsProperties.EditableText)?.text == final } }
        if (args.getString("settle") == "true") {
            val sync = checkNotNull((activity.application as TimeboxApplication).accountPlanner.value?.battlePlanSync)
            await { !sync.view.value.hasUnresolvedWork && sync.view.value.confirmed.count { it.title == final } == 1 }
            check(sync.view.value.tasks!!.items.count { it.title.startsWith(prefix) } == 1)
            await { any { it.config.getOrNull(SemanticsProperties.EditableText)?.text == final } }
        }
    }

    @Test
    fun switchAccounts() = planner { activity, _ ->
        val app = activity.application as TimeboxApplication
        val alice = "Draft weekly plan"
        val bob = "Update reading list"
        for ((name, expected, forbidden) in listOf(Triple("Bob", bob, alice), Triple("Alice", alice, bob))) {
            val previous = checkNotNull(app.accountPlanner.value?.battlePlanSync)
            runBlocking { previous.eraseForSignOut(discard = false).getOrThrow() }
            runner.runOnMainSync { app.accountAuth.signOut() }
            action("Continue as $name")
            await { app.accountPlanner.value != null }
            action("Battle Plan")
            await {
                check(none { it.matches(forbidden) })
                button(expected) != null
            }
            check(previous.view.value.tasks == null)
        }
    }

}

class BattlePlanBenchmark : BattlePlanHarness() {
    @Test
    fun coldDay() {
        val intent = Intent(runner.targetContext, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        // startActivitySync can return after the session check has already finished.
        var sawSignIn = false
        val firstUsableDay = observeFrames {
            if (any { it.matches("Open your day") }) sawSignIn = true
            button("Plan") != null
        }
        val start = SystemClock.elapsedRealtimeNanos()
        val activity = runner.startActivitySync(intent)
        try {
            val ready = firstUsableDay.get(20, TimeUnit.SECONDS)
            runner.sendStatus(0, Bundle().apply {
                putString("stream", "day us=${(ready - start) / 1_000} signIn=$sawSignIn\n")
            })
        } finally {
            runner.runOnMainSync { activity.finish() }
        }
    }

    @Test
    fun cold() = planner { _, _ -> }

    @Test
    fun idle() = planner { _, _ ->
        // Allow startup refreshes to settle, then bracket the proxy trace.
        SystemClock.sleep(3_000)
        val start = System.currentTimeMillis()
        SystemClock.sleep(15_000)
        val end = System.currentTimeMillis()
        runner.sendStatus(0, Bundle().apply { putString("stream", "idleMs=$start,$end\n") })
        await { button("Draft weekly plan") != null }
    }

    @Test
    fun swipe() = planner { _, _ ->
        action("Day")
        val today = java.time.LocalDate.now(java.time.ZoneId.of("Asia/Singapore"))
        fun List<SemanticsNode>.loaded(date: java.time.LocalDate) =
            any { it.config.getOrNull(SemanticsProperties.TestTag) == "loaded-day-$date" }
        await { loaded(today) }
        SystemClock.sleep(500)
        lateinit var column: androidx.compose.ui.geometry.Rect
        runner.runOnMainSync {
            column = nodes().first { it.config.getOrNull(SemanticsProperties.TestTag) == "day-column" }.boundsInWindow
        }
        repeat(samples) { index ->
            val forward = index % 2 == 0
            val target = if (forward) today.plusDays(1) else today
            val down = SystemClock.uptimeMillis()
            fun touch(action: Int, fraction: Float) {
                val x = column.left + column.width * if (forward) 0.85f - fraction * 0.7f else 0.15f + fraction * 0.7f
                val event = MotionEvent.obtain(down, SystemClock.uptimeMillis(), action, x, column.center.y, 0)
                event.source = android.view.InputDevice.SOURCE_TOUCHSCREEN
                try {
                    runner.sendPointerSync(event)
                } finally {
                    event.recycle()
                }
            }
            touch(MotionEvent.ACTION_DOWN, 0f)
            for (step in 1..8) {
                SystemClock.sleep(16)
                touch(MotionEvent.ACTION_MOVE, step / 8f)
            }
            val released = SystemClock.elapsedRealtimeNanos()
            touch(MotionEvent.ACTION_UP, 1f)
            // The date heading changes on release before the spring settles.
            measure("swipe", released) { loaded(target) && button("Display settings") != null }
        }
    }

    @Test
    fun daySwitch() = planner { _, _ ->
        action("Day")
        await { button("Display settings") != null }
        val formatter = java.time.format.DateTimeFormatter.ofPattern("EEEE, MMMM d, uuuu", java.util.Locale.ENGLISH)
        val today = java.time.LocalDate.now(java.time.ZoneId.of("Asia/Singapore"))
        val next = if (today.dayOfWeek == java.time.DayOfWeek.SUNDAY) today.minusDays(1) else today.plusDays(1)
        repeat(samples) {
            val label = (if (it % 2 == 0) next else today).format(formatter)
            measure("daySwitch", action(label)) {
                any { it.matches("Selected date, $label") } && button("Display settings") != null
            }
        }
    }

    @Test
    fun dayResize() = planner { activity, _ ->
        val account = checkNotNull((activity.application as TimeboxApplication).accountPlanner.value)
        val sync = checkNotNull(account.battlePlanSync)
        await { sync.view.value.days.isNotEmpty() }
        val key = sync.view.value.days.keys.sorted()[4]
        val date = java.time.LocalDate.parse(key)
        val blocks = sync.view.value.days.getValue(key).timeBlocks
        val start = (420..1320 step 60).first { minute ->
            blocks.none { it.startMinute < minute + 40 && it.endMinute > minute }
        }
        runBlocking {
            account.repository.createBlock(date, Lane.Planned, null, start, start + 30, null, null).getOrThrow()
            fun currentId() = sync.view.value.days.getValue(key).timeBlocks.single { it.startMinute == start && it.lane == "planned" }.id
            try {
                repeat(samples) {
                    val end = start + if (it % 2 == 0) 35 else 30
                    val before = SystemClock.elapsedRealtimeNanos()
                    account.repository.patchBlock(date, currentId(), endMinute = end).getOrThrow()
                    measure("resizeProjection", before) {
                        sync.view.value.days.getValue(key).timeBlocks.any { it.startMinute == start && it.endMinute == end }
                    }
                }
            } finally {
                account.repository.deleteBlock(date, currentId()).getOrThrow()
            }
        }
    }

    @Test
    fun propagation() = planner { activity, intent ->
        val client = OkHttpClient()
        var token: String? = null
        fun send(path: String, body: String, method: String = "POST"): String {
            val request = Request.Builder().url("http://10.0.2.2:18055/$path")
                .method(method, body.toRequestBody("application/json".toMediaType()))
            token?.let { request.header("Authorization", "Bearer $it") }
            return client.newCall(request.build()).execute().use {
                check(it.isSuccessful) { "HTTP ${it.code}" }
                it.body?.string().orEmpty()
            }
        }
        token = JSONObject(send("auth/v1/token?grant_type=dev", """{"profile":"alice"}""")).getString("access_token")
        send("auth/session", """{"timezone":"Asia/Singapore"}""")
        repeat(samples) { index ->
            val title = if (index == samples - 1) "Draft weekly plan" else "Remote $index"
            val background = args.getString("background") == "true"
            if (background) {
                runner.runOnMainSync { activity.moveTaskToBack(true) }
                await { activity.lifecycle.currentState == Lifecycle.State.CREATED }
            }
            val start = SystemClock.elapsedRealtimeNanos()
            send("tasks/1", JSONObject().put("title", title).toString(), "PATCH")
            if (background) runner.targetContext.startActivity(intent)
            measure("propagation", start) { button(title) != null }
        }
    }

    @Test
    fun editDraft() = planner { _, _ ->
        val original = "Draft weekly plan"
        action(original)
        await { button("Close task") != null && count { it.matches(original) } >= 2 }
        action(original)
        action("Task title", "x".repeat(501))
        await { any { it.matches("Task title must be 500 characters or fewer.") } && button("Save") == null }
        action("Task title", "Temporary title")
        action("Task description", "Temporary description")
        action("Back to task")
        action("Keep editing")
        await {
            val texts = mapNotNull { it.config.getOrNull(SemanticsProperties.EditableText)?.text }
            "Temporary title" in texts && "Temporary description" in texts && button("Save") != null
        }
        action("Back to task")
        action("Discard field edit")
        await { button(original) != null && none { it.matches("Edit task") } }
        action(original)
        await { any { it.config.getOrNull(SemanticsProperties.EditableText)?.text == original } }
    }

    @Test
    fun typing() = planner { _, _ ->
        val original = "Draft weekly plan"
        action(original)
        await { button("Close task") != null && count { it.matches(original) } >= 2 }
        action(original)
        // Separate sustained editing from the first input during IME startup.
        repeat(samples) { index ->
            val text = if (index % 2 == 0) "$original!" else original
            measure("typing", action("Task title", text)) {
                any { it.config.getOrNull(SemanticsProperties.EditableText)?.text == text }
            }
        }
        if (samples % 2 != 0) action("Task title", original)
        action("Back to task")
        await { button("Close task") != null && none { it.matches("Edit task") } }
    }

    @Test
    fun admittedPlanner() = planner { activity, intent ->
        val original = "Draft weekly plan"
        val changed = "Draft weekly plan edited"
        val foregroundOnly = args.getString("foregroundOnly") == "true"
        val settleKeyboard = args.getString("settleKeyboard") == "true"
        await { button(original) != null }
        repeat(samples) { index ->
            action("Day")
            await { button("Display settings") != null && button("Filter tasks") == null }
            measure("return", action("Battle Plan")) { button(original) != null }
            measure("detail", action(original)) { button("Close task") != null && count { it.matches(original) } >= 2 }
            for (title in listOf(changed, original)) {
                action(if (title == changed) original else changed)
                measure("input", action("Task title", title)) {
                    any { it.config.getOrNull(SemanticsProperties.EditableText)?.text == title }
                }
                // Editing can raise the soft keyboard. Optionally save only after its
                // animation ends, as a user does who reads the text before saving.
                if (settleKeyboard) settle()
                measure("save", action("Save")) { button(title) != null && none { it.matches("Edit task") } }
            }
            action("Close task")
            await { button("Close task") == null && button(original) != null }
            if (!foregroundOnly) {
                runner.runOnMainSync { activity.moveTaskToBack(true) }
                await { activity.lifecycle.currentState == Lifecycle.State.CREATED }
                val resume = SystemClock.elapsedRealtimeNanos()
                runner.targetContext.startActivity(intent)
                measure("resume", resume) { activity.lifecycle.currentState == Lifecycle.State.RESUMED && button(original) != null }
            }
            runner.sendStatus(0, Bundle().apply { putString("stream", "iteration=${index + 1}\n") })
        }
        action("Filter tasks")
        repeat(samples) {
            measure("filter", action("High")) { any { it.matches("No matching to do tasks") } }
            action("Clear all")
            await { button(original) != null }
        }
    }
}
