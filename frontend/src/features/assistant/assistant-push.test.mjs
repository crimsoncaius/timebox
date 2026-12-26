import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
import { expect, it, vi } from 'vitest'

const source = readFileSync('public/assistant-push.js', 'utf8')
const message = { binding: 'alice', id: 'notice', version: 3, revision: 7, title: 'Timebox',
  text: 'Assistant has a question.', actions: ['reply'], badge: 1 }
function worker() {
  const handlers = {}
  const notices = new Map()
  const windows = []
  const unsubscribe = vi.fn(async () => true)
  const openWindow = vi.fn()
  const setAppBadge = vi.fn()
  let state
  runInNewContext(source, {
    Response, URL,
    self: {
      addEventListener: (name, fn) => { handlers[name] = fn },
      location: { origin: 'https://example.org' },
      clients: { matchAll: () => windows, openWindow },
      registration: {
        getNotifications: () => [...notices.values()],
        showNotification: (title, options) => notices.set(options.tag, {
          title, ...options, close: () => notices.delete(options.tag),
        }),
        pushManager: { getSubscription: () => ({ unsubscribe }) },
      },
    },
    caches: { open: () => ({
      match: () => state?.clone(), put: (_, value) => { state = value },
    }) },
    navigator: { setAppBadge },
  })
  function emit(name, event) {
    let done
    handlers[name]({ ...event, waitUntil: promise => { done = promise } })
    return done
  }
  return { windows, notices, openWindow, unsubscribe, setAppBadge,
    push: (extra = {}) => emit('push', { data: { json: () => ({ ...message, ...extra }) } }),
    click: notification => emit('notificationclick', { notification, action: 'reply' }),
    post: (type, extra, source) => emit('message', { data: { type, binding: 'alice', ...extra }, source }),
  }
}

it('coalesces background alerts and withdraws only the matching version', async () => {
  const w = worker()
  await w.post('bind')
  await w.push()
  await w.push()
  expect(w.notices.size).toBe(1)
  expect(w.setAppBadge).toHaveBeenCalledWith(1)
  await w.push({ withdraw: true, version: 2 })
  expect(w.notices.size).toBe(1)
  await w.post('sync', { items: [], revision: 8, badge: 0 })
  await w.push()
  expect(w.notices.size).toBe(0)
  w.windows.push({ visibilityState: 'visible', focused: true })
  await w.push({ revision: 9 })
  expect(w.notices.size).toBe(0)
})

it('delivers a cold-start action once, with no preview or action in the URL', async () => {
  const w = worker()
  await w.post('bind')
  await w.push()
  await w.click(w.notices.get('timebox.notice'))
  expect(w.openWindow).toHaveBeenCalledWith('/')
  const source = { postMessage: vi.fn() }
  await w.post('ready', {}, source)
  await w.post('ready', {}, source)
  expect(source.postMessage.mock.calls.map(([data]) => data.type)).toEqual(['tap', 'display'])
  expect(source.postMessage.mock.calls[0][0]).toEqual({ type: 'tap', action: 'reply', id: 'notice', version: 3, binding: 'alice' })
})

it('removes copies on sign-out and ignores delayed pushes, taps and clears for a previous login', async () => {
  const w = worker()
  await w.post('bind')
  await w.push()
  const stale = w.notices.get('timebox.notice')
  await w.post('clear')
  expect(w.unsubscribe).toHaveBeenCalledOnce()
  await w.post('bind', { binding: 'bob' })
  await w.post('clear')
  await w.push()
  await w.click(stale)
  expect(w.openWindow).not.toHaveBeenCalled()
  expect(w.notices.size).toBe(0)
  await w.push({ binding: 'bob' })
  expect(w.notices.size).toBe(1)
})
