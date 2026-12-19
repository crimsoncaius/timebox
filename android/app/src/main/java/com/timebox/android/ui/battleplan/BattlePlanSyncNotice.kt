package com.timebox.android.ui.battleplan

import com.timebox.android.ui.components.ConnectionProgress
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.timebox.android.ui.LocalAccountPlanner
import com.timebox.android.ui.theme.TimeboxTheme
import kotlinx.coroutines.launch

@Composable
internal fun BattlePlanSyncNotice() {
    val sync = LocalAccountPlanner.current?.battlePlanSync ?: return
    val view by sync.view.collectAsState()
    val health by sync.health.collectAsState()
    val scope = rememberCoroutineScope()
    var reviewing by remember { mutableStateOf(false) }
    val conflict = view.conflicts.firstOrNull()
    if (health.retryingRead && conflict == null && !health.storageError) ConnectionProgress()
    val message = if (conflict != null) "A planner change could not be applied." else health.message ?: return
    Row(
        Modifier.fillMaxWidth().padding(horizontal = 16.dp),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(message, Modifier.weight(1f), style = TimeboxTheme.type.bodySmall)
        if (conflict != null) TextButton(onClick = { reviewing = true }) { Text("Review") }
        else TextButton(onClick = sync::retry) { Text("Retry") }
    }
    if (reviewing && conflict != null) {
        AlertDialog(
            onDismissRequest = { reviewing = false },
            title = { Text("Planner change could not be applied") },
            text = { SelectionContainer { Text(conflict.title) } },
            confirmButton = {
                TextButton(onClick = {
                    scope.launch {
                        if (sync.discardConflict(conflict.operationId).isSuccess) reviewing = false
                    }
                }) { Text("Discard changes") }
            },
            dismissButton = { TextButton(onClick = { reviewing = false }) { Text("Close") } },
        )
    }
}
