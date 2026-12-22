import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { StrictMode } from 'react'
import * as planner from './lib/plannerSession'
import { AppRoutes } from './App'

function jsonResponse(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

describe('App routing', () => {
  const originalFetch = globalThis.fetch

  beforeEach(() => {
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
      if (url.includes('/days/2026-04-13') && !url.includes('/blocks')) {
        return Promise.resolve(
          jsonResponse({
            id: 1,
            date: '2026-04-13',
            created_at: '2026-01-01T00:00:00Z',
            updated_at: '2026-01-01T00:00:00Z',
            time_blocks: [],
            actual_blocks: [],
            meta: {
              timezone: 'UTC',
              today: '2026-04-13',
              server_now_iso: '2026-04-13T12:00:00Z',
            },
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

  it('reports Day once per visit without sending the date or query', async () => {
    vi.spyOn(planner, 'plannerSession').mockReturnValue({
      accountId: 'alice', analytics: true, generation: 1, timezone: 'UTC',
      signal: new AbortController().signal, accessToken: () => 'synthetic',
      signOut: vi.fn(), recheck: vi.fn(), reauthenticate: vi.fn(),
    })
    render(<StrictMode><MemoryRouter initialEntries={['/day/2026-04-13?private=text']}>
      <AppRoutes />
    </MemoryRouter></StrictMode>)
    await screen.findByRole('link', { name: 'Day' })
    const views = vi.mocked(fetch).mock.calls.filter(([url]) => String(url).includes('/analytics/'))
    expect(views).toEqual([['/api/analytics/screen?page=day', expect.objectContaining({ method: 'POST' })]])
  })

  it('puts Settings in the header and removes search and notification placeholders', async () => {
    render(
      <MemoryRouter initialEntries={['/day/2026-04-13']}>
        <AppRoutes />
      </MemoryRouter>,
    )

    await screen.findByRole('link', { name: 'Day' })

    const banner = screen.getByRole('banner')
    expect(within(banner).getByRole('link', { name: 'Settings' })).toBeInTheDocument()

    expect(screen.queryByPlaceholderText(/Search the archive/)).not.toBeInTheDocument()
    expect(screen.queryByTitle('Search is not wired yet')).not.toBeInTheDocument()
    expect(screen.queryByTitle('Not available yet')).not.toBeInTheDocument()
  })

  it('offers no day window controls now that every Day spans the whole day', async () => {
    const user = userEvent.setup()
    render(
      <MemoryRouter initialEntries={['/day/2026-04-13']}>
        <AppRoutes />
      </MemoryRouter>,
    )

    await user.click(await screen.findByRole('link', { name: 'Settings' }))
    expect(await screen.findByRole('heading', { name: 'Settings' })).toBeInTheDocument()
    expect(screen.queryByText(/Start hour/)).not.toBeInTheDocument()
    expect(screen.queryByText(/Show full 24 hours/)).not.toBeInTheDocument()
  })
})

describe('Ready to Plan route projection', () => {
  const originalFetch = globalThis.fetch

  afterEach(() => {
    globalThis.fetch = originalFetch
    vi.restoreAllMocks()
  })

  it('suggests Active automatically and finds To Do through search', async () => {
    const task = {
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
      urgency: null,
      importance: null,
      deadline_date: null,
      deadline_at: null,
      reminder_at: null,
      reminder_delivered_at: null,
      position: 0,
      archived_at: null,
      deleted_at: null,
      created_at: '',
      updated_at: '',
      overdue: false,
      subtasks: [],
    }
    const requests: Array<{ url: string; method: string; body?: string }> = []


    globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
      const method = init?.method ?? 'GET'
      requests.push({ url, method, body: typeof init?.body === 'string' ? init.body : undefined })
      if (url.includes('/health')) return jsonResponse({ status: 'ok', today: '2026-04-13', timezone: 'UTC' })
      if (url.includes('/actual-blocks/active')) return jsonResponse(null)
      if (url.endsWith('/projects')) return jsonResponse([])
      if (url.endsWith('/task-types')) return jsonResponse([task.task_type])
      if (url.includes('/tasks?state=active')) {
        return jsonResponse({ items: [
          { ...task, status: 'in_progress' },
          { ...task, id: 78, title: 'Future task', ready_to_plan: true },
          { ...task, id: 79, title: 'Blocked task', is_blocked: true, status: 'in_progress' },
          { ...task, id: 80, title: 'Finished task', status: 'completed' },
        ], timezone: 'UTC', server_now_iso: '2026-04-13T12:00:00Z' })
      }
      if (url.includes('/days/2026-04-13') && !url.includes('/blocks')) {
        return jsonResponse({
          id: 1,
          date: '2026-04-13',
          created_at: '',
          updated_at: '',
          time_blocks: [],
          actual_blocks: [],
          meta: { timezone: 'UTC', today: '2026-04-13', server_now_iso: '2026-04-13T12:00:00Z' },
        })
      }
      return new Response('not found', { status: 404 })
    }) as typeof fetch

    const user = userEvent.setup()
    render(
      <MemoryRouter initialEntries={['/battle-plan']}>
        <AppRoutes />
      </MemoryRouter>,
    )

    await screen.findByRole('heading', { name: task.title })
    expect(screen.queryByRole('button', { name: /Ready to Plan/ })).not.toBeInTheDocument()
    await user.click(screen.getByRole('link', { name: 'Day' }))
    expect(await screen.findByRole('button', { name: task.title })).toBeEnabled()
    expect(screen.queryByText('Future task')).not.toBeInTheDocument()
    await user.type(screen.getByRole('searchbox', { name: 'Search all tasks' }), 'task')
    await user.click(screen.getByRole('button', { name: 'Future task' }))
    expect(screen.getByRole('button', { name: 'Future task' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.queryByText('Blocked task')).not.toBeInTheDocument()
    expect(screen.queryByText('Finished task')).not.toBeInTheDocument()
    expect(requests.some(({ method }) => method === 'PATCH')).toBe(false)
  })
})
