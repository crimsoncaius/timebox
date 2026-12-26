import { DayViewOptions } from './DayViewOptions'
import { useDayViewPreferences } from './dayViewPreferences'
import { getFocusController } from '../activity/focusController'
import { RecordingPreview } from './RecordingPreview'
import type { ActualBlock, PlannedRecordingResult, TimeBlockPatch } from '../../lib/api'
import { activityDay } from '../activity/activityDay'
import { ReportingDayActuals } from '../activity/ReportingDayActuals'
import { DragDropProvider, type DragMoveEvent, type DragOverEvent, type DragEndEvent } from '@dnd-kit/react'
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { DayCalendarPopover } from '../../components/DayCalendarPopover'
import {
  DayTimeline,
  PLANNED_LANE_DROP_ID,
  READY_TASK_DRAG_TYPE,
} from '../../components/DayTimeline'
import type { UntrackedGap } from '../../components/DayTimelineGaps'
import { Layout } from '../../components/Layout'
import { changedTimes, sameBlockTime, type BlockTimePatch } from '../../components/BlockTimeFieldsRange'
import { TimeBlockInspectorContent } from '../../components/TimeBlockInspectorContent'
import { api, ApiHttpError, type BattleTask, type BlockDraftPlacement, type BlockLane, type DayRead, type TaskType } from '../../lib/api'
import { actualPlacementEnd, nearestBlockStart, NO_NEARBY_BLOCK_SPACE, blockRangeAvailable } from '../../lib/blockPlacement'
import { formatBlockDuration } from '../../lib/duration'
import { captureTimelineCentre, needsElapsedDayView } from '../../lib/dayView'
import { linkedWorkout, useWorkouts, workoutHref } from '../workouts/useWorkouts'
import { ActivityTracking } from '../activity/ActivityTracking'
import { getActivityRepository, type ActivityCorrection } from '../activity/activityRepository'
import { useReadinessCoordinator } from '../readiness/readinessCoordinator'
import { TransientFeedback } from '../../components/TransientFeedback'
import { UndoNotice } from '../../components/UndoNotice'
import { useUndoNotice } from '../../components/useUndoNotice'
import {
  addDaysIso,
  formatTimeRangeGcal12,
  minuteFromPointerYInVisibleLane,
  SLOT_MINUTES,
  TIMELINE_SLOT_HEIGHT_PX,
  DAY_MINUTE_RANGE,
  zonedLocalDateTimeToIso,
} from '../../lib/time'
import { errorMessage } from '../../lib/errors'
import { useDayNavigation } from './dayNavigation'
import { useInspectorDismiss } from './useInspectorDismiss'
import { GoogleCalendar } from '../calendar/GoogleCalendar'
import { PlanningDraftEditor, PlanningDraftList, PlanningTimeEntry } from './PlanningDrafts'
import { ReadyToPlanDrawer } from './ReadyToPlanDrawer'
import { plannerSync } from '../battle-plan/plannerSync'
import { planningTasks } from '../battle-plan/plannerActions'
import { commitPlanningSession, plannedOccupancy, UnconfirmedPlan, type PlanningPlacement, type PlanningSession } from './planningSession'

const toolbarButton = 'inline-flex min-h-8 items-center justify-center gap-1 rounded-md px-2 text-sm whitespace-nowrap hover:bg-surface-container-low focus-visible:outline-2 focus-visible:outline-planned disabled:opacity-50 dark:hover:bg-dark-surface-container pointer-coarse:min-h-10 pointer-coarse:min-w-10'

function formatDisplayDate(isoDate: string): string {
  const [y, m, d] = isoDate.split('-').map(Number)
  if (!y || !m || !d) return isoDate
  const dt = new Date(Date.UTC(y, m - 1, d))
  return dt.toLocaleDateString(undefined, {
    weekday: 'long',
    month: 'long',
    day: 'numeric',
    year: 'numeric',
    timeZone: 'UTC',
  })
}

function confirmDiscardUnsaved(): boolean {
  return window.confirm('Discard unsaved changes?')
}

/** Convert a Day-lane minute, including 24:00, into a valid local date-time input. */
function localDateTimeAtMinute(date: string, minute: number): string {
  const dayOffset = Math.floor(minute / (24 * 60))
  const minuteOfDay = minute - dayOffset * 24 * 60
  const hour = String(Math.floor(minuteOfDay / 60)).padStart(2, '0')
  const minutePart = String(minuteOfDay % 60).padStart(2, '0')
  return `${addDaysIso(date, dayOffset)}T${hour}:${minutePart}`
}

export function TodayPage() {
  const { preferences: dayView, change: changeDayView, storageError } = useDayViewPreferences()
  const trackingVisible = dayView.tracking
  const [viewOpen, setViewOpen] = useState(false)
  const closeView = useCallback(() => setViewOpen(false), [])
  const [timelineZoom, setTimelineZoom] = useState(1)
  const readiness = useReadinessCoordinator()
  const { date } = useParams<{ date: string }>()
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const { snapshot: workouts } = useWorkouts()
  const sync = useSyncExternalStore(plannerSync?.subscribe ?? (() => () => {}), plannerSync?.current ?? (() => undefined))
  const cache = sync?.data?.days?.find(d => d.date === date)
  const [remoteDay, storeDay] = useState<DayRead | null>(null)
  const storedDay = cache ?? remoteDay
  const activityRepository = useMemo(() => getActivityRepository(), [])
  const activityState = useSyncExternalStore(activityRepository.subscribe, activityRepository.getSnapshot)
  const day = useMemo(() => date && activityState.snapshot
    ? activityDay(date, activityState.snapshot, storedDay, activityRepository.now())
    : storedDay?.date === date ? storedDay : null, [date, activityState.snapshot, storedDay, activityRepository])
  const [remoteTypes, setTaskTypes] = useState<TaskType[]>([])
  const [storedBattleTasks, setBattleTasks] = useState<BattleTask[]>([])
  const taskTypes = cache && sync?.data ? sync.data.task_types : remoteTypes
  const cachedTasks = useMemo(() => cache && sync?.data ? planningTasks(sync.data,cache.date) : null,[cache,sync?.data])
  useLayoutEffect(() => { if (cachedTasks) readiness.observeTasks(cachedTasks) },[readiness,cachedTasks])
  const battleTasks = readiness.projectTasks(cachedTasks ?? storedBattleTasks)
  const ingestBattleTasks = useCallback((items: BattleTask[]) => {
    readiness.observeTasks(items)
    setBattleTasks(items)
  }, [readiness])
  const [planningTaskId, setPlanningTaskId] = useState<number | null>(null)
  const [planSession, setPlanSession] = useState<PlanningSession | null>(null)
  const [editingPlanTaskId, setEditingPlanTaskId] = useState<number | null>(null)
  const [readyTasksError, setReadyTasksError] = useState<string | null>(null)
  const planMode = planSession != null
  const planSaving = !!(planSession?.saving || planSession?.unconfirmed)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const { notice, offer, dismiss } = useUndoNotice()
  const [dayNotice, setDayNotice] = useState<string | { recordedPlanId: number } | null>(null)
  const recordingOperation = useRef(0)
  const currentDate = useRef(date)
  useLayoutEffect(() => { currentDate.current = date }, [date])
  const latestLoad = useRef(0)
  const setDay = useCallback((next: DayRead) => {
    if (next.date === currentDate.current) storeDay(next)
  }, [])
  useEffect(() => { dismiss() }, [date, dismiss])
  useEffect(() => {
    const close = () => dismiss()
    window.addEventListener('timebox:focus-open', close)
    return () => window.removeEventListener('timebox:focus-open', close)
  }, [dismiss])
  const [recordPreview, setRecordPreview] = useState<{ blockId: number; result: PlannedRecordingResult } | null>(null)
  const allBattleTasks = useMemo(
    () => battleTasks.flatMap((task) => [task, ...(task.session_tasks ?? [])]),
    [battleTasks],
  )
  const [selection, setSelectedBlockRef] = useState<{ id: number; lane: BlockLane; draftId?: number } | null>(null)
  const selectedBlockRef = useMemo(() => selection && selection.lane === 'planned' && sync?.ids[selection.id]
    ? {...selection,id:sync.ids[selection.id]} : selection,[selection,sync?.ids])
  const selectedBlockId = selectedBlockRef?.id ?? null
  // A draft owns one editor through time changes, creation and local ID reconciliation.
  const nextDraftId = useRef(0)
  const [draft, setDraft] = useState<(BlockDraftPlacement & Partial<Pick<UntrackedGap, 'start_at' | 'end_at'>> & { draftId: number }) | null>(null)
  const [inspectorDirty, setInspectorDirty] = useState(false)
  const [inspectorBusy, setInspectorBusy] = useState(false)
  const [inspectorIsRail, setInspectorIsRail] = useState(() => window.matchMedia?.('(min-width: 1280px)').matches ?? true)
  useEffect(() => {
    const media = window.matchMedia?.('(min-width: 1280px)')
    if (!media) return
    const onChange = (event: MediaQueryListEvent) => setInspectorIsRail(event.matches)
    media.addEventListener('change', onChange)
    return () => media.removeEventListener('change', onChange)
  }, [])
  const [blockDragActive, setBlockDragActive] = useState(false)
  const timelineRef = useRef<HTMLDivElement>(null)
  const inspectorRef = useRef<HTMLElement>(null)
  const observeToolbar = useCallback((toolbar: HTMLElement | null) => {
    const workspace = toolbar?.parentElement
    if (!toolbar || !workspace || typeof ResizeObserver === 'undefined') return
    const update = () => workspace.style.setProperty('--day-toolbar-height', `${toolbar.offsetHeight}px`)
    const observer = new ResizeObserver(update)
    observer.observe(toolbar)
    update()
    return () => {
      observer.disconnect()
      workspace.style.removeProperty('--day-toolbar-height')
    }
  }, [])
  const resetTimelineZoom = () => {
    const restoreCentre = captureTimelineCentre(timelineRef.current)
    setTimelineZoom(1)
    requestAnimationFrame(restoreCentre)
  }
  const [scrollToNowRequest, setScrollToNowRequest] = useState(0)
  const draftCommitInFlightRef = useRef(false)
  const planningTaskInFlightRef = useRef(false)
  const planningAttempt = useRef(0)
  const [planningTaskBusyId, setPlanningTaskBusyId] = useState<number | null>(null)
  const [readyTaskDragging, setReadyTaskDragging] = useState(false)
  const [readyDropCandidate, setReadyDropCandidate] = useState<{ taskId: number; start: number } | null>(null)
  const readyDropPreview = useMemo(() => {
    if (!day || !readyDropCandidate) return null
    const range = DAY_MINUTE_RANGE
    const occupied = plannedOccupancy(day, planSession?.placements ?? [])
    const start = nearestBlockStart(draft?.lane === 'planned' ? [...occupied, draft] : occupied,
      readyDropCandidate.start, SLOT_MINUTES, range.start, range.end)
    return { taskId: readyDropCandidate.taskId, start }
  }, [day, draft, planSession?.placements, readyDropCandidate])
  const readyDropPreviewRef = useRef(readyDropPreview)
  useLayoutEffect(() => { readyDropPreviewRef.current = readyDropPreview }, [readyDropPreview])

  const [planningSaves, setPlanningSaves] = useState(0)
  const planningActive = planMode || allBattleTasks.some((task) => task.id === planningTaskId)
    || draft?.lane === 'planned'
    || (selectedBlockRef?.lane === 'planned' && inspectorDirty)
    || blockDragActive || readyTaskDragging || planningTaskBusyId != null || planningSaves > 0
  const planningTaskSchedulable = planningTaskId == null || readiness.isSchedulable(planningTaskId)
  const draftTaskId = draft?.task_id ?? null
  const draftTaskSchedulable = draftTaskId == null || readiness.isSchedulable(draftTaskId)

  useEffect(() => {
    if (!planningTaskSchedulable) setPlanningTaskId(null)
    if (!draftTaskSchedulable) {
      setDraft(null)
      setInspectorDirty(false)
    }
  }, [draftTaskSchedulable, planningTaskSchedulable])

  useLayoutEffect(() => {
    getFocusController().setPlanning(planningActive)
  }, [planningActive])
  useLayoutEffect(() => () => getFocusController().setPlanning(false), [])

  const load = useCallback(async () => {
    if (!date) return
    if (plannerSync?.day(date)) { setLoading(false); setReadyTasksError(null); return }
    const request = ++latestLoad.current
    setLoading(true)
    setError(null)
    try {
      const [d, tt, battle] = await Promise.all([
        api.getDay(date),
        api.listTaskTypes(),
        api.listBattleTasks('active', date).then(reply => ({ items: reply.items, error: null }))
          .catch(cause => ({ items: [], error: errorMessage(cause, 'Unable to load Ready to Plan tasks') })),
      ])
      if (request !== latestLoad.current || date !== currentDate.current) return
      setDay(d)
      setTaskTypes(tt)
      ingestBattleTasks(battle.items)
      setReadyTasksError(battle.error)
    } catch (e) {
      if (request !== latestLoad.current || date !== currentDate.current) return
      setError(errorMessage(e, 'Failed to load day'))
    } finally {
      if (request === latestLoad.current && date === currentDate.current) setLoading(false)
    }
  }, [date, ingestBattleTasks, setDay])

  useEffect(() => {
    void load()
    return () => { latestLoad.current += 1 }
  }, [load])

  useEffect(() => {
    const changed = () => { void load(); void activityRepository.refresh() }
    window.addEventListener('timebox:focus-task-changed', changed)
    return () => window.removeEventListener('timebox:focus-task-changed', changed)
  }, [load, activityRepository])


  const landedBlock = useRef<URLSearchParams | null>(null)
  useEffect(() => {
    setDayNotice(null)
    landedBlock.current = null
    setSelectedBlockRef(null)
    setDraft(null)
    setInspectorDirty(false)
  }, [date])

  const selectedActual = selectedBlockRef?.lane === 'actual'
    ? day?.actual_blocks.find(p => p.actual_block.id === selectedBlockRef.id) : undefined
  const selectedBlock = useMemo(() => {
    if (!selectedBlockRef || !day) return null
    if (selectedBlockRef.lane === 'planned') {
      return day.time_blocks.find((block) => block.id === selectedBlockRef.id && block.lane === 'planned') ?? null
    }
    if (!selectedActual) return null
    return {
      ...selectedActual.actual_block,
      lane: 'actual' as const,
      start_minute: selectedActual.start_minute,
      end_minute: selectedActual.end_minute,
    }
  }, [day, selectedBlockRef, selectedActual])

  // Keep the editor mounted if a refresh removes a recording with an unsaved draft.
  const [editedActual, setEditedActual] = useState<ActualBlock>()
  const onInspectorDirtyChange = useCallback((dirty: boolean) => {
    setInspectorDirty(dirty)
    if (!dirty) setEditedActual(undefined)
    else if (selectedActual?.actual_block.end_at) setEditedActual(selectedActual.actual_block)
  }, [selectedActual])
  const unavailableActual = inspectorDirty && !selectedBlock && selectedBlockRef?.lane === 'actual'
    && editedActual?.id === selectedBlockRef.id ? editedActual : undefined
  const inspectorTarget = selectedBlock ?? (unavailableActual ? selectedBlockRef : null)

  const selectedWorkout = selectedBlock?.lane === 'actual' ? linkedWorkout(workouts, selectedBlock.id) : undefined
  const inspectorOpen = inspectorTarget != null || draft != null
  useEffect(() => {
    if (inspectorOpen && !inspectorIsRail) inspectorRef.current?.focus({ preventScroll: true })
  }, [inspectorIsRail, inspectorOpen])

  useEffect(() => {
    if (selectedBlockRef && day && !inspectorTarget) setSelectedBlockRef(null)
  }, [day, selectedBlockRef, inspectorTarget])


  useEffect(() => {
    if (!day || planMode || landedBlock.current === searchParams) return
    const requestedId = Number(searchParams.get('block'))
    if (!Number.isInteger(requestedId)) return
    const planned = day.time_blocks.find((block) => block.id === requestedId)
    const actual = day.actual_blocks.find((projection) => projection.actual_block.id === requestedId)
    if (!planned && !actual) return
    landedBlock.current = searchParams
    setDraft(null)
    if (planned) setSelectedBlockRef({ id: planned.id, lane: planned.lane })
    else if (actual) setSelectedBlockRef({ id: actual.actual_block.id, lane: 'actual' })
    requestAnimationFrame(() => {
      document.querySelector<HTMLElement>(`[data-block-id="${requestedId}"]`)?.scrollIntoView({
        block: 'center',
        behavior: 'smooth',
      })
    })
  }, [day, planMode, searchParams])

  const tryDiscardIfNeeded = useCallback(() => {
    if (inspectorBusy) return false
    if (!inspectorDirty) return true
    return confirmDiscardUnsaved()
  }, [inspectorDirty, inspectorBusy])

  const navigationGuard = useDayNavigation(tryDiscardIfNeeded, inspectorDirty || inspectorBusy)

  const tryClosePanel = useCallback(() => {
    if (!tryDiscardIfNeeded()) return
    setSelectedBlockRef(null)
    setDraft(null)
    setInspectorDirty(false)
  }, [tryDiscardIfNeeded])

  const planReadyTaskAt = useCallback(
    async (taskId: number, startMinute: number, previewed = false) => {
      if (!date || !day || planningTaskInFlightRef.current || planSaving) return
      const task = allBattleTasks.find((item) => item.id === taskId && readiness.isSchedulable(item.id))
      if (!task || planSession?.placements.some(item => item.task.id === taskId)) {
        if (planSession) setError('That task is unavailable to plan.')
        return
      }

      const { start: visibleStart, end: visibleEnd } = DAY_MINUTE_RANGE
      const saved = plannedOccupancy(day, planSession?.placements ?? [])
      const occupied = draft?.lane === 'planned' ? [...saved, draft] : saved
      const start = previewed ? startMinute
        : nearestBlockStart(occupied, startMinute, SLOT_MINUTES, visibleStart, visibleEnd)
      if (start === null) { setError(NO_NEARBY_BLOCK_SPACE); return }
      const end = start + SLOT_MINUTES
      if (!blockRangeAvailable(occupied, start, end, visibleStart, visibleEnd)) {
        setError('That time is no longer available')
        void api.getDay(date).then(setDay).catch(() => {})
        return
      }

      if (planSession) {
        const placement = { date, task, start_minute: start, end_minute: end }
        setPlanSession(current => current && { ...current, error: null, placements: [...current.placements, placement] })
        setPlanningTaskId(null)
        setError(null)
        if (!previewed) requestAnimationFrame(() => {
          timelineRef.current?.querySelector(`[data-planning-draft="${task.id}"]`)?.scrollIntoView({ block: 'nearest' })
        })
        return
      }

      planningTaskInFlightRef.current = true
      setPlanningTaskBusyId(task.id)
      setError(null)
      try {
        const next = await createPlanned(date, {
          lane: 'planned',
          task_id: task.id,
          start_minute: start,
          end_minute: end,
        })
        setDay(next)
        if (!previewed) {
          const created = next.time_blocks.find(b => b.lane === 'planned' && b.task_id === task.id && b.start_minute === start)
          requestAnimationFrame(() => {
            if (created) document.querySelector<HTMLElement>(`[data-block-id="${created.id}"]`)?.scrollIntoView({ block: 'nearest' })
          })
        }
        readiness.observeTasks([{ ...task, ready_to_plan: false }])
        setPlanningTaskId(null)
        setDraft(null)
        setSelectedBlockRef(null)
        setBattleTasks((items) =>
          items.map((item) => ({
            ...item,
            ready_to_plan: item.id === task.id ? false : item.ready_to_plan,
            session_tasks: item.session_tasks?.map((session) => ({
              ...session,
              ready_to_plan: session.id === task.id ? false : session.ready_to_plan,
            })),
          })),
        )
        const refreshed = plannerSync?.day(date) ? null : await api.listBattleTasks('active', date).catch(() => null)
        if (refreshed && date === currentDate.current) {
          ingestBattleTasks(refreshed.items)
        }
      } catch (e) {
        setError(errorMessage(e, 'Failed to plan task'))
        void api.getDay(date).then(setDay).catch(() => {})
      } finally {
        planningTaskInFlightRef.current = false
        setPlanningTaskBusyId(null)
      }
    },
    [setDay, allBattleTasks, date, day, draft, ingestBattleTasks, planSaving, planSession, readiness],
  )

  const onLaneSlotClick = useCallback(
    (lane: BlockLane, startMin: number, endMin: number) => {
      if (!tryDiscardIfNeeded()) return
      const planningTask = allBattleTasks.find((task) => task.id === planningTaskId)
      if (lane === 'planned' && planningTask) {
        void planReadyTaskAt(planningTask.id, startMin)
        return
      }
      if (planMode) return
      if (day) {
        if (lane === 'actual' && day.date > day.meta.today) {
          setError('Actual time cannot be recorded in the future')
          return
        }
        const range = DAY_MINUTE_RANGE
        const occupied = lane === 'planned' ? plannedOccupancy(day, []) : day.actual_blocks
        const resolved = nearestBlockStart(occupied,
          startMin, SLOT_MINUTES, range.start, lane === 'actual' ? actualPlacementEnd(day) : range.end)
        if (resolved === null) { setError(NO_NEARBY_BLOCK_SPACE); return }
        startMin = resolved
        endMin = resolved + SLOT_MINUTES
      }
      setError(null)
      setDraft({
        draftId: ++nextDraftId.current,
        lane,
        start_minute: startMin,
        end_minute: endMin,
        task_id: lane === 'planned' ? planningTask?.id ?? null : null,
        task_type_id: lane === 'planned' ? planningTask?.task_type_id ?? null : null,
      })
      setSelectedBlockRef(null)
      requestAnimationFrame(() => document.querySelector<HTMLElement>('[data-draft-block]')?.scrollIntoView({ block: 'nearest' }))
    },
    [day, allBattleTasks, planMode, planReadyTaskAt, planningTaskId, tryDiscardIfNeeded],
  )

  const onReadyTaskDragPosition = useCallback((event: DragMoveEvent | DragOverEvent) => {
    const { source, position } = event.operation
    if (source?.type !== READY_TASK_DRAG_TYPE || !day) return
    const lane = timelineRef.current?.querySelector<HTMLElement>('[data-day-lane="planned"]')
    if (!lane) return
    const rect = lane.getBoundingClientRect()
    const pointer = position.current
    if (pointer.x < rect.left || pointer.x > rect.right || pointer.y < rect.top || pointer.y > rect.bottom) {
      setReadyDropCandidate(null)
      return
    }
    const range = DAY_MINUTE_RANGE
    setReadyDropCandidate({ taskId: Number(source.data.taskId), start: minuteFromPointerYInVisibleLane(
      pointer.y - rect.top, range.start, range.end, Number(lane.getAttribute('data-slot-height')) || TIMELINE_SLOT_HEIGHT_PX,
    ) })
  }, [day])

  const onReadyTaskDragEnd = useCallback((event: DragEndEvent) => {
    setReadyTaskDragging(false)
    setReadyDropCandidate(null)
    const { source, target, position } = event.operation
    if (event.canceled || source?.type !== READY_TASK_DRAG_TYPE || target?.id !== PLANNED_LANE_DROP_ID) return
    const preview = readyDropPreviewRef.current
    const rect = target.element?.getBoundingClientRect()
    if (!rect || position.current.x < rect.left || position.current.x > rect.right
      || position.current.y < rect.top || position.current.y > rect.bottom) return
    if (!preview || preview.taskId !== Number(source.data.taskId)) return
    if (!tryDiscardIfNeeded()) return
    if (preview.start === null) { setError(NO_NEARBY_BLOCK_SPACE); return }
    void planReadyTaskAt(preview.taskId, preview.start, true)
  }, [planReadyTaskAt, tryDiscardIfNeeded])

  const onDraftTimeChange = useCallback((startMin: number, endMin: number) => {
    setDraft(d => d && {
      ...d, start_minute: startMin, end_minute: endMin,
      start_at: startMin === d.start_minute ? d.start_at : undefined,
      end_at: endMin === d.end_minute ? d.end_at : undefined,
    })
  }, [])

  const onLogGap = (gap: UntrackedGap) => {
    if (!tryDiscardIfNeeded()) return
    setError(null)
    setInspectorDirty(false)
    setSelectedBlockRef(null)
    setDraft({ draftId: ++nextDraftId.current, lane: 'actual', ...gap })
    requestAnimationFrame(() => inspectorRef.current?.focus({ preventScroll: true }))
  }

  const selectReadyTask = useCallback((taskId: number | null) => {
    if (draft?.lane !== 'planned' && !tryDiscardIfNeeded()) return
    setPlanningTaskId(taskId)
    setDraft((current) => {
      if (current?.lane !== 'planned') return null
      if (taskId == null) return current
      const task = allBattleTasks.find((item) => item.id === taskId)
      return task ? { ...current, task_id: task.id, task_type_id: task.task_type_id } : current
    })
    setSelectedBlockRef(null)
  }, [allBattleTasks, draft?.lane, tryDiscardIfNeeded])

  useInspectorDismiss(draft != null || selectedBlockId != null, timelineRef, tryClosePanel)

  const commitDraft = useCallback(
    async (payload: ActivityCorrection & { name: string | null; note: string | null }) => {
      if (!date || !draft || !day || draftCommitInFlightRef.current) throw new Error('Wait for the current block to finish saving.')
      draftCommitInFlightRef.current = true
      if (draft.lane === 'planned') setPlanningSaves((count) => count + 1)
      setError(null)
      try {
        if (draft.lane === 'actual') {
          const repo = getActivityRepository()
          if (!await repo.correct('add', null, { ...payload, task_id: draft.task_id ?? null, start_at: payload.start_at ?? draft.start_at ?? zonedLocalDateTimeToIso(localDateTimeAtMinute(date, draft.start_minute), day.meta.timezone), end_at: payload.end_at ?? draft.end_at ?? zonedLocalDateTimeToIso(localDateTimeAtMinute(date, draft.end_minute), day.meta.timezone) })) throw new Error(repo.state.error ?? 'Could not save correction')
          if (date !== currentDate.current || draft.draftId !== nextDraftId.current) return
          setDraft(null); setInspectorDirty(false); return
        }
        const next = await createPlanned(date, {
          lane: 'planned', task_type_path: payload.task_type_path, task_type_id: payload.task_type_id, task_id: draft.task_id ?? null,
          name: payload.name, note: payload.note ?? undefined, start_minute: draft.start_minute, end_minute: draft.end_minute,
        })
        if (date !== currentDate.current || draft.draftId !== nextDraftId.current) return
        setDay(next)
        const known = new Set(day.time_blocks.map(b => b.id))
        const added = next.time_blocks.filter(b => b.lane === 'planned' && !known.has(b.id))
        // A daylight-saving gap can shift the saved time away from the submitted one.
        const created = added.find(b => b.start_minute === draft.start_minute && b.end_minute === draft.end_minute)
          ?? (added.length === 1 ? added[0] : undefined)
        if (!created) throw new Error('Could not find the new block. Check Day before trying again.')
        setDraft(null)
        setSelectedBlockRef({ id: created.id, lane: created.lane, draftId: draft.draftId })
        if (draft.task_id) {
          setPlanningTaskId(null)
          // Refreshing the queue is independent of the already saved block.
          if (!plannerSync?.day(date)) void api.listBattleTasks('active', date).then(reply => {
            if (date === currentDate.current) ingestBattleTasks(reply.items)
          }).catch(() => {})
        }
      } catch (e) {
        setError(errorMessage(e, 'Failed to create block'))
        throw e
      } finally {
        draftCommitInFlightRef.current = false
        if (draft.lane === 'planned') setPlanningSaves((count) => count - 1)
      }
    },
    [setDay, date, day, draft, ingestBattleTasks],
  )

  const patchBlock = useCallback(
    async (
      blockId: number,
      patch: TimeBlockPatch,
      lane: BlockLane,
      source: 'timeline' | 'inspector' = 'timeline',
    ) => {
      if (!date) return
      if (lane === 'planned') setPlanningSaves((count) => count + 1)
      setError(null)
      try {
        if (lane === 'actual') {
          if (!day) return
          const actualPatch: Partial<{
            task_type_id: number
            name: string | null
            note: string | null
            start_at: string
            end_at: string
          }> = {}
          if (patch.task_type_id !== undefined) actualPatch.task_type_id = patch.task_type_id
          if (patch.name !== undefined) actualPatch.name = patch.name
          if (patch.note !== undefined) actualPatch.note = patch.note
          if (patch.start_at != null) actualPatch.start_at = patch.start_at
          if (patch.end_at != null) actualPatch.end_at = patch.end_at
          const projection = day.actual_blocks.find(p => p.actual_block.id === blockId)
          if (!projection) throw new Error('That activity is no longer available')
          const neighbors = day.actual_blocks.filter(p => p.actual_block.id !== blockId)
          // Displayed minutes are lossy: unchanged edges keep their canonical instant,
          // while contact with a neighbor uses that neighbor's exact boundary.
          if (patch.start_minute !== undefined) {
            actualPatch.start_at = patch.start_minute === projection.start_minute
              ? projection.actual_block.start_at
              : neighbors.find(p => p.end_minute === patch.start_minute)?.actual_block.end_at
                ?? zonedLocalDateTimeToIso(localDateTimeAtMinute(date, patch.start_minute), day.meta.timezone)
          }
          if (patch.end_minute !== undefined) {
            actualPatch.end_at = patch.end_minute === projection.end_minute
              ? projection.actual_block.end_at ?? undefined
              : neighbors.find(p => p.start_minute === patch.end_minute)?.actual_block.start_at
                ?? zonedLocalDateTimeToIso(localDateTimeAtMinute(date, patch.end_minute), day.meta.timezone)
          }
          const repo = getActivityRepository()
          const saved = projection.actual_block
          if (!await repo.correct('edit', blockId, actualPatch, {
            guard: snapshot => snapshot.reporting_timezone === day.meta.timezone && snapshot.records.some(row =>
              row.id === blockId && row.start_at === saved.start_at && row.end_at === saved.end_at),
          })) throw new Error(repo.state.error ?? 'Could not save correction')
          return
        }
        if (!day) throw new Error('Reload Day before editing this Planned Block.')
        setDay(await patchPlanned(day, blockId, patch))
      } catch (e) {
        if (lane === 'planned' && e instanceof ApiHttpError && e.status === 409) {
          // Refresh before offering "Use saved times". A still-open editor
          // reports the conflict beside the draft, so avoid a second alert.
          if (plannerSync?.day(date)) plannerSync.retry()
          const latest = await api.getDay(date).catch(() => null)
          if (latest) setDay(latest)
          if (source === 'inspector' && latest?.time_blocks.some(b => b.id === blockId)) throw e
        } else {
          void api.getDay(date).then(setDay).catch(() => {})
        }
        setError(errorMessage(e, 'Failed to update block'))
        throw e
      } finally {
        if (lane === 'planned') setPlanningSaves((count) => count - 1)
      }
    },
    [setDay, date, day],
  )

  const deleteBlock = useCallback(
    async (blockId: number) => {
      if (!date) return
      setError(null)
      try {
        const send = () => api.deleteBlock(date,blockId)
        const next = await (plannerSync?.block(date,blockId,null,send) ?? send())
        setDay(next)
        if (notice?.kind === 'block-time' && notice.targetId === blockId) dismiss(notice.id)
      } catch (e) {
        const msg = errorMessage(e, 'Failed to delete block')
        setError(msg)
        throw e
      }
    },
    [setDay, date, notice, dismiss],
  )

  async function changeActual(blockId: number, patch: ActivityCorrection | null) {
    const record = selectedActual?.actual_block
    if (!day || !record?.end_at || record.id !== blockId) throw new Error('Select an ended Actual Block.')
    setError(null)
    const saved = await activityRepository.correct(patch ? 'edit' : 'delete', blockId, patch ?? {}, {
      expectedRecording: record,
      guard: snapshot => snapshot.reporting_timezone === day.meta.timezone,
    })
    if (!saved) throw new Error(activityRepository.state.error ?? 'Could not save correction')
    if (!patch) setSelectedBlockRef(null)
    setInspectorDirty(false)
  }

  const recordActualAsPlanned = useCallback(
    async (blockId: number, confirmation?: PlannedRecordingResult) => {
      if (!date) return
      const operation = ++recordingOperation.current
      setError(null)
      try {
        const repo = getActivityRepository()
        await repo.refresh()
        if (repo.state.pending || repo.state.error) throw new Error('Sync pending activity before recording this plan.')
        const result = await api.recordActualAsPlanned(blockId, confirmation ? { until: confirmation.end_at, fingerprint: confirmation.fingerprint } : undefined)
        if (operation !== recordingOperation.current || currentDate.current !== date) return
        if (result.status === 'confirmation_required') { setRecordPreview({ blockId, result }); return }
        setRecordPreview(null)
        if (result.undo_token) {
          const token = result.undo_token
          const block = day?.time_blocks.find(item => item.id === blockId)
          const title = block?.name || block?.task?.title ||
            (block?.task_type.name !== 'unspecified' ? block?.task_type.name : null) || 'Planned Block'
          offer({ title, label: `${title} recorded as Actual`, ariaLabel: 'Recording undo', kind: 'recording', targetId: blockId,
            undo: async () => {
              const repo = getActivityRepository()
              await repo.refresh()
              if (repo.state.pending || repo.state.error) throw new Error('Sync pending activity before Undo.')
              await api.undoRecordActualAsPlanned(blockId, token)
              setDayNotice(current => current && typeof current !== 'string' && current.recordedPlanId === blockId ? null : current)
              try {
                await repo.refresh()
                if (currentDate.current === date) setDay(await api.getDay(date))
              } catch (cause) { setError(errorMessage(cause, 'Could not refresh Day after Undo')) }
            },
          })
          setDayNotice(null)
        } else setDayNotice({ recordedPlanId: blockId })
        await getActivityRepository().refresh()
        setDay(await api.getDay(date))
      } catch (e) {
        const msg = errorMessage(e, 'Failed to record Actual as planned')
        if (operation === recordingOperation.current) setError(msg)
        throw e
      }
    },
    [setDay, date, day, offer],
  )


  const createTaskTypePath = useCallback(async (name: string) => {
    setError(null)
    try {
      const created = await api.createTaskType({ name })
      const nextTaskTypes = await api.listTaskTypes()
      setTaskTypes(nextTaskTypes)
      return created
    } catch (e) {
      const msg = errorMessage(e, 'Failed to create task type')
      setError(msg)
      throw e
    }
  }, [])

  const onBlockClick = useCallback(
    (blockId: number, lane: BlockLane): boolean => {
      if (planMode) return false
      if (lane === 'actual' && day?.actual_blocks.some(({ actual_block }) => actual_block.id === blockId && actual_block.end_at == null) && planningActive) return false
      if (!tryDiscardIfNeeded()) return false
      setDraft(null)
      if (lane === 'actual' && day) {
        const actual = day.actual_blocks.find((projection) => projection.actual_block.id === blockId)?.actual_block
        setSelectedBlockRef(actual ? { id: blockId, lane: 'actual' } : null)
        return Boolean(actual)
      }
      setSelectedBlockRef({ id: blockId, lane })
      return true
    },
    [day, planMode, planningActive, tryDiscardIfNeeded],
  )

  if (!date) {
    return (
      <Layout>
        <p className="text-error">Missing date in URL.</p>
      </Layout>
    )
  }

  if (loading && !cache && remoteDay?.date !== date) {
    return (
      <Layout>
        <p className="text-on-surface-variant">Loading…</p>
      </Layout>
    )
  }

  if (!day) {
    return (
      <Layout>
        <ActivityTracking controlsVisible={trackingVisible} taskTypes={taskTypes} onChanged={() => {}} />
        <p className="text-error">{error ?? 'Failed to load day.'}</p>
      </Layout>
    )
  }

  const hasBlockLanding = searchParams.has('block')
  const pickDay = (iso: string) => {
    if (planSaving) return
    if (iso === day.date) {
      if (iso === day.meta.today) setScrollToNowRequest((n) => n + 1)
      return
    }
    if (!navigationGuard && !tryDiscardIfNeeded()) return
    navigate(`/day/${iso}`)
  }

  const beginPlanning = () => {
    if (!tryDiscardIfNeeded() || planningTaskInFlightRef.current || planningSaves > 0 || blockDragActive || readyTaskDragging) return
    setDraft(null)
    setSelectedBlockRef(null)
    setInspectorDirty(false)
    setPlanningTaskId(null)
    setEditingPlanTaskId(null)
    setError(null)
    setPlanSession({ placements: [], saving: false, error: null })
  }

  const cancelPlanning = () => {
    if (planningTaskInFlightRef.current) return
    planningAttempt.current += 1
    setPlanSession(null)
    setEditingPlanTaskId(null)
    setPlanningTaskId(null)
    setError(null)
  }

  const savePlanning = async () => {
    if (!planSession?.placements.length || planningTaskInFlightRef.current) return
    const unavailable = planSession.placements.find(({ task }) => !readiness.isSchedulable(task.id))
    if (unavailable && !planSession.unconfirmed) {
      setPlanSession({ ...planSession, error: `${unavailable.task.title} is unavailable to plan. Remove its draft or review it in Tasks.` })
      return
    }
    const attempt = ++planningAttempt.current
    planningTaskInFlightRef.current = true
    setPlanSession({ ...planSession, saving: true, error: null })
    setError(null)
    try {
      const { days, remaining } = await commitPlanningSession(planSession.placements, planSession.unconfirmed)
      for (const updated of days) setDay(updated)
      if (remaining?.length) {
        setPlanSession({ placements: remaining, saving: false,
          error: 'These drafts were not found on the saved days. Review them before saving again.' })
        return
      }
      readiness.observeTasks(planSession.placements.map(({ task }) => ({ ...readiness.projectTask(task), ready_to_plan: false })))
      setPlanSession(null)
      setPlanningTaskId(null)
      const count = planSession.placements.length
      setDayNotice(`${count} ${count === 1 ? 'plan' : 'plans'} saved`)
      const shownDate = currentDate.current
      const queueLoad = latestLoad.current
      if (shownDate && !plannerSync?.day(shownDate)) {
        void api.listBattleTasks('active', shownDate).then(reply => {
          if (currentDate.current !== shownDate || latestLoad.current !== queueLoad) return
          ingestBattleTasks(reply.items)
          setReadyTasksError(null)
        }).catch(() => {})
      }
    } catch (cause) {
      const unconfirmed = cause instanceof UnconfirmedPlan
      setPlanSession({ ...planSession, saving: false, unconfirmed, error: errorMessage(cause, 'Could not save planning drafts') })
      if (unconfirmed) return
      if (currentDate.current) void api.getDay(currentDate.current).then(updated => {
        if (planningAttempt.current === attempt) setDay(updated)
      }).catch(() => {})
    } finally {
      planningTaskInFlightRef.current = false
    }
  }

  const editPlanningDraft = (placement: PlanningPlacement) => {
    if (planSaving) return
    setEditingPlanTaskId(placement.task.id)
    if (placement.date !== date) pickDay(placement.date)
  }

  const updatePlanningDraft = (placement: PlanningPlacement, start: number, end: number) => {
    const { start: dayStart, end: dayEnd } = DAY_MINUTE_RANGE
    const occupied = plannedOccupancy(day, planSession?.placements ?? [], placement.task.id)
    if (!blockRangeAvailable(occupied, start, end, dayStart, dayEnd, 1)) return 'That time overlaps another plan.'
    setPlanSession(current => current && { ...current, error: null, placements: current.placements.map(item => (
      item.task.id === placement.task.id ? { ...item, start_minute: start, end_minute: end } : item
    )) })
    setError(null)
    return null
  }

  const removePlanningDraft = (taskId: number) => {
    setPlanSession(current => current && { ...current, error: null, placements: current.placements.filter(item => item.task.id !== taskId) })
    setEditingPlanTaskId(null)
    setError(null)
  }

  const selectedPlanId = selectedBlock?.lane === 'planned' && activityState.snapshot ? selectedBlock.id : null
  const currentActivity = activityState.snapshot?.current
  const inspectorSharedProps = {
    tracking: selectedPlanId != null && currentActivity?.planned_block_id === selectedPlanId,
    onStartTracking: selectedPlanId != null ? async () => {
      await activityRepository.refresh()
      const selectedPlan = activityRepository.getSnapshot().snapshot?.plans?.find(plan => plan.id === selectedPlanId)
      if (!selectedPlan) throw new Error('This plan is unavailable. Refresh Day before tracking.')
      if (!await activityRepository.adoptPlan(selectedPlan, currentActivity?.id ?? null)) {
        throw new Error(activityRepository.getSnapshot().error || 'Could not start tracking. Check the current activity.')
      }
    } : undefined,
    recordings: activityState.snapshot?.records,
    onOpenActual: (id: number, startDate: string) => {
      if (!day.actual_blocks.some(p => p.actual_block.id === id) && startDate !== day.date) {
        if (!navigationGuard && !tryDiscardIfNeeded()) return
        navigate(`/day/${startDate}?block=${id}`)
        return
      }
      if (!tryDiscardIfNeeded()) return
      setSelectedBlockRef({ id, lane: 'actual' })
      setInspectorDirty(false)
    },
    day,
    taskTypes,
    onClose: tryClosePanel,
    onTimeUndo: (before: BlockTimePatch | null) => {
      if (!before || !selectedBlock) {
        if (notice?.kind === 'block-time') dismiss(notice.id)
        return
      }
      const { id } = selectedBlock
      offer({ kind: 'block-time', targetId: id, title: 'time change', label: 'Times saved',
        ariaLabel: 'Time change undo', undo: async () => {
          const latest = await api.getDay(date)
          const current = latest.time_blocks.find(b => b.id === id && b.lane === 'planned')
          if (!current || current.google_calendar || latest.meta.timezone !== day.meta.timezone ||
              !sameBlockTime(selectedBlock, current)) {
            throw new Error('The saved times changed. Review the latest times before editing.')
          }
          setDay(await patchPlanned(latest, id, changedTimes(before, current)))
        } })
    },
    onSave: (patch: ActivityCorrection) => {
      if (!selectedBlock) return Promise.resolve()
      return selectedBlock.lane === 'actual'
        ? changeActual(selectedBlock.id, patch)
        : patchBlock(selectedBlock.id, patch, 'planned', 'inspector')
    },
    onCreateFromDraft: commitDraft,
    onDelete: () => {
      if (!selectedBlock) return Promise.resolve()
      return selectedBlock.lane === 'actual'
        ? changeActual(selectedBlock.id, null)
        : deleteBlock(selectedBlock.id)
    },
    onRecordActualAsPlanned:
      selectedBlock?.lane === 'planned'
        ? () => selectedBlock ? recordActualAsPlanned(selectedBlock.id) : Promise.resolve()
        : undefined,
    onCreateTaskTypePath: createTaskTypePath,
    onDirtyChange: onInspectorDirtyChange,
    onBusyChange: setInspectorBusy,
    onCalendarChanged: (message?: string) => {
      if (message) setDayNotice(message)
      void load()
      void activityRepository.refresh()
    },
  }

  const readyTasks = allBattleTasks.filter(task =>
    !task.is_blocked && (task.status === 'open' || task.status === 'in_progress') &&
    !task.archived_at && !task.deleted_at && task.recurrence_kind !== 'quota_parent' &&
    !planSession?.placements.some(item => item.task.id === task.id))
  const planningTask = readyTasks.find((task) => task.id === planningTaskId) ?? null
  const dayPlanningDrafts = planSession?.placements.filter(placement => placement.date === day.date) ?? []
  const editingPlanningDraft = dayPlanningDrafts.find(placement => placement.task.id === editingPlanTaskId)
  const plannedTotal = formatBlockDuration(day.planned_minutes ?? day.time_blocks.reduce((sum, block) =>
    block.lane === 'planned' ? sum + (block.duration_minutes ?? block.end_minute - block.start_minute) : sum, 0))
  const actualTotal = formatBlockDuration(day.actual_minutes ?? day.actual_blocks.reduce((sum, block) =>
    sum + (block.duration_minutes ?? block.end_minute - block.start_minute), 0))
  const shortDate = new Date(`${day.date}T12:00:00Z`).toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric', timeZone: 'UTC' })
  const planUnavailable = inspectorBusy || planningTaskBusyId != null || planningSaves > 0 || blockDragActive || readyTaskDragging
  const openTracking = () => {
    changeDayView('tracking', true)
    closeView()
    requestAnimationFrame(() => document.querySelector('[aria-label="Activity tracking"]')?.scrollIntoView({ block: 'center' }))
  }
  const readyDrawer = <ReadyToPlanDrawer
    tasks={readyTasks}
    selectedTaskId={planningTaskId}
    dragInstance={inspectorIsRail ? 'desktop' : 'mobile'}
    busyTaskId={planningTaskBusyId}
    disabled={planSaving || inspectorBusy}
    startCollapsed={!inspectorIsRail}
    onSelect={selectReadyTask}
  />

  return (
    <Layout mainClassName="w-full max-w-none bg-transparent px-2 pb-3 sm:px-4 lg:px-6">
      <DragDropProvider onDragStart={(event) => { if (event.operation.source?.type === READY_TASK_DRAG_TYPE) setReadyTaskDragging(true) }} onDragMove={onReadyTaskDragPosition} onDragOver={onReadyTaskDragPosition} onDragEnd={onReadyTaskDragEnd}>
        <span data-testid="day-date" className="sr-only">
          {day.date}
        </span>
        <section ref={observeToolbar} data-day-toolbar className="sticky top-[var(--app-header-height,52px)] z-40 rounded-t-lg border border-outline-variant/30 bg-surface dark:border-dark-surface-container dark:bg-[#151413]">
          <div className="flex min-h-11 min-w-0 items-center gap-2 px-2 sm:px-3" data-testid="day-nav">
            <div className="flex min-w-0 items-center rounded-md border border-outline-variant/40 bg-white dark:border-dark-outline-variant dark:bg-dark-background">
              <button type="button" className={toolbarButton} aria-label="Previous day" disabled={planSaving}
                onClick={() => pickDay(addDaysIso(day.date, -1))}>
                <span aria-hidden className="material-symbols-outlined text-base">chevron_left</span>
              </button>
              <div className="relative flex min-h-8 min-w-0 items-center border-x border-outline-variant/25 px-2 dark:border-dark-outline-variant pointer-coarse:min-h-10" title={`${formatDisplayDate(day.date)} · ${day.meta.timezone}`}>
                <h1 className="pointer-events-none relative z-10 flex min-w-0 items-center gap-0.5 font-headline text-base font-medium tracking-tight min-[390px]:text-xl">
                  <time dateTime={day.date} className="truncate">{shortDate}</time>
                  {dayView.calendar && !planSaving && <span aria-hidden className="material-symbols-outlined text-base text-on-surface-variant max-[360px]:!hidden">expand_more</span>}
                </h1>
                {dayView.calendar && !planSaving && <div className="absolute inset-0 [&>div]:size-full">
                  <DayCalendarPopover value={day.date} todayIso={day.meta.today} onSelect={pickDay} iconOnly portal
                    triggerClassName={`${toolbarButton} size-full rounded-none [&>span]:sr-only`} />
                </div>}
              </div>
              <button type="button" className={toolbarButton} aria-label="Next day" disabled={planSaving}
                onClick={() => pickDay(addDaysIso(day.date, 1))}>
                <span aria-hidden className="material-symbols-outlined text-base">chevron_right</span>
              </button>
            </div>
            <div className="hidden sm:flex">
              <button type="button" className={toolbarButton} disabled={planSaving} onClick={() => pickDay(day.meta.today)}>Today</button>
            </div>
            <div role="group" aria-label="Day totals" className="ml-1 hidden items-center gap-3 whitespace-nowrap text-xs tabular-nums text-on-surface-variant md:flex">
              <span className="flex items-center gap-1"><i aria-hidden className="size-2 rounded-[2px] border border-planned bg-planned-surface dark:border-planned-dark dark:bg-accent-dark-tint" />Planned <strong className="font-semibold text-on-surface">{plannedTotal}</strong></span>
              <span className="flex items-center gap-1"><i aria-hidden className="size-2 rounded-[2px] bg-actual dark:bg-actual-dark" />Actual <strong className="font-semibold text-on-surface">{actualTotal}</strong></span>
            </div>
            <div data-day-view className="relative ml-auto shrink-0">
              <button type="button" aria-haspopup="dialog" aria-expanded={viewOpen} aria-controls={viewOpen ? 'day-view-options' : undefined}
                aria-label="View" className={`${toolbarButton} border border-outline-variant/40 dark:border-dark-outline-variant`}
                onClick={() => setViewOpen(open => !open)}>
                <span className="hidden sm:inline">View</span>
                <span aria-hidden className="material-symbols-outlined text-base sm:!hidden">more_horiz</span>
                <span aria-hidden className="material-symbols-outlined text-base max-sm:!hidden">expand_more</span>
              </button>
              {viewOpen && <DayViewOptions id="day-view-options" preferences={dayView} onChange={changeDayView} zoom={timelineZoom} onZoomChange={setTimelineZoom} onResetZoom={resetTimelineZoom} onClose={closeView} storageError={storageError}>
                <div className="flex flex-wrap gap-x-2 sm:hidden">
                  <button type="button" className={toolbarButton} disabled={planSaving} onClick={() => { closeView(); pickDay(day.meta.today) }}>Today</button>
                  {!planMode && <button type="button" data-plan-mode-control className={toolbarButton} disabled={planUnavailable}
                    onClick={() => { closeView(); beginPlanning() }}>Plan mode</button>}
                </div>
                <p className="py-2 text-xs tabular-nums text-on-surface-variant md:hidden">Planned {plannedTotal} · Actual {actualTotal}</p>
                <p className="py-2 text-xs text-on-surface-variant">Timezone {day.meta.timezone}</p>
                <button type="button" className={toolbarButton} onClick={openTracking}>{activityState.snapshot?.current ? 'Open active tracking' : 'Open Activity Tracking'}</button>
              </DayViewOptions>}
            </div>
            {!planMode && <div className="hidden sm:flex">
              <button type="button" data-plan-mode-control disabled={planUnavailable}
                className="inline-flex min-h-8 items-center rounded-md bg-accent px-3 text-sm font-medium whitespace-nowrap text-on-accent hover:bg-planned/90 disabled:opacity-50 dark:bg-accent-dark dark:text-on-accent-dark pointer-coarse:min-h-10"
                onClick={beginPlanning}>Plan mode</button>
            </div>}
          </div>
          {planSession && <section aria-label="Plan mode" className="mt-2 rounded-xl bg-surface-container-low px-3 py-2">
            <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
              <p role="status" className="text-sm text-on-surface-variant">{planSession.placements.length === 0 ? 'Choose a task' : `${planSession.placements.length} ${planSession.placements.length === 1 ? 'draft' : 'drafts'}`}</p>
              <div className="ml-auto flex items-center gap-2">
                <button type="button" disabled={planSession.saving} className="min-h-10 rounded-lg px-3 text-sm disabled:opacity-50" onClick={cancelPlanning}>Cancel planning</button>
                <button type="button" disabled={planSession.saving || !planSession.placements.length}
                  className="min-h-10 rounded-lg bg-accent px-3 text-sm font-medium text-on-accent disabled:opacity-50 dark:bg-accent-dark dark:text-on-accent-dark"
                  onClick={() => void savePlanning()}>{planSession.saving ? 'Saving plans…' : planSession.unconfirmed ? 'Check save' : 'Save plan'}</button>
              </div>
            </div>
            {planSession.error && <p role="alert" className="mt-1 text-sm text-error dark:text-error-container">{planSession.error}</p>}
          </section>}
          {!inspectorIsRail && readyDrawer}
        </section>

        <div className="flex flex-col border-x border-outline-variant/30 dark:border-dark-surface-container xl:flex-row xl:items-start">
          <div className="min-w-0 flex-1">

            <GoogleCalendar date={day.date} onChanged={() => { void load(); void activityRepository.refresh() }} />
            {!planMode && taskTypes.length === 0 && (
              <div className="mb-6 rounded-xl border border-outline-variant/30 bg-surface-container-low/80 px-4 py-3 text-sm text-on-surface-variant">
                Choose a time in the Planned lane to create your first plan. A Task Type is optional.{' '}
                <button type="button" className="min-h-11 px-2 font-medium text-primary underline" onClick={() => onLaneSlotClick('planned', 8 * 60, 8 * 60 + SLOT_MINUTES)}>Create first plan</button>{' '}
                <Link to="/task-types" className="text-primary underline">
                  Manage Task Types
                </Link>{' '}
              </div>
            )}

            {sync?.issue && <p role="status">{sync.issue} <button onClick={plannerSync?.retry}>Retry</button></p>}
            {sync?.conflicts.length ? <a href="/battle-plan">Review saved changes in Tasks</a> : null}
            {error && (
              <div role="alert" className="mb-6 rounded-xl border border-error-container bg-error-container/20 px-4 py-3 text-sm text-on-error-container">
                {error}
              </div>
            )}

            {dayNotice && !notice ? <TransientFeedback floating title={typeof dayNotice === 'string' ? dayNotice : 'Already recorded'} /> : null}
            {notice && !(inspectorOpen && notice.kind === 'block-time') && <UndoNotice key={notice.id} notice={notice}
              onDismiss={dismiss} onFailure={setError} />}

            {recordPreview && <RecordingPreview plannedBlock={day?.time_blocks.find(block => block.id === recordPreview.blockId && block.lane === 'planned')} preview={recordPreview.result} timezone={day?.meta.timezone ?? 'UTC'} error={error}
              onCancel={() => setRecordPreview(null)} onConfirm={async () => {
                try { await recordActualAsPlanned(recordPreview.blockId, recordPreview.result) } catch { /* Error is shown by the page. */ }
              }} />}

            {planMode && readyTasksError && <div role="alert" className="mb-3 flex flex-wrap items-center gap-2 text-sm text-error dark:text-error-container">
              <span>{readyTasksError}</span>
              <button type="button" disabled={planSaving} className="min-h-10 px-2 underline" onClick={() => void load()}>Retry tasks</button>
            </div>}
            {!!planSession?.placements.length && <PlanningDraftList placements={planSession.placements} saving={planSaving} onEdit={editPlanningDraft} />}
            {editingPlanningDraft && <PlanningDraftEditor key={editingPlanningDraft.task.id} placement={editingPlanningDraft}
              onClose={() => setEditingPlanTaskId(null)}
              onApply={(start, end) => updatePlanningDraft(editingPlanningDraft, start, end)}
              onRemove={() => removePlanningDraft(editingPlanningDraft.task.id)} />}

            {planningTask && planMode && !planSaving ? (
              <PlanningTimeEntry key={planningTask.id} title={planningTask.title} onPlace={minute => onLaneSlotClick('planned', minute, minute + SLOT_MINUTES)} />
            ) : planningTask && !planMode ? (
              <p className="mb-3 rounded-xl bg-primary/8 px-4 py-2.5 text-sm text-on-surface">
                <strong>{planningTask.title}</strong> is selected. Choose a time in the <strong>Planned</strong> lane.
              </p>
            ) : null}

            {readyTaskDragging && readyDropPreview && (
              <div role="status" className="fixed bottom-4 left-1/2 z-80 -translate-x-1/2 rounded-lg bg-surface p-3 shadow-lg">
                {readyDropPreview.start === null ? NO_NEARBY_BLOCK_SPACE
                  : `${formatTimeRangeGcal12(readyDropPreview.start, readyDropPreview.start + SLOT_MINUTES)} · ${formatBlockDuration(SLOT_MINUTES)}`}
              </div>
            )}
            <ActivityTracking controlsVisible={trackingVisible} taskTypes={taskTypes} onChanged={() => {
              void api.getDay(date).then(setDay).catch(() => {})
            }} />
            {needsElapsedDayView(day) && <ReportingDayActuals day={day} onSelect={id => onBlockClick(id, 'actual')} />}
            <section
              className="pb-24"
              data-auto-scroll-to-now={String(!hasBlockLanding || scrollToNowRequest > 0)}
              data-planner-date={storedDay?.date}
            >
              <DayTimeline
                now={activityRepository.now}
                zoom={timelineZoom}
                onZoomChange={setTimelineZoom}
                ref={timelineRef}
                day={needsElapsedDayView(day) ? { ...day, actual_blocks: [] } : day}
                readOnly={planSaving || (draft != null && inspectorBusy)}
                savedBlocksReadOnly={planMode}
                planningDrafts={dayPlanningDrafts.map(({ task, start_minute, end_minute }) => ({ id: task.id, title: task.title, start_minute, end_minute }))}
                onPlanningDraftClick={taskId => setEditingPlanTaskId(taskId)}
                draft={draft}
                placementSelected={planningTask != null && !draft && !planSaving && !readyTaskDragging}
                placementPreview={readyDropPreview?.start != null ? { start: readyDropPreview.start, end: readyDropPreview.start + SLOT_MINUTES } : null}
                onPlacementError={setError}
                selectedBlockId={selectedBlockId}
                selectedBlockLane={selectedBlockRef?.lane}
                onLaneSlotClick={onLaneSlotClick}
                onDraftTimeChange={onDraftTimeChange}
                onLogGap={planMode || blockDragActive || needsElapsedDayView(day) ? undefined : onLogGap}
                onPatchBlock={patchBlock}
                onBlockClick={onBlockClick}
                onBlockDragSessionChange={setBlockDragActive}
                autoScrollToNow={!hasBlockLanding || scrollToNowRequest > 0}
                scrollToNowRequest={scrollToNowRequest}
              />
            </section>
          </div>

          {/* One editor owns the draft across rail/sheet layout changes. */}
          {(inspectorIsRail || inspectorOpen) && <aside
            ref={inspectorRef}
            tabIndex={-1}
            role={inspectorIsRail ? 'complementary' : 'dialog'}
            aria-label={inspectorIsRail ? 'Block details' : draft?.lane === 'actual' ? 'New Actual Block' : inspectorTarget?.lane === 'actual' ? 'Actual Block' : undefined}
            aria-modal={!inspectorIsRail || undefined}
            aria-labelledby={inspectorIsRail || (draft?.lane ?? inspectorTarget?.lane) === 'actual' ? undefined : 'block-panel-title'}
            data-inspector={inspectorIsRail ? 'rail' : 'sheet'}
            hidden={!inspectorIsRail && blockDragActive}
            data-testid="day-inspector-rail"
            className={`${inspectorIsRail
              ? 'sticky top-[calc(var(--app-header-height,52px)+var(--day-toolbar-height,46px))] z-30 w-80 shrink-0 flex-col border-l border-outline-variant/30 dark:border-dark-surface-container'
              : 'fixed inset-x-0 bottom-0 z-80 max-h-[min(80dvh,44rem)] overflow-y-auto rounded-t-xl border border-outline-variant/35 shadow-lg dark:border-dark-outline-variant'} ${inspectorIsRail && inspectorOpen ? 'flex h-[calc(100dvh-var(--app-header-height,52px)-var(--day-toolbar-height,46px))]' : ''} bg-white dark:bg-[#151413]${blockDragActive ? ' pointer-events-none' : ''}`}
          >
            {inspectorOpen && <div className={inspectorIsRail ? 'min-h-0 flex-1 overflow-y-auto' : undefined}>
              {selectedWorkout && <Link className="mx-3 mt-3 inline-block rounded-lg bg-done-tint px-3 py-2 text-sm font-medium text-done dark:bg-done-dark-tint dark:text-done-dark"
                to={workoutHref(selectedWorkout.id)}>Open workout · {selectedWorkout.name}</Link>}
              <TimeBlockInspectorContent
                key={draft?.draftId ?? selection?.draftId ?? `block-${selection?.lane}-${selection?.id}`}
                variant={inspectorIsRail ? 'rail' : 'sheet'}
                block={selectedBlock}
                unavailableActual={unavailableActual}
                draft={draft}
                {...inspectorSharedProps}
              />
            </div>}
            {inspectorIsRail && <div className="shrink-0">{readyDrawer}</div>}
          </aside>}

        </div>
      </DragDropProvider>
    </Layout>
  )
}

function createPlanned(date: string, body: Parameters<typeof api.createBlock>[1]) {
  const send = () => api.createBlock(date,body)
  return plannerSync?.block(date,undefined,body,send) ?? send()
}

function patchPlanned(day: DayRead, blockId: number, patch: TimeBlockPatch) {
  const { date, meta } = day
  const changesTimes = patch.start_minute != null || patch.end_minute != null || patch.start_at != null || patch.end_at != null
  const send = () => {
    if (!changesTimes) return api.patchBlock(date, blockId, patch)
    const block = day.time_blocks.find(b => b.lane === 'planned' && b.id === blockId)
    if (!block?.start_at || !block.end_at) throw new Error('Reload Day before editing this Planned Block.')
    return api.patchBlock(date, blockId, {
      ...patch, expected_times: { timezone: meta.timezone, start_at: block.start_at, end_at: block.end_at },
    })
  }
  return plannerSync?.block(date, blockId, patch, send, changesTimes ? day : undefined) ?? send()
}
