package com.timebox.android.ui.components

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.ChevronRight
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import com.timebox.android.ui.theme.TimeboxTheme

@Composable
internal fun SheetProperty(
    label: String,
    value: String,
    detail: String? = null,
    enabled: Boolean = true,
    onClear: (() -> Unit)? = null,
    onClick: () -> Unit,
) {
    val colors = TimeboxTheme.colors
    val type = TimeboxTheme.type
    Row(
        Modifier.fillMaxWidth().clickable(enabled = enabled, onClickLabel = "Change $label", onClick = onClick)
            .heightIn(min = 50.dp).padding(vertical = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        Text(label, Modifier.weight(1f), style = type.label, color = colors.onVariant)
        Column(Modifier.weight(1.8f), horizontalAlignment = Alignment.End) {
            Text(value, style = type.body, color = colors.on, textAlign = TextAlign.End)
            if (detail != null) Text(detail, style = type.bodySmall, color = colors.onVariant, textAlign = TextAlign.End)
        }
        if (onClear != null) TextButton(onClick = onClear) { Text("Clear") }
        Icon(Icons.Outlined.ChevronRight, null, Modifier.size(18.dp), tint = colors.onVariant)
    }
    HorizontalDivider(color = colors.hairline)
}
