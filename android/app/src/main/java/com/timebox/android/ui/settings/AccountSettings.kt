package com.timebox.android.ui.settings

import com.timebox.android.ui.components.TimeboxDialog
import com.timebox.android.ui.components.DialogTone
import com.timebox.android.ui.components.SheetPrimary
import com.timebox.android.tryLaunchExternal
import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import com.timebox.android.data.remote.AccountInfo
import com.timebox.android.data.remote.AssistantGrant
import com.timebox.android.ui.LocalAccountPlanner
import com.timebox.android.ui.components.SettingRow
import com.timebox.android.ui.components.TimeboxSwitch
import com.timebox.android.ui.theme.TimeboxTheme
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import retrofit2.HttpException

private const val PendingWorkoutSignOut = "Pending workout changes stay on this device. Sign back in to this account to sync or review them."

/** [label] names the result; [tone] is Destructive only when data is lost for good. */
private class Confirmation(
    val title: String,
    val explanation: String,
    val label: String = title.removeSuffix("?"),
    val tone: DialogTone = DialogTone.Neutral,
    val action: suspend () -> Unit,
)

@Composable
internal fun AccountSettings(
    page: SettingsPage?,
    onSignOut: () -> Unit,
    directory: @Composable (String?, Int?) -> Unit,
) {
    val planner = checkNotNull(LocalAccountPlanner.current)
    val api = planner.repository.accountApi
    val resolver = LocalContext.current.contentResolver
    val scope = rememberCoroutineScope()
    var account by remember { mutableStateOf<AccountInfo?>(null) }
    var grants by remember { mutableStateOf<List<AssistantGrant>?>(null) }
    var confirmation by remember { mutableStateOf<Confirmation?>(null) }
    var confirmWorkoutSignOut by remember { mutableStateOf(false) }
    var message by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    var pickingFile by rememberSaveable { mutableStateOf(false) }
    var destination by remember { mutableStateOf<Uri?>(null) }
    var openingAssistants by remember { mutableStateOf(false) }

    fun runAction(action: suspend () -> Unit) {
        if (busy || !planner.lease.active) return
        busy = true
        message = null
        scope.launch {
            try {
                action()
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (error: Exception) {
                message = if ((error as? HttpException)?.code() == 428)
                    "Sign out on this device, then sign in again and retry within 15 minutes."
                else "Could not complete the request. Check your connection and try again."
            } finally {
                busy = false
            }
        }
    }

    fun signOutDevice() {
        if (planner.localCommands.pending) {
            confirmation = Confirmation(
                "Discard unsent commands and sign out?",
                "Stay signed in until sent, or discard local commands, recordings and unsynced Task changes.",
                label = "Discard and sign out",
                tone = DialogTone.Destructive,
            ) {
                check(planner.localCommands.discard())
                onSignOut()
            }
            return
        }
        val sync = planner.battlePlanSync
        if (sync == null) {
            onSignOut()
        } else scope.launch {
            if (sync.eraseForSignOut(discard = false).isSuccess) {
                onSignOut()
            } else {
                confirmation = Confirmation(
                    "Discard local Task changes and sign out?",
                    "Stay signed in to let changes sync, or discard the task changes saved on this device.",
                    label = "Discard and sign out",
                    tone = DialogTone.Destructive,
                ) { onSignOut() }
            }
        }
    }

    suspend fun refreshGrants(): List<AssistantGrant> = try {
        api.grants().also { grants = it }
    } catch (error: Exception) {
        // Never leave an outdated list on screen after a failed refresh.
        grants = null
        throw error
    }

    suspend fun changeAccess(disconnecting: List<AssistantGrant>? = null, change: suspend () -> Unit) {
        val removed = removedNow(change)
        val current = refreshGrants()
        message = if (!removed) AccessAlreadyRemoved else disconnecting?.let { stillConnected(it, current) }
    }

    fun reload() = runAction {
        account = api.account()
        refreshGrants()
    }
    LaunchedEffect(planner) { reload() }
    LaunchedEffect(page) {
        if (page == SettingsPage.Assistants) {
            grants = null
            openingAssistants = true
        }
    }
    // Wait for any earlier request so its older list cannot replace this one.
    LaunchedEffect(openingAssistants, busy) {
        if (!openingAssistants || busy) return@LaunchedEffect
        openingAssistants = false
        runAction {
            if (account == null) account = api.account()
            refreshGrants()
        }
    }

    val export = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("application/json")) { uri ->
        if (!pickingFile) return@rememberLauncherForActivityResult
        pickingFile = false
        destination = uri
    }
    LaunchedEffect(destination, busy) {
        val uri = destination ?: return@LaunchedEffect
        if (busy) return@LaunchedEffect
        destination = null
        runAction {
            api.exportAccount().use { body ->
                withContext(Dispatchers.IO) {
                    check(planner.lease.active)
                    checkNotNull(resolver.openOutputStream(uri)).use { output ->
                        val buffer = ByteArray(DEFAULT_BUFFER_SIZE)
                        val input = body.byteStream()
                        while (true) {
                            val count = input.read(buffer)
                            if (count < 0) break
                            ensureActive()
                            check(planner.lease.active)
                            output.write(buffer, 0, count)
                        }
                    }
                }
            }
            message = "Export saved. Keep this file private."
        }
    }

    if (page == null) directory(account?.email, grants?.distinctBy { it.groupId }?.size)
    if (page == SettingsPage.Account) SettingsGroup(title = "Account", scope = "Google") {
        val identity = account
        SettingRow(identity?.email ?: "Timebox account", identity?.let {
            (if (it.admin) "Administrator" else "Member") + " · ${it.status} · This device"
        }) {
            TextButton(onClick = {
                scope.launch {
                    val pending = planner.workouts.hasPendingChanges()
                    if (planner.lease.active) {
                        if (pending) confirmWorkoutSignOut = true else signOutDevice()
                    }
                }
            }) { Text("Sign out") }
        }
        if (identity != null) {
            SettingRow("All phones and browsers", "Connected assistants keep their access.") {
                TextButton(enabled = !busy, onClick = {
                    if (planner.battlePlanSync?.view?.value?.hasUnresolvedWork == true) {
                        message = "Sync or review your task changes before signing out everywhere."
                        return@TextButton
                    }
                    runAction {
                        val explanation = "This ends all Timebox app and browser sessions for ${identity.email}. Connected assistants keep their access. Unsent commands and recordings on this device will be discarded."
                        val detail = if (planner.workouts.hasPendingChanges()) "$explanation\n\n$PendingWorkoutSignOut" else explanation
                        confirmation = Confirmation("Sign out everywhere?", detail, label = "Sign out everywhere") {
                            api.signOutAll()
                            planner.localCommands.discard()
                            if (planner.lease.active) onSignOut()
                        }
                    }
                }) { Text("Sign out all") }
            }
            SettingRow("Export planner", "Save a private JSON file.") {
                TextButton(enabled = !busy && !pickingFile, onClick = {
                    pickingFile = true
                    if (!tryLaunchExternal { export.launch("timebox.json") }) {
                        pickingFile = false
                        message = "No app is available to save the export."
                    }
                }) { Text("Export") }
            }
            SettingRow("Delete account", "Recoverable for 30 days.") {
                TextButton(enabled = !busy, onClick = {
                    if (planner.battlePlanSync?.view?.value?.hasUnresolvedWork == true) {
                        message = "Sync or review your task changes before deleting your account."
                        return@TextButton
                    }
                    confirmation = Confirmation("Delete account?", "${identity.email} will lose access to Timebox. Sign in again within 30 days to recover this planner. After that, deletion is permanent.", label = "Delete account", tone = DialogTone.Destructive) {
                        api.deleteAccount()
                        if (planner.lease.active) onSignOut()
                    }
                }) { Text("Delete", color = TimeboxTheme.colors.error) }
            }
        }
    }
    if (page == SettingsPage.Assistants) grants?.let { connected ->
        SettingsGroup(title = "Connected assistants", scope = "All devices",
            description = if (connected.isEmpty()) "No assistants have access." else null) {
            connected.groupBy { it.groupId }.forEach { (id, connections) ->
                val first = connections.first()
                val name = first.client
                val allowed = connections.any { "write" in it.permissions }
                val adjustable = first.assistantId != null && (allowed || connections.any { it.writePaused })
                var expanded by remember(id) { mutableStateOf(false) }
                SettingRow(name, when {
                    adjustable -> "Allow changes to my planner"
                    first.assistantId == null -> if (allowed) "Read and write" else "Read only"
                    else -> "Read only. Reconnect and approve changes to allow edits."
                }) {
                    if (adjustable) TimeboxSwitch(checked = allowed, label = "Allow changes by $name",
                        onCheckedChange = { enabled ->
                            runAction { changeAccess { api.setAssistantAccess(id, mapOf("allow_changes" to enabled)) } }
                        })
                }
                Row {
                    TextButton(onClick = { expanded = !expanded }) {
                        val count = if (connections.size == 1) "1 connection" else "${connections.size} connections"
                        Text(if (expanded) "Hide connections" else count)
                    }
                    TextButton(enabled = !busy, onClick = {
                        confirmation = Confirmation("Disconnect $name?", "This removes all listed connections for $name.", label = "Disconnect") {
                            changeAccess(disconnecting = connections) { api.disconnect(connections) }
                        }
                    }) { Text("Disconnect") }
                }
                if (expanded) connections.forEach { grant ->
                    SettingRow(grant.access, "Connected ${grant.connectionLabel(connections)}") {
                        TextButton(enabled = !busy, onClick = {
                            confirmation = Confirmation("Revoke access?", revokeExplanation(grant, connections), label = "Revoke access") {
                                changeAccess { api.revokeGrant(grant.id) }
                            }
                        }) { Text("Revoke") }
                    }
                }
            }
        }
    }
    if (page == SettingsPage.Account || page == SettingsPage.Assistants) {
        message?.let { Text(it, Modifier.padding(12.dp), style = TimeboxTheme.type.bodySmall, color = TimeboxTheme.colors.on) }
        if (grants == null) {
            if (!busy && !openingAssistants) TextButton(onClick = ::reload) { Text("Retry") }
            else if (page == SettingsPage.Assistants) Text("Loading assistants…", Modifier.padding(12.dp),
                style = TimeboxTheme.type.bodySmall, color = TimeboxTheme.colors.on)
        }
    }
    if (confirmWorkoutSignOut) {
        TimeboxDialog(
            title = "Sign out?",
            body = PendingWorkoutSignOut,
            onDismiss = { confirmWorkoutSignOut = false },
            kicker = "Account",
            primary = SheetPrimary.Action("Sign out") {
                confirmWorkoutSignOut = false
                signOutDevice()
            },
        )
    }
    confirmation?.let { pending ->
        TimeboxDialog(
            title = pending.title,
            body = pending.explanation,
            onDismiss = { confirmation = null },
            kicker = "Account",
            tone = pending.tone,
            primary = SheetPrimary.Action(pending.label) { confirmation = null; runAction(pending.action) },
        )
    }
}
