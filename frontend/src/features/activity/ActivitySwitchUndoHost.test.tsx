import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { expect, it, vi } from 'vitest'
import { ActivitySwitchUndoHost } from './ActivitySwitchUndoHost'
import type { ActivitySwitchUndo } from './activityRepository'

const fake = vi.hoisted(() => ({ repo: {} as Record<string, unknown> }))
vi.mock('./activityRepository', () => ({ getActivityRepository: () => fake.repo }))

const gym = { id: 1, name: 'gym', created_at: '', updated_at: '' }
const reading = { ...gym, id: 2, name: 'reading' }

it('retains the picker after a failed type change and shows a later Undo refusal', async () => {
  HTMLDialogElement.prototype.showModal = function () { this.setAttribute('open', '') }
  let offer: (undo: ActivitySwitchUndo) => void
  let refuse: (message: string) => void
  const changeQuickType = vi.fn().mockRejectedValueOnce(new Error('Could not confirm the type change.')).mockResolvedValue(undefined)
  fake.repo = {
    state: { snapshot: { task_types: [gym, reading] } }, changeQuickType, undoSwitch: vi.fn(async () => {}),
    subscribeSwitch: (listener: typeof offer) => { offer = listener; return () => {} },
    subscribeUndoRejected: (listener: typeof refuse) => { refuse = listener; return () => {} },
  }
  const user = userEvent.setup()
  render(<MemoryRouter><ActivitySwitchUndoHost /></MemoryRouter>)
  const show = () => act(() => offer({ operationId: 'quick', name: 'gym', at: '', quickLabel: 'Tracking · gym', quickType: gym }))
  show()
  await user.click(screen.getByRole('button', { name: 'Change type' }))
  await user.click(screen.getByRole('button', { name: 'reading' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not confirm the type change.')
  await user.click(screen.getByRole('button', { name: 'reading' }))
  await waitFor(() => expect(screen.queryByText('Tracking · gym')).toBeNull())
  expect(changeQuickType.mock.calls).toEqual([['quick', reading], ['quick', reading]])
  show()
  await user.click(screen.getByRole('button', { name: 'Undo' }))
  await waitFor(() => expect(screen.queryByText('Tracking · gym')).toBeNull())
  act(() => refuse('Undo was not saved because the activity changed. reading is running.'))
  expect(screen.getByText(/reading is running/)).toBeVisible()
})

it('keeps a plan change Undo while Focus opens and closes, but not another activity Undo', async () => {
  let offer: (undo: ActivitySwitchUndo) => void
  const undoSwitch = vi.fn(async () => {})
  fake.repo = {
    state: { snapshot: { task_types: [] } }, undoSwitch, subscribeUndoRejected: () => () => {},
    subscribeSwitch: (listener: typeof offer) => { offer = listener; return () => {} },
  }
  render(<MemoryRouter><ActivitySwitchUndoHost /></MemoryRouter>)
  const focus = (change: 'open' | 'close') => act(() => { window.dispatchEvent(new Event(`timebox:focus-${change}`)) })
  act(() => offer({ operationId: 'plan:1', name: 'Writing', at: '', planChange: true }))
  focus('open')
  expect(screen.getByRole('status', { name: 'Plan changed' })).toBeVisible()
  focus('close')
  await userEvent.click(screen.getByRole('button', { name: 'Undo' }))
  expect(undoSwitch).toHaveBeenCalledWith('plan:1')
  await waitFor(() => expect(screen.queryByText('Planned Writing')).toBeNull())
  act(() => offer({ operationId: 'switch', name: 'Reading', at: '' }))
  expect(screen.getByText('Switched to Reading')).toBeVisible()
  focus('open')
  expect(screen.queryByText('Switched to Reading')).toBeNull()
})
