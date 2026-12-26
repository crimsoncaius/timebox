/* Delivers inactivity check-in notifications in every build. It has no fetch
 * handler, so pages and API responses always come from the network. */
self.addEventListener('install', () => self.skipWaiting())
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()))
self.addEventListener('notificationclick', event => {
  const question = event.notification.data?.activityQuestion
  if (!question) return
  event.notification.close()
  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({ type: 'window', includeUncontrolled: true })
    const client = windows.find(item => item.focused) ?? windows[0]
    if (!client) {
      await self.clients.openWindow('/settings?activity_check_in=' + encodeURIComponent(question))
      return
    }
    // The page navigates itself. Reloading it here could discard a draft.
    client.postMessage({ type: 'activity-check-in', question })
    await client.focus()
  })())
})
// Dismissal intentionally leaves the shared question pending. No new delivery
// is scheduled by the worker, reconnect, or a subsequent app launch.
