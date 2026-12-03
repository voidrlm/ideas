// Keeps the page itself on the phone, so Ideas opens when your computer can't be reached (it's off, or
// the phone has no signal).  The page's files come from the network when there is one, so they're
// always the newest; what was fetched last is what opens otherwise.  What's in your lists is kept by
// the page (lists.js), not here.
const SHELL = 'ideas-shell-1';
const FILES = ['./', 'app.css', 'app.js', 'lists.js', 'manifest.webmanifest', 'icon.svg'];
const PATIENCE = 4000;        // ms to wait for the network before opening what's kept

self.addEventListener('install', (ev) => {
  ev.waitUntil(caches.open(SHELL).then((c) => c.addAll(FILES)).catch(() => {}).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (ev) => {
  ev.waitUntil(caches.keys()
    .then((names) => Promise.all(names.filter((n) => n !== SHELL).map((n) => caches.delete(n))))
    .then(() => self.clients.claim()));
});

function inTime(promise, ms) {
  return new Promise((ok, fail) => {
    const t = setTimeout(() => fail(new Error('slow')), ms);
    promise.then((v) => { clearTimeout(t); ok(v); }, (e) => { clearTimeout(t); fail(e); });
  });
}

async function newestOrKept(request) {
  const cache = await caches.open(SHELL);
  const url = new URL(request.url);
  const key = url.origin + url.pathname;            // without ?… and #…
  const asked = fetch(request).then((r) => {
    if (!r.ok) throw new Error('not there');        // your computer is off: the relay says so with a 503
    cache.put(key, r.clone());
    return r;
  });
  try {
    return await inTime(asked, PATIENCE);
  } catch (e) {
    asked.catch(() => {});                          // if it arrives late it's still kept for next time
    const kept = await cache.match(key);
    if (kept) return kept;
    return asked.catch(() => new Response('Your computer can’t be reached.', { status: 503 }));
  }
}

self.addEventListener('fetch', (ev) => {
  const url = new URL(ev.request.url);
  if (ev.request.method !== 'GET' || url.origin !== self.location.origin) return;
  if (url.pathname.startsWith('/api/') || url.pathname.startsWith('/__ideas')) return;    // the page asks those itself
  ev.respondWith(newestOrKept(ev.request));
});
