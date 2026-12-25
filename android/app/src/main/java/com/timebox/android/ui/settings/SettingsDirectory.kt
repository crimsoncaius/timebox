package com.timebox.android.ui.settings

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.KeyboardArrowRight
import androidx.compose.material.icons.outlined.*
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.timebox.android.canUploadVoice
import com.timebox.android.data.AppSettings
import com.timebox.android.data.remote.ChatGPTPlan
import com.timebox.android.ui.theme.TimeboxShapes
import com.timebox.android.ui.theme.TimeboxTheme

internal enum class SettingsPage(val title: String, val icon: ImageVector) {
    Account("Account", Icons.Outlined.Person),
    Appearance("Appearance", Icons.Outlined.Contrast),
    Shortcuts("Shortcuts", Icons.Outlined.GridView),
    Plugins("Plugins", Icons.Outlined.Extension),
    Zone("Reporting time zone", Icons.Outlined.Schedule),
    Reminders("Reminders", Icons.Outlined.Notifications),
    Focus("Focus & check-ins", Icons.Outlined.CenterFocusStrong),
    Assistant("Assistant confirmations", Icons.Outlined.AutoAwesome),
    Voice("Quick Tracking & voice", Icons.Outlined.MicNone),
    Plan("ChatGPT plan", Icons.Outlined.CreditCard),
    Calendar("Google Calendar", Icons.Outlined.CalendarToday),
    Assistants("Connected assistants", Icons.Outlined.Link),
    Sync("Sync status", Icons.Outlined.Sync),
    Advanced("Advanced", Icons.Outlined.Tune),
}

@Composable
internal fun SettingsDirectory(
    signedIn: Boolean,
    email: String?,
    assistantCount: Int?,
    plan: ChatGPTPlan?,
    settings: AppSettings,
    zone: String?,
    savingZone: Boolean,
    dark: Boolean,
    syncStatus: String?,
    pluginsAvailable: Boolean = false,
    open: (SettingsPage) -> Unit,
) {
    if (signedIn) DirectoryGroup {
        Entry(SettingsPage.Account, email ?: "Timebox account", open)
    }
    DirectoryGroup("Planner") {
        Entry(SettingsPage.Appearance, if (dark) "Dark" else "Light", open)
        Entry(SettingsPage.Shortcuts, "3 pinned", open)
        if (pluginsAvailable) Entry(SettingsPage.Plugins, "Workouts", open)
        Entry(SettingsPage.Zone, if (savingZone) "Saving…" else zone.orEmpty(), open, enabled = !savingZone)
        Entry(SettingsPage.Reminders, if (signedIn) "Unavailable" else "", open)
        if (!signedIn) Entry(SettingsPage.Focus, "", open)
    }
    DirectoryGroup("Assistant & voice") {
        Entry(SettingsPage.Assistant, when {
            settings.alwaysConfirmChanges -> "Always ask"
            settings.ambientReviewLater || settings.internalReviewLater -> "Custom"
            else -> "Ask first"
        }, open)
        Entry(SettingsPage.Voice, if (settings.cloudTranscription && settings.canUploadVoice() &&
            android.os.Build.VERSION.SDK_INT >= 33) "Cloud" else "Device", open)
        if (signedIn || plan != null) Entry(SettingsPage.Plan, plan?.let { current ->
            current.models.find { it.slug == current.model }?.name ?: current.model ?: "Timebox AI"
        }.orEmpty(), open)
    }
    DirectoryGroup("Connections") {
        Entry(SettingsPage.Calendar, "", open)
        if (signedIn) Entry(SettingsPage.Assistants, assistantCount?.toString().orEmpty(), open)
        if (syncStatus != null) Entry(SettingsPage.Sync, syncStatus, open)
        if (!signedIn) Entry(SettingsPage.Advanced, "", open)
    }
}

@Composable
private fun DirectoryGroup(title: String? = null, content: @Composable ColumnScope.() -> Unit) {
    val colors = TimeboxTheme.colors
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        if (title != null) Text(title.uppercase(), Modifier.padding(start = 5.dp).semantics { heading() },
            style = TimeboxTheme.type.laneLabel.copy(fontSize = 11.sp, letterSpacing = 1.2.sp), color = colors.onVariant)
        Column(Modifier.fillMaxWidth().clip(TimeboxShapes.group).background(colors.raised), content = content)
    }
}

@Composable
private fun Entry(page: SettingsPage, value: String, open: (SettingsPage) -> Unit, enabled: Boolean = true) {
    val colors = TimeboxTheme.colors
    val account = page == SettingsPage.Account
    if (page !in listOf(SettingsPage.Account, SettingsPage.Appearance, SettingsPage.Assistant, SettingsPage.Calendar)) {
        HorizontalDivider(Modifier.padding(horizontal = 14.dp), color = colors.hairline)
    }
    Row(Modifier.fillMaxWidth().clickable(enabled = enabled) { open(page) }.heightIn(min = 51.dp)
        .padding(horizontal = 14.dp, vertical = if (account) 14.dp else 9.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        Icon(page.icon, null, if (account) Modifier.size(44.dp).background(colors.accent.copy(alpha = .12f), CircleShape)
            .padding(11.dp) else Modifier.size(20.dp), tint = if (account) colors.accent else colors.on)
        Column(Modifier.weight(1f)) {
            Text(page.title, style = if (account) TimeboxTheme.type.sectionTitle else TimeboxTheme.type.body, color = colors.on)
            if (account) Text(value, style = TimeboxTheme.type.bodySmall, color = colors.onVariant)
        }
        if (!account && value.isNotEmpty()) Text(value, Modifier.widthIn(max = 132.dp),
            style = TimeboxTheme.type.bodySmall, color = colors.onVariant)
        Icon(Icons.AutoMirrored.Outlined.KeyboardArrowRight, null, Modifier.size(16.dp), tint = colors.onVariant)
    }
}
