import { waitFor } from '@testing-library/react'
import { ReadinessCoordinator } from './features/readiness/readinessCoordinator'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { BattleTask } from './lib/api'

function jsonResponse(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function battleTask(overrides: Partial<BattleTask> = {}): BattleTask {
  return {
    id: 77,
    parent_id: null,
    project_id: null,
    project: null,
    task_type_id: 3,
    task_type: { id: 3, name: 'Deep work', created_at: '', updated_at: '' },
    title: 'Prepare launch narrative',
    description: '',
    ready_to_plan: false,
    status: 'open',
    version: 1,
    urgency: null,
    importance: null,
    deadline_date: null,
    deadline_at: null,
    reminder_at: null,
    reminder_delivered_at: null,
    reminder_skipped_at: null,
    position: 0,
    archived_at: null,
    deleted_at: null,
    created_at: '',
    updated_at: '',
    overdue: false,
    subtasks: [],
    ...overrides,
  }
}

function completedBattleTask(overrides: Partial<BattleTask> = {}): BattleTask {
  return battleTask({
    title: 'Server completed task',
    status: 'completed',
    completed_at: '2026-04-13T12:01:00Z',
    ready_to_plan: false,
    version: 2,
    ...overrides,
  })
}

type PatchRequest = {
  taskId: number
  ready: boolean
  resolve: (task: BattleTask) => void
  reject: (status?: number, detail?: string) => void
}

function controllableTransport(initialTasks: BattleTask[]) {
  let serverTasks = initialTasks
  let failedTaskReads = 0
  const patchRequests: PatchRequest[] = []

  const fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
    const method = init?.method ?? 'GET'
    if (url.includes('/health')) return Promise.resolve(jsonResponse({ status: 'ok', today: '2026-04-13', timezone: 'UTC' }))
    if (url.includes('/actual-blocks/active')) return Promise.resolve(jsonResponse(null))
    if (url.endsWith('/projects')) return Promise.resolve(jsonResponse([]))
    if (url.endsWith('/task-types')) return Promise.resolve(jsonResponse(initialTasks.flatMap((task) => task.task_type ? [task.task_type] : [])))
    if (url.includes('/tasks?state=active')) {
      if (failedTaskReads > 0) {
        failedTaskReads -= 1
        return Promise.reject(new Error('Reconciliation unavailable'))
      }
      return Promise.resolve(jsonResponse({ items: serverTasks, timezone: 'UTC', server_now_iso: '2026-04-13T12:00:00Z' }))
    }
    if (url.includes('/days/2026-04-13') && !url.includes('/blocks')) {
      return Promise.resolve(jsonResponse({
        id: 1,
        date: '2026-04-13',
        created_at: '',
        updated_at: '',
        time_blocks: [],
        actual_blocks: [],
        meta: { timezone: 'UTC', today: '2026-04-13', server_now_iso: '2026-04-13T12:00:00Z' },
      }))
    }
    const taskMatch = url.match(/\/tasks\/(\d+)$/)
    if (taskMatch && method === 'PATCH') {
      const taskId = Number(taskMatch[1])
      const ready = Boolean(JSON.parse(String(init?.body)).ready_to_plan)
      return new Promise((resolve) => {
        patchRequests.push({
          taskId,
          ready,
          resolve: (task) => {
            serverTasks = serverTasks.map((current) => current.id === taskId ? task : current)
            resolve(jsonResponse(task))
          },
          reject: (status = 500, detail = 'Save failed') => resolve(jsonResponse({ detail }, status)),
        })
      })
    }
    return Promise.resolve(new Response('not found', { status: 404 }))
  })

  return {
    fetch,
    patchRequests,
    setServerTasks: (tasks: BattleTask[]) => { serverTasks = tasks },
    failNextTaskRead: () => { failedTaskReads += 1 },
  }
}

describe('Ready to Plan persistence resilience', () => {
  const originalFetch = globalThis.fetch

  afterEach(() => {
    globalThis.fetch = originalFetch
    vi.restoreAllMocks()
  })

  function setup() {
    const task = battleTask({ recurrence_kind: 'scheduled' })
    const transport = controllableTransport([task])
    globalThis.fetch = transport.fetch as typeof fetch
    const coordinator = new ReadinessCoordinator()
    coordinator.observeTasks([task])
    return { task, transport, coordinator }
  }

  it('serializes a reversal and prevents placement during a pending change', async () => {
    const { task, transport, coordinator } = setup()
    const save = coordinator.setReadyToPlan(task, true)
    void coordinator.setReadyToPlan(task, false)
    expect(coordinator.isSchedulable(task.id)).toBe(false)
    expect(transport.patchRequests).toHaveLength(1)
    transport.patchRequests[0].resolve({ ...task, version: 2, ready_to_plan: true })
    await waitFor(() => expect(transport.patchRequests).toHaveLength(2))
    expect(transport.patchRequests[1].ready).toBe(false)
    transport.patchRequests[1].resolve({ ...task, version: 3 })
    await save
    expect(coordinator.stateFor(task.id).desired).toBe(false)
    expect(coordinator.isSchedulable(task.id)).toBe(true)
  })

  it('keeps unchanged rows and changes only projected ones', async () => {
    const { task, coordinator } = setup()
    const other = { ...task, id: task.id + 1000, ready_to_plan: false }
    const row = { ...task, ready_to_plan: false }
    const [same] = coordinator.projectTasks([row])
    expect(same).toBe(row)
    const save = coordinator.setReadyToPlan(row, true)
    const [changed, unchanged] = coordinator.projectTasks([row, other])
    expect(changed).not.toBe(row)
    expect(changed.ready_to_plan).toBe(true)
    expect(unchanged).toBe(other)
    void save.catch(() => {})
  })

  it('keeps completion authoritative over stale results', async () => {
    const { task, transport, coordinator } = setup()
    const save = coordinator.setReadyToPlan(task, true)
    coordinator.observeTasks([completedBattleTask({ version: 3 })])
    transport.patchRequests[0].resolve({ ...task, version: 2, ready_to_plan: true })
    await save
    expect(coordinator.projectTask(task).ready_to_plan).toBe(false)
    expect(coordinator.isSchedulable(task.id)).toBe(false)
    expect(coordinator.stateFor(task.id).failure).toBeNull()
  })

  it.each([true, false])('retains retry when reconciliation is available = %s', async available => {
    const { task, transport, coordinator } = setup()
    const save = coordinator.setReadyToPlan(task, true)
    if (!available) transport.failNextTaskRead()
    transport.patchRequests[0].reject()
    await save
    expect(coordinator.stateFor(task.id).failure?.desired).toBe(true)
    const retry = coordinator.retry(task)
    transport.patchRequests[1].resolve({ ...task, ready_to_plan: true, version: 2 })
    await retry
    expect(coordinator.stateFor(task.id).failure).toBeNull()
    expect(coordinator.projectTask(task).ready_to_plan).toBe(true)
  })

  it('settles when reconciliation confirms a lost response', async () => {
    const { task, transport, coordinator } = setup()
    const save = coordinator.setReadyToPlan(task, true)
    transport.setServerTasks([{ ...task, ready_to_plan: true, version: 2 }])
    transport.patchRequests[0].reject()
    await save
    expect(coordinator.stateFor(task.id)).toMatchObject({ desired: true, failure: null })
  })
})
