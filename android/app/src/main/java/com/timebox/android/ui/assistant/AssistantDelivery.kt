package com.timebox.android.ui.assistant

import android.annotation.SuppressLint
import android.app.*
import android.content.Context
import android.content.Intent
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import com.google.firebase.FirebaseApp
import com.google.firebase.messaging.FirebaseMessaging
import com.google.firebase.messaging.FirebaseMessagingService
import com.google.firebase.messaging.RemoteMessage
import com.timebox.android.MainActivity
import com.timebox.android.R
import com.timebox.android.auth.AccountLease
import com.timebox.android.ui.components.SettingRow
import com.timebox.android.ui.settings.SettingsGroup
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.serialization.json.*
import java.util.UUID

private const val CHANNEL = "assistant-results"
private const val PREFIX = "assistant."
private fun Context.pushStore() = getSharedPreferences("assistantDelivery", Context.MODE_PRIVATE)
private fun Context.alerts() = getSystemService(NotificationManager::class.java)
private fun Context.clearAlerts() {
    val manager = alerts()
    for (n in manager.activeNotifications) if (n.tag?.startsWith(PREFIX) == true) manager.cancel(n.tag, n.id)
}

internal data class PushTap(val binding: String, val id: String, val version: Long, val action: String) {
    fun allowed(current: String, row: PlannerNotice?) = current == binding && row?.id == id &&
        row.version == version && row.unread && action in listOf("undo", "retry", "reply") && action in row.actions
}

private val pendingTap = MutableStateFlow<PushTap?>(null)
private val tokenRevision = MutableStateFlow(0)
@Volatile private var foreground = false

internal fun acceptAlert(data: JsonObject, binding: String?, enabled: Boolean, revision: Long, visible: Boolean): Boolean =
    enabled && !binding.isNullOrEmpty() && binding == data.field("binding") &&
        (data.field("withdraw") == "true" || !visible && (data.field("revision")?.toLongOrNull() ?: -1) >= revision)

// This trampoline is not exported. A public VIEW intent cannot request an action.
class AssistantAlertEntry : Activity() {
    override fun onCreate(state: android.os.Bundle?) {
        super.onCreate(state)
        val binding = intent.getStringExtra("binding")
        if (binding != null && binding == pushStore().getString("binding", null)) {
            pendingTap.value = PushTap(binding, intent.getStringExtra("id").orEmpty(),
                intent.getLongExtra("version", -1), intent.action ?: "view")
        }
        startActivity(Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP))
        finish()
    }
}

class AssistantMessaging : FirebaseMessagingService() {
    override fun onNewToken(token: String) { tokenRevision.value += 1 }

    override fun onMessageReceived(message: RemoteMessage) {
        val data = runCatching { Json.parseToJsonElement(message.data.getValue("timebox")).jsonObject }.getOrNull() ?: return
        receiveAlert(this, data)
    }
}

@SuppressLint("MissingPermission")
internal fun receiveAlert(context: Context, data: JsonObject) {
    val store = context.pushStore()
    val binding = data.field("binding") ?: return
    if (!acceptAlert(data, store.getString("binding", null), store.getBoolean("enabled", false),
            store.getLong("revision", 0), foreground)) return
    val id = data.field("id") ?: return
    val version = data.field("version")?.toLongOrNull() ?: return
    val tag = PREFIX + id
    val manager = context.alerts()
    val old = manager.activeNotifications.firstOrNull { it.tag == tag }
    if ((old?.notification?.extras?.getLong("version") ?: 0) > version) return
    val revision = data.field("revision")?.toLongOrNull() ?: return
    if (data.field("withdraw") == "true") {
        manager.cancel(tag, 1)
        if (revision > store.getLong("revision", 0)) store.edit().putLong("revision", revision).apply()
        return
    }
    if (!NotificationManagerCompat.from(context).areNotificationsEnabled()) return
    manager.createNotificationChannel(NotificationChannel(CHANNEL, "Assistant alerts", NotificationManager.IMPORTANCE_DEFAULT))
    fun intent(action: String): PendingIntent {
        val target = Intent(context, AssistantAlertEntry::class.java).setAction(action)
            .setData(android.net.Uri.parse("timebox-alert://local/$binding/$id/$version"))
            .putExtra("binding", binding).putExtra("id", id).putExtra("version", version)
        return PendingIntent.getActivity(context, 0, target, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
    }
    val notice = NotificationCompat.Builder(context, CHANNEL).setSmallIcon(R.drawable.ic_notification_reminder)
        .setContentTitle(data.field("title")).setContentText(data.field("text"))
        .setAutoCancel(true).setVisibility(NotificationCompat.VISIBILITY_PRIVATE).setOnlyAlertOnce(true)
        .setNumber(data.field("badge")?.toIntOrNull() ?: 0).setContentIntent(intent("view"))
        .addExtras(android.os.Bundle().apply { putLong("version", version) })
    for (action in data["actions"]?.jsonArray.orEmpty().map { it.jsonPrimitive.content }) {
        if (action in setOf("undo", "retry", "reply")) notice.addAction(
            NotificationCompat.Action.Builder(0, action.replaceFirstChar { it.uppercase() }, intent(action))
                .setAuthenticationRequired(true).build())
    }
    if (binding == store.getString("binding", null) && store.getBoolean("enabled", false) && !foreground) {
        try {
            manager.notify(tag, 1, notice.build())
        } catch (_: SecurityException) { return }
        if (binding != store.getString("binding", null) || !store.getBoolean("enabled", false)) {
            manager.cancel(tag, 1)
            return
        }
        store.edit().putLong("revision", revision).putLong("display.$id", version).apply()
    }
}

internal fun clearPush(context: Context, owner: UUID) {
    val store = context.pushStore()
    if (owner.toString() != store.getString("owner", null)) return
    val installation = store.getString("installation", null)
    store.edit().clear().putString("installation", installation).commit()
    pendingTap.value = null
    context.clearAlerts()
}

internal val LocalDelivery = compositionLocalOf<AssistantDelivery?> { null }

internal class AssistantDelivery(private val context: Context, private val lease: AccountLease,
    private val assistant: AssistantController, private val server: String) {
    private val store = context.pushStore()
    private val installation = store.getString("installation", null) ?: UUID.randomUUID().toString()
    private val owner = lease.accountId.toString()
    val binding = store.getString("binding", null)?.takeIf { store.getString("owner", null) == owner }
        ?: UUID.randomUUID().toString()
    init {
        if (store.getString("binding", null) != binding) {
            context.clearAlerts()
            store.edit().clear().putString("installation", installation).putString("binding", binding)
                .putString("owner", owner).apply()
        }
        lease.installation = installation
        lease.revokeBody = payload("revoke").toString()
    }
    private val configured get() = FirebaseApp.getApps(context).isNotEmpty()
    var options by mutableStateOf<JsonObject?>(null)
    var subscribed by mutableStateOf(false)
    var available by mutableStateOf(false)
    var mode by mutableStateOf("summary")
    var issue by mutableStateOf<String?>(null)
    private val current get() = lease.active && binding == store.getString("binding", null)

    suspend fun handle(tap: PushTap, inbox: NotificationInbox): Int? {
        if (!current || tap.binding != binding) {
            pendingTap.compareAndSet(tap, null)
            return null
        }
        return inbox.openPush(tap) { binding.takeIf { current && pendingTap.compareAndSet(tap, null) } }
    }

    private fun payload(action: String, extra: JsonObjectBuilder.() -> Unit = {}) = buildJsonObject {
        put("installation", installation); put("binding", binding); put("platform", "android"); put("action", action)
        extra()
    }

    suspend fun change(action: String, extra: JsonObjectBuilder.() -> Unit = {}) {
        if (!current) return
        try {
            val result = assistant.commandTransport(server).reviewRequest("delivery", payload(action, extra))
            if (!current || action == "away" || action == "display") return
            (result["options"] as? JsonObject)?.let { options = it }
            available = configured && result.field("available") == "true"
            subscribed = result.field("subscribed") == "true"
            mode = result.field("preview") ?: "summary"
            if (action == "enable" || action == "disable") {
                store.edit().putBoolean("enabled", subscribed).apply()
                if (!subscribed) context.clearAlerts()
            }
            issue = null
        } catch (e: CancellationException) { throw e }
        catch (_: Exception) { issue = "Could not update notification settings. Try again." }
    }

    suspend fun register() {
        if (!available || !current) return
        val result = runCatching {
            withContext(Dispatchers.IO) { com.google.android.gms.tasks.Tasks.await(FirebaseMessaging.getInstance().token, 12, java.util.concurrent.TimeUnit.SECONDS) }
        }.getOrNull()
        if (result == null) { issue = "Could not register this phone. Try again."; return }
        change("enable") { putJsonObject("address") { put("token", result) } }
    }

    fun sync(inbox: NotificationInbox) {
        if (!current || !store.getBoolean("enabled", false) || inbox.revision < store.getLong("revision", 0)) return
        val manager = context.alerts()
        for (alert in manager.activeNotifications) {
            val key = alert.tag?.takeIf { it.startsWith(PREFIX) }?.removePrefix(PREFIX) ?: continue
            if (inbox.copies[key] != alert.notification.extras.getLong("version"))
                manager.cancel(alert.tag, alert.id)
        }
        if (inbox.revision >= 0) store.edit().putLong("revision", inbox.revision).apply()
    }

    suspend fun resume(permission: Boolean) {
        change("join")
        if (!current) return
        if (subscribed && (!permission || context.alerts().getNotificationChannel(CHANNEL)?.importance == NotificationManager.IMPORTANCE_NONE))
            change("disable")
        else if (available && permission && store.getBoolean("enabled", false)) register()
        for ((key, version) in store.all) if (key.startsWith("display.") && version is Long) {
            change("display") { put("id", key.removePrefix("display.")); put("version", version) }
            if (current && issue == null) store.edit().remove(key).apply()
        }
    }
}

// The last poll before leaving may still show a running command, or no row at all.
// Consume only the same tap on the same login after the refresh finishes.
internal suspend fun NotificationInbox.openPush(tap: PushTap, consume: () -> String?): Int? {
    refresh()
    val binding = consume() ?: return null
    if (binding != tap.binding) return null
    error = null
    open()
    if (offline) return null
    links.firstOrNull { it.id == tap.id && it.version == tap.version }?.let {
        pendingVisit = it
        return null
    }
    val index = items.indexOfFirst { it.id == tap.id }
    val row = items.getOrNull(index)
    if (row == null || row.version != tap.version) error = "This notification changed. Review the latest details."
    if (row == null) return null
    expanded[row.id] = true
    if (tap.allowed(binding, row)) {
        if (tap.action == "reply") drafts.putIfAbsent(row.run, "")
        else requestedAction = tap
    }
    val headers = items.take(index + 1).map { it.group }.distinct().size
    return index + headers + if (local != null) 1 else 0
}

@Composable
internal fun ObserveDelivery(device: AssistantDelivery, inbox: NotificationInbox, list: LazyListState,
                             unlocked: Boolean, permission: Boolean) {
    val revision by tokenRevision.collectAsState()
    val tap by pendingTap.collectAsState()
    DisposableEffect(device, unlocked) {
        foreground = unlocked
        onDispose { foreground = false }
    }
    LaunchedEffect(device, unlocked, permission, revision) {
        if (unlocked) device.resume(permission) else device.change("away")
    }
    LaunchedEffect(device, inbox.revision, unlocked, inbox.offline) {
        if (!unlocked || inbox.revision < 0 || inbox.offline) return@LaunchedEffect
        device.sync(inbox)
    }
    LaunchedEffect(device, unlocked, tap) {
        if (!unlocked) return@LaunchedEffect
        val event = tap ?: return@LaunchedEffect
        device.handle(event, inbox)?.let { list.requestScrollToItem(it) }
    }
}

@Composable
internal fun DeliverySettings(permission: Boolean, settings: () -> Unit) {
    val model = LocalDelivery.current ?: return
    val scope = rememberCoroutineScope()
    var menu by remember { mutableStateOf(false) }
    val options = linkedMapOf("full" to "Full details", "summary" to "Summary only", "hidden" to "Hidden")
    val request = androidx.activity.compose.rememberLauncherForActivityResult(
        androidx.activity.result.contract.ActivityResultContracts.RequestPermission()) { allowed ->
        if (allowed) scope.launch { model.register() }
        else model.issue = "Allow notifications in system settings. Updates stay in Timebox."
    }

    SettingsGroup("Notifications", "This device") {
        SettingRow("Assistant alerts", if (!model.available) "System delivery is unavailable. Updates stay in Timebox."
            else "Get a notification when Assistant finishes while you’re away.") {
            TextButton({
                if (model.subscribed) scope.launch { model.change("disable") }
                else if (permission) scope.launch { model.register() }
                else if (android.os.Build.VERSION.SDK_INT >= 33) request.launch(android.Manifest.permission.POST_NOTIFICATIONS)
                else settings()
            }, enabled = model.available) { Text(if (model.subscribed) "Turn off" else "Enable") }
        }
        if (model.available && !permission) TextButton(settings) { Text("Open notification settings") }
        model.issue?.let { Text(it, color = MaterialTheme.colorScheme.error) }
    }
    SettingsGroup("Privacy", "All devices") {
        SettingRow("Show previews", "Private commands stay in Timebox.") {
            Box {
                TextButton({ menu = true }) { Text(options.getValue(model.mode) + " ▾") }
                DropdownMenu(menu, { menu = false }) {
                    options.forEach { (key, value) ->
                        DropdownMenuItem(text = { Text(value) }, onClick = {
                            menu = false
                            scope.launch { model.change("preview") { put("preview", key) } }
                        })
                    }
                }
            }
        }
    }
    NotificationOptions()
}
