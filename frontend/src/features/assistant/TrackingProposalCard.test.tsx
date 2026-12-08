import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { ActualBlock } from '../../lib/api'
import type { ActivitySnapshot } from '../activity/activityRepository'
import { TrackingProposalCard } from './TrackingProposalCard'
import { deriveProposal, parseTrackingProposal, type TrackingProposal } from './trackingProposal'

const NOW = Date.parse('2026-10-23T12:00:00Z')
const fake = vi.hoisted(() => ({ repo: null as unknown as ReturnType<typeof import('./testFakes').fakeActivityRepository> }))
vi.mock('../activity/activityRepository', () => ({ getActivityRepository: () => fake.repo }))

const type = (id: number, name: string) => ({ id, name, created_at: '', updated_at: '' })
const block = (id: number, start: string, end: string | null, typeId = 1, name: string | null = null): ActualBlock =>
  ({ id, task_type_id: typeId, task_type: type(typeId, typeId === 1 ? 'Work' : 'Gym'), task_id: null, task: null, name, note: null, planned_block_id: null, start_at: start, end_at: end, created_at: start, updated_at: start })
const snapshot = (records: ActualBlock[], extra: Partial<ActivitySnapshot> = {}): ActivitySnapshot => ({
  protocol: 'activity-online-v1', cursor: 1, server_at: new Date(NOW).toISOString(), reporting_timezone: 'UTC',
  current: records.find(r => r.end_at == null) ?? null, records, provenance: {}, offline_ready: true, switch_history_ready: true, start_history_ready: true, ...extra,
})
const payload = (overrides: Record<string, unknown> = {}) => ({ schema_version: 1, proposal_id: 'p1', action: 'track', task_types: [{ id: 2, path: 'Gym' }], block_name: null, at: null,
  proposed_at: new Date(NOW - 60000).toISOString(), expires_at: new Date(NOW + 14 * 60000).toISOString(), reporting_timezone: 'UTC', ...overrides })
const proposal = (overrides: Record<string, unknown> = {}): TrackingProposal => parseTrackingProposal(payload(overrides))

describe('deriveProposal', () => {
  it('decides Start or Switch from the current activity, not the Assistant', () => {
    expect(deriveProposal(proposal(), null, snapshot([]), NOW, 'UTC')).toMatchObject({ action: 'Start', invalid: null, impact: ['Starts at 12:00'] })
    expect(deriveProposal(proposal(), null, snapshot([block(1, '2026-10-23T11:00:00Z', null)]), NOW, 'UTC')).toMatchObject({ action: 'Switch', impact: ['Work ends at 12:00'] })
  })
  it('explains invalid proposals instead of offering confirmation', () => {
    const running = snapshot([block(1, '2026-10-23T11:30:00Z', null, 2)])
    expect(deriveProposal(proposal(), null, running, NOW, 'UTC').invalid).toBe("You're already tracking Gym.")
    expect(deriveProposal(proposal({ action: 'stop', task_types: [] }), null, snapshot([]), NOW, 'UTC').invalid).toBe('Nothing is being tracked.')
    expect(deriveProposal(proposal({ action: 'stop', task_types: [], at: '2026-10-23T11:00:00Z' }), null, running, NOW, 'UTC').invalid).toMatch(/started at 11:30, after 11:00/)
    expect(deriveProposal(proposal({ at: '2026-10-23T12:30:00Z' }), null, snapshot([]), NOW, 'UTC').invalid).toBe('That time is in the future.')
    expect(deriveProposal(proposal({ at: '2026-10-23T11:00:00Z' }), null, snapshot([], { start_history_ready: false }), NOW, 'UTC').invalid).toBe("This server can't start from an earlier time.")
  })
  it('shows earlier time that a backdated switch replaces or fills', () => {
    const records = [block(1, '2026-10-23T10:00:00Z', '2026-10-23T11:20:00Z'), block(3, '2026-10-23T11:40:00Z', null)]
    const view = deriveProposal(proposal({ at: '2026-10-23T11:00:00Z' }), null, snapshot(records), NOW, 'UTC')
    expect(view.impact).toEqual(['Work ends at 11:00', 'Work replaced entirely', '20 min of unrecorded time filled'])
    expect(view.reachesBack).toBe(true)
  })
  it('requires a choice when several Task Types are proposed', () => {
    const p = proposal({ task_types: [{ id: 2, path: 'Gym' }, { id: 4, path: 'Gym/Run' }] })
    expect(deriveProposal(p, null, snapshot([]), NOW, 'UTC').title).toBeNull()
    expect(deriveProposal(p, 4, snapshot([]), NOW, 'UTC').title).toBe('Gym/Run')
  })
  it('rejects malformed payloads', () => {
    expect(() => parseTrackingProposal(payload({ schema_version: 3 }))).toThrow()
    expect(() => parseTrackingProposal(payload({ schema_version: 2, action: 'backfill' }))).toThrow()
    expect(() => parseTrackingProposal(payload({ action: 'stop' }))).toThrow()
  })
})

describe('TrackingProposalCard', () => {
  beforeEach(async () => {
    const { fakeActivityRepository } = await import('./testFakes')
    fake.repo = fakeActivityRepository(snapshot([block(1, '2026-10-23T11:00:00Z', null)]), NOW)
  })
  const show = (p = proposal()) => render(<MemoryRouter><TrackingProposalCard proposal={p} /></MemoryRouter>)

  it('records a closed interval with its Task and adopted Planned Block through the journal', async () => {
    const start = '2026-10-23T10:00:00Z', end = '2026-10-23T10:30:00Z'
    const task = { id: 7, title: 'Workout' }
    const plan = { id: 30, task_type_id: 2, task_id: task.id, name: null, note: null, start_at: start, end_at: end }
    fake.repo.publish(snapshot([], { plans: [plan] }))
    show(proposal({ schema_version: 2, action: 'backfill', start, end, task, note: 'Stretching', note_mode: 'replace',
      planned_block: { ...plan, task_type: { id: 2, path: 'Gym' }, task } }))
    expect(screen.getByText('Linked to Workout')).toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: 'Record' }))
    expect(fake.repo.correct).toHaveBeenCalledWith('add', null,
      expect.objectContaining({ start_at: start, end_at: end, task_id: 7, planned_block_id: 30, note: 'Stretching' }),
      expect.objectContaining({ guard: expect.any(Function) }))
    expect(await screen.findByRole('heading', { name: 'Recorded' })).toBeVisible()
  })

  it('rejects a changed target and previews splits without offering confirmation', () => {
    const saved = block(5, '2026-10-23T10:00:00.000123Z', '2026-10-23T10:30:00Z', 1, 'Writing')
    const target = { ...saved, task_type: { id: 1, path: 'Work' } }
    fake.repo.publish(snapshot([{ ...saved, start_at: '2026-10-23T10:00:00.000124Z' }]))
    const edit = show(proposal({ schema_version: 2, action: 'edit', task_types: [], target, block_name: 'Draft' }))
    expect(screen.getByText('This Actual Block changed since the proposal.')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Edit' })).toBeNull()
    edit.unmount()
    fake.repo.publish(snapshot([saved]))
    show(proposal({ schema_version: 2, action: 'split', task_types: [], target, at: '2026-10-23T10:15:00Z' }))
    expect(screen.getByText('Split at 10:15')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Split' })).toBeNull()
  })

  it('confirms a switch through the activity journal with the observed target and follows the new record', async () => {
    const user = userEvent.setup()
    fake.repo.command.mockImplementation(async (_kind, _type, _name, _retry, _selection, _timing, onOperation) => {
      onOperation?.('op-1')
      const next = block(-1, new Date(NOW).toISOString(), null, 2)
      fake.repo.publish(snapshot([{ ...block(1, '2026-10-23T11:00:00Z', new Date(NOW).toISOString()) }, next], { provenance: { '-1': 'op-1' } }))
      return true
    })
    show(proposal({ block_name: 'Legs' }))
    expect(screen.getByRole('heading', { name: 'Switch' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Switch' }))
    expect(fake.repo.command).toHaveBeenCalledWith('switch', 2, 'Legs', false, undefined, { at: undefined, targetId: 1 }, expect.any(Function))
    expect(await screen.findByRole('heading', { name: 'Tracked' })).toBeInTheDocument()
    expect(screen.getByText('Tracking since 12:00 · 0m')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'View in Day →' })).toHaveAttribute('href', '/day/2026-10-23')
  })

  it('starts from the proposed earlier instant when nothing is running', async () => {
    const user = userEvent.setup()
    fake.repo.publish(snapshot([]))
    fake.repo.command.mockResolvedValue(true)
    show(proposal({ at: '2026-10-23T11:45:00Z' }))
    expect(screen.getByText('15 min of unrecorded time filled')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Start' }))
    expect(fake.repo.command).toHaveBeenCalledWith('start', 2, undefined, false, undefined, { at: '2026-10-23T11:45:00.000Z', targetId: null }, expect.any(Function))
  })

  it('keeps the card pending and shows the journal error when the change conflicts', async () => {
    const user = userEvent.setup()
    fake.repo.command.mockImplementation(async () => { fake.repo.publish(undefined, 'Activity changed. Review the current activity.'); return false })
    show()
    await user.click(screen.getByRole('button', { name: 'Switch' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Activity changed. Review the current activity.')
    expect(screen.getByRole('button', { name: 'Switch' })).toBeEnabled()
  })

  it('returns to pending when the switch is undone', async () => {
    const user = userEvent.setup()
    fake.repo.command.mockImplementation(async (...args) => { (args[6] as (id: string) => void)('op-9'); return true })
    show()
    await user.click(screen.getByRole('button', { name: 'Switch' }))
    expect(await screen.findByRole('heading', { name: 'Tracked' })).toBeInTheDocument()
    act(() => fake.repo.undo('op-9'))
    expect(screen.getByRole('button', { name: 'Switch' })).toBeInTheDocument()
  })

  it('stops at the proposed time and can be dismissed or expire', async () => {
    const user = userEvent.setup()
    fake.repo.command.mockResolvedValue(true)
    const { unmount } = show(proposal({ action: 'stop', task_types: [], at: '2026-10-23T11:50:00Z' }))
    expect(screen.getByText('Work ends at 11:50 · 50m')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Stop' }))
    expect(fake.repo.command).toHaveBeenCalledWith('stop', undefined, undefined, false, undefined, { at: '2026-10-23T11:50:00.000Z', targetId: 1 }, expect.any(Function))
    unmount()
    const second = show(proposal({ proposal_id: 'p2' }))
    await user.click(screen.getByRole('button', { name: 'Dismiss' }))
    expect(screen.getByText('Dismissed · not applied')).toBeInTheDocument()
    second.unmount()
    show(proposal({ expires_at: new Date(NOW - 1).toISOString() }))
    expect(screen.getByText('Expired · not applied')).toBeInTheDocument()
  })
})
