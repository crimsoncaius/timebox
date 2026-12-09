import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { expect, it } from 'vitest'
import { TaskProposalCard, TaskResult } from './TaskProposalCard'
import { ids, taskProposalPayload } from './taskFixtures'
import { TaskProposalStore, type TaskOperationResult } from './taskProposals'

it.each([
  ['trash_task', 'Move task to Trash'],
  ['delete_task', 'Delete task permanently'],
  ['restore_task', 'Restore task from Trash'],
  ['archive_task', 'Archive task'],
  ['unarchive_task', 'Unarchive task'],
  ['set_task_position', 'Reorder task'],
  ['remove_subtask', 'Move Subtask to Trash'],
  ['move_subtask', 'Move Subtask'],
  ['pause_series', 'Pause Recurring Task Series'],
  ['end_series', 'End Recurring Task Series'],
  ['patch_series', 'Update Recurring Task Series'],
])('shows the %s review action', (operation, label) => {
  const store = new TaskProposalStore()
  const kind = operation.endsWith('_series') ? 'series' : operation.endsWith('_subtask') ? 'subtask' : 'ordinary'
  store.add(taskProposalPayload({
    operations: [{ op: operation }], side_effects: {},
    review_targets: [{
      target: kind === 'series' ? { series_id: 4 } : { id: 9 }, kind, title: 'Read chapter',
      before: { parent_id: 8, position: 0 }, after: { parent_id: 10, position: 1 }, transitions: [operation],
    }],
  }))
  store.complete(ids.run)
  render(<MemoryRouter><TaskProposalCard store={store} operationId={ids.operation} /></MemoryRouter>)
  expect(screen.getByText(new RegExp('^' + label + '( · .+)?$'), { selector: 'small' })).toBeVisible()
})

it('shows the full generic Undo receipt for the original task result', () => {
  const result: TaskOperationResult = {
    proposal_id: ids.proposal, operation_id: ids.operation, status: 'applied', submission: null,
    receipt: { operation_id: ids.operation, proposal_id: ids.proposal, outcome: 'applied', committed_at: '2026-10-23T12:00:00Z' },
    undo_result: { operation_id: ids.undo, status: 'applied', receipt: {
      operation_id: ids.undo, proposal_id: ids.proposal, outcome: 'applied', committed_at: '2026-10-23T13:00:00Z',
      target_id: 9, target_ids: [9, 12],
    } },
  }
  render(<TaskResult result={result} />)
  expect(screen.getByText('Task changes subsequently undone.')).toBeVisible()
  expect(screen.getByText('Undo affected Task #9, Task #12.')).toBeVisible()
})

it.each([['open', 'Open'], ['in_progress', 'In progress']])('shows a saved %s status as an edit', (status, label) => {
  const result: TaskOperationResult = {
    proposal_id: ids.proposal, operation_id: ids.operation, status: 'applied', submission: null,
    receipt: {
      operation_id: ids.operation, proposal_id: ids.proposal, outcome: 'applied', committed_at: '2026-10-23T12:00:00Z',
      changes: [{ target_id: 9, kind: 'ordinary', changed_fields: ['status'], approved_after_values: { status } }],
    },
  }
  render(<TaskResult result={result} />)
  expect(screen.getByText('Task updated')).toBeVisible()
  expect(screen.getByText(label)).toBeVisible()
  expect(screen.queryByText('Task reopened')).toBeNull()
})
