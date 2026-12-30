'use strict';
// No fetch handler or offline cache. Folio always checks the session.
self.addEventListener('push', event => {
  const test = event.data?.text() === 'test';
  event.waitUntil(self.registration.showNotification('Folio', {
    body: test ? 'Test received. Notifications are on.' : 'You have new alerts to review.',
    icon: '/static/folio-icon-192.png',
    tag: test ? 'folio-test' : 'folio-alerts'
  }));
});
self.addEventListener('notificationclick', event => {
  event.notification.close();
  event.waitUntil((async()=>{
    const target='/Overview/?inbox=1';
    const windows=await self.clients.matchAll({type:'window',includeUncontrolled:true});
    const existing=windows.find(w=>new URL(w.url).pathname==='/Overview/');
    if(existing){
      try{
        await existing.focus();
        const next=await existing.navigate(target);
        if(next)return;
      }catch{}
    }
    await self.clients.openWindow(target);
  })());
});
