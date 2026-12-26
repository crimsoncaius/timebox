import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { Layout } from '../../components/Layout'
import { TaskTypesPage } from './TaskTypesPage'

function jsonResponse(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function deletePreview(taskType: unknown, token = 'reviewed', goals: string[] = []) {
  return jsonResponse({ task_type: taskType, preview_token: token, goal_summaries: goals })
}

async function rowAction(user: ReturnType<typeof userEvent.setup>, name: string, action: 'Rename' | 'Merge' | 'Delete') {
  await user.click(await screen.findByRole('button', { name: `More actions for ${name}` }))
  await user.click(screen.getByRole('button', { name: `${action} ${name}` }))
}

describe('TaskTypesPage', () => {
  const originalFetch = globalThis.fetch

  beforeEach(() => {
    HTMLDialogElement.prototype.showModal = function () { this.setAttribute('open', '') }
    globalThis.fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
      const method = init?.method ?? 'GET'

      if (url.includes('/health')) {
        return Promise.resolve(
          jsonResponse({ status: 'ok', today: '2026-04-13', timezone: 'UTC' }),
        )
      }
      if (url.includes('/task-types') && method === 'GET') {
        return Promise.resolve(jsonResponse([]))
      }
      if (url.includes('/task-types') && method === 'POST') {
        const body = init?.body ? (JSON.parse(init.body as string) as { name: string }) : { name: '' }
        return Promise.resolve(
          jsonResponse({
            id: 1,
            name: body.name,
            created_at: '2026-01-01T00:00:00Z',
            updated_at: '2026-01-01T00:00:00Z',
          }),
        )
      }
      return Promise.resolve(new Response('not found', { status: 404 }))
    }) as typeof fetch
  })

  afterEach(() => {
    globalThis.fetch = originalFetch
    vi.restoreAllMocks()
  })

  function renderPage() {
    return render(
      <MemoryRouter>
        <Layout>
          <TaskTypesPage />
        </Layout>
      </MemoryRouter>,
    )
  }

  it.each([false, true])('resolves series-only deletion with cancellation and rejection: %s', async (reject) => {
    const user = userEvent.setup()
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
    HTMLDialogElement.prototype.close = function () { this.removeAttribute('open') }
    let deleted = false
    const deletes: string[] = []
    const fallback = globalThis.fetch
    globalThis.fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.includes('/task-types') && init?.method === 'DELETE') {
        deletes.push(url)
        deleted = !reject
        return Promise.resolve(reject
          ? jsonResponse({ detail: 'Task type still has saved subpaths' }, 409)
          : new Response(null, { status: 204 }))
      }
      const type = { id: 23, name: 'Routine', usage_count: 0, task_usage_count: 0,
        recurring_template_usage_count: 2, created_at: '', updated_at: '' }
      if (url.endsWith('/task-types/23/delete-preview')) return Promise.resolve(deletePreview(type))
      if (url.endsWith('/task-types')) return Promise.resolve(jsonResponse(deleted ? [] : [type]))
      return fallback(input, init)
    })
    renderPage()
    await rowAction(user, 'Routine', 'Delete')
    const dialog = await screen.findByRole('dialog')
    expect(dialog).toHaveTextContent('2 Recurring Task Series')
    expect(dialog).toHaveTextContent('Recurring Task Series remain, with their task type cleared.')
    expect(confirm).not.toHaveBeenCalled()
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    expect(deletes).toEqual([])
    await rowAction(user, 'Routine', 'Delete')
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: /Remove task type/ }))
    await waitFor(() => expect(deletes).toHaveLength(1))
    expect(deletes[0]).toContain('clear_task_references=true')
    expect(deletes[0]).not.toContain('cascade_blocks')
    expect(deletes[0]).not.toContain('migrate_blocks_to')
    if (reject) {
      expect(await screen.findByRole('alert')).toHaveTextContent('Task type still has saved subpaths')
      expect(screen.getByRole('button', { name: 'More actions for Routine' })).toBeInTheDocument()
    } else {
      await waitFor(() => expect(screen.queryByRole('button', { name: 'Delete Routine' })).not.toBeInTheDocument())
    }
  })

  it('discloses inactive task counts and restoration consequences before clearing', async () => {
    const user = userEvent.setup()
    const fallback = globalThis.fetch
    const deletes: string[] = []
    globalThis.fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.includes('/task-types') && init?.method === 'DELETE') {
        deletes.push(url)
        return Promise.resolve(new Response(null, { status: 204 }))
      }
      const type = { id: 24, name: 'research', usage_count: 0, task_usage_count: 6,
        active_task_usage_count: 1, archived_task_usage_count: 2, trashed_task_usage_count: 3,
        recurring_template_usage_count: 0, created_at: '', updated_at: '' }
      if (url.endsWith('/task-types/24/delete-preview')) return Promise.resolve(deletePreview(type))
      if (url.endsWith('/task-types')) return Promise.resolve(jsonResponse([type]))
      return fallback(input, init)
    })
    renderPage()
    await rowAction(user, 'research', 'Delete')
    const dialog = screen.getByRole('dialog')
    expect(dialog).toHaveTextContent('1 active task, 2 archived tasks, and 3 trashed tasks')
    expect(dialog).toHaveTextContent('Restoring archived or trashed tasks will not restore their type.')
    expect(dialog).toHaveTextContent('This cannot be undone.')
    expect(deletes).toEqual([])
    await user.click(within(dialog).getByRole('button', { name: /Remove task type/ }))
    await waitFor(() => expect(deletes).toHaveLength(1))
    expect(deletes[0]).toContain('clear_task_references=true')
  })

  it.each([
    { blocks: 0, migrate: false, action: 'Delete type and goals', params: { delete_goals: 'true' } },
    { blocks: 0, migrate: true, action: 'Retarget goals and delete type', params: { migrate_goals_to: '52' } },
    { blocks: 2, migrate: false, action: 'Delete type, time blocks and goals', params: { delete_goals: 'true', cascade_blocks: 'true' } },
    { blocks: 2, migrate: true, action: 'Move blocks, retarget goals and delete type', params: { migrate_goals_to: '52', migrate_blocks_to: '52' } },
  ])('resolves Time Goals and $blocks blocks with "$action"', async ({ blocks, migrate, action, params }) => {
    const user = userEvent.setup()
    const deletes: URL[] = []
    const fallback = globalThis.fetch
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
    globalThis.fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), 'http://timebox.test')
      if (url.pathname.endsWith('/task-types/51') && init?.method === 'DELETE') {
        deletes.push(url)
        return Promise.resolve(new Response(null, { status: 204 }))
      }
      const type = { id: 51, name: 'reading', usage_count: blocks, time_goal_usage_count: 2, created_at: '', updated_at: '' }
      if (url.pathname.endsWith('/task-types/51/delete-preview')) {
        return Promise.resolve(deletePreview(type, 'reviewed', ['30 min per day', '1 h per week']))
      }
      if (url.pathname.endsWith('/task-types')) {
        return Promise.resolve(jsonResponse([
          ...(!deletes.length ? [type] : []),
          { id: 52, name: 'learning', created_at: '', updated_at: '' },
        ]))
      }
      return fallback(input, init)
    })
    renderPage()
    await rowAction(user, 'reading', 'Delete')
    const dialog = screen.getByRole('dialog')
    expect(dialog).toHaveTextContent('2 Time Goals')
    expect(dialog).toHaveTextContent('active and ended goals')
    expect(dialog).toHaveTextContent('Historical progress is recalculated using the new type')
    expect(confirm).not.toHaveBeenCalled()
    const button = within(dialog).getByRole('button', { name: new RegExp(action, 'i') })
    if (migrate) {
      expect(button).toBeDisabled()
      await user.selectOptions(within(dialog).getByLabelText('Target task type'), '52')
    }
    await user.click(button)
    await waitFor(() => expect(screen.queryByRole('button', { name: 'More actions for reading' })).not.toBeInTheDocument())
    expect(deletes).toHaveLength(1)
    expect(Object.fromEntries(deletes[0].searchParams)).toEqual({ preview_token: 'reviewed', ...params })
  })

  it.each([0, 1])('discloses a newly added Time Goal after a deletion with %s existing blocks is rejected', async blocks => {
    const user = userEvent.setup()
    const fallback = globalThis.fetch
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
    let attempts = 0
    globalThis.fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), 'http://timebox.test')
      if (url.pathname.endsWith('/task-types/51') && init?.method === 'DELETE') {
        attempts += 1
        expect(Object.fromEntries(url.searchParams)).toEqual({
          preview_token: 'reviewed',
          ...(blocks ? { cascade_blocks: 'true' } : {}),
        })
        return Promise.resolve(jsonResponse({ detail: 'Review the updated details.' }, 412))
      }
      const type = { id: 51, name: 'reading', usage_count: blocks, time_goal_usage_count: attempts, created_at: '', updated_at: '' }
      if (url.pathname.endsWith('/task-types/51/delete-preview')) {
        return Promise.resolve(attempts ? deletePreview(type, 'updated', ['30 min per week']) : deletePreview(type))
      }
      if (url.pathname.endsWith('/task-types')) return Promise.resolve(jsonResponse([type]))
      return fallback(input, init)
    })
    renderPage()
    await rowAction(user, 'reading', 'Delete')
    if (blocks) {
      await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: /Delete type and all time blocks/ }))
      expect(confirm).not.toHaveBeenCalled()
    } else expect(confirm).toHaveBeenCalledOnce()
    expect(await screen.findByRole('button', { name: /and goals/ })).toBeEnabled()
    expect(screen.getByRole('dialog')).toHaveTextContent('1 Time Goal')
    expect(attempts).toBe(1)
  })

  it.each([
    ['merged-in goal', 'notes', ['1 h per week', '20 min per day']],
    ['different target', 'notes', ['1 h per week · 45 min per week from 2026-09-28']],
    ['identical replacement', 'notes', ['1 h per week']],
    ['renamed type', 'journal', ['1 h per week']],
    ['removed goal', 'notes', []],
  ] as const)('requires a new approval after a %s', async (_, name, goals) => {
    const user = userEvent.setup()
    const fallback = globalThis.fetch
    const deletes: URLSearchParams[] = []
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
    globalThis.fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), 'http://timebox.test')
      const type = { id: 51, name: deletes.length ? name : 'notes', created_at: 'original',
        time_goal_usage_count: deletes.length ? goals.length : 1 }
      if (url.pathname.endsWith('/task-types')) {
        return Promise.resolve(jsonResponse(deletes.length > 1 ? [] : [type, { id: 52, name: 'other' }]))
      }
      if (url.pathname.endsWith('/task-types/51/delete-preview')) {
        return Promise.resolve(deletes.length
          ? deletePreview(type, 'refreshed', [...goals])
          : deletePreview(type, 'original', ['1 h per week']))
      }
      if (url.pathname.endsWith('/task-types/51') && init?.method === 'DELETE') {
        deletes.push(url.searchParams)
        return Promise.resolve(deletes.length === 1
          ? jsonResponse({ detail: 'Review changed' }, 412)
          : new Response(null, { status: 204 }))
      }
      return fallback(input, init)
    })
    renderPage()
    await rowAction(user, 'notes', 'Delete')
    const original = within(await screen.findByRole('dialog'))
    await user.selectOptions(original.getByLabelText('Target task type'), '52')
    await user.click(original.getByRole('button', { name: /Delete type and goals/ }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Nothing was deleted')
    expect(deletes.map(params => params.get('preview_token'))).toEqual(['original'])
    const review = within(screen.getByRole('dialog'))
    expect(review.getByText(name)).toBeInTheDocument()
    if (goals.length) {
      expect(review.getAllByRole('listitem').map(item => item.textContent)).toEqual(goals)
      expect(review.getByRole('button', { name: /Retarget goals/ })).toBeDisabled()
    } else expect(review.queryByText(/and goals/)).not.toBeInTheDocument()
    expect(confirm).not.toHaveBeenCalled()
    await user.click(review.getByRole('button', { name: goals.length ? /Delete type and goals/ : /Remove task type/ }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(deletes.map(params => params.get('preview_token'))).toEqual(['original', 'refreshed'])
    expect(deletes[1].has('delete_goals')).toBe(Boolean(goals.length))
  })

  it.each(['missing', 'replaced', 'offline', 'incomplete'])('retires the stale review when its type is %s', async failure => {
    const user = userEvent.setup()
    const fallback = globalThis.fetch
    const type = { id: 51, name: 'notes', created_at: 'old', time_goal_usage_count: 1 }
    let attempts = 0
    globalThis.fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), 'http://timebox.test')
      if (url.pathname.endsWith('/task-types')) {
        return Promise.resolve(jsonResponse(attempts && failure === 'missing' ? [] : [type]))
      }
      if (url.pathname.endsWith('/task-types/51/delete-preview')) {
        if (attempts && failure === 'offline') return Promise.reject(new TypeError('Offline'))
        if (attempts && failure === 'incomplete') return Promise.resolve(deletePreview(type, 'updated', []))
        return Promise.resolve(deletePreview({ ...type, created_at: attempts ? 'new' : 'old' }, 'review', ['1 h per week']))
      }
      if (url.pathname.endsWith('/task-types/51') && init?.method === 'DELETE') {
        attempts++
        return Promise.resolve(jsonResponse({ detail: 'Task type not found' }, failure === 'missing' ? 404 : 412))
      }
      return fallback(input, init)
    })
    renderPage()
    await rowAction(user, 'notes', 'Delete')
    await user.click(await screen.findByRole('button', { name: /Delete type and goals/ }))
    expect(await screen.findByRole('alert')).toHaveTextContent(/not found|replaced|Cannot reach|Could not verify/)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(attempts).toBe(1)
    if (failure === 'missing') expect(screen.queryByLabelText('Task type notes')).not.toBeInTheDocument()
  })

  it('keeps the Task lists and projects beside Task Types', async () => {
    renderPage()

    const sidebar = await screen.findByRole('complementary', { name: 'Task lists and projects' })
    expect(within(sidebar).getByRole('link', { name: 'Task Types' })).toHaveAttribute('aria-current', 'page')
    expect(within(sidebar).getByRole('button', { name: 'All Tasks' })).toBeInTheDocument()
    expect(within(sidebar).getByRole('link', { name: 'Recurring' })).toBeInTheDocument()
  })

  it('discloses nested types, shows branch usage, and offers an explicit merge action', async () => {
    const user = userEvent.setup()
    const fallback = globalThis.fetch
    globalThis.fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      if (!String(input).endsWith('/task-types')) return fallback(input, init)
      return Promise.resolve(jsonResponse([
        { id: 1, name: 'work', task_usage_count: 1, created_at: '', updated_at: '' },
        { id: 2, name: 'work/reading', task_usage_count: 3, usage_count: 8, time_goal_usage_count: 2, created_at: '', updated_at: '' },
        { id: 3, name: 'personal', created_at: '', updated_at: '' },
      ]))
    })
    renderPage()

    const work = (await screen.findByRole('rowheader', { name: 'Task type work' })).closest('tr')!
    expect(within(work).getAllByRole('cell').slice(0, 3).map(cell => cell.textContent)).toEqual(['4', '8', '2'])
    expect(screen.getByRole('rowheader', { name: 'Task type work/reading' })).toHaveTextContent('reading')
    await user.click(within(work).getByRole('button', { name: 'Collapse work' }))
    expect(screen.queryByRole('rowheader', { name: 'Task type work/reading' })).not.toBeInTheDocument()
    const filter = screen.getByRole('searchbox', { name: 'Filter task types' })
    await user.type(filter, 'reading')
    expect(screen.getByRole('rowheader', { name: 'Task type work/reading' })).toBeInTheDocument()
    await user.clear(filter)
    expect(screen.queryByRole('rowheader', { name: 'Task type work/reading' })).not.toBeInTheDocument()

    const actions = within(work).getByRole('button', { name: 'More actions for work' })
    await user.click(actions)
    await user.tab()
    await user.keyboard('{Escape}')
    expect(actions).toHaveFocus()
    expect(actions).toHaveAttribute('aria-expanded', 'false')

    await rowAction(user, 'work', 'Merge')
    const dialog = screen.getByRole('dialog', { name: 'Merge task types' })
    const target = within(dialog).getByRole('combobox', { name: 'Task type to keep' })
    expect(within(target).queryByRole('option', { name: 'work/reading' })).not.toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Review merge' })).toBeDisabled()
    await user.selectOptions(target, 'personal')
    expect(within(dialog).getByRole('button', { name: 'Review merge' })).toBeEnabled()
  })

  it('renders the Task Types toolbar and empty state', async () => {
    renderPage()

    expect(await screen.findByRole('heading', { name: 'Task Types', level: 1 })).toBeInTheDocument()
    expect(screen.getByRole('searchbox', { name: 'Filter task types' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Add type' })).toBeInTheDocument()
    expect(await screen.findByText('No Task Types yet. Add one above before adding a Day block.')).toBeInTheDocument()
  })

  it('lists task types from GET /task-types', async () => {
    const user = userEvent.setup()
    globalThis.fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
      const method = init?.method ?? 'GET'
      if (url.includes('/health')) {
        return Promise.resolve(
          jsonResponse({ status: 'ok', today: '2026-04-13', timezone: 'UTC' }),
        )
      }
      if (url.includes('/task-types') && method === 'GET') {
        return Promise.resolve(
          jsonResponse([
            {
              id: 2,
              name: 'Deep work',
              created_at: '2026-01-01T00:00:00Z',
              updated_at: '2026-01-02T00:00:00Z',
            },
          ]),
        )
      }
      return Promise.resolve(new Response('not found', { status: 404 }))
    }) as typeof fetch

    renderPage()

    expect(await screen.findByLabelText('Task type Deep work')).toBeInTheDocument()
    await rowAction(user, 'Deep work', 'Rename')
    expect(await screen.findByRole('textbox', { name: 'Task type path' })).toHaveValue('Deep work')
  })

  it('POSTs new task type on Add', async () => {
    const user = userEvent.setup()
    const savedRows: Array<{
      id: number
      name: string
      created_at: string
      updated_at: string
    }> = []
    globalThis.fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
      const method = init?.method ?? 'GET'
      if (url.includes('/health')) {
        return Promise.resolve(
          jsonResponse({ status: 'ok', today: '2026-04-13', timezone: 'UTC' }),
        )
      }
      if (url.includes('/task-types') && method === 'GET') {
        return Promise.resolve(jsonResponse(savedRows))
      }
      if (url.includes('/task-types') && method === 'POST') {
        const body = init?.body ? (JSON.parse(init.body as string) as { name: string }) : { name: '' }
        const row = {
          id: 1,
          name: body.name,
          created_at: '2026-01-01T00:00:00Z',
          updated_at: '2026-01-01T00:00:00Z',
        }
        savedRows.length = 0
        savedRows.push(row)
        return Promise.resolve(jsonResponse(row))
      }
      return Promise.resolve(new Response('not found', { status: 404 }))
    }) as typeof fetch

    renderPage()

    await screen.findByRole('heading', { name: 'Task Types' })

    const input = screen.getByRole('searchbox', { name: 'Filter task types' })
    await user.type(input, 'work')
    await user.click(screen.getByRole('button', { name: 'Add type' }))
    expect(screen.getByRole('textbox', { name: 'New task type path' })).toHaveValue('work')
    await user.click(screen.getByRole('button', { name: 'Add' }))

    expect(globalThis.fetch).toHaveBeenCalledWith(
      expect.stringContaining('/task-types'),
      expect.objectContaining({
        method: 'POST',
        body: expect.stringContaining('"name":"work"'),
      }),
    )

    expect(await screen.findByLabelText('Task type work')).toBeInTheDocument()
    expect(input).toHaveValue('')
    await rowAction(user, 'work', 'Rename')
    expect(await screen.findByRole('textbox', { name: 'Task type path' })).toHaveValue('work')
  })

  it('filters saved types as the user types', async () => {
    const user = userEvent.setup()
    globalThis.fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
      const method = init?.method ?? 'GET'
      if (url.includes('/health')) {
        return Promise.resolve(
          jsonResponse({ status: 'ok', today: '2026-04-13', timezone: 'UTC' }),
        )
      }
      if (url.includes('/task-types') && method === 'GET') {
        return Promise.resolve(
          jsonResponse([
            { id: 1, name: 'coding', created_at: '', updated_at: '' },
            { id: 2, name: 'coding/ai', created_at: '', updated_at: '' },
            { id: 3, name: 'gym', created_at: '', updated_at: '' },
          ]),
        )
      }
      return Promise.resolve(new Response('not found', { status: 404 }))
    }) as typeof fetch

    renderPage()

    expect(await screen.findByLabelText('Task type coding')).toBeInTheDocument()
    expect(screen.getByLabelText('Task type gym')).toBeInTheDocument()

    const input = screen.getByRole('searchbox', { name: 'Filter task types' })
    await user.type(input, 'gym')

    expect(screen.getByLabelText('Task type gym')).toBeInTheDocument()
    expect(screen.queryByLabelText('Task type coding')).not.toBeInTheDocument()
  })

  it('shows no matching task types when the filter matches nothing', async () => {
    const user = userEvent.setup()
    globalThis.fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
      const method = init?.method ?? 'GET'
      if (url.includes('/health')) {
        return Promise.resolve(
          jsonResponse({ status: 'ok', today: '2026-04-13', timezone: 'UTC' }),
        )
      }
      if (url.includes('/task-types') && method === 'GET') {
        return Promise.resolve(
          jsonResponse([{ id: 1, name: 'work', created_at: '', updated_at: '' }]),
        )
      }
      return Promise.resolve(new Response('not found', { status: 404 }))
    }) as typeof fetch

    renderPage()

    await screen.findByLabelText('Task type work')

    const input = screen.getByRole('searchbox', { name: 'Filter task types' })
    await user.type(input, 'nomatchxyz')

    expect(screen.getByText('No matching task types.')).toBeInTheDocument()
  })

  it('clearing the filter shows all saved types again', async () => {
    const user = userEvent.setup()
    globalThis.fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
      const method = init?.method ?? 'GET'
      if (url.includes('/health')) {
        return Promise.resolve(
          jsonResponse({ status: 'ok', today: '2026-04-13', timezone: 'UTC' }),
        )
      }
      if (url.includes('/task-types') && method === 'GET') {
        return Promise.resolve(
          jsonResponse([
            { id: 1, name: 'coding', created_at: '', updated_at: '' },
            { id: 3, name: 'gym', created_at: '', updated_at: '' },
          ]),
        )
      }
      return Promise.resolve(new Response('not found', { status: 404 }))
    }) as typeof fetch

    renderPage()

    expect(await screen.findByLabelText('Task type coding')).toBeInTheDocument()

    const input = screen.getByRole('searchbox', { name: 'Filter task types' })
    await user.type(input, 'gym')
    expect(screen.queryByLabelText('Task type coding')).not.toBeInTheDocument()

    await user.clear(input)
    expect(screen.getByLabelText('Task type coding')).toBeInTheDocument()
    expect(screen.getByLabelText('Task type gym')).toBeInTheDocument()
  })

  it('refetches task types after rename updates descendant paths', async () => {
    const user = userEvent.setup()
    let rows = [
      { id: 1, name: 'coding', created_at: '', updated_at: 'a' },
      { id: 2, name: 'coding/ai', created_at: '', updated_at: 'b' },
    ]
    globalThis.fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
      const method = init?.method ?? 'GET'
      if (url.includes('/health')) {
        return Promise.resolve(
          jsonResponse({ status: 'ok', today: '2026-04-13', timezone: 'UTC' }),
        )
      }
      if (url.includes('/task-types') && method === 'GET') {
        return Promise.resolve(jsonResponse(rows))
      }
      if (url.includes('/task-types') && method === 'PATCH') {
        rows = [
          { id: 1, name: 'development', created_at: '', updated_at: 'c' },
          { id: 2, name: 'development/ai', created_at: '', updated_at: 'd' },
        ]
        return Promise.resolve(jsonResponse(rows[0]))
      }
      return Promise.resolve(new Response('not found', { status: 404 }))
    }) as typeof fetch

    renderPage()
    await rowAction(user, 'coding', 'Rename')
    const input = await screen.findByRole('textbox', { name: 'Task type path' })
    await user.clear(input)
    await user.type(input, 'development')
    await user.tab()
    expect(screen.getByLabelText('Task type coding/ai')).toBeInTheDocument()
    expect(screen.getByText('development/ai')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Save' }))

    expect(await screen.findByLabelText('Task type development/ai')).toBeInTheDocument()
  })

  it('preserves an unused task type when permanent deletion is cancelled', async () => {
    const user = userEvent.setup()
    vi.spyOn(window, 'confirm').mockReturnValue(false)
    globalThis.fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
      const method = init?.method ?? 'GET'
      if (url.includes('/health')) {
        return Promise.resolve(
          jsonResponse({ status: 'ok', today: '2026-04-13', timezone: 'UTC' }),
        )
      }
      if (url.endsWith('/task-types/2/delete-preview')) return Promise.resolve(deletePreview({
        id: 2, name: 'Deep work', created_at: '', updated_at: '',
      }))
      if (url.includes('/task-types') && method === 'GET') {
        return Promise.resolve(
          jsonResponse([
            {
              id: 2,
              name: 'Deep work',
              usage_count: 0,
              task_usage_count: 0,
              created_at: '',
              updated_at: '',
            },
          ]),
        )
      }
      return Promise.resolve(new Response('not found', { status: 404 }))
    }) as typeof fetch

    renderPage()
    expect(await screen.findByLabelText('Task type Deep work')).toBeInTheDocument()

    await rowAction(user, 'Deep work', 'Delete')

    expect(window.confirm).toHaveBeenCalledWith(
      'Permanently delete “Deep work”? This cannot be undone.',
    )
    expect(globalThis.fetch).not.toHaveBeenCalledWith(
      expect.stringContaining('/task-types/2'),
      expect.objectContaining({ method: 'DELETE' }),
    )
    expect(screen.getByLabelText('Task type Deep work')).toBeInTheDocument()
  })

  it('permanently deletes an unused task type after confirmation', async () => {
    const user = userEvent.setup()
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    let rows = [
      {
        id: 2,
        name: 'Deep work',
        usage_count: 0,
        task_usage_count: 0,
        created_at: '',
        updated_at: '',
      },
    ]
    globalThis.fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
      const method = init?.method ?? 'GET'
      if (url.includes('/health')) {
        return Promise.resolve(
          jsonResponse({ status: 'ok', today: '2026-04-13', timezone: 'UTC' }),
        )
      }
      if (url.endsWith('/task-types/2/delete-preview')) return Promise.resolve(deletePreview(rows[0]))
      if (url.includes('/task-types') && method === 'GET') {
        return Promise.resolve(jsonResponse(rows))
      }
      if (url.endsWith('/task-types/2?preview_token=reviewed') && method === 'DELETE') {
        rows = []
        return Promise.resolve(new Response(null, { status: 204 }))
      }
      return Promise.resolve(new Response('not found', { status: 404 }))
    }) as typeof fetch

    renderPage()
    expect(await screen.findByLabelText('Task type Deep work')).toBeInTheDocument()

    await rowAction(user, 'Deep work', 'Delete')

    expect(window.confirm).toHaveBeenCalledWith(
      'Permanently delete “Deep work”? This cannot be undone.',
    )
    await waitFor(() => {
      expect(globalThis.fetch).toHaveBeenCalledWith(
        expect.stringContaining('/task-types/2?preview_token=reviewed'),
        expect.objectContaining({ method: 'DELETE' }),
      )
      expect(screen.queryByLabelText('Task type Deep work')).not.toBeInTheDocument()
    })
  })
  it('keeps failed rename draft and cancels without saving; protects unspecified', async () => {
    const user = userEvent.setup()
    const rows = [{ id: 1, name: 'coding', created_at: '', updated_at: '' }, { id: 2, name: 'unspecified', created_at: '', updated_at: '' }]
    globalThis.fetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.includes('/task-types') && init?.method === 'PATCH') return Promise.resolve(jsonResponse({ detail: 'A task type with this path already exists' }, 422))
      if (url.includes('/task-types')) return Promise.resolve(jsonResponse(rows))
      if (url.includes('/projects')) return Promise.resolve(jsonResponse([]))
      return Promise.resolve(jsonResponse({ today: '2026-04-13', timezone: 'UTC' }))
    }) as typeof fetch
    renderPage()
    await rowAction(user, 'coding', 'Rename')
    expect(screen.queryByRole('button', { name: 'More actions for unspecified' })).not.toBeInTheDocument()
    const field = screen.getByRole('textbox', { name: 'Task type path' })
    await user.clear(field)
    await user.type(field, 'exercise')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('already exists')
    expect(field).toHaveValue('exercise')
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.getByLabelText('Task type coding')).toBeInTheDocument()
  })

})
