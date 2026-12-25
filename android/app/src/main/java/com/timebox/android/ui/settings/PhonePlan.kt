package com.timebox.android.ui.settings

import com.timebox.android.openWebLink
import com.timebox.android.auth.ConnectionProblem
import androidx.lifecycle.withResumed
import androidx.compose.foundation.layout.Box
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.platform.LocalContext
import com.timebox.android.auth.ChatGPTConnection
import com.timebox.android.data.remote.ChatGPTPlan
import com.timebox.android.ui.components.SettingRow
import com.timebox.android.ui.theme.TimeboxTheme
import kotlinx.coroutines.*

@Composable
internal fun PhonePlan(connection: ChatGPTConnection) {
    val context = LocalContext.current
    val lifecycle = androidx.lifecycle.compose.LocalLifecycleOwner.current.lifecycle
    val scope = rememberCoroutineScope()
    var plan by remember(connection) { mutableStateOf<ChatGPTPlan?>(null) }
    var problem by remember(connection) { mutableStateOf<String?>(null) }
    var job by remember(connection) { mutableStateOf<Job?>(null) }
    var expanded by remember { mutableStateOf(false) }
    suspend fun refresh() {
        plan = withContext(Dispatchers.IO) { connection.status() }
    }
    LaunchedEffect(connection) {
        try { refresh() } catch (_: Exception) { problem = "Could not read the ChatGPT connection." }
    }
    fun run(failure: String, action: suspend () -> Unit) {
        if (job != null) return
        problem = null
        job = scope.launch {
            try {
                action()
            } catch (_: TimeoutCancellationException) {
                problem = "ChatGPT sign-in timed out. Try again."
            } catch (e: CancellationException) {
                throw e
            } catch (e: ConnectionProblem) {
                problem = e.message
            } catch (_: Exception) {
                problem = failure
            } finally {
                job = null
                if (isActive) refresh()
            }
        }
    }
    SettingsGroup(title = "ChatGPT plan", scope = "This device",
        description = "Use your ChatGPT allowance for Assistant and Quick Tracking. Your phone sends messages and planner context to OpenAI. Timebox receives answers and tool calls.") {
        val current = plan
        if (current != null && current.model == null) {
            if (job == null) {
                TextButton(onClick = {
                    run("Could not connect. Allow ChatGPT plan usage and try again.") {
                        connection.connect(resume = { lifecycle.withResumed { } }) { url ->
                            if (!context.openWebLink(url)) throw ConnectionProblem("Couldn’t open ChatGPT sign-in. Check your browser.")
                        }
                    }
                }) { Text("Continue with ChatGPT") }
            } else TextButton(onClick = { job?.cancel() }) { Text("Cancel sign-in") }
        } else if (current != null) {
            SettingRow("Using ChatGPT plan", current.models.find { it.slug == current.model }?.name ?: current.model) {
                Box {
                    TextButton(enabled = job == null, onClick = { expanded = true }) { Text("Change") }
                    DropdownMenu(expanded = expanded, onDismissRequest = { expanded = false }) {
                        current.models.forEach { model ->
                            DropdownMenuItem(text = { Text(model.name) }, onClick = {
                                expanded = false
                                run("Could not change model.") { connection.select(model.slug) }
                            })
                        }
                    }
                }
            }
            TextButton(onClick = {
                if (!context.openWebLink("https://chatgpt.com/settings/usage")) {
                    problem = "Couldn’t open ChatGPT usage. Check your browser."
                }
            }) { Text("Manage usage") }
            TextButton(enabled = job == null, onClick = {
                run("Check access in ChatGPT settings.") { connection.disconnect() }
            }) { Text("Disconnect and use Timebox AI") }
        }
        problem?.let { Text(it, color = TimeboxTheme.colors.error, style = TimeboxTheme.type.bodySmall) }
    }
}
