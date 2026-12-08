import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import type { TimeBlock } from '../../lib/api'
import { GoogleEventMove } from './GoogleEventMove'

afterEach(() => vi.unstubAllGlobals())

it('requires confirmation and clears an outdated preview', async () => {
  const requests: { start_at: string; preview?: string }[] = []
  vi.stubGlobal('fetch', vi.fn(async (_url: unknown, init: RequestInit) => {
    const body = JSON.parse(String(init.body))
    requests.push(body)
    return body.preview
      ? Response.json({ detail: 'This event changed in Google Calendar.' }, { status: 409 })
      : Response.json({ preview: 'reviewed-version', details: ['Google Calendar will notify any guests.'] })
  }))
  const changed = vi.fn()
  const block = {
    id: 1, start_at: '2030-01-02T10:00:00Z',
    google_calendar: { id: 'occurrence', frozen: false, move: 'ready' },
  } as TimeBlock
  render(<GoogleEventMove block={block} zone="UTC" onChanged={changed} />)
  fireEvent.click(screen.getByRole('button', { name: 'Move in Google Calendar' }))
  fireEvent.change(screen.getByLabelText('New start (UTC)'), { target: { value: '2030-01-02T17:00' } })
  fireEvent.click(screen.getByRole('button', { name: 'Review move' }))
  expect(await screen.findByText('Google Calendar will notify any guests.')).toBeVisible()
  expect(requests).toEqual([{ block_id: 1, start_at: '2030-01-02T17:00:00.000Z' }])
  fireEvent.click(screen.getByRole('button', { name: 'Move in Google Calendar' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('This event changed in Google Calendar.')
  expect(requests[1].preview).toBe('reviewed-version')
  expect(changed).toHaveBeenCalledOnce()
  fireEvent.click(screen.getByRole('button', { name: 'Review move' }))
  expect(await screen.findByText('Google Calendar will notify any guests.')).toBeVisible()
  expect(requests[2].preview).toBeUndefined()
})
