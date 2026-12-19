package com.timebox.android.ui.settings

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.timebox.android.data.TimeboxRepository
import com.timebox.android.data.apiError
import com.timebox.android.reminders.DailyReminderSettings
import com.timebox.android.reminders.DailyReminder
import com.timebox.android.reminders.PlannedBlockReminderSettings
import java.time.LocalTime
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class SettingsUiState(
    val plan: com.timebox.android.data.remote.ChatGPTPlan? = null,
    val modelBusy: Boolean = false,
    val modelError: String? = null,
    val timezone: String? = null,
    val reportingZoneInput: String = "",
    val baseUrlInput: String = "",
    val apiKeyInput: String = "",
    val connectionDirty: Boolean = false,
    val connectionBusy: Boolean = false,
    val connectionError: String? = null,
    val connectionStatus: String? = null,
    val saving: Boolean = false,
    val message: String? = null,
    val dailyReminders: DailyReminderSettings = DailyReminderSettings(),
    val plannedBlockReminders: PlannedBlockReminderSettings = PlannedBlockReminderSettings(),
)

class SettingsViewModel(private val repository: TimeboxRepository) : ViewModel() {

    private val _state = MutableStateFlow(SettingsUiState())
    val state: StateFlow<SettingsUiState> = _state.asStateFlow()

    private var connectionPrimed = false

    fun load(timezone: String?) {
        _state.update {
            it.copy(timezone = timezone ?: it.timezone)
        }
        viewModelScope.launch {
            if (!connectionPrimed) {
                val stored = repository.settings.first()
                connectionPrimed = true
                _state.update { it.copy(baseUrlInput = stored.baseUrl, apiKeyInput = stored.apiKey) }
            }
            launch {
                val plan = runCatching { repository.chatGPTPlan() }.getOrNull()
                _state.update { if (it.modelBusy) it else it.copy(plan = plan) }
            }
            val daily = repository.dailyReminders.first()
            val planned = repository.plannedBlockReminders.first()
            _state.update { it.copy(dailyReminders = daily, plannedBlockReminders = planned) }
            runCatching { repository.getActivity() }.fold(
                onSuccess = { snapshot -> _state.update { it.copy(timezone = snapshot.reportingTimezone, reportingZoneInput = snapshot.reportingTimezone) } },
                onFailure = { error -> _state.update { it.copy(message = error.apiError.message) } },
            )
        }
    }

    fun selectChatGPTModel(slug: String) {
        val current = _state.value
        if (current.modelBusy || current.connectionDirty || current.plan?.models?.none { it.slug == slug } != false) return
        _state.update { it.copy(modelBusy = true, modelError = null) }
        viewModelScope.launch {
            runCatching { repository.selectChatGPTModel(slug) }.fold(
                onSuccess = { plan -> _state.update { it.copy(plan = plan, modelBusy = false) } },
                onFailure = { _state.update { it.copy(modelBusy = false, modelError = "Could not change model. Reopen Settings and try again.") } },
            )
        }
    }

    fun changeReportingZone(value: String) = _state.update { it.copy(reportingZoneInput = value) }

    fun saveReportingZone(onSaved: () -> Unit) {
        val zone = _state.value.reportingZoneInput.trim()
        _state.update { it.copy(saving = true) }
        viewModelScope.launch {
            runCatching { repository.setReportingTimezone(zone) }.fold(
                onSuccess = { snapshot ->
                    _state.update { it.copy(saving = false, timezone = snapshot.reportingTimezone, reportingZoneInput = snapshot.reportingTimezone, message = "Reporting Time Zone saved") }
                    onSaved()
                },
                onFailure = { error ->
                    val message = if ((error as? retrofit2.HttpException)?.code() == 428)
                        "Sign out and sign in again before changing the reporting time zone." else error.apiError.message
                    _state.update { it.copy(saving = false, message = message) }
                },
            )
        }
    }

    fun consumeMessage() = _state.update { it.copy(message = null) }

    fun onBaseUrlChange(value: String) =
        _state.update { it.copy(baseUrlInput = value, connectionDirty = true, connectionError = null, connectionStatus = null) }

    fun onApiKeyChange(value: String) =
        _state.update { it.copy(apiKeyInput = value, connectionDirty = true, connectionError = null, connectionStatus = null) }

    private fun validatedConnection(): String? = runCatching {
        com.timebox.android.data.remote.ApiFactory.validatedBaseUrl(_state.value.baseUrlInput.trim())
    }.getOrElse { error ->
        _state.update { it.copy(connectionError = error.message, connectionStatus = null) }
        null
    }

    fun testConnection() {
        if (_state.value.connectionBusy) return
        val address = validatedConnection() ?: return
        val key = _state.value.apiKeyInput
        _state.update { it.copy(connectionBusy = true, connectionError = null, connectionStatus = null) }
        viewModelScope.launch {
            repository.testConnection(address, key).fold(
                onSuccess = { _state.update { it.copy(connectionBusy = false, connectionStatus = "Connected to Timebox. Server access verified.") } },
                onFailure = { error -> _state.update { it.copy(connectionBusy = false, connectionError = error.apiError.message) } },
            )
        }
    }

    fun saveConnection(onSaved: () -> Unit = {}) {
        if (_state.value.connectionBusy) return
        val address = validatedConnection() ?: return
        val current = _state.value
        _state.update { it.copy(connectionBusy = true, connectionError = null, connectionStatus = null) }
        viewModelScope.launch {
            runCatching { repository.setConnection(address, current.apiKeyInput) }.fold(
                onSuccess = {
                    _state.update { it.copy(plan = null, baseUrlInput = address, connectionDirty = false, connectionBusy = false,
                        connectionStatus = "Connection settings saved. Test connection to check server access.") }
                    onSaved()
                    load(current.timezone)
                },
                onFailure = { error -> _state.update { it.copy(connectionBusy = false, connectionError = error.apiError.message) } },
            )
        }
    }

    fun updatePlannedBlockReminders(next: PlannedBlockReminderSettings) {
        _state.update { it.copy(plannedBlockReminders = next) }
        viewModelScope.launch { repository.setPlannedBlockReminders(next) }
    }

    fun updateDailyReminder(planning: Boolean, enabled: Boolean? = null, time: LocalTime? = null) {
        val current = _state.value.dailyReminders
        val existing = if (planning) current.planning else current.review
        val nextReminder = existing.copy(enabled = enabled ?: existing.enabled, time = time ?: existing.time)
        val next = if (planning) current.copy(planning = nextReminder) else current.copy(review = nextReminder)
        _state.update { it.copy(dailyReminders = next) }
        viewModelScope.launch { repository.setDailyReminders(next) }
    }
}
