import { afterEach, expect, it, vi } from 'vitest'
import { checkedAction, subscribePush } from './delivery'
import { clearDevice, deviceFor, setAlertPreference, storedDevice } from '../../lib/notificationDevice'
import type { Notice } from './notifications'

it('rejects stale actions, unsupported controls and a tap from an earlier login', () => {
  const alice = deviceFor('alice')
  const row = { id: 'a', version: 5, actions: ['undo'], unread: true } as Notice
  const tap = { id: 'a', version: 5, action: 'undo', binding: alice.binding }
  expect(checkedAction(tap, row, alice.binding)).toBe('undo')
  expect(checkedAction(tap, { ...row, version: 6 }, alice.binding)).toBeUndefined()
  expect(checkedAction(tap, { ...row, unread: false }, alice.binding)).toBeUndefined()
  expect(checkedAction({ ...tap, action: 'apply_group' }, row, alice.binding)).toBeUndefined()
  const bob = deviceFor('bob')
  expect(bob.installation).toBe(alice.installation)
  expect(checkedAction(tap, row, bob.binding)).toBeUndefined()
})

afterEach(() => {
  vi.unstubAllGlobals()
  localStorage.removeItem('timebox:assistant:delivery')
})

it('honors browser denial without prompting again on resume', async () => {
  const requestPermission = vi.fn().mockResolvedValue('denied')
  const register = vi.fn()
  vi.stubGlobal('Notification', { permission: 'denied', requestPermission })
  vi.stubGlobal('PushManager', {})
  vi.stubGlobal('navigator', { serviceWorker: { register, getRegistration: vi.fn() } })
  const config = { available: true, subscribed: false, public_key: 'fixture', preview: 'summary' }
  await expect(subscribePush(config, true)).rejects.toThrow(/browser settings/)
  await expect(subscribePush(config, false)).rejects.toThrow(/browser settings/)
  expect(requestPermission).toHaveBeenCalledOnce()
  expect(register).not.toHaveBeenCalled()
  expect(storedDevice()?.wantsAlerts).toBeFalsy()
})

it('clears local delivery before remote revocation and ignores a delayed opt-in', async () => {
  const alice = deviceFor('alice')
  setAlertPreference(alice.binding, true)
  const fetch = vi.fn().mockRejectedValue(new Error('Offline'))
  vi.stubGlobal('fetch', fetch)
  clearDevice('alice', 'fixture-token')
  expect(storedDevice()?.binding).toBe('')
  const bob = deviceFor('bob')
  setAlertPreference(alice.binding, true)
  expect(storedDevice()).toEqual(bob)
  expect(bob.wantsAlerts).toBeFalsy()
  expect(bob.installation).toBe(alice.installation)
  expect(JSON.parse(fetch.mock.calls[0][1].body)).toMatchObject({ binding: alice.binding, action: 'revoke' })
  expect(JSON.stringify(storedDevice())).not.toContain('fixture-token')
})

it('does not apply a pending permission decision to another account', async () => {
  const fetch = vi.fn()
  vi.stubGlobal('fetch', fetch)
  vi.stubGlobal('PushManager', {})
  vi.stubGlobal('Notification', { requestPermission: async () => 'denied' })
  vi.stubGlobal('navigator', { serviceWorker: { getRegistration: vi.fn() } })
  const decision = subscribePush({ available: true, subscribed: true, preview: 'summary' }, true)
  const bob = deviceFor('bob')
  await expect(decision).rejects.toThrow('Account changed')
  expect(storedDevice()).toEqual(bob)
  expect(fetch).not.toHaveBeenCalled()
})
