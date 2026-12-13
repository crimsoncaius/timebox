import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { SettingsPage } from './SettingsPage'

function response(data: unknown) {
  return new Response(JSON.stringify(data), { headers: { 'Content-Type': 'application/json' } })
}

describe('SettingsPage', () => {
  const originalFetch = globalThis.fetch

  afterEach(() => { globalThis.fetch = originalFetch; localStorage.clear(); vi.restoreAllMocks() })

  it('groups settings by where they apply, with no day window or week boundary', async () => {
    globalThis.fetch = vi.fn(async (url) => response(String(url).includes('/google-calendar') ? { configured: false, connected: false, selected: [], calendars: [], occurrences: [], timezone: 'UTC' } : {})) as typeof fetch

    render(<MemoryRouter><SettingsPage /></MemoryRouter>)
    const day = await screen.findByRole('region', { name: 'Day & time' })
    expect(within(day).getByText('All devices')).toBeInTheDocument()
    expect(within(day).getByRole('combobox', { name: 'Reporting Time Zone' })).toBeInTheDocument()
    expect(screen.queryByLabelText('Start hour')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('End hour')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Week starts on')).not.toBeInTheDocument()
    const focus = screen.getByRole('region', { name: 'Focus & check-ins' })
    expect(within(focus).getByText('This device')).toBeInTheDocument()
    expect(within(focus).getByRole('checkbox', { name: 'Keep display awake in Focus' })).toBeInTheDocument()
    expect(within(focus).getByLabelText('Check in after')).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Notifications' })).toBeInTheDocument()
  })

  it('keeps device reminder times and lead across visits while their toggles are off', () => {
    globalThis.fetch = vi.fn(async () => response({})) as typeof fetch
    const props = <MemoryRouter><SettingsPage /></MemoryRouter>
    const first = render(props)
    const reminders = screen.getByRole('region', { name: 'Reminders' })
    expect(within(reminders).getByText('This device')).toBeInTheDocument()
    const daily = within(reminders).getByRole('checkbox', { name: 'Day planning reminder' })
    const time = within(reminders).getByLabelText('Day planning reminder time')
    const planned = within(reminders).getByRole('checkbox', { name: 'Remind me before Planned Blocks' })
    const lead = within(reminders).getByLabelText('Planned Block reminder lead time')
    expect(time).toBeDisabled()
    expect(time).toHaveValue('09:00')
    expect(lead).toBeDisabled()
    fireEvent.click(daily)
    fireEvent.change(time, { target: { value: '07:25' } })
    fireEvent.click(daily)
    fireEvent.click(planned)
    fireEvent.change(lead, { target: { value: '15' } })
    fireEvent.click(planned)
    first.unmount()

    render(props)
    expect(screen.getByLabelText('Day planning reminder time')).toBeDisabled()
    expect(screen.getByLabelText('Day planning reminder time')).toHaveValue('07:25')
    expect(screen.getByLabelText('Day review reminder time')).toHaveValue('18:00')
    expect(screen.getByLabelText('Planned Block reminder lead time')).toBeDisabled()
    expect(screen.getByLabelText('Planned Block reminder lead time')).toHaveValue('15')
  })

  it('opens a linked settings section and moves focus when jumping to another section', () => {
    globalThis.fetch = vi.fn(async () => response({})) as typeof fetch
    render(<MemoryRouter initialEntries={['/settings#settings-focus']}><SettingsPage /></MemoryRouter>)

    const index = within(screen.getByRole('navigation', { name: 'Settings sections' }))
    expect(index.getByRole('link', { name: 'Focus & check-ins' })).toHaveAttribute('aria-current', 'location')
    expect(screen.getByRole('region', { name: 'Focus & check-ins' })).toHaveFocus()

    const link = index.getByRole('link', { name: 'Reminders' })
    expect(link).toHaveAttribute('href', '/settings#settings-reminders')
    fireEvent.click(link)
    expect(link).toHaveAttribute('aria-current', 'location')
    expect(screen.getByRole('region', { name: 'Reminders' })).toHaveFocus()
  })
})
