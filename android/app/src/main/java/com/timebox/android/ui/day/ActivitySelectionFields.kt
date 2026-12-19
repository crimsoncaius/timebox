package com.timebox.android.ui.day

import androidx.compose.material3.MaterialTheme
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import com.timebox.android.data.TaskType
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material3.HorizontalDivider
import androidx.compose.ui.Alignment
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import com.timebox.android.ui.components.SheetLabel
import com.timebox.android.ui.theme.TimeboxTheme

/** The choice shared by starting and switching: an optional Block Name and a required Task Type. */
@Composable
internal fun ActivitySelectionFields(
    taskTypes: List<TaskType>,
    selectedType: TaskType?,
    onTypeChange: (TaskType) -> Unit,
    name: String,
    onNameChange: (String) -> Unit,
    busy: Boolean,
    onCreateType: (String) -> Unit,
    typeError: String? = null,
    onTypeQueryChange: () -> Unit = {},
) {
    val type = TimeboxTheme.type
    var typeQuery by remember { mutableStateOf(selectedType?.name.orEmpty()) }
    val colors = TimeboxTheme.colors
    Column {
        BasicTextField(
            value = name, onValueChange = { if (it.length <= 500) onNameChange(it) },
            enabled = !busy, singleLine = true,
            modifier = Modifier.fillMaxWidth().testTag("activity-name-input").semantics { contentDescription = "Name" },
            textStyle = type.body.copy(color = colors.on, textAlign = TextAlign.End),
            cursorBrush = SolidColor(colors.accent),
        ) { input ->
            Row(Modifier.fillMaxWidth().heightIn(min = 50.dp), verticalAlignment = Alignment.CenterVertically) {
                SheetLabel("Name", Modifier.weight(1f), optional = true)
                Box(Modifier.weight(1.8f), contentAlignment = Alignment.CenterEnd) {
                    if (name.isEmpty()) Text("Add a name", style = type.body, color = colors.onVariant)
                    input()
                }
            }
        }
        HorizontalDivider(color = colors.hairline)
        TaskTypePicker(
            propertyLabel = "Task type",
            pendingPath = selectedType?.takeIf { it.id == 0 }?.name,
            automatic = true, recommendationName = name, recommendationEnabled = !busy,
            taskTypes = taskTypes,
            query = typeQuery,
            onQueryChange = { typeQuery = it; onTypeQueryChange() },
            selectedTypeId = selectedType?.id,
            onChoose = { chosen ->
                onTypeChange(chosen)
                typeQuery = chosen.name
            },
            onCreate = onCreateType,
        )
    }
    typeError?.let {
        Text(it, color = MaterialTheme.colorScheme.error, style = type.bodySmall,
            modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite })
    }
}
