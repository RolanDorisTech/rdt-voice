/* RDT Voice cross-origin isolation service worker.
   Adds COOP/COEP to same-origin responses only. Nothing is cached. */
const RDT_COI_SW_VERSION = "rdt-coi-controller-handshake-20261203";
const RDT_COEP = new URL(self.location.href).searchParams.get("coep") === "require-corp"
  ? "require-corp"
  : "credentialless";

self.addEventListener("install", event => {
  event.waitUntil(self.skipWaiting());
});

self.addEventListener("activate", event => {
  event.waitUntil(self.clients.claim());
});

/* Explicit claim handshake lets the page prove control before its one reload. */
self.addEventListener("message", event => {
  const data = event.data;
  if (!data || data.type !== "RDT_COI_CLAIM_AND_REPORT") return;

  const port = event.ports && event.ports[0];
  event.waitUntil(
    self.clients.claim().then(() => {
      if (port) {
        port.postMessage({
          ok: true,
          version: RDT_COI_SW_VERSION
        });
      }
    }).catch(error => {
      if (port) {
        port.postMessage({
          ok: false,
          version: RDT_COI_SW_VERSION,
          reason: String(error && error.message || error).slice(0, 120)
        });
      }
    })
  );
});

self.addEventListener("fetch", event => {
  const request = event.request;
  if (request.cache === "only-if-cached" && request.mode !== "same-origin") {
    return;
  }

  let url;
  try {
    url = new URL(request.url);
  } catch (error) {
    return;
  }

  if (url.origin !== self.location.origin) return;

  event.respondWith(fetch(request).then(response => {
    if (
      response.status < 200 ||
      response.status > 599 ||
      response.type === "opaque" ||
      response.type === "opaqueredirect"
    ) {
      return response;
    }

    const headers = new Headers(response.headers);
    headers.set("Cross-Origin-Opener-Policy", "same-origin");
    headers.set("Cross-Origin-Embedder-Policy", RDT_COEP);

    const body = [204, 205, 304].includes(response.status)
      ? null
      : response.body;

    return new Response(body, {
      status: response.status,
      statusText: response.statusText,
      headers
    });
  }));
});
