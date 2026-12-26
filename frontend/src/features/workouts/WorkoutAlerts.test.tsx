import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, expect, test, vi } from 'vitest'
import { fetchJson } from '../../lib/api/client'
import { WorkoutPluginSettings } from './WorkoutSettings'
import { WorkoutProvider } from './WorkoutProvider'
import type { Snapshot } from './workoutModel'

vi.mock('../../lib/api/client', async original => ({ ...await original<typeof import('../../lib/api/client')>(), fetchJson: vi.fn() }))
vi.mock('../activity/activityRepository', () => ({
  getActivityRepository: () => ({ refresh: async () => {}, subscribe: () => () => {}, getSnapshot: () => ({ snapshot: null }) }),
}))

const snapshot: Snapshot = {
  revision: 1, enabled: true, timezone: 'UTC', current: null, habits: [], plans: [], types: [{ id: 7, name: 'exercise/gym' }],
  settings: { task_type_ids: [7], unit: 'kg', names: ['Push'], rest_seconds: 90, auto_rest: false,
    rest_overrides: {}, increment: 2.5, habit_id: null, habit_minutes: 20, habit_time_only: true },
  library: {}, workouts: {},
}

beforeEach(() => {
  localStorage.clear()
  vi.mocked(fetchJson).mockResolvedValue(snapshot)
})

const alertsKey = () => Object.keys(localStorage).find(key => key.includes('workouts:alerts'))!
const saved = () => JSON.parse(localStorage.getItem(alertsKey())!)
async function openSettings() {
  const user = userEvent.setup()
  render(<MemoryRouter><WorkoutProvider><WorkoutPluginSettings /></WorkoutProvider></MemoryRouter>)
  await user.click(await screen.findByRole('button', { name: 'Configure' }))
  return user
}

test.each([['Sound', 'Vibration'], ['Vibration', 'Sound']])('enabling %s in an older tab keeps %s from another tab', async (mine, theirs) => {
  const user = await openSettings()
  await user.click(screen.getByRole('checkbox', { name: mine }))
  await user.click(screen.getByRole('checkbox', { name: mine }))
  // Another tab has saved its choice, but this tab has not processed the storage event.
  localStorage.setItem(alertsKey(), JSON.stringify({ ...saved(), [theirs.toLowerCase()]: true }))
  await user.click(screen.getByRole('checkbox', { name: mine }))
  expect(saved()).toEqual({ sound: true, vibration: true })
  expect(screen.getByRole('checkbox', { name: theirs })).toBeChecked()
})

test('an open form shows alert choices saved in another tab', async () => {
  const user = await openSettings()
  await user.click(screen.getByRole('checkbox', { name: 'Sound' }))
  const key = alertsKey()
  localStorage.setItem(key, JSON.stringify({ sound: false, vibration: true }))
  act(() => { window.dispatchEvent(new StorageEvent('storage', { key })) })
  expect(screen.getByRole('checkbox', { name: 'Sound' })).not.toBeChecked()
  expect(screen.getByRole('checkbox', { name: 'Vibration' })).toBeChecked()
})

test('both choices apply in this tab when the browser cannot store them', async () => {
  const user = await openSettings()
  const setItem = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('Full') })
  await user.click(screen.getByRole('checkbox', { name: 'Sound' }))
  await user.click(screen.getByRole('checkbox', { name: 'Vibration' }))
  expect(screen.getByRole('checkbox', { name: 'Sound' })).toBeChecked()
  expect(screen.getByRole('checkbox', { name: 'Vibration' })).toBeChecked()
  setItem.mockRestore()
})
