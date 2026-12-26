import { afterEach, expect, it, vi } from 'vitest'
import type { BattleTask } from '../../lib/api/types'
import { localCompletion } from './localCompletion'

const action = vi.hoisted(() => vi.fn(async () => 'saved'))
vi.mock('./plannerSync', () => ({ plannerSync: { action, current: () => ({ ids: { '-1': 5, '-2': 6 } }) } }))
vi.mock('../activity/activityRepository', () => ({ getActivityRepository: () => ({ state: {} }) }))

const task = { id: 5, title: 'Draft quote', status: 'completed' } as BattleTask
const reopened = vi.fn()
const listen = (event: Event) => reopened((event as CustomEvent).detail)
window.addEventListener('timebox:task-reopened', listen)
afterEach(() => { reopened.mockClear(); action.mockClear() })

it('withdraws completion Undo under both IDs only after a reopen is queued', async () => {
  await localCompletion({ ...task, status: 'open' }, true)
  expect(reopened).not.toHaveBeenCalled()
  await localCompletion(task, false)
  expect(reopened).toHaveBeenCalledExactlyOnceWith([5, -1])
})

it('keeps the notice when the reopen could not be queued', async () => {
  action.mockRejectedValueOnce(new Error('Could not save on this device.'))
  await expect(localCompletion(task, false)).rejects.toThrow('Could not save on this device.')
  expect(reopened).not.toHaveBeenCalled()
})
