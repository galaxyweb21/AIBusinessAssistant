/* Service worker for the till. Served at /sw.js (see AIBusinessAssistant/pwa.py).
   - static files: served from the device first, refreshed quietly in the background
   - the till page: always tries the network first; when offline it opens the last copy it saw
   - everything else (other pages, forms, POSTs, other websites): untouched, goes straight to the network */
const VERSION = "till-v1";
const STATIC_CACHE = VERSION + "-static";
const PAGE_CACHE = VERSION + "-pages";
const POS_URL = "__POS_URL__";
const LOGIN_URL = "__LOGIN_URL__";
const LOGOUT_URL = "__LOGOUT_URL__";
const STATIC_URL = "__STATIC_URL__";

self.addEventListener("install", function () { self.skipWaiting(); });

self.addEventListener("activate", function (event) {
  event.waitUntil(
    caches.keys()
      .then(function (keys) { return Promise.all(keys.filter(function (k) { return k.indexOf(VERSION) !== 0; }).map(function (k) { return caches.delete(k); })); })
      .then(function () { return self.clients.claim(); })
  );
});

function offlinePage() {
  const html = '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">' +
    '<title>Offline</title><body style="font-family:system-ui,sans-serif;max-width:30rem;margin:15vh auto;padding:0 1rem;text-align:center">' +
    '<h2>You are offline</h2><p>This page was not saved on this device. The till still works: open it once while online and it will be available without internet.</p>' +
    '<p><a href="' + POS_URL + '">Open the till</a></p></body>';
  return new Response(html, { status: 503, headers: { "Content-Type": "text/html; charset=utf-8" } });
}

self.addEventListener("fetch", function (event) {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  // Signing out or in on a shared device: forget the saved till page.
  if (url.pathname === LOGOUT_URL || url.pathname === LOGIN_URL) {
    event.waitUntil(caches.delete(PAGE_CACHE));
    return;
  }

  if (url.pathname.indexOf(STATIC_URL) === 0) {
    event.respondWith(
      caches.open(STATIC_CACHE).then(function (cache) {
        return cache.match(req).then(function (hit) {
          const fresh = fetch(req).then(function (res) {
            if (res && res.ok) cache.put(req, res.clone());
            return res;
          }).catch(function () { return hit; });
          return hit || fresh;
        });
      })
    );
    return;
  }

  // The till page itself (a full page load, not the "load more products" call).
  if (url.pathname === POS_URL && req.mode === "navigate") {
    event.respondWith(
      fetch(req).then(function (res) {
        const looksLikeLogin = res.redirected && new URL(res.url).pathname === LOGIN_URL;
        if (res.ok && !looksLikeLogin && !url.search) {
          const copy = res.clone();
          caches.open(PAGE_CACHE).then(function (cache) { cache.put(POS_URL, copy); });
        }
        return res;
      }).catch(function () {
        return caches.open(PAGE_CACHE).then(function (cache) { return cache.match(POS_URL); })
          .then(function (hit) { return hit || offlinePage(); });
      })
    );
    return;
  }

  if (req.mode === "navigate") {
    event.respondWith(fetch(req).catch(function () { return offlinePage(); }));
  }
});
