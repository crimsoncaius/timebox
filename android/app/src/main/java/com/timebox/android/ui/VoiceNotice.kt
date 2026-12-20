package com.timebox.android.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.PhoneAndroid
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import com.timebox.android.ui.theme.TimeboxTheme

@Composable
internal fun VoiceNotice(message: String, modifier: Modifier = Modifier) {
    val colors = TimeboxTheme.colors
    Row(modifier.widthIn(max = 600.dp).fillMaxWidth().padding(vertical = 8.dp)
        .background(colors.low, RoundedCornerShape(14.dp)).padding(12.dp)
        .semantics(mergeDescendants = true) { liveRegion = LiveRegionMode.Polite },
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        Icon(Icons.Outlined.PhoneAndroid, null, Modifier.size(20.dp), tint = colors.onVariant)
        Text(message, style = TimeboxTheme.type.bodySmall, color = colors.onVariant)
    }
}
