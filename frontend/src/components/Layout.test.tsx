import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { Layout } from './Layout'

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

    for (const name of ['Day', 'Chronicle', 'Battle Plan', 'Assistant']) {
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
})
