package com.timebox.android.ui.assistant

import android.app.TimePickerDialog
import androidx.compose.foundation.layout.Row
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import com.timebox.android.ui.components.SettingRow
import com.timebox.android.ui.settings.SettingsGroup
import kotlinx.coroutines.launch
import kotlinx.serialization.json.*

private fun JsonObject.obj(key: String) = get(key) as? JsonObject ?: JsonObject(emptyMap())

@Composable private fun Choice(text: String, choices: List<String>, select: (Int) -> Unit) {
    var open by remember { mutableStateOf(false) }
    androidx.compose.foundation.layout.Box {
        TextButton({ open = true }) { Text(text + " ▾") }
        DropdownMenu(open, { open = false }) {
            choices.forEachIndexed { i, label -> DropdownMenuItem(text = { Text(label) },
                onClick = { open = false; select(i) }) }
        }
    }
}

@Composable private fun ClockValue(time: String, change: (String) -> Unit) {
    val context = LocalContext.current
    TextButton({
        TimePickerDialog(context, { _, h, m ->
            change("%02d:%02d".format(java.util.Locale.ROOT, h, m))
        }, time.take(2).toInt(), time.takeLast(2).toInt(), true).show()
    }) { Text(time) }
}

@Composable internal fun NotificationOptions(reminders: Boolean = false) {
    val model = LocalDelivery.current ?: return
    val scope = rememberCoroutineScope()
    LaunchedEffect(model) { model.change("join"); model.change("settings") }
    val o = model.options ?: return
    val labels = o.obj("labels")
    val tz = o.field("timezone").orEmpty()
    fun set(name: String, value: JsonElement, key: String = "", channel: String? = null, device: Boolean = false) {
        scope.launch { model.change("option") {
            putJsonObject("option") {
                put("name",name); put("value",value); put("category",key); put("device",device)
                if (channel != null) put("channel",channel)
            }
        } }
    }
    if (reminders) {
        SettingsGroup("Reminder schedules", "All devices", "$tz · Set a Task reminder in the Task editor. Delivery is best effort while online.") {
            for (key in listOf("planning","daily_review","block")) {
                val on = o.field(key) == "true"
                SettingRow(labels.field(key).orEmpty()) {
                    Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                        if (on && key == "block") {
                            val leads = listOf(0,1,5,10,15,30)
                            val names = leads.map { if (it == 0) "At start" else "$it min before" }
                            Choice(names[leads.indexOf(o.field("lead")?.toInt())],names) { set("lead",JsonPrimitive(leads[it])) }
                        } else if (on) ClockValue(o.field(key+"_time")!!) { set(key+"_time",JsonPrimitive(it)) }
                        Switch(on, { set(key,JsonPrimitive(it)) }, Modifier.semantics { contentDescription = labels.field(key).orEmpty() })
                    }
                }
            }
        }
        SettingsGroup("Habits", "All devices", "Only on days with an outstanding occurrence.") {
            for ((key, title) in o.obj("habit_names")) {
                val time = o.obj("habits").field(key)
                SettingRow(title.jsonPrimitive.content) {
                    Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                        time?.let { ClockValue(it) { at -> set("habit",JsonPrimitive(at),key) } }
                        Switch(time!=null,{ set("habit",if (it) JsonPrimitive("09:00") else JsonNull,key) }, Modifier.semantics { contentDescription = title.jsonPrimitive.content })
                    }
                }
            }
            if (o.obj("habit_names").isEmpty()) Text("No active Habits.")
        }
        model.issue?.let { Text(it, color = MaterialTheme.colorScheme.error) }
        return
    }
    var selected by remember { mutableStateOf("") }
    var exceptions by remember { mutableStateOf(false) }
    var days by remember { mutableStateOf(false) }
    var device by remember { mutableStateOf(false) }
    SettingsGroup("Delivery", "All devices") {
        SettingRow("Banner duration", "Pauses while you interact.") {
            val values = listOf(3,5,10,0)
            val names = values.map { if (it == 0) "Until dismissed" else "$it seconds" }
            Choice(names[values.indexOf(o.field("duration")?.toInt())],names) { set("duration",JsonPrimitive(values[it])) }
        }
        SettingRow("Quiet hours", "$tz · Review one summary when quiet hours end.") {
            Switch(o.field("quiet")=="true",{ set("quiet",JsonPrimitive(it)) }, Modifier.semantics { contentDescription = "Quiet hours" })
        }
        if (o.field("quiet")=="true") {
            SettingRow("From") { ClockValue(o.field("start")!!) { set("start",JsonPrimitive(it)) } }
            SettingRow("Until") { ClockValue(o.field("end")!!) { set("end",JsonPrimitive(it)) } }
            val weekdays = listOf("Mon","Tue","Wed","Thu","Fri","Sat","Sun")
            val repeat = o.getValue("days").jsonArray.map { it.jsonPrimitive.int }
            SettingRow("Repeat", repeat.joinToString { weekdays[it] }.ifBlank { "Never" }) {
                TextButton({ days = !days }) { Text(if (days) "Done" else "Edit") }
            }
            if (days) weekdays.forEachIndexed { i,day ->
                SettingRow(day) { Checkbox(i in repeat,{ set("day",JsonPrimitive(it),i.toString()) }) }
            }
            SettingRow("Allow during quiet hours") {
                TextButton({ exceptions = !exceptions }) { Text(if (exceptions) "Done" else "Edit") }
            }
            if (exceptions) for ((key,label) in labels) SettingRow(label.jsonPrimitive.content) {
                Checkbox(JsonPrimitive(key) in o.getValue("exceptions").jsonArray,{set("exception",JsonPrimitive(it),key)})
            }
        }
    }
    SettingsGroup("Delivery by category", if (device) "This device" else "All devices",
        "Running commands and decisions stay in the centre. System alerts require permission.") {
        SettingRow("Override on this device") { Switch(device,{device=it},Modifier.semantics { contentDescription = "Override on this device" }) }
        for ((key,label) in labels) {
            SettingRow(label.jsonPrimitive.content) {
                TextButton({ selected = if (selected == key) "" else key }) { Text(if (selected == key) "Done" else "Edit") }
            }
            if (selected == key) for ((field, name) in listOf("centre" to "Centre","banner" to "In-app","system" to "System")) {
                val base = o.obj("channels").obj(key).field(field) != "false"
                val local = o.obj("overrides").obj(key).field(field)
                SettingRow(name) {
                    if (!device) Switch(base,{set("channel",JsonPrimitive(it),key,field)})
                    else {
                        val choices = listOf(if (base) "Default (on)" else "Default (off)","On","Off")
                        Choice(choices[if (local==null) 0 else if (local=="true") 1 else 2],choices) {
                            set("channel",if (it==0) JsonNull else JsonPrimitive(it==1),key,field,true)
                        }
                    }
                }
            }
        }
    }
}
