package com.timebox.android.ui.chronicle

import android.content.Context
import android.content.Intent
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.selection.toggleable
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.Search
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.timebox.android.ui.components.EditorFooter
import com.timebox.android.ui.components.ErrorState
import com.timebox.android.ui.components.LoadingState
import com.timebox.android.ui.components.SheetHelp
import com.timebox.android.ui.components.sheetFieldColors
import com.timebox.android.ui.theme.TimeboxShapes
import com.timebox.android.ui.theme.TimeboxTheme
import java.io.IOException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

internal data class AppChoice(val packageName: String, val label: String, val showPackage: Boolean = false)

@Suppress("DEPRECATION")
private fun Context.appChoices(saved: Set<String>, report: UsageReport?): List<AppChoice> {
    val pm = packageManager
    val builtIn = usageExclusions()
    val launcher = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
    val labels = mutableMapOf<String, String>()
    for (activity in pm.queryIntentActivities(launcher, 0)) {
        val info = activity.activityInfo.applicationInfo
        if (info.packageName !in builtIn) {
            labels.getOrPut(info.packageName) { info.loadLabel(pm).toString() }
        }
    }
    // Include apps without launcher icons and allow removal even after uninstall.
    val recent = report?.week?.values.orEmpty().flatMap { it.apps.keys }
    for (name in saved + (recent - builtIn)) {
        labels.getOrPut(name) { report?.identities?.get(name)?.label ?: appIdentity(name).label }
    }
    val counts = labels.values.groupingBy { it }.eachCount()
    return labels.map { (name, label) -> AppChoice(name, label, counts.getValue(label) > 1) }
        .sortedWith(compareBy<AppChoice> { it.packageName !in saved }.thenBy { it.label.lowercase() }.thenBy { it.packageName })
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun ExcludedAppsSheet(
    saved: Set<String>, report: UsageReport?, onCancel: () -> Unit, onSaved: (Set<String>) -> Unit,
) {
    val app = LocalContext.current.applicationContext
    val scope = rememberCoroutineScope()
    val colors = TimeboxTheme.colors
    var choices by remember { mutableStateOf<List<AppChoice>?>(null) }
    var loadFailed by remember { mutableStateOf(false) }
    var saveFailed by remember { mutableStateOf(false) }
    var busy by remember { mutableStateOf(false) }
    var attempt by remember { mutableIntStateOf(0) }
    LaunchedEffect(app, attempt) {
        loadFailed = false
        try {
            choices = withContext(Dispatchers.IO) { app.appChoices(saved, report) }
        } catch (_: SecurityException) {
            loadFailed = true
        }
    }
    val sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true,
        confirmValueChange = { !busy || it != SheetValue.Hidden })
    ModalBottomSheet(onDismissRequest = { if (!busy) onCancel() }, sheetState = sheetState,
        shape = TimeboxShapes.sheet, scrimColor = colors.scrim,
        containerColor = colors.sheet.copy(alpha = 1f), contentColor = colors.on) {
        val apps = choices
        when {
            loadFailed -> ErrorState("Couldn’t load apps.", { attempt++ })
            apps == null -> LoadingState(Modifier.fillMaxHeight(.6f))
            else -> ExcludedAppsPicker(apps, saved, busy, saveFailed, onCancel) { selection ->
                busy = true
                saveFailed = false
                scope.launch {
                    try {
                        withContext(Dispatchers.IO) { DeviceHistory.setExcludedApps(app, selection) }
                        onSaved(selection)
                    } catch (_: IOException) {
                        saveFailed = true
                    } finally {
                        busy = false
                    }
                }
            }
        }
    }
}

@Composable
internal fun ExcludedAppsPicker(
    choices: List<AppChoice>, saved: Set<String>, busy: Boolean, saveFailed: Boolean,
    onCancel: () -> Unit, onSave: (Set<String>) -> Unit,
) {
    val colors = TimeboxTheme.colors
    val type = TimeboxTheme.type
    var draft by remember(saved) { mutableStateOf(saved) }
    var query by remember { mutableStateOf("") }
    val filtered = remember(query, choices) {
        val term = query.trim()
        choices.filter { it.label.contains(term, ignoreCase = true) || it.packageName.contains(term, ignoreCase = true) }
    }
    val inset = Modifier.padding(horizontal = 20.dp)
    Column(Modifier.fillMaxHeight(.92f).imePadding()) {
        Row(inset.fillMaxWidth().heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically) {
            Text("Excluded apps", Modifier.weight(1f), style = type.screenTitle)
            if (draft.isNotEmpty()) TextButton(onClick = { draft = emptySet() }, enabled = !busy) {
                Text("Clear all", color = colors.accent)
            }
        }
        OutlinedTextField(query, { query = it }, inset.fillMaxWidth().padding(vertical = 8.dp),
            enabled = !busy, singleLine = true, textStyle = type.body, shape = TimeboxShapes.field,
            colors = sheetFieldColors(), placeholder = { Text("Search apps", style = type.body) },
            leadingIcon = { Icon(Icons.Outlined.Search, null) },
            trailingIcon = if (query.isEmpty()) null else ({
                IconButton(onClick = { query = "" }) { Icon(Icons.Outlined.Close, "Clear search") }
            }))
        LazyColumn(Modifier.weight(1f).fillMaxWidth(), contentPadding = PaddingValues(horizontal = 20.dp)) {
            if (query.isBlank()) item {
                SheetHelp("Timebox, Settings and system navigation are already excluded. Timebox keeps past sessions and stops saving new ones for the apps you select.",
                    Modifier.padding(bottom = 8.dp), colors.onVariant)
            }
            if (filtered.isEmpty()) item {
                Text(if (choices.isEmpty()) "No apps available." else "No matching apps.",
                    Modifier.padding(vertical = 16.dp), style = type.body, color = colors.onVariant)
            }
            items(filtered, key = { it.packageName }) { choice ->
                val name = choice.packageName
                val checked = name in draft
                val app = LocalContext.current.applicationContext
                val identity by produceState(AppIdentity(choice.label, null), name) {
                    value = withContext(Dispatchers.IO) { app.appIdentity(name) }
                }
                Row(Modifier.fillMaxWidth().toggleable(checked, enabled = !busy, role = Role.Checkbox) {
                    draft = if (it) draft + name else draft - name
                }.heightIn(min = 56.dp).padding(vertical = 6.dp),
                    horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
                    AppMark(identity)
                    Column(Modifier.weight(1f)) {
                        Text(choice.label, style = type.label, maxLines = 2, overflow = TextOverflow.Ellipsis)
                        if (choice.showPackage) SheetHelp(name)
                    }
                    Checkbox(checked, onCheckedChange = null, enabled = !busy,
                        colors = CheckboxDefaults.colors(checkedColor = colors.accent))
                }
            }
        }
        if (saveFailed) SheetHelp("Couldn’t save excluded apps. Try again.", inset, colors.error)
        EditorFooter(onCancel, busy, action = if (busy) "Saving…" else "Save", enabled = draft != saved) { onSave(draft) }
    }
}
