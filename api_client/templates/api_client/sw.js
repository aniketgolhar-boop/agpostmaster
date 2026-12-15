{% load static %}const APP_VERSION = "{{ APP_VERSION|escapejs }}";
const STATIC_CACHE = "agpostmaster-static-" + APP_VERSION;

const PRECACHE_URLS = [
    "{% static 'api_client/css/app.css' %}?v=" + encodeURIComponent(APP_VERSION),
    "{% static 'api_client/js/app.js' %}?v=" + encodeURIComponent(APP_VERSION),
    "{% static 'api_client/img/agpm-logo.svg' %}?v=" + encodeURIComponent(APP_VERSION)
];

self.addEventListener("install", (event) => {
    event.waitUntil(
        caches.open(STATIC_CACHE).then((cache) => cache.addAll(PRECACHE_URLS))
    );
    self.skipWaiting();
});

self.addEventListener("activate", (event) => {
    event.waitUntil(
        caches.keys().then((keys) =>
            Promise.all(
                keys
                    .filter((key) => key.startsWith("agpostmaster-") && key !== STATIC_CACHE)
                    .map((key) => caches.delete(key))
            )
        ).then(() => self.clients.claim())
    );
});

self.addEventListener("fetch", (event) => {
    const req = event.request;
    if (req.method !== "GET") return;

    const url = new URL(req.url);
    // Never intercept cross-origin or localhost API calls
    if (url.origin !== self.location.origin) return;

    // Only cache versioned static assets (?v=APP_VERSION); HTML/API always stay fresh from network
    const isVersionedStatic =
        url.pathname.startsWith("/static/") &&
        url.searchParams.get("v") === APP_VERSION;

    if (!isVersionedStatic) {
        return;
    }

    event.respondWith(
        caches.match(req).then((cached) => {
            if (cached) return cached;
            return fetch(req).then((networkResp) => {
                if (networkResp && networkResp.ok) {
                    const clone = networkResp.clone();
                    caches.open(STATIC_CACHE).then((cache) => cache.put(req, clone));
                }
                return networkResp;
            });
        })
    );
});
