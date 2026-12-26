package com.timebox.android.ui.day

import com.timebox.android.data.parseActivityInstant

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.timebox.android.data.ActivityRepository
import com.timebox.android.data.projectDay
import kotlinx.coroutines.flow.combine
import com.timebox.android.data.ActualBlock
import com.timebox.android.data.Day
import com.timebox.android.data.remote.DayDto
import com.timebox.android.data.BattleTask
import com.timebox.android.data.Lane
import com.timebox.android.data.SLOT_MINUTES
import com.timebox.android.data.TaskType
import com.timebox.android.data.toModel
import com.timebox.android.data.TaskStatus
import com.timebox.android.data.Subtask
import com.timebox.android.data.TimeBlock
import com.timebox.android.data.TimeboxRepository
import com.timebox.android.data.apiError
import com.timebox.android.ui.planning.PlanningCommitOutcome
import com.timebox.android.ui.planning.PlanningDraftPlacement
import com.timebox.android.ui.planning.PlanningEditResult
import com.timebox.android.ui.planning.PlanningSession
import com.timebox.android.ui.planning.PlanningSessionState
import com.timebox.android.ui.taskcompletion.TaskCompletion
import com.timebox.android.ui.readiness.ReadyToPlanCoordinator
import com.timebox.android.ui.undo.UndoLifecycle
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.time.Instant
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.format.ResolverStyle

/** A pending block the user sketched by tapping an empty slot. */
data class Draft(
    /** The date whose timeline the user tapped; the block is created there. */
    val date: LocalDate,
    val lane: Lane,
    val startMinute: Int,
    val endMinute: Int,
    val taskId: Int? = null,
    val taskTypeId: Int? = null,
    val pendingTypePath: String? = null,
    val fromAppActivity: Boolean = false,
)

data class DayPageState(
    val day: Day? = null,
    val loading: Boolean = true,
    val error: String? = null,
    /** Why the latest load failed, or null after a success. */
    val problem: LoadProblem? = null,
    /** False for a read-only preview; true once the normal day endpoint has opened it. */
    val materialized: Boolean = false,
)

data class AppActivityRequest(val id: Long, val date: LocalDate, val minute: Int, val reviewGap: Boolean)

data class DayUiState(
    /** The device's date until the backend's is known; see [DayViewModel.start]. */
    val date: LocalDate = LocalDate.now(),
    /** Backend-resolved today, kept independently of whichever day page is visible. */
    val today: LocalDate? = null,
    val pages: Map<LocalDate, DayPageState> = emptyMap(),
    /** First successful day load, retained across navigation and background refreshes.
     * Activity-only projections must not unlock planning before plans have loaded.
     */
    val hasLoadedDay: Boolean = pages.values.any { it.materialized && it.day != null },
    val taskTypes: List<TaskType> = emptyList(),
    val saving: Boolean = false,
    val message: String? = null,
    val recordingPreview: Pair<Int, com.timebox.android.data.remote.PlannedRecordingDto>? = null,
    val recordingError: String? = null,
    val recordingNotice: Pair<Int, String>? = null,
    val selected: BlockRef? = null,
    val draft: Draft? = null,
    val nameInput: String = "",
    val noteInput: String = "",
    /** The Planned sheet's unsaved Task Type; null keeps the block's own. Saved together on Save. */
    val typeInput: Int? = null,
    /** The Planned sheet's unsaved times; null keeps the block's own. */
    val startInput: Int? = null,
    val endInput: Int? = null,
    /** Raw text in the task type picker; cleared whenever the sheet changes what it shows. */
    val typeQuery: String = "",
    val planning: PlanningSessionState = PlanningSessionState(),
    val activeActualAvailable: Boolean = false,
    val scrollToNowRequest: Int = 0,
    val skipScrollToNow: Boolean = false,
    val appActivityRequest: AppActivityRequest? = null,
) {
    fun page(date: LocalDate): DayPageState = pages[date] ?: DayPageState()

    val currentPage: DayPageState get() = page(date)
    val day: Day? get() = currentPage.day
    val loading: Boolean get() = currentPage.loading
    val error: String? get() = currentPage.error

    val selectedBlock: TimeBlock?
        get() = selected?.let { ref -> page(ref.date).day?.blocks?.firstOrNull { it.id == ref.id } }

    /** The date the open sheet edits: the selection's or the draft's, not necessarily the shown date. */
    val sheetDate: LocalDate get() = selected?.date ?: draft?.date ?: date
    val sheetDay: Day? get() = page(sheetDate).day

    /** Pages kept loaded: the shown date, its neighbours, and wherever the selection or draft lives. */
    val activeDates: Set<LocalDate>
        get() = setOf(date.minusDays(1), date, date.plusDays(1)) + listOfNotNull(selected?.date, draft?.date)

    val sheetOpen: Boolean get() = selectedBlock != null || draft != null

    val sheetLane: Lane
        get() = selectedBlock?.lane ?: draft?.lane ?: Lane.Planned

    val sheetStart: Int get() = startInput ?: selectedBlock?.startMinute ?: draft?.startMinute ?: 0
    val sheetEnd: Int get() = endInput ?: selectedBlock?.endMinute ?: draft?.endMinute ?: 0

    /** True when the open Planned sheet holds edits that Save would send. */
    val plannedSheetChanged: Boolean
        get() = selectedBlock?.takeIf { it.lane == Lane.Planned }?.let { block ->
            typeInput != null || startInput != null || endInput != null ||
                nameInput != block.name.orEmpty() || noteInput != block.note.orEmpty()
        } ?: false

    val readyTasks: List<BattleTask> get() = planning.readyTasks
    val readyTasksLoading: Boolean get() = planning.queueLoading
    val readyTasksError: String? get() = planning.queueError
    val focusPlanningBlocked: Boolean get() = planning.active || planning.saving || planning.drafts.isNotEmpty() || saving || (sheetOpen && sheetLane == Lane.Planned)
    val isPlanningMode: Boolean get() = planning.active
    val planningActionEnabled: Boolean
        get() = (hasLoadedDay || isPlanningMode) && !saving && !planning.saving
    val accessibilityPlanningTaskId: Int? get() = planning.selectedTaskId
    val accessibilityPlanningTask: BattleTask? get() = planning.selectedTask
    val planningDrafts: Map<Int, PlanningDraftPlacement> get() = planning.drafts

    fun planningDrafts(date: LocalDate): List<PlanningDraftPlacement> =
        planning.drafts(date)
}

class DayViewModel(
    private val repository: TimeboxRepository,
    private val taskCompletion: TaskCompletion,
    private val planningSession: PlanningSession,
    private val injectedScope: CoroutineScope? = null,
    private val clock: () -> Instant = Instant::now,
    private val readinessCoordinator: ReadyToPlanCoordinator,
    private val activityRepository: ActivityRepository? = null,
    injectedUndoLifecycle: UndoLifecycle? = null,
) : ViewModel() {

    private val launchScope: CoroutineScope get() = injectedScope ?: viewModelScope
    private val undoLifecycle = injectedUndoLifecycle ?: UndoLifecycle(launchScope)
    private val bridgeScope: CoroutineScope =
        if (injectedScope == null) viewModelScope else CoroutineScope(injectedScope.coroutineContext + Job())

    private val _state = MutableStateFlow(DayUiState())
    val state: StateFlow<DayUiState> = _state.asStateFlow()
    private var typesLoaded = false
    private var todayResolved = false
    private var appActivityRequestId = 0L
    private val pageRequestVersions = mutableMapOf<LocalDate, Int>()
    // Keep pending manual moves visible while the activity journal catches up: each card and its whole new span.
    private val pendingActualMoves = mutableMapOf<Int, Pair<TimeBlock, ColumnSpan>>()

    init {
        repository.battlePlanSync?.let { sync ->
            bridgeScope.launch {
                var previousDays = emptyMap<String, DayDto>()
                sync.view.collect { snapshot ->
                    if (snapshot.tasks == null) return@collect
                    typesLoaded = true
                    if (_state.value.date.toString() in snapshot.days) refreshReadyToPlan()
                    // The scroll column can expose a date before the reading line selects it.
                    // Keep the whole synced window ready, including pages still waiting on IO.
                    val days = snapshot.days.mapKeys { LocalDate.parse(it.key) }
                    _state.update { ui ->
                        val active = ui.activeDates
                        val pages = ui.pages.filterKeys { it in days || it in active }.toMutableMap()
                        for ((date, dto) in days) {
                            val page = ui.page(date)
                            if (page.day != null && previousDays[dto.date] == dto) continue
                            val day = repository.cachedDay(date) ?: continue
                            pages[date] = DayPageState(day, loading = false, materialized = page.materialized)
                        }
                        ui.copy(taskTypes = snapshot.taskTypes, pages = pages)
                    }
                    previousDays = snapshot.days
                }
            }
        }
        if (activityRepository != null) bridgeScope.launch {
            val activityClock = MutableStateFlow(activityRepository.now())
            launch { while (true) { kotlinx.coroutines.delay(60_000); activityClock.value = activityRepository.now() } }
            combine(_state, activityRepository.state, activityClock) { ui, activity, now ->
                ui to activity.snapshot?.let { it.copy(serverAt = maxOf(parseActivityInstant(it.serverAt), now).toString()) }
            }.collect { (ui, snapshot) ->
                if (snapshot != null) {
                    val dates = ui.pages.keys + ui.date
                    val pages = dates.associateWith { date ->
                        val old = ui.page(date)
                        // Tracking overlays a loaded Day; it never stands in for one that has not loaded.
                        val loaded = old.day ?: return@associateWith old
                        var projected = snapshot.projectDay(date, loaded)
                        pendingActualMoves.values.forEach { (card, span) -> projected = projected.withCardSpan(card, span) }
                        old.copy(day = projected)
                    }
                    if (pages != ui.pages) _state.update {
                        it.copy(pages = pages, taskTypes = snapshot.taskTypes.map { t -> t.toModel() })
                    }
                }
            }
        }

        bridgeScope.launch {
            readinessCoordinator.projections.collect {
                planningSession.applyReadinessProjection(readinessCoordinator::projectTasks)
                syncPlanningState()
            }
        }
    }

    /**
     * Open the Day tab on the backend's today rather than the device's.
     *
     * `APP_TIMEZONE` is what decides which date a block belongs to, and a phone in
     * another zone can be a day out from it — Singapore's small hours are still
     * yesterday in UTC. The summary endpoint carries the same `meta` as a day fetch but
     * does not create the date it is asked about, so probing with it cannot leave a
     * stray empty day in the archive.
     *
     * Resolved once per process. Afterwards this is an ordinary reload, which keeps the
     * date the user navigated to instead of yanking them back to today.
     */
    fun openToday() {
        launchScope.launch {
            repository.reportingToday(_state.value.date).fold(
                onSuccess = { today ->
                    todayResolved = true
                    _state.update { it.copy(today = today) }
                    if (_state.value.date == today) load(today)
                    goToDate(today, scrollToNow = true)
                },
                onFailure = { error -> _state.update { it.copy(message = error.apiError.message) } },
            )
        }
    }

    fun start() {
        launchScope.launch {
            val active = repository.getActiveActualBlock().getOrNull()
            _state.update { it.copy(activeActualAvailable = active != null) }
        }
        if (todayResolved || _state.value.appActivityRequest != null) {
            load()
            return
        }
        val priorActivityRequest = appActivityRequestId
        launchScope.launch {
            if (repository.cachedDay(_state.value.date) == null) runCatching { repository.getActivity() }
            val today = repository.reportingToday(_state.value.date).getOrNull()
            // A session link may have opened a historical date while Today was resolving.
            if (appActivityRequestId != priorActivityRequest) return@launch
            todayResolved = today != null
            if (today != null) _state.update { it.copy(today = today) }
            load(today ?: _state.value.date)
        }
    }

    /** Battle Plan is independent of the timeline: failure leaves Day fully usable. */
    fun refreshReadyToPlan() {
        launchScope.launch(start = CoroutineStart.UNDISPATCHED) {
            planningSession.refreshQueue(_state.value.date)
            syncPlanningState()
        }
        syncPlanningState()
    }

    fun setPlanningMode(enabled: Boolean) {
        if (!_state.value.planningActionEnabled) return
        if (!enabled) {
            cancelPlanningSession()
            return
        }
        planningSession.begin()
        syncPlanningState()
        _state.update { it.copy(draft = null, selected = null) }
    }

    fun cancelPlanningSession() {
        planningSession.cancel()
        syncPlanningState()
        _state.update { it.copy(draft = null, selected = null) }
    }

    fun armAccessiblePlanningTask(taskId: Int?) {
        if (_state.value.saving) return
        planningSession.toggleSelection(taskId)
        syncPlanningState()
        _state.update { it.copy(draft = null, selected = null) }
    }

    fun googleMoveChanged(message: String?) {
        _state.update { it.copy(message = message) }
        load(showSpinner = false)
    }

    fun load(date: LocalDate = _state.value.date, showSpinner: Boolean = true) {
        val requestVersion = nextRequestVersion(date)
        val cached = repository.cachedDay(date)
        if (cached != null) {
            _state.update { state ->
                state.copy(date = date, today = cached.today, hasLoadedDay = true).withPage(date) {
                    DayPageState(cached, loading = false, materialized = true)
                }
            }
            prefetchAdjacent(date)
            return
        }
        _state.update { state ->
            state.copy(date = date).withPage(date) { page ->
                page.copy(loading = showSpinner && page.day == null, error = null, problem = null)
            }
        }
        launchScope.launch {
            repository.getDay(date).fold(
                onSuccess = { day ->
                    if (isLatest(date, requestVersion) && isInActiveWindow(date)) {
                        _state.update { state ->
                            state.copy(today = day.today, hasLoadedDay = true).withPage(date) {
                                DayPageState(
                                    day = day,
                                    loading = false,
                                    error = null,
                                    materialized = true,
                                )
                            }
                        }
                        if (_state.value.date == date) prefetchAdjacent(date)
                    }
                },
                onFailure = { e ->
                    if (isLatest(date, requestVersion) && isInActiveWindow(date)) {
                        _state.update { state ->
                            state.withPage(date) { page ->
                                page.copy(loading = false, error = e.apiError.message, problem = e.apiError.loadProblem())
                            }
                        }
                    }
                },
            )
            if (!typesLoaded) loadTaskTypes()
        }
    }

    /**
     * The Day column's reading line entered [date]. Unlike [goToDate], the selection and draft
     * stay: they carry their own dates.
     */
    fun showDate(date: LocalDate) {
        if (date == _state.value.date) return
        load(date)
    }

    /** Retry whichever kind of read a page currently needs. */
    fun retryPage(date: LocalDate) {
        if (date == _state.value.date) load(date) else loadPreview(date)
    }

    private fun prefetchAdjacent(center: LocalDate) {
        _state.update { state ->
            val keep = state.activeDates
            val synced = repository.battlePlanSync?.view?.value?.days.orEmpty()
            state.copy(pages = state.pages.filterKeys { it in keep || it.toString() in synced })
        }
        loadPreview(center.minusDays(1))
        loadPreview(center.plusDays(1))
    }

    private fun loadPreview(date: LocalDate) {
        val existing = _state.value.pages[date]
        if (repository.battlePlanSync?.view?.value?.days?.containsKey(date.toString()) == true) {
            // The snapshot collector owns these previews, including the first frame.
            return
        }
        if (existing?.loading == true) return
        val requestVersion = nextRequestVersion(date)
        _state.update { state ->
            state.withPage(date) { it.copy(loading = true, error = null, problem = null) }
        }
        launchScope.launch {
            repository.getDayPreview(date).fold(
                onSuccess = { day ->
                    if (isLatest(date, requestVersion) && isInActiveWindow(date)) {
                        _state.update { state ->
                            state.copy(today = day.today).withPage(date) {
                                DayPageState(day = day, loading = false, materialized = false)
                            }
                        }
                    }
                },
                onFailure = { error ->
                    if (isLatest(date, requestVersion) && isInActiveWindow(date)) {
                        _state.update { state ->
                            state.withPage(date) {
                                it.copy(loading = false, error = error.apiError.message, problem = error.apiError.loadProblem())
                            }
                        }
                    }
                },
            )
        }
    }

    private fun nextRequestVersion(date: LocalDate): Int {
        val next = (pageRequestVersions[date] ?: 0) + 1
        pageRequestVersions[date] = next
        return next
    }

    private fun isLatest(date: LocalDate, version: Int): Boolean =
        pageRequestVersions[date] == version

    private fun isInActiveWindow(date: LocalDate): Boolean = date in _state.value.activeDates

    /** Re-read types after the Types screen may have changed them. */
    fun refreshTaskTypes() {
        launchScope.launch { loadTaskTypes() }
    }

    private suspend fun loadTaskTypes() {
        repository.listTaskTypes().onSuccess { types ->
            typesLoaded = true
            _state.update { it.copy(taskTypes = types) }
        }
    }

    /** A contextual link carries a clock position, never app identity or a saved recording. */
    fun openAppActivity(date: LocalDate, minute: Int, reviewGap: Boolean = false) {
        val request = AppActivityRequest(++appActivityRequestId, date, minute.coerceIn(0, 1439), reviewGap)
        _state.update { it.copy(appActivityRequest = request) }
        goToDate(date)
    }

    /** Recheck the current Actual Blocks before opening the ordinary, unsaved Log time form. */
    fun consumeAppActivityRequest() {
        val request = _state.value.appActivityRequest ?: return
        _state.update { it.copy(appActivityRequest = null) }
        val state = _state.value
        val loaded = state.day ?: return
        if (request.date != loaded.date || !state.currentPage.materialized) return
        todayResolved = true
        if (!request.reviewGap || state.sheetOpen || state.saving || state.isPlanningMode) return
        // A newly materialized page may still be waiting for the journal overlay.
        val day = activityRepository?.state?.value?.snapshot?.projectDay(request.date, loaded) ?: loaded
        val draft = untrackedGaps(day, day.timelineNowMinute())
            .firstOrNull { request.minute in it.startMinute until it.endMinute }
            ?.let { gap ->
                // Rounding up could exclude the brief session that prompted this review.
                val offset = request.minute - gap.startMinute
                val nearSession = request.minute - offset % BLOCK_INTERACTION_STEP_MINUTES
                val start = minOf(nearSession, gap.endMinute - SLOT_MINUTES).coerceAtLeast(gap.startMinute)
                UntrackedGap(start, minOf(start + SLOT_MINUTES, gap.endMinute))
            }
        if (draft == null) {
            _state.update { it.copy(message = "This time is no longer untracked.") }
            return
        }
        startActualDraft(day.date, draft.startMinute, draft.endMinute, fromAppActivity = true)
    }

    fun goToDate(date: LocalDate, scrollToNow: Boolean = false) {
        if (date == _state.value.date) {
            if (scrollToNow && date == _state.value.today) {
                _state.update {
                    it.copy(
                        scrollToNowRequest = it.scrollToNowRequest + 1,
                        skipScrollToNow = false,
                    )
                }
            }
            return
        }
        planningSession.toggleSelection(null)
        syncPlanningState()
        _state.update {
            it.copy(
                date = date,
                selected = null,
                draft = null,
                nameInput = "",
                noteInput = "",
                typeInput = null,
                startInput = null,
                endInput = null,
                typeQuery = "",
                skipScrollToNow = false,
            )
        }
        if (_state.value.isPlanningMode) {
            launchScope.launch {
                planningSession.refreshQueue(date)
                syncPlanningState()
            }
        }
        load(date)
    }

    fun noteBlockLanding() {
        _state.update { it.copy(skipScrollToNow = true) }
    }

    fun shiftDay(days: Long) = goToDate(_state.value.date.plusDays(days))

    fun selectBlock(ref: BlockRef) {
        val block = _state.value.page(ref.date).day?.blocks?.firstOrNull { it.id == ref.id }
        if (block?.lane == Lane.Actual) {
            if (_state.value.isPlanningMode || _state.value.saving) return
            if (activityRepository != null) {
                _state.update { it.copy(selected = ref, draft = null, nameInput = block.name.orEmpty(), noteInput = block.note.orEmpty(), typeInput = null, startInput = null, endInput = null, typeQuery = "") }
                return
            }
            _state.update { it.copy(saving = true) }
            launchScope.launch {
                val actual = repository.getActualBlock(block.actualBlockId ?: block.id).getOrNull()
                if (_state.value.isPlanningMode) return@launch
                if (actual != null && actual.endAt == null && activityRepository == null) {
                } else {
                    _state.update { it.copy(selected = ref, draft = null, nameInput = block.name.orEmpty(), noteInput = block.note.orEmpty(), typeInput = null, startInput = null, endInput = null, typeQuery = "") }
                }
                _state.update { it.copy(saving = false) }
            }
            return
        }
        _state.update {
            it.copy(
                selected = ref,
                draft = null,
                nameInput = block?.name.orEmpty(),
                noteInput = block?.note.orEmpty(),
                typeInput = null,
                startInput = null,
                endInput = null,
                typeQuery = "",
            )
        }
    }

    fun startDraft(date: LocalDate, lane: Lane, startMinute: Int) {
        if (_state.value.saving) return
        val day = _state.value.page(date).day ?: return
        val start = if (lane == Lane.Planned) {
            nearestPlanningDragStart(day, _state.value.planningDrafts(day.date), null,
                startMinute, SLOT_MINUTES) ?: run {
                _state.update { it.copy(message = NO_NEARBY_BLOCK_SPACE) }
                return
            }
        } else nearestActualStart(day, startMinute, SLOT_MINUTES) ?: run {
            _state.update { it.copy(message = NO_NEARBY_BLOCK_SPACE) }
            return
        }
        _state.update { state ->
            state.copy(
                draft = Draft(
                    date = date,
                    lane = lane,
                    startMinute = start,
                    endMinute = start + SLOT_MINUTES,
                ),
                selected = null,
                nameInput = "",
                noteInput = "",
                typeInput = null,
                startInput = null,
                endInput = null,
                typeQuery = "",
            )
        }
    }

    /** Opens a new Actual Block prefilled with an Untracked Gap's times. */
    fun startActualDraft(date: LocalDate, startMinute: Int, endMinute: Int) =
        startActualDraft(date, startMinute, endMinute, fromAppActivity = false)

    private fun startActualDraft(date: LocalDate, startMinute: Int, endMinute: Int, fromAppActivity: Boolean) {
        if (_state.value.saving || _state.value.page(date).day == null || endMinute <= startMinute) return
        _state.update { state ->
            state.copy(
                draft = Draft(date, Lane.Actual, startMinute, endMinute, fromAppActivity = fromAppActivity),
                selected = null,
                nameInput = "",
                noteInput = "",
                typeInput = null,
                startInput = null,
                endInput = null,
                typeQuery = "",
            )
        }
    }

    /** Swipe, Back, scrim and Cancel all discard the sheet's unsaved edits. */
    fun closeSheet() {
        _state.update {
            it.copy(
                selected = null,
                draft = null,
                nameInput = "",
                noteInput = "",
                typeInput = null,
                startInput = null,
                endInput = null,
                typeQuery = "",
            )
        }
    }

    fun onNoteChange(value: String) = _state.update { it.copy(noteInput = value) }

    fun onNameChange(value: String) = _state.update { it.copy(nameInput = value.take(500)) }

    fun onTypeQueryChange(value: String) = _state.update { it.copy(typeQuery = value) }

    /** Planned sheet time fields; nothing is sent until [saveSelected]. */
    fun onTimesInput(startMinute: Int, endMinute: Int) = _state.update { state ->
        val block = state.selectedBlock ?: return@update state
        state.copy(
            startInput = startMinute.takeIf { it != block.startMinute || endMinute != block.endMinute },
            endInput = endMinute.takeIf { startMinute != block.startMinute || it != block.endMinute },
        )
    }

    /** Sends every unsaved Planned sheet edit in one patch, then closes the sheet. */
    fun saveSelected() {
        val current = _state.value
        val selected = current.selectedBlock?.takeIf { it.lane == Lane.Planned } ?: return
        val date = current.selected?.date ?: return
        if (current.saving || !current.plannedSheetChanged) return
        _state.update { it.copy(saving = true) }
        launchScope.launch {
            repository.patchBlock(
                date, selected.id,
                taskTypeId = current.typeInput,
                name = current.nameInput.takeIf { it != selected.name.orEmpty() },
                note = current.noteInput.takeIf { it != selected.note.orEmpty() },
                startMinute = current.startInput,
                endMinute = current.endInput,
            ).fold(
                onSuccess = { day ->
                    _state.update { state ->
                        val stillOpen = state.selected == current.selected
                        state.copy(
                            saving = false,
                            message = "Saved",
                            selected = if (stillOpen) null else state.selected,
                            nameInput = if (stillOpen) "" else state.nameInput,
                            noteInput = if (stillOpen) "" else state.noteInput,
                            typeInput = if (stillOpen) null else state.typeInput,
                            startInput = if (stillOpen) null else state.startInput,
                            endInput = if (stillOpen) null else state.endInput,
                            typeQuery = if (stillOpen) "" else state.typeQuery,
                        ).withPage(date) { DayPageState(day = day, loading = false, materialized = true) }
                    }
                },
                onFailure = { e -> _state.update { it.copy(saving = false, message = e.apiError.message) } },
            )
        }
    }

    fun consumeMessage() = _state.update { it.copy(message = null) }

    fun chooseTaskType(taskType: TaskType) {
        val current = _state.value
        val draft = current.draft
        if (draft != null) {
            // A new block waits for Create block, like every other sheet's Save.
            _state.update { it.copy(draft = draft.copy(taskTypeId = taskType.id, pendingTypePath = null)) }
            return
        }
        val selected = current.selectedBlock ?: return
        if (selected.lane == Lane.Planned) {
            _state.update { it.copy(typeInput = taskType.id.takeIf { id ->
                // A block still waiting to sync can show a new path under the unspecified ID.
                id != selected.taskTypeId || taskType.name != selected.taskTypeName
            }) }
            return
        }
        if (selected.taskTypeId == taskType.id) return
        if (selected.lane == Lane.Actual) {
            launchScope.launch {
                repository.patchActualBlock(selected.actualBlockId ?: selected.id, taskTypeId = taskType.id).fold(
                    onSuccess = { refreshDay(current.sheetDate) },
                    onFailure = { error -> _state.update { it.copy(message = error.apiError.message) } },
                )
            }
            return
        }
    }

    /**
     * Create the path the picker offered, then assign it — one gesture from the sheet.
     *
     * The backend materialises any missing ancestors in the same transaction, so the type
     * list is re-read rather than having the new leaf appended to it on its own.
     */
    fun createTaskTypeAndChoose(path: String) {
        if (_state.value.draft?.lane == Lane.Planned) {
            _state.update { it.copy(draft = it.draft?.copy(taskTypeId = null, pendingTypePath = path)) }
            return
        }
        _state.update { it.copy(saving = true) }
        launchScope.launch {
            repository.createTaskType(path).fold(
                onSuccess = { created ->
                    loadTaskTypes()
                    _state.update { it.copy(saving = false) }
                    chooseTaskType(created)
                },
                onFailure = { e ->
                    _state.update { it.copy(saving = false, message = e.apiError.message) }
                },
            )
        }
    }

    private fun createBlock(
        lane: Lane,
        start: Int,
        end: Int,
        taskTypeId: Int?,
        name: String,
        note: String,
        taskId: Int?,
    ) {
        val draft = _state.value.draft ?: return
        val date = draft.date
        val pendingPath = draft.pendingTypePath
        val timezone = _state.value.page(date).day?.timezone ?: "UTC"
        _state.update { it.copy(saving = true) }
        launchScope.launch {
            val operation = if (lane == Lane.Actual) {
                val zone = runCatching { ZoneId.of(timezone) }.getOrDefault(ZoneId.of("UTC"))
                val startAt = resolveActualMinute(date, start, zone)
                val endAt = resolveActualMinute(date, end, zone)
                if (startAt == null || endAt == null) {
                    _state.update {
                        it.copy(saving = false, message = "That local time does not exist or occurs twice in $timezone. Choose an unambiguous time.")
                    }
                    return@launch
                }
                repository.createActualBlock(
                    startAt = startAt,
                    endAt = endAt,
                    taskTypeId = taskTypeId,
                    taskId = taskId,
                    name = name.trim().ifBlank { null },
                    note = note.ifBlank { null },
                ).map {
                    repository.getDay(date).getOrThrow()
                }
            } else {
                repository.createBlock(
                    date, lane, taskTypeId, start, end, note.ifBlank { null }, taskId, taskTypePath = pendingPath,
                    name = name.trim().ifBlank { null },
                )
            }
            operation.fold(
                onSuccess = { day ->
                    // Picking the type is the whole draft flow, so the sheet is done: leaving
                    // it open on the fresh block would just hide the timeline it landed on.
                    _state.update { state ->
                        val stillOpen = state.draft == draft
                        state.copy(
                            saving = false,
                            draft = if (stillOpen) null else state.draft,
                            nameInput = if (stillOpen) "" else state.nameInput,
                            noteInput = if (stillOpen) "" else state.noteInput,
                            typeQuery = if (stillOpen) "" else state.typeQuery,
                            message = if (lane == Lane.Actual) null else "Block created",
                        ).withPage(date) {
                            DayPageState(day = day, loading = false, materialized = true)
                        }
                    }
                    if (taskId != null) {
                        planningSession.toggleSelection(null)
                        syncPlanningState()
                        refreshReadyToPlan()
                    }
                },
                onFailure = { e ->
                    _state.update { it.copy(saving = false, message = e.apiError.message) }
                },
            )
        }
    }

    fun planTaskAt(taskId: Int, startMinute: Int) {
        if (_state.value.saving) return
        val current = _state.value
        val day = current.day ?: return
        when (val result = planningSession.place(taskId, day, startMinute)) {
            PlanningEditResult.Accepted -> Unit
            is PlanningEditResult.Rejected -> _state.update { it.copy(message = result.reason) }
        }
        syncPlanningState()
    }

    fun dropPlanningTask(placement: PlanningDraftPlacement): PlanningEditResult {
        val current = _state.value
        val day = current.day
        if (current.saving || day == null || day.date != placement.date) {
            return PlanningEditResult.Rejected("That Task cannot be planned right now")
        }
        val result = planningSession.drop(placement.taskId, day, placement.startMinute, placement.endMinute)
        syncPlanningState()
        return result
    }

    fun createTasklessPlannedDraft() {
        val current = _state.value
        val draft = current.draft ?: return
        if (draft.lane != Lane.Planned || draft.taskId != null) return
        createBlock(
            draft.lane,
            draft.startMinute,
            draft.endMinute,
            draft.taskTypeId,
            current.nameInput,
            current.noteInput,
            null,
        )
    }

    fun updatePlanningDraft(taskId: Int, startMinute: Int, endMinute: Int) {
        when (val result = planningSession.update(taskId, startMinute, endMinute, _state.value.day)) {
            PlanningEditResult.Accepted -> Unit
            is PlanningEditResult.Rejected -> _state.update { it.copy(message = result.reason) }
        }
        syncPlanningState()
    }

    fun returnPlanningDraft(taskId: Int) {
        planningSession.returnTask(taskId)
        syncPlanningState()
    }

    fun commitPlanningSession() {
        _state.update { it.copy(message = null) }
        launchScope.launch(start = CoroutineStart.UNDISPATCHED) {
            when (val outcome = planningSession.commit()) {
                is PlanningCommitOutcome.Saved -> {
                    _state.update { state ->
                        outcome.days.fold(state) { next, day ->
                            next.withPage(day.date) {
                                DayPageState(day = day, loading = false, materialized = true)
                            }
                        }
                    }
                }
                is PlanningCommitOutcome.Failed ->
                    _state.update { it.copy(message = outcome.reason) }
                PlanningCommitOutcome.CancelledEmptySession -> Unit
                PlanningCommitOutcome.Ignored -> Unit
            }
            syncPlanningState()
        }
        syncPlanningState()
    }

    private fun syncPlanningState() {
        val planning = planningSession.state.value
        _state.update { it.copy(planning = planning) }
    }

    /**
     * Move or resize a block to [span], its whole interval on the column, painting it before the
     * server confirms it.
     *
     * The timeline drops its local drag state the instant the finger lifts, so without
     * the optimistic write the block would snap back to where it started and only jump
     * forward when the PATCH returned — a visible flicker on every drag. If the server
     * refuses the new slot the block's times are put back and the reason is surfaced.
     */
    fun moveBlock(ref: BlockRef, span: ColumnSpan) {
        val blockId = ref.id
        val date = ref.date
        val day = _state.value.page(date).day ?: return
        val block = day.blocks.firstOrNull { it.id == blockId } ?: return
        val original = realSpan(block, day)
        if (span == original) return
        if (!laneRoom(_state.value.loadedDays(), date, block).fits(original, span)) {
            _state.update { it.copy(message = "That time is no longer available") }
            launchScope.launch { refreshDay(date) }
            return
        }
        val touched = (original.dates + span.dates).distinct()
        if (block.lane == Lane.Actual) return moveActual(block, day, original, span, touched)
        exactSave(block, day, span)?.let { return moveExact(ref, block, touched, it) }
        val startMinute = span.start - columnMinute(date, 0)
        val endMinute = span.end - columnMinute(date, 0)
        _state.update { state ->
            state.copy(saving = true, startInput = null, endInput = null).withPage(date) { page ->
                page.copy(day = page.day?.withBlockTimes(blockId, startMinute, endMinute))
            }
        }
        launchScope.launch {
            repository.patchBlock(
                date,
                blockId,
                startMinute = startMinute,
                endMinute = endMinute,
            ).fold(
                onSuccess = { day ->
                    _state.update { state ->
                        state.copy(saving = false).withPage(date) {
                            DayPageState(day = day, loading = false, materialized = true)
                        }
                    }
                },
                onFailure = { e ->
                    // Roll back this block alone rather than the whole day: another
                    // request (a note save, say) may have landed a fresh day meanwhile.
                    _state.update { state ->
                        state.copy(
                            saving = false,
                            message = e.apiError.message,
                        ).withPage(date) { page ->
                            page.copy(day = page.day?.withCardOf(blockId, day))
                        }
                    }
                    refreshDay(date)
                },
            )
        }
    }

    /**
     * Corrects an Actual Block to [span], which may cross midnight, through Activity Tracking.
     * Minutes are only a timeline projection, so an untouched edge keeps its instant and an edge
     * that meets another record takes that record's exact instant.
     */
    private fun moveActual(block: TimeBlock, day: Day, original: ColumnSpan, span: ColumnSpan, touched: List<LocalDate>) {
        val actualBlockId = block.actualBlockId ?: return
        val interval = actualLanding(block, day, _state.value.loadedDays().values, original, span)
        if (interval == null) {
            _state.update { it.copy(message = "That local time does not exist or occurs twice in ${day.timezone}. Choose an unambiguous time.") }
            return
        }
        val (startAt, endAt) = interval
        val before = touched.associateWith { _state.value.page(it).day }
        pendingActualMoves[block.id] = block to span
        _state.update { it.copy(saving = true, startInput = null, endInput = null).repaint(touched) { page, _ -> page.withCardSpan(block, span) } }
        launchScope.launch {
            (if (activityRepository != null) runCatching {
                check(activityRepository.correct(com.timebox.android.data.remote.ActivityKind.Edit, actualBlockId,
                    startAt = startAt.toString(), endAt = endAt.toString())) { activityRepository.state.value.error ?: "Could not save correction" }
            } else repository.patchActualBlock(actualBlockId, startAt = startAt, endAt = endAt)).fold(
                onSuccess = {
                    pendingActualMoves.remove(block.id)
                    _state.update { state -> state.copy(saving = false) }
                },
                onFailure = { e ->
                    pendingActualMoves.remove(block.id)
                    _state.update { state ->
                        state.copy(saving = false, message = e.apiError.message).repaint(touched) { page, date -> page.withCardOf(block.id, before[date]) }
                    }
                },
            )
        }
    }

    /**
     * Saves [interval] from the card on [ref]'s date and repaints every date in [touched].
     * Dates the planner store holds catch up when the snapshot that follows the save lands, which also
     * lists the block as online, so later edits skip the queue that cannot carry an exact plan.
     */
    private fun moveExact(ref: BlockRef, block: TimeBlock, touched: List<LocalDate>, interval: ExactInterval) {
        val before = touched.associateWith { _state.value.page(it).day }
        _state.update { it.copy(saving = true, startInput = null, endInput = null).repaint(touched) { day, _ -> day.withPlannedInterval(block, interval.startAt, interval.endAt) } }
        launchScope.launch {
            repository.patchBlockInterval(ref.date, ref.id, interval.startAt, interval.endAt).fold(
                onSuccess = { day ->
                    _state.update { state ->
                        state.copy(saving = false).withPage(ref.date) { DayPageState(day = day, loading = false, materialized = true) }
                    }
                    // Reading a store date now would return its copy from before the save.
                    touched.filter { it != ref.date && repository.cachedDay(it) == null }.forEach { refreshDay(it) }
                },
                onFailure = { e ->
                    _state.update { it.copy(saving = false, message = e.apiError.message).repaint(touched) { day, date -> day.withCardOf(ref.id, before[date]) } }
                    touched.forEach { refreshDay(it) }
                },
            )
        }
    }

    fun deleteSelected() {
        val current = _state.value
        val selected = current.selectedBlock ?: return
        val date = current.selected?.date ?: return
        _state.update { it.copy(selected = null) }
        if (selected.lane == Lane.Actual) {
            launchScope.launch {
                repository.deleteActualBlock(selected.actualBlockId ?: selected.id).fold(
                    onSuccess = { _state.update { it.copy(message = "Actual Block deleted") }; refreshDay(date) },
                    onFailure = { error -> _state.update { it.copy(message = error.apiError.message) } },
                )
            }
            return
        }
        mutate(date, "Block deleted") {
            repository.deleteBlock(date, selected.id)
        }
    }

    fun completeSelectedTask() {
        val current = _state.value
        val task = current.selectedBlock?.task ?: return
        val date = current.selected?.date ?: return
        if (task.isReadOnly) return
        _state.update { it.copy(saving = true, message = null) }
        launchScope.launch {
            taskCompletion.transition(task.id, task.status, TaskStatus.Completed).fold(
                onSuccess = {
                    repository.getDay(date).fold(
                        onSuccess = { day ->
                            _state.update { state ->
                                state.copy(
                                    saving = false,
                                ).withPage(date) {
                                    DayPageState(day = day, loading = false, materialized = true)
                                }
                            }
                            refreshReadyToPlan()
                        },
                        onFailure = { error ->
                            _state.update { it.copy(saving = false, message = error.apiError.message) }
                        },
                    )
                },
                onFailure = {
                    _state.update { it.copy(saving = false) }
                    refreshAfterTaskCompletion()
                },
            )
        }
    }

    fun reopenSelectedTask() {
        val current = _state.value
        val task = current.selectedBlock?.task ?: return
        val date = current.selected?.date ?: return
        if (task.isReadOnly) return
        _state.update { it.copy(saving = true, message = null) }
        launchScope.launch {
            taskCompletion.transition(task.id, task.status, TaskStatus.Open).fold(
                onSuccess = {
                    repository.getDay(date).fold(
                        onSuccess = { day ->
                            _state.update { state ->
                                state.copy(
                                    saving = false,
                                ).withPage(date) {
                                    DayPageState(day = day, loading = false, materialized = true)
                                }
                            }
                            refreshReadyToPlan()
                        },
                        onFailure = { error ->
                            _state.update { it.copy(saving = false, message = error.apiError.message) }
                        },
                    )
                },
                onFailure = {
                    _state.update { it.copy(saving = false) }
                    refreshAfterTaskCompletion()
                },
            )
        }
    }

    fun refreshAfterTaskCompletion() {
        val date = _state.value.date
        launchScope.launch {
            repository.getDay(date).fold(
                onSuccess = { day ->
                    _state.update { state ->
                        state.withPage(date) {
                            DayPageState(day = day, loading = false, materialized = true)
                        }
                    }
                    refreshReadyToPlan()
                },
                onFailure = { error -> _state.update { it.copy(message = error.apiError.message) } },
            )
        }
    }

    fun cancelRecordingPreview() { _state.update { it.copy(recordingPreview = null, recordingError = null) } }

    fun recordPlanned() {
        val input = _state.value
        val preview = _state.value.recordingPreview
        val id = preview?.first ?: _state.value.selected?.id ?: return
        val date = input.sheetDate
        if (_state.value.saving) return
        _state.update { it.copy(saving = true, recordingError = null, recordingNotice = null) }
        launchScope.launch {
            try {
                if (preview == null && input.selectedBlock != null &&
                    (input.nameInput != input.selectedBlock!!.name.orEmpty() || input.noteInput != input.selectedBlock!!.note.orEmpty())) {
                    repository.patchBlock(date, id, name = input.nameInput, note = input.noteInput).getOrThrow()
                    refreshDay(date)
                }
                activityRepository?.refresh()
                check(activityRepository?.state?.value?.pending != true && activityRepository?.state?.value?.error == null) {
                    "Sync pending activity before recording this plan."
                }
                val result = repository.recordPlanned(id, preview?.second).getOrThrow()
                if (result.status == "confirmation_required") {
                    _state.update { it.copy(recordingPreview = id to result) }
                } else {
                    if (result.undoToken != null) {
                        val token = result.undoToken
                        val title = input.page(date).day?.blocks?.firstOrNull { it.id == id }?.let { block ->
                            block.name?.takeIf(String::isNotBlank) ?: block.task?.title
                                ?: block.taskTypeName.takeUnless { it.equals("unspecified", ignoreCase = true) }
                        } ?: "Planned Block"
                        undoLifecycle.offer("day:$date", title, "$title recorded as Actual", targetId = id, undo = {
                            try {
                                activityRepository?.refresh()
                                check(activityRepository?.state?.value?.pending != true && activityRepository?.state?.value?.error == null) {
                                    "Sync pending activity before Undo."
                                }
                                repository.undoRecordPlanned(id, token).onSuccess {
                                    _state.update { state -> state.copy(recordingNotice = id to "Recording undone") }
                                    activityRepository?.refresh()
                                    refreshDay(date)
                                }
                            } catch (error: Exception) { Result.failure(error) }
                        })
                    }
                    _state.update { it.copy(recordingPreview = null,
                        recordingNotice = id to if (result.status == "already_recorded") "Already recorded" else "Actual recorded",
                        message = if (result.status == "already_recorded") "Already recorded" else "Actual recorded") }
                    activityRepository?.refresh()
                    refreshDay(date)
                }
            } catch (error: Exception) { _state.update { it.copy(recordingError = error.message ?: "Could not record Actual", message = error.message ?: "Could not record Actual") } }
            finally { _state.update { it.copy(saving = false) } }
        }
    }

    fun undoRecording() {
        val state = _state.value
        undoLifecycle.notice.value?.takeIf { it.context == "day:${state.sheetDate}" }?.let { undoLifecycle.undo(it.id) }
    }

    private suspend fun refreshDay(date: LocalDate) {
        repository.getDay(date).onSuccess { day ->
            _state.update { state ->
                state.withPage(date) { DayPageState(day = day, loading = false, materialized = true) }
            }
        }
    }

    /** A copy of the day with one block re-timed; unchanged if that block has gone. */
    private fun Day.withBlockTimes(blockId: Int, startMinute: Int, endMinute: Int): Day = copy(
        blocks = blocks.map {
            if (it.id == blockId) {
                it.copy(startMinute = startMinute, endMinute = endMinute, startPosition = null, endPosition = null,
                    planStartAt = null, planEndAt = null, preciseDurationMinutes = null)
            } else {
                it
            }
        },
    )

    private fun mutate(
        date: LocalDate,
        successMessage: String?,
        block: suspend () -> Result<Day>,
    ) {
        _state.update { it.copy(saving = true) }
        launchScope.launch {
            block().fold(
                onSuccess = { day ->
                    _state.update { state ->
                        state.copy(saving = false, message = successMessage).withPage(date) {
                            DayPageState(day = day, loading = false, materialized = true)
                        }
                    }
                },
                onFailure = { e ->
                    _state.update { it.copy(saving = false, message = e.apiError.message) }
                },
            )
        }
    }
}

private val ACTUAL_INPUT_FORMAT: DateTimeFormatter =
    DateTimeFormatter.ofPattern("uuuu-MM-dd HH:mm").withResolverStyle(ResolverStyle.STRICT)

internal fun parseActualInput(value: String, zone: ZoneId): Instant? = runCatching {
    val local = LocalDateTime.parse(value.trim(), ACTUAL_INPUT_FORMAT)
    local.atZone(zone).takeIf { it.toLocalDateTime() == local }?.toInstant()
}.getOrNull()

internal fun resolveActualMinute(date: LocalDate, minute: Int, zone: ZoneId): Instant? {
    val local = date.atStartOfDay().plusMinutes(minute.toLong())
    return runCatching { com.timebox.android.data.ReportingTime.resolve(local, zone) }.getOrNull()
}

private fun minuteOfDay(instant: Instant, timezone: String): Int {
    val local = instant.atZone(ZoneId.of(timezone))
    return local.hour * 60 + local.minute
}


/** This state with each loaded page among [dates] edited. */
private inline fun DayUiState.repaint(dates: List<LocalDate>, edit: (Day, LocalDate) -> Day): DayUiState =
    dates.fold(this) { state, date -> state.withPage(date) { page -> page.copy(day = page.day?.let { edit(it, date) }) } }

private inline fun DayUiState.withPage(
    date: LocalDate,
    transform: (DayPageState) -> DayPageState,
): DayUiState = copy(pages = pages + (date to transform(page(date))))
