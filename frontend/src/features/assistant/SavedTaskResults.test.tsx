import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { expect, it, vi } from 'vitest'
import { SavedTaskResults } from './SavedTaskResults'

const submittedAt = '2026-10-23T10:00:00Z'

it('checks unresolved Task submissions, offers same-submission retry, and reveals or dismisses receipts', async () => {
  const user = userEvent.setup()
  const onCheck = vi.fn(async () => {}), onDismiss = vi.fn(), onRetry = vi.fn(async () => {})
  render(<MemoryRouter><SavedTaskResults onCheck={onCheck} onDismiss={onDismiss} onRetry={onRetry} records={[
    { submissionId: 'unresolved', submittedAt, kind: 'confirm', resolved: false, result: { status: 'pending', submission: { state: 'not_seen' } } },
    { submissionId: 'saved', submittedAt, kind: 'confirm', resolved: true, result: { status: 'applied', receipt: { changes: [
      { kind: 'ordinary', target_id: 12, approved_after_values: { title: 'First draft', description: 'PRIVATE DESCRIPTION' } },
    ] } } },
  ]} /></MemoryRouter>)
  await user.click(screen.getByRole('button', { name: 'Check result' }))
  expect(onCheck).toHaveBeenCalledOnce()
  await user.click(screen.getByRole('button', { name: 'Retry same submission' }))
  expect(onRetry).toHaveBeenCalledWith(expect.objectContaining({ submissionId: 'unresolved' }))
  await user.click(screen.getByText('View saved result'))
  expect(screen.getByText('First draft')).toBeVisible()
  expect(screen.queryByText('PRIVATE DESCRIPTION')).not.toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: 'Dismiss saved result' }))
  expect(onDismiss).toHaveBeenCalledWith('saved')
})
