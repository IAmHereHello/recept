// Minimal service worker: makes the app installable and shows a friendly
// "Geen verbinding" page when a page can't be loaded. Nothing else is cached:
// pages, scripts and API answers always come from the network, so the app
// never shows old data.
//
// The offline page lives inline in this file instead of being fetched and
// cached on install, because the site sits behind Cloudflare Access: a fetch
// with an expired Access session would be redirected to the login page and
// that would be cached instead.

const OFFLINE_HTML = `<!doctype html>
<html lang="nl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#16a34a">
<title>Geen verbinding · ReceptApp</title>
<style>
  html, body { margin: 0; height: 100%; }
  body { font-family: system-ui, -apple-system, sans-serif; background: #f9fafb; color: #111827;
         display: flex; align-items: center; justify-content: center; padding: 24px; box-sizing: border-box; }
  .card { background: #fff; border: 1px solid #f3f4f6; border-radius: 16px; box-shadow: 0 1px 2px rgba(0,0,0,.05);
          padding: 28px 24px; max-width: 360px; width: 100%; text-align: center; }
  .icon { width: 56px; height: 56px; border-radius: 14px; background: #16a34a; display: inline-flex;
          align-items: center; justify-content: center; margin-bottom: 12px; }
  h1 { font-size: 20px; margin: 0 0 6px; }
  p { color: #6b7280; font-size: 14px; margin: 0 0 20px; line-height: 1.4; }
  button { background: #16a34a; color: #fff; border: 0; border-radius: 12px; padding: 12px 20px;
           font-size: 15px; font-weight: 600; width: 100%; cursor: pointer; }
  button:active { background: #15803d; }
</style>
</head>
<body>
  <div class="card">
    <div class="icon">
      <svg width="30" height="30" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17 21a1 1 0 0 0 1-1v-5.35c0-.457.316-.844.727-1.041a4 4 0 0 0-2.134-7.589 5 5 0 0 0-9.186 0 4 4 0 0 0-2.134 7.588c.411.198.727.585.727 1.041V20a1 1 0 0 0 1 1Z"/><path d="M6 17h12"/></svg>
    </div>
    <h1>Geen verbinding</h1>
    <p>ReceptApp kan nu niet bij de server. Controleer je internet en probeer het opnieuw.</p>
    <button onclick="location.reload()">Opnieuw proberen</button>
  </div>
  <script>window.addEventListener('online', function () { location.reload() })</script>
</body>
</html>`

self.addEventListener('install', () => self.skipWaiting())

self.addEventListener('activate', event => {
  event.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys.map(k => caches.delete(k))))
      .then(() => self.clients.claim())
      .then(() => self.clients.matchAll({ type: 'window', includeUncontrolled: true }))
      .then(clients => Promise.all(clients.map(client => client.navigate(client.url))))
  )
})

// Only page loads (navigations) are handled; everything else (API, images,
// scripts) goes straight to the network as if there were no service worker.
self.addEventListener('fetch', event => {
  if (event.request.mode !== 'navigate') return
  event.respondWith(
    fetch(event.request).catch(() =>
      new Response(OFFLINE_HTML, {
        status: 200,
        headers: { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' },
      })
    )
  )
})

// ---- Push notifications (vriezerplan reminders)
// The message arrives encrypted from Google's push service, not through
// Cloudflare, so it is shown even when the Cloudflare Access login has
// expired. Only opening the app after a tap needs a valid login.
self.addEventListener('push', event => {
  let data = {}
  try {
    data = event.data ? event.data.json() : {}
  } catch {
    data = { body: event.data ? event.data.text() : '' }
  }
  event.waitUntil(
    self.registration.showNotification(data.title || 'ReceptApp', {
      body: data.body || '',
      icon: '/icon-192.png',
      tag: data.tag || undefined,
      renotify: Boolean(data.tag),
      data: { url: data.url || '/vriezer' },
    })
  )
})

self.addEventListener('notificationclick', event => {
  event.notification.close()
  const url = new URL(event.notification.data?.url || '/vriezer', self.location.origin).href
  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({ type: 'window', includeUncontrolled: true })
    for (const client of windows) {
      if (client.url.startsWith(self.location.origin)) {
        try {
          const navigated = await client.navigate(url)
          return (navigated || client).focus()
        } catch {
          // not controlled by this worker: fall through and open a new window
        }
      }
    }
    return self.clients.openWindow(url)
  })())
})

// The browser can renew a subscription by itself; register the new one so
// reminders keep arriving. Best effort: fails quietly if the Cloudflare login
// expired (then pressing "Meldingen aanzetten" again fixes it).
self.addEventListener('pushsubscriptionchange', event => {
  event.waitUntil((async () => {
    const old = event.oldSubscription
    const sub = event.newSubscription ||
      await self.registration.pushManager.subscribe(old?.options || { userVisibleOnly: true })
    await fetch('/api/vriezerplan/apparaten', {
      method: 'POST',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...sub.toJSON(), oud_endpoint: old?.endpoint, naam: 'Telefoon (vernieuwd)' }),
    })
  })().catch(() => {}))
})
