import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { ActualBlock } from '../../lib/api'
import type { ActivityRepository, ActivitySnapshot } from '../activity/activityRepository'
import { fetchJson } from '../../lib/api/client'
import { TrackingProposalCard } from './TrackingProposalCard'
import { applyTrackingChange } from './trackingChange'
import { deriveProposal, parseTrackingProposal, type TrackingProposal } from './trackingProposal'

const NOW = Date.parse('2026-10-23T12:00:00Z')
const fake = vi.hoisted(() => ({ repo: null as unknown as ReturnType<typeof import('./testFakes').fakeActivityRepository> }))
vi.mock('../activity/activityRepository', () => ({ getActivityRepository: () => fake.repo }))
vi.mock('../../lib/api/client', async importOriginal => ({ ...await importOriginal<typeof import('../../lib/api/client')>(), fetchJson: vi.fn() }))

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
      expect.objectContaining({ guard: expect.any(Function), assistantProposalId: 'p1' }))
    expect(await screen.findByRole('heading', { name: 'Recorded' })).toBeVisible()
  })

  it('rejects a changed target even when the times differ by a microsecond', () => {
    const saved = block(5, '2026-10-23T10:00:00.000123Z', '2026-10-23T10:30:00Z', 1, 'Writing')
    const target = { ...saved, task_type: { id: 1, path: 'Work' } }
    fake.repo.publish(snapshot([{ ...saved, start_at: '2026-10-23T10:00:00.000124Z' }]))
    show(proposal({ schema_version: 2, action: 'edit', task_types: [], target, block_name: 'Draft' }))
    expect(screen.getByText('This Actual Block changed since the proposal.')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Edit' })).toBeNull()
  })

  const splitAt = '2026-10-23T10:15:00.000123Z'
  const original = { ...block(5, '2026-10-23T10:00:00Z', '2026-10-23T10:30:00Z', 1, 'Writing'), note: 'Keep with first part', planned_block_id: 9 }
  const split = (overrides = {}) => proposal({ schema_version: 2, action: 'split', task_types: [],
    target: { ...original, task_type: { id: 1, path: 'Work' } }, at: splitAt, ...overrides })

  it('offers a split only inside an ended Actual Block', () => {
    fake.repo.publish(snapshot([original]))
    show(split({ at: original.end_at }))
    expect(screen.getByText('The split time must be inside this Actual Block.')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Split' })).toBeNull()
  })

  it('shortens the first interval before adding the second through the journal', async () => {
    fake.repo.publish(snapshot([original]))
    fake.repo.correct.mockImplementation(async (kind, _, patch, options) => {
      const latest = fake.repo.getSnapshot().snapshot!
      expect(options?.guard(latest)).toBe(true)
      if (kind === 'edit') fake.repo.publish(snapshot([{ ...original, ...patch }]))
      return true
    })
    show(split({ block_name: 'Cooldown', task_types: [{ id: 2, path: 'Gym' }], task: { id: 8, title: 'Exercise' } }))
    expect(screen.getByText(/Cooldown · Gym/)).toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: 'Split' }))
    expect(await screen.findByRole('heading', { name: 'Split saved' })).toBeVisible()
    expect(fake.repo.correct).toHaveBeenNthCalledWith(1, 'edit', original.id, { end_at: splitAt }, expect.objectContaining({ guard: expect.any(Function) }))
    expect(fake.repo.correct).toHaveBeenNthCalledWith(2, 'add', null, {
      start_at: splitAt, end_at: original.end_at, task_type_id: 2, task_id: 8, name: 'Cooldown',
    }, expect.objectContaining({ guard: expect.any(Function) }))
    expect(screen.getByRole('link', { name: 'View in Day →' })).toHaveAttribute('href', '/day/2026-10-23')
  })

  it('stops after a failed first correction and leaves the proposal confirmable', async () => {
    fake.repo.publish(snapshot([original]))
    fake.repo.correct.mockResolvedValueOnce(false)
    show(split())
    await userEvent.click(screen.getByRole('button', { name: 'Split' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not apply this change.')
    expect(fake.repo.correct).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('button', { name: 'Split' })).toBeEnabled()
  })

  it('keeps the first interval and shows a Day link when the target changes between corrections', async () => {
    fake.repo.publish(snapshot([original]))
    fake.repo.correct.mockImplementation(async (kind, _, patch, options) => {
      const latest = fake.repo.getSnapshot().snapshot!
      if (!options?.guard(latest)) return false
      if (kind === 'edit') fake.repo.publish(snapshot([{ ...original, ...patch, note: 'Changed between corrections' }]))
      return true
    })
    show(split())
    await userEvent.click(screen.getByRole('button', { name: 'Split' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('The first interval was shortened.')
    expect(fake.repo.getSnapshot().snapshot?.records).toMatchObject([{ id: original.id, end_at: splitAt }])
    expect(screen.queryByRole('button', { name: 'Split' })).toBeNull()
    expect(screen.getByRole('link', { name: 'View in Day →' })).toHaveAttribute('href', '/day/2026-10-23')
  })

  it('restores both intervals from the durable journal after confirming offline', async () => {
    const { ActivityRepository: Repository } = await vi.importActual<{ ActivityRepository: typeof ActivityRepository }>('../activity/activityRepository')
    const storage = window.sessionStorage
    storage.clear()
    let previous = Promise.resolve()
    function exclusive<T>(work: () => Promise<T>) {
      const result = previous.then(work)
      previous = result.then(() => {}, () => {})
      return result
    }
    vi.mocked(fetchJson).mockImplementation(async path => {
      if (path === '/activity') return snapshot([original], { task_types: [type(1, 'Work')] })
      throw new TypeError('Offline')
    })
    const repository = new Repository(storage, exclusive)
    await repository.refresh()
    const current = repository.getSnapshot().snapshot!
    expect(await applyTrackingChange(repository, split(), current, 'Split', null, () => {})).toBe(true)
    await repository.refresh()

    const restarted = new Repository(storage, exclusive)
    const restored = restarted.getSnapshot()
    expect(restored.pending).toBe(true)
    expect(restored.snapshot?.records).toMatchObject([
      { id: original.id, start_at: original.start_at, end_at: splitAt, note: original.note, planned_block_id: original.planned_block_id },
      { start_at: splitAt, end_at: original.end_at, name: original.name, task_type_id: original.task_type_id, note: null, planned_block_id: null },
    ])
    const submitted: { kind: string; assistant_proposal_id?: string; operation_id: string; sequence: number }[] = []
    vi.mocked(fetchJson).mockImplementation(async (path, init) => {
      const current = snapshot([original], { cursor: 1 + submitted.length })
      if (path === '/activity') return current
      const command = JSON.parse(init!.body as string)
      submitted.push(command)
      return { ...current, cursor: 1 + submitted.length, acknowledgement: { operation_id: command.operation_id, outcome: 'applied' } }
    })
    await restarted.refresh()
    expect(submitted).toMatchObject([
      { kind: 'edit', assistant_proposal_id: 'p1' },
      { kind: 'add', assistant_proposal_id: 'p1' },
    ])
    expect(submitted[0].operation_id).not.toBe(submitted[1].operation_id)
    expect(restarted.getSnapshot().pending).toBe(false)
    storage.clear()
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
    expect(fake.repo.command).toHaveBeenCalledWith('switch', 2, 'Legs', false, undefined, { at: undefined, targetId: 1 }, expect.any(Function), { assistantProposalId: 'p1' })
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
    expect(fake.repo.command).toHaveBeenCalledWith('start', 2, undefined, false, undefined, { at: '2026-10-23T11:45:00.000Z', targetId: null }, expect.any(Function), { assistantProposalId: 'p1' })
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
    expect(fake.repo.command).toHaveBeenCalledWith('stop', undefined, undefined, false, undefined, { at: '2026-10-23T11:50:00.000Z', targetId: 1 }, expect.any(Function), { assistantProposalId: 'p1' })
    unmount()
    const second = show(proposal({ proposal_id: 'p2' }))
    await user.click(screen.getByRole('button', { name: 'Dismiss' }))
    expect(screen.getByText('Dismissed · not applied')).toBeInTheDocument()
    second.unmount()
    show(proposal({ expires_at: new Date(NOW - 1).toISOString() }))
    expect(screen.getByText('Expired · not applied')).toBeInTheDocument()
  })
})
