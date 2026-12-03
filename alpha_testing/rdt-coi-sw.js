/* RDT Voice cross-origin isolation service worker.
   Adds COOP/COEP to same-origin responses only so the page can use SharedArrayBuffer (multi-threaded WASM).
   COEP "credentialless" is used so CORS requests (jsDelivr, Hugging Face) keep working. Nothing is cached. */
const RDT_COEP = new URL(self.location.href).searchParams.get("coep") === "require-corp" ? "require-corp" : "credentialless";
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", e => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", e => {
  const r = e.request;
  if (r.cache === "only-if-cached" && r.mode !== "same-origin") return;
  let u; try { u = new URL(r.url); } catch { return; }
  if (u.origin !== self.location.origin) return;
  e.respondWith(fetch(r).then(res => {
    if (res.status < 200 || res.status > 599 || res.type === "opaque" || res.type === "opaqueredirect") return res;
    const h = new Headers(res.headers);
    h.set("Cross-Origin-Opener-Policy", "same-origin");
    h.set("Cross-Origin-Embedder-Policy", RDT_COEP);
    const body = [204, 205, 304].includes(res.status) ? null : res.body;
    return new Response(body, { status: res.status, statusText: res.statusText, headers: h });
  }));
});
