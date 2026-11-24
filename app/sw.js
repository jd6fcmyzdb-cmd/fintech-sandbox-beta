self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()));

self.addEventListener('push', event => {
  event.waitUntil((async () => {
    const payload = event.data?.json();
    if (!payload) return;
    // Check the active account before showing private investment information.
    let account;
    try {
      const response = await fetch('/api/session', {cache: 'no-store', credentials: 'same-origin'});
      account = (await response.json()).username;
    } catch {
      await self.registration.showNotification('Fintech Sandbox', {
        body: '새 알림이 있습니다. 앱에서 확인해 주세요.', tag: payload.tag
      });
      return;
    }
    if (!account || account !== payload.account) return;
    await self.registration.showNotification(payload.title, {
      body: payload.body, tag: payload.tag, icon: '/icon.svg', data: {url: '/#alerts'}
    });
  })());
});

self.addEventListener('notificationclick', event => {
  event.notification.close();
  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({type: 'window', includeUncontrolled: true});
    const existing = windows.find(client => new URL(client.url).origin === self.location.origin);
    if (existing) { await existing.navigate('/#alerts'); return existing.focus(); }
    return self.clients.openWindow('/#alerts');
  })());
});
