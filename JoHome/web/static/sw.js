// SPDX-License-Identifier: EUPL-1.2
"use strict";
const CACHE = "johome-shell-v21";
const ASSETS = ["/","/index.html","/app.css?v=6","/app.js?v=21","/temperature-charts.js?v=5","/manifest.webmanifest","/icon-192.png","/icon-512.png"];
self.addEventListener("install",event=>{
  event.waitUntil(caches.open(CACHE).then(cache=>cache.addAll(ASSETS)).then(()=>self.skipWaiting()));
});
self.addEventListener("activate",event=>{
  event.waitUntil(caches.keys().then(keys=>Promise.all(keys.filter(k=>k.startsWith("johome-shell-")&&k!==CACHE).map(k=>caches.delete(k)))).then(()=>self.clients.claim()));
});
self.addEventListener("fetch",event=>{
  const req=event.request;
  const url=new URL(req.url);
  if(req.method!=="GET" || url.origin!==self.location.origin || !ASSETS.includes(url.pathname+url.search)) return;
  event.respondWith(fetch(req).then(response=>{
    if(response.ok&&!response.redirected){const copy=response.clone();caches.open(CACHE).then(c=>c.put(req,copy));}
    return response;
  }).catch(()=>caches.match(req)));
});
