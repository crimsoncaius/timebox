import { canonicalizeTaskTypePathInput, taskTypePathPrefixes } from '../../lib/taskTypePaths'
import { zonedLocalToIso } from '../../lib/time'
import type { BattleTask, BattleTaskList, DayRead, Project, TaskType, TimeBlock } from '../../lib/api/types'

export type Snapshot = {
  token?: string
  revision: number
  tasks: BattleTaskList
  projects: Project[]
  task_types: TaskType[]
  days?: DayRead[]
  recurring?: Record<string, BattleTask[]>
  online_blocks?: number[]
}
export type Fields = Record<string, unknown>
export type Action = {
  kind:
    | 'create'
    | 'edit'
    | 'check'
    | 'trash'
    | 'undo_trash'
    | 'archive'
    | 'order'
    | 'project_order'
    | 'type_create'
    | 'type_edit'
    | 'project_create'
    | 'project_edit'
    | 'complete'
    | 'undo'
    | 'reopen'
    | 'plan'
    | 'block_create'
    | 'block_edit'
    | 'block_delete'
  target?: number
  values: Fields
  expected?: Fields
  date?: string
  timezone?: string
}
export function resolve(action: Action, ids: Record<number, number>, missing?: Set<number>): Action {
  return JSON.parse(JSON.stringify(action), (key, value) => {
    function id(n: number) {
      if (n < 0 && !ids[n]) missing?.add(n)
      return ids[n] ?? n
    }
    if (key === 'ids' && Array.isArray(value)) return value.map(id)
    return typeof value === 'number' && (key === 'target' || key.endsWith('_id')) ? id(value) : value
  })
}

export function expectedFields(row: object, keys: string[]) {
  const fields = new Set(keys)
  for (const group of [
    ['deadline_at', 'deadline_date'],
    ['is_blocked', 'blocking_reason'],
  ])
    if (group.some((k) => fields.has(k))) group.forEach((k) => fields.add(k))
  return Object.fromEntries([...fields].map((k) => [k, (row as Fields)[k] ?? null]))
}

// Completion clears these fields. A waiting Undo carries them so the Task shows
// what the server will restore, and the next edit expects those values.
const clearedByCompletion = ['is_blocked', 'blocking_reason', 'ready_to_plan', 'reminder_at']

/** Build this from the Task as it was before completion. The server restores its own record. */
export function completionUndo(task: BattleTask, operation: string): Action {
  return { kind: 'undo', target: task.id, values: { operation, previous: task.status,
    restored: Object.fromEntries(clearedByCompletion.map((k) => [k, (task as unknown as Fields)[k] ?? null])) } }
}

export function planningTasks(view: Snapshot, date: string) {
  return [...view.tasks.items.filter((t) => !t.recurring_template_id), ...(view.recurring?.[date] ?? [])].sort(
    (a, b) => a.position - b.position,
  )
}

export function typeAction(types: TaskType[], input: string, target?: number): Action {
  const name = canonicalizeTaskTypePathInput(input)
  if (!name || name.includes('\0')) throw Error('Enter a Task Type path.')
  const root = types.find(t => t.id === target)
  if (target != null && !root) throw Error('Reopen this Task Type to review it.')
  if (types.some(t => t.name === name && t.id !== target)) throw Error('A Task Type with this name already exists.')
  const paths = taskTypePathPrefixes(name).filter(path => !types.some(t => t.name === path))
  if (!root) return { kind: 'type_create', values: { name, paths } }
  if (name === 'unspecified' || root.name === 'unspecified' || name.startsWith(root.name + '/'))
    throw Error('Choose another Task Type path.')
  const children = types.filter(t => t.name.startsWith(root.name + '/'))
    .map(t => ({ name: t.name, task_type_id: t.id }))
  if (children.some(child => types.some(t => t.name === name + child.name.slice(root.name.length) &&
      !t.name.startsWith(root.name + '/')))) throw Error('A Task Type with this path already exists.')
  return { kind: 'type_edit', target, expected: { name: root.name, children },
    values: { name, paths: paths.filter(path => path !== name) } }
}

export function applyAction(view: Snapshot, action: Action, ids: number[], at: string, validate = false) {
  const { kind, values, target, date } = action
  const id = target ?? ids[0]
  const tasks = view.tasks.items
  const task = tasks.find((t) => t.id === id)
  const parent = tasks.find((t) => t.id === values.parent_id)
  const child = tasks.flatMap((t) => t.subtasks).find((s) => s.id === id)
  const project = view.projects.find((p) => p.id === id)
  const timestamps = { created_at: at, updated_at: at }
  function guard(row?: object) {
    if (
      validate &&
      (!row || Object.entries(action.expected ?? {}).some(([k, v]) => ((row as Fields)[k] ?? null) !== v))
    )
      throw Error('The planner changed. Reopen this item to review it.')
  }
  if (kind === 'create' && values.parent_id) {
    guard(parent)
    parent?.subtasks.push({
      ...timestamps,
      id,
      title: String(values.title),
      parent_task_id: parent.id,
      checked: false,
      effectively_resolved: false,
      position: parent.subtasks.length,
    })
  } else if (kind === 'create') {
    tasks.push({
      ...timestamps,
      id,
      title: String(values.title),
      status: 'open',
      completion_generation: 0,
      description: '',
      position: 1 + Math.max(0, ...tasks.filter((t) => t.status === (values.status ?? 'open')).map((t) => t.position)),
      ready_to_plan: false,
      is_blocked: false,
      parent_id: null,
      project_id: null,
      project: null,
      task_type: null,
      task_type_id: null,
      urgency: null,
      importance: null,
      deadline_at: null,
      deadline_date: null,
      reminder_at: null,
      reminder_delivered_at: null,
      reminder_skipped_at: null,
      archived_at: null,
      deleted_at: null,
      overdue: false,
      subtasks: [],
      planned_dates: [],
      ...values,
    })
  } else if (kind === 'type_create' || kind === 'type_edit') {
    const paths = values.paths as string[]
    if (kind === 'type_edit') {
      const old = String(action.expected?.name)
      for (const type of view.task_types) {
        if (type.id === target || type.name.startsWith(old + '/'))
          type.name = String(values.name) + type.name.slice(old.length)
      }
    }
    paths.forEach((name, index) => {
      if (!view.task_types.some(t => t.id === ids[index])) view.task_types.push({ ...timestamps, id: ids[index], name })
    })
    view.task_types.sort((a, b) => a.name.localeCompare(b.name))
  } else if (kind === 'project_create') view.projects.push({ ...timestamps, id, name: String(values.name) })
  else if (kind === 'project_edit') {
    guard(project)
    if (project) Object.assign(project, values)
  } else if (kind === 'project_order') {
    const order = values.ids as number[]
    view.projects.sort((a, b) => order.indexOf(a.id) - order.indexOf(b.id))
  } else if (kind === 'trash') {
    guard(task ?? child)
    if (task) view.tasks.items = tasks.filter(t => t !== task)
    if (child) for (const t of tasks) t.subtasks = t.subtasks.filter(s => s !== child)
  } else if (kind === 'undo_trash') {
    // Pending pairs cancel in the projection. A confirmed removal needs a fresh server row.
    return
  } else if (kind === 'archive') {
    const selected = values.placements as Fields[]
    const byId = new Map(tasks.map(t => [t.id, t]))
    if (validate && selected.some(p => {
      const row = byId.get(Number(p.task_id))
      return row?.status !== 'completed' || row.title !== p.title
    })) throw Error('The completed tasks changed. Review them before archiving.')
    const archived = new Set(selected.map(p => p.task_id))
    view.tasks.items = tasks.filter(t => !archived.has(t.id))
  } else if (kind === 'order') {
    for (const p of values.placements as Fields[]) {
      const row = tasks.find((t) => t.id === p.task_id)
      if (row) Object.assign(row, { position: p.position }, row === task ? values.change : {})
    }
  } else if (kind === 'edit' || kind === 'check') {
    guard(task ?? child)
    // The latest explicit choice replaces a path queued with the new Task.
    if (task && 'task_type_id' in values) delete task.task_type_path
    if (task) Object.assign(task, values)
    if (child) Object.assign(child, values, kind === 'check' ? { effectively_resolved: values.checked } : {})
  } else if (kind === 'complete' || kind === 'reopen' || kind === 'undo') {
    guard(task)
    if (validate && kind === 'undo' && task?.status !== 'completed') throw Error('This Task is no longer completed.')
    if (task) {
      task.status =
        kind === 'complete' ? 'completed' : kind === 'undo' ? (values.previous as BattleTask['status']) : 'open'
      if (kind === 'complete') {
        Object.assign(task, { ready_to_plan: false, is_blocked: false, blocking_reason: null, reminder_at: null })
        for (const day of view.days ?? []) {
          day.time_blocks = day.time_blocks.filter((block) => {
            if (block.task_id !== id || block.lane !== 'planned' || block.id === values.keep_id) return true
            const m = block.start_minute
            const time = [Math.floor(m / 60), m % 60].map((n) => String(n).padStart(2, '0')).join(':')
            const start = block.start_at ?? zonedLocalToIso(day.date + 'T' + time, day.meta.timezone)
            return Date.parse(start) <= Date.parse(String(values.captured_at))
          })
          day.planned_minutes = day.time_blocks.reduce(
            (n, b) => n + (b.duration_minutes ?? b.end_minute - b.start_minute),
            0,
          )
        }
      }
      if (kind === 'undo') Object.assign(task, values.restored)
      task.completed_at = kind === 'complete' ? String(values.captured_at) : null
      for (const sub of task.subtasks) sub.effectively_resolved = sub.checked || task.status === 'completed'
    }
  } else {
    const placements = kind === 'plan' ? (values.placements as Fields[]) : [values]
    placements.forEach((p, index) => {
      const source = view.days?.find((d) => d.date === (date ?? p.date))
      const dest = view.days?.find((d) => d.date === (p.date ?? date))
      if (!source || !dest) {
        if (validate) throw Error('Open this Day online before planning.')
        return
      }
      const old = source.time_blocks.find((b) => b.id === target && b.lane === 'planned')
      if (target) {
        guard(old)
        if (!old) return
        source.time_blocks = source.time_blocks.filter((b) => b !== old)
      }
      if (kind !== 'block_delete') {
        const block = {
          ...timestamps,
          lane: 'planned',
          note: null,
          ...old,
          ...p,
          id: target ?? ids[index],
        } as TimeBlock
        const linked = planningTasks(view, dest.date)
          .flatMap((t) => [t, ...(t.session_tasks ?? [])])
          .find((t) => t.id === block.task_id)
        if (
          validate &&
          block.task_id &&
          !target &&
          (!linked || linked.status === 'completed' || (kind === 'plan' && linked.is_blocked))
        )
          throw Error('Task is no longer available to plan.')
        if (
          validate &&
          (block.start_minute < 0 ||
            block.end_minute > 1440 ||
            block.end_minute <= block.start_minute ||
            dest.time_blocks.some(
              (b) => b.lane === 'planned' && b.start_minute < block.end_minute && b.end_minute > block.start_minute,
            ))
        )
          throw Error('Choose an available time for this Planned Block.')
        const type = view.task_types.find((t) => t.id === (block.task_type_id ?? linked?.task_type_id)) ??
          view.task_types.find((t) => t.name === 'unspecified') ?? { ...timestamps, id: 0, name: 'unspecified' }
        Object.assign(block, {
          task: linked ?? (block.task_id ? old?.task : null),
          task_type: type,
          task_type_id: type.id,
        })
        if (!old || 'start_minute' in p || 'end_minute' in p || 'date' in p)
          Object.assign(block, {
            start_at: null,
            end_at: null,
            start_position: block.start_minute,
            end_position: block.end_minute,
            duration_minutes: block.end_minute - block.start_minute,
          })
        dest.time_blocks.push(block)
        if (linked && (!target || 'task_id' in p)) {
          linked.ready_to_plan = false
          linked.planned_dates ??= []
          if (!linked.planned_dates.includes(dest.date)) linked.planned_dates.push(dest.date)
        }
      }
      for (const day of [source, dest])
        day.planned_minutes = day.time_blocks.reduce(
          (n, b) => n + (b.lane === 'planned' ? b.end_minute - b.start_minute : 0),
          0,
        )
    })
  }
}
