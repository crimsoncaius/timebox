import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { Layout } from './Layout'
import { getActivityRepository } from '../features/activity/activityRepository'

function response(data: unknown) {
  return new Response(JSON.stringify(data), { status: 200, headers: { 'Content-Type': 'application/json' } })
}

describe('Layout navigation', () => {
  const originalFetch = globalThis.fetch

  beforeEach(() => {
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
      if (url.includes('/health')) return response({ status: 'ok', today: '2026-09-19', timezone: 'UTC' })
      return response(null)
    }) as typeof fetch
  })

  afterEach(() => {
    localStorage.clear()
    globalThis.fetch = originalFetch
    vi.restoreAllMocks()
  })

  function renderAt(path: string) {
    return render(<MemoryRouter initialEntries={[path]}><Layout><p>content</p></Layout></MemoryRouter>)
  }

  it('links directly to routines, goals, organization and review from the directory', () => {
    renderAt('/history')

    for (const name of ['Day', 'Chronicle', 'Tasks', 'Assistant']) {
      expect(screen.getByRole('link', { name })).toBeInTheDocument()
      expect(screen.getByRole('link', { name: `${name} mobile navigation` })).toBeInTheDocument()
    }
    for (const [name, path] of Object.entries({ Habits: '/habits', 'Time Goals': '/time-goals', 'Task Types': '/task-types', 'Recurring Tasks': '/battle-plan?view=recurring', Trends: '/history?view=trends', 'Change History': '/change-history' })) {
      expect(screen.getByRole('link', { name })).toHaveAttribute('href', path)
    }
    expect(screen.getByRole('link', { name: 'Settings' })).toHaveAttribute('href', '/settings')
  })

  it('marks only the selected subview and remembers shortcut order after reload', () => {
    const page = renderAt('/history?view=trends&start=2026-01-01')
    expect(screen.getByRole('link', { name: 'Trends' })).toHaveAttribute('aria-current', 'page')
    expect(screen.getByRole('link', { name: 'Chronicle' })).not.toHaveAttribute('aria-current')
    fireEvent.click(screen.getByRole('button', { name: 'Edit shortcuts' }))
    const editor = within(screen.getByRole('dialog'))
    fireEvent.click(editor.getByRole('button', { name: 'Add Habits' }))
    fireEvent.click(editor.getByRole('button', { name: 'Move Habits up' }))
    fireEvent.click(editor.getByRole('button', { name: 'Save shortcuts' }))
    page.unmount()
    renderAt('/habits')
    expect(within(screen.getByRole('navigation', { name: 'Shortcuts' })).getAllByRole('link').map(link => link.getAttribute('href'))).toEqual(['/', '/history', '/battle-plan', '/habits', '/assistant'])
  })

  it('can cancel changes or remove every shortcut without losing the directory', () => {
    renderAt('/history')
    fireEvent.click(screen.getByRole('button', { name: 'Edit shortcuts' }))
    fireEvent.click(screen.getByRole('button', { name: 'Remove Day' }))
    fireEvent.click(screen.getByText('Cancel'))
    expect(screen.getByRole('link', { name: 'Day mobile navigation' })).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Edit shortcuts' }))
    for (const button of screen.getAllByRole('button', { name: /^Remove / })) fireEvent.click(button)
    fireEvent.click(screen.getByText('Save shortcuts'))
    expect(screen.queryByRole('navigation', { name: 'Shortcuts' })).toBeNull()
    expect(screen.getByRole('link', { name: 'Day' })).toBeVisible()
  })

  const shortcutPaths = () => JSON.parse(localStorage.getItem('timebox.shortcuts.v1') ?? '[]')
  const saveInAnotherTab = (paths: string[]) => localStorage.setItem('timebox.shortcuts.v1', JSON.stringify(paths))
  const press = (name: string) => fireEvent.click(screen.getByRole('button', { name }))

  it('opens the editor with shortcuts saved in another tab', () => {
    renderAt('/history')
    saveInAnotherTab(['/', '/history', '/battle-plan', '/assistant', '/habits'])
    press('Edit shortcuts')
    expect(screen.getByRole('button', { name: 'Remove Habits' })).toBeInTheDocument()
    press('Remove Chronicle')
    press('Save shortcuts')
    expect(shortcutPaths()).toEqual(['/', '/battle-plan', '/assistant', '/habits'])
    expect(screen.getByRole('link', { name: 'Habits mobile navigation' })).toBeInTheDocument()
  })

  it('keeps changes another tab saves while the editor is open', () => {
    renderAt('/history')
    press('Edit shortcuts')
    saveInAnotherTab(['/', '/habits', '/history', '/battle-plan'])
    press('Remove Chronicle')
    press('Add Trends')
    press('Save shortcuts')
    expect(shortcutPaths()).toEqual(['/', '/habits', '/battle-plan', '/history?view=trends'])
  })

  it('keeps the saved Workouts shortcut when editing while Workouts is off', () => {
    saveInAnotherTab(['/', '/workouts', '/history', '/battle-plan'])
    renderAt('/history')
    press('Edit shortcuts')
    expect(screen.queryByRole('button', { name: 'Remove Workouts' })).toBeNull()
    press('Remove Chronicle')
    press('Save shortcuts')
    expect(shortcutPaths()).toEqual(['/', '/workouts', '/battle-plan'])
    expect(screen.queryByRole('link', { name: 'Workouts' })).toBeNull()
  })

  it('remembers the collapsed rail and keeps destinations named', () => {
    const page = renderAt('/history')
    fireEvent.click(screen.getByRole('button', { name: 'Collapse navigation' }))
    page.unmount()
    renderAt('/habits')
    expect(screen.getByRole('button', { name: 'Expand navigation' })).toHaveAttribute('aria-expanded', 'false')
    expect(screen.getByRole('link', { name: 'Habits' })).toHaveAttribute('title', 'Habits')
  })

  it('uses keyboard search for navigation and requires a separate tracking confirmation', () => {
    const quickTrack = vi.spyOn(getActivityRepository(), 'quickTrack').mockResolvedValue(null)
    renderAt('/history')
    fireEvent.keyDown(window, { key: 'k', metaKey: true })
    const query = screen.getByRole('textbox', { name: 'Search commands and pages' })
    fireEvent.change(query, { target: { value: 'habits' } })
    fireEvent.keyDown(query, { key: 'Enter' })
    expect(screen.getByRole('link', { name: 'Habits' })).toHaveAttribute('aria-current', 'page')
    fireEvent.keyDown(window, { key: 'k', ctrlKey: true })
    const tracking = screen.getByRole('textbox', { name: 'Search commands and pages' })
    fireEvent.change(tracking, { target: { value: 'Reading 10 minutes ago' } })
    fireEvent.keyDown(tracking, { key: 'Enter' })
    expect(quickTrack).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: /Review tracking for/ }))
    expect(screen.getByRole('textbox', { name: /What are you tracking/ })).toHaveValue('Reading 10 minutes ago')
    expect(quickTrack).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Apply tracking' }))
    expect(quickTrack).toHaveBeenCalledExactlyOnceWith('Reading 10 minutes ago')
  })

  it('ignores a health reply that arrives after activity reports a newer Reporting Time Zone', async () => {
    const repository = getActivityRepository()
    let reply!: (response: Response) => void
    globalThis.fetch = vi.fn(async input => String(input).includes('/health')
      ? new Promise<Response>(resolve => { reply = resolve }) : response(null)) as typeof fetch
    let publish = () => {}
    vi.spyOn(repository, 'subscribe').mockImplementation(listener => { publish = listener; return () => {} })
    vi.spyOn(repository, 'now').mockReturnValue(Date.parse('2026-12-25T18:00:00Z'))
    renderAt('/settings')
    const day = () => screen.getByRole('link', { name: 'Day' })
    vi.spyOn(repository, 'getSnapshot').mockReturnValue({ ...repository.state, snapshot: { reporting_timezone: 'Asia/Singapore' } as never })
    act(() => publish())
    expect(day()).toHaveAttribute('href', '/day/2026-12-26')
    await act(async () => reply(response({ status: 'ok', today: '2026-12-25', timezone: 'UTC' })))
    expect(day()).toHaveAttribute('href', '/day/2026-12-26')
  })

  it('uses health until activity is available', async () => {
    renderAt('/settings')
    await vi.waitFor(() => expect(screen.getByRole('link', { name: 'Day' })).toHaveAttribute('href', '/day/2026-09-19'))
  })
})
