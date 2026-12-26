// No login tokens, planner API access, or notification text are cached here.
const store = 'timebox-assistant-delivery'
const key = '/assistant-delivery/state'
const windows = () => self.clients.matchAll({ type: 'window', includeUncontrolled: true })
const notices = () => self.registration.getNotifications()
const tag = id => 'timebox.' + id
let chain = Promise.resolve()
function update(event, change) {
  chain = chain.catch(() => {}).then(async () => {
    const cache = await caches.open(store)
    const prior = await (await cache.match(key))?.json() || {}
    const next = await change(prior)
    if (next) await cache.put(key, new Response(JSON.stringify(next)))
  })
  event.waitUntil(chain)
}
async function badge(value) {
  try {
    if (value) await navigator.setAppBadge?.(value)
    else await navigator.clearAppBadge?.()
  } catch { /* Badge support varies by OS. */ }
}
async function clear() {
  for (const item of await notices()) item.close()
  await badge(0)
}
self.addEventListener('message', event => update(event, async state => {
  const data = event.data
  if (data.type === 'bind' && data.binding && state.binding !== data.binding) {
    await clear()
    return { binding: data.binding }
  }
  if (!state.binding || data.binding !== state.binding) return
  if (data.type === 'clear') {
    await clear()
    await (await self.registration.pushManager.getSubscription())?.unsubscribe().catch(() => {})
    return {}
  }
  if (data.type === 'ready') {
    if (state.tap) event.source.postMessage(state.tap)
    for (const display of state.displays || []) event.source.postMessage(display)
    delete state.tap
    delete state.displays
    return state
  }
  if (data.type === 'sync' && data.revision >= (state.revision || 0)) {
    for (const notice of await notices()) {
      if (!data.items.some(row => tag(row.id) === notice.tag && row.version === notice.data.version)) notice.close()
    }
    await badge(data.badge)
    return { ...state, revision: data.revision }
  }
}))
self.addEventListener('push', event => update(event, async state => {
  const data = event.data.json()
  if (!state.binding || data.binding !== state.binding || !data.id) return
  const { binding, id, version } = data
  if (data.withdraw) {
    for (const n of await notices()) if (n.tag === tag(id) && n.data.version <= version) n.close()
  } else {
    if (data.revision < (state.revision || 0)) return
    const clients = await windows()
    if (clients.some(c => c.focused && c.visibilityState === 'visible')) return
    const titles = { undo: 'Undo', retry: 'Retry', reply: 'Reply' }
    await self.registration.showNotification(data.title, {
      tag: tag(id), data: { binding, id, version }, body: data.text,
      actions: data.actions.filter(a => titles[a]).map(action => ({ action, title: titles[action] })),
    })
    const display = { type: 'display', binding, id, version }
    if (clients.length) clients[0].postMessage(display)
    else state.displays = [...(state.displays || []), display].slice(-100)
  }
  if (data.revision >= (state.revision || 0)) await badge(data.badge)
  return { ...state, revision: Math.max(state.revision || 0, data.revision) }
}))
self.addEventListener('notificationclick', event => update(event, async state => {
  event.notification.close()
  const data = event.notification.data
  if (!state.binding || state.binding !== data.binding) return
  const tap = { ...data, type: 'tap', action: event.action || 'view' }
  const client = (await windows()).find(c => new URL(c.url).origin === self.location.origin)
  if (client) {
    await client.focus()
    client.postMessage(tap)
  } else {
    await self.clients.openWindow('/')
    return { ...state, tap }
  }
}))
