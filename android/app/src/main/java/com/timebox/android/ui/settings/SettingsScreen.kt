package com.timebox.android.ui.settings

import androidx.activity.compose.BackHandler
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.material.icons.automirrored.outlined.ArrowBack
import androidx.compose.material3.Icon
import com.timebox.android.ui.LocalAccountPlanner
import com.timebox.android.ui.components.ContextualHelp
import com.timebox.android.ui.components.LocalNavigationDockInset
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Add
import androidx.compose.material.icons.outlined.Remove
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TextFieldDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import com.timebox.android.data.AppSettings
import com.timebox.android.reminders.DailyReminder
import com.timebox.android.reminders.PlannedBlockReminderSettings
import com.timebox.android.reminders.plannedBlockLeadLabel
import com.timebox.android.ui.components.PrimaryButton
import com.timebox.android.ui.components.RoundIconButton
import com.timebox.android.ui.components.SectionCard
import com.timebox.android.ui.components.SettingRow
import com.timebox.android.ui.components.TimeboxSwitch
import com.timebox.android.ui.components.TimeboxTimePicker
import com.timebox.android.ui.day.CheckInSettingRows
import com.timebox.android.ui.focus.FocusWakeSettingRow
import com.timebox.android.ui.rememberPlannerPreferences
import com.timebox.android.canUploadVoice
import kotlinx.coroutines.launch
import com.timebox.android.ui.theme.TimeboxDimens
import com.timebox.android.ui.theme.TimeboxShapes
import com.timebox.android.ui.theme.TimeboxTheme
import java.time.LocalTime
import java.time.ZoneId

@Composable
fun SettingsScreen(
    state: SettingsUiState,
    isDark: Boolean,
    onToggleDark: () -> Unit,
    onDailyReminderChange: (Boolean, Boolean?, LocalTime?) -> Unit = { _, _, _ -> },
    onPlannedBlockRemindersChange: (PlannedBlockReminderSettings) -> Unit = {},
    exactAlarmsAllowed: Boolean = true,
    onRequestExactAlarms: () -> Unit = {},
    onBaseUrlChange: (String) -> Unit,
    onApiKeyChange: (String) -> Unit,
    onSaveConnection: () -> Unit,
    notificationsAllowed: Boolean,
    onRequestNotificationPermission: () -> Unit,
    onOpenNotificationSettings: () -> Unit,
    onOpenThemePreview: () -> Unit = {},
    onReportingZoneChange: (String) -> Unit = {},
    onSaveReportingZone: () -> Unit = {},
    onTestConnection: () -> Unit = {},
    onSignOut: (() -> Unit)? = null,
    onChatGPTModel: (String) -> Unit = {},
    onCustomize: () -> Unit = {},
    onOpenWorkoutPlugins: (() -> Unit)? = null,
) {
    var page by rememberSaveable { mutableStateOf<SettingsPage?>(null) }
    val directoryScroll = rememberScrollState()
    val detailScroll = androidx.compose.runtime.key(page) { rememberScrollState() }
    val preferences = rememberPlannerPreferences()
    val settings by preferences.settings.collectAsState(initial = AppSettings("", "", null))
    val planner = LocalAccountPlanner.current
    val sync = planner?.battlePlanSync
    val view = sync?.view?.collectAsState()?.value
    val health = sync?.health?.collectAsState()?.value
    val syncStatus = when {
        view == null -> null
        health?.message != null || view.conflicts.isNotEmpty() -> "Review"
        health?.retryingRead == true -> "Syncing…"
        view.pending > 0 -> "Pending"
        else -> "Up to date"
    }
    BackHandler(page != null) { page = null }
    val directory: @Composable (String?, Int?) -> Unit = { email, count ->
        val plan by androidx.compose.runtime.produceState(state.plan, planner, state.plan) {
            value = if (planner == null) state.plan else kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
                runCatching { planner.chatGPT.status() }.getOrNull()
            }
        }
        SettingsDirectory(onSignOut != null, email, count, plan, settings, state.timezone, state.saving, isDark, syncStatus,
            pluginsAvailable = onOpenWorkoutPlugins != null) {
            when (it) {
                SettingsPage.Shortcuts -> onCustomize()
                SettingsPage.Plugins -> onOpenWorkoutPlugins?.invoke()
                else -> page = it
            }
        }
    }
    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(if (page == null) directoryScroll else detailScroll)
            .padding(horizontal = TimeboxDimens.screenPadding)
            .padding(bottom = TimeboxDimens.bottomInset + LocalNavigationDockInset.current),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        if (page != null) TextButton(onClick = { page = null }) {
            Icon(Icons.AutoMirrored.Outlined.ArrowBack, null)
            Text("All settings")
        }
        if (onSignOut != null) AccountSettings(page, onSignOut, directory)
        else if (page == null) directory(null, null)

        if (page == SettingsPage.Sync && syncStatus != null) {
            SettingsGroup("Sync status", "This device") {
                SettingRow("Tasks", syncStatus) {}
                com.timebox.android.ui.battleplan.BattlePlanSyncNotice()
            }
        }
        if (page == SettingsPage.Zone) ReportingZoneDialog(
            current = state.timezone,
            onDismiss = { page = null },
            onSave = { zone ->
                page = null
                onReportingZoneChange(zone)
                onSaveReportingZone()
            },
        )
        if (page == SettingsPage.Plan && planner != null) PhonePlan(planner.chatGPT)
        if (page == SettingsPage.Plan && onSignOut == null) state.plan?.let { plan ->
            SettingsGroup(title = "ChatGPT plan", scope = "All devices",
                description = "Assistant and Quick Tracking use the plan connected on your computer.") {
                if (plan.model == null) {
                    Text("Connect ChatGPT in Timebox on your computer under Settings → Connection.",
                        style = TimeboxTheme.type.bodySmall)
                } else {
                    SettingRow(title = "Model", description = plan.models.find { it.slug == plan.model }?.name ?: plan.model) {
                        var expanded by remember { mutableStateOf(false) }
                        Box {
                            TextButton(enabled = !state.modelBusy && !state.connectionDirty, onClick = { expanded = true }) {
                                Text(if (state.modelBusy) "Saving…" else "Change")
                            }
                            DropdownMenu(expanded = expanded, onDismissRequest = { expanded = false }) {
                                plan.models.forEach { model ->
                                    DropdownMenuItem(text = { Text(model.name) }, onClick = {
                                        expanded = false
                                        onChatGPTModel(model.slug)
                                    })
                                }
                            }
                        }
                    }
                    state.modelError?.let { Text(it, color = TimeboxTheme.colors.error, style = TimeboxTheme.type.bodySmall) }
                }
            }
        }

        if (page == SettingsPage.Calendar) SettingsGroup(title = "Google Calendar", scope = "All devices", help = "Calendar access is separate from Google sign-in. Bring commitments into your plan without changing Google events.") {
            com.timebox.android.ui.calendar.GoogleCalendarPanel()
        }

        if (page == SettingsPage.Focus && onSignOut == null) {
            SettingsGroup(title = "Focus & check-ins", scope = "This device") {
                FocusWakeSettingRow()
                CheckInSettingRows()
            }
        }
        if (page == SettingsPage.Reminders && onSignOut != null) {
            SettingsGroup("Reminders", "This device", description =
                "Signed-in accounts can save task reminders, but this phone won’t deliver them. Changing notification permissions won’t enable delivery.") {}
        }
        if (page == SettingsPage.Reminders && onSignOut == null) {
            SettingsGroup(
                title = "Reminders",
                scope = "This device",
                help = "Delivery may be delayed by battery restrictions.",
                description = if (notificationsAllowed) {
                    null
                } else {
                    "Task reminders still save to the server and Daily Reminder preferences stay saved on this device, " +
                        "but this device cannot display any reminders until notifications are enabled."
                },
            ) {
                SettingRow(
                    title = "Notifications",
                    description = if (notificationsAllowed) "Allowed on this device" else "Off on this device",
                ) {
                    if (notificationsAllowed) {
                        TextButton(onClick = onOpenNotificationSettings) { Text("Manage") }
                    } else {
                        TextButton(onClick = onRequestNotificationPermission) { Text("Enable") }
                    }
                }
                if (!notificationsAllowed) {
                    TextButton(onClick = onOpenNotificationSettings, modifier = Modifier.fillMaxWidth()) {
                        Text("Open notification settings")
                    }
                }
                DailyReminderRow("Day planning reminder", state.dailyReminders.planning, true, onDailyReminderChange)
                DailyReminderRow("Day review reminder", state.dailyReminders.review, false, onDailyReminderChange)
                PlannedBlockReminderRows(
                    settings = state.plannedBlockReminders,
                    exactAlarmsAllowed = exactAlarmsAllowed,
                    onChange = onPlannedBlockRemindersChange,
                    onRequestExactAlarms = onRequestExactAlarms,
                )
            }
        }

        if (page == SettingsPage.Voice) SettingsGroup(title = "Quick Tracking & voice", scope = if (onSignOut == null) "This device" else "This session") {
            val context = LocalContext.current
            SettingRow(title = "Voice entry points") {
                ContextualHelp("Voice entry points", "Use the Quick Settings tile or default digital assistant to start Quick Tracking.")
                TextButton(onClick = {
                    context.startActivity(android.content.Intent(context, com.timebox.android.quicktracking.QuickTrackingActivity::class.java).putExtra("setup", true).putExtra("source", "app"))
                }) { Text("Set up") }
            }
            if (android.os.Build.VERSION.SDK_INT >= 33) {
                val available = settings.canUploadVoice()
                val scope = rememberCoroutineScope()
                SettingRow(title = "Cloud transcription", description = if (available)
                    "Send up to 30 seconds of English audio through Timebox to Microsoft MAI-Transcribe via OpenRouter. Changing this setting resets personal hints."
                else "Cloud transcription requires a secure connection to Timebox. Android handles voice input when available.") {
                    if (available) TimeboxSwitch(checked = settings.cloudTranscription, label = "Cloud transcription",
                        onCheckedChange = { value -> scope.launch { preferences.setCloudTranscription(value) } })
                }
                val recipients = if (available && settings.cloudTranscription) "Android and Microsoft MAI-Transcribe 2.5 via OpenRouter" else "Android’s speech service"
                SettingRow(title = "Personal voice hints", description = "Share task types, activity names and task and habit titles with $recipients. They may be processed online.") {
                    TimeboxSwitch(checked = settings.personalSpeechHints, label = "Personal voice hints",
                        onCheckedChange = { value -> scope.launch { preferences.setPersonalSpeechHints(value) } })
                }
            }
        }

        if (page == SettingsPage.Assistant) SettingsGroup(
            "Assistant confirmations", if (onSignOut == null) "This device" else "This session",
            description = if (onSignOut == null) null else "These choices reset when you sign out or restart the app.",
        ) {
            val scope = rememberCoroutineScope()
            SettingRow("Always ask first", "Confirm every change, including Quick Tracking.") {
                TimeboxSwitch(settings.alwaysConfirmChanges, { scope.launch { preferences.setAlwaysConfirmChanges(it) } }, "Always ask first")
            }
            val enabled = !settings.alwaysConfirmChanges
            Column(Modifier.alpha(if (enabled) 1f else .5f), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                SettingRow("Day & Quick Tracking", "Allow plan, task and activity edits in Day and live tracking changes with Undo.") {
                    TimeboxSwitch(settings.ambientReviewLater, { scope.launch { preferences.setAmbientReviewLater(it) } },
                        "Day & Quick Tracking", enabled = enabled)
                }
                SettingRow("Assistant chat", "Allow live tracking changes with Undo.") {
                    TimeboxSwitch(settings.internalReviewLater, { scope.launch { preferences.setInternalReviewLater(it) } },
                        "Assistant chat", enabled = enabled)
                }
            }
        }

        if (page == SettingsPage.Appearance) SettingsGroup(title = "Appearance", scope = "This device") {
            SettingRow(title = "Dark theme") {
                TimeboxSwitch(checked = isDark, onCheckedChange = { onToggleDark() }, label = "Dark theme")
            }
        }

        if (page == SettingsPage.Advanced && onSignOut == null) {
            SettingsGroup(
                title = "Advanced",
                scope = "This device",
                help = "Set the Timebox server address for this device. An API key is required only when your server uses authenticated access.",
            ) {
                Column(
                    modifier = Modifier.padding(horizontal = 8.dp).padding(bottom = 4.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    ConnectionField(
                        value = state.baseUrlInput,
                        onValueChange = onBaseUrlChange,
                        placeholder = "http://10.0.2.2:8001",
                        label = "Server address",
                        enabled = !state.connectionBusy,
                    )
                    ConnectionField(
                        value = state.apiKeyInput,
                        onValueChange = onApiKeyChange,
                        placeholder = "Optional",
                        label = "API key",
                        password = true,
                        enabled = !state.connectionBusy,
                    )
                    state.connectionError?.let { Text(it, color = TimeboxTheme.colors.error, style = TimeboxTheme.type.bodySmall) }
                    state.connectionStatus?.let { Text(it, color = TimeboxTheme.colors.onVariant, style = TimeboxTheme.type.bodySmall) }
                    TextButton(onClick = onTestConnection, enabled = !state.connectionBusy) {
                        Text(if (state.connectionBusy) "Checking connection…" else "Test connection")
                    }
                    PrimaryButton(
                        text = "Save connection",
                        onClick = onSaveConnection,
                        enabled = state.connectionDirty && !state.connectionBusy,
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
                SettingRow(title = "Theme preview") {
                    TextButton(onClick = onOpenThemePreview) { Text("Open") }
                }
            }
        }
    }
}

/** A titled card of related settings, labelled with where its values live. */
@Composable
internal fun SettingsGroup(
    title: String,
    scope: String,
    description: String? = null,
    help: String? = null,
    content: @Composable ColumnScope.() -> Unit,
) {
    val colors = TimeboxTheme.colors
    SectionCard {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(start = 16.dp, end = 16.dp, top = 16.dp, bottom = 10.dp),
            horizontalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Column(Modifier.weight(1f)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(title, style = TimeboxTheme.type.sectionTitle, color = colors.on,
                        modifier = Modifier.weight(1f).semantics { heading() })
                    help?.let { ContextualHelp(title, it) }
                }
                if (description != null) {
                    Spacer(Modifier.height(4.dp))
                    Text(description, style = TimeboxTheme.type.bodySmall, color = colors.onVariant)
                }
            }
            Text(
                text = scope.uppercase(),
                style = TimeboxTheme.type.laneLabel.copy(fontSize = 9.5.sp),
                color = colors.onVariant,
                maxLines = 1,
                modifier = Modifier
                    .border(1.dp, colors.hairline, CircleShape)
                    .padding(horizontal = 8.dp, vertical = 4.dp),
            )
        }
        Column(
            modifier = Modifier.padding(start = 8.dp, end = 8.dp, bottom = 8.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
            content = content,
        )
    }
}

private val ReportingZones: List<String> by lazy {
    val regions = listOf("Africa/", "America/", "Antarctica/", "Arctic/", "Asia/", "Atlantic/", "Australia/", "Europe/", "Indian/", "Pacific/")
    listOf("UTC") + ZoneId.getAvailableZoneIds().filter { id -> regions.any { id.startsWith(it) } }.sorted()
}

@Composable
private fun ReportingZoneDialog(current: String?, onDismiss: () -> Unit, onSave: (String) -> Unit) {
    val colors = TimeboxTheme.colors
    var query by remember { mutableStateOf("") }
    var selected by remember { mutableStateOf(current) }
    val matches = remember(query) {
        val needle = query.trim().replace(' ', '_')
        if (needle.isEmpty()) ReportingZones else ReportingZones.filter { it.contains(needle, ignoreCase = true) }
    }
    Dialog(onDismissRequest = onDismiss) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .heightIn(max = 560.dp)
                .clip(TimeboxShapes.group)
                .background(colors.card)
                .padding(20.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Text("Reporting Time Zone", style = TimeboxTheme.type.sectionTitle, color = colors.on)
            Text(
                "Changing this zone regroups past activity by day on all devices. Recorded times and elapsed durations stay the same.",
                style = TimeboxTheme.type.bodySmall,
                color = colors.onVariant,
            )
            ConnectionField(value = query, onValueChange = { query = it }, placeholder = "Singapore", label = "Search time zones")
            LazyColumn(modifier = Modifier.weight(1f, fill = false)) {
                if (matches.isEmpty()) {
                    item {
                        Text(
                            "No matching time zones",
                            style = TimeboxTheme.type.bodySmall,
                            color = colors.onVariant,
                            modifier = Modifier.padding(12.dp),
                        )
                    }
                }
                items(matches, key = { it }) { zone ->
                    val isSelected = zone == selected
                    Text(
                        text = zone.replace('_', ' '),
                        style = TimeboxTheme.type.body,
                        color = if (isSelected) colors.onSelected else colors.on,
                        modifier = Modifier
                            .fillMaxWidth()
                            .clip(TimeboxShapes.field)
                            .background(if (isSelected) colors.selected else Color.Transparent)
                            .selectable(selected = isSelected, role = Role.RadioButton, onClick = { selected = zone })
                            .padding(horizontal = 12.dp, vertical = 12.dp),
                    )
                }
            }
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                TextButton(onClick = onDismiss) { Text("Cancel") }
                TextButton(
                    enabled = selected != null && selected != current,
                    onClick = { selected?.let(onSave) },
                ) { Text("Save time zone") }
            }
        }
    }
}

@Composable
private fun PlannedBlockReminderRows(
    settings: PlannedBlockReminderSettings,
    exactAlarmsAllowed: Boolean,
    onChange: (PlannedBlockReminderSettings) -> Unit,
    onRequestExactAlarms: () -> Unit,
) {
    var choosingLead by remember { mutableStateOf(false) }
    SettingRow(
        title = "Remind me before Planned Blocks",
        description = if (settings.enabled) plannedBlockLeadLabel(settings.leadMinutes) else "Off",
    ) {
        TimeboxSwitch(checked = settings.enabled, onCheckedChange = { onChange(settings.copy(enabled = it)) }, label = "Remind me before Planned Blocks")
    }
    Box(Modifier.alpha(if (settings.enabled) 1f else 0.5f)) { SettingRow(title = "When", description = "Applies to every Planned Block") {
        Box {
            TextButton(enabled = settings.enabled, onClick = { choosingLead = true }) {
                Text(plannedBlockLeadLabel(settings.leadMinutes))
            }
            DropdownMenu(expanded = choosingLead, onDismissRequest = { choosingLead = false }) {
                PlannedBlockReminderSettings.LeadOptions.forEach { minutes ->
                    DropdownMenuItem(
                        text = { Text(plannedBlockLeadLabel(minutes)) },
                        onClick = {
                            choosingLead = false
                            onChange(settings.copy(leadMinutes = minutes))
                        },
                    )
                }
            }
        }
    } }
    if (settings.enabled && !exactAlarmsAllowed) {
        SettingRow(title = "Reminders may arrive a few minutes late", description = "Exact alarms are not allowed for Timebox") {
            TextButton(onClick = onRequestExactAlarms) { Text("Allow exact alarms") }
        }
    }
}

@Composable
private fun DailyReminderRow(
    title: String,
    reminder: DailyReminder,
    planning: Boolean,
    onChange: (Boolean, Boolean?, LocalTime?) -> Unit,
) {
    var picking by remember { mutableStateOf(false) }
    SettingRow(title = title, description = "${if (reminder.enabled) "Daily at" else "Off — saved time"} ${reminder.time}") {
        Row(verticalAlignment = Alignment.CenterVertically) {
            TextButton(enabled = reminder.enabled, onClick = { picking = true }) { Text(reminder.time.toString()) }
            TimeboxSwitch(checked = reminder.enabled, onCheckedChange = { onChange(planning, it, null) }, label = title)
        }
    }
    if (picking) TimeboxTimePicker(
        kicker = title,
        initial = reminder.time,
        meta = { "every day" },
        onConfirm = { time -> picking = false; onChange(planning, null, time) },
        onDismiss = { picking = false },
    )
}


@Composable
private fun ConnectionField(
    value: String,
    onValueChange: (String) -> Unit,
    placeholder: String,
    label: String,
    password: Boolean = false,
    enabled: Boolean = true,
) {
    val colors = TimeboxTheme.colors
    var revealed by remember { mutableStateOf(false) }
    OutlinedTextField(
        value = value,
        onValueChange = onValueChange,
        singleLine = true,
        enabled = enabled,
        visualTransformation = if (password && !revealed) PasswordVisualTransformation() else VisualTransformation.None,
        trailingIcon = if (password) ({ TextButton(onClick = { revealed = !revealed }) { Text(if (revealed) "Hide" else "Show") } }) else null,
        label = {
            Text(label, style = TimeboxTheme.type.bodySmall, color = colors.onVariant)
        },
        placeholder = {
            Text(placeholder, style = TimeboxTheme.type.body, color = colors.outlineVariant)
        },
        textStyle = TimeboxTheme.type.body.copy(color = colors.on),
        shape = TimeboxShapes.field,
        keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done, keyboardType = if (password) KeyboardType.Password else KeyboardType.Text,
            autoCorrectEnabled = if (password) false else null),
        colors = TextFieldDefaults.colors(
            focusedContainerColor = colors.field,
            unfocusedContainerColor = colors.field,
            focusedIndicatorColor = colors.outline,
            unfocusedIndicatorColor = colors.hairline,
            cursorColor = colors.on,
        ),
        modifier = Modifier.fillMaxWidth(),
    )
}
