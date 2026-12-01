import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ComponentProps } from 'react'
import { MemoryRouter } from 'react-router-dom'
import { expect, it, vi } from 'vitest'
import { SavedTaskResults } from './SavedTaskResults'

const submittedAt = '2026-10-23T10:00:00Z'

it('subscribes to durable Task results and sends recovery actions with the original identities', async () => {
  const user = userEvent.setup()
  const listeners = new Set<() => void>()
  type Store = ComponentProps<typeof SavedTaskResults>['store']
  let records: ReturnType<Store['records']> = [
    { operationId: 'operation-pending', submissionId: 'unresolved', submittedAt, kind: 'confirm', resolved: false },
    { operationId: 'operation-saved', submissionId: 'saved', submittedAt, kind: 'confirm', resolved: true, result: {
      status: 'applied', undo_result: { status: 'available' }, receipt: { changes: [
        { kind: 'ordinary', target_id: 12, approved_after_values: { title: 'First draft', description: 'PRIVATE DESCRIPTION' } },
      ] },
    } },
  ]
  const notify = () => listeners.forEach(listener => listener())
  const store = {
    subscribe: (listener: () => void) => { listeners.add(listener); return () => { listeners.delete(listener) } },
    records: () => records,
    check: vi.fn(async () => {
      records = records.map(record => record.resolved ? record : { ...record, result: { status: 'pending', submission: { state: 'not_seen' } } })
      notify()
    }),
    dismiss: vi.fn((submissionId: string) => {
      records = records.map(record => record.submissionId === submissionId ? { ...record, dismissed: true } : record)
      notify()
    }),
    retry: vi.fn(async () => {}),
    undo: vi.fn(async () => {}),
  }
  render(<MemoryRouter><SavedTaskResults store={store} /></MemoryRouter>)
  expect(screen.queryByRole('button', { name: 'Retry same submission' })).not.toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: 'Check result' }))
  expect(store.check).toHaveBeenCalledOnce()
  await user.click(screen.getByRole('button', { name: 'Retry same submission' }))
  expect(store.retry).toHaveBeenCalledWith('unresolved')
  await user.click(screen.getByText('View saved result'))
  expect(screen.getByText('First draft')).toBeVisible()
  expect(screen.queryByText('PRIVATE DESCRIPTION')).not.toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: 'Undo' }))
  expect(store.undo).toHaveBeenCalledWith('operation-saved')
  await user.click(screen.getByRole('button', { name: 'Dismiss saved result' }))
  expect(store.dismiss).toHaveBeenCalledWith('saved')
  expect(screen.queryByText('First draft')).not.toBeInTheDocument()
  expect(records.find(record => record.submissionId === 'saved')?.result?.receipt).toBeDefined()
})
