import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useNavigate } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { BattlePlanPage } from './BattlePlanPage'
import { TaskDetailPanel } from './TaskDetailPanel'
import { api } from '../../lib/api'
import type { BattleTask, Project, Subtask, TaskType } from '../../lib/api'

const project: Project = {
  id: 7,
  name: 'Atlas',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
}

const taskType: TaskType = {
  id: 3,
  name: 'work/deep',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
  usage_count: 0,
  task_usage_count: 1,
}

function task(overrides: Partial<BattleTask> = {}): BattleTask {
  return {
    id: 11,
    parent_id: null,
    project_id: 7,
    project,
    task_type_id: 3,
    task_type: taskType,
    title: 'Draft launch brief',
    description: 'Gather the context',
    status: 'open',
    urgency: 'high',
    importance: 'medium',
    deadline_date: '2099-08-15',
    deadline_at: null,
    reminder_at: null,
    reminder_delivered_at: null,
    reminder_skipped_at: null,
    position: 0,
    archived_at: null,
    deleted_at: null,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    overdue: false,
    subtasks: [],
    ...overrides,
  }
}

function response(data: unknown, status = 200) {
  return status === 204
    ? new Response(null, { status })
    : new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } })
}

function subtask(overrides: Partial<Subtask> = {}): Subtask {
  return { id: 21, parent_task_id: 11, title: 'Check figures', checked: false, effectively_resolved: false, position: 0, created_at: '', updated_at: '', ...overrides }
}

function shortDate(value: string) {
  return new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', timeZone: 'UTC' })
    .format(new Date(`${value}T12:00:00Z`))
}

function HistoryControls() {
  const navigate = useNavigate()
  return (
    <>
      <button type="button" onClick={() => void navigate(-1)}>History back</button>
      <button type="button" onClick={() => void navigate(1)}>History forward</button>
      <button type="button" onClick={() => void navigate('/battle-plan?task=12')}>Open reminder task</button>
    </>
  )
}

describe('BattlePlanPage', () => {
  const originalFetch = globalThis.fetch
  let activeTasks: BattleTask[]
  let trashTasks: BattleTask[]
  let failNextMove: boolean
  let failNextCreate: boolean
  let failNextRestore: boolean
  let failNextSubtaskCheck: boolean
  let restoreGate: Promise<void> | null
  let activeListReads: number
  let taskTimezone: string

  it.each([null, 7])('moves a task from project %s and persists the assignment after remount', async (source) => {
    activeTasks = [task({ project_id: source, project: source ? project : null })]
    const user = userEvent.setup()
    const view = render(<MemoryRouter><BattlePlanPage /></MemoryRouter>)
    await user.click(await screen.findByLabelText('Actions for Draft launch brief'))
    await user.click(screen.getByRole('button', { name: 'Move to project' }))
    await user.selectOptions(screen.getByLabelText('Destination'), source ? '' : '7')
    await user.click(screen.getByRole('button', { name: 'Move' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(activeTasks[0].project_id).toBe(source ? null : 7)
    expect(globalThis.fetch).toHaveBeenCalledWith(expect.stringMatching(/\/tasks\/11$/), expect.objectContaining({ method: 'PATCH', body: JSON.stringify({ project_id: source ? null : 7 }) }))
    view.unmount()
    render(<MemoryRouter><BattlePlanPage /></MemoryRouter>)
    const card = await screen.findByRole('article', { name: 'Move Draft launch brief' })
    expect(within(card).getByText(source ? 'Admin' : 'Atlas')).toBeInTheDocument()
  })

  it('cancels destination selection without saving', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter><BattlePlanPage /></MemoryRouter>)
    await user.click(await screen.findByLabelText('Actions for Draft launch brief'))
    await user.click(screen.getByRole('button', { name: 'Move to project' }))
    await user.selectOptions(screen.getByLabelText('Destination'), '')
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(activeTasks[0].project_id).toBe(7)
    expect(vi.mocked(globalThis.fetch).mock.calls.some(([, init]) => init?.method === 'PATCH')).toBe(false)
  })

  it('loads saved changes for the open task when Change History is expanded', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/battle-plan?task=11']}><BattlePlanPage /></MemoryRouter>)
    const panel = await screen.findByRole('dialog', { name: 'Task details' })
    expect(globalThis.fetch).not.toHaveBeenCalledWith(expect.stringContaining('/change-history'), expect.anything())
    await user.click(within(panel).getByText('Change History'))
    expect(await within(panel).findByText('Created Draft launch brief')).toBeVisible()
    expect(globalThis.fetch).toHaveBeenCalledWith(expect.stringMatching(/\/change-history\?limit=50&task_id=11$/), expect.anything())
  })

  it('keeps the saved assignment on failure and allows retry', async () => {
    failNextMove = true
    const user = userEvent.setup()
    render(<MemoryRouter><BattlePlanPage /></MemoryRouter>)
    await user.click(await screen.findByLabelText('Actions for Draft launch brief'))
    await user.click(screen.getByRole('button', { name: 'Move to project' }))
    await user.selectOptions(screen.getByLabelText('Destination'), '')
    await user.click(screen.getByRole('button', { name: 'Move' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Move failed')
    expect(activeTasks[0].project_id).toBe(7)
    expect(document.querySelector('[data-task-id="11"]')).toHaveTextContent('Atlas')
    await user.click(screen.getByRole('button', { name: 'Move' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(activeTasks[0].project_id).toBeNull()
  })

  it.each(['card', 'detail'])('renames a checked subtask from the %s without toggling it', async (surface) => {
    activeTasks = [task({ subtasks: [subtask({ checked: true })] })]
    const user = userEvent.setup()
    render(<MemoryRouter><BattlePlanPage /></MemoryRouter>)
    const card = await screen.findByRole('article', { name: 'Move Draft launch brief' })
    if (surface === 'card') await user.click(within(card).getByRole('button', { name: /1 of 1 subtasks/ }))
    else await user.click(card)
    await user.click(screen.getByRole('button', { name: 'Rename subtask Check figures' }))
    const input = screen.getByRole('textbox', { name: 'Subtask title' })
    await user.clear(input)
    await user.type(input, '  Verify totals  ')
    await user.keyboard('{Enter}')
    await waitFor(() => expect(screen.queryByRole('textbox', { name: 'Subtask title' })).not.toBeInTheDocument())
    expect(activeTasks[0].subtasks[0]).toMatchObject({ title: 'Verify totals', checked: true })
    expect(globalThis.fetch).toHaveBeenCalledWith(expect.stringMatching(/\/tasks\/21$/), expect.objectContaining({ method: 'PATCH', body: JSON.stringify({ title: 'Verify totals' }) }))
    expect(screen.getByRole('checkbox', { name: 'Uncheck subtask Verify totals' })).toBeChecked()
  })

  beforeEach(() => {
    HTMLDialogElement.prototype.showModal = function () { this.setAttribute('open', '') }
    localStorage.clear()
    activeTasks = [task()]
    trashTasks = []
    failNextMove = false
    failNextCreate = false
    failNextRestore = false
    failNextSubtaskCheck = false
    restoreGate = null
    activeListReads = 0
    taskTimezone = 'UTC'
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
      const method = init?.method ?? 'GET'
      if (url.includes('/health')) return response({ status: 'ok', today: '2026-08-15', timezone: 'UTC' })
      if (url.endsWith('/projects') && method === 'GET') return response([project])
      if (url.endsWith('/task-types') && method === 'GET') return response([taskType])
      if (url.includes('/change-history?limit=50&task_id=11')) return response({ next_before: null, items: [{
        id: 31, source: 'manual', occurred_at: '2026-08-15T12:00:00Z', summary: 'Created Draft launch brief',
        details: [], needs_review: false, review_id: null,
      }] })
      if (url.includes('/tasks?state=active')) {
        activeListReads += 1
        return response({ items: activeTasks, timezone: taskTimezone, server_now_iso: '2026-08-15T12:00:00Z' })
      }
      if (url.includes('/tasks?state=trash')) {
        return response({ items: trashTasks, timezone: 'UTC', server_now_iso: '2026-08-15T12:00:00Z' })
      }
      if (url.includes('/tasks?state=archived')) {
        return response({ items: [], timezone: 'UTC', server_now_iso: '2026-08-15T12:00:00Z' })
      }
      if (url.endsWith('/tasks') && method === 'POST') {
        if (failNextCreate) {
          failNextCreate = false
          return response({ detail: 'Could not add task' }, 500)
        }
        const body = JSON.parse(String(init?.body)) as Partial<BattleTask> & { title: string }
        const created = task({
          id: 12,
          title: body.title,
          description: body.description ?? '',
          status: body.status === 'blocked' ? 'open' : body.status ?? 'open',
          is_blocked: body.is_blocked || body.status === 'blocked',
          parent_id: body.parent_id ?? null,
          project_id: body.project_id ?? null,
          project: body.project_id === project.id ? project : null,
          task_type_id: body.task_type_id ?? null,
          task_type: body.task_type_id === taskType.id ? taskType : null,
          urgency: body.urgency ?? null,
          importance: body.importance ?? null,
          deadline_date: body.deadline_date ?? null,
          deadline_at: body.deadline_at ?? null,
          reminder_at: body.reminder_at ?? null,
        })
        if (body.parent_id != null) {
          activeTasks = activeTasks.map((row) => row.id === body.parent_id
            ? { ...row, subtasks: [...row.subtasks, subtask({ id: created.id, parent_task_id: row.id, title: created.title, position: row.subtasks.length })] }
            : row)
        } else {
          activeTasks = [...activeTasks, created]
        }
        return response(created, 201)
      }
      if (/\/tasks\/\d+\/complete$/.test(url) && method === 'POST') {
        const id = Number(url.split('/').at(-2))
        let completed: BattleTask | undefined
        activeTasks = activeTasks.map((row) => {
          if (row.id === id) {
            completed = { ...row, status: 'completed', is_blocked: false }
            return completed
          }
          return row
        })
        return response({ task: completed, undo_token: `undo-${id}`, removed_planned_block_ids: [] })
      }
      if (/\/tasks\/\d+\/reopen$/.test(url) && method === 'POST') {
        const id = Number(url.split('/').at(-2))
        let reopened: BattleTask | undefined
        activeTasks = activeTasks.map((row) => {
          if (row.id === id) {
            reopened = { ...row, status: 'open' }
            return reopened
          }
          return row
        })
        return response(reopened)
      }
      if (/\/tasks\/\d+$/.test(url) && method === 'PATCH') {
        const body = JSON.parse(String(init?.body)) as Partial<BattleTask>
        if ('project_id' in body && failNextMove) { failNextMove = false; return response({ detail: 'Move failed' }, 500) }
        const id = Number(url.split('/').pop())
        let patched: BattleTask | undefined
        activeTasks = activeTasks.map((row) => {
          if (row.id === id) {
            patched = { ...row, ...body }
            if ('project_id' in body) patched.project = body.project_id === project.id ? project : null
            if (body.status === 'blocked') patched = { ...patched, status: 'open', is_blocked: true }
            return patched
          }
          if (row.subtasks.some((item) => item.id === id)) {
            patched = task({ id, parent_id: row.id, title: body.title })
            return { ...row, subtasks: row.subtasks.map((item) => item.id === id ? { ...item, title: body.title! } : item) }
          }
          return row
        })
        return response(patched)
      }
      if (/\/tasks\/\d+\/permanent$/.test(url) && method === 'DELETE') {
        const id = Number(url.split('/').at(-2))
        trashTasks = trashTasks.filter((row) => row.id !== id)
        return response(undefined, 204)
      }
      if (/\/tasks\/\d+$/.test(url) && method === 'DELETE') {
        const id = Number(url.split('/').pop())
        const trashed = activeTasks.find((row) => row.id === id)
        if (trashed) {
          activeTasks = activeTasks.filter((row) => row.id !== id)
          trashTasks = [...trashTasks, { ...trashed, deleted_at: '2026-08-15T12:00:00Z' }]
        } else {
          trashTasks = trashTasks.filter((row) => row.id !== id)
        }
        return response(trashed)
      }
      if (/\/tasks\/\d+\/restore$/.test(url) && method === 'POST') {
        if (restoreGate) await restoreGate
        if (failNextRestore) {
          failNextRestore = false
          return response({ detail: 'Restore is temporarily unavailable' }, 503)
        }
        const id = Number(url.split('/').at(-2))
        const restored = trashTasks.find((row) => row.id === id)
        trashTasks = trashTasks.filter((row) => row.id !== id)
        if (restored) activeTasks = [...activeTasks, { ...restored, deleted_at: null }]
        return response(undefined, 204)
      }
      const subtaskAction = /\/subtasks\/(\d+)\/(check|uncheck)$/.exec(url)
      if (subtaskAction && method === 'POST') {
        if (failNextSubtaskCheck) {
          failNextSubtaskCheck = false
          return response({ detail: 'Could not update subtask. Please retry.' }, 500)
        }
        const id = Number(subtaskAction[1])
        const checked = subtaskAction[2] === 'check'
        let updated: Subtask | undefined
        activeTasks = activeTasks.map((row) => ({ ...row, subtasks: row.subtasks.map((item) => item.id === id ? (updated = { ...item, checked, effectively_resolved: checked }) : item) }))
        return response(updated)
      }
      return response({ detail: 'not found' }, 404)
    }) as typeof fetch
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
    globalThis.fetch = originalFetch
    vi.restoreAllMocks()
  })

  it('waits for the initial collection before offering project creation', async () => {
    render(<MemoryRouter initialEntries={['/battle-plan']}><BattlePlanPage /></MemoryRouter>)
    expect(screen.getByText('Loading Tasks…')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'New project' })).not.toBeInTheDocument()
    expect(await screen.findByRole('button', { name: 'New project' })).toBeEnabled()
    expect(screen.getByRole('button', { name: 'Atlas' })).toBeInTheDocument()
  })

  it('renders the four columns and balanced task summary', async () => {
    render(<MemoryRouter initialEntries={['/battle-plan']}><BattlePlanPage /></MemoryRouter>)
    expect(await screen.findByText('Draft launch brief')).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'To Do tasks' })).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Active tasks' })).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Blocked tasks' })).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Done tasks' })).toBeInTheDocument()
    expect(screen.getByTitle('work/deep')).toHaveTextContent('deep')
    expect(screen.getByLabelText('Urgency: high')).toHaveTextContent('U↑')
    expect(screen.queryByText('0/0')).not.toBeInTheDocument()
  })

  it('defaults to List on compact screens and carries search and filters when switching to Board', async () => {
    vi.stubGlobal('matchMedia', vi.fn((query: string) => ({
      matches: query === '(width < 1100px)',
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })))
    activeTasks = [
      task(),
      task({ id: 12, title: 'Review launch draft', urgency: 'low' }),
      task({ id: 13, title: 'File invoices' }),
    ]
    const user = userEvent.setup()
    render(<MemoryRouter><BattlePlanPage /></MemoryRouter>)

    await screen.findByText('Draft launch brief')
    expect(screen.getByRole('button', { name: 'List' })).toHaveAttribute('aria-pressed', 'true')
    await user.type(screen.getByRole('searchbox', { name: 'Filter tasks' }), 'LAUNCH draft')
    await user.click(screen.getByText('Filter', { exact: true }))
    await user.click(within(screen.getByRole('group', { name: 'Urgency filter' })).getByRole('button', { name: 'high' }))
    expect(screen.getByText('Filter (1)')).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Board' }))

    expect(screen.getByRole('button', { name: 'Board' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByText('Draft launch brief')).toBeVisible()
    expect(screen.queryByText('Review launch draft')).not.toBeInTheDocument()
    expect(screen.queryByText('File invoices')).not.toBeInTheDocument()
  })

  it('keeps completed tasks in a counted strip and restores them on expand', async () => {
    activeTasks = [task(), task({ id: 12, title: 'Already done', status: 'completed' })]
    const user = userEvent.setup()
    render(<MemoryRouter><BattlePlanPage /></MemoryRouter>)

    const completed = await screen.findByText('Already done')
    expect(completed).toBeVisible()
    await user.click(screen.getByLabelText('Display'))
    await user.click(screen.getByRole('checkbox', { name: 'Collapse Done' }))
    expect(screen.queryByText('Already done')).not.toBeInTheDocument()

    await user.click(within(screen.getByRole('region', { name: 'Done tasks' })).getByRole('button', { name: 'Expand Done (1)' }))
    expect(screen.getByText('Already done')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Reopen Task' })).toBeEnabled()
  })

  it('keeps a saved blocked condition visible after reopening and reloading without changing underlying progress', async () => {
    activeTasks = [task({ status: 'in_progress', is_blocked: false })]
    const user = userEvent.setup()
    const view = render(<MemoryRouter initialEntries={['/battle-plan?task=11']}><BattlePlanPage /></MemoryRouter>)
    await user.selectOptions(await screen.findByLabelText('Status'), 'blocked')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    const column = screen.getByRole('region', { name: 'Blocked tasks' })
    expect(within(column).getByRole('heading', { name: 'Draft launch brief' })).toBeInTheDocument()
    expect(activeTasks[0]).toMatchObject({ status: 'in_progress', is_blocked: true })
    await user.click(within(column).getByRole('heading', { name: 'Draft launch brief' }))
    expect(screen.getByLabelText('Status')).toHaveValue('blocked')
    await user.type(screen.getByLabelText('Description'), ' — updated while blocked')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(activeTasks[0]).toMatchObject({ status: 'in_progress', is_blocked: true, description: 'Gather the context — updated while blocked' })
    view.unmount()
    render(<MemoryRouter initialEntries={['/battle-plan?task=11']}><BattlePlanPage /></MemoryRouter>)
    expect(await screen.findByLabelText('Status')).toHaveValue('blocked')
  })

  it.each(['open', 'in_progress'])('explicitly clears the blocked condition when the editor selects %s', async (status) => {
    activeTasks = [task({ is_blocked: true })]
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/battle-plan?task=11']}><BattlePlanPage /></MemoryRouter>)
    expect(await screen.findByLabelText('Status')).toHaveValue('blocked')
    await user.selectOptions(screen.getByLabelText('Status'), status)
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(activeTasks[0]).toMatchObject({ status, is_blocked: false })
    expect(within(screen.getByRole('region', { name: 'Blocked tasks' })).queryByRole('heading', { name: 'Draft launch brief' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('heading', { name: 'Draft launch brief' }))
    expect(screen.getByLabelText('Status')).toHaveValue(status)
  })

  it('creates a blocked task using the independent condition returned by the API', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/battle-plan']}><BattlePlanPage /></MemoryRouter>)
    await user.click(await screen.findByLabelText('Add Blocked task'))
    await user.type(screen.getByLabelText('Task title'), 'Waiting for review')
    await user.click(screen.getByRole('button', { name: 'Add task' }))
    const column = screen.getByRole('region', { name: 'Blocked tasks' })
    expect(await within(column).findByRole('heading', { name: 'Waiting for review' })).toBeInTheDocument()
    expect(activeTasks.find((row) => row.title === 'Waiting for review')).toMatchObject({ status: 'open', is_blocked: true })
  })

  it('types a new Task title without remounting or refetching Tasks', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/battle-plan?task=11']}><BattlePlanPage /></MemoryRouter>)
    const dialog = await screen.findByRole('dialog', { name: 'Task details' })
    await user.click(screen.getByLabelText('Add To Do task'))
    const composer = screen.getByRole('form', { name: 'New task' })
    const title = within(composer).getByLabelText('Task title')
    const listsAfterOpen = activeListReads

    await user.type(title, 'Prepare review')

    expect(screen.getByRole('form', { name: 'New task' })).toBe(composer)
    expect(screen.getByRole('dialog', { name: 'Task details' })).toBe(dialog)
    expect(title).toHaveValue('Prepare review')
    expect(title).toHaveFocus()
    expect(activeListReads).toBe(listsAfterOpen)
  })

  it('types an existing Task title without remounting or refetching Tasks', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/battle-plan?task=11']}><BattlePlanPage /></MemoryRouter>)
    const dialog = await screen.findByRole('dialog', { name: 'Task details' })
    const title = within(dialog).getByLabelText('Title')
    const listsAfterOpen = activeListReads

    await user.type(title, ' extra')

    expect(screen.getByRole('dialog', { name: 'Task details' })).toBe(dialog)
    expect(title).toHaveValue('Draft launch brief extra')
    expect(title).toHaveFocus()
    expect(activeListReads).toBe(listsAfterOpen)
  })

  it('checks a Subtask without reloading Tasks', async () => {
    activeTasks = [task({ subtasks: [subtask()] })]
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/battle-plan?task=11']}><BattlePlanPage /></MemoryRouter>)
    const dialog = await screen.findByRole('dialog', { name: 'Task details' })
    const listsAfterOpen = activeListReads
    await user.click(within(dialog).getByRole('checkbox', { name: 'Check subtask Check figures' }))
    expect(await within(dialog).findByRole('checkbox', { name: 'Uncheck subtask Check figures' })).toBeChecked()
    expect(activeListReads).toBe(listsAfterOpen)
  })

  it('trashes a Task without reloading Tasks', async () => {
    const user = userEvent.setup()
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    render(<MemoryRouter initialEntries={['/battle-plan?task=11']}><BattlePlanPage /></MemoryRouter>)
    const trash = await screen.findByRole('button', { name: 'Move to Trash' })
    const listsAfterOpen = activeListReads
    await user.click(trash)
    expect(await screen.findByRole('status', { name: 'Trash undo' })).toBeInTheDocument()
    expect(screen.queryByRole('dialog', { name: 'Task details' })).not.toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Draft launch brief' })).not.toBeInTheDocument()
    expect(activeListReads).toBe(listsAfterOpen)
  })

  it('shows a failed subtask check inside the dialog and permits retry', async () => {
    activeTasks = [task({ subtasks: [subtask()] })]
    failNextSubtaskCheck = true
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/battle-plan?task=11']}><BattlePlanPage /></MemoryRouter>)
    const dialog = await screen.findByRole('dialog', { name: 'Task details' })
    await user.click(within(dialog).getByRole('checkbox', { name: 'Check subtask Check figures' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Could not update subtask. Please retry.')
    expect(within(dialog).getByRole('checkbox', { name: 'Check subtask Check figures' })).not.toBeChecked()
    await user.click(within(dialog).getByRole('checkbox', { name: 'Check subtask Check figures' }))
    expect(await within(dialog).findByRole('checkbox', { name: 'Uncheck subtask Check figures' })).toBeChecked()
    expect(within(dialog).queryByRole('alert')).not.toBeInTheDocument()
  })

  it('labels recurring Task Occurrences and Quota Trackers without marking one-off Tasks', async () => {
    activeTasks = [
      task({
        id: 11,
        title: 'Weekly planning occurrence',
        recurring_template_id: 7,
        recurring_template_title: 'Weekly planning',
        recurrence_kind: 'scheduled',
      }),
      task({
        id: 12,
        title: 'Exercise quota',
        recurring_template_id: 8,
        recurring_template_title: 'Exercise three times',
        recurrence_kind: 'quota_parent',
      }),
      task({ id: 13, title: 'One-off task' }),
      task({
        id: 14,
        title: 'Nested session task',
        parent_id: 12,
        recurring_template_id: 8,
        recurring_template_title: 'Exercise three times',
        recurrence_kind: 'quota_session',
      }),
    ]

    render(<MemoryRouter initialEntries={['/battle-plan']}><BattlePlanPage /></MemoryRouter>)

    const occurrenceCard = (await screen.findByText('Weekly planning occurrence')).closest('article')
    const quotaCard = screen.getByText('Exercise quota').closest('article')
    const oneOffCard = screen.getByText('One-off task').closest('article')
    const sessionCard = screen.getByText('Nested session task').closest('article')
    expect(occurrenceCard).not.toBeNull()
    expect(quotaCard).not.toBeNull()
    expect(oneOffCard).not.toBeNull()
    expect(sessionCard).not.toBeNull()
    expect(within(occurrenceCard!).getByLabelText('Recurring Task Occurrence from Weekly planning')).toHaveTextContent('Recurring')
    expect(within(quotaCard!).getByLabelText('Quota Tracker from Recurring Task Series Exercise three times')).toHaveTextContent('Recurring')
    expect(within(oneOffCard!).queryByText('Recurring')).not.toBeInTheDocument()
    expect(within(sessionCard!).queryByText('Recurring')).not.toBeInTheDocument()
  })

  it('renders planned metadata before Due and keeps the planned row passive', async () => {
    const user = userEvent.setup()
    activeTasks = [task({ planned_dates: ['2026-08-14', '2026-08-15', '2026-08-17'] })]
    render(<MemoryRouter initialEntries={['/battle-plan']}><BattlePlanPage /></MemoryRouter>)

    const planned = await screen.findByLabelText(`Planned Today · ${shortDate('2026-08-15')} +2`)
    const due = screen.getByText(shortDate('2099-08-15'))
    expect(planned.compareDocumentPosition(due) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()

    await user.click(planned)
    expect(screen.getByRole('dialog', { name: 'Task details' })).toBeInTheDocument()
  })

  it('shows five planned dates in details, expands inline, and links every date to Day', async () => {
    const user = userEvent.setup()
    activeTasks = [task({
      planned_dates: [
        '2026-08-13', '2026-08-14', '2026-08-15', '2026-08-16',
        '2026-08-17', '2026-08-18', '2026-08-19',
      ],
    })]
    render(<MemoryRouter initialEntries={['/battle-plan?task=11']}><BattlePlanPage /></MemoryRouter>)

    const section = await screen.findByRole('region', { name: 'Planned Dates' })
    expect(within(section).getAllByRole('link')).toHaveLength(5)
    expect(within(section).getByRole('link', { name: `Today · ${shortDate('2026-08-15')}` })).toHaveAttribute('href', '/day/2026-08-15')
    expect(within(section).getByRole('button', { name: 'Show all (7)' })).toBeInTheDocument()

    await user.click(within(section).getByRole('button', { name: 'Show all (7)' }))
    expect(within(section).getAllByRole('link')).toHaveLength(7)
    expect(within(section).getByRole('button', { name: 'Show less' })).toBeInTheDocument()
  })

  it('uses Active without a separate planning control on the card or detail', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/battle-plan']}><BattlePlanPage /></MemoryRouter>)
    await user.click(await screen.findByRole('heading', { name: 'Draft launch brief' }))
    await user.selectOptions(await screen.findByLabelText('Status'), 'in_progress')
    expect(screen.queryByRole('button', { name: /Ready to Plan/ })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(activeTasks[0].status).toBe('in_progress'))
    expect(activeTasks[0].ready_to_plan).toBeFalsy()
  })

  it('quick-adds an Admin task from All Tasks', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/battle-plan']}><BattlePlanPage /></MemoryRouter>)
    await user.click(await screen.findByLabelText('Add To Do task'))
    await user.type(screen.getByLabelText('Task title'), 'Pay invoice{Enter}')
    expect(await screen.findByText('Pay invoice')).toBeInTheDocument()
    expect(globalThis.fetch).toHaveBeenCalledWith(
      expect.stringContaining('/tasks'),
      expect.objectContaining({
        method: 'POST',
        body: expect.stringContaining('"project_id":null'),
      }),
    )
  })

  it('saves a reminder without a deadline and preserves it through deadline edits', async () => {
    activeTasks = [task({ deadline_date: null })]
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/battle-plan']}><BattlePlanPage /></MemoryRouter>)
    await user.click(await screen.findByText('Draft launch brief'))
    expect(screen.getByLabelText('Reminder date')).not.toBeVisible()
    await user.click(screen.getByLabelText('Edit reminder'))
    await user.click(screen.getByLabelText('Edit deadline'))
    expect(screen.getByLabelText('Reminder time')).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Reminder date'), { target: { value: '2099-09-19' } })
    expect(screen.getByLabelText('Deadline time')).toBeDisabled()
    await user.click(within(screen.getByRole('group', { name: 'Deadline quick dates' })).getByRole('button', { name: 'Tomorrow' }))
    expect(screen.getByLabelText('Deadline date')).toHaveValue('2026-08-16')
    fireEvent.change(screen.getByLabelText('Deadline time'), { target: { value: '17:30' } })
    expect(screen.getByLabelText('Reminder date')).toHaveValue('2099-09-19')
    expect(screen.getByLabelText('Reminder time')).toHaveValue('09:00')
    await user.click(screen.getByRole('button', { name: 'Remove time' }))
    expect(screen.getByLabelText('Deadline date')).toHaveValue('2026-08-16')
    await user.click(screen.getByRole('button', { name: 'Clear deadline' }))
    expect(screen.getByLabelText('Reminder date')).toHaveValue('2099-09-19')
    expect(screen.getByLabelText('Reminder time')).toHaveValue('09:00')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(globalThis.fetch).toHaveBeenCalledWith(
      expect.stringMatching(/\/tasks\/11$/),
      expect.objectContaining({ method: 'PATCH', body: JSON.stringify({ reminder_at: '2099-09-19T09:00:00.000Z' }) }),
    ))
  })

  it('hides an expired reminder control, preserves its timestamp, and blocks a new past reminder', async () => {
    activeTasks = [task({ deadline_date: null, reminder_at: '2000-01-01T12:00:42Z' })]
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/battle-plan']}><BattlePlanPage /></MemoryRouter>)
    await user.click(await screen.findByText('Draft launch brief'))
    await user.type(screen.getByLabelText('Title'), ' edited')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(globalThis.fetch).toHaveBeenCalledWith(
      expect.stringMatching(/\/tasks\/11$/),
      expect.objectContaining({ method: 'PATCH', body: JSON.stringify({ title: 'Draft launch brief edited' }) }),
    ))
    expect(activeTasks[0].reminder_at).toBe('2000-01-01T12:00:42Z')
    await user.click(await screen.findByText('Draft launch brief edited'))
    await user.click(screen.getByLabelText('Edit reminder'))
    expect(screen.getByLabelText('Reminder date')).toHaveValue('')
    expect(screen.getByLabelText('Reminder time')).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Reminder date'), { target: { value: '2001-01-01' } })
    fireEvent.change(screen.getByLabelText('Reminder time'), { target: { value: '09:00' } })
    expect(screen.getByRole('alert')).toHaveTextContent('Reminder must be in the future')
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
  })

  it('keeps the deadline time on a new date and converts it using the Reporting Time Zone', async () => {
    taskTimezone = 'Asia/Singapore'
    activeTasks = [task({ deadline_date: null, deadline_at: '2099-09-20T13:45:31Z', reminder_at: '2099-09-20T12:00:42Z' })]
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/battle-plan']}><BattlePlanPage /></MemoryRouter>)
    await user.click(await screen.findByText('Draft launch brief'))
    await user.click(screen.getByLabelText('Edit deadline'))
    expect(screen.getByLabelText('Deadline time')).toHaveValue('21:45')
    await user.click(within(screen.getByRole('group', { name: 'Deadline quick dates' })).getByRole('button', { name: 'Next week' }))
    expect(screen.getByLabelText('Deadline date')).toHaveValue('2026-08-22')
    expect(screen.getByLabelText('Deadline time')).toHaveValue('21:45')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(activeTasks[0]).toMatchObject({
      deadline_date: null, deadline_at: '2026-08-22T13:45:00.000Z', reminder_at: '2099-09-20T12:00:42Z',
    }))
  })

  it('clears a saved deadline and reminder without resending the title', async () => {
    activeTasks = [task({ reminder_at: '2099-08-15T12:00:00Z' })]
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/battle-plan?task=11']}><BattlePlanPage /></MemoryRouter>)
    await user.type(await screen.findByLabelText('Title'), '  ')
    await user.click(screen.getByLabelText('Edit deadline'))
    await user.click(screen.getByRole('button', { name: 'Clear deadline' }))
    await user.click(screen.getByLabelText('Edit reminder'))
    await user.click(screen.getByRole('button', { name: 'Clear reminder' }))
    activeTasks[0] = { ...activeTasks[0], title: 'Other title' }
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(activeTasks[0]).toMatchObject({ title: 'Other title', deadline_date: null, deadline_at: null, reminder_at: null })
  })

  it('completes a Task without patching the unchanged draft', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/battle-plan?task=11']}><BattlePlanPage /></MemoryRouter>)
    await user.selectOptions(await screen.findByLabelText('Status'), 'completed')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('status', { name: 'Task completion undo' })).toBeVisible()
    expect(globalThis.fetch).not.toHaveBeenCalledWith(
      expect.stringMatching(/\/tasks\/11$/),
      expect.objectContaining({ method: 'PATCH' }),
    )
  })

  it.each([
    { field: 'Title', value: '  Revised brief  ', patch: { title: 'Revised brief' } },
    { field: 'Description', value: 'New notes', patch: { description: 'New notes' } },
    { field: 'Description', value: '', patch: { description: '' } },
  ])('saves $field as $value with Done and keeps the other tab’s changes', async ({ field, value, patch }) => {
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/battle-plan?task=11']}><BattlePlanPage /></MemoryRouter>)
    await user.selectOptions(await screen.findByLabelText('Status'), 'completed')
    fireEvent.change(screen.getByLabelText(field), { target: { value } })
    const otherEdit = field === 'Title' ? { description: 'Other notes' } : { title: 'Other title' }
    activeTasks = [task(otherEdit)]
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('status', { name: 'Task completion undo' })).toBeVisible()
    expect(activeTasks[0]).toMatchObject({ ...otherEdit, ...patch, status: 'completed' })
    expect(globalThis.fetch).toHaveBeenCalledWith(
      expect.stringMatching(/\/tasks\/11$/),
      expect.objectContaining({ method: 'PATCH', body: JSON.stringify(patch) }),
    )
  })

  it.each([false, true])('uses the opening draft after a Task refresh (planner sync %s)', async (sync) => {
    const user = userEvent.setup()
    const patch = vi.fn()
    const panel = (row: BattleTask) => (
      <MemoryRouter>
        <TaskDetailPanel
          task={row} readinessPending={false} projects={[project]} taskTypes={[taskType]}
          timezone="UTC" serverNowIso="2026-08-15T12:00:00Z"
          onPatch={patch} onRename={sync ? vi.fn() : undefined} onClose={vi.fn()}
          onSetCompletion={vi.fn()} onAddSubtask={vi.fn()}
          onSetSubtaskChecked={vi.fn()} onTrash={vi.fn()} onCreateTaskTypePath={vi.fn()}
        />
      </MemoryRouter>
    )
    const view = render(panel(task()))
    await user.clear(screen.getByLabelText('Description'))
    view.rerender(panel(task({ title: 'Other title', status: 'in_progress', deadline_date: null, urgency: 'low' })))
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(patch).toHaveBeenCalledWith(11, { description: '' })
  })

  it('keeps task edits local until Save and commits only the changes', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/battle-plan']}><BattlePlanPage /></MemoryRouter>)
    await user.click(await screen.findByText('Draft launch brief'))
    expect(screen.getByRole('dialog', { name: 'Task details' })).toBeInTheDocument()
    await user.selectOptions(screen.getByLabelText('Status'), 'blocked')
    await user.click(within(screen.getByRole('radiogroup', { name: 'Urgency' })).getByRole('radio', { name: 'Low' }))
    expect(globalThis.fetch).not.toHaveBeenCalledWith(
      expect.stringMatching(/\/tasks\/11$/),
      expect.objectContaining({ method: 'PATCH' }),
    )
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(globalThis.fetch).toHaveBeenCalledWith(
      expect.stringMatching(/\/tasks\/11$/),
      expect.objectContaining({
        method: 'PATCH',
        body: JSON.stringify({ is_blocked: true, urgency: 'low' }),
      }),
    ))
    await waitFor(() => {
      expect(screen.queryByRole('dialog', { name: 'Task details' })).not.toBeInTheDocument()
    })
  })

  it('guards unsaved edits and restores focus after the dialog closes', async () => {
    const user = userEvent.setup()
    const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)
    render(<MemoryRouter initialEntries={['/battle-plan']}><BattlePlanPage /></MemoryRouter>)
    const card = await screen.findByRole('button', { name: 'Move Draft launch brief' })
    card.focus()
    await user.keyboard('{Enter}')
    await user.type(screen.getByLabelText('Title'), ' updated')

    await user.click(screen.getByRole('button', { name: 'Close task details' }))
    expect(screen.getByRole('dialog', { name: 'Task details' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Close task details' }))

    expect(confirm).toHaveBeenCalledTimes(2)
    expect(screen.queryByRole('dialog', { name: 'Task details' })).not.toBeInTheDocument()
    expect(card).toHaveFocus()
  })

  it('opens task details from the full-card keyboard target', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/battle-plan']}><BattlePlanPage /></MemoryRouter>)

    const card = await screen.findByRole('button', { name: 'Move Draft launch brief' })
    card.focus()
    await user.keyboard('{Enter}')

    expect(screen.getByRole('dialog', { name: 'Task details' })).toBeInTheDocument()
  })

  it('keeps task details synchronized with browser history', async () => {
    const user = userEvent.setup()
    render(
      <MemoryRouter initialEntries={['/battle-plan']}>
        <BattlePlanPage />
        <HistoryControls />
      </MemoryRouter>,
    )

    await user.click(await screen.findByText('Draft launch brief'))
    expect(screen.getByRole('dialog', { name: 'Task details' })).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'History back' }))
    await waitFor(() => {
      expect(screen.queryByRole('dialog', { name: 'Task details' })).not.toBeInTheDocument()
    })

    await user.click(screen.getByRole('button', { name: 'History forward' }))
    expect(await screen.findByRole('dialog', { name: 'Task details' })).toBeInTheDocument()
  })

  it('keeps the selected collection synchronized with browser history', async () => {
    const user = userEvent.setup()
    render(
      <MemoryRouter initialEntries={['/battle-plan']}>
        <BattlePlanPage />
        <HistoryControls />
      </MemoryRouter>,
    )

    await screen.findByText('Draft launch brief')
    await user.click(screen.getByRole('button', { name: 'Archive' }))
    expect(await screen.findByRole('heading', { name: 'Archive' })).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'History back' }))
    expect(await screen.findByRole('heading', { name: 'All Tasks' })).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'History forward' }))
    expect(await screen.findByRole('heading', { name: 'Archive' })).toBeInTheDocument()
  })

  it('opens the requested task when in-app navigation changes the query', async () => {
    const user = userEvent.setup()
    activeTasks = [
      task(),
      task({ id: 12, title: 'Follow up from reminder', position: 1 }),
    ]
    render(
      <MemoryRouter initialEntries={['/battle-plan?task=11']}>
        <BattlePlanPage />
        <HistoryControls />
      </MemoryRouter>,
    )

    expect(await screen.findByLabelText('Title')).toHaveValue('Draft launch brief')
    await user.click(screen.getByRole('button', { name: 'Open reminder task' }))
    await waitFor(() => {
      expect(screen.getByLabelText('Title')).toHaveValue('Follow up from reminder')
    })
  })

  it('names the trashed Task in one actionable polite notice', async () => {
    const user = userEvent.setup()
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    render(<MemoryRouter initialEntries={['/battle-plan?task=11']}><BattlePlanPage /></MemoryRouter>)

    await user.click(await screen.findByRole('button', { name: 'Move to Trash' }))

    const notice = await screen.findByRole('status', { name: 'Trash undo' })
    expect(notice).toHaveTextContent('Draft launch brief moved to Trash')
    expect(within(notice).getByRole('button', { name: 'Undo' })).toBeEnabled()
    expect(within(notice).getByRole('button', { name: 'Dismiss' })).toBeEnabled()
    expect(screen.getAllByText(/moved to Trash/i)).toHaveLength(1)
  })

  it('replaces Task Completion Undo with Trash Undo without reviving the older notice', async () => {
    const user = userEvent.setup()
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    activeTasks = [task(), task({ id: 12, title: 'Follow up from reminder', position: 1 })]
    render(<MemoryRouter initialEntries={['/battle-plan']}><BattlePlanPage /><HistoryControls /></MemoryRouter>)

    await user.click((await screen.findAllByRole('button', { name: 'Complete Task' }))[0]!)
    const completion = await screen.findByRole('status', { name: 'Task completion undo' })
    expect(completion).toHaveTextContent('Draft launch brief completed')
    expect(within(completion).getByRole('button', { name: 'Undo' })).toBeEnabled()

    await user.click(screen.getByRole('button', { name: 'Open reminder task' }))
    await user.click(await screen.findByRole('button', { name: 'Move to Trash' }))
    expect(await screen.findByRole('status', { name: 'Trash undo' })).toHaveTextContent('Follow up from reminder')
    expect(screen.queryByRole('status', { name: 'Task completion undo' })).not.toBeInTheDocument()
    await user.click(within(screen.getByRole('status', { name: 'Trash undo' })).getByRole('button', { name: 'Dismiss' }))
    expect(screen.queryByRole('status', { name: 'Task completion undo' })).not.toBeInTheDocument()
  })

  it('clears Task Completion Undo when that same Task is reopened ordinarily', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/battle-plan']}><BattlePlanPage /></MemoryRouter>)
    await user.click((await screen.findAllByRole('button', { name: 'Complete Task' }))[0]!)
    expect(await screen.findByRole('status', { name: 'Task completion undo' })).toBeInTheDocument()
    await user.click(await screen.findByRole('button', { name: 'Reopen Task' }))
    expect(screen.queryByRole('status', { name: 'Task completion undo' })).not.toBeInTheDocument()
  })

  it('consumes the web Undo opportunity after three seconds and fades for 150 ms', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    render(<MemoryRouter initialEntries={['/battle-plan?task=11']}><BattlePlanPage /></MemoryRouter>)
    const trash = await screen.findByRole('button', { name: 'Move to Trash' })
    vi.useFakeTimers()
    await act(async () => {
      fireEvent.click(trash)
      await Promise.resolve()
      await Promise.resolve()
    })
    const notice = screen.getByRole('status', { name: 'Trash undo' })

    await act(async () => { vi.advanceTimersByTime(3_000) })
    expect(within(notice).getByRole('button', { name: 'Undo' })).toBeDisabled()
    expect(notice).toHaveClass('opacity-0')

    await act(async () => { vi.advanceTimersByTime(150) })
    expect(screen.queryByRole('status', { name: 'Trash undo' })).not.toBeInTheDocument()
  })

  it('counts only visible, unhovered, unfocused web exposure', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    render(<MemoryRouter initialEntries={['/battle-plan?task=11']}><BattlePlanPage /></MemoryRouter>)
    const trash = await screen.findByRole('button', { name: 'Move to Trash' })
    vi.useFakeTimers()
    await act(async () => {
      fireEvent.click(trash)
      await Promise.resolve()
      await Promise.resolve()
    })
    const notice = screen.getByRole('status', { name: 'Trash undo' })
    const undo = within(notice).getByRole('button', { name: 'Undo' })

    await act(async () => { vi.advanceTimersByTime(750) })
    fireEvent.mouseEnter(notice)
    await act(async () => { vi.advanceTimersByTime(20_000) })
    expect(undo).toBeEnabled()
    fireEvent.mouseLeave(notice)
    await act(async () => { vi.advanceTimersByTime(750) })

    Object.defineProperty(document, 'visibilityState', { configurable: true, value: 'hidden' })
    fireEvent(document, new Event('visibilitychange'))
    await act(async () => { vi.advanceTimersByTime(20_000) })
    expect(undo).toBeEnabled()
    Object.defineProperty(document, 'visibilityState', { configurable: true, value: 'visible' })
    fireEvent(document, new Event('visibilitychange'))
    await act(async () => { vi.advanceTimersByTime(750) })

    fireEvent.focus(undo)
    await act(async () => { vi.advanceTimersByTime(20_000) })
    expect(undo).toBeEnabled()
    fireEvent.blur(undo, { relatedTarget: document.body })
    await act(async () => { vi.advanceTimersByTime(750) })
    expect(undo).toBeDisabled()
  })

  it('removes an expired web notice immediately when reduced motion is requested', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    vi.stubGlobal('matchMedia', vi.fn().mockReturnValue({
      matches: true,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    }))
    render(<MemoryRouter initialEntries={['/battle-plan?task=11']}><BattlePlanPage /></MemoryRouter>)
    const trash = await screen.findByRole('button', { name: 'Move to Trash' })
    vi.useFakeTimers()
    await act(async () => {
      fireEvent.click(trash)
      await Promise.resolve()
      await Promise.resolve()
    })

    await act(async () => { vi.advanceTimersByTime(3_000) })

    expect(screen.queryByRole('status', { name: 'Trash undo' })).not.toBeInTheDocument()
  })

  it('starts exactly one restore and exposes progress until it succeeds', async () => {
    const user = userEvent.setup()
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    let releaseRestore = () => {}
    restoreGate = new Promise<void>((resolve) => { releaseRestore = resolve })
    render(<MemoryRouter initialEntries={['/battle-plan?task=11']}><BattlePlanPage /></MemoryRouter>)
    await user.click(await screen.findByRole('button', { name: 'Move to Trash' }))
    const notice = await screen.findByRole('status', { name: 'Trash undo' })
    const undo = within(notice).getByRole('button', { name: 'Undo' })

    fireEvent.click(undo)
    fireEvent.click(undo)

    expect(within(notice).getByRole('button', { name: 'Restoring Draft launch brief' })).toBeDisabled()
    expect(within(notice).getByRole('button', { name: 'Dismiss' })).toBeDisabled()
    expect(vi.mocked(globalThis.fetch).mock.calls.filter(([input]) => String(input).includes('/tasks/11/restore'))).toHaveLength(1)

    releaseRestore()
    await waitFor(() => expect(screen.queryByRole('status', { name: 'Trash undo' })).not.toBeInTheDocument())
  })

  it('keeps a failed restore available for Retry or Dismiss', async () => {
    const user = userEvent.setup()
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    render(<MemoryRouter initialEntries={['/battle-plan?task=11']}><BattlePlanPage /></MemoryRouter>)
    await user.click(await screen.findByRole('button', { name: 'Move to Trash' }))
    failNextRestore = true
    await user.click(within(screen.getByRole('status', { name: 'Trash undo' })).getByRole('button', { name: 'Undo' }))

    const failure = await screen.findByRole('alert', { name: 'Trash undo failed' })
    expect(failure).toHaveTextContent('Could not restore Draft launch brief')
    expect(failure).toHaveTextContent('Restore is temporarily unavailable')
    await user.click(within(failure).getByRole('button', { name: 'Retry' }))

    await waitFor(() => expect(screen.queryByLabelText('Trash undo')).not.toBeInTheDocument())
  })

  it('keeps a newer Trash notice when an older Undo finishes', async () => {
    const user = userEvent.setup()
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    activeTasks = [task(), task({ id: 12, title: 'Follow up from reminder', position: 1 })]
    let releaseRestore = () => {}
    restoreGate = new Promise<void>((resolve) => { releaseRestore = resolve })
    render(
      <MemoryRouter initialEntries={['/battle-plan?task=11']}>
        <BattlePlanPage />
        <HistoryControls />
      </MemoryRouter>,
    )
    await user.click(await screen.findByRole('button', { name: 'Move to Trash' }))
    fireEvent.click(within(await screen.findByRole('status', { name: 'Trash undo' })).getByRole('button', { name: 'Undo' }))

    await user.click(screen.getByRole('button', { name: 'Open reminder task' }))
    await user.click(await screen.findByRole('button', { name: 'Move to Trash' }))
    expect(await screen.findByRole('status', { name: 'Trash undo' })).toHaveTextContent('Follow up from reminder moved to Trash')

    releaseRestore()
    await act(async () => { await restoreGate })

    expect(screen.getByRole('status', { name: 'Trash undo' })).toHaveTextContent('Follow up from reminder moved to Trash')
  })

  it('invalidates a matching notice when the Task is restored from Trash', async () => {
    const user = userEvent.setup()
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    render(<MemoryRouter initialEntries={['/battle-plan?task=11']}><BattlePlanPage /></MemoryRouter>)
    await user.click(await screen.findByRole('button', { name: 'Move to Trash' }))
    await user.click(screen.getByRole('button', { name: 'Trash' }))
    const trashedTask = await screen.findByText('Draft launch brief')

    await user.click(within(trashedTask.closest('article')!).getByRole('button', { name: 'Restore' }))

    expect(screen.queryByLabelText('Trash undo')).not.toBeInTheDocument()
  })

  it('invalidates a matching notice when the Task is permanently deleted', async () => {
    const user = userEvent.setup()
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    render(<MemoryRouter initialEntries={['/battle-plan?task=11']}><BattlePlanPage /></MemoryRouter>)
    await user.click(await screen.findByRole('button', { name: 'Move to Trash' }))
    await user.click(screen.getByRole('button', { name: 'Trash' }))
    const trashedTask = await screen.findByText('Draft launch brief')

    await user.click(within(trashedTask.closest('article')!).getByRole('button', { name: 'Delete permanently' }))

    expect(screen.queryByLabelText('Trash undo')).not.toBeInTheDocument()
  })

  it('Dismiss removes the notice without restoring the Task', async () => {
    const user = userEvent.setup()
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    render(<MemoryRouter initialEntries={['/battle-plan?task=11']}><BattlePlanPage /></MemoryRouter>)
    await user.click(await screen.findByRole('button', { name: 'Move to Trash' }))

    await user.click(within(await screen.findByRole('status', { name: 'Trash undo' })).getByRole('button', { name: 'Dismiss' }))

    expect(screen.queryByLabelText('Trash undo')).not.toBeInTheDocument()
    expect(vi.mocked(globalThis.fetch).mock.calls.some(([input]) => String(input).includes('/tasks/11/restore'))).toBe(false)
  })

  it('preserves the notice within Tasks and discards it after leaving', async () => {
    const user = userEvent.setup()
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    render(
      <MemoryRouter initialEntries={['/battle-plan?task=11']}>
        <HistoryControls />
        <Routes>
          <Route path="/battle-plan" element={<BattlePlanPage />} />
          <Route path="/day/:date" element={<p>Day page</p>} />
        </Routes>
      </MemoryRouter>,
    )
    await user.click(await screen.findByRole('button', { name: 'Move to Trash' }))
    await user.click(screen.getByRole('button', { name: 'Archive' }))
    expect(screen.getByRole('status', { name: 'Trash undo' })).toBeInTheDocument()

    await user.click(screen.getByRole('link', { name: 'Day' }))
    expect(await screen.findByText('Day page')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'History back' }))

    await screen.findByRole('heading', { name: 'Archive' })
    expect(screen.queryByLabelText('Trash undo')).not.toBeInTheDocument()
  })

  it('does not persist the notice across a page reload', async () => {
    const user = userEvent.setup()
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    const page = render(<MemoryRouter initialEntries={['/battle-plan?task=11']}><BattlePlanPage /></MemoryRouter>)
    await user.click(await screen.findByRole('button', { name: 'Move to Trash' }))
    expect(await screen.findByLabelText('Trash undo')).toBeInTheDocument()

    page.unmount()
    render(<MemoryRouter initialEntries={['/battle-plan']}><BattlePlanPage /></MemoryRouter>)

    await screen.findByRole('heading', { name: 'All Tasks' })
    expect(screen.queryByLabelText('Trash undo')).not.toBeInTheDocument()
  })

  it('keeps task status dragging enabled when tasks are sorted by deadline', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/battle-plan']}><BattlePlanPage /></MemoryRouter>)
    await screen.findByText('Draft launch brief')

    await user.click(screen.getByLabelText('Display'))
    await user.selectOptions(screen.getByLabelText('Sort tasks'), 'deadline')

    expect(screen.getByText('Draft launch brief').closest('article')).toHaveAttribute(
      'aria-label',
      'Move Draft launch brief',
    )
  })

  it('creates a richly configured task and renders its relative deadline', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/battle-plan']}><BattlePlanPage /></MemoryRouter>)
    await user.click(await screen.findByLabelText('Add To Do task'))
    const composer = screen.getByRole('form', { name: 'New task' })
    await user.type(within(composer).getByLabelText('Task title'), 'Prepare review #Atlas !low ~medium')
    await user.type(within(composer).getByLabelText('Task description'), 'Bring the draft')
    expect(within(composer).getByTitle('Location: Atlas')).toBeInTheDocument()
    expect(within(composer).getByText('Low')).toBeInTheDocument()
    expect(within(composer).getByText('Medium')).toBeInTheDocument()
    await user.clear(within(composer).getByLabelText('Task type'))
    await user.type(within(composer).getByLabelText('Task type'), 'work/deep')
    await user.click(within(composer).getByRole('option', { name: /deep/i }))
    await user.click(within(composer).getByRole('button', { name: 'Urgency' }))
    await user.click(within(composer).getByRole('menuitemradio', { name: 'High' }))
    await user.click(within(composer).getByRole('button', { name: 'Due' }))
    await user.click(within(composer).getByRole('menuitemradio', { name: 'Today' }))
    await user.click(within(composer).getByRole('button', { name: 'Add task' }))

    expect(await screen.findByText('Prepare review')).toBeInTheDocument()
    expect(screen.getByText('Today')).toBeInTheDocument()
    expect(globalThis.fetch).toHaveBeenCalledWith(
      expect.stringContaining('/tasks'),
      expect.objectContaining({
        method: 'POST',
        body: expect.stringMatching(/"project_id":7.*"task_type_id":3.*"urgency":"high".*"importance":"medium".*"deadline_date":"2026-08-15"/),
      }),
    )
  })

  it('saves the inferred type the draft shows', async () => {
    const user = userEvent.setup()
    const request = vi.spyOn(api, 'recommendTaskType').mockResolvedValue({
      reason: 'recommended', task_type_id: 3, confidence: null, new_path: null, alternatives: [],
    })
    try {
      render(<MemoryRouter initialEntries={['/battle-plan']}><BattlePlanPage /></MemoryRouter>)
      await user.click(await screen.findByLabelText('Add To Do task'))
      await user.type(screen.getByLabelText('Task title'), 'Write abstract')
      await screen.findByRole('img', { name: 'Inferred' }, { timeout: 3000 })
      await user.click(screen.getByRole('button', { name: 'Add task' }))
      await waitFor(() => expect(globalThis.fetch).toHaveBeenCalledWith(expect.stringMatching(/\/tasks$/),
        expect.objectContaining({ method: 'POST', body: expect.stringContaining('"task_type_id":3') })))
    } finally { request.mockRestore() }
  })

  it('sends Unset for a Task that already has no type', async () => {
    const user = userEvent.setup()
    activeTasks = [task({ task_type_id: null, task_type: null })]
    render(<MemoryRouter initialEntries={['/battle-plan?task=11']}><BattlePlanPage /></MemoryRouter>)
    const panel = await screen.findByRole('dialog', { name: 'Task details' })
    await user.click(within(panel).getByRole('combobox', { name: 'Task type' }))
    await user.click(within(panel).getByRole('option', { name: 'Unset' }))
    await user.click(within(panel).getByRole('button', { name: /save/i }))
    await waitFor(() => expect(globalThis.fetch).toHaveBeenCalledWith(expect.stringMatching(/\/tasks\/11$/),
      expect.objectContaining({ method: 'PATCH', body: JSON.stringify({ task_type_id: null }) })))
  })

  it('keeps a failed task draft open and supports Escape cancellation', async () => {
    const user = userEvent.setup()
    render(<MemoryRouter initialEntries={['/battle-plan']}><BattlePlanPage /></MemoryRouter>)
    await user.click(await screen.findByLabelText('Add To Do task'))
    const title = screen.getByLabelText('Task title')
    await user.type(title, 'Retry me')
    failNextCreate = true
    await user.click(screen.getByRole('button', { name: 'Add task' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('Could not add task')
    expect(screen.getByLabelText('Task title')).toHaveValue('Retry me')
    await user.type(screen.getByLabelText('Task title'), '{Escape}')
    expect(screen.queryByRole('form', { name: 'New task' })).not.toBeInTheDocument()
  })

  it('expands, toggles, and adds subtasks without opening task details', async () => {
    const user = userEvent.setup()
    activeTasks = [task({
      deadline_date: '2026-08-15',
      subtasks: [subtask()],
    })]
    render(<MemoryRouter initialEntries={['/battle-plan']}><BattlePlanPage /></MemoryRouter>)

    await user.click(await screen.findByRole('button', { name: '0 of 1 subtasks completed for Draft launch brief' }))
    screen.getByRole('region', { name: 'Subtasks for Draft launch brief' })
    expect(screen.getByText('Today')).toBeInTheDocument()

    await user.click(screen.getByLabelText('Check subtask Check figures'))
    await waitFor(() => expect(screen.getByRole('button', { name: '1 of 1 subtasks completed for Draft launch brief' })).toBeInTheDocument())
    expect(screen.queryByRole('dialog', { name: 'Task details' })).not.toBeInTheDocument()

    await user.type(screen.getByLabelText('New subtask for Draft launch brief'), 'Send notes')
    await user.click(screen.getByLabelText('Add subtask to Draft launch brief'))
    expect(await screen.findByText('Send notes')).toBeInTheDocument()
  })
})
