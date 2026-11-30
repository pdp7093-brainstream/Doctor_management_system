const CACHE_NAME = 'hitshree-static-v2';

self.addEventListener('install', event => {
    event.waitUntil(self.skipWaiting());
});

self.addEventListener('activate', event => {
    event.waitUntil((async () => {
        const cacheNames = await caches.keys();
        await Promise.all(cacheNames
            .filter(name => name.startsWith('hitshree-static-') && name !== CACHE_NAME)
            .map(name => caches.delete(name)));
        await self.clients.claim();
    })());
});

self.addEventListener('fetch', event => {
    if (event.request.method !== 'GET' || event.request.mode === 'navigate') return;

    event.respondWith(
        fetch(event.request)
            .catch(() => caches.match(event.request))
            .then(response => response || new Response('', { status: 504, statusText: 'Offline' }))
    );
});
