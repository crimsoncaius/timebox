import { DayViewOptions } from './DayViewOptions'
import { useDayViewPreferences } from './dayViewPreferences'
import { getFocusController } from '../activity/focusController'
import { RecordingPreview } from './RecordingPreview'
import type { PlannedRecordingResult } from '../../lib/api'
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
import { TimeBlockInspectorContent } from '../../components/TimeBlockInspectorContent'
import { api, type BattleTask, type BlockDraftPlacement, type BlockLane, type DayRead, type TaskType } from '../../lib/api'
import { actualPlacementEnd, nearestBlockStart, NO_NEARBY_BLOCK_SPACE, blockRangeAvailable } from '../../lib/blockPlacement'
import { formatBlockDuration } from '../../lib/duration'
import { captureTimelineCentre, needsElapsedDayView } from '../../lib/dayView'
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
import { useInspectorDismiss } from './useInspectorDismiss'
import { GoogleCalendar } from '../calendar/GoogleCalendar'
import { multiUser } from '../../lib/plannerSession'
import { PlanningDraftEditor, PlanningDraftList, PlanningTimeEntry } from './PlanningDrafts'
import { commitPlanningSession, plannedOccupancy, type PlanningPlacement, type PlanningSession } from './planningSession'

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
  const [timelineZoom, setTimelineZoom] = useState(1)
  const readiness = useReadinessCoordinator()
  const { date } = useParams<{ date: string }>()
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const [storedDay, storeDay] = useState<DayRead | null>(null)
  const activityRepository = useMemo(() => getActivityRepository(), [])
  const activityState = useSyncExternalStore(activityRepository.subscribe, activityRepository.getSnapshot)
  const day = useMemo(() => date && activityState.snapshot
    ? activityDay(date, activityState.snapshot, storedDay, activityRepository.now())
    : storedDay?.date === date ? storedDay : null, [date, activityState.snapshot, storedDay, activityRepository])
  const [taskTypes, setTaskTypes] = useState<TaskType[]>([])
  const [storedBattleTasks, setBattleTasks] = useState<BattleTask[]>([])
  const battleTasks = readiness.projectTasks(storedBattleTasks)
  const ingestBattleTasks = useCallback((items: BattleTask[]) => {
    readiness.observeTasks(items)
    setBattleTasks(items)
  }, [readiness])
  const [planningTaskId, setPlanningTaskId] = useState<number | null>(null)
  const [planSession, setPlanSession] = useState<PlanningSession | null>(null)
  const [editingPlanTaskId, setEditingPlanTaskId] = useState<number | null>(null)
  const [readyTasksError, setReadyTasksError] = useState<string | null>(null)
  const planMode = planSession != null
  const planSaving = planSession?.saving ?? false
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const { notice, offer, dismiss } = useUndoNotice()
  const [dayNotice, setDayNotice] = useState<string | null>(null)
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
  const [selectedBlockRef, setSelectedBlockRef] = useState<{ id: number; lane: BlockLane } | null>(null)
  const selectedBlockId = selectedBlockRef?.id ?? null
  const [draft, setDraft] = useState<(BlockDraftPlacement & Partial<Pick<UntrackedGap, 'start_at' | 'end_at'>>) | null>(null)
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
  const planningActive = planMode || allBattleTasks.some((task) => task.id === planningTaskId && task.ready_to_plan)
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


  useEffect(() => {
    setSelectedBlockRef(null)
    setDraft(null)
    setInspectorDirty(false)
  }, [date])

  const selectedBlock = useMemo(() => {
    if (!selectedBlockRef || !day) return null
    if (selectedBlockRef.lane === 'planned') {
      return day.time_blocks.find((block) => block.id === selectedBlockRef.id && block.lane === 'planned') ?? null
    }
    const projection = day.actual_blocks.find(({ actual_block }) => actual_block.id === selectedBlockRef.id)
    if (!projection) return null
    return {
      ...projection.actual_block,
      lane: 'actual' as const,
      start_minute: projection.start_minute,
      end_minute: projection.end_minute,
    }
  }, [day, selectedBlockRef])

  useEffect(() => {
    if (!selectedBlockRef || !day) return
    const exists = selectedBlockRef.lane === 'actual'
      ? day.actual_blocks.some(({ actual_block }) => actual_block.id === selectedBlockRef.id)
      : day.time_blocks.some((block) => block.id === selectedBlockRef.id && block.lane === 'planned')
    if (!exists) setSelectedBlockRef(null)
  }, [day, selectedBlockRef])


  useEffect(() => {
    if (!day || planMode) return
    const requestedId = Number(searchParams.get('block'))
    if (!Number.isInteger(requestedId)) return
    const planned = day.time_blocks.find((block) => block.id === requestedId)
    const actual = day.actual_blocks.find((projection) => projection.actual_block.id === requestedId)
    if (!planned && !actual) return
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

  const tryClosePanel = useCallback(() => {
    if (!tryDiscardIfNeeded()) return
    setSelectedBlockRef(null)
    setDraft(null)
    setInspectorDirty(false)
  }, [tryDiscardIfNeeded])

  const planReadyTaskAt = useCallback(
    async (taskId: number, startMinute: number, previewed = false) => {
      if (!date || !day || planningTaskInFlightRef.current || planSaving) return
      const task = allBattleTasks.find((item) => item.id === taskId && item.ready_to_plan && readiness.isSchedulable(item.id))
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
        const next = await api.createBlock(date, {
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
        const refreshed = await api.listBattleTasks('active', date).catch(() => null)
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
        const occupied = lane === 'planned' ? day.time_blocks.filter(b => b.lane === 'planned') : day.actual_blocks
        const resolved = nearestBlockStart(occupied,
          startMin, SLOT_MINUTES, range.start, lane === 'actual' ? actualPlacementEnd(day) : range.end)
        if (resolved === null) { setError(NO_NEARBY_BLOCK_SPACE); return }
        startMin = resolved
        endMin = resolved + SLOT_MINUTES
      }
      setError(null)
      setDraft({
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
    setDraft({ lane: 'actual', ...gap })
    requestAnimationFrame(() => {
      const inspector = inspectorRef.current
      if (!inspector) return
      inspector.focus({ preventScroll: true })
      if (!inspectorIsRail) inspector.scrollIntoView({ block: 'center' })
    })
  }

  const selectReadyTask = useCallback((taskId: number | null) => {
    setPlanningTaskId(taskId)
    setDraft((current) => {
      if (current?.lane !== 'planned') return null
      if (taskId == null) return current
      const task = allBattleTasks.find((item) => item.id === taskId)
      return task ? { ...current, task_id: task.id, task_type_id: task.task_type_id } : current
    })
    setSelectedBlockRef(null)
  }, [allBattleTasks])

  useInspectorDismiss(draft != null || selectedBlockId != null, timelineRef, tryClosePanel)

  const commitDraft = useCallback(
    async (payload: ActivityCorrection & { name: string | null; note: string | null }) => {
      if (!date || !draft || draftCommitInFlightRef.current) return
      draftCommitInFlightRef.current = true
      if (draft.lane === 'planned') setPlanningSaves((count) => count + 1)
      setError(null)
      try {
        if (draft.lane === 'actual') {
          if (!day) return
          const repo = getActivityRepository()
          if (!await repo.correct('add', null, { ...payload, task_id: draft.task_id ?? null, start_at: payload.start_at ?? draft.start_at ?? zonedLocalDateTimeToIso(localDateTimeAtMinute(date, draft.start_minute), day.meta.timezone), end_at: payload.end_at ?? draft.end_at ?? zonedLocalDateTimeToIso(localDateTimeAtMinute(date, draft.end_minute), day.meta.timezone) })) throw new Error(repo.state.error ?? 'Could not save correction')
          setDraft(null); setInspectorDirty(false); return
        }
        const next = await api.createBlock(date, {
          lane: 'planned', task_type_id: payload.task_type_id, task_id: draft.task_id ?? null,
          name: payload.name, note: payload.note ?? undefined, start_minute: draft.start_minute, end_minute: draft.end_minute,
        })
        setDay(next)
        const created = next.time_blocks.find(
          (b) =>
            b.lane === draft.lane &&
            b.start_minute === draft.start_minute &&
            b.end_minute === draft.end_minute &&
            (payload.task_type_id == null || b.task_type_id === payload.task_type_id),
        )
        if (draft.task_id) {
          const refreshed = await api.listBattleTasks('active', date)
          ingestBattleTasks(refreshed.items)
          setPlanningTaskId(null)
        }
        setDraft(null)
        setInspectorDirty(false)
        if (created) setSelectedBlockRef({ id: created.id, lane: created.lane })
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
      patch: {
        task_type_id?: number
        task_id?: number | null
        name?: string | null
        note?: string | null
        start_minute?: number
        end_minute?: number
      },
      lane: BlockLane = 'planned',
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
          if (!await repo.correct('edit', blockId, actualPatch)) throw new Error(repo.state.error ?? 'Could not save correction')
          return
        }
        const next = await api.patchBlock(date, blockId, patch)
        setDay(next)
      } catch (e) {
        const msg = errorMessage(e, 'Failed to update block')
        setError(msg)
        void api.getDay(date).then(setDay).catch(() => {})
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
        const next = await api.deleteBlock(date, blockId)
        setDay(next)
      } catch (e) {
        const msg = errorMessage(e, 'Failed to delete block')
        setError(msg)
        throw e
      }
    },
    [setDay, date],
  )

  const patchActual = useCallback(
    async (blockId: number, patch: ActivityCorrection) => {
      if (!date) return
      setError(null)
      try {
        const repo = getActivityRepository()
        if (!await repo.correct('edit', blockId, patch)) throw new Error(repo.state.error ?? 'Could not save correction')
        setInspectorDirty(false)
      } catch (cause) {
        setError(errorMessage(cause, 'Failed to update Actual block'))
        throw cause
      }
    },
    [date],
  )

  const deleteActual = useCallback(
    async (blockId: number) => {
      if (!date) return
      setError(null)
      try {
        const repo = getActivityRepository()
        if (!await repo.correct('delete', blockId)) throw new Error(repo.state.error ?? 'Could not save correction')
        setSelectedBlockRef(null); setInspectorDirty(false)
      } catch (cause) {
        setError(errorMessage(cause, 'Failed to delete Actual block'))
        throw cause
      }
    },
    [date],
  )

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
              try {
                await repo.refresh()
                if (currentDate.current === date) setDay(await api.getDay(date))
              } catch (cause) { setError(errorMessage(cause, 'Could not refresh Day after Undo')) }
            },
          })
          setDayNotice(null)
        } else setDayNotice('Already recorded')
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

  if (loading) {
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
    if (!tryDiscardIfNeeded()) return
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
    if (unavailable) {
      setPlanSession({ ...planSession, error: `${unavailable.task.title} is unavailable to plan. Remove its draft or make the task Ready to Plan.` })
      return
    }
    const attempt = ++planningAttempt.current
    planningTaskInFlightRef.current = true
    setPlanSession({ ...planSession, saving: true, error: null })
    setError(null)
    try {
      const { days } = await commitPlanningSession(planSession.placements)
      for (const updated of days) setDay(updated)
      readiness.observeTasks(planSession.placements.map(({ task }) => ({ ...readiness.projectTask(task), ready_to_plan: false })))
      setPlanSession(null)
      setPlanningTaskId(null)
      const count = planSession.placements.length
      setDayNotice(`${count} ${count === 1 ? 'plan' : 'plans'} saved`)
      const shownDate = currentDate.current
      const queueLoad = latestLoad.current
      if (shownDate) {
        void api.listBattleTasks('active', shownDate).then(reply => {
          if (currentDate.current !== shownDate || latestLoad.current !== queueLoad) return
          ingestBattleTasks(reply.items)
          setReadyTasksError(null)
        }).catch(() => {})
      }
    } catch (cause) {
      setPlanSession({ ...planSession, saving: false, error: errorMessage(cause, 'Could not save planning drafts') })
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

  const inspectorSharedProps = {
    onOpenActual: (id: number) => { if (!tryDiscardIfNeeded()) return; setSelectedBlockRef({ id, lane: 'actual' }); setInspectorDirty(false) },
    day,
    taskTypes,
    onClose: tryClosePanel,
    onSave: (patch: ActivityCorrection) => {
      if (!selectedBlock) return Promise.resolve()
      return selectedBlock.lane === 'actual'
        ? patchActual(selectedBlock.id, patch)
        : patchBlock(selectedBlock.id, patch)
    },
    onCreateFromDraft: commitDraft,
    onDelete: () => {
      if (!selectedBlock) return Promise.resolve()
      return selectedBlock.lane === 'actual'
        ? deleteActual(selectedBlock.id)
        : deleteBlock(selectedBlock.id)
    },
    onRecordActualAsPlanned:
      selectedBlock?.lane === 'planned'
        ? () => selectedBlock ? recordActualAsPlanned(selectedBlock.id) : Promise.resolve()
        : undefined,
    onCreateTaskTypePath: createTaskTypePath,
    onDirtyChange: setInspectorDirty,
    onBusyChange: setInspectorBusy,
    onCalendarChanged: (message?: string) => {
      if (message) setDayNotice(message)
      void load()
      void activityRepository.refresh()
    },
  }

  const inspectorOpen = selectedBlock != null || draft != null
  const readyTasks = allBattleTasks.filter(task => task.ready_to_plan && !planSession?.placements.some(item => item.task.id === task.id))
  const planningTask = readyTasks.find((task) => task.id === planningTaskId) ?? null
  const dayPlanningDrafts = planSession?.placements.filter(placement => placement.date === day.date) ?? []
  const editingPlanningDraft = dayPlanningDrafts.find(placement => placement.task.id === editingPlanTaskId)

  return (
    <Layout mainClassName="w-full max-w-none bg-transparent px-6 py-6 lg:px-8 xl:px-10 dark:bg-dark-surface">
      <DragDropProvider onDragStart={(event) => { if (event.operation.source?.type === READY_TASK_DRAG_TYPE) setReadyTaskDragging(true) }} onDragMove={onReadyTaskDragPosition} onDragOver={onReadyTaskDragPosition} onDragEnd={onReadyTaskDragEnd}>
      <div className="flex flex-col gap-8 xl:flex-row xl:gap-0 xl:items-stretch">
        <div className="min-w-0 min-h-0 flex-1 xl:pr-4">
          <span data-testid="day-date" className="sr-only">
            {day.date}
          </span>
          <section data-day-toolbar className="sticky top-20 z-40 -mx-1 mb-4 bg-surface px-1 py-2 dark:bg-dark-background lg:top-24">
            <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
              <div>
                <h1 className="font-headline text-2xl font-light leading-tight tracking-tight text-on-surface sm:text-3xl">
                  <time dateTime={day.date} title={formatDisplayDate(day.date)} aria-label={formatDisplayDate(day.date)}>{new Date(`${day.date}T12:00:00Z`).toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric', timeZone: 'UTC' })}</time>
                </h1>
                <p className="font-body text-xs leading-relaxed text-on-surface-variant">
                  Timezone {day.meta.timezone}.
                </p>
              </div>
              <div
                className="flex flex-wrap items-center gap-2"
                data-testid="day-nav"
              >
                <button
                  type="button"
                  className="min-h-11 min-w-11 rounded-full border border-outline-variant/15 px-3 font-headline text-sm text-on-surface transition-colors hover:bg-surface-container-high dark:border-dark-outline-variant dark:text-dark-on-surface dark:hover:bg-dark-surface-container-high"
                  aria-label="Previous day"
                  disabled={planSaving}
                  onClick={() => pickDay(addDaysIso(day.date, -1))}
                >
                  ←<span className="hidden sm:inline"> Prev</span>
                </button>
                {dayView.calendar && <DayCalendarPopover
                  value={day.date}
                  todayIso={day.meta.today}
                  onSelect={pickDay}
                  triggerClassName="inline-flex min-h-11 items-center gap-2 rounded-full bg-surface-container px-3 text-sm text-on-surface dark:bg-dark-surface-container dark:text-dark-on-surface"
                />}
                <button
                  type="button"
                  className="min-h-11 min-w-11 rounded-full border border-outline-variant/15 px-3 font-headline text-sm text-on-surface transition-colors hover:bg-surface-container-high dark:border-dark-outline-variant dark:text-dark-on-surface dark:hover:bg-dark-surface-container-high"
                  aria-label="Next day"
                  disabled={planSaving}
                  onClick={() => pickDay(addDaysIso(day.date, 1))}
                >
                  <span className="hidden sm:inline">Next </span>→
                </button>
                <button type="button" disabled={planSaving} className="min-h-11 rounded-full px-3 text-sm disabled:opacity-50" onClick={() => pickDay(day.meta.today)}>Today</button>
            <button type="button" className="min-h-11 px-3 text-sm text-actual dark:text-actual-dark" onClick={() => {
              changeDayView('tracking', true)
              requestAnimationFrame(() => document.querySelector('[aria-label="Activity tracking"]')?.scrollIntoView({ block: 'center' }))
            }}>{activityState.snapshot?.current ? 'Tracking active' : 'Tracking'}</button>
            <button type="button" className="min-h-11 rounded-full border border-outline-variant/40 px-4 text-sm dark:border-dark-outline-variant" onClick={() => setViewOpen(true)}>View</button>
            {!planMode && <button type="button" data-plan-mode-control disabled={inspectorBusy || planningTaskBusyId != null || planningSaves > 0 || blockDragActive || readyTaskDragging}
              className="min-h-11 rounded-full border border-planned-border px-4 text-sm font-medium text-planned hover:bg-planned-surface disabled:opacity-50"
              onClick={beginPlanning}>Plan mode</button>}
            {!planMode && taskTypes.length === 0 && <button type="button" className="min-h-11 rounded-full bg-primary px-3 text-sm text-on-primary" onClick={() => onLaneSlotClick('planned', 8 * 60, 8 * 60 + SLOT_MINUTES)}>Create plan</button>}

              </div>
            </div>
            {planSession && <section aria-label="Plan mode" className="mt-2 rounded-xl bg-surface-container-low px-3 py-2">
              <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
                <p role="status" className="text-sm text-on-surface-variant">{planSession.placements.length === 0 ? 'Choose a Ready to Plan task' : `${planSession.placements.length} ${planSession.placements.length === 1 ? 'draft' : 'drafts'}`}</p>
                <div className="ml-auto flex items-center gap-2">
                  <button type="button" disabled={planSaving} className="min-h-10 rounded-lg px-3 text-sm disabled:opacity-50" onClick={cancelPlanning}>Cancel planning</button>
                  <button type="button" disabled={planSaving || !planSession.placements.length}
                    className="min-h-10 rounded-lg bg-accent px-3 text-sm font-medium text-on-accent disabled:opacity-50 dark:bg-accent-dark dark:text-on-accent-dark"
                    onClick={() => void savePlanning()}>{planSaving ? 'Saving plans…' : 'Save plan'}</button>
                </div>
              </div>
              {planSession.error && <p role="alert" className="mt-1 text-sm text-error dark:text-error-container">{planSession.error}</p>}
            </section>}
            <div aria-hidden="true" className="mt-2 grid grid-cols-[3rem_1fr_1fr] gap-x-1 text-center text-xs uppercase tracking-wide sm:grid-cols-[3.5rem_1fr_1fr] sm:gap-x-2">
              <span /><span className="text-planned">Planned</span><span className="text-actual">Actual</span>
            </div>
          </section>

          {viewOpen && <DayViewOptions preferences={dayView} onChange={changeDayView} zoom={timelineZoom} onZoomChange={setTimelineZoom} onResetZoom={resetTimelineZoom} onClose={() => setViewOpen(false)} storageError={storageError} />}

          {!multiUser && <GoogleCalendar date={day.date} onChanged={() => { void load(); void activityRepository.refresh() }} />}
          {!planMode && taskTypes.length === 0 && (
            <div className="mb-6 rounded-xl border border-outline-variant/30 bg-surface-container-low/80 px-4 py-3 text-sm text-on-surface-variant">
              Choose a time in the Planned lane to create your first plan. A Task Type is optional.{' '}
              <button type="button" className="min-h-11 px-2 font-medium text-primary underline" onClick={() => onLaneSlotClick('planned', 8 * 60, 8 * 60 + SLOT_MINUTES)}>Create first plan</button>{' '}
              <Link to="/task-types" className="text-primary underline">
                Manage Task Types
              </Link>{' '}
            </div>
          )}

          {error && (
            <div role="alert" className="mb-6 rounded-xl border border-error-container bg-error-container/20 px-4 py-3 text-sm text-on-error-container">
              {error}
            </div>
          )}

          {dayNotice && !notice ? <TransientFeedback floating title={dayNotice} /> : null}
          {notice && <UndoNotice key={notice.id} notice={notice}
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

          <div className="mb-6 xl:hidden">
            <ReadyToPlanDrawer
              tasks={readyTasks}
              selectedTaskId={planningTaskId}
              dragInstance="mobile"
              busyTaskId={planningTaskBusyId}
              disabled={planSaving}
              onSelect={selectReadyTask}
            />
          </div>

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
            className="overflow-x-auto pb-24"
            data-auto-scroll-to-now={String(!hasBlockLanding || scrollToNowRequest > 0)}
          >
            <DayTimeline
              now={activityRepository.now}
              zoom={timelineZoom}
              onZoomChange={setTimelineZoom}
              ref={timelineRef}
              day={needsElapsedDayView(day) ? { ...day, actual_blocks: [] } : day}
              readOnly={planSaving}
              savedBlocksReadOnly={planMode}
              planningDrafts={dayPlanningDrafts.map(({ task, start_minute, end_minute }) => ({ id: task.id, title: task.title, start_minute, end_minute }))}
              onPlanningDraftClick={taskId => setEditingPlanTaskId(taskId)}
              draft={draft}
              placementSelected={planningTask != null && !planSaving && !readyTaskDragging}
              placementPreview={readyDropPreview?.start != null ? { start: readyDropPreview.start, end: readyDropPreview.start + SLOT_MINUTES } : null}
              onPlacementError={setError}
              selectedBlockId={selectedBlockId}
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
        <div
          className={`${inspectorOpen ? '' : 'hidden xl:block '}w-full shrink-0 xl:w-[min(28rem,100%)] xl:max-w-md xl:pl-6`}
          data-testid="day-inspector-rail"
        >
          <aside
            ref={inspectorRef}
            tabIndex={-1}
            role={inspectorIsRail ? 'complementary' : 'dialog'}
            aria-label={inspectorIsRail ? 'Block details' : draft?.lane === 'actual' ? 'New Actual Block' : selectedBlock?.lane === 'actual' ? 'Actual Block' : undefined}
            aria-modal={!inspectorIsRail && inspectorOpen ? true : undefined}
            aria-labelledby={inspectorIsRail || (draft?.lane ?? selectedBlock?.lane) === 'actual' ? undefined : 'block-panel-title'}
            data-inspector={inspectorIsRail ? 'rail' : 'sheet'}
            className={`w-full overflow-y-auto bg-surface-container-low xl:sticky xl:top-32 xl:mt-0 xl:max-h-[calc(100dvh-8.5rem)] dark:bg-dark-surface-container-low${blockDragActive ? ' pointer-events-none' : ''}`}
          >
            {selectedBlock == null && draft == null ? (
              <ReadyToPlanDrawer
                tasks={readyTasks}
                selectedTaskId={planningTaskId}
                dragInstance="desktop"
                busyTaskId={planningTaskBusyId}
                disabled={planSaving}
                onSelect={selectReadyTask}
              />
            ) : (
              <div className="transition-opacity duration-150">
                <TimeBlockInspectorContent
                  key={
                    selectedBlock != null
                      ? `block-${selectedBlock.lane}-${selectedBlock.id}`
                      : draft != null
                        ? `draft-${draft.lane}-${draft.start_minute}-${draft.end_minute}`
                        : 'none'
                  }
                  variant={inspectorIsRail ? 'rail' : 'sheet'}
                  block={selectedBlock}
                  draft={draft}
                  {...inspectorSharedProps}
                />
              </div>
            )}
          </aside>
        </div>

      </div>
      </DragDropProvider>
    </Layout>
  )
}

import { ReadyToPlanDrawer } from './ReadyToPlanDrawer'
