package com.timebox.android.data

import android.content.Context
import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.booleanPreferencesKey
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.intPreferencesKey
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import com.timebox.android.BuildConfig
import com.timebox.android.reminders.DailyReminder
import com.timebox.android.reminders.DailyReminderSettings
import com.timebox.android.reminders.PlannedBlockReminderSettings
import java.time.LocalTime
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.first

private val Context.dataStore: DataStore<Preferences> by preferencesDataStore(name = "timebox")

/** Connection details and theme override; feature preferences are stored separately below. */
data class AppSettings(
    val baseUrl: String,
    val apiKey: String,
    /** null follows the system setting. */
    val darkTheme: Boolean?,
    val accountPartition: String? = null,
    val cloudTranscription: Boolean = true,
    val personalSpeechHints: Boolean = false,
    val ambientReviewLater: Boolean = true,
    val alwaysConfirmChanges: Boolean = false,
    val internalReviewLater: Boolean = false,
    val internalConfirmExplicit: Boolean = false,
) {
    val isConfigured: Boolean get() = baseUrl.isNotBlank()
    val allowAmbientTracking: Boolean get() = ambientReviewLater && !alwaysConfirmChanges
    val allowInternalTracking: Boolean get() = internalReviewLater && !alwaysConfirmChanges
}

/** Device-local Battle Plan navigation state. Server data is never stored here. */
data class BattlePlanPreferences(
    val scope: String = "all",
    val status: TaskStatus = TaskStatus.Open,
    val sort: BattlePlanSort = BattlePlanSort.Manual,
    val hideCompleted: Boolean = false,
    val urgency: Set<String> = emptySet(),
    val importance: Set<String> = emptySet(),
    val taskTypes: Set<String> = emptySet(),
    val showDetails: Boolean = true,
)

/** Device-local Work Mode lifecycle. Actual Blocks remain authoritative server data. */
data class WorkModeSnapshot(
    val entryAt: String,
    val lastConfirmedAt: String,
    val lastObservedAt: String,
    val confirmingPlannedBlockId: Int? = null,
    val confirmationStartedAt: String? = null,
    val activeActualId: Int? = null,
    val activePlannedBlockId: Int? = null,
    val activePlannedEndAt: String? = null,
)

enum class BattlePlanSort(val wire: String) {
    Manual("manual"), Deadline("deadline"), Urgency("urgency"), Importance("importance");

    companion object {
        fun fromWire(value: String?): BattlePlanSort = entries.firstOrNull { it.wire == value } ?: Manual
    }
}

data class DayViewPreferences(
    val calendar: Boolean = true,
    val tracking: Boolean = true,
    val untrackedGaps: Boolean = true,
    val appActivity: Boolean = false,
)
enum class DayViewSection { Calendar, Tracking, UntrackedGaps, AppActivity }

class AppPreferences internal constructor(
    private val deviceStore: DataStore<Preferences>,
    private val store: DataStore<Preferences> = deviceStore,
    internal val accountPartition: String? = null,
) {
    constructor(context: Context, store: DataStore<Preferences> = context.dataStore, accountPartition: String? = null) :
        this(context.dataStore, store, accountPartition)

    private val ambientTextKey = booleanPreferencesKey("ambient_text_mode_${accountPartition ?: "local"}")
    val ambientTextMode = deviceStore.data.map { it[ambientTextKey] ?: false }

    suspend fun setAmbientTextMode(enabled: Boolean) {
        deviceStore.edit { prefs ->
            if (enabled) prefs[ambientTextKey] = true else prefs.remove(ambientTextKey)
        }
    }

    private fun dayVisibilityKey(section: DayViewSection) = booleanPreferencesKey("day_show_${section.name.lowercase()}")

    val dayViewPreferences: Flow<DayViewPreferences> = deviceStore.data.map { prefs ->
        DayViewPreferences(
            calendar = prefs[dayVisibilityKey(DayViewSection.Calendar)] ?: true,
            tracking = prefs[dayVisibilityKey(DayViewSection.Tracking)] ?: true,
            untrackedGaps = prefs[dayVisibilityKey(DayViewSection.UntrackedGaps)] ?: true,
            appActivity = prefs[dayVisibilityKey(DayViewSection.AppActivity)] ?: false,
        )
    }

    suspend fun setDaySectionVisible(section: DayViewSection, visible: Boolean) {
        deviceStore.edit { it[dayVisibilityKey(section)] = visible }
    }


    private object Keys {
        val lastMainDestination = stringPreferencesKey("last_main_destination")
        val navigationShortcuts = stringPreferencesKey("navigation_shortcuts")
        val personalSpeechHints = booleanPreferencesKey("personal_speech_hints")
        val cloudTranscription = booleanPreferencesKey("cloud_transcription")
        val ambientReviewLater = booleanPreferencesKey("ambient_review_later")
        val internalReviewLater = booleanPreferencesKey("internal_review_later")
        val alwaysConfirmChanges = booleanPreferencesKey("always_confirm_changes")
        val baseUrl = stringPreferencesKey("base_url")
        val apiKey = stringPreferencesKey("api_key")
        val darkTheme = booleanPreferencesKey("dark_theme")
        val darkThemeSet = booleanPreferencesKey("dark_theme_set")
        val battlePlanScope = stringPreferencesKey("battle_plan_scope")
        val battlePlanStatus = stringPreferencesKey("battle_plan_status")
        val battlePlanSort = stringPreferencesKey("battle_plan_sort")
        val battlePlanShowDetails = booleanPreferencesKey("battle_plan_show_details")
        val battlePlanHideCompleted = booleanPreferencesKey("battle_plan_hide_completed")
        val battlePlanUrgency = stringPreferencesKey("battle_plan_urgency")
        val battlePlanImportance = stringPreferencesKey("battle_plan_importance")
        val battlePlanTaskTypes = stringPreferencesKey("battle_plan_task_types")
        val habitsCollapsed = stringPreferencesKey("habits_collapsed_templates")
        val workModeEntryAt = stringPreferencesKey("work_mode_entry_at")
        val workModeLastConfirmedAt = stringPreferencesKey("work_mode_last_confirmed_at")
        val workModeLastObservedAt = stringPreferencesKey("work_mode_last_observed_at")
        val workModeConfirmingPlannedId = stringPreferencesKey("work_mode_confirming_planned_id")
        val workModeConfirmationStartedAt = stringPreferencesKey("work_mode_confirmation_started_at")
        val workModeActiveActualId = stringPreferencesKey("work_mode_active_actual_id")
        val workModeActivePlannedId = stringPreferencesKey("work_mode_active_planned_id")
        val workModeActivePlannedEndAt = stringPreferencesKey("work_mode_active_planned_end_at")
        val dayPlanningReminderEnabled = booleanPreferencesKey("day_planning_reminder_enabled")
        val dayPlanningReminderTime = stringPreferencesKey("day_planning_reminder_time")
        val dayReviewReminderEnabled = booleanPreferencesKey("day_review_reminder_enabled")
        val dayReviewReminderTime = stringPreferencesKey("day_review_reminder_time")
        val plannedBlockReminderEnabled = booleanPreferencesKey("planned_block_reminder_enabled")
        val plannedBlockReminderLead = intPreferencesKey("planned_block_reminder_lead_minutes")
    }

    val battlePlanPreferences: Flow<BattlePlanPreferences> = store.data.map { prefs ->
        BattlePlanPreferences(
            scope = prefs[Keys.battlePlanScope] ?: "all",
            status = prefs[Keys.battlePlanStatus]
                ?.let { value -> TaskStatus.entries.firstOrNull { it.wire == value } }
                ?: TaskStatus.Open,
            sort = BattlePlanSort.fromWire(prefs[Keys.battlePlanSort]),
            showDetails = prefs[Keys.battlePlanShowDetails] ?: true,
            hideCompleted = prefs[Keys.battlePlanHideCompleted] ?: false,
            urgency = prefs[Keys.battlePlanUrgency].toPreferenceSet(),
            importance = prefs[Keys.battlePlanImportance].toPreferenceSet(),
            taskTypes = prefs[Keys.battlePlanTaskTypes].toPreferenceSet(),
        )
    }

    /** Last main screen only; transient screen state is not persisted here. */
    val lastMainDestination: Flow<String?> = store.data.map { it[Keys.lastMainDestination] }

    suspend fun setLastMainDestination(route: String) {
        store.edit { it[Keys.lastMainDestination] = route }
    }

    /** Null means unconfigured; an empty list is an intentional choice. Order is significant. */
    val navigationShortcuts: Flow<List<String>?> = deviceStore.data.map { prefs ->
        prefs[Keys.navigationShortcuts]?.split(',')?.filter(String::isNotBlank)?.distinct()
    }

    suspend fun setNavigationShortcuts(routes: List<String>) {
        require(routes.distinct() == routes && routes.none { it.isBlank() || ',' in it })
        deviceStore.edit { it[Keys.navigationShortcuts] = routes.joinToString(",") }
    }

    val settings: Flow<AppSettings> = store.data.map(::readSettings)

    internal fun readSettings(prefs: Preferences): AppSettings {
        return AppSettings(
            baseUrl = if (BuildConfig.MULTI_USER) BuildConfig.DEFAULT_BASE_URL else prefs[Keys.baseUrl] ?: BuildConfig.DEFAULT_BASE_URL,
            apiKey = if (BuildConfig.MULTI_USER) "" else prefs[Keys.apiKey].orEmpty(),
            accountPartition = accountPartition,
            darkTheme = if (prefs[Keys.darkThemeSet] == true) prefs[Keys.darkTheme] else null,
            // Keep legacy phone-only vocabulary out of cloud requests.
            cloudTranscription = prefs[Keys.cloudTranscription] ?: (prefs[Keys.personalSpeechHints] != true),
            personalSpeechHints = prefs[Keys.personalSpeechHints] ?: false,
            ambientReviewLater = prefs[Keys.ambientReviewLater] ?: true,
            internalReviewLater = prefs[Keys.internalReviewLater] ?: false,
            internalConfirmExplicit = prefs[Keys.internalReviewLater] == false,
            alwaysConfirmChanges = prefs[Keys.alwaysConfirmChanges] ?: false,
        )
    }

    val workMode: Flow<WorkModeSnapshot?> = store.data.map { prefs ->
        val entryAt = prefs[Keys.workModeEntryAt] ?: return@map null
        val confirmedAt = prefs[Keys.workModeLastConfirmedAt] ?: entryAt
        val observedAt = prefs[Keys.workModeLastObservedAt] ?: confirmedAt
        WorkModeSnapshot(
            entryAt = entryAt,
            lastConfirmedAt = confirmedAt,
            lastObservedAt = observedAt,
            confirmingPlannedBlockId = prefs[Keys.workModeConfirmingPlannedId]?.toIntOrNull(),
            confirmationStartedAt = prefs[Keys.workModeConfirmationStartedAt],
            activeActualId = prefs[Keys.workModeActiveActualId]?.toIntOrNull(),
            activePlannedBlockId = prefs[Keys.workModeActivePlannedId]?.toIntOrNull(),
            activePlannedEndAt = prefs[Keys.workModeActivePlannedEndAt],
        )
    }

    val dailyReminders: Flow<DailyReminderSettings> = store.data.map { prefs ->
        DailyReminderSettings(
            planning = DailyReminder(
                enabled = prefs[Keys.dayPlanningReminderEnabled] ?: false,
                time = prefs[Keys.dayPlanningReminderTime].toLocalTimeOrDefault(LocalTime.of(9, 0)),
            ),
            review = DailyReminder(
                enabled = prefs[Keys.dayReviewReminderEnabled] ?: false,
                time = prefs[Keys.dayReviewReminderTime].toLocalTimeOrDefault(LocalTime.of(18, 0)),
            ),
        )
    }

    val plannedBlockReminders: Flow<PlannedBlockReminderSettings> = store.data.map { prefs ->
        PlannedBlockReminderSettings(
            enabled = prefs[Keys.plannedBlockReminderEnabled] ?: false,
            leadMinutes = prefs[Keys.plannedBlockReminderLead]
                ?.takeIf { it in PlannedBlockReminderSettings.LeadOptions }
                ?: PlannedBlockReminderSettings.DEFAULT_LEAD_MINUTES,
        )
    }

    suspend fun setPlannedBlockReminders(value: PlannedBlockReminderSettings) {
        store.edit { prefs ->
            prefs[Keys.plannedBlockReminderEnabled] = value.enabled
            prefs[Keys.plannedBlockReminderLead] = value.leadMinutes
        }
    }

    suspend fun setConnection(baseUrl: String, apiKey: String) {
        check(!BuildConfig.MULTI_USER)
        store.edit { prefs ->
            if ((prefs[Keys.baseUrl] ?: BuildConfig.DEFAULT_BASE_URL) != baseUrl.trim() ||
                prefs[Keys.apiKey].orEmpty() != apiKey.trim()) {
                prefs.remove(Keys.personalSpeechHints)
                prefs.remove(Keys.cloudTranscription)
            }
            prefs[Keys.baseUrl] = baseUrl.trim()
            prefs[Keys.apiKey] = apiKey.trim()
        }
    }

    internal suspend fun clearLegacyConnection() {
        check(BuildConfig.MULTI_USER)
        deviceStore.edit { prefs ->
            prefs.remove(Keys.baseUrl)
            prefs.remove(Keys.apiKey)
            prefs.remove(Keys.cloudTranscription)
            prefs.remove(Keys.personalSpeechHints)
        }
    }

    suspend fun setCloudTranscription(enabled: Boolean) {
        store.edit { prefs ->
            if (readSettings(prefs).cloudTranscription != enabled) prefs.remove(Keys.personalSpeechHints)
            prefs[Keys.cloudTranscription] = enabled
        }
    }

    suspend fun setPersonalSpeechHints(enabled: Boolean) {
        store.edit { prefs ->
            prefs[Keys.cloudTranscription] = readSettings(prefs).cloudTranscription
            prefs[Keys.personalSpeechHints] = enabled
        }
    }

    suspend fun setAmbientReviewLater(enabled: Boolean) {
        store.edit { it[Keys.ambientReviewLater] = enabled }
    }

    suspend fun setInternalReviewLater(enabled: Boolean) {
        store.edit { it[Keys.internalReviewLater] = enabled }
    }

    suspend fun setAlwaysConfirmChanges(enabled: Boolean) {
        store.edit { it[Keys.alwaysConfirmChanges] = enabled }
    }

    suspend fun setDarkTheme(dark: Boolean) {
        store.edit { prefs ->
            prefs[Keys.darkTheme] = dark
            prefs[Keys.darkThemeSet] = true
        }
    }

    suspend fun setDailyReminders(value: DailyReminderSettings) {
        store.edit { prefs ->
            prefs[Keys.dayPlanningReminderEnabled] = value.planning.enabled
            prefs[Keys.dayPlanningReminderTime] = value.planning.time.toString()
            prefs[Keys.dayReviewReminderEnabled] = value.review.enabled
            prefs[Keys.dayReviewReminderTime] = value.review.time.toString()
        }
    }

    /** Series whose tracked Checklist Items are hidden in Habits; every group starts expanded. */
    val collapsedHabitGroups: Flow<Set<Int>> = store.data.map { prefs ->
        prefs[Keys.habitsCollapsed].toPreferenceSet().mapNotNull(String::toIntOrNull).toSet()
    }

    suspend fun setHabitGroupCollapsed(templateId: Int, collapsed: Boolean) {
        store.edit { prefs ->
            val current = prefs[Keys.habitsCollapsed].toPreferenceSet()
            val id = templateId.toString()
            prefs[Keys.habitsCollapsed] = (if (collapsed) current + id else current - id).toPreferenceString()
        }
    }

    suspend fun setBattlePlanView(preferences: BattlePlanPreferences) {
        store.edit { prefs ->
            prefs[Keys.battlePlanScope] = preferences.scope
            prefs[Keys.battlePlanStatus] = preferences.status.wire
            prefs[Keys.battlePlanSort] = preferences.sort.wire
            prefs[Keys.battlePlanHideCompleted] = preferences.hideCompleted
            prefs[Keys.battlePlanShowDetails] = preferences.showDetails
            prefs[Keys.battlePlanUrgency] = preferences.urgency.toPreferenceString()
            prefs[Keys.battlePlanImportance] = preferences.importance.toPreferenceString()
            prefs[Keys.battlePlanTaskTypes] = preferences.taskTypes.toPreferenceString()
        }
    }

    suspend fun setWorkMode(snapshot: WorkModeSnapshot?) {
        store.edit { prefs ->
            val keys = listOf(
                Keys.workModeEntryAt, Keys.workModeLastConfirmedAt, Keys.workModeLastObservedAt,
                Keys.workModeConfirmingPlannedId, Keys.workModeConfirmationStartedAt,
                Keys.workModeActiveActualId, Keys.workModeActivePlannedId, Keys.workModeActivePlannedEndAt,
            )
            keys.forEach(prefs::remove)
            snapshot ?: return@edit
            prefs[Keys.workModeEntryAt] = snapshot.entryAt
            prefs[Keys.workModeLastConfirmedAt] = snapshot.lastConfirmedAt
            prefs[Keys.workModeLastObservedAt] = snapshot.lastObservedAt
            snapshot.confirmingPlannedBlockId?.let { prefs[Keys.workModeConfirmingPlannedId] = it.toString() }
            snapshot.confirmationStartedAt?.let { prefs[Keys.workModeConfirmationStartedAt] = it }
            snapshot.activeActualId?.let { prefs[Keys.workModeActiveActualId] = it.toString() }
            snapshot.activePlannedBlockId?.let { prefs[Keys.workModeActivePlannedId] = it.toString() }
            snapshot.activePlannedEndAt?.let { prefs[Keys.workModeActivePlannedEndAt] = it }
        }
    }

    suspend fun legacyWorkModeRecovered(): Boolean = store.data.first()[booleanPreferencesKey("activity_legacy_recovered")] == true
    suspend fun legacyWorkModeRecovery(): String? = store.data.first()[stringPreferencesKey("activity_legacy_recovery")]?.takeUnless { it == "{}" }

    suspend fun archiveLegacyWorkMode() {
        store.edit { prefs ->
            val archive = stringPreferencesKey("activity_legacy_recovery")
            if (prefs[archive] == null) {
                val source = org.json.JSONObject()
                prefs.asMap().filterKeys { it.name.startsWith("work_mode_") }.forEach { (key, value) -> source.put(key.name, value) }
                prefs[archive] = source.toString()
            }
        }
    }

    suspend fun markLegacyWorkModeRecovered() {
        store.edit { it[booleanPreferencesKey("activity_legacy_recovered")] = true }
    }
}

private fun String?.toPreferenceSet(): Set<String> =
    this?.split(',')?.filter(String::isNotBlank)?.toSet().orEmpty()

private fun Set<String>.toPreferenceString(): String = sorted().joinToString(",")

private fun String?.toLocalTimeOrDefault(default: LocalTime): LocalTime =
    this?.let { runCatching { LocalTime.parse(it) }.getOrNull() } ?: default
