package com.timebox.android.ui.day

import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Sync
import androidx.compose.material3.Icon
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalAccessibilityManager
import androidx.compose.ui.unit.dp
import com.timebox.android.data.ActivityRepository
import com.timebox.android.ui.components.TransientFeedback
import com.timebox.android.ui.theme.TimeboxTheme
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

@Composable
internal fun ActivitySyncNotice(repository: ActivityRepository, id: String, modifier: Modifier = Modifier) {
    val scope = rememberCoroutineScope()
    val timeout = LocalAccessibilityManager.current?.calculateRecommendedTimeoutMillis(
        6000L, containsIcons = true, containsText = true, containsControls = true
    ) ?: 6000L
    LaunchedEffect(repository, id, timeout) {
        delay(timeout)
        repository.dismissSyncNotice(id)
    }
    TransientFeedback(
        message = "Time updated on another device",
        modifier = modifier,
        leadingIcon = {
            Icon(Icons.Default.Sync, null, Modifier.padding(end = 6.dp).size(20.dp), tint = TimeboxTheme.colors.actual)
        },
        onDismiss = { scope.launch { repository.dismissSyncNotice(id) } },
    )
}
