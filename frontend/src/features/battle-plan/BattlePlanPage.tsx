import { localCompletion } from './localCompletion'
import { reviewChange } from './plannerReview'
import { expectedFields } from './plannerActions'
import { plannerSync } from './plannerSync'
import { DragDropProvider, useDroppable, type DragEndEvent } from '@dnd-kit/react'
import { isSortable } from '@dnd-kit/react/sortable'
import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore, type ComponentProps } from 'react'
import { useSearchParams } from 'react-router-dom'
import { Layout } from '../../components/Layout'
import {
  deadlineRank,
  PRIORITY_LEVELS,
  priorityRank,
  STATUS_LABELS,
  TASK_STATUSES,
  taskColumn,
  taskColumnChange,
} from '../../lib/battlePlan'
import {
  ApiHttpError,
  api,
  type BattleTask,
  type BattleTaskWrite,
  type PriorityLevel,
  type Project,
  type ProjectWrite,
  type Subtask,
  type TaskCollection,
  type TaskStatus,
  type TaskType,
} from '../../lib/api'
import { MoveProjectDialog } from './MoveProjectDialog'
import { TaskTypeFilterMenu } from './TaskTypeFilterMenu'
import { taskTypeFilterCoverage } from './taskTypeFilter'
import { BattlePlanCard } from './BattlePlanCard'
import { useAppClock } from '../../lib/useAppClock'
import { useDayStableIso } from '../../lib/useDayStableIso'
import { useStableCallback } from '../../lib/useStableCallback'
import { BattlePlanSidebar } from './BattlePlanSidebar'
import { BATTLE_PLAN_STORAGE_KEY, type BattlePlanScope } from './battlePlanState'
import { ProjectEditor } from './ProjectEditor'
import { TaskComposer } from './TaskComposer'
import { TaskDetailPanel } from './TaskDetailPanel'
import { UndoNotice } from '../../components/UndoNotice'
import { retireCompletionUndo, useUndoNotice } from '../../components/useUndoNotice'
import { useReadinessCoordinator } from '../readiness/readinessCoordinator'

type Scope = BattlePlanScope
type TaskView = 'board' | 'list'
type SortMode = 'manual' | 'deadline' | 'urgency' | 'importance'
type NullableFilter = PriorityLevel | 'unset'

const taskViews = { board: 'Board', list: 'List' } satisfies Record<TaskView, string>
const listStatusOrder: TaskStatus[] = ['in_progress', 'open', 'blocked', 'completed']
const compactViewport = '(width < 1100px)'
const toolbarControl = 'flex min-h-10 items-center gap-1.5 whitespace-nowrap rounded-lg px-2.5 text-sm hover:bg-surface-container focus-visible:outline-2 focus-visible:outline-accent'

function subscribeToViewport(onChange: () => void) {
  const query = window.matchMedia?.(compactViewport)
  query?.addEventListener?.('change', onChange)
  return () => query?.removeEventListener?.('change', onChange)
}

function isCompactViewport() {
  return window.matchMedia?.(compactViewport).matches ?? false
}

type Preferences = {
  version: 1
  scope: Scope
  sort: SortMode
  view: TaskView | null
  hideCompleted: boolean
  collapseCompleted: boolean
  urgency: NullableFilter[]
  importance: NullableFilter[]
  taskTypes: string[]
}

const DEFAULT_PREFERENCES: Preferences = {
  version: 1,
  scope: 'all',
  sort: 'manual',
  view: null,
  hideCompleted: false,
  collapseCompleted: false,
  urgency: [],
  importance: [],
  taskTypes: [],
}

function readPreferences(): Preferences {
  try {
    const parsed = JSON.parse(localStorage.getItem(BATTLE_PLAN_STORAGE_KEY) ?? '') as Preferences
    if (parsed?.version !== 1) return DEFAULT_PREFERENCES
    return { ...DEFAULT_PREFERENCES, ...parsed, view: parsed.view === 'board' || parsed.view === 'list' ? parsed.view : null }
  } catch {
    return DEFAULT_PREFERENCES
  }
}

function errorMessage(error: unknown) {
  if (error instanceof ApiHttpError) return error.detailMessage
  if (error instanceof Error) return error.message
  return 'Something went wrong'
}

function findTask(tasks: BattleTask[], id: number | null) {
  if (id == null) return null
  return tasks.find((task) => task.id === id) ?? null
}

function taskCount(tasks: BattleTask[], projectId: number) {
  return tasks.reduce(
    (count, task) => count + (task.project_id === projectId ? 1 + task.subtasks.length : 0),
    0,
  )
}

function withSubtask(tasks: BattleTask[], saved: Subtask): BattleTask[] {
  return tasks.map((task) => task.id !== saved.parent_task_id ? task : {
    ...task,
    subtasks: task.subtasks.map((item) => item.id === saved.id ? saved : item),
  })
}

function withCreatedSubtask(tasks: BattleTask[], parentId: number, createdTask: BattleTask): BattleTask[] {
  const created: Subtask = {
    id: createdTask.id,
    parent_task_id: parentId,
    title: createdTask.title,
    checked: false,
    effectively_resolved: false,
    position: createdTask.position,
    created_at: createdTask.created_at,
    updated_at: createdTask.updated_at,
  }
  return tasks.map((task) => task.id !== parentId ? task : {
    ...task,
    subtasks: [...task.subtasks, created],
  })
}

function withoutTask(tasks: BattleTask[], id: number): BattleTask[] {
  return tasks.filter((task) => task.id !== id).map((task) => ({
    ...task,
    subtasks: task.subtasks.filter((item) => item.id !== id),
  }))
}

const noSync = () => undefined
const noSubscribe = () => () => {}

export function BattlePlanPage() {
  const synced = useSyncExternalStore(plannerSync?.subscribe ?? noSubscribe, plannerSync?.current ?? noSync)
  const readiness = useReadinessCoordinator()
  const [searchParams, setSearchParams] = useSearchParams()
  const requestedCollectionParam = searchParams.get('collection')
  const requestedCollection: TaskCollection = requestedCollectionParam === 'archived' || requestedCollectionParam === 'trash'
    ? requestedCollectionParam
    : 'active'
  const requestedTaskIdValue = Number(searchParams.get('task'))
  const requestedTaskId = Number.isFinite(requestedTaskIdValue) && (requestedTaskIdValue > 0 || (synced && requestedTaskIdValue < 0))
    ? requestedTaskIdValue
    : null
  const [preferences, setPreferences] = useState<Preferences>(readPreferences)
  const [query, setQuery] = useState('')
  const compact = useSyncExternalStore(subscribeToViewport, isCompactViewport)
  const view = preferences.view ?? (compact ? 'list' : 'board')
  const collection = requestedCollection
  const live = collection === 'active' ? synced?.data : undefined
  const [cachedLoadedCollection, setLoadedCollection] = useState<TaskCollection | null>(null)
  const loadedCollection = live ? 'active' : cachedLoadedCollection
  const [cachedStoredTasks, setTasks] = useState<BattleTask[]>([])
  const storedTasks = live?.tasks.items ?? cachedStoredTasks
  const tasks = readiness.projectTasks(storedTasks)
  const ingestTasks = useCallback((items: BattleTask[]) => {
    readiness.observeTasks(items)
    setTasks(items)
  }, [readiness])
  const [cachedProjects, setProjects] = useState<Project[]>([])
  const projects = live?.projects ?? cachedProjects
  const [cachedTaskTypes, setTaskTypes] = useState<TaskType[]>([])
  const taskTypes = live?.task_types ?? cachedTaskTypes
  const [cachedTimezone, setTimezone] = useState('UTC')
  const timezone = live?.tasks.timezone ?? cachedTimezone
  const [cachedServerNowIso, setServerNowIso] = useState('1970-01-01T00:00:00Z')
  const serverNowIso = live?.tasks.server_now_iso ?? cachedServerNowIso
  const [error, setError] = useState<string | null>(null)
  const selectedTaskId = requestedTaskId == null ? null : synced?.ids[requestedTaskId] ?? requestedTaskId
  const [movingTask, setMovingTask] = useState<BattleTask | null>(null)
  const [projectEditor, setProjectEditor] = useState<Project | null | undefined>(undefined)
  const [projectEditorCount, setProjectEditorCount] = useState(0)
  const [mobileSidebar, setMobileSidebar] = useState(false)
  const { notice, offer, dismiss } = useUndoNotice()
  useEffect(() => {
    const close = () => dismiss()
    window.addEventListener('timebox:focus-open', close)
    return () => window.removeEventListener('timebox:focus-open', close)
  }, [dismiss])
  const screenNowIso = useAppClock(serverNowIso, timezone)

  const setPrefs = useCallback((change: Partial<Preferences>) => {
    setPreferences((current) => {
      const next = { ...current, ...change }
      localStorage.setItem(BATTLE_PLAN_STORAGE_KEY, JSON.stringify(next))
      return next
    })
  }, [])

  // Notices can outlive the collection that offered them. Read the visible
  // list at execution time and never publish an older response over a newer one.
  const listRequest = useRef(0)
  const nextListRequest = useCallback(() => ++listRequest.current, [])
  const refreshVisible = useStableCallback(async () => {
    if (plannerSync && collection === 'active') return plannerSync.retry()
    const request = nextListRequest()
    try {
      const result = await api.listBattleTasks(collection)
      if (request !== listRequest.current) return
      ingestTasks(result.items)
      setTimezone(result.timezone)
      setServerNowIso(result.server_now_iso)
      setLoadedCollection(collection)
    } catch (cause) {
      if (request !== listRequest.current) return
      if (loadedCollection !== collection) {
        setTasks([])
        setLoadedCollection(collection)
      }
      throw cause
    }
  })

  useEffect(() => {
    if (plannerSync && collection === 'active') {
      if (live) readiness.observeTasks(live.tasks.items)
      return
    }
    let active = true
    const request = nextListRequest()
    Promise.all([api.listBattleTasks(collection), api.listProjects(), api.listTaskTypes()])
      .then(([taskResult, projectRows, typeRows]) => {
        if (!active) return
        setProjects(projectRows)
        setTaskTypes(typeRows)
        if (request !== listRequest.current) return
        ingestTasks(taskResult.items)
        setTimezone(taskResult.timezone)
        setServerNowIso(taskResult.server_now_iso)
        setError(null)
        setLoadedCollection(collection)
        if (preferences.scope.startsWith('project:')) {
          const id = Number(preferences.scope.slice(8))
          if (!projectRows.some((project) => project.id === id)) setPrefs({ scope: 'all' })
        }
      })
      .catch((cause) => {
        if (!active || request !== listRequest.current) return
        setTasks([])
        setError(errorMessage(cause))
        setLoadedCollection(collection)
      })
    return () => { active = false; nextListRequest() }
  }, [collection, ingestTasks, nextListRequest, preferences.scope, setPrefs, live, readiness])

  const createTaskTypePath = useCallback(async (name: string) => {
    const created = await api.createTaskType({ name })
    setTaskTypes(await api.listTaskTypes())
    return created
  }, [])

  const switchCollection = (next: TaskCollection) => {
    setSearchParams(next === 'active' ? {} : { collection: next })
    setError(null)
  }

  const scopeFiltered = useMemo(() => tasks.filter((task) => {
    if (preferences.scope === 'admin') return task.project_id == null
    if (preferences.scope.startsWith('project:')) return task.project_id === Number(preferences.scope.slice(8))
    return true
  }), [preferences.scope, tasks])

  const visibleTasks = useMemo(() => {
    const terms = query.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean)
    const matchesNullable = (selected: NullableFilter[], value: PriorityLevel | null) =>
      selected.length === 0 || selected.includes(value ?? 'unset')
    const taskTypeCoverage = preferences.taskTypes.length > 0 ? taskTypeFilterCoverage(preferences.taskTypes, taskTypes) : null
    const rows = scopeFiltered.filter((task) => {
      if (preferences.hideCompleted && task.status === 'completed') return false
      if (!matchesNullable(preferences.urgency, task.urgency)) return false
      if (!matchesNullable(preferences.importance, task.importance)) return false
      if (taskTypeCoverage) {
        const key = task.task_type_id == null ? 'unset' : String(task.task_type_id)
        if (!taskTypeCoverage.has(key)) return false
      }
      if (terms.length === 0) return true
      const searchable = [task.title, task.description, task.project?.name ?? 'Admin', task.task_type?.name]
        .join(' ').toLocaleLowerCase()
      return terms.every((term) => searchable.includes(term))
    })
    return [...rows].sort((left, right) => {
      if (preferences.sort === 'deadline') return deadlineRank(left) - deadlineRank(right) || left.position - right.position
      if (preferences.sort === 'urgency') return priorityRank(right.urgency) - priorityRank(left.urgency) || left.position - right.position
      if (preferences.sort === 'importance') return priorityRank(right.importance) - priorityRank(left.importance) || left.position - right.position
      return left.position - right.position
    })
  }, [preferences, query, scopeFiltered, taskTypes])

  const columns = useMemo(() => Object.fromEntries(
    TASK_STATUSES.map((status) => [status, visibleTasks.filter((task) => taskColumn(task) === status)]),
  ) as Record<TaskStatus, BattleTask[]>, [visibleTasks])

  const createTask = async (body: BattleTaskWrite) => {
    setError(null)
    try {
      if (plannerSync && body.status === 'open' && !body.is_blocked && !body.description &&
          !body.project_id && body.task_type_id === undefined && !body.task_type_path && !body.urgency && !body.importance &&
          !body.deadline_at && !body.deadline_date && !body.reminder_at && !body.ready_to_plan && !body.parent_id)
        return await plannerSync.enqueue(body.title)
      if (plannerSync) { await plannerSync.action({kind:'create',values:body},body.title); return }
      await api.createBattleTask(body)
      await refreshVisible()
    } catch (cause) {
      setError(errorMessage(cause))
      throw cause
    }
  }

  const addSubtask = async (parentId: number, title: string) => {
    setError(null)
    try {
      if (plannerSync) { await plannerSync.action({kind:'create', values:{parent_id:parentId,title}},title); return }
      const created = await api.createBattleTask({ parent_id: parentId, title })
      setTasks((current) => withCreatedSubtask(current, parentId, created))
    } catch (cause) {
      setError(errorMessage(cause))
      throw cause
    }
  }

  const patchTask = async (id: number, patch: Partial<BattleTaskWrite>) => {
    setError(null)
    try {
      const current = tasks.find((task) => task.id === id)
      const row = current ?? tasks.flatMap(t => t.subtasks).find(s => s.id === id)
      if (plannerSync && row && !current?.recurrence_kind) {
        const values = Object.fromEntries(Object.entries(patch).filter(([k,v]) =>
          // Unset on an empty type still ends pending classification.
          (k === 'task_type_id' && v === null) || v !== (row as unknown as Record<string,unknown>)[k]))
        if (Object.keys(values).length) await plannerSync.action({kind:'edit',target:id,values,
          expected:expectedFields(row,Object.keys(values))},patch.title ?? row.title)
        return
      }
      await api.patchBattleTask(id, patch)
      await refreshVisible()
    } catch (cause) {
      setError(errorMessage(cause))
      throw cause
    }
  }

  const handleDragEnd = async (event: DragEndEvent) => {
    const { source, target } = event.operation
    if (event.canceled || !isSortable(source) || !target) return
    const movingId = Number(source.id)
    const moving = tasks.find((task) => task.id === movingId)
    if (!moving) return
    let targetStatus: TaskStatus
    let targetIndex: number
    if (isSortable(target)) {
      targetStatus = String(target.group) as TaskStatus
      targetIndex = String(source.group) === targetStatus ? source.index : target.index
    } else if (String(target.id).startsWith('column:')) {
      targetStatus = String(target.id).slice(7) as TaskStatus
      targetIndex = columns[targetStatus].filter((task) => task.id !== movingId).length
    } else return
    if (!TASK_STATUSES.includes(targetStatus)) return
    if (preferences.sort !== 'manual' && targetStatus === taskColumn(moving)) return
    if (targetStatus === 'completed' && moving.status !== 'completed') {
      await setTaskCompletion(moving.id, true)
      return
    }
    if (moving.status === 'completed' && targetStatus !== 'completed') {
      await setTaskCompletion(moving.id, false)
      await patchTask(moving.id, taskColumnChange(targetStatus))
      return
    }

    const previous = tasks
    const groups = Object.fromEntries(TASK_STATUSES.map((status) => [
      status,
      tasks.filter((task) => taskColumn(task) === status && task.id !== movingId).sort((a, b) => a.position - b.position),
    ])) as Record<TaskStatus, BattleTask[]>
    const visibleTargetIds = columns[targetStatus].filter((task) => task.id !== movingId).map((task) => task.id)
    const beforeId = visibleTargetIds[targetIndex]
    const afterId = targetIndex > 0 ? visibleTargetIds[targetIndex - 1] : undefined
    let insertAt = groups[targetStatus].length
    if (beforeId != null) insertAt = groups[targetStatus].findIndex((task) => task.id === beforeId)
    else if (afterId != null) insertAt = groups[targetStatus].findIndex((task) => task.id === afterId) + 1
    if (insertAt < 0) insertAt = groups[targetStatus].length
    if (targetStatus === 'completed') return
    const change = taskColumnChange(targetStatus)
    groups[targetStatus].splice(insertAt, 0, { ...moving, ...change })
    const next = TASK_STATUSES.flatMap((status) => groups[status].map((task, position) => ({ ...task, position })))
    setTasks(next)
    try {
      if (plannerSync) {
        const rows = next.filter(t => t.status !== 'completed')
        await plannerSync.action({kind:'order',target:moving.id, values:{change,placements:rows.map(t =>
          ({task_id:t.id,status:t.status,position:t.position}))}, expected:{placements:rows.map(t => {
          const old = previous.find(p => p.id === t.id)!
          return {task_id:t.id,status:old.status,position:old.position,is_blocked:!!old.is_blocked}
        })}},moving.title)
        return
      }
      if (targetStatus !== taskColumn(moving)) await api.patchBattleTask(moving.id, change)
      await api.reorderBattleTasks(next.filter((task) => task.status !== 'completed')
        .map((task) => ({ task_id: task.id, status: task.status, position: task.position })))
      await refreshVisible()
    } catch (cause) {
      setTasks(previous)
      setError(errorMessage(cause))
      // The condition PATCH may have succeeded before the ordering request failed.
      await refreshVisible().catch(() => {})
    }
  }

  const openTask = (id: number) => {
    setSearchParams({ task: String(id) })
  }

  const setSubtaskChecked = async (id: number, checked: boolean) => {
    setError(null)
    try {
      const row = tasks.flatMap(t => t.subtasks).find(s => s.id === id)
      if (plannerSync && row) {
        await plannerSync.action({kind:'check',target:id,values:{checked},expected:{checked:row.checked}},row.title)
        return
      }
      const saved = checked ? await api.checkSubtask(id) : await api.uncheckSubtask(id)
      setTasks((current) => withSubtask(current, saved))
    } catch (cause) {
      setError(errorMessage(cause))
    }
  }

  const setTaskCompletion = async (id: number, completed: boolean) => {
    setError(null)
    try {
      const task = tasks.find(t => t.id === id)
      if (plannerSync && task && !task.recurring_template_id && !task.recurrence_kind) {
        const undo = await localCompletion(task, completed)
        if (completed) offer({title:task.title,label:task.title+' completed',ariaLabel:'Task completion undo',kind:'completion',targetId:id,undo})
        return
      }
      if (!completed) {
        await api.reopenBattleTask(id)
        retireCompletionUndo([id])
        await refreshVisible()
        return
      }
      const result = await api.completeBattleTask(id)
      const title = result.task.title
      offer({ title, label: `${title} completed`, ariaLabel: 'Task completion undo', kind: 'completion', targetId: id,
        detail: `${result.removed_planned_block_ids.length} future Planned ${result.removed_planned_block_ids.length === 1 ? 'Block' : 'Blocks'} removed.`,
        undo: async () => {
          try {
            await api.undoBattleTaskCompletion(id, result.undo_token)
          } finally {
            // A lost reply may already have restored the Task.
            await refreshVisible().catch(cause => setError(errorMessage(cause)))
          }
        },
      })
      await refreshVisible()
    } catch (cause) {
      setError(errorMessage(cause))
      throw cause
    }
  }

  const closeTask = () => {
    setSearchParams({})
  }

  const openProject = async (project: Project) => {
    setProjectEditor(project)
    try {
      const [active, archived, trash] = await Promise.all([
        api.listBattleTasks('active'), api.listBattleTasks('archived'), api.listBattleTasks('trash'),
      ])
      setProjectEditorCount(taskCount([...active.items, ...archived.items, ...trash.items], project.id))
    } catch { setProjectEditorCount(taskCount(tasks, project.id)) }
  }

  const selectedTask = findTask(tasks, selectedTaskId)
  const activeProject = preferences.scope.startsWith('project:')
    ? projects.find((project) => project.id === Number(preferences.scope.slice(8))) ?? null
    : null
  const fixedProjectId = preferences.scope === 'all' ? undefined : preferences.scope === 'admin' ? null : Number(preferences.scope.slice(8))
  const statusOrder = view === 'list' ? listStatusOrder : TASK_STATUSES
  const displayedStatuses = preferences.hideCompleted ? statusOrder.filter((status) => status !== 'completed') : statusOrder
  const collapsedCompleted = view === 'board' && preferences.collapseCompleted && !preferences.hideCompleted
  const composerProps = { projects, taskTypes, fixedProjectId, timezone, serverNowIso: screenNowIso, onCreate: createTask, onCreateTaskTypePath: createTaskTypePath }
  // Cards are memoized: give them stable handlers and a clock that only moves
  // when the calendar day does, so an edit or sync re-renders the changed rows.
  const cardNowIso = useDayStableIso(screenNowIso, timezone)
  const openCard = useStableCallback(openTask)
  const addCardSubtask = useStableCallback(addSubtask)
  const renameCardSubtask = useStableCallback((id: number, title: string) => patchTask(id, { title }))
  const setCardSubtaskChecked = useStableCallback(setSubtaskChecked)
  const setCardCompletion = useStableCallback(setTaskCompletion)

  return (
    <Layout mainClassName="w-full min-w-0 px-3 py-3 sm:px-5 sm:py-4">
      <div className="flex min-w-0">
        {loadedCollection === collection && <BattlePlanSidebar
          open={mobileSidebar}
          collection={collection}
          scope={preferences.scope}
          projects={projects}
          onReorderProjects={async (ids) => { if (plannerSync) await plannerSync.action({kind:'project_order',values:{ids},expected:{ids:projects.map(p=>p.id)}},'Project order')
            else setProjects(await api.reorderProjects(ids)) }}
          onClose={() => setMobileSidebar(false)}
          onScope={(scope) => { setPrefs({ scope }); void switchCollection('active'); setMobileSidebar(false) }}
          onCollection={(state) => { void switchCollection(state); setMobileSidebar(false) }}
          onNewProject={() => { setProjectEditorCount(0); setProjectEditor(null) }}
          onEditProject={(project) => void openProject(project)}
        />}

        <section className="min-w-0 flex-1">
          <header className="relative z-30 mb-2 flex flex-wrap items-center gap-x-3 gap-y-1">
            <h1 className="mr-auto min-w-0 truncate font-headline text-xl font-semibold tracking-tight sm:text-2xl">
              {collection === 'archived' ? 'Archive' : collection === 'trash' ? 'Trash' : activeProject?.name ?? (preferences.scope === 'admin' ? 'Admin' : 'All Tasks')}
            </h1>
            <button type="button" className="min-h-10 rounded-lg px-2 text-sm text-on-surface-variant hover:bg-surface-container lg:hidden" aria-expanded={mobileSidebar} onClick={() => setMobileSidebar(true)}>Lists & projects</button>
            {collection === 'active' && loadedCollection === collection ? (
                <TaskComposer key={preferences.scope} status="open" primary {...composerProps}
                  dismissRequest={searchParams.get('new') === 'task' ? () => setSearchParams({}, { replace: true }) : undefined} />
            ) : null}
          </header>

          {synced?.issue && <p role="status">{synced.issue} <button className="underline" onClick={plannerSync?.retry}>Retry</button></p>}
          {synced?.conflicts.map(edit => {
            const review = reviewChange(edit, synced.data, synced.ids)
            return <div role="alert" key={edit.operation_id}>
            Could not save “{review?.title ?? edit.title}”. Review the current item before editing again.
            {review && <dl>
              <div><dt className="inline">Your change: </dt><dd className="inline">{review.action} · {review.saved}</dd></div>
              <div><dt className="inline">In Tasks: </dt><dd className="inline">{review.current}</dd></div>
            </dl>}
            {edit.action && !review && <details><summary>Attempted change</summary>
              <pre className="whitespace-pre-wrap">{JSON.stringify(edit.action.values,null,2)}</pre></details>}{' '}
            <button className="underline" onClick={() => {
              if (confirm('Discard rejected changes for this item?')) void plannerSync?.discard(edit.local)
            }}>Discard changes</button>
          </div>})}
          {error && loadedCollection === collection ? <div role="alert" className="mb-5 rounded-xl bg-error-container/20 px-4 py-3 text-sm text-on-error-container">{error}</div> : null}
          {loadedCollection !== collection ? <p className="text-on-surface-variant">Loading Tasks…</p> : collection === 'active' ? (
            <>
              <div
                role="group"
                aria-label="Task toolbar"
                className="relative z-20 mb-3 flex flex-wrap items-center gap-1.5 border-b border-outline-variant/40 pb-2"
                onBlur={(event) => {
                  if (event.relatedTarget && !event.currentTarget.contains(event.relatedTarget)) {
                    event.currentTarget.querySelector('details[name="battle-plan-toolbar"][open]')?.removeAttribute('open')
                  }
                }}
                onKeyDown={(event) => {
                  if (event.key !== 'Escape' || !(event.target instanceof Element)) return
                  const panel = event.target.closest('details[open]')
                  if (!panel) return
                  panel.removeAttribute('open')
                  panel.querySelector('summary')?.focus()
                }}
              >
                <label className="flex h-10 min-w-full flex-1 items-center gap-1.5 rounded-lg border border-outline-variant/60 bg-surface-container-lowest px-2 text-on-surface-variant focus-within:outline-2 focus-within:outline-accent sm:min-w-40 sm:max-w-64">
                  <span className="material-symbols-outlined text-[18px]" aria-hidden>search</span>
                  <input type="search" aria-label="Filter tasks" placeholder="Filter tasks…" value={query} onChange={(event) => setQuery(event.target.value)} className="min-w-0 flex-1 bg-transparent text-sm text-on-surface outline-none placeholder:text-on-surface-variant" />
                </label>
                <TaskFilters preferences={preferences} taskTypes={taskTypes} tasks={scopeFiltered} onChange={setPrefs} />
                <div role="group" aria-label="Task view" className="ml-auto flex rounded-lg bg-surface-container-low p-0.5">
                  {(Object.keys(taskViews) as TaskView[]).map((mode) => (
                    <button type="button" key={mode} aria-pressed={view === mode} onClick={() => setPrefs({ view: mode })} className={`min-h-9 rounded-md px-2.5 text-sm focus-visible:outline-2 focus-visible:outline-accent ${view === mode ? 'bg-surface-container-lowest font-medium text-on-surface shadow-xs' : 'text-on-surface-variant hover:bg-surface-container'}`}>
                      {taskViews[mode]}
                    </button>
                  ))}
                </div>
                <details name="battle-plan-toolbar">
                  <summary aria-label="Display" title="Display" className={`${toolbarControl} cursor-pointer list-none`}>
                    <span className="material-symbols-outlined text-[18px]" aria-hidden>tune</span>
                    <span className="hidden min-[360px]:inline">Display</span>
                  </summary>
                  <div className="absolute right-0 top-full mt-1 grid w-56 gap-1 rounded-xl border border-outline-variant/60 bg-surface-container-lowest p-2 text-sm shadow-lg">
                    <label className="grid gap-1 px-2 py-1">
                      <span>Sort tasks</span>
                      <select value={preferences.sort} onChange={(event) => setPrefs({ sort: event.target.value as SortMode })} className="h-9 rounded-lg bg-surface-container-low px-2 focus-visible:outline-2 focus-visible:outline-accent">
                        <option value="manual">Manual order</option>
                        <option value="deadline">Deadline</option>
                        <option value="urgency">Urgency</option>
                        <option value="importance">Importance</option>
                      </select>
                    </label>
                    <label className={toolbarControl}>
                      <input type="checkbox" checked={preferences.hideCompleted} onChange={(event) => setPrefs({ hideCompleted: event.target.checked })} /> Hide completed
                    </label>
                    {view === 'board' && !preferences.hideCompleted ? (
                      <label className={toolbarControl}>
                        <input type="checkbox" checked={preferences.collapseCompleted} onChange={(event) => setPrefs({ collapseCompleted: event.target.checked })} /> Collapse Done
                      </label>
                    ) : null}
                    {columns.completed.length > 0 ? (
                      <button type="button" className={toolbarControl} onClick={async () => {
                        try {
                          if (plannerSync) {
                            const placements = columns.completed.map(({ id, title }) => ({ task_id: id, title }))
                            await plannerSync.action({ kind: 'archive', values: { placements } }, 'Archive completed tasks')
                          } else await api.archiveBattleTasks(columns.completed.map((task) => task.id))
                          await refreshVisible()
                        } catch (cause) {
                          setError(errorMessage(cause))
                        }
                      }}>
                        Archive completed ({columns.completed.length})
                      </button>
                    ) : null}
                  </div>
                </details>
              </div>
              {query.trim() && visibleTasks.length === 0 ? <p role="status" className="mb-3 px-2 text-sm text-on-surface-variant">No tasks match your search.</p> : null}
              <DragDropProvider onDragEnd={(event) => void handleDragEnd(event)}>
                <div
                  data-testid={`battle-plan-${view}`}
                  className={view === 'board' ? 'grid min-w-0 grid-cols-1 gap-2.5 md:grid-cols-[var(--battle-plan-columns)]' : 'min-w-0 space-y-2.5'}
                  style={view === 'board' ? {
                    '--battle-plan-columns': collapsedCompleted
                      ? 'repeat(3,minmax(0,1fr)) 2.5rem'
                      : `repeat(${displayedStatuses.length},minmax(0,1fr))`,
                  } as React.CSSProperties : undefined}
                >
                  {displayedStatuses.map((status) => (
                    <TaskGroup
                      key={status}
                      status={status}
                      view={view}
                      isCollapsed={status === 'completed' && collapsedCompleted}
                      onToggleCollapsed={status === 'completed' && view === 'board' ? () => setPrefs({ collapseCompleted: !collapsedCompleted }) : undefined}
                      tasks={columns[status]}
                      scope={preferences.scope}
                      composerProps={composerProps}
                      cardNowIso={cardNowIso}
                      onOpen={openCard}
                      onAddSubtask={addCardSubtask}
                      onRenameSubtask={renameCardSubtask}
                      onSetSubtaskChecked={setCardSubtaskChecked}
                      onMoveProject={setMovingTask}
                      onSetTaskCompletion={setCardCompletion}
                    />
                  ))}
                </div>
              </DragDropProvider>
            </>
          ) : (
            <UtilityTaskList
              tasks={tasks}
              collection={collection}
              serverNowIso={screenNowIso}
              onRestore={async (task) => {
                if (collection === 'archived') await api.unarchiveBattleTask(task.id)
                else await api.restoreBattleTask(task.id)
                if (collection === 'trash' && notice?.kind === 'trash' && notice.targetId === task.id) dismiss(notice.id)
                await refreshVisible()
              }}
              onPermanentDelete={async (task) => {
                if (!window.confirm(`Permanently delete “${task.title}”? This cannot be undone.`)) return
                await api.permanentlyDeleteBattleTask(task.id)
                if (notice?.kind === 'trash' && notice.targetId === task.id) dismiss(notice.id)
                await refreshVisible()
              }}
            />
          )}
        </section>
      </div>

      {selectedTask && collection === 'active' ? (
        <TaskDetailPanel
          key={`${requestedTaskId}:${selectedTask.status === 'completed'}`}
          task={selectedTask}
          readinessPending={readiness.stateFor(selectedTask.id).pending}
          error={error}
          projects={projects}
          taskTypes={taskTypes}
          timezone={timezone}
          serverNowIso={screenNowIso}
          onClose={closeTask}
          onRename={plannerSync && !selectedTask.parent_id && !selectedTask.recurring_template_id &&
            !selectedTask.recurrence_kind && selectedTask.status !== 'completed'
            ? (title, expected) => plannerSync!.enqueue(title, selectedTask, expected) : undefined}
          onPatch={patchTask}
          onSetCompletion={setTaskCompletion}
          onSetSubtaskChecked={setSubtaskChecked}
          onAddSubtask={addSubtask}
          onTrash={async (id) => {
            const title = selectedTask.title
            const row = id === selectedTask.id ? selectedTask : selectedTask.subtasks.find(s => s.id === id)
            if (!row) throw Error('Review this task before moving it to Trash.')
            const operation = plannerSync ? await plannerSync.action({
              kind: 'trash', target: id, values: {},
              expected: expectedFields(row, ['title', id === selectedTask.id ? 'status' : 'checked']),
            }, row.title) : undefined
            if (!operation) await api.trashBattleTask(id)
            offer({ title, label: `${title} moved to Trash`, ariaLabel: 'Trash undo', kind: 'trash', targetId: id,
              progressLabel: `Restoring ${title}`, failureLabel: `Could not restore ${title}`,
              undo: async () => {
                if (operation && plannerSync) await plannerSync.action({ kind: 'undo_trash', target: id, values: { operation } }, row.title)
                else await api.restoreBattleTask(id)
                await refreshVisible().catch(cause => setError(errorMessage(cause)))
              },
            })
            if (id === selectedTask.id) closeTask()
            ingestTasks(withoutTask(storedTasks, id))
          }}
          onCreateTaskTypePath={createTaskTypePath}
        />
      ) : null}

      {movingTask && <MoveProjectDialog task={movingTask} projects={projects} onClose={() => setMovingTask(null)} onMove={async (projectId) => {
        if (plannerSync) return patchTask(movingTask.id,{project_id:projectId})
        const saved = await api.patchBattleTask(movingTask.id, { project_id: projectId })
        setTasks((current) => current.map((task) => task.id === saved.id ? saved : task))
      }} />}
      {projectEditor !== undefined ? (
        <ProjectEditor
          project={projectEditor}
          taskCount={projectEditorCount}
          onClose={() => setProjectEditor(undefined)}
          onSave={async (body: ProjectWrite) => {
            if (plannerSync) {
              await plannerSync.action({kind:projectEditor?'project_edit':'project_create',target:projectEditor?.id,
                values:body,expected:projectEditor?{name:projectEditor.name}:{}},body.name)
              setProjectEditor(undefined)
              return
            }
            if (projectEditor) await api.patchProject(projectEditor.id, body)
            else await api.createProject(body)
            setProjects(await api.listProjects())
            setProjectEditor(undefined)
          }}
          onDelete={projectEditor ? async () => {
            await api.deleteProject(projectEditor.id)
            setProjects(await api.listProjects())
            setPrefs({ scope: 'all' })
            setProjectEditor(undefined)
            await refreshVisible()
          } : null}
        />
      ) : null}

      {notice != null ? (
        <UndoNotice key={notice.id} notice={notice}
          onDismiss={dismiss} onFailure={setError} />
      ) : null}
    </Layout>
  )
}

function TaskGroup({ status, view, isCollapsed, onToggleCollapsed, tasks, scope, composerProps, cardNowIso, ...cardActions }: {
  status: TaskStatus
  view: TaskView
  isCollapsed: boolean
  onToggleCollapsed?: () => void
  tasks: BattleTask[]
  scope: Scope
  composerProps: Omit<ComponentProps<typeof TaskComposer>, 'status' | 'primary'>
  cardNowIso: string
} & Pick<ComponentProps<typeof BattlePlanCard>, 'onOpen' | 'onAddSubtask' | 'onRenameSubtask' | 'onSetSubtaskChecked' | 'onMoveProject' | 'onSetTaskCompletion'>) {
  const readiness = useReadinessCoordinator()
  const { ref, isDropTarget } = useDroppable({ id: `column:${status}`, accept: 'battle-task' })
  const dropClass = isDropTarget ? 'ring-2 ring-accent' : ''
  if (isCollapsed) {
    return (
      <section ref={ref} aria-label="Done tasks" className={`rounded-xl border border-outline-variant/60 bg-surface-container-low ${dropClass}`}>
        <button type="button" aria-label={`Expand Done (${tasks.length})`} aria-expanded={false} onClick={onToggleCollapsed} className="flex min-h-10 w-full items-center gap-2 rounded-xl px-2 text-sm font-medium hover:bg-surface-container focus-visible:outline-2 focus-visible:outline-accent md:flex-col md:px-0 md:py-2">
          <span className="material-symbols-outlined text-[18px]" aria-hidden>unfold_more</span>
          <span className="md:[writing-mode:vertical-rl]">Done</span>
          <span className="text-xs text-on-surface-variant tabular-nums">{tasks.length}</span>
        </button>
      </section>
    )
  }
  return (
    <section ref={ref} id={`tasks-${status}`} aria-label={`${STATUS_LABELS[status]} tasks`} className={`min-w-0 scroll-mt-16 rounded-xl transition-colors ${view === 'board' ? 'min-h-28 bg-surface-container-low p-2 md:min-h-72' : 'border border-outline-variant/60'} ${dropClass}`}>
      <div className={`flex min-h-8 flex-wrap items-center gap-x-2 px-2 ${view === 'list' ? 'rounded-t-xl bg-surface-container-low' : ''}`}>
        <h2 className="text-sm font-semibold">{STATUS_LABELS[status]}</h2>
        <span className="text-xs text-on-surface-variant tabular-nums">{tasks.length}</span>
        {onToggleCollapsed ? <button type="button" aria-label="Collapse Done" aria-expanded={true} onClick={onToggleCollapsed} className="ml-auto inline-grid size-8 shrink-0 place-items-center rounded-md text-on-surface-variant hover:bg-surface-container focus-visible:outline-2 focus-visible:outline-accent">
          <span className="material-symbols-outlined text-[18px]" aria-hidden>unfold_less</span>
        </button> : null}
        <TaskComposer key={scope} status={status} {...composerProps} />
      </div>
      <div className={view === 'board' ? 'mt-2 space-y-2' : 'divide-y divide-outline-variant/50'}>
        {tasks.map((task, index) => (
          <BattlePlanCard
            key={task.id}
            task={task}
            view={view}
            readinessPending={readiness.stateFor(task.id).pending}
            index={index}
            column={status}
            timezone={composerProps.timezone}
            serverNowIso={cardNowIso}
            {...cardActions}
          />
        ))}
      </div>
    </section>
  )
}

function TaskFilters({ preferences, taskTypes, tasks, onChange }: { preferences: Preferences; taskTypes: TaskType[]; tasks: BattleTask[]; onChange: (change: Partial<Preferences>) => void }) {
  const toggle = <T,>(values: T[], value: T) => values.includes(value) ? values.filter((item) => item !== value) : [...values, value]
  const count = preferences.urgency.length + preferences.importance.length + preferences.taskTypes.length
  return (
    <details name="battle-plan-toolbar">
      <summary className={`${toolbarControl} cursor-pointer list-none`}>
        <span className="material-symbols-outlined text-[16px]" aria-hidden>filter_list</span>
        Filter{count > 0 ? ` (${count})` : ''}
      </summary>
      <div className="absolute inset-x-0 top-full z-10 grid max-w-sm gap-2 rounded-xl border border-outline-variant/60 bg-surface-container-lowest p-3 shadow-lg sm:left-40">
        <FilterGroup label="Urgency" selected={preferences.urgency} onToggle={(value) => onChange({ urgency: toggle(preferences.urgency, value) })} />
        <FilterGroup label="Importance" selected={preferences.importance} onToggle={(value) => onChange({ importance: toggle(preferences.importance, value) })} />
        <TaskTypeFilterMenu taskTypes={taskTypes} tasks={tasks} selected={preferences.taskTypes} onChange={(next) => onChange({ taskTypes: next })} />
        {count > 0 ? <button type="button" className="justify-self-start rounded-md px-2 py-2 text-sm text-accent dark:text-accent-dark" onClick={() => onChange({ urgency: [], importance: [], taskTypes: [] })}>Clear filters</button> : null}
      </div>
    </details>
  )
}

function FilterGroup({ label, selected, onToggle }: { label: string; selected: NullableFilter[]; onToggle: (value: NullableFilter) => void }) {
  const values: NullableFilter[] = [...PRIORITY_LEVELS, 'unset']
  return (
    <div role="group" aria-label={`${label} filter`} className="flex flex-wrap items-center gap-1.5">
      <span className="w-20 pl-1 text-xs text-on-surface-variant">{label}</span>
      {values.map((value) => <button key={value} type="button" aria-pressed={selected.includes(value)} onClick={() => onToggle(value)} className={`min-h-9 min-w-10 rounded-lg px-2 text-xs capitalize focus-visible:outline-2 focus-visible:outline-accent ${selected.includes(value) ? 'bg-accent-tint font-medium text-accent dark:bg-accent-dark-tint dark:text-accent-dark' : 'hover:bg-surface-container-low'}`}>{value}</button>)}
    </div>
  )
}

function UtilityTaskList({ tasks, collection, serverNowIso, onRestore, onPermanentDelete }: { tasks: BattleTask[]; collection: TaskCollection; serverNowIso: string; onRestore: (task: BattleTask) => Promise<void>; onPermanentDelete: (task: BattleTask) => Promise<void> }) {
  if (tasks.length === 0) return <p className="rounded-2xl bg-surface-container-low p-6 text-sm text-on-surface-variant dark:bg-dark-surface-container-low">Nothing here.</p>
  return (
    <div className="space-y-3">
      {tasks.map((task) => {
        const remaining = task.deleted_at ? Math.max(0, 30 - Math.floor((new Date(serverNowIso).getTime() - new Date(task.deleted_at).getTime()) / 86_400_000)) : null
        return (
          <article key={task.id} className="flex flex-col gap-3 rounded-2xl bg-surface-container-low p-4 dark:bg-dark-surface-container-low sm:flex-row sm:items-center">
            <div className="min-w-0 flex-1">
              <h2 className="font-headline text-base font-normal">{task.title}</h2>
              <p className="mt-1 text-xs text-on-surface-variant">{task.project?.name ?? 'Admin'}{remaining != null ? ` · ${remaining} days remaining` : ''}</p>
            </div>
            <div className="flex gap-2">
              <button type="button" className="rounded-xl bg-surface-container-lowest px-3 py-2 text-sm dark:bg-dark-surface-container" onClick={() => void onRestore(task)}>Restore</button>
              {collection === 'trash' ? <button type="button" className="rounded-xl px-3 py-2 text-sm text-error" onClick={() => void onPermanentDelete(task)}>Delete permanently</button> : null}
            </div>
          </article>
        )
      })}
    </div>
  )
}
