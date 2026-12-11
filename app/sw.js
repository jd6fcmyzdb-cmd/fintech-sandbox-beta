const notificationTarget=url=>url==='/#market' || url==='/#strategy' || (typeof url==='string' && (/^\/#strategy\/[1-9]\d{0,14}$/.test(url) || /^\/#research\/[A-Z0-9.]{1,12}$/.test(url))) ? url : '/#alerts';
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()));

self.addEventListener('push', event => {
  event.waitUntil((async () => {
    let payload;
    try { payload = event.data?.json(); } catch { return; }
    if (!payload) return;
    // Check the active account before showing private investment information.
    let account;
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 5000);
    try {
      const response = await fetch('/api/session', {cache: 'no-store', credentials: 'same-origin', signal:controller.signal});
      if (!response.ok) throw new Error('Session unavailable');
      account = (await response.json()).username;
    } catch {
      await self.registration.showNotification('Fintech Sandbox', {
        body: '새 알림이 있습니다. 앱에서 확인해 주세요.', tag: payload.tag,
        data: {url:'/#alerts'}
      });
      return;
    } finally { clearTimeout(timer); }
    if (!account || account !== payload.account) return;
    await self.registration.showNotification(payload.title, {
      body: payload.body, tag: payload.tag, icon: '/icon.svg', data: {url: notificationTarget(payload.url)}
    });
  })());
});

self.addEventListener('notificationclick', event => {
  event.notification.close();
  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({type: 'window', includeUncontrolled: true});
    const existing = windows.find(client => new URL(client.url).origin === self.location.origin);
    const target = notificationTarget(event.notification.data?.url);
    if (existing) { await existing.navigate(target); return existing.focus(); }
    return self.clients.openWindow(target);
  })());
});
