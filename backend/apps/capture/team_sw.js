/* The team app's service worker (P3-I10, ADR-0007). Served by Django at /team/sw.js, which
 * fills in VERSION and PRECACHE (apps/capture/views.py).
 *
 * It keeps the app's own files on the phone, so /team/ opens without internet. It never
 * touches data: API calls, photo uploads and anything on another address go straight to the
 * network, and the app itself keeps drafts in IndexedDB and retries.
 */
"use strict";

const VERSION = "__VERSION__";
const PRECACHE = "__PRECACHE__";
const CACHE = `tolet-team-${VERSION}`;

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(CACHE)
      .then((cache) => cache.addAll(PRECACHE.map((url) => new Request(url, { cache: "reload" }))))
      .then(() => self.skipWaiting()),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((names) =>
        Promise.all(
          names.filter((name) => name.startsWith("tolet-team-") && name !== CACHE).map((name) => caches.delete(name)),
        ),
      )
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin || url.pathname.startsWith("/api/")) return;
  if (request.mode === "navigate") {
    // Every page of the app is the same shell: the cached one works offline.
    event.respondWith(caches.match("/team/", { cacheName: CACHE }).then((hit) => hit || fetch(request)));
    return;
  }
  event.respondWith(caches.match(request, { cacheName: CACHE }).then((hit) => hit || fetch(request)));
});
