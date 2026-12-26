import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { AssistantConsent } from '../auth/AssistantConsent'
import { AccountSettings } from './AccountSettings'

const session = vi.hoisted(() => ({
  accountId: 'owner', signal: new AbortController().signal, accessToken: () => 'verified',
  reauthenticate: vi.fn(), signOut: vi.fn(), recheck: vi.fn(),
}))
vi.mock('../../lib/plannerSession', () => ({ multiUser: true, plannerSession: () => session }))

const api = vi.fn()
const account = { email: 'owner@example.test', status: 'active', admin: false, timezone: 'UTC' }
const created_at = '2026-11-01T06:00:00Z'

beforeEach(() => {
  vi.resetAllMocks()
  vi.stubGlobal('fetch', api)
  vi.stubGlobal('confirm', vi.fn(() => true))
  api.mockImplementation(async (url: string) => {
    if (url === '/api/account') return Response.json(account)
    if (url === '/api/account/grants') return Response.json([])
    throw new Error(`Unexpected request: ${url}`)
  })
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

it.each([['Sign out on all devices', '/account/sign-out-all'], ['Delete account', '/account/delete']])('confirms %s and ends only the local session after success', async (label, path) => {
  render(<AccountSettings />)
  await screen.findByText(account.email)
  expect(screen.queryByText('Manage access')).toBeNull()
  vi.mocked(confirm).mockReturnValueOnce(false)
  fireEvent.click(screen.getByRole('button', { name: label }))
  expect(api).toHaveBeenCalledTimes(2)
  api.mockResolvedValueOnce(Response.json({ status: 'ok' }))
  fireEvent.click(screen.getByRole('button', { name: label }))
  await waitFor(() => expect(session.signOut).toHaveBeenCalledOnce())
  expect(api).toHaveBeenLastCalledWith(`/api${path}`, expect.objectContaining({ method: 'POST', headers: expect.objectContaining({ Authorization: 'Bearer verified' }) }))
})

it('requests recent authentication without retrying a sensitive action automatically', async () => {
  render(<AccountSettings />)
  await screen.findByText(account.email)
  api.mockResolvedValueOnce(Response.json({ detail: 'Sign in again' }, { status: 428 }))
  fireEvent.click(screen.getByText('Export data'))
  fireEvent.click(await screen.findByText('Sign in again'))
  expect(session.reauthenticate).toHaveBeenCalledOnce()
  expect(api).toHaveBeenCalledTimes(3)
  expect(session.signOut).not.toHaveBeenCalled()
})

it('downloads the authenticated export without placing the token in a link', async () => {
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  const create = vi.fn(() => 'blob:local')
  vi.stubGlobal('URL', Object.assign(class extends URL {}, { createObjectURL: create, revokeObjectURL: vi.fn() }))
  render(<AccountSettings />)
  await screen.findByText(account.email)
  api.mockResolvedValueOnce(Response.json({ tasks: [] }))
  fireEvent.click(screen.getByText('Export data'))
  await waitFor(() => expect(click).toHaveBeenCalledOnce())
  expect(click.mock.instances[0]).toMatchObject({ download: 'timebox.json', href: 'blob:local' })
  expect(api.mock.calls[2][0]).toBe('/api/account/export')
})

it('lists grants and revokes one without ending the session', async () => {
  api.mockResolvedValueOnce(Response.json([
    { id: 'one', client: 'Reader', permissions: ['read'], created_at },
  ])).mockResolvedValueOnce(Response.json(account)).mockResolvedValueOnce(new Response(null, { status: 204 }))
  render(<AccountSettings />)
  fireEvent.click(await screen.findByText('1 connection'))
  fireEvent.click(screen.getByText('Revoke access'))
  await screen.findByText('No assistants connected.')
  expect(api.mock.calls[2][0]).toBe('/api/account/grants/one')
  expect(api.mock.calls[2][1].method).toBe('DELETE')
  expect(session.signOut).not.toHaveBeenCalled()
})

it('restricts access to admins, protects the owner and keeps invitee emails out of URLs', async () => {
  const admin = { ...account, admin: true }
  const directory = { accounts: [
    { ...admin, id: 'owner', created_at, provider: 'google' },
    { ...account, email: 'other@example.test', id: 'other', created_at, provider: 'google' },
  ], invitations: [{ email: 'invite+one@example.test', issued_at: created_at }] }
  api.mockResolvedValueOnce(Response.json([])).mockResolvedValueOnce(Response.json(admin))
    .mockResolvedValueOnce(Response.json(directory)).mockResolvedValueOnce(Response.json({}))
    .mockResolvedValueOnce(Response.json({ ...directory, invitations: [] }))
  render(<AccountSettings />)
  fireEvent.click(await screen.findByText('Manage access'))
  await screen.findByText('other@example.test')
  expect(screen.queryByText('Delete account')).toBeNull()
  expect(screen.getAllByText('Suspend')).toHaveLength(1)
  fireEvent.click(screen.getByText('Withdraw'))
  await waitFor(() => expect(screen.queryByText('Withdraw')).toBeNull())
  expect(api.mock.calls[3][0]).toBe('/api/admin/invitations/withdraw')
  expect(api.mock.calls[3][1].method).toBe('POST')
  expect(JSON.parse(api.mock.calls[3][1].body)).toEqual({ email: 'invite+one@example.test' })
})

it.each([
  ['Allow', true, false, false], ['Allow', true, true, true], ['Deny', true, true, false], ['Allow', false, false, false],
] as const)('asks for %s with write requested=%s and checked=%s', async (action, requested, checked, write) => {
  const redirect_uri = 'http://127.0.0.1:8010/callback'
  const replace = vi.fn()
  vi.stubGlobal('location', { replace })
  api.mockResolvedValueOnce(Response.json({ client: '<untrusted>', redirect_uri, write_requested: requested }))
    .mockResolvedValueOnce(Response.json(account)).mockResolvedValueOnce(Response.json({ redirect_url: `${redirect_uri}?state=test` }))
  render(<AssistantConsent requestId="request-1" />)
  await screen.findByText('<untrusted>')
  expect(screen.getByText(redirect_uri)).toBeVisible()
  if (requested) expect(screen.getByRole('checkbox')).not.toBeChecked()
  else expect(screen.queryByRole('checkbox')).toBeNull()
  if (checked) fireEvent.click(screen.getByRole('checkbox'))
  fireEvent.click(screen.getByText(action))
  await waitFor(() => expect(replace).toHaveBeenCalledWith(`${redirect_uri}?state=test`))
  expect(api.mock.calls[2][0]).toBe('/api/account/mcp/consent/request-1')
  expect(JSON.parse(api.mock.calls[2][1].body)).toEqual({ approve: action === 'Allow', write })
})

it('groups by assistant identity and pauses only the selected assistant', async () => {
  const reader = { id: 'one', assistant_id: 'a', client: 'Example', permissions: ['read'], created_at }
  api.mockResolvedValueOnce(Response.json([
    reader, { ...reader, id: 'two', permissions: ['read', 'write'] },
    { ...reader, id: 'three', assistant_id: 'b' },
  ])).mockResolvedValueOnce(Response.json(account)).mockResolvedValueOnce(new Response(null, { status: 204 }))
  render(<AccountSettings />)
  fireEvent.click(await screen.findByText('2 connections'))
  expect(screen.getAllByText('Example')).toHaveLength(2)
  fireEvent.click(screen.getByRole('checkbox', { name: 'Allow changes by Example' }))
  await screen.findByText('No assistants connected.')
  expect(api.mock.calls[2][0]).toBe('/api/account/assistants/a')
  expect(api.mock.calls[2][1]).toMatchObject({ method: 'PATCH', body: '{"allow_changes":false}' })
})

it('confirms disconnecting every connection for one assistant', async () => {
  const paused = { id: 'one', assistant_id: 'a', client: 'Example', permissions: ['read'], created_at, write_paused: true }
  api.mockResolvedValueOnce(Response.json([paused, { ...paused, id: 'two' }]))
    .mockResolvedValueOnce(Response.json(account)).mockResolvedValueOnce(new Response(null, { status: 204 }))
  render(<AccountSettings />)
  const disconnect = await screen.findByText('Disconnect')
  expect((screen.getByRole('checkbox') as HTMLInputElement).checked).toBe(false)
  vi.mocked(confirm).mockReturnValueOnce(false)
  fireEvent.click(disconnect)
  expect(api).toHaveBeenCalledTimes(2)
  fireEvent.click(disconnect)
  await screen.findByText('No assistants connected.')
  expect(api.mock.calls[2][0]).toBe('/api/account/assistants/a?grant=one&grant=two')
  expect(api.mock.calls[2][1].method).toBe('DELETE')
})

it('keeps a connection added after the list was shown and says it still has access', async () => {
  const listed = { id: 'one', assistant_id: 'a', client: 'Example', permissions: ['read'], created_at }
  api.mockResolvedValueOnce(Response.json([listed])).mockResolvedValueOnce(Response.json(account))
    .mockResolvedValueOnce(new Response(null, { status: 204 }))
    .mockResolvedValueOnce(Response.json([{ ...listed, id: 'new' }]))
  render(<AccountSettings />)
  fireEvent.click(await screen.findByText('Disconnect'))
  await screen.findByText('Removed the listed connections. Example has a newer connection that still has access.')
  expect(api.mock.calls[2][0]).toBe('/api/account/assistants/a?grant=one')
  expect(screen.getByText('1 connection')).toBeVisible()
})

it.each(['Disconnect', 'Revoke access'])('refreshes and explains when %s finds the connection already removed', async label => {
  const listed = { id: 'one', assistant_id: 'a', client: 'Example', permissions: ['read'], created_at }
  api.mockResolvedValueOnce(Response.json([listed])).mockResolvedValueOnce(Response.json(account))
    .mockResolvedValueOnce(Response.json({ detail: 'Unavailable' }, { status: 404 }))
  render(<AccountSettings />)
  fireEvent.click(await screen.findByText('1 connection'))
  fireEvent.click(screen.getByText(label))
  await screen.findByText('That access was already removed. The list is now up to date.')
  expect(screen.getByText('No assistants connected.')).toBeVisible()
  expect(screen.queryByRole('alert')).toBeNull()
})
