import { partitionName } from '../auth/plannerPartition'
import type { BattleTask, DayRead } from '../../lib/api/types'
import { apiResponse } from '../../lib/api/client'
import { plannerKey, plannerSession } from '../../lib/plannerSession'
import type { AccountSession } from '../auth/stagingAuth'

import { applyAction, typeAction, expectedFields, planningTasks, resolve, type Action, type Snapshot, type Fields } from './plannerActions'

type Receipt = { result?: { ids?: number[]; created?: Array<{ task_type_id?: number | null }> }; operation_id: string; revision: number; task_id: number }
type WindowReply = Snapshot & {
  delta?: { base: string; revision: number; task_ids: number[]; day_clocks: Record<string, string> } | null
}

// Merge only into the confirmed IndexedDB snapshot read by this transaction.
// A different tab may have advanced the same account during the HTTP request.
export function expandWindow(previous: Snapshot | undefined, reply: WindowReply): Snapshot {
  const { delta, token, revision, tasks, days, recurring, online_blocks, projects, task_types } = reply
  const next = { token, revision, tasks, days, recurring, online_blocks, projects, task_types }
  if (!delta) return next
  if (!previous || !delta.base || previous.token !== delta.base || previous.revision !== delta.revision ||
      revision <= previous.revision) throw Error('Stale planner delta')
  const ids = new Set(delta.task_ids)
  const changed = new Map(tasks.items.map(row => [row.id, row]))
  if (ids.size !== delta.task_ids.length || changed.size !== tasks.items.length ||
      tasks.items.some(row => !ids.has(row.id))) throw Error('Invalid Task membership')
  const prior = new Map(previous.tasks.items.map(row => [row.id, row]))
  const items = delta.task_ids.map(id => {
    const row = changed.get(id) ?? prior.get(id)
    if (!row || !Number.isSafeInteger(id) || id <= 0) throw Error('Missing Task in planner delta')
    return row
  })
  const dates = Object.keys(delta.day_clocks)
  if (dates.length !== 8 || !days || !recurring || days.length !== Object.keys(recurring).length ||
      new Set(days.map(day => day.date)).size !== days.length ||
      days.some(day => !dates.includes(day.date) || !recurring[day.date])) throw Error('Invalid Day membership')
  const occurrences: Record<string, BattleTask[]> = {}
  const window = dates.map(date => {
    const day = days.find(d => d.date === date) ?? previous.days?.find(d => d.date === date)
    const rows = recurring[date] ?? previous.recurring?.[date]
    if (!day || !rows) throw Error('Missing Day in planner delta')
    occurrences[date] = rows
    return { ...day, meta: { ...day.meta, server_now_iso: delta.day_clocks[date] } }
  })
  return { ...next, tasks: { ...tasks, items }, days: window, recurring: occurrences }
}

type Edit = {
  action?: Action
  createdIds?: number[]
  operation_id: string
  local: number
  title: string
  expected_title: string | null
  created: string
  rejected?: boolean
  receipt?: Receipt
}

type State = {
  admissions?: boolean
  snapshot?: Snapshot
  edits: Edit[]
  ids: Record<number, number>
  next: number
}
const initial = (): State => ({ edits: [], ids: {}, next: -1 })
const serverId = (state: State, local: number) => local > 0 ? local : state.ids[local]
const base = '/sync/battle-plan'
const paused = 'Local edits are paused. Saved changes will keep syncing.'
const pending = 'Wait for task changes to sync or review them first.'

// Entity IDs overlap across tables. Only order writes which touch the same resource.
function resources(state: State, edit: Edit) {
  const action = edit.action && resolve(edit.action,state.ids)
  const kind = action?.kind ?? 'edit'
  const keys = new Set<string>()
  const add = (type: string,id: unknown) => {
    if (typeof id === 'number') keys.add(type + ':' + (serverId(state,id) ?? id))
  }
  const type = kind.startsWith('type_') ? 'type' : kind.startsWith('project_') ? 'project' : kind.startsWith('block_') || kind === 'plan' ? 'block' : 'task'
  for (const id of edit.createdIds ?? []) add(type,id)
  add(type,action?.target ?? edit.local)
  for (const fields of [action?.values,action?.expected]) {
    if (!fields) continue
    add('task',fields.parent_id)
    add('task',fields.task_id)
    add('project',fields.project_id)
    add('type',fields.task_type_id)
    for (const child of (fields.children as Fields[] ?? [])) add('type',child.task_type_id)
    for (const id of (fields.ids as number[] ?? [])) add('project',id)
    for (const p of (fields.placements as Fields[] ?? [])) {
      add('task',p.task_id)
      add('type',p.task_type_id)
      if (p.date) keys.add('day:' + p.date)
    }
    if (fields.date) keys.add('day:' + fields.date)
  }
  if (action?.date) keys.add('day:' + action.date)
  return keys
}

export function rejectChain(state: State, operation: string) {
  const failed = new Set<number>()
  const root = state.edits.find(e => e.operation_id === operation && !e.receipt)
  if (!root) return
  const touched = resources(state,root)
  for (const edit of state.edits.slice(state.edits.indexOf(root))) {
    if (edit.receipt) continue
    const missing = new Set<number>()
    if (edit.action) resolve(edit.action,state.ids,missing)
    if ([...resources(state,edit)].some(k => touched.has(k) && !k.startsWith('day:')) ||
        [...missing].some(id => failed.has(id))) {
      edit.rejected = true
      for (const id of edit.createdIds ?? [edit.local]) if (id < 0) failed.add(id)
    }
  }
}

export function project(state: State) {
  if (!state.snapshot) return
  if (!state.edits.length) return state.snapshot
  // A title-only queue cannot change membership, placement or relationships.
  // Share untouched rows and update the linked Day copies without mutating the base.
  if (state.edits.every(edit => !edit.action && edit.expected_title !== null)) {
    const titles = new Map<number, string>()
    for (const edit of state.edits) {
      if (!edit.rejected) titles.set(serverId(state, edit.local) ?? edit.local, edit.title)
    }
    const snapshot = state.snapshot
    const renamed = new Map<number, BattleTask>()
    const items = snapshot.tasks.items.map(task => {
      const title = titles.get(task.id)
      if (title === undefined) return task
      const row = { ...task, title }
      renamed.set(task.id, row)
      return row
    })
    const days = snapshot.days?.map(day => ({
      ...day,
      time_blocks: day.time_blocks.map(block => {
        const task = block.task_id && renamed.get(block.task_id)
        return task ? { ...block, task } : block
      }),
    }))
    return { ...snapshot, tasks: { ...snapshot.tasks, items }, days }
  }
  const view = structuredClone(state.snapshot)
  const undone = new Set(state.edits.filter(e => !e.rejected && (e.action?.kind === 'undo' || e.action?.kind === 'undo_trash')).map(e => e.action!.values.operation))
  for (const edit of state.edits) {
    if (edit.rejected || undone.has(edit.operation_id)) continue
    const id = serverId(state, edit.local) ?? edit.local
    if (edit.action?.kind === 'reopen' || edit.action?.kind === 'undo') {
      // Even a complete/Undo pair that cancels visually starts a new cycle on the server.
      const task = view.tasks.items.find(t => t.id === id)
      if (task?.completion_generation != null) task.completion_generation++
      if (edit.action.kind === 'undo' && state.edits.some(e => e.operation_id === edit.action!.values.operation)) continue
    }
    const action: Action = edit.action ? resolve(edit.action, state.ids) : edit.expected_title === null
      ? {kind:'create',values:{title:edit.title}} : {kind:'edit',target:id,values:{title:edit.title}}
    applyAction(view, action, edit.createdIds?.map(n => serverId(state,n) ?? n) ?? [id], edit.created)
  }
  for (const task of view.tasks.items) {
    task.project = view.projects.find(p => p.id === task.project_id) ?? null
    const path = task.task_type_id == null ? task.task_type_path : undefined
    task.task_type = view.task_types.find(t => path ? t.name === path : t.id === task.task_type_id) ??
      (path ? { id: 0, name: path, created_at: task.created_at, updated_at: task.updated_at } : null)
  }
  for (const day of view.days ?? []) for (const block of day.time_blocks) {
    if (block.task_id) block.task = view.tasks.items.find(t => t.id === block.task_id) ?? block.task
    block.task_type = view.task_types.find(t => t.id === block.task_type_id) ?? block.task_type
  }
  return view
}

export function reconcile(state: State, receipts: Receipt[]) {
  const byId = new Map(receipts.map(r => [r.operation_id, r]))
  state.edits = state.edits.filter(edit => {
    const receipt = byId.get(edit.operation_id) ?? edit.receipt
    if (!receipt) return true
    if (edit.receipt && edit.receipt.revision !== receipt.revision) throw Error('Conflicting sync receipts')
    const known = edit.action ? undefined : serverId(state, edit.local)
    if (!Number.isSafeInteger(receipt.task_id) || !Number.isSafeInteger(receipt.revision) ||
        receipt.revision < 0 || receipt.task_id <= 0 || (known != null && known !== receipt.task_id) ||
        (!edit.action && known == null && edit.expected_title !== null) || edit.rejected) throw Error('Unexpected sync receipt')
    const ids = receipt.result?.ids ?? [receipt.task_id]
    const created = edit.createdIds ?? (edit.local < 0 ? [edit.local] : [])
    if (created.length && created.length !== ids.length) throw Error('Missing planner identities')
    created.forEach((local,i) => {
      if (!(ids[i] > 0) || (state.ids[local] && state.ids[local] !== ids[i])) throw Error('Unexpected planner identity')
      state.ids[local] = ids[i]
    })
    const type = edit.action?.kind === 'create' && !edit.receipt ? receipt.result?.created?.[0]?.task_type_id : undefined
    if (type != null) for (const next of state.edits.slice(state.edits.indexOf(edit) + 1)) {
      // Queued edits were made against the path. They expect the ID it received.
      if (next.receipt || next.rejected || next.action?.kind !== 'edit' ||
          serverId(state, next.action.target!) !== receipt.task_id || !('task_type_id' in next.action.values)) continue
      next.action.expected = { ...next.action.expected, task_type_id: type }
      break
    }
    edit.receipt = receipt
    return receipt.revision > (state.snapshot?.revision ?? -1)
  })
}

function openDatabase(name: string) {
  return new Promise<IDBDatabase>((resolve, reject) => {
    const request = indexedDB.open(name, 2)
    request.onupgradeneeded = event => {
      if (event.oldVersion === 0) request.result.createObjectStore('planner')
      else {
        const store = request.transaction!.objectStore('planner')
        const read = store.get('active')
        read.onsuccess = () => {
          if (!read.result) return
          const { snapshot, ...queue } = read.result as State
          if (snapshot) store.put(snapshot, 'snapshot')
          store.put(queue, 'active')
        }
      }
    }
    request.onerror = () => reject(request.error)
    request.onsuccess = () => {
      request.result.onversionchange = () => request.result.close()
      resolve(request.result)
    }
  })
}

class PlannerSync {
  private session: AccountSession
  private name: string
  private db: Promise<IDBDatabase>
  private channel: BroadcastChannel
  private listeners = new Set<() => void>()
  private state = initial()
  private issue = ''
  private view = this.render()
  private pull?: AbortController
  private sending = false
  private retryAt = new Map<string, { at: number; attempts: number }>()
  private deliveryTimer?: number
  private timer?: number
  private failures = 0

  constructor(session: AccountSession) {
    this.session = session
    this.name = partitionName(session.accountId)
    this.db = openDatabase(this.name)
    this.channel = new BroadcastChannel(this.name)
    this.channel.onmessage = () => this.reload()
    const { signal } = session
    signal.addEventListener('abort', () => {
      this.pull?.abort()
      clearTimeout(this.timer)
      clearTimeout(this.deliveryTimer)
      this.channel.close()
      this.state = initial()
      this.publish()
      void this.db.then(db => {
        if (signal.reason !== 'unavailable') db.transaction('planner', 'readwrite').objectStore('planner').clear()
        db.close()
      }).catch(() => {})
    }, { once: true })
    document.addEventListener('visibilitychange', this.retry, { signal })
    window.addEventListener('online', this.retry, { signal })
    void this.reload().then(this.retry)
  }

  private render() {
    return { data: project(this.state), ids: this.state.ids, issue: this.issue,
      conflicts: this.state.edits.filter(edit => edit.rejected),
      edits: this.state.edits.map(({local, operation_id, rejected}) => ({local, operation_id, rejected})) }
  }
  private publish() {
    this.view = this.render()
    this.listeners.forEach(listener => listener())
  }
  subscribe = (listener: () => void) => {
    this.listeners.add(listener)
    return () => { this.listeners.delete(listener) }
  }
  current = () => this.view

  // One read-modify-write transaction across tabs. Publish only after strict commit.
  private async transaction(change?: (state: State) => void) {
    const db = await this.db
    const { signal } = this.session
    signal.throwIfAborted()
    return new Promise<State>((resolve, reject) => {
      const tx = db.transaction('planner', change ? 'readwrite' : 'readonly', { durability: 'strict' })
      const store = tx.objectStore('planner')
      const snapshot = store.get('snapshot')
      const read = store.get('active')
      let state: State
      read.onsuccess = () => {
        try {
          signal.throwIfAborted()
          state = read.result ?? initial()
          const stored: Snapshot | undefined = snapshot.result
          const cached = this.state.snapshot
          // Only an exact, account-local server token identifies the same immutable window.
          state.snapshot = stored?.token && stored.token === cached?.token && stored.revision === cached.revision
            ? cached : stored
          const previous = state.snapshot
          if (change) {
            change(state)
            const { snapshot: confirmed, ...queue } = state
            if (confirmed !== previous) store.put(confirmed, 'snapshot')
            store.put(queue, 'active')
          }
        } catch (error) { tx.abort(); reject(error) }
      }
      tx.onabort = () => reject(new Error('Could not save on this device. Keep your edit and retry.'))
      tx.oncomplete = () => {
        if (signal.aborted) return reject(signal.reason)
        // Commands are immutable. Upload checks and receipt-only commits don't
        // change the visible overlay unless an ID resolves or a command leaves it.
        const previous = this.state
        this.state = state
        if (previous.snapshot !== state.snapshot || this.view.issue !== this.issue ||
            previous.edits.length !== state.edits.length ||
            state.edits.some((edit, i) => edit.operation_id !== previous.edits[i].operation_id ||
              edit.rejected !== previous.edits[i].rejected) ||
            JSON.stringify(previous.ids) !== JSON.stringify(state.ids)) this.publish()
        if (change) this.channel.postMessage('changed')
        resolve(state)
      }
    })
  }
  private async reload() {
    try { await this.transaction(); void this.deliver() }
    catch { this.issue = 'Could not read task storage on this device.'; this.publish() }
  }
  async withDrainedQueue<T>(action: () => T) {
    return navigator.locks.request(this.name, async () => {
      if ((await this.transaction()).edits.length) throw Error(pending)
      return action()
    })
  }
  async leave(action: () => Promise<void>) {
    return navigator.locks.request(this.name, async () => {
      let unresolved = true
      try { unresolved = (await this.transaction()).edits.length > 0 } catch {
        if (!confirm('Storage is unavailable. Sign out and erase this browser’s task changes?')) return
        unresolved = false
      }
      if (unresolved && !confirm('Discard saved task changes on this device and sign out? Cancel to sync or review first.')) return
      await action()
    })
  }
  async changeType(name: string, target?: number, observed?: string) {
    const shown = this.view.data?.task_types ?? []
    const requested = typeAction(shown, name, target == null ? undefined : this.view.ids[target] ?? target)
    if (observed != null && requested.expected?.name !== observed) throw Error('This Task Type changed. Reopen it to review it.')
    let saved: Snapshot['task_types'][number] | undefined
    await this.admit(state => {
      const view = project(state)!
      const action = typeAction(view.task_types, name, target == null ? undefined : state.ids[target] ?? target)
      if (JSON.stringify(action.expected) !== JSON.stringify(resolve(requested, state.ids).expected))
        throw Error('This Task Type changed. Reopen it to review it.')
      const createdIds = (action.values.paths as string[]).map(() => state.next--)
      const local = action.target ?? createdIds[createdIds.length - 1]
      const created = new Date().toISOString()
      state.edits.push({ local, createdIds, action, created, operation_id: crypto.randomUUID(),
        title: String(action.values.name), expected_title: null })
      saved = project(state)!.task_types.find(t => t.id === local)
      if (!saved) throw Error('Could not save Task Type.')
    })
    return saved!
  }

  async action(action: Action, title: string) {
    const operation_id = crypto.randomUUID()
    await this.admit(state => {
      const view = project(state)!
      if (action.kind === 'create' || action.kind === 'edit') {
        const title = action.values.title
        if (typeof title === 'string' && (!title.trim() || [...title].length > 500 || title.includes('\0')))
          throw Error('Enter a title of 1 to 500 characters.')
      }
      if (!view.days?.length) throw Error('Connect to update the planner before editing.')
      const count = action.kind === 'plan' ? (action.values.placements as Fields[]).length :
        ['create','block_create','project_create'].includes(action.kind) ? 1 : 0
      const createdIds = Array.from({length:count}, () => state.next--)
      const local = createdIds[0] ?? action.target ?? state.next--
      const created = new Date().toISOString()
      const missing = new Set<number>()
      const resolved = resolve(action, state.ids, missing)
      for (const n of missing) if (!state.edits.some(e => !e.rejected && (e.createdIds?.includes(n) || e.local === n)))
        throw Error(pending)
      applyAction(structuredClone(view), resolved, createdIds, created, true)
      state.edits.push({local, operation_id, title, created, createdIds, action, expected_title:null})
    })
    return operation_id
  }
  day(date: string) { return this.view.data?.days?.find(d => d.date === date) }
  async block(date: string, target: number | undefined, values: Fields | null,
    fallback: () => Promise<DayRead>, observed?: DayRead) {
    const data = this.view.data
    const day = this.day(date)
    if (!data || !day || (target && data.online_blocks?.includes(target)) ||
        (values?.date && !this.day(String(values.date))) || values?.start_at || values?.end_at) return fallback()
    const old = day.time_blocks.find(b => b.id === target)
    if (target && !old) throw Error('This Planned Block changed. Reopen the Day to review it.')
    // The shared snapshot can advance before React renders it. Keep the
    // editor's time guard while allowing a preceding Note save to finish.
    if (observed) {
      const before = observed.time_blocks.find(b => b.id === target)
      if (!before || !old || observed.meta.timezone !== day.meta.timezone ||
          before.start_minute !== old.start_minute || before.end_minute !== old.end_minute)
        throw Error('The saved times changed. Review the latest times before editing.')
    }
    const linked = planningTasks(data,date).flatMap(t=>[t,...(t.session_tasks ?? [])]).find(t => t.id === values?.task_id)
    if (values?.task_id && !linked && !target) return fallback()
    const expected = old ? expectedFields(old,['start_minute','end_minute','name','note','task_id','task_type_id']) :
      linked ? {ready_to_plan:linked.ready_to_plan} : {}
    await this.action({kind:!target ? 'block_create' : values ? 'block_edit' : 'block_delete',
      date, target, timezone:day.meta.timezone, expected, values:values ?? {}}, 'Planned Block on ' + date)
    return this.day(date)!
  }
  async enqueue(title: string, task?: BattleTask, expected = task?.title) {
    if ((import.meta.env.VITE_BATTLE_PLAN_WRITES ?? '1') !== '1') throw Error(paused)
    if (!title.trim() || [...title].length > 500 || title.includes('\0')) throw Error('Enter a title of 1 to 500 characters.')
    await this.admit(state => {
        const local = task ? task.id : state.next--
        if (task && (state.edits.some(e => e.local === local && e.rejected) ||
            project(state)?.tasks.items.find(row => row.id === (serverId(state, local) ?? local))?.title !== expected))
          throw Error('The title changed. Reopen the Task to review it.')
        state.edits.push({ local, operation_id: crypto.randomUUID(), title: title.trim(),
          expected_title: expected ?? null, created: new Date().toISOString() })
    })
  }
  private async admit(change: (state: State) => void) {
    if ((import.meta.env.VITE_BATTLE_PLAN_WRITES ?? '1') !== '1') throw Error(paused)
    await navigator.locks.request(this.name, async () => {
      const key = plannerKey('timebox.assistant.task-submissions.v1:' + (import.meta.env.VITE_API_BASE_URL ?? '/api'))
      if (JSON.parse(localStorage.getItem(key) ?? '[]').some((r: {resolved: boolean}) => !r.resolved))
        throw Error('Check the pending Assistant Task result before editing.')
      await this.transaction(state => {
        if (!state.admissions) throw Error(paused)
        if (!state.snapshot || state.edits.length >= 4096) throw Error(pending)
        change(state)
      })
    })
    void this.deliver()
  }
  discard = async (local: number) => {
    await this.transaction(state => { state.edits = state.edits.filter(e => !e.rejected || e.local !== local) })
  }
  retry = () => {
    this.retryAt.clear()
    this.pull?.abort()
    clearTimeout(this.timer)
    if (document.hidden || this.session.signal.aborted) return
    void this.deliver()
    // Reuse a recent committed window across reloads. Older stores have no
    // token and require a full bootstrap, as do stale or skewed clocks.
    const snapshot = this.state.snapshot
    const age = Date.now() - Date.parse(snapshot?.tasks.server_now_iso ?? '')
    void this.refresh(!(snapshot?.token && snapshot.days?.length === 8 && age >= 0 && age < 60_000))
  }
  private async refresh(force = false) {
    if (document.hidden || this.session.signal.aborted) return
    clearTimeout(this.timer)
    this.pull?.abort()
    const controller = this.pull = new AbortController()
    const { signal } = controller
    let wait = 0
    try {
      const revision = force ? null : this.state.snapshot?.revision ?? null
      const operations = this.state.edits.filter(e => !e.receipt && !e.rejected).map(e => e.operation_id)
      const params = new URLSearchParams({ incremental: 'true' })
      const requestedBase = revision === null ? undefined : this.state.snapshot?.token
      if (requestedBase) params.set('base', requestedBase)
      const response = await apiResponse(base + '/snapshot?' + params, {
        method: 'POST', body: JSON.stringify({ revision, operations, window: true }), signal,
      })
      if (response.status === 410 || response.status === 409) {
        if (revision !== null) return void this.refresh(true)
      }
      if (!response.ok) throw Error()
      const reply: WindowReply & { receipts: Receipt[]; writes_enabled: boolean } = await response.json()
      signal.throwIfAborted()
      if (!Number.isSafeInteger(reply.revision) || reply.revision < 0 ||
          reply.receipts.some(receipt => receipt.revision > reply.revision)) throw Error('Invalid task checkpoint')
      if (!this.retryAt.size) this.issue = ''
      let repair = false
      if (reply.tasks || reply.receipts.length || this.state.admissions !== reply.writes_enabled) await this.transaction(state => {
        if (reply.revision < (state.snapshot?.revision ?? -1)) return
        if (reply.tasks && state.edits.some(e => e.expected_title === null && !e.receipt && !e.rejected && !operations.includes(e.operation_id)))
          throw Error('Refresh requires the new create identity')
        if (reply.tasks) {
          try { state.snapshot = expandWindow(state.snapshot, reply) }
          catch (error) {
            if (!reply.delta || force) throw error
            repair = true
            return
          }
        }
        state.admissions = reply.writes_enabled === true
        if (state.snapshot?.revision !== reply.revision) throw Error()
        reconcile(state, reply.receipts)
      })
      signal.throwIfAborted()
      // Another tab or a superseded read can commit while this request is in
      // flight. Retry from that confirmed window. Repair a bad patch against
      // the original base with a full read, without applying its receipts.
      if (repair) {
        const currentBase = this.state.snapshot?.token
        return void this.refresh(!currentBase || currentBase === requestedBase)
      }
      if (!reply.tasks && !reply.receipts.length) this.publish()
      void this.deliver()
      const changed = await apiResponse(base + '/changes?revision=' + reply.revision, { signal }, 20_000)
      if (!changed.ok) throw Error()
      this.failures = 0
    } catch {
      if (signal.aborted || this.session.signal.aborted) return
      this.issue = 'Tasks could not sync. Saved changes will retry.'
      this.publish()
      wait = Math.min(30000, 1000 * 2 ** this.failures++) + Math.random() * 500
    }
    if (!signal.aborted) this.timer = window.setTimeout(() => void this.refresh(), wait)
  }

  private async deliver() {
    if (this.sending || document.hidden || this.session.signal.aborted) return
    this.sending = true
    try {
      await navigator.locks.request(this.name + ':upload', { ifAvailable: true }, async lock => {
        if (!lock || !this.state.edits.some(e => !e.receipt && !e.rejected)) return
        await this.transaction()
        await this.sendQueue()
      })
    } catch {
      this.issue = 'Could not access saved task changes. Retry sync.'
      this.publish()
    } finally {
      this.sending = false
      clearTimeout(this.deliveryTimer)
      const active = new Set(this.state.edits.filter(e => !e.receipt && !e.rejected).map(e => e.operation_id))
      for (const key of this.retryAt.keys()) if (!active.has(key)) this.retryAt.delete(key)
      if (active.size && !document.hidden && !this.session.signal.aborted) {
        const next = Math.min(...Array.from(this.retryAt.values(), r => r.at))
        this.deliveryTimer = window.setTimeout(() => void this.reload(), Number.isFinite(next) ? Math.max(100, next - Date.now()) : 3000)
      }
    }
  }

  private async sendQueue() {
    while (!document.hidden && !this.session.signal.aborted) {
      const state = this.state
      const seen = new Set<string>()
      const edit = state.edits.find(e => {
        if (e.receipt || e.rejected) return false
        const keys = resources(state,e)
        if (e.action?.kind.startsWith('type_')) keys.add('catalog:types')
        const blocked = [...keys].some(k => seen.has(k))
        keys.forEach(k => seen.add(k))
        return !blocked && (this.retryAt.get(e.operation_id)?.at ?? 0) <= Date.now()
      })
      if (!edit) break
      const { operation_id, title, expected_title, local } = edit
      const task_id = expected_title === null ? null : serverId(state, local)
      if (task_id === undefined) throw Error()
      try {
        const response = await apiResponse(base + '/commands', {
          method: 'POST', body: JSON.stringify(edit.action ? {operation_id, ...resolve(edit.action,state.ids)} : { operation_id, title, expected_title, task_id }),
        })
        if (response.status === 409 || response.status === 422) {
          await this.transaction(s => rejectChain(s, operation_id))
        } else {
          if (!response.ok) throw Error()
          const receipt: Receipt = await response.json()
          if (receipt.operation_id !== operation_id) throw Error()
          await this.transaction(s => reconcile(s, [receipt]))
        }
        this.retryAt.delete(operation_id)
        void this.refresh()
      } catch {
        const attempts = (this.retryAt.get(operation_id)?.attempts ?? 0) + 1
        this.retryAt.set(operation_id, { attempts, at: Date.now() + Math.min(30000, 1000 * 2 ** attempts) + Math.random() * 500 })
        this.issue = 'Changes are saved on this device. Sync will retry.'
        this.publish()
      }
    }
  }
}

export const plannerSync = import.meta.env.MODE === 'multi-user' && (import.meta.env.VITE_BATTLE_PLAN_SYNC ?? '1') === '1'
  ? new PlannerSync(plannerSession()!) : undefined
