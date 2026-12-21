

/**

 * RDT Voice v0.2-DEV.6 - EasyWhisper worker (GitHub / Regular Version)

 * PolyForm Noncommercial License 1.0.0 - Copyright (c) 2026 RolanDorisTech

 * Source: https://github.com/RolanDorisTech/rdt-voice

 * Commercial licensing: see COMMERCIAL_LICENSE.md or contact woknewsbusiness@gmail.com

 *

 * This file is part of RDT Voice project code licensed under PolyForm Noncommercial 1.0.0.

 * Third-party: @huggingface/transformers (Apache 2.0) - https://github.com/huggingface/transformers.js

 * Whisper models retain their own licenses (OpenAI / Hugging Face publishers).

 * Offline-first: check local cache first, only fetch HF if not cached.

 */

/* RDT Voice EasyWhisper worker - GITHUB / REGULAR VERSION

   Offline-first: check local cache first, only fetch HF if not cached. */

const rdtWorkerBootstrapClockStart=(typeof performance!=="undefined" && performance && typeof performance.now==="function")?performance.now():Date.now();
function rdtSanitizeWorkerDiagnosticText(value, limit) {
  if(typeof value!=="string") return null;
  const safe=value
    .replace(/https?:\/\/[^\s"'`]+/gi,"[url]")
    .replace(/\b(Bearer\s+)[A-Za-z0-9._~+/=-]+/gi,"$1[redacted]")
    .replace(/((?:authorization|access_token|refresh_token|token|secret|password|api[_-]?key)\s*[=:]\s*)[^&\s]+/gi,"$1[redacted]");
  const max=Number.isFinite(Number(limit))
    ? Math.max(0,Math.min(360,Math.floor(Number(limit)))) : 120;
  return safe.slice(0,max);
}
function rdtSanitizeWorkerErrorText(value, limit) {
  if (typeof value !== "string") return null;
  const safe = rdtSanitizeWorkerDiagnosticText(value, limit);
  if (safe === null) return null;
  return safe
    .replace(/\b((?:set-cookie|cookie)\s*:\s*)[^\r\n]*/gi, "$1[redacted]")
    .replace(/((?:client[_-]?secret|id[_-]?token|x[_-]?api[_-]?key|cookie)\s*[=:]\s*)[^&\s]+/gi, "$1[redacted]");
}
function rdtDiagnosticByteCount(value) {
  if(value===null || value===undefined || value==="") return null;
  if(typeof value!=="number" && typeof value!=="string") return null;
  if(typeof value==="string" && !value.trim()) return null;
  const number=Number(value);
  return Number.isFinite(number) && number>=0
    ? Math.min(Number.MAX_SAFE_INTEGER,Math.round(number)) : null;
}
function rdtPostWorkerBootstrapDiagnostic(stage,event,details){
  const extra=(details && typeof details==="object")?details:{};
  const now=(typeof performance!=="undefined" && performance && typeof performance.now==="function")?performance.now():Date.now();
  const message=rdtSanitizeWorkerDiagnosticText(extra.message,360);
  try{
    self.postMessage({
      type:"rdt-easywhisper-diagnostic-event",
      diagnostic:{
        stage,
        event,
        workerElapsedMs:Math.max(0,Math.round((now-rdtWorkerBootstrapClockStart)*10)/10),
        asset:rdtSanitizeWorkerDiagnosticText(extra.asset,100),
        code:typeof extra.code==="string"?extra.code:null,
        name:typeof extra.name==="string"?extra.name.slice(0,80):null,
        message,
        durationMs:Number.isFinite(Number(extra.durationMs))?Number(extra.durationMs):null,
        loadedBytes:rdtDiagnosticByteCount(extra.loadedBytes),
        totalBytes:rdtDiagnosticByteCount(extra.totalBytes)
      }
    });
  }catch(error){}
}
let rdtModelProgressDiagnosticState = { key: "", atMs: null };
function rdtShouldEmitModelProgressDiagnostic(state,status,asset,nowMs,complete) {
  const key=String(status||"progress")+"|"+String(asset||"model-file");
  const now=Number.isFinite(Number(nowMs))?Number(nowMs):Date.now();
  const changed=state.key!==key;
  const elapsed=state.atMs!==null && Number.isFinite(Number(state.atMs))
    ? now-Number(state.atMs) : Infinity;
  if(!changed && complete!==true && elapsed<1000) return false;
  state.key=key;
  state.atMs=now;
  return true;
}
function rdtPostModelProgressDiagnostic(progress,nowMs) {
  const details=progress && typeof progress==="object" ? progress : {};
  const status=rdtSanitizeWorkerDiagnosticText(details.status,32) || "progress";
  const asset=typeof details.file==="string" && details.file ? details.file : "model-file";
  const loadedBytes=rdtDiagnosticByteCount(details.loaded);
  const totalBytes=rdtDiagnosticByteCount(details.total);
  const complete=/^(?:done|complete|completed)$/i.test(status) ||
    (totalBytes!==null && totalBytes>0 && loadedBytes!==null && loadedBytes>=totalBytes);
  const now=Number.isFinite(Number(nowMs))?Number(nowMs):Date.now();
  if(!rdtShouldEmitModelProgressDiagnostic(
    rdtModelProgressDiagnosticState,status,asset,now,complete
  )) return false;
  rdtPostWorkerBootstrapDiagnostic("model-download",status,{
    asset,loadedBytes,totalBytes
  });
  return true;
}
rdtPostWorkerBootstrapDiagnostic("worker-entry","start",{asset:"worker.js"});

const RDT_OFFLINE_RUNTIME_ROOT = new URL("./assets/rdt-offline-runtime/", import.meta.url);
const TF_DIST = new URL("modern/", RDT_OFFLINE_RUNTIME_ROOT).href;

// Transformers.js 3.7.1 uses ONNX Runtime Web 1.22.0-dev.20250409-89f8206ba4.

// Keep the WASM loader pointed at the ONNX Runtime binaries, not the Transformers.js package.

const ORT_WASM_DIST = new URL("modern/", RDT_OFFLINE_RUNTIME_ROOT).href;

// Load the runtime after the worker entry starts; avoid a static cross-origin dependency.
let pipeline, env;
const rdtTransformersImportStartedAt=(typeof performance!=="undefined" && performance && typeof performance.now==="function")?performance.now():Date.now();
rdtPostWorkerBootstrapDiagnostic("transformers-import","start",{asset:"transformers-3.7.1"});
try{
  ({ pipeline, env } = await import(TF_DIST + "transformers.min.js"));
  const rdtNow=(typeof performance!=="undefined" && performance && typeof performance.now==="function")?performance.now():Date.now();
  rdtPostWorkerBootstrapDiagnostic("transformers-import","success",{asset:"transformers-3.7.1",durationMs:Math.max(0,rdtNow-rdtTransformersImportStartedAt)});
}catch(error){
  const rdtNow=(typeof performance!=="undefined" && performance && typeof performance.now==="function")?performance.now():Date.now();
  rdtPostWorkerBootstrapDiagnostic("transformers-import","failure",{
    asset:"transformers-3.7.1",
    code:"MODULE_IMPORT_FAILED",
    name:error && error.name || "Error",
    message:error && error.message || String(error),
    durationMs:Math.max(0,rdtNow-rdtTransformersImportStartedAt)
  });
  throw error;
}

env.backends.onnx.wasm.wasmPaths = ORT_WASM_DIST;

// CPU thread plan: use every available core (cap 8) only when real shared memory exists
// (SharedArrayBuffer + cross-origin isolation). Otherwise stay single-threaded, never fake it.
const RDT_WASM_THREAD_PLAN = (() => {
  const cores = Math.floor(Number(self.navigator && self.navigator.hardwareConcurrency)) || 1;
  const hasSAB = typeof SharedArrayBuffer !== "undefined";
  const isolated = self.crossOriginIsolated === true;
  const userAgent = String(self.navigator && self.navigator.userAgent || "");
  const platform = String(self.navigator && self.navigator.platform || "");
  // Older 32-bit Android devices can run out of practical memory during
  // Whisper inference when several WASM workers create concurrent scratch
  // allocations. Keep SIMD and cross-origin isolation, but use one WASM thread.
  const legacyAndroidArm32 = /Android/i.test(userAgent) &&
    /armv7l|armv7|aarch32|arm32/i.test(platform + " " + userAgent);
  const shared = hasSAB && isolated;
  const useSharedThreads = shared && !legacyAndroidArm32;
  return {
    numThreads: useSharedThreads ? Math.max(1, Math.min(8, cores)) : 1,
    cores, sharedMemory: shared,
    reason: legacyAndroidArm32 ? "legacy-android-arm32-single-thread" :
      (shared ? "cross-origin-isolated-shared-memory" : (!hasSAB ? "sharedarraybuffer-unavailable" : "not-cross-origin-isolated"))
  };
})();
try { env.backends.onnx.wasm.numThreads = RDT_WASM_THREAD_PLAN.numThreads; } catch {}

env.allowRemoteModels = true;

env.useBrowserCache = true;

env.useWasmCache = true;

// Debug logging is opt-in; keep normal model startup out of verbose ORT logging.
const RDT_DEBUG = !!self.RDT_DEBUG;
if (RDT_DEBUG) {
  try { env.backends.onnx.logLevel = "verbose"; env.backends.onnx.debug = true; env.backends.onnx.logSeverityLevel = 0; } catch {}
} else {
  try { env.backends.onnx.debug = false; env.backends.onnx.logSeverityLevel = 2; } catch {}
}


// Browser Cache Storage coordination. Multiple tabs can share this origin's
// transformers-cache. Serialize reads/writes for the same exact model URL using
// Web Locks when available, preventing one tab from observing an entry while
// another tab is replacing it. Older browsers fall back to a worker-local queue.
const rdtCacheLocalQueues = new Map();
const rdtCacheCoordinationInfo = {
  strategy: "same-key-web-locks-with-local-queue-fallback",
  webLocksAvailable: !!(typeof navigator !== "undefined" && navigator.locks && typeof navigator.locks.request === "function"),
  actionCount: 0,
  lastAction: null
};
let rdtLastOnnxArtifactCacheCheck = null;
let rdtLastModelArtifactVerification = null;
let rdtDeepHashLargeOnNextLegacyRetry = false;
// Keep the current load request's manifest file metadata available to all pipeline rebuilds.
// Worker jobs are serialized; this lets a WASM fallback/retry reuse the exact pinned file list.
let rdtActiveExpectedModelFiles = [];
// Set only by the disposable EasyWhisper benchmark worker. It survives the
// load/run lifecycle so missing model assets and normal cache-repair paths can
// never download, delete, or replace cached model files during a benchmark.
let rdtBenchmarkCacheOnlyActive = false;

function rdtCacheKeyUrl(key) {
  try { if (key && typeof key.url === "string") return key.url; } catch {}
  try { return new URL(String(key), self.location && self.location.href || "https://rdt.invalid/").href; }
  catch { return String(key).slice(0, 512); }
}
function rdtCacheKeyLabel(key) {
  try {
    const u = new URL(rdtCacheKeyUrl(key));
    const parts = u.pathname.split("/").filter(Boolean);
    return String(parts[parts.length - 1] || "cache-entry").slice(0, 120);
  } catch { return "cache-entry"; }
}
async function rdtWithCacheEntryLock(key, action, callback) {
  const url = rdtCacheKeyUrl(key);
  const label = rdtCacheKeyLabel(key);
  const lockName = "rdt-voice-easywhisper-cache:" + url;
  const started = Date.now();
  const run = async (mode) => {
    const waitMs = Math.max(0, Date.now() - started);
    try { return await callback(); }
    finally {
      rdtCacheCoordinationInfo.actionCount += 1;
      rdtCacheCoordinationInfo.lastAction = { action, mode, file: label, waitMs };
    }
  };
  let locks = null;
  try { locks = typeof navigator !== "undefined" ? navigator.locks : null; } catch {}
  if (locks && typeof locks.request === "function") {
    rdtCacheCoordinationInfo.webLocksAvailable = true;
    return locks.request(lockName, { mode: "exclusive" }, () => run("web-locks"));
  }
  rdtCacheCoordinationInfo.webLocksAvailable = false;
  const previous = rdtCacheLocalQueues.get(url) || Promise.resolve();
  let release;
  const gate = new Promise(resolve => { release = resolve; });
  const tail = previous.catch(() => {}).then(() => gate);
  rdtCacheLocalQueues.set(url, tail);
  await previous.catch(() => {});
  try { return await run("local-worker-queue"); }
  finally {
    release();
    if (rdtCacheLocalQueues.get(url) === tail) rdtCacheLocalQueues.delete(url);
  }
}

// Cache Storage entries saved from streamed relay responses may not retain a
// Content-Length header. Re-attach the stored Blob's size for Transformers.js.
try {
  const RDT_CACHE_NAME = "transformers-cache";
  env.useCustomCache = true;
  env.customCache = {
    async match(key) {
      return rdtWithCacheEntryLock(key, "match", async () => {
        const cache = await caches.open(RDT_CACHE_NAME);
        const r = await cache.match(key);

        // Transformers.js checks customCache.match before network fetch.
        // Never return an unverified pinned Whisper Tiny metadata cache hit.
        if (r && r.ok) {
          const cacheValidation =
            await rdtValidateTinyMetadataCacheHit(key,r,cache);
          if (!cacheValidation.accepted) return undefined;
        }

        if (!r || !r.ok) return r;
        const contentLength = r.headers
          ? r.headers.get("content-length") : null;
        const contentEncoding = String(
          r.headers && r.headers.get("content-encoding") || ""
        ).trim();
        const knownSize = contentLength &&
          /^\d+$/.test(String(contentLength).trim())
            ? Number(contentLength) : NaN;
        const verifiedSize =
          r.headers && r.headers.get("x-rdt-verified-body-length") === "1";
        const reliableSize = Number.isSafeInteger(knownSize) &&
          knownSize > 0 &&
          (verifiedSize || !contentEncoding || /^identity$/i.test(contentEncoding));
        // Verified-size entries stay streaming. Only legacy entries without
        // trustworthy size metadata use the original compatibility fallback.
        if (reliableSize) return r;
        const blob = await r.blob();
        const headers = new Headers(r.headers);
        headers.set("content-length", String(blob.size));
        return new Response(blob, {
          status: r.status,
          statusText: r.statusText,
          headers
        });
      });
    },
    async put(key, response) {
      return rdtWithCacheEntryLock(key, "put", async () => {
        const cache = await caches.open(RDT_CACHE_NAME);
        const networkSize = rdtPeekCompletedNetworkResponseSize(key);
        let cacheResponse = response;
        if (networkSize !== null && response && response.body &&
            !response.bodyUsed && !response.body.locked) {
          const headers = new Headers(response.headers);
          const encoding = String(headers.get("content-encoding") || "").trim();
          // Fetch exposes decoded body bytes. Remove a non-identity encoding
          // declaration before persisting the measured decoded body length.
          if (encoding && !/^identity$/i.test(encoding)) {
            headers.delete("content-encoding");
          }
          headers.set("content-length", String(networkSize));
          headers.set("x-rdt-verified-body-length", "1");
          cacheResponse = new Response(response.body, {
            status: response.status,
            statusText: response.statusText,
            headers
          });
        }
        await cache.put(key, cacheResponse);
        if (networkSize !== null && cacheResponse !== response) {
          rdtTakeCompletedNetworkResponseSize(key);
        }
      });
    }
  };
} catch { env.useCustomCache = false; }

// The optional relay handles only allow-listed pinned model metadata JSON.
// ONNX binaries remain direct; metadata failures fall back to the original
// pinned Hugging Face URL while preserving its cache and integrity identity.
const RDT_HF_PROXY_ORIGIN = "https://rdt-voice-hf-proxy.rolandoristech.workers.dev";
const RDT_HF_METADATA_PROXY_ORIGIN = "https://rdt-voice-hf-metadata-proxy.rolandoristech.workers.dev";
const RDT_NATIVE_FETCH = globalThis.fetch.bind(globalThis);

/* RDT_MODEL_ORIGIN_POLICY_START */
function rdtModelDownloadsBlockedForOrigin(rawOrigin) {
  let parsed;
  try {
    parsed = new URL(String(rawOrigin || ""));
  } catch {
    return true;
  }

  if (parsed.protocol !== "https:") return true;

  let hostname = String(parsed.hostname || "").toLowerCase().replace(/\.$/, "");
  if (hostname.startsWith("[") && hostname.endsWith("]")) {
    hostname = hostname.slice(1, -1);
  }
  if (!hostname) return true;

  // Preserve HTTPS Tailscale MagicDNS hostnames.
  if (hostname.endsWith(".ts.net") || hostname.endsWith(".tailscale.net")) {
    return false;
  }

  if (
    hostname === "localhost" ||
    hostname.endsWith(".localhost") ||
    hostname === "localhost.localdomain"
  ) return true;

  const localSuffixes = [
    ".local", ".lan", ".internal", ".home.arpa", ".test", ".home"
  ];
  if (localSuffixes.some(suffix =>
    hostname === suffix.slice(1) || hostname.endsWith(suffix)
  )) return true;

  function blockedIPv4(value) {
    const match = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(value);
    if (!match) return false;
    const octets = match.slice(1).map(Number);
    if (octets.some(number =>
      !Number.isInteger(number) || number < 0 || number > 255
    )) return true;

    const [a, b] = octets;

    // Keep the HTTPS Tailscale CGNAT range 100.64.0.0/10 available.
    if (a === 100 && b >= 64 && b <= 127) return false;

    return (
      a === 0 ||
      a === 10 ||
      a === 127 ||
      (a === 169 && b === 254) ||
      (a === 172 && b >= 16 && b <= 31) ||
      (a === 192 && b === 168)
    );
  }

  if (hostname.includes(":")) {
    if (
      hostname === "::" ||
      hostname === "::1" ||
      /^(fc|fd)/.test(hostname) ||
      /^fe[89ab]/.test(hostname) ||
      /^fec/i.test(hostname)
    ) return true;

    if (hostname.startsWith("::ffff:")) {
      const tail = hostname.slice("::ffff:".length);
      if (tail.includes(".")) {
        if (blockedIPv4(tail)) return true;
      } else {
        const fields = tail.split(":");
        if (
          fields.length === 2 &&
          /^[0-9a-f]{1,4}$/i.test(fields[0]) &&
          /^[0-9a-f]{1,4}$/i.test(fields[1])
        ) {
          const high = parseInt(fields[0], 16);
          const low = parseInt(fields[1], 16);
          const mapped = [
            high >> 8, high & 255, low >> 8, low & 255
          ].join(".");
          if (blockedIPv4(mapped)) return true;
        }
      }
    }
    return false;
  }

  if (/^\d+(?:\.\d+){3}$/.test(hostname)) {
    return blockedIPv4(hostname);
  }

  // Single-label hostnames are local/intranet names.
  if (!hostname.includes(".")) return true;

  return false;
}

function rdtIsRemoteModelTransportUrl(rawUrl) {
  try {
    const value = rawUrl && typeof rawUrl.url === "string"
      ? rawUrl.url
      : String(rawUrl || "");
    const base = self && self.location && self.location.href
      ? self.location.href
      : "https://rdt-invalid-origin.invalid/";
    const parsed = new URL(value, base);
    const hostname = String(parsed.hostname || "")
      .toLowerCase()
      .replace(/\.$/, "");

    return (
      hostname === "huggingface.co" ||
      hostname.endsWith(".huggingface.co") ||
      hostname === "hf.co" ||
      hostname.endsWith(".hf.co") ||
      hostname === "rdt-voice-hf-proxy.rolandoristech.workers.dev" ||
      hostname === "rdt-voice-hf-metadata-proxy.rolandoristech.workers.dev"
    );
  } catch {
    return false;
  }
}

function rdtAssertModelTransportOriginAllowed(rawUrl) {
  if (!rdtIsRemoteModelTransportUrl(rawUrl)) return;

  const origin = self && self.location && self.location.origin;
  if (!rdtModelDownloadsBlockedForOrigin(origin)) return;

  const error = new Error(
    "Remote Hugging Face model downloads are disabled from insecure or local origins."
  );
  error.code = "RDT_UNTRUSTED_ORIGIN_MODEL_DOWNLOAD_BLOCKED";
  throw error;
}
/* RDT_MODEL_ORIGIN_POLICY_END */

// Completed live-response sizes are retained only until their matching Cache.put.
// The map is bounded; the durable value is the content-length header on that entry.
const rdtCompletedNetworkResponseSizes = new Map();

function rdtCacheMetadataKey(key) {
  try {
    if (typeof Request !== "undefined" && key instanceof Request) return key.url;
    return String(key || "");
  } catch {
    return "";
  }
}

function rdtRememberCompletedNetworkResponseSize(key, byteCount) {
  const cacheKey = rdtCacheMetadataKey(key);
  const size = Number(byteCount);
  if (!cacheKey || cacheKey.length > 4096 ||
      !Number.isSafeInteger(size) || size <= 0) return;
  if (rdtCompletedNetworkResponseSizes.has(cacheKey)) {
    rdtCompletedNetworkResponseSizes.delete(cacheKey);
  }
  rdtCompletedNetworkResponseSizes.set(cacheKey, size);
  while (rdtCompletedNetworkResponseSizes.size > 64) {
    const oldest = rdtCompletedNetworkResponseSizes.keys().next().value;
    rdtCompletedNetworkResponseSizes.delete(oldest);
  }
}

function rdtPeekCompletedNetworkResponseSize(key) {
  const cacheKey = rdtCacheMetadataKey(key);
  if (!cacheKey || !rdtCompletedNetworkResponseSizes.has(cacheKey)) return null;
  const size = rdtCompletedNetworkResponseSizes.get(cacheKey);
  return Number.isSafeInteger(size) && size > 0 ? size : null;
}

function rdtTakeCompletedNetworkResponseSize(key) {
  const cacheKey = rdtCacheMetadataKey(key);
  if (!cacheKey) return null;
  const size = rdtPeekCompletedNetworkResponseSize(key);
  rdtCompletedNetworkResponseSizes.delete(cacheKey);
  return size;
}

const rdtFetchTransportByResponse = new WeakMap();
const rdtNativeFetchPreResponseFailures = new WeakSet();
const RDT_FETCH_HEADERS_TIMEOUT_MS = 20000;
const RDT_MODEL_STREAM_IDLE_TIMEOUT_MS = 35000;

function rdtCreateModelStreamInterruptedError(message, cause) {
  const error = new Error(String(message || "Model response stream was interrupted."));
  error.name = "RDTModelStreamInterruptedError";
  error.code = "RDT_MODEL_STREAM_INTERRUPTED";
  if (cause) {
    try { error.cause = cause; } catch {}
  }
  return error;
}

function rdtReleaseFetchTransport(response, abort = false) {
  if (!response) return;
  const transport = rdtFetchTransportByResponse.get(response);
  if (!transport) return;
  rdtFetchTransportByResponse.delete(response);
  if (abort) {
    try { transport.controller.abort(); } catch {}
    try {
      if (response.body) {
        const pending = response.body.cancel();
        if (pending && typeof pending.catch === "function") pending.catch(() => {});
      }
    } catch {}
  }
  try { transport.cleanup(); } catch {}
}
/* RDT_FETCH_RETRY_START */
// Bounded GET recovery: retry rejected requests, transient HTTP responses,
// and requests that never receive response headers. User cancellation and a
// superseding model load are never retried.
let rdtLoadGeneration = 0;

function rdtTransientFetchRetryDelay(response) {
  const baseDelay=1000;
  let serverDelay=null;
  try{
    const value=String(response && response.headers &&
      response.headers.get("retry-after") || "").trim();
    if(/^\d+(?:\.\d+)?$/.test(value)) serverDelay=Number(value)*1000;
    else if(value){
      const retryAt=Date.parse(value);
      if(Number.isFinite(retryAt)) serverDelay=Math.max(0,retryAt-Date.now());
    }
  }catch(e){}
  return serverDelay===null ? baseDelay : Math.min(30000,Math.max(baseDelay,serverDelay));
}

const RDT_FETCH_ERROR_NAMES = ["Error","TypeError","RangeError","AbortError","TimeoutError","NetworkError","SecurityError","NotAllowedError","NotSupportedError","QuotaExceededError"];
function rdtSafeFetchErrorName(name) {
  return typeof name === "string" && RDT_FETCH_ERROR_NAMES.includes(name) ? name : "Other";
}
function rdtRecordFetchAttempt(tracking, operationAtStart, entry) {
  try {
    if (!tracking || !Array.isArray(tracking.fetchAttempts)) return;
    tracking.fetchAttempts.push(entry);
    if (tracking.fetchAttempts.length > 2) tracking.fetchAttempts.splice(0, tracking.fetchAttempts.length - 2);
    if (operationAtStart && operationAtStart === rdtActiveOperation && operationAtStart.type === "load") {
      rdtRecordOperationFileEvidence({ file: tracking.file, fetchAttempts: tracking.fetchAttempts });
    }
  } catch {}
}

async function rdtNativeFetchWithRetry(request, retryDelayMs, networkMetadata) {
  if (request.method !== "GET") return RDT_NATIVE_FETCH(request);

  const generation = rdtLoadGeneration;
  const operationAtStart = rdtActiveOperation;
  const sourceSignal = request.signal || null;
  let tracking = null;
  if (networkMetadata &&
      typeof networkMetadata.cacheKey === "string" &&
      typeof networkMetadata.file === "string" &&
      /^(?:onnx\/[A-Za-z0-9_.\/-]+|(?:config|tokenizer|tokenizer_config|preprocessor_config)\.json)$/i.test(networkMetadata.file)) {
    try {
      const cacheUrl = new URL(networkMetadata.cacheKey);
      if (cacheUrl.origin === "https://huggingface.co") {
        tracking = {
          cacheKey: cacheUrl.href,
          file: networkMetadata.file,
          fetchAttempts: []
        };
      }
    } catch {}
  }

  for (let attempt = 0; attempt < 2; attempt++) {
    if (generation !== rdtLoadGeneration || (sourceSignal && sourceSignal.aborted)) {
      const cancelled = new Error("Model download was cancelled or superseded.");
      cancelled.name = "AbortError";
      throw cancelled;
    }

    const controller = new AbortController();
    let sourceAborted = false;
    let headerTimedOut = false;
    let headerTimer = null;
    let attemptDelayMs = null;

    const onSourceAbort = () => {
      sourceAborted = true;
      try { controller.abort(); } catch {}
    };

    if (sourceSignal) {
      if (sourceSignal.aborted) onSourceAbort();
      else sourceSignal.addEventListener("abort", onSourceAbort, { once: true });
    }

    const cleanup = () => {
      if (headerTimer !== null) {
        clearTimeout(headerTimer);
        headerTimer = null;
      }
      try {
        if (sourceSignal) sourceSignal.removeEventListener("abort", onSourceAbort);
      } catch {}
    };

    headerTimer = setTimeout(() => {
      headerTimedOut = true;
      try { controller.abort(); } catch {}
    }, RDT_FETCH_HEADERS_TIMEOUT_MS);

    const requestAttemptStartedAt = Date.now();
    let nativeInvoked = false;
    let responseReceived = false;
    let responseStatus = null;
    let responseRetryAfterPresent = false;
    try {
      const attemptInit = { signal: controller.signal };
      if (tracking && new URL(request.url).origin === "https://huggingface.co") {
        attemptInit.mode = "cors";
        attemptInit.credentials = "omit";
        attemptInit.redirect = "follow";
      }
      const attemptRequest = new Request(request, attemptInit);
      nativeInvoked = true;
      const response = await RDT_NATIVE_FETCH(attemptRequest);
      responseReceived = true;
      responseStatus = response.status;
      try {
        responseRetryAfterPresent = !!(
          response.headers && response.headers.get("retry-after")
        );
      } catch {}

      if (headerTimer !== null) {
        clearTimeout(headerTimer);
        headerTimer = null;
      }

      if (headerTimedOut) {
        try { if (response.body) void response.body.cancel(); } catch {}
        cleanup();
        if (attempt === 0) {
          rdtRecordFetchAttempt(tracking, operationAtStart, {
            attempt: 1, httpStatus: responseStatus, failureStage: "late-response",
            rejectedBeforeResponse: false, timedOut: true, aborted: false, retryScheduled: true,
            retryAfterPresent: responseRetryAfterPresent,
            retryDelayMs: retryDelayMs === undefined ? 1500 : Math.max(0, Number(retryDelayMs) || 0),
            elapsedMs: Math.max(0, Date.now() - requestAttemptStartedAt), errorName: ""
          });
        }
        if (attempt === 1) {
          throw rdtCreateModelStreamInterruptedError(
            "The model request timed out before response headers arrived."
          );
        }
      } else if (
        generation !== rdtLoadGeneration ||
        sourceAborted ||
        (sourceSignal && sourceSignal.aborted)
      ) {
        try { if (response.body) void response.body.cancel(); } catch {}
        cleanup();
        const cancelled = new Error("Model download was cancelled or superseded.");
        cancelled.name = "AbortError";
        throw cancelled;
      } else {
        const transient = [408,425,429,500,502,503,504,520,521,522,523,524].includes(response.status);

        if (transient && attempt === 0) {
          attemptDelayMs=rdtTransientFetchRetryDelay(response);
          if (tracking) tracking.fetchAttempts.push({
            attempt:attempt+1, httpStatus:response.status,
            retryScheduled:true,
            retryAfterPresent:!!(response.headers && response.headers.get('retry-after')),
            retryDelayMs:Number(attemptDelayMs)||0,
            elapsedMs:Math.max(0,Date.now()-requestAttemptStartedAt)
          });
          try { if (response.body) void response.body.cancel(); } catch {}
          cleanup();
        } else {
          if (tracking) tracking.fetchAttempts.push({
            attempt:attempt+1, httpStatus:response.status,
            retryScheduled:false,
            retryAfterPresent:!!(response.headers && response.headers.get('retry-after')),
            retryDelayMs:0,
            elapsedMs:Math.max(0,Date.now()-requestAttemptStartedAt)
          });
          rdtFetchTransportByResponse.set(response, {
            controller,
            cleanup,
            networkMetadata: tracking,
            isSourceAborted: () => sourceAborted ||
              !!(sourceSignal && sourceSignal.aborted)
          });
          return response;
        }
      }
    } catch (error) {
      const timedOut = headerTimedOut;
      cleanup();

      if (generation !== rdtLoadGeneration) {
        const cancelled = new Error("Model download was cancelled or superseded.");
        cancelled.name = "AbortError";
        throw cancelled;
      }

      {
        const aborted = !!(sourceAborted || (sourceSignal && sourceSignal.aborted) ||
          (error && error.name === "AbortError" && !timedOut));
        const willRetry = attempt === 0 && !aborted;
        const delay = attemptDelayMs === null
          ? (retryDelayMs === undefined ? 1500 : Math.max(0, Number(retryDelayMs) || 0)) : attemptDelayMs;
        rdtRecordFetchAttempt(tracking, operationAtStart, {
          attempt: attempt + 1,
          httpStatus: responseReceived && typeof responseStatus === "number" ? responseStatus : null,
          failureStage: !nativeInvoked ? "request-construction" : !responseReceived ? "native-fetch"
            : timedOut ? "late-response" : "response-processing",
          rejectedBeforeResponse: nativeInvoked && !responseReceived,
          timedOut: !!timedOut, aborted, retryScheduled: willRetry,
          retryAfterPresent: responseReceived && responseRetryAfterPresent,
          retryDelayMs: willRetry ? (Number(delay) || 0) : 0,
          elapsedMs: Math.max(0, Date.now() - requestAttemptStartedAt),
          errorName: rdtSafeFetchErrorName(error && error.name)
        });
      }

      if (
        sourceAborted ||
        (sourceSignal && sourceSignal.aborted) ||
        (error && error.name === "AbortError" && !timedOut)
      ) {
        throw error;
      }

      // RDT_NATIVE_FETCH_PRE_RESPONSE_FAILURE_MARKER_START
      if (
        attempt === 1 &&
        nativeInvoked &&
        !responseReceived &&
        !timedOut &&
        !sourceAborted &&
        !(sourceSignal && sourceSignal.aborted) &&
        error &&
        typeof error === "object" &&
        error.name === "TypeError"
      ) {
        try { rdtNativeFetchPreResponseFailures.add(error); } catch {}
      }
      // RDT_NATIVE_FETCH_PRE_RESPONSE_FAILURE_MARKER_END

      if (attempt === 1) {
        if (timedOut) {
          throw rdtCreateModelStreamInterruptedError(
            "The model request timed out twice before response headers arrived.",
            error
          );
        }
        throw error;
      }
    }

    if (attempt === 1) break;
    const defaultDelay=retryDelayMs===undefined ? 1500 : Math.max(0,Number(retryDelayMs)||0);
    await new Promise(resolve => setTimeout(
      resolve, attemptDelayMs===null ? defaultDelay : attemptDelayMs
    ));
  }

  throw rdtCreateModelStreamInterruptedError(
    "The model request could not receive response headers."
  );
}
/* RDT_FETCH_RETRY_END */

// RDT_DYNAMIC_HF_PARSER_START
// Explicit publisher trust. Add other publishers only after owner approval.
const RDT_TRUSTED_HF_PUBLISHERS = new Set([
  "onnx-community"
]);

// Repository names and artifact paths are dynamic.
// Only a full immutable 40-character commit SHA is accepted.
const RDT_ALLOWED_HF_PATH =
  /^\/([A-Za-z0-9][A-Za-z0-9._-]*)\/([A-Za-z0-9][A-Za-z0-9._-]*)\/resolve\/([0-9a-f]{40})\/([A-Za-z0-9_.\/-]+)$/i;

function rdtHfPinnedModelAssetForUrl(requestUrl) {
  const raw = String(requestUrl || "");

  // Inspect the raw path before URL() normalizes dot segments.
  const rawPathMatch = raw.match(
    /^https:\/\/huggingface\.co(\/[^?#]*)/i
  );
  if (
    !rawPathMatch ||
    rawPathMatch[1].split("/").some(
      part => part === "." || part === ".."
    )
  ) {
    return null;
  }

  if (
    raw.includes("#") ||
    raw.includes("\\") ||
    /%2e|%2f|%5c/i.test(raw)
  ) {
    return null;
  }

  let u;
  try {
    u = new URL(raw);
  } catch {
    return null;
  }

  if (
    u.origin !== "https://huggingface.co" ||
    u.username ||
    u.password ||
    u.hash ||
    u.pathname.includes("%")
  ) {
    return null;
  }

  const match = u.pathname.match(RDT_ALLOWED_HF_PATH);
  if (!match) return null;

  const owner = match[1].toLowerCase();
  const repo = match[2];
  const revision = match[3].toLowerCase();
  const file = match[4];

  if (!RDT_TRUSTED_HF_PUBLISHERS.has(owner)) return null;

  const components = file.split("/");
  if (
    components.some(part =>
      !part ||
      part === "." ||
      part === ".." ||
      part.includes("\\") ||
      part.includes("%")
    )
  ) {
    return null;
  }

  const query = Array.from(u.searchParams.entries());
  const queryAllowed =
    query.length === 0 ||
    (
      query.length === 1 &&
      query[0][0] === "download" &&
      query[0][1] === "true"
    );

  if (!queryAllowed) return null;

  return {
    cacheKey: u.href,
    file,
    pathname: u.pathname,
    search: u.search,
    owner,
    repo,
    repoId: owner + "/" + repo,
    revision
  };
}
// RDT_DYNAMIC_HF_PARSER_END

// Route pinned JSON metadata through the allow-listed relay; keep ONNX binaries direct.
const RDT_HF_PROXY_ENABLED = true;

function rdtHfProxyUrl(requestUrl) {
  if (!RDT_HF_PROXY_ENABLED) return null;

  let url;
  try {
    url = new URL(String(requestUrl));
  } catch {
    return null;
  }

  // Dedicated metadata endpoint: trusted publisher, one repo segment,
  // immutable 40-character commit, and exactly blobs=true.
  if (
    url.origin === "https://huggingface.co" &&
    !url.username &&
    !url.password &&
    !url.hash &&
    !url.pathname.includes("%") &&
    url.search === "?blobs=true"
  ) {
    const metadataMatch = url.pathname.match(
      /^\/api\/models\/(onnx-community)\/([A-Za-z0-9][A-Za-z0-9._-]{0,95})\/revision\/([0-9a-f]{40})$/
    );

    if (
      metadataMatch &&
      metadataMatch[2] !== "." &&
      metadataMatch[2] !== ".."
    ) {
      return RDT_HF_METADATA_PROXY_ORIGIN + url.pathname + url.search;
    }
  }

  // Preserve the existing JSON-file relay. Do not proxy ONNX binaries.
  const asset = rdtHfPinnedModelAssetForUrl(requestUrl);
  if (!asset || !/\.json$/i.test(asset.file)) return null;
  return RDT_HF_PROXY_ORIGIN + "/hf" + asset.pathname + asset.search;
}

function rdtHfNetworkTrackingForUrl(requestUrl) {
  const asset = rdtHfPinnedModelAssetForUrl(requestUrl);
  if (!asset || !/^(?:onnx\/[A-Za-z0-9_.\/-]+|(?:config|tokenizer|tokenizer_config|preprocessor_config)\.json)$/i.test(asset.file)) return null;
  return { cacheKey: asset.cacheKey, file: asset.file };
}


// RDT_XHR_PINNED_ONNX_FALLBACK_START

// Large-model fallback: bounded sequential ranges, OPFS staging and
// incremental SHA-256. No complete model ArrayBuffer and no fixed model cap.
const RDT_XHR_RANGE_CHUNK_BYTES = 8 * 1024 * 1024;
const RDT_XHR_METADATA_MAX_BYTES = 4 * 1024 * 1024;
const RDT_XHR_METADATA_TIMEOUT_MS = 20000;
const RDT_XHR_RANGE_TIMEOUT_MS = 120000;
const RDT_XHR_TOTAL_TIMEOUT_MS = 45 * 60 * 1000;
const RDT_XHR_RANGE_IDLE_TIMEOUT_MS = 90000;
const RDT_XHR_STORAGE_MARGIN_BYTES = 64 * 1024 * 1024;

const rdtPinnedOnnxMetadataCache = new Map();

// RDT_INCREMENTAL_SHA256_START
// Incremental SHA-256. Memory use is bounded by each downloaded range.
const RDT_SHA256_K = new Uint32Array([
  0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,
  0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,
  0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,
  0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,
  0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,
  0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,
  0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,
  0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,
  0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,
  0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,
  0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,
  0xd192e819,0xd6990624,0xf40e3585,0x106aa070,
  0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,
  0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,
  0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,
  0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2
]);

class RdtIncrementalSha256 {
  constructor() {
    this.h = new Uint32Array([
      0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,
      0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19
    ]);
    this.buffer = new Uint8Array(64);
    this.bufferLength = 0;
    this.totalBytes = 0;
    this.finished = false;
  }

  _compress(block, offset = 0) {
    const w = new Uint32Array(64);
    const rotr = (x, n) => (x >>> n) | (x << (32 - n));

    for (let i = 0; i < 16; i++) {
      const p = offset + i * 4;
      w[i] = (
        (block[p] << 24) |
        (block[p + 1] << 16) |
        (block[p + 2] << 8) |
        block[p + 3]
      ) >>> 0;
    }

    for (let i = 16; i < 64; i++) {
      const x = w[i - 15];
      const y = w[i - 2];
      const s0 = rotr(x, 7) ^ rotr(x, 18) ^ (x >>> 3);
      const s1 = rotr(y, 17) ^ rotr(y, 19) ^ (y >>> 10);
      w[i] = (w[i - 16] + s0 + w[i - 7] + s1) >>> 0;
    }

    let a=this.h[0], b=this.h[1], c=this.h[2], d=this.h[3];
    let e=this.h[4], f=this.h[5], g=this.h[6], h=this.h[7];

    for (let i = 0; i < 64; i++) {
      const s1 = rotr(e,6) ^ rotr(e,11) ^ rotr(e,25);
      const ch = (e & f) ^ (~e & g);
      const t1 = (h+s1+ch+RDT_SHA256_K[i]+w[i]) >>> 0;
      const s0 = rotr(a,2) ^ rotr(a,13) ^ rotr(a,22);
      const maj = (a & b) ^ (a & c) ^ (b & c);
      const t2 = (s0+maj) >>> 0;

      h=g; g=f; f=e; e=(d+t1)>>>0;
      d=c; c=b; b=a; a=(t1+t2)>>>0;
    }

    this.h[0]=(this.h[0]+a)>>>0;
    this.h[1]=(this.h[1]+b)>>>0;
    this.h[2]=(this.h[2]+c)>>>0;
    this.h[3]=(this.h[3]+d)>>>0;
    this.h[4]=(this.h[4]+e)>>>0;
    this.h[5]=(this.h[5]+f)>>>0;
    this.h[6]=(this.h[6]+g)>>>0;
    this.h[7]=(this.h[7]+h)>>>0;
  }

  update(value) {
    if (this.finished) throw new Error("SHA-256 is already finalized.");

    const data = value instanceof Uint8Array
      ? value
      : new Uint8Array(value);

    if (!Number.isSafeInteger(this.totalBytes + data.byteLength)) {
      throw new RangeError("SHA-256 input length exceeded safe integer range.");
    }
    this.totalBytes += data.byteLength;

    let offset = 0;

    if (this.bufferLength > 0) {
      const take = Math.min(64 - this.bufferLength, data.length);
      this.buffer.set(data.subarray(0, take), this.bufferLength);
      this.bufferLength += take;
      offset += take;

      if (this.bufferLength === 64) {
        this._compress(this.buffer);
        this.bufferLength = 0;
      }
    }

    while (offset + 64 <= data.length) {
      this._compress(data, offset);
      offset += 64;
    }

    if (offset < data.length) {
      const tail = data.subarray(offset);
      this.buffer.set(tail, 0);
      this.bufferLength = tail.length;
    }

    return this;
  }

  digestHex() {
    if (this.finished) throw new Error("SHA-256 digest already finalized.");
    this.finished = true;

    let bitLength = BigInt(this.totalBytes) * 8n;
    this.buffer[this.bufferLength++] = 0x80;

    if (this.bufferLength > 56) {
      this.buffer.fill(0, this.bufferLength);
      this._compress(this.buffer);
      this.bufferLength = 0;
    }

    this.buffer.fill(0, this.bufferLength, 56);
    for (let i = 63; i >= 56; i--) {
      this.buffer[i] = Number(bitLength & 0xffn);
      bitLength >>= 8n;
    }

    this._compress(this.buffer);
    return Array.from(this.h)
      .map(word => word.toString(16).padStart(8, "0"))
      .join("");
  }
}
// RDT_INCREMENTAL_SHA256_END


function rdtPinnedOnnxRangeRelayUrl(requestUrl) {
  const asset = rdtHfPinnedModelAssetForUrl(requestUrl);

  if (
    !asset ||
    asset.owner !== "onnx-community" ||
    !/^[0-9a-f]{40}$/.test(asset.revision) ||
    !asset.file.startsWith("onnx/") ||
    !/\.(?:onnx|onnx_data)$/i.test(asset.file)
  ) return null;

  try {
    const url = new URL(
      "/binary" + asset.pathname + asset.search,
      RDT_HF_METADATA_PROXY_ORIGIN
    );

    if (
      url.origin !== RDT_HF_METADATA_PROXY_ORIGIN ||
      url.username ||
      url.password ||
      url.hash
    ) return null;

    return url.href;
  } catch {
    return null;
  }
}

function rdtPinnedOnnxRelayResponseUrlAllowed(value, expectedRelayUrl) {
  try {
    const actual = new URL(String(value || ""));
    const expected = new URL(String(expectedRelayUrl || ""));

    return (
      expected.origin === RDT_HF_METADATA_PROXY_ORIGIN &&
      actual.origin === expected.origin &&
      actual.pathname === expected.pathname &&
      actual.search === expected.search &&
      actual.protocol === "https:" &&
      !actual.username &&
      !actual.password &&
      !actual.hash
    );
  } catch {
    return false;
  }
}

function rdtPinnedOnnxFinalUrlAllowed(value) {
  try {
    const u = new URL(String(value || ""));
    const host = u.hostname.toLowerCase();

    // Narrow Hugging Face domains; ".cdn.hf.co" has an explicit boundary.
    const approved =
      host === "huggingface.co" ||
      host.endsWith(".cdn.hf.co") ||
      host === "cdn-lfs.huggingface.co" ||
      host === "cas-bridge.xethub.hf.co";

    return (
      u.protocol === "https:" &&
      (!u.port || u.port === "443") &&
      !u.username &&
      !u.password &&
      approved
    );
  } catch {
    return false;
  }
}

function rdtParsePinnedOnnxIntegrityMetadata(info, asset) {
  if (
    !info ||
    !asset ||
    String(info.id || "").toLowerCase() !== asset.repoId.toLowerCase() ||
    String(info.sha || "").toLowerCase() !== asset.revision ||
    !Array.isArray(info.siblings)
  ) {
    throw new TypeError(
      "Hub metadata did not confirm the exact repository and immutable revision."
    );
  }

  const sibling = info.siblings.find(
    entry => entry && entry.rfilename === asset.file
  );

  if (!sibling || !sibling.lfs || typeof sibling.lfs !== "object") {
    throw new TypeError(
      "Requested model file has no full-file LFS SHA-256 metadata."
    );
  }

  const rawDigest = String(
    sibling.lfs.oid || sibling.lfs.sha256 || ""
  ).trim().toLowerCase();

  const digest = rawDigest.replace(/^sha256:/, "");
  const fileSize = Number(sibling.size);
  const lfsSize = Number(sibling.lfs.size);

  if (
    !/^[0-9a-f]{64}$/.test(digest) ||
    !Number.isSafeInteger(fileSize) ||
    fileSize <= 0 ||
    !Number.isSafeInteger(lfsSize) ||
    lfsSize <= 0 ||
    fileSize !== lfsSize
  ) {
    throw new TypeError(
      "Hub metadata has missing or inconsistent full-file SHA-256/size."
    );
  }

  return Object.freeze({
    bytes: fileSize,
    sha256: digest
  });
}

async function rdtResolvePinnedOnnxIntegrityMetadata(
  asset,
  sourceSignal,
  requestGeneration
) {
  if (
    !asset ||
    !RDT_TRUSTED_HF_PUBLISHERS.has(asset.owner) ||
    !/^[0-9a-f]{40}$/.test(asset.revision)
  ) {
    throw new TypeError("Publisher or immutable revision policy rejected the model.");
  }

  const key =
    asset.repoId.toLowerCase() + "@" + asset.revision + "/" + asset.file;

  const cached = rdtPinnedOnnxMetadataCache.get(key);
  if (cached) return cached;

  if (
    requestGeneration !== rdtLoadGeneration ||
    (sourceSignal && sourceSignal.aborted)
  ) {
    const error = new Error("Model metadata request was cancelled or superseded.");
    error.name = "AbortError";
    throw error;
  }

  const metadataUrl =
    "https://huggingface.co/api/models/" +
    asset.owner + "/" + asset.repo +
    "/revision/" + asset.revision + "?blobs=true";

  // The metadata service has a separate origin. Binary ranges stay direct
  // to the approved Hugging Face model-file URL.
  const metadataRelayValue = rdtHfProxyUrl(metadataUrl);
  if (!metadataRelayValue) {
    throw new TypeError(
      "Hub metadata URL was rejected by the approved metadata relay."
    );
  }

  let metadataRelayUrl;
  try {
    metadataRelayUrl = new URL(
      String(metadataRelayValue),
      self.location.href
    );
  } catch {
    throw new TypeError("Hub metadata relay returned an invalid URL.");
  }

  if (
    metadataRelayUrl.origin !== RDT_HF_METADATA_PROXY_ORIGIN ||
    metadataRelayUrl.username ||
    metadataRelayUrl.password ||
    metadataRelayUrl.hash
  ) {
    throw new TypeError(
      "Hub metadata relay did not resolve to the configured metadata origin."
    );
  }

  const parsed = await new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    let settled = false;
    let timer = null;

    const finish = (error, value) => {
      if (settled) return;
      settled = true;
      if (timer !== null) clearTimeout(timer);
      try {
        if (sourceSignal) {
          sourceSignal.removeEventListener("abort", onSourceAbort);
        }
      } catch {}
      if (error) reject(error);
      else resolve(value);
    };

    const onSourceAbort = () => {
      const error = new Error("Model metadata request was cancelled.");
      error.name = "AbortError";
      try { xhr.abort(); } catch {}
      finish(error);
    };

    if (sourceSignal) {
      if (sourceSignal.aborted) {
        const error = new Error("Model metadata request was cancelled.");
        error.name = "AbortError";
        finish(error);
        return;
      }
      sourceSignal.addEventListener("abort", onSourceAbort, { once: true });
    }

    timer = setTimeout(() => {
      const error = new Error("Hub metadata request timed out.");
      error.name = "TimeoutError";
      try { xhr.abort(); } catch {}
      finish(error);
    }, RDT_XHR_METADATA_TIMEOUT_MS);

    xhr.onerror = () => finish(new TypeError("Hub metadata XHR failed."));
    xhr.ontimeout = () => {
      const error = new Error("Hub metadata request timed out.");
      error.name = "TimeoutError";
      finish(error);
    };
    xhr.onabort = () => {
      const error = new Error("Hub metadata request was aborted.");
      error.name = "AbortError";
      finish(error);
    };

    xhr.onload = () => {
      if (settled) return;

      try {
        if (
          Number(xhr.status) !== 200 ||
          !xhr.responseURL ||
          new URL(xhr.responseURL || metadataRelayUrl.href).origin !==
            metadataRelayUrl.origin
        ) {
          throw new TypeError(
            "Hub metadata was not HTTP 200 from the approved metadata relay."
          );
        }

        const contentType = String(
          xhr.getResponseHeader("content-type") || ""
        );
        if (!/^application\/json(?:\s*;|$)/i.test(contentType)) {
          throw new TypeError("Hub metadata response was not JSON.");
        }

        const text = String(xhr.responseText || "");
        const byteLength = new TextEncoder().encode(text).byteLength;

        if (
          byteLength <= 0 ||
          byteLength > RDT_XHR_METADATA_MAX_BYTES
        ) {
          throw new TypeError("Hub metadata response was empty or oversized.");
        }

        finish(null, JSON.parse(text));
      } catch (error) {
        finish(error);
      }
    };

    try {
      xhr.open("GET", metadataRelayUrl.href, true);
      xhr.withCredentials = false;
      xhr.responseType = "text";
      xhr.timeout = RDT_XHR_METADATA_TIMEOUT_MS;
      xhr.setRequestHeader("Accept", "application/json");
      xhr.send(null);
    } catch (error) {
      finish(error);
    }
  });

  if (
    requestGeneration !== rdtLoadGeneration ||
    (sourceSignal && sourceSignal.aborted)
  ) {
    const error = new Error("Model metadata request was superseded.");
    error.name = "AbortError";
    throw error;
  }

  const integrity = rdtParsePinnedOnnxIntegrityMetadata(parsed, asset);
  rdtPinnedOnnxMetadataCache.set(key, integrity);

  while (rdtPinnedOnnxMetadataCache.size > 128) {
    rdtPinnedOnnxMetadataCache.delete(
      rdtPinnedOnnxMetadataCache.keys().next().value
    );
  }

  return integrity;
}

// RDT_CACHE_STORAGE_RANGE_STAGING_START
// Keep OPFS as the preferred staging backend. Older secure workers that lack
// navigator.storage.getDirectory() use Cache Storage for bounded temporary
// chunks. This does not assemble or retain a whole-model ArrayBuffer.
const RDT_RANGE_STAGING_CACHE_NAME = "rdt-model-download-staging-v1";
const RDT_RANGE_STAGING_BASE_PATH = "/__rdt-model-download-staging-v1/";

async function rdtCreateCacheStorageStagingRoot() {
  if (!globalThis.caches || typeof caches.open !== "function") {
    throw new TypeError("Cache Storage staging is unavailable in this worker.");
  }

  const cache = await caches.open(RDT_RANGE_STAGING_CACHE_NAME);

  function safeSegment(value) {
    const text = String(value || "");
    if (!/^[A-Za-z0-9_.-]{1,160}$/.test(text)) {
      throw new TypeError("Invalid temporary model staging name.");
    }
    return encodeURIComponent(text);
  }

  async function deletePrefix(prefix) {
    const keys = await cache.keys();
    for (const key of keys) {
      if (key && typeof key.url === "string" && key.url.startsWith(prefix)) {
        await cache.delete(key);
      }
    }
  }

  return {
    async getDirectoryHandle(directoryName) {
      const directoryKey = safeSegment(directoryName);
      const directoryPrefix = new URL(
        RDT_RANGE_STAGING_BASE_PATH + directoryKey + "/",
        self.location.origin
      ).href;
      const handles = new Map();

      return {
        async getFileHandle(fileName) {
          const fileKey = safeSegment(fileName);
          const filePrefix = directoryPrefix + fileKey + "/";
          let fileSize = 0;
          let writerClosed = false;
          let streamStarted = false;

          function partUrl(index) {
            return filePrefix + "chunk-" + String(index).padStart(8, "0");
          }

          async function cleanup() {
            await deletePrefix(filePrefix);
          }

          const handle = {
            async createWritable() {
              await cleanup();
              fileSize = 0;
              writerClosed = false;
              streamStarted = false;
              let writeOffset = 0;

              return {
                async write(command) {
                  if (writerClosed) {
                    throw new TypeError("Temporary model staging writer is closed.");
                  }

                  let position = writeOffset;
                  let data = command;

                  if (
                    command &&
                    typeof command === "object" &&
                    typeof command.type === "string"
                  ) {
                    if (command.type === "seek") {
                      const next = Number(command.position);
                      if (!Number.isSafeInteger(next) || next !== writeOffset) {
                        throw new TypeError(
                          "Non-sequential model staging seek rejected."
                        );
                      }
                      return;
                    }

                    if (command.type === "truncate") {
                      const next = Number(command.size);
                      if (next !== 0) {
                        throw new TypeError(
                          "Non-zero model staging truncate rejected."
                        );
                      }
                      await cleanup();
                      fileSize = 0;
                      writeOffset = 0;
                      return;
                    }

                    if (command.type !== "write") {
                      throw new TypeError(
                        "Unsupported model staging write command."
                      );
                    }

                    if (command.position !== undefined) {
                      position = Number(command.position);
                    }
                    data = command.data;
                  }

                  if (
                    !Number.isSafeInteger(position) ||
                    position !== writeOffset ||
                    position % RDT_XHR_RANGE_CHUNK_BYTES !== 0
                  ) {
                    throw new TypeError(
                      "Model staging writes must be sequential bounded chunks."
                    );
                  }

                  let bytes;
                  if (data instanceof Uint8Array) {
                    bytes = new Uint8Array(data);
                  } else if (data instanceof ArrayBuffer) {
                    bytes = new Uint8Array(data.slice(0));
                  } else if (ArrayBuffer.isView(data)) {
                    bytes = new Uint8Array(
                      data.buffer.slice(
                        data.byteOffset,
                        data.byteOffset + data.byteLength
                      )
                    );
                  } else if (
                    typeof Blob !== "undefined" &&
                    data instanceof Blob
                  ) {
                    bytes = new Uint8Array(await data.arrayBuffer());
                  } else {
                    throw new TypeError("Unsupported model staging chunk type.");
                  }

                  if (
                    bytes.byteLength === 0 ||
                    bytes.byteLength > RDT_XHR_RANGE_CHUNK_BYTES
                  ) {
                    throw new TypeError(
                      "Invalid model staging chunk length."
                    );
                  }

                  const index = position / RDT_XHR_RANGE_CHUNK_BYTES;
                  const url = partUrl(index);

                  await cache.put(
                    url,
                    new Response(bytes, {
                      status: 200,
                      headers: {
                        "Content-Type": "application/octet-stream",
                        "Content-Length": String(bytes.byteLength)
                      }
                    })
                  );

                  writeOffset += bytes.byteLength;
                  fileSize = writeOffset;
                },

                async close() {
                  writerClosed = true;
                },

                async abort() {
                  writerClosed = true;
                  fileSize = 0;
                  await cleanup();
                }
              };
            },

            async getFile() {
              if (!writerClosed) {
                throw new TypeError(
                  "Model staging file was read before writer close."
                );
              }

              const snapshotSize = fileSize;

              return {
                size: snapshotSize,

                stream() {
                  if (streamStarted) {
                    throw new TypeError(
                      "Temporary model staging stream is single-use."
                    );
                  }

                  streamStarted = true;

                  const chunkCount = Math.ceil(
                    snapshotSize / RDT_XHR_RANGE_CHUNK_BYTES
                  );
                  let index = 0;

                  return new ReadableStream({
                    async pull(controller) {
                      try {
                        if (index >= chunkCount) {
                          await cleanup();
                          controller.close();
                          return;
                        }

                        const url = partUrl(index);
                        const response = await cache.match(url);

                        if (!response || !response.ok) {
                          throw new TypeError(
                            "Temporary model staging chunk is missing: " + index
                          );
                        }

                        const bytes = new Uint8Array(
                          await response.arrayBuffer()
                        );

                        const expectedLength = Math.min(
                          RDT_XHR_RANGE_CHUNK_BYTES,
                          snapshotSize -
                            index * RDT_XHR_RANGE_CHUNK_BYTES
                        );

                        if (bytes.byteLength !== expectedLength) {
                          throw new TypeError(
                            "Temporary model staging chunk length mismatch: " +
                              index
                          );
                        }

                        await cache.delete(url);
                        index += 1;
                        controller.enqueue(bytes);

                        if (index >= chunkCount) {
                          await cleanup();
                          controller.close();
                        }
                      } catch (error) {
                        try {
                          await cleanup();
                        } catch {}
                        controller.error(error);
                      }
                    },

                    async cancel() {
                      await cleanup();
                    }
                  });
                }
              };
            },

            async remove() {
              // Response(file.stream()) starts the stream before cleanup can
              // remove the handle. The stream deletes chunks as it consumes.
              if (!streamStarted) await cleanup();
            }
          };

          handles.set(fileKey, handle);
          return handle;
        },

        async removeEntry(fileName) {
          const fileKey = safeSegment(fileName);
          const handle = handles.get(fileKey);

          if (handle) {
            await handle.remove();
            handles.delete(fileKey);
          } else {
            await deletePrefix(directoryPrefix + fileKey + "/");
          }
        }
      };
    },

    async removeEntry(directoryName) {
      const directoryKey = safeSegment(directoryName);
      await deletePrefix(
        new URL(
          RDT_RANGE_STAGING_BASE_PATH + directoryKey + "/",
          self.location.origin
        ).href
      );
    }
  };
}

async function rdtGetPinnedOnnxStagingRoot() {
  if (
    globalThis.navigator &&
    navigator.storage &&
    typeof navigator.storage.getDirectory === "function"
  ) {
    return await navigator.storage.getDirectory();
  }

  return await rdtCreateCacheStorageStagingRoot();
}
// RDT_CACHE_STORAGE_RANGE_STAGING_END

function rdtIsValidPinnedOnnxResourcePath(file) {
  if (typeof file !== "string" || !file.startsWith("onnx/")) {
    return false;
  }

  if (!/\.(?:onnx|onnx_data)$/i.test(file)) {
    return false;
  }

  return file.split("/").every(part =>
    part &&
    part !== "." &&
    part !== ".." &&
    !part.includes("\\") &&
    !part.includes("%")
  );
}

async function rdtFetchPinnedOnnxViaXhr(
  request,
  networkMetadata,
  requestGeneration = rdtLoadGeneration
) {
  const hasOpfsStaging = !!(
    globalThis.navigator &&
    navigator.storage &&
    typeof navigator.storage.getDirectory === "function"
  );
  const hasCacheStaging = !!(
    globalThis.caches &&
    typeof caches.open === "function"
  );

  if (
    typeof XMLHttpRequest !== "function" ||
    typeof ReadableStream !== "function" ||
    (!hasOpfsStaging && !hasCacheStaging)
  ) {
    throw new TypeError(
      "Pinned ONNX Range download requires OPFS or Cache Storage staging support in this worker."
    );
  }

  if (!(request instanceof Request)) {
    throw new TypeError("Range fallback requires the original Request.");
  }

  const asset = rdtHfPinnedModelAssetForUrl(request.url);
  const rangeRelayUrl = rdtPinnedOnnxRangeRelayUrl(request.url);
  const sourceSignal = request.signal || null;

  let acceptHeader = "";

  try {
    acceptHeader = String(request.headers.get("accept") || "");
  } catch {
    throw new TypeError("Could not inspect original Accept header.");
  }

  const validModelResource = rdtIsValidPinnedOnnxResourcePath(asset && asset.file);

  // Authorization comes from the exact parsed Hugging Face URL and the
  // independently retrieved pinned metadata. Fetch-only Request properties
  // are not forwarded by this XHR transport and are not authorization signals.
  const policyFailures = [];

  if (!asset) {
    policyFailures.push("pinned-hf-url-rejected");
  } else {
    if (
      asset.owner !== "onnx-community" ||
      !RDT_TRUSTED_HF_PUBLISHERS.has(asset.owner)
    ) {
      policyFailures.push("publisher-rejected");
    }

    if (!/^[0-9a-f]{40}$/.test(asset.revision)) {
      policyFailures.push("immutable-revision-rejected");
    }

    if (!validModelResource) {
      policyFailures.push("onnx-path-rejected");
    }

    // Tracking is diagnostic metadata, not authorization. When present,
    // however, it must refer to the exact parsed asset and cache key.
    if (
      networkMetadata &&
      (
        networkMetadata.file !== asset.file ||
        networkMetadata.cacheKey !== asset.cacheKey
      )
    ) {
      policyFailures.push("network-metadata-mismatch");
    }
  }

  if (request.method !== "GET") {
    policyFailures.push("method-not-get");
  }

  // XHR sends its own bodyless GET with a Range header. The intercepted
  // Request body is not read or forwarded by this transport.

  if (acceptHeader.length > 512) {
    policyFailures.push("accept-header-too-long");
  }

  if (policyFailures.length) {
    throw new TypeError(
      "Range fallback refused request: " + policyFailures.join(",")
    );
  }

  const expected = await rdtResolvePinnedOnnxIntegrityMetadata(
    asset,
    sourceSignal,
    requestGeneration
  );

  if (!Number.isSafeInteger(expected.bytes) || expected.bytes <= 0) {
    throw new TypeError("Hub metadata returned an invalid file size.");
  }

  if (
    requestGeneration !== rdtLoadGeneration ||
    (sourceSignal && sourceSignal.aborted)
  ) {
    const error = new Error("Model download was cancelled or superseded.");
    error.name = "AbortError";
    throw error;
  }

  if (
    globalThis.navigator &&
    navigator.storage &&
    typeof navigator.storage.estimate === "function"
  ) {
    const estimate = await navigator.storage.estimate();
    const quota = Number(estimate.quota);
    const usage = Number(estimate.usage);

    if (Number.isFinite(quota) && Number.isFinite(usage)) {
      const free = quota - usage;
      if (free < expected.bytes + RDT_XHR_STORAGE_MARGIN_BYTES) {
        throw new TypeError(
          "Insufficient browser storage for verified model staging."
        );
      }
    }
  }

  const root = await rdtGetPinnedOnnxStagingRoot();
  const stagingDirectory = await root.getDirectoryHandle(
    "rdt-model-download-staging",
    { create: true }
  );

  const random = new Uint8Array(16);
  globalThis.crypto.getRandomValues(random);
  const token = Array.from(random)
    .map(value => value.toString(16).padStart(2, "0"))
    .join("");

  const tempName = "rdt-model-" + token + ".part";
  const fileHandle = await stagingDirectory.getFileHandle(
    tempName,
    { create: true }
  );

  let writable = null;
  let activeXhr = null;
  let totalTimer = null;
  let idleTimer = null;
  let generationTimer = null;
  let sourceAbortHandler = null;
  let removePromise = null;
  let stageRemoved = false;
  let terminalError = null;
  let completed = false;
  let loadedBytes = 0;
  let lastProgressAt = 0;
  let approvedOrigin = "";

  const operationAtStart = rdtActiveOperation;
  const loadId =
    operationAtStart && operationAtStart.type === "load"
      ? String(operationAtStart.id || "")
      : "";

  const startedAt = Date.now();
  const evidence = {
    attempt: 3,
    transport: "xhr-range-opfs",
    httpStatus: null,
    failureStage: "opfs-open",
    rejectedBeforeResponse: false,
    timedOut: false,
    aborted: false,
    retryScheduled: false,
    elapsedMs: 0,
    bytes: 0,
    errorName: ""
  };

  const makeError = (name, message) => {
    const error = new Error(message);
    error.name = name;
    return error;
  };

  const ensureActive = () => {
    if (terminalError) throw terminalError;

    if (sourceSignal && sourceSignal.aborted) {
      throw makeError("AbortError", "Model download was cancelled.");
    }

    if (requestGeneration !== rdtLoadGeneration) {
      throw makeError("AbortError", "Model download was superseded.");
    }
  };

  const clearTimers = () => {
    if (totalTimer !== null) clearTimeout(totalTimer);
    if (idleTimer !== null) clearTimeout(idleTimer);
    if (generationTimer !== null) clearInterval(generationTimer);
    totalTimer = idleTimer = generationTimer = null;

    try {
      if (sourceSignal && sourceAbortHandler) {
        sourceSignal.removeEventListener("abort", sourceAbortHandler);
      }
    } catch {}
  };

  const removeStage = () => {
    if (removePromise) return removePromise;
    if (stageRemoved) return Promise.resolve();
    stageRemoved = true;

    try {
      removePromise = stagingDirectory.removeEntry(tempName).catch(() => {});
    } catch {
      removePromise = Promise.resolve();
    }
    return removePromise;
  };

  const recordEvidence = phase => {
    try {
      if (
        operationAtStart &&
        operationAtStart === rdtActiveOperation &&
        operationAtStart.type === "load"
      ) {
        rdtRecordOperationFileEvidence({
          file: asset.file,
          phase,
          source: "network",
          cacheState: "download",
          httpStatus: evidence.httpStatus || 0,
          fetchAttempts: [{ ...evidence }]
        });
      }
    } catch {}
  };

  const emitProgress = complete => {
    if (!loadId) return;

    const now = Date.now();
    if (!complete && lastProgressAt && now - lastProgressAt < 250) return;
    lastProgressAt = now;

    try {
      reply({
        id: loadId,
        type: "progress",
        phase: "network-stream-progress",
        source: "network",
        file: asset.file,
        loaded: complete ? expected.bytes : loadedBytes,
        total: expected.bytes,
        elapsedMs: Math.max(0, now - startedAt),
        complete: !!complete,
        httpStatus: evidence.httpStatus || 206,
        fetchAttempts: [{ ...evidence }],
        progress: complete
          ? 100
          : Math.min(99.9, loadedBytes / expected.bytes * 100)
      });
    } catch {}
  };

  const abortActive = error => {
    if (!terminalError) terminalError = error;
    if (activeXhr) {
      const xhr = activeXhr;
      activeXhr = null;
      try { xhr.abort(); } catch {}
    }
  };

  const resetIdleTimer = () => {
    if (idleTimer !== null) clearTimeout(idleTimer);
    idleTimer = setTimeout(() => {
      abortActive(makeError(
        "TimeoutError",
        "Model range download stopped delivering bytes."
      ));
    }, RDT_XHR_RANGE_IDLE_TIMEOUT_MS);
  };

  const fetchRange = (start, end) => new Promise((resolve, reject) => {
    ensureActive();

    const xhr = new XMLHttpRequest();
    activeXhr = xhr;
    const wanted = end - start + 1;
    let done = false;
    let headersChecked = false;

    const rejectOnce = (error, abort = true) => {
      if (done) return;
      done = true;

      if (activeXhr === xhr) activeXhr = null;
      if (abort) {
        try { xhr.abort(); } catch {}
      }

      reject(error);
    };

    xhr.onreadystatechange = () => {
      if (done || headersChecked || xhr.readyState < 2) return;
      headersChecked = true;

      const status = Number(xhr.status) || 0;
      evidence.httpStatus = status;

      if (status !== 206) {
        let safeResponseUrl = "";
        try {
          const responseUrl = new URL(xhr.responseURL || rangeRelayUrl);
          safeResponseUrl = responseUrl.origin + responseUrl.pathname;
        } catch {}
        rejectOnce(new TypeError(
          "Range relay did not return HTTP 206; received " + status +
          ", readyState=" + String(xhr.readyState) +
          ", statusText=" + String(xhr.statusText || "") +
          ", response=" + safeResponseUrl +
          ", range=bytes=" + start + "-" + end
        ));
        return;
      }

      let finalUrl;
      try {
        finalUrl = new URL(xhr.responseURL);
      } catch {
        rejectOnce(new TypeError("Range final URL was invalid."));
        return;
      }

      if (!rdtPinnedOnnxRelayResponseUrlAllowed(finalUrl.href, rangeRelayUrl)) {
        rejectOnce(new TypeError(
          "Range response redirected outside approved Hugging Face HTTPS hosts."
        ));
        return;
      }

      if (approvedOrigin && finalUrl.origin !== approvedOrigin) {
        rejectOnce(new TypeError(
          "Range response origin changed during this model download."
        ));
        return;
      }
      approvedOrigin = finalUrl.origin;

      const contentRange = String(
        xhr.getResponseHeader("content-range") || ""
      ).trim();
      const match = contentRange.match(/^bytes\s+(\d+)-(\d+)\/(\d+)$/i);

      if (
        !match ||
        Number(match[1]) !== start ||
        Number(match[2]) !== end ||
        Number(match[3]) !== expected.bytes
      ) {
        rejectOnce(new TypeError(
          "Range Content-Range did not match the requested file interval."
        ));
        return;
      }

      const contentType = String(
        xhr.getResponseHeader("content-type") || ""
      ).trim();
      if (!/^application\/octet-stream(?:\s*;|$)/i.test(contentType)) {
        rejectOnce(new TypeError(
          "Range response was not application/octet-stream."
        ));
        return;
      }

      const encoding = String(
        xhr.getResponseHeader("content-encoding") || ""
      ).trim();
      if (encoding && !/^identity$/i.test(encoding)) {
        rejectOnce(new TypeError(
          "Compressed range response is not accepted for byte-exact verification."
        ));
        return;
      }

      const contentLength = String(
        xhr.getResponseHeader("content-length") || ""
      ).trim();
      if (
        contentLength &&
        (!/^\d+$/.test(contentLength) || Number(contentLength) !== wanted)
      ) {
        rejectOnce(new TypeError(
          "Range Content-Length did not match the requested interval."
        ));
      }
    };

    xhr.onprogress = event => {
      if (done) return;

      const current = Number(event.loaded) || 0;
      if (current > wanted) {
        rejectOnce(new TypeError(
          "Range response exceeded the requested interval."
        ));
        return;
      }

      loadedBytes = start + current;
      resetIdleTimer();
      emitProgress(false);
    };

    xhr.onerror = event => {
      let safeResponseUrl = "";
      try {
        const responseUrl = new URL(xhr.responseURL || rangeRelayUrl);
        safeResponseUrl = responseUrl.origin + responseUrl.pathname;
      } catch {}
      rejectOnce(new TypeError(
        "Range relay network/CORS error: event=" +
        String(event && event.type || "error") +
        ", readyState=" + String(xhr.readyState) +
        ", status=" + String(xhr.status) +
        ", statusText=" + String(xhr.statusText || "") +
        ", response=" + safeResponseUrl +
        ", range=bytes=" + start + "-" + end
      ));
    };

    xhr.ontimeout = () => {
      rejectOnce(makeError("TimeoutError", "XHR range request timed out."));
    };

    xhr.onabort = () => {
      if (done) return;

      const error = terminalError ||
        (sourceSignal && sourceSignal.aborted
          ? makeError("AbortError", "Model range request was cancelled.")
          : requestGeneration !== rdtLoadGeneration
            ? makeError("AbortError", "Model range request was superseded.")
            : makeError("AbortError", "XHR range request was aborted."));

      rejectOnce(error);
    };

    xhr.onload = () => {
      if (done) return;

      if (!headersChecked || Number(xhr.status) !== 206) {
        rejectOnce(new TypeError(
          "Range response did not complete with HTTP 206."
        ));
        return;
      }

      const body = xhr.response;
      if (!(body instanceof ArrayBuffer) || body.byteLength !== wanted) {
        rejectOnce(new TypeError(
          "Range body length did not match the requested interval."
        ));
        return;
      }

      done = true;
      if (activeXhr === xhr) activeXhr = null;
      resolve(new Uint8Array(body));
    };

    try {
      if (!rangeRelayUrl) {
        rejectOnce(new TypeError("No approved pinned ONNX Range relay URL."));
        return;
      }
      xhr.open("GET", rangeRelayUrl, true);
      xhr.withCredentials = false;
      xhr.responseType = "arraybuffer";
      xhr.timeout = RDT_XHR_RANGE_TIMEOUT_MS;
      xhr.setRequestHeader("Range", "bytes=" + start + "-" + end);
      if (acceptHeader) xhr.setRequestHeader("Accept", acceptHeader);
      xhr.send(null);
      resetIdleTimer();
    } catch (error) {
      rejectOnce(error);
    }
  });

  try {
    ensureActive();

    if (sourceSignal) {
      sourceAbortHandler = () => {
        abortActive(makeError("AbortError", "Model download was cancelled."));
      };
      sourceSignal.addEventListener("abort", sourceAbortHandler, { once: true });
    }

    totalTimer = setTimeout(() => {
      abortActive(makeError(
        "TimeoutError",
        "Large-model range download exceeded its total time limit."
      ));
    }, RDT_XHR_TOTAL_TIMEOUT_MS);

    generationTimer = setInterval(() => {
      if (requestGeneration !== rdtLoadGeneration) {
        abortActive(makeError(
          "AbortError",
          "Model download was superseded by a newer load."
        ));
      }
    }, 250);

    recordEvidence("network-xhr-range-opfs-start");

    writable = await fileHandle.createWritable({ keepExistingData: false });

    const sha = new RdtIncrementalSha256();
    let offset = 0;

    while (offset < expected.bytes) {
      ensureActive();

      const end = Math.min(
        expected.bytes - 1,
        offset + RDT_XHR_RANGE_CHUNK_BYTES - 1
      );

      evidence.failureStage = "xhr-range-" + offset;
      const chunk = await fetchRange(offset, end);

      ensureActive();

      await writable.write(chunk);
      sha.update(chunk);

      offset += chunk.byteLength;
      loadedBytes = offset;
      emitProgress(false);
    }

    ensureActive();
    evidence.failureStage = "opfs-finalize";

    await writable.close();
    writable = null;

    const file = await fileHandle.getFile();
    if (file.size !== expected.bytes) {
      throw new TypeError("OPFS staged-file size disagrees with Hub metadata.");
    }

    evidence.failureStage = "sha256-verification";
    const actualSha256 = sha.digestHex();

    if (actualSha256 !== expected.sha256) {
      throw new TypeError(
        "Complete staged-file SHA-256 does not match pinned Hub metadata."
      );
    }

    ensureActive();

    const response = new Response(file.stream(), {
      status: 200,
      statusText: "OK",
      headers: {
        "content-type": "application/octet-stream",
        "content-length": String(expected.bytes)
      }
    });

    evidence.httpStatus = 206;
    evidence.failureStage = "";
    evidence.elapsedMs = Math.max(0, Date.now() - startedAt);
    evidence.bytes = expected.bytes;
    evidence.errorName = "";

    rdtRememberCompletedNetworkResponseSize(asset.cacheKey, expected.bytes);
    loadedBytes = expected.bytes;
    emitProgress(true);
    recordEvidence("network-xhr-range-opfs-complete");

    completed = true;
    clearTimers();

    // Preserve the existing response-wrapper controller/cleanup contract.
    rdtFetchTransportByResponse.set(response, {
      controller: {
        abort() {
          if (response.body && !response.body.locked) {
            try { response.body.cancel(); } catch {}
          }
        }
      },
      cleanup: removeStage,
      networkMetadata: null,
      isSourceAborted: () =>
        !!(sourceSignal && sourceSignal.aborted)
    });

    return response;
  } catch (error) {
    evidence.elapsedMs = Math.max(0, Date.now() - startedAt);
    evidence.errorName = String(error && error.name || "Error");
    evidence.timedOut = !!(error && error.name === "TimeoutError");
    evidence.aborted = !!(error && error.name === "AbortError");

    clearTimers();

    if (activeXhr) {
      const xhr = activeXhr;
      activeXhr = null;
      try { xhr.abort(); } catch {}
    }

    if (writable) {
      try { await writable.abort(); } catch {}
      writable = null;
    }

    recordEvidence("network-xhr-range-opfs-error");
    await removeStage();
    throw error;
  } finally {
    if (!completed) clearTimers();
  }
}

// RDT_XHR_PINNED_ONNX_FALLBACK_END

async function rdtResponseLooksLikeHtml(response) {
  if (!response) return false;
  const contentType = String(
    response.headers && response.headers.get("content-type") || ""
  );
  if (/text\/html|application\/xhtml\+xml/i.test(contentType)) return true;
  try {
    const sample = (await response.clone().text()).slice(0, 512)
      .replace(/^\uFEFF/, "").trimStart();
    return /^<(?:!doctype\s+html\b|html\b|head\b|body\b)/i.test(sample);
  } catch {
    return false;
  }
}

function rdtIsBenchmarkBlockedModelUrl(value) {
  let candidate=value;
  try { if(candidate && typeof candidate==="object" && typeof candidate.url==="string") candidate=candidate.url; } catch {}
  let parsed=null;
  try { parsed=new URL(String(candidate)); } catch {}
  return !!(parsed &&
    ((parsed.origin === "https://huggingface.co" && /\/resolve\//i.test(parsed.pathname)) ||
     (parsed.origin === RDT_HF_PROXY_ORIGIN && /^\/hf\/.+\/resolve\//i.test(parsed.pathname))));
}

/* RDT_STREAM_WRAP_START */
function rdtWrapModelResponseStream(response) {
  if (!response) return response;

  const transport = rdtFetchTransportByResponse.get(response) || null;
  const networkMetadata = transport && transport.networkMetadata &&
    rdtActiveOperation && rdtActiveOperation.type === "load"
      ? transport.networkMetadata : null;
  const networkLoadId = networkMetadata
    ? String(rdtActiveOperation.id || "") : "";
  if (networkMetadata && networkLoadId) {
    rdtRecordOperationFileEvidence({
      file:networkMetadata.file, phase:"response-headers", source:"network",
      cacheState:"download", httpStatus:Number(response.status)||0,
      fetchAttempts:networkMetadata.fetchAttempts || []
    });
  }
  const rawContentLength = response.headers
    ? response.headers.get("content-length") : null;
  const contentEncoding = response.headers
    ? String(response.headers.get("content-encoding") || "").trim() : "";
  const networkTotal = rawContentLength &&
    /^\d+$/.test(String(rawContentLength).trim()) &&
    Number(rawContentLength) > 0 &&
    (!contentEncoding || /^identity$/i.test(contentEncoding))
      ? Number(rawContentLength) : null;
  let networkLoaded = 0;
  let networkStartedAt = 0;
  let networkLastReportedAt = 0;

  const emitNetworkProgress = (force = false, complete = false) => {
    if (!networkMetadata || !networkLoadId || networkLoaded <= 0) return;
    const now = Date.now();
    if (!force && networkLastReportedAt &&
        now - networkLastReportedAt < 250) return;
    networkLastReportedAt = now;
    const message = {
      id: networkLoadId,
      type: "progress",
      phase: "network-stream-progress",
      source: "network",
      file: networkMetadata.file,
      loaded: networkLoaded,
      total: networkTotal,
      elapsedMs: Math.max(0, now - networkStartedAt),
      complete: !!complete,
      httpStatus: Number(response.status) || 0,
      fetchAttempts: networkMetadata.fetchAttempts || []
    };
    if (networkTotal !== null) {
      message.progress = Math.min(100, networkLoaded / networkTotal * 100);
    }
    try { reply(message); } catch {}
  };

  if (response.status !== 200 || !response.body) {
    if (transport) {
      rdtFetchTransportByResponse.delete(response);
      try { transport.cleanup(); } catch {}
    }
    return response;
  }

  let reader;
  try {
    reader = response.body.getReader();
  } catch {
    if (transport) {
      rdtFetchTransportByResponse.delete(response);
      try { transport.cleanup(); } catch {}
    }
    return response;
  }

  let cancelled = false;
  let released = false;
  let wrappedResponse = null;

  const cleanup = () => {
    if (wrappedResponse) rdtFetchTransportByResponse.delete(wrappedResponse);
    if (transport) {
      try { transport.cleanup(); } catch {}
    }
  };

  const release = () => {
    if (released) return;
    released = true;
    try { reader.releaseLock(); } catch {}
    cleanup();
  };

  const wrappedBody = new ReadableStream({
    async pull(streamController) {
      if (cancelled) return;

      let idleTimer = null;
      let idleError = null;

      try {
        const result = await Promise.race([
          reader.read(),
          new Promise((_, reject) => {
            idleTimer = setTimeout(() => {
              idleError = rdtCreateModelStreamInterruptedError(
                "The model response stopped delivering bytes."
              );
              try {
                if (transport) transport.controller.abort();
              } catch {}
              reject(idleError);
            }, RDT_MODEL_STREAM_IDLE_TIMEOUT_MS);
          })
        ]);

        if (idleTimer !== null) clearTimeout(idleTimer);
        if (cancelled) return;

        if (result.done) {
          if (networkMetadata && networkLoaded > 0) {
            rdtRememberCompletedNetworkResponseSize(
              networkMetadata.cacheKey, networkLoaded
            );
            emitNetworkProgress(true, true);
          }
          streamController.close();
          release();
          return;
        }

        if (networkMetadata && result.value) {
          const chunkBytes = Number(result.value.byteLength) || 0;
          if (chunkBytes > 0) {
            if (!networkStartedAt) networkStartedAt = Date.now();
            networkLoaded += chunkBytes;
            emitNetworkProgress(false, false);
          }
        }

        streamController.enqueue(result.value);
      } catch (cause) {
        if (idleTimer !== null) clearTimeout(idleTimer);
        if (cancelled) return;

        const sourceCancelled = !!(
          transport && transport.isSourceAborted()
        );
        const error = sourceCancelled
          ? cause
          : (idleError || rdtCreateModelStreamInterruptedError(
              "The model response body was interrupted.", cause
            ));

        try {
          if (transport && !sourceCancelled) transport.controller.abort();
        } catch {}
        try {
          const pendingCancel = reader.cancel(error);
          if (pendingCancel && typeof pendingCancel.catch === "function") {
            pendingCancel.catch(() => {});
          }
        } catch {}

        try { streamController.error(error); }
        finally { release(); }
      }
    },

    async cancel(reason) {
      cancelled = true;
      try {
        if (transport && !transport.isSourceAborted()) {
          transport.controller.abort();
        }
      } catch {}
      try { await reader.cancel(reason); }
      finally { release(); }
    }
  });

  wrappedResponse = new Response(wrappedBody, {
    status: response.status,
    statusText: response.statusText,
    headers: new Headers(response.headers)
  });

  if (transport) {
    rdtFetchTransportByResponse.delete(response);
    rdtFetchTransportByResponse.set(wrappedResponse, transport);
  }

  return wrappedResponse;
}
/* RDT_STREAM_WRAP_END */

async function rdtHfAwareFetch(input, init) {
  let req;
  try {
    req = input instanceof Request ? new Request(input, init) : new Request(input, init);
  } catch {
    if (rdtBenchmarkCacheOnlyActive && rdtIsBenchmarkBlockedModelUrl(input)) {
      throw new Error("RDT_EASYWHISPER_BENCHMARK_CACHE_ONLY_BLOCKED: missing model asset was not fetched; model cache is unchanged.");
    }
    rdtAssertModelTransportOriginAllowed(input);
    return RDT_NATIVE_FETCH(input, init);
  }

  rdtAssertModelTransportOriginAllowed(req.url);
  if (rdtBenchmarkCacheOnlyActive && rdtIsBenchmarkBlockedModelUrl(req.url)) {
    throw new Error("RDT_EASYWHISPER_BENCHMARK_CACHE_ONLY_BLOCKED: missing model asset was not fetched; model cache is unchanged.");
  }

  const modelAsset = rdtHfPinnedModelAssetForUrl(req.url);
  const networkTracking = rdtHfNetworkTrackingForUrl(req.url);
  const proxyUrl = rdtHfProxyUrl(req.url);

  // Primary transport for pinned ONNX binaries: bounded Range requests through
  // the fixed relay. Do not first attempt a direct Hugging Face fetch on older
  // browsers that reject before response headers.
  if (
    modelAsset &&
    req.method === "GET" &&
    rdtIsValidPinnedOnnxResourcePath(modelAsset.file)
  ) {
    const requestGeneration = rdtLoadGeneration;
    const rangeResponse = await rdtFetchPinnedOnnxViaXhr(
      req,
      networkTracking,
      requestGeneration
    );

    if (
      requestGeneration !== rdtLoadGeneration ||
      (req.signal && req.signal.aborted)
    ) {
      try {
        if (rangeResponse && rangeResponse.body) {
          await rangeResponse.body.cancel();
        }
      } catch {}

      const cancelled = new Error(
        "Model download was cancelled or superseded."
      );
      cancelled.name = "AbortError";
      throw cancelled;
    }

    return rdtWrapModelResponseStream(rangeResponse);
  }

  // RDT_XHR_ONNX_ROUTE_START
  if (!proxyUrl) {
    if (!modelAsset) return RDT_NATIVE_FETCH(req);

    const requestGeneration = rdtLoadGeneration;
    const sourceSignal = req.signal || null;

    try {
      const directRaw = await rdtNativeFetchWithRetry(
        req,
        undefined,
        networkTracking
      );
      return rdtWrapModelResponseStream(directRaw);
    } catch (fetchError) {
      const nativeFetchRejectedBeforeResponse = !!(
        networkTracking &&
        /^onnx\//i.test(modelAsset.file) &&
        fetchError &&
        typeof fetchError === "object" &&
        rdtNativeFetchPreResponseFailures.has(fetchError)
      );

      // No fallback for HTTP errors, request-construction errors,
      // cancellation, supersession, timeouts, or stream-body failures.
      if (!nativeFetchRejectedBeforeResponse) throw fetchError;

      if (
        requestGeneration !== rdtLoadGeneration ||
        (sourceSignal && sourceSignal.aborted)
      ) {
        const cancelled = new Error(
          "Model download was cancelled or superseded."
        );
        cancelled.name = "AbortError";
        throw cancelled;
      }

      const xhrRaw = await rdtFetchPinnedOnnxViaXhr(
        req,
        networkTracking,
        requestGeneration
      );

      if (
        requestGeneration !== rdtLoadGeneration ||
        (sourceSignal && sourceSignal.aborted)
      ) {
        try {
          if (xhrRaw.body) await xhrRaw.body.cancel();
        } catch {}
        const cancelled = new Error(
          "Model download was cancelled or superseded."
        );
        cancelled.name = "AbortError";
        throw cancelled;
      }

      return rdtWrapModelResponseStream(xhrRaw);
    }
  }
  // RDT_XHR_ONNX_ROUTE_END

  // This branch is limited to approved pinned JSON metadata requests.
  // Keep cache and integrity identity tied to the original HF URL.
  const requestGeneration = rdtLoadGeneration;
  const sourceSignal = req.signal || null;
  const metadataPath = new URL(req.url).pathname;
  let relayResponse = null;
  let directResponse = null;
  let relayReason = "no usable relay response";
  let directReason = "direct route was not attempted";

  const cancellationError = error => {
    const cancelled = !!(sourceSignal && sourceSignal.aborted);
    const superseded = requestGeneration !== rdtLoadGeneration;
    const aborted = !!(error && error.name === "AbortError");
    if (!cancelled && !superseded && !aborted) return null;
    if (error && error.name === "AbortError") return error;
    const result = new Error("Model metadata request was cancelled or superseded.");
    result.name = "AbortError";
    return result;
  };

  // Route one: relay, using the existing bounded retry and timeout helper.
  try {
    const relayRequest = new Request(proxyUrl, req);
    const relayRaw = await rdtNativeFetchWithRetry(relayRequest, undefined, networkTracking);
    relayResponse = rdtWrapModelResponseStream(relayRaw);

    const stopped = cancellationError(null);
    if (stopped) throw stopped;

    if (!relayResponse) {
      relayReason = "relay returned no response";
    } else if (!relayResponse.ok) {
      relayReason = "HTTP " + relayResponse.status;
    } else if (await rdtResponseLooksLikeHtml(relayResponse)) {
      relayReason = "HTML/error response (HTTP " + relayResponse.status + ")";
    } else {
      return relayResponse;
    }
  } catch (relayError) {
    const stopped = cancellationError(relayError);
    if (stopped) {
      if (relayResponse) rdtReleaseFetchTransport(relayResponse, true);
      throw stopped;
    }
    relayReason = relayError && relayError.name
      ? "network error (" + String(relayError.name).slice(0, 60) + ")"
      : "relay request failed";
  }

  // Do not start another route after cancellation or generation replacement.
  const relayStopped = cancellationError(null);
  if (relayStopped) {
    if (relayResponse) rdtReleaseFetchTransport(relayResponse, true);
    throw relayStopped;
  }

  // Route two: original pinned HF URL, with the same retry/timeout machinery.
  try {
    const directRaw = await rdtNativeFetchWithRetry(req.clone(), undefined, networkTracking);
    directResponse = rdtWrapModelResponseStream(directRaw);

    const stopped = cancellationError(null);
    if (stopped) throw stopped;

    if (!directResponse) {
      directReason = "direct route returned no response";
    } else if (!directResponse.ok) {
      directReason = "HTTP " + directResponse.status;
    } else if (await rdtResponseLooksLikeHtml(directResponse)) {
      directReason = "HTML/error response (HTTP " + directResponse.status + ")";
    } else {
      if (relayResponse) rdtReleaseFetchTransport(relayResponse, true);
      return directResponse;
    }
  } catch (directError) {
    const stopped = cancellationError(directError);
    if (stopped) {
      if (directResponse) rdtReleaseFetchTransport(directResponse, true);
      if (relayResponse) rdtReleaseFetchTransport(relayResponse, true);
      throw stopped;
    }
    directReason = directError && directError.name
      ? "network error (" + String(directError.name).slice(0, 60) + ")"
      : "direct request failed";
  }

  if (directResponse) rdtReleaseFetchTransport(directResponse, true);
  if (relayResponse) rdtReleaseFetchTransport(relayResponse, true);

  throw new Error(
    "Pinned model metadata fetch failed for " + metadataPath +
    ". Relay route: " + relayReason +
    ". Direct Hugging Face route: " + directReason +
    ". Both bounded routes failed."
  );
}
// Transformers.js 3.7.x primarily uses the worker-global fetch. Set env.fetch too
// for builds that consult the environment override; both paths share one wrapper.
self.fetch = rdtHfAwareFetch;
env.fetch = rdtFetchPinnedTinyMetadata;

// ARM32 compatibility: this browser-worker code cannot read Android's native ABI directly.
// Use the actual WebAssembly SIMD feature test, not a guessed bitness, to select the runtime.
// Preserve Transformers.js 3.7.1 model and Whisper support on both runtime paths.
// For browsers without WebAssembly SIMD, inject the separate ORT Web 1.17.3 WASM-only ESM namespace before
// loading an isolated v3.7.1 module copy. This avoids pairing scalar WASM with SIMD/JSEP JavaScript glue.
// The selected model ID and revision stay pinned. Affected Android Tiny/WASM profiles use the pinned INT8 pair; other dtype choices remain unchanged.
const RDT_COMPAT_TRANSFORMERS_URL = new URL("./rdt-easywhisper-compat-sequential-r71.min.js", import.meta.url).href;
const RDT_COMPAT_ORT_WASM_MODULE_URL = new URL("legacy/ort.wasm.min.js", RDT_OFFLINE_RUNTIME_ROOT).href;
const RDT_COMPAT_ORT_WASM_BINARY = new URL("legacy/ort-wasm.wasm", RDT_OFFLINE_RUNTIME_ROOT).href;
const RDT_ORT_GLOBAL_SYMBOL = Symbol.for("onnxruntime");
let rdtActivePipelineFactory = pipeline;
let rdtActiveRuntimeEnv = env;
let rdtActiveRuntimeKind = "runtime-not-selected-yet";
let rdtActiveRuntimeSelectionReason = "awaiting-device-and-feature-selection";
let rdtCompatOrtRuntimeModule = null;
let rdtCompatOrtRuntimeModulePromise = null;
let rdtCompatTransformersModulePromise = null;
let rdtCompatOrtRuntimeImporter = () => import(RDT_COMPAT_ORT_WASM_MODULE_URL);
let rdtCompatTransformersImporter = () => import(RDT_COMPAT_TRANSFORMERS_URL);

async function rdtImportWasmOnlyCompatTransformers() {
  if (!rdtCompatOrtRuntimeModulePromise) {
    rdtCompatOrtRuntimeModulePromise = Promise.resolve().then(() => rdtCompatOrtRuntimeImporter()).catch((err) => {
      rdtCompatOrtRuntimeModulePromise = null;
      throw err;
    });
  }
  const ortWasmOnly = await rdtCompatOrtRuntimeModulePromise;
  if (!ortWasmOnly || !ortWasmOnly.InferenceSession || typeof ortWasmOnly.InferenceSession.create !== "function" || !ortWasmOnly.Tensor || !ortWasmOnly.env || !ortWasmOnly.env.wasm) {
    throw new Error("version-matched-ort-wasm-only-module-shape-invalid");
  }
  const previousDescriptor = Object.getOwnPropertyDescriptor(globalThis, RDT_ORT_GLOBAL_SYMBOL);
  try {
    Object.defineProperty(globalThis, RDT_ORT_GLOBAL_SYMBOL, {value: ortWasmOnly, writable: true, configurable: true, enumerable: false});
    const transformers = await rdtCompatTransformersImporter();
    if (!transformers || typeof transformers.pipeline !== "function" || !transformers.env || transformers.env.backends?.onnx !== ortWasmOnly.env) {
      throw new Error("transformers-v3-did-not-adopt-the-wasm-only-onnx-runtime");
    }
    rdtCompatOrtRuntimeModule = ortWasmOnly;
    return transformers;
  } finally {
    if (previousDescriptor) Object.defineProperty(globalThis, RDT_ORT_GLOBAL_SYMBOL, previousDescriptor);
    else delete globalThis[RDT_ORT_GLOBAL_SYMBOL];
  }
}
const rdtSharedTransformersCache = env.customCache || null;
const rdtLegacyCompatibilityAttemptedModels = new Set();

function rdtRuntimePlanForDevice(device, simdSupported, forceLegacyNoSimd = false) {
  if (forceLegacyNoSimd) return "legacy-non-simd";
  if (device === "wasm" && simdSupported !== true) return "legacy-non-simd";
  return "modern";
}

function rdtIsLegacyNonSimdRuntime() {
  return rdtActiveRuntimeKind === "huggingface-transformers-3.7.1-ort-web-1.17.3-wasm-only-non-simd";
}

function rdtBrowserArchitectureHint() {
  const nav = typeof navigator !== "undefined" ? navigator : null;
  if (!nav) return "unknown";
  const ua = String(nav.userAgent || "");
  const platform = String(nav.platform || "");
  const reported = platform + " " + ua;
  if (/Android/i.test(ua) && /(?:armv7l|armv7|armeabi-v7a)/i.test(reported) && !/(?:arm64|aarch64)/i.test(reported)) return "android-arm32-likely";
  if (/Android/i.test(ua) && /(?:arm64|aarch64)/i.test(reported)) return "android-arm64-likely";
  if (/Android/i.test(ua) && rdtWasmSimdSupported() === false) return "android-legacy-wasm-architecture-unknown";
  return "unknown-or-not-exposed";
}

function rdtRuntimeDiagnosticInfo() {
  const legacy = rdtIsLegacyNonSimdRuntime();
  const selected = rdtActiveRuntimeKind !== "runtime-not-selected-yet";
  return {
    runtimeKind: rdtActiveRuntimeKind,
    transformersPackage: legacy ? "@huggingface/transformers@3.7.1+rdt-r60-device-registry-patch" : selected ? "@huggingface/transformers@3.7.1" : null,
    transformersRuntimePatch: legacy ? "injected-official-onnxruntime-web-wasm-device-registry-r60-plus-r71-sequential-tiny-low-memory" : null,
    onnxRuntimePackage: legacy ? "onnxruntime-web@1.17.3/wasm-only" : selected ? "onnxruntime-web@1.22.0-dev.20250409-89f8206ba4" : null,
    wasmSIMDSupported: rdtWasmSimdSupported(),
    architectureHint: rdtBrowserArchitectureHint(),
    nativeAndroidABIAvailableToBrowser: false,
    selectionReason: rdtActiveRuntimeSelectionReason,
    nonSimdWasmExpected: legacy ? true : selected ? false : null,
    nonSimdWasmPathStrategy: legacy ? "onnxruntime-web-1.17.3-wasm-only-esm-loader-plus-ort-wasm.wasm" : null,
    wasmOnlyOnnxRuntimeInjected: legacy ? !!(rdtCompatOrtRuntimeModule && rdtActiveRuntimeEnv && rdtActiveRuntimeEnv.backends && rdtActiveRuntimeEnv.backends.onnx === rdtCompatOrtRuntimeModule.env) : null
  };
}

async function rdtPrepareRuntimeForDevice(device, forceLegacyNoSimd = false, reasonOverride = null, modelId = null) {
  const simdSupported = rdtWasmSimdSupported();
  // Device memory selects the Tiny weight files, not the runtime implementation.
  // Other SIMD-capable browsers get the modern runtime first; only an actual failure
  // may trigger the existing bounded compatibility retry.
  const arm32TinyPrimaryCompatibility = device === "wasm" &&
    simdSupported === true &&
    String(modelId || "").toLowerCase() === "onnx-community/whisper-tiny" &&
    rdtBrowserArchitectureHint() === "android-arm32-likely" &&
    rdtIsLegacyArmAndroidTinyWasmDevice(modelId);
  const useLegacy = arm32TinyPrimaryCompatibility || rdtRuntimePlanForDevice(device, simdSupported, forceLegacyNoSimd) === "legacy-non-simd";
  if (!useLegacy) {
    rdtActivePipelineFactory = pipeline;
    rdtActiveRuntimeEnv = env;
    rdtActiveRuntimeKind = "huggingface-transformers-3.7.1-ort-web-1.22.0-dev-simd";
    rdtActiveRuntimeSelectionReason = device === "webgpu" ? "webgpu-primary-runtime" : "wasm-simd-feature-available";
    return rdtActiveRuntimeEnv;
  }

  try {
    if (!rdtCompatTransformersModulePromise) {
      rdtCompatTransformersModulePromise = rdtImportWasmOnlyCompatTransformers().catch((err) => {
        rdtCompatTransformersModulePromise = null;
        throw err;
      });
    }
    const legacy = await rdtCompatTransformersModulePromise;
    if (!legacy || typeof legacy.pipeline !== "function" || !legacy.env) throw new Error("legacy-transformers-module-shape-invalid");
    const legacyOnnx = legacy.env.backends && legacy.env.backends.onnx;
    try { if (legacyOnnx) { legacyOnnx.logLevel = "verbose"; legacyOnnx.debug = true; legacyOnnx.logSeverityLevel = 0; } } catch {}
    const legacyWasm = legacyOnnx && legacyOnnx.wasm;
    if (!legacyWasm || typeof legacyWasm !== "object") throw new Error("legacy-onnx-wasm-config-unavailable");

    // The ORT WASM-only ESM bundle is injected before an isolated Transformers.js 3.7.1 module copy is evaluated.
    // Unlike the normal WebGPU/JSEP-enabled bundle, its factory is built for plain WASM and pairs with
    // the scalar ort-wasm.wasm artifact. Mapping a SIMD/JSEP bundle's filename to this scalar binary
    // is not sufficient and caused Firefox ARM32's earlier "WebAssembly SIMD is not supported" error.
    if (!rdtCompatOrtRuntimeModule || legacyOnnx !== rdtCompatOrtRuntimeModule.env) {
      throw new Error("wasm-only-ort-runtime-not-adopted-by-transformers-v3");
    }
    legacyWasm.wasmPaths = { "ort-wasm.wasm": RDT_COMPAT_ORT_WASM_BINARY };
    legacyWasm.simd = false;
    legacyWasm.numThreads = 1;
    if (legacyWasm.simd !== false || legacyWasm.numThreads !== 1 || !legacyWasm.wasmPaths || legacyWasm.wasmPaths["ort-wasm.wasm"] !== RDT_COMPAT_ORT_WASM_BINARY) {
      throw new Error("non-simd-wasm-only-runtime-config-not-applied");
    }
    legacy.env.allowRemoteModels = true;
    legacy.env.allowLocalModels = true;
    legacy.env.useBrowserCache = true;
    legacy.env.useWasmCache = true;
    legacy.env.fetch = rdtFetchPinnedTinyMetadata;
    if (rdtSharedTransformersCache) {
      legacy.env.useCustomCache = true;
      legacy.env.customCache = rdtSharedTransformersCache;
    }

    rdtActivePipelineFactory = legacy.pipeline;
    rdtActiveRuntimeEnv = legacy.env;
    rdtActiveRuntimeKind = "huggingface-transformers-3.7.1-ort-web-1.17.3-wasm-only-non-simd";
    rdtActiveRuntimeSelectionReason = reasonOverride || (arm32TinyPrimaryCompatibility
      ? "legacy-arm32-tiny-primary-runtime"
      : forceLegacyNoSimd
      ? "legacy-arm32-inference-compatibility-retry"
      : simdSupported !== true
        ? (simdSupported === false ? "wasm-simd-feature-unavailable" : "wasm-simd-feature-test-unavailable")
        : "legacy-runtime-forced");
    return rdtActiveRuntimeEnv;
  } catch (err) {
    const detail = String(err && err.message !== undefined ? err.message : err).slice(0, 220);
    throw new Error("The version-matched WASM-only ONNX Runtime Web 1.17.3 loader or isolated Transformers.js 3.7.1 compatibility runtime could not initialize. No incompatible SIMD binary was forced. Try RDT Connect Local Server if the browser cannot run this model. Technical detail: " + detail);
  }
}

// RDT: Transformers.js probes env.localModelPath ("/models/") on this origin
// before the Hub. This app ships no /models/ assets, and the static host answers
// unknown paths with index.html (HTTP 200), which the loader can pass to JSON.parse.
// Return a real 404 so the loader can fall through to the verified remote Hub route.
function rdtLocalModelProbeResponse(input,init){
  try{
    const raw = input && typeof input.url === "string"
      ? input.url
      : String(input || "");

    const method = String(
      (init && init.method) ||
      (input && input.method) ||
      "GET"
    ).toUpperCase();

    if(method !== "GET" && method !== "HEAD") return null;

    const url = new URL(raw,self.location.href);

    if(url.origin !== self.location.origin) return null;
    if(!url.pathname.startsWith("/models/")) return null;

    return new Response(method === "HEAD" ? null : "Not found",{
      status:404,
      statusText:"Not Found"
    });
  }catch(error){
    return null;
  }
}

const WORKER_VERSION = "2026-12-21-v64-r99-local-origin-download-guard";

// RDT: Validate pinned Whisper Tiny metadata. Reject HTML gateway pages and
// truncated/substituted metadata before Transformers.js attempts JSON.parse.
const RDT_TINY_METADATA_REVISION = "ff4177021cc41f7db950912b73ea4fdf7d01d8e7";
const RDT_TINY_METADATA_PINS = Object.freeze({
  "config.json": {
    bytes:2243,
    sha256:"46aeea0a406afbeb563fc8e59ca10609203df4299af6a83f73752fef369efd2d"
  },
  "preprocessor_config.json": {
    bytes:339,
    sha256:"a6a76d28c93edb273669eb9e0b0636a2bddbb1272c3261e47b7ca6dfdbac1b8d"
  },
  "tokenizer.json": {
    bytes:2480466,
    sha256:"27fc476bfe7f17299480be2273fc0608e4d5a99aba2ab5dec5374b4482d1a566"
  },
  "tokenizer_config.json": {
    bytes:282683,
    sha256:"2a4c4281cf9f51ac6ccc406fdc711a087afe6530f671fa7b80953edc498275ce"
  }
});

const RDT_FETCH_BEFORE_TINY_METADATA_GUARD = globalThis.fetch.bind(globalThis);

async function rdtVerifyPinnedTinyMetadataResponse(response,filename,pin){
  if(!response) return {ok:false,detail:"no response"};
  const status = Number(response.status || 0);
  const contentType = String(
    response.headers && response.headers.get("content-type") || ""
  );
  if(!response.ok){
    return {ok:false,detail:"HTTP " + status + "; Content-Type " + contentType};
  }

  let bytes;
  try{
    bytes = new Uint8Array(await response.clone().arrayBuffer());
  }catch(error){
    return {
      ok:false,
      detail:"body read failed: " +
        String(error && error.message || error).slice(0,120)
    };
  }

  const prefix = new TextDecoder()
    .decode(bytes.subarray(0,32))
    .replace(/^\uFEFF/,"")
    .trimStart();
  if(prefix.startsWith("<") || /text\/html/i.test(contentType)){
    return {
      ok:false,
      detail:"HTML response; HTTP " + status +
        "; Content-Type " + contentType +
        "; body begins " + JSON.stringify(prefix.slice(0,24))
    };
  }
  if(bytes.byteLength !== pin.bytes){
    return {
      ok:false,
      detail:"byte-count mismatch; received " + bytes.byteLength +
        "; expected " + pin.bytes
    };
  }

  let digest;
  try{
    digest = await globalThis.crypto.subtle.digest("SHA-256",bytes);
  }catch(error){
    return {
      ok:false,
      detail:"SHA-256 unavailable: " +
        String(error && error.message || error).slice(0,120)
    };
  }
  const actualHash = Array.from(new Uint8Array(digest))
    .map(value=>value.toString(16).padStart(2,"0")).join("");
  if(actualHash !== pin.sha256){
    return {ok:false,detail:"SHA-256 mismatch; received " + actualHash};
  }
  return {ok:true,detail:"verified " + filename + " (" + bytes.byteLength + " bytes)"};
}

function rdtTinyMetadataRequest(input){
  let raw = "";
  try{
    raw = input && typeof input.url === "string"
      ? input.url : String(input || "");
  }catch(e){
    return null;
  }
  let decoded = raw;
  try{ decoded = decodeURIComponent(raw); }catch(e){}
  if(!decoded.toLowerCase().includes("onnx-community/whisper-tiny")) return null;
  if(!decoded.includes("/resolve/" + RDT_TINY_METADATA_REVISION + "/")) return null;
  const match = decoded.match(
    /(?:^|\/)(config|preprocessor_config|tokenizer_config|tokenizer)\.json(?:[?#]|$)/i
  );
  if(!match) return null;
  const filename = match[1].toLowerCase() + ".json";
  const pin = RDT_TINY_METADATA_PINS[filename];
  return pin ? {filename,pin} : null;
}

// Called by the actual Transformers.js customCache.match callback.
// Invalid pinned metadata is deleted and returned as a cache miss.
async function rdtValidateTinyMetadataCacheHit(key,response,cache){
  const metadata = rdtTinyMetadataRequest(key);

  if(!metadata || !response || !response.ok){
    return {accepted:true,response,metadata:false};
  }

  const verification = await rdtVerifyPinnedTinyMetadataResponse(
    response,
    metadata.filename,
    metadata.pin
  );

  if(verification.ok){
    return {accepted:true,response,metadata:true};
  }

  let deleted = false;
  let deleteError = null;

  try{
    deleted = await cache.delete(key);
  }catch(error){
    deleteError = String(error && error.message || error).slice(0,160);
  }

  console.warn(
    "[RDT worker] rejected invalid pinned metadata cache hit",
    metadata.filename,
    "deleted=",!!deleted,
    "reason=",verification.detail,
    "deleteError=",deleteError
  );

  return {
    accepted:false,
    response:undefined,
    metadata:true,
    deleted:!!deleted,
    detail:verification.detail,
    deleteError
  };
}

async function rdtFetchPinnedTinyMetadata(input,init){
  const localProbe = rdtLocalModelProbeResponse(input,init);
  if(localProbe) return localProbe;

  rdtAssertModelTransportOriginAllowed(input);
  const metadata = rdtTinyMetadataRequest(input);
  if(!metadata) return RDT_FETCH_BEFORE_TINY_METADATA_GUARD(input,init);
  const {filename,pin} = metadata;
  let primaryDetail = "primary fetch returned no response";

  try{
    const response = await RDT_FETCH_BEFORE_TINY_METADATA_GUARD(input,init);
    const check = await rdtVerifyPinnedTinyMetadataResponse(response,filename,pin);
    if(check.ok){
      console.info(
        "[RDT worker] verified pinned Whisper Tiny metadata through model transport",
        filename,
        check.detail
      );
      return response;
    }
    primaryDetail = check.detail;
  }catch(error){
    primaryDetail = "primary fetch error: " +
      String(error && error.message || error).slice(0,180);
  }

  const signal = (init && init.signal) || (input && input.signal) || undefined;
  if(signal && signal.aborted){
    throw new DOMException("Metadata request was aborted.","AbortError");
  }
  const canonicalUrl =
    "https://huggingface.co/onnx-community/whisper-tiny/resolve/" +
    RDT_TINY_METADATA_REVISION + "/" + filename;
  let retryDetail = "canonical retry returned no response";
  try{
    const retryResponse = await RDT_FETCH_BEFORE_TINY_METADATA_GUARD(
      canonicalUrl,
      {
        method:"GET",
        mode:"cors",
        credentials:"omit",
        cache:"no-store",
        redirect:"follow",
        signal
      }
    );
    const retryCheck = await rdtVerifyPinnedTinyMetadataResponse(
      retryResponse,filename,pin
    );
    if(retryCheck.ok){
      console.warn(
        "[RDT worker] recovered pinned Whisper Tiny metadata",
        filename,
        retryCheck.detail
      );
      return retryResponse;
    }
    retryDetail = retryCheck.detail;
  }catch(error){
    retryDetail = "canonical retry error: " +
      String(error && error.message || error).slice(0,180);
  }

  throw new Error(
    "Pinned Whisper Tiny metadata verification failed for " + filename +
    ". Expected " + pin.bytes + " bytes and SHA-256 " + pin.sha256 +
    ". Original response: " + primaryDetail +
    ". Canonical retry: " + retryDetail
  );
}

globalThis.fetch = rdtFetchPinnedTinyMetadata;
// End RDT pinned metadata response guard.

async function rdtRepairPinnedTinyMetadataCache(modelId,revision){
  if(
    String(modelId || "").toLowerCase() !== "onnx-community/whisper-tiny" ||
    String(revision || "") !== RDT_TINY_METADATA_REVISION
  ) return;
  if(typeof caches === "undefined" || !caches ||
     typeof caches.open !== "function") return;

  try{
    const cache = await caches.open("transformers-cache");
    const keys = await cache.keys();
    for(const request of keys){
      const metadata = rdtTinyMetadataRequest(request);
      if(!metadata) continue;
      const response = await cache.match(request);
      if(!response) continue;
      const check = await rdtVerifyPinnedTinyMetadataResponse(
        response,metadata.filename,metadata.pin
      );
      if(!check.ok){
        const deleted = await cache.delete(request);
        console.warn(
          "[RDT worker] removed invalid pinned metadata cache entry",
          metadata.filename,
          "deleted=",!!deleted,
          "reason=",check.detail
        );
      }
    }
  }catch(error){
    console.warn(
      "[RDT worker] targeted metadata cache inspection unavailable:",
      String(error && error.message || error).slice(0,180)
    );
  }
}



console.info("[RDT worker] version", WORKER_VERSION);

let transcriber    = null;

let currentModelId = null;

let currentDevice  = null;
let rdtPipelineDisposalFailure = null;

let lastLoad       = null;

// Structured, privacy-conscious diagnostic state. Never retain audio samples,
// decoded audio buffers, transcript text, authentication values, or complete URLs.
let rdtActiveOperation = null;
let rdtLastOperation = null;
let rdtLastFailure = null;
let rdtLastProgress = null;
let rdtModelCacheSummary = null;
let rdtObservedRuntimeError = null;
let rdtObservedModelInputs = null;

// Transformers.js already writes useful ONNX errors and tensor summaries to the
// worker console. Capture a metadata-only mirror so the developer report can join
// that evidence to the worker stage without retaining tensor data or transcript text.
function rdtSummarizeModelInputs(inputs) {
  try {
    if (!inputs || typeof inputs !== "object") return null;
    return Object.entries(inputs).slice(0, 80).map(([name, value]) => {
      if (!value || typeof value !== "object") return { name: String(name).slice(0, 120), valueType: typeof value };
      let dims = null;
      try { if (Array.isArray(value.dims)) dims = value.dims.slice(0, 8).map(n => Number(n)); } catch {}
      let dataType = null;
      let dataLength = null;
      try {
        const data = value.data;
        if (data && data.constructor && typeof data.length === "number") {
          dataType = String(data.constructor.name).slice(0, 80);
          dataLength = Number.isFinite(Number(data.length)) ? Number(data.length) : null;
        }
      } catch {}
      return {
        name: String(name).slice(0, 120),
        containerType: value.constructor && value.constructor.name ? String(value.constructor.name).slice(0, 80) : "object",
        tensorType: typeof value.type === "string" ? value.type : null,
        dims,
        size: Number.isFinite(Number(value.size)) ? Number(value.size) : null,
        location: typeof value.location === "string" ? value.location : null,
        dataType,
        dataLength
      };
    });
  } catch { return null; }
}

const rdtOriginalConsoleError = typeof console !== "undefined" && typeof console.error === "function" ? console.error.bind(console) : null;
try {
  if (rdtOriginalConsoleError) console.error = (...args) => {
    try {
      const headline = args.length && (typeof args[0] === "string" ? args[0] : String(args[0]));
      if (/An error occurred during model execution/i.test(headline || "")) {
        rdtObservedRuntimeError = { at: new Date().toISOString(), message: rdtSanitizeWorkerErrorText(headline, 360) };
      }
      if (/Inputs given to model/i.test(headline || "")) {
        rdtObservedModelInputs = { at: new Date().toISOString(), inputs: rdtSummarizeModelInputs(args[1]) };
      }
    } catch {}
    return rdtOriginalConsoleError(...args);
  };
} catch {}

function rdtFinishOperationStage(operation, endedAtMs, nextStage) {
  if (!operation || !operation.stage) return;
  const startedAtMs = Number(operation.stageStartedAtMs || Date.parse(operation.stageAt) || endedAtMs);
  const durationMs = Math.max(0, Number(endedAtMs) - startedAtMs);
  if (!Array.isArray(operation.stageTimings)) operation.stageTimings = [];
  if (durationMs > 0 && Number.isFinite(durationMs)) {
    operation.stageTimings.push({
      stage: String(operation.stage).slice(0, 100),
      durationMs,
      stageContext: operation.stageContext ? {
        ...operation.stageContext,
        adapter: operation.stageContext.adapter ? { ...operation.stageContext.adapter } : null
      } : null,
      stageOutcome: String(operation.stage) === "session-initializing"
        ? (String(nextStage || "") === "session-created" ? "succeeded" : "incomplete")
        : null,
      startedAt: operation.stageAt || null,
      endedAt: new Date(endedAtMs).toISOString()
    });
    if (operation.stageTimings.length > 64) operation.stageTimings.shift();
  }
  operation.stageStartedAtMs = Number(endedAtMs);
}

const rdtOperationsWithDiagnosticStage = new WeakSet();
function rdtAdvanceOperationStage(operation, stage, atMs) {
  if (!operation) return;
  const nextStage = String(stage || "unknown");
  const now = Number.isFinite(Number(atMs)) ? Number(atMs) : Date.now();
  const previousStage = String(operation.stage || "");
  const stageChanged = previousStage !== nextStage;
  const firstObservation = !rdtOperationsWithDiagnosticStage.has(operation);
  if (stageChanged) {
    rdtFinishOperationStage(operation, now, nextStage);
    operation.stage = nextStage;
    operation.stageAt = new Date(now).toISOString();
    operation.stageStartedAtMs = now;
  }
  operation.lastProgressAt = now;
  if (stageChanged || firstObservation) {
    rdtOperationsWithDiagnosticStage.add(operation);
    rdtPostWorkerBootstrapDiagnostic(
      "operation-stage",
      firstObservation ? "start" : "transition",
      {
        asset: nextStage,
        code: stageChanged && previousStage ? previousStage : null
      }
    );
  }
}

function rdtSetOperationStage(stage, details) {
  if (!rdtActiveOperation) return;
  rdtAdvanceOperationStage(rdtActiveOperation, stage, Date.now());
  if (details && typeof details === "object") {
    // Only allow explicitly supplied scalar operational metadata.
    for (const [key, value] of Object.entries(details)) {
      if (value === null || ["string", "number", "boolean"].includes(typeof value)) {
        rdtActiveOperation.details[key] = value;
      }
    }
  }
  rdtActiveOperation.stageContext = rdtBuildOperationStageContext(rdtActiveOperation);
}

function rdtBuildOperationStageContext(operation) {
  const details = operation && operation.details && typeof operation.details === "object"
    ? operation.details : {};
  const effectiveDevice = String(details.effectiveDevice || "");
  const usesWebGPU = effectiveDevice === "webgpu";
  const adapter = usesWebGPU && rdtWebGPUAdapterInfo ? rdtWebGPUAdapterInfo : {};
  return {
    requestedDevice: String(details.requestedDevice || ""),
    effectiveDevice,
    variant: details.variant === null || details.variant === undefined
      ? "none" : String(details.variant),
    runtimeKind: String(details.runtimeKind || ""),
    wasmExecutionProfile: String(details.wasmExecutionProfile || ""),
    wasmSessionOptionsProfile: String(details.wasmSessionOptionsProfile || ""),
    webgpuPowerPreference: usesWebGPU
      ? String(details.webgpuPowerPreference || rdtWebGPUSelectedPowerPreference || "")
      : "not-applicable",
    adapter: usesWebGPU ? {
      vendor: String(adapter.vendor || ""),
      device: String(adapter.device || ""),
      architecture: String(adapter.architecture || ""),
      isFallbackAdapter: typeof adapter.isFallbackAdapter === "boolean"
        ? adapter.isFallbackAdapter : null,
      shaderF16: typeof adapter.shaderF16 === "boolean" ? adapter.shaderF16 : null
    } : {
      vendor: "not-applicable",
      device: "not-applicable",
      architecture: "not-applicable",
      isFallbackAdapter: "not-applicable",
      shaderF16: "not-applicable"
    }
  };
}


function rdtSafeOperationModelFile(value) {
  const candidate = typeof value === "string"
    ? value : value && (value.path || value.file || value.name);
  const raw = String(candidate || "")
    .split(String.fromCharCode(92)).join("/");
  return /^(?:onnx\/[A-Za-z0-9._/-]{1,180}|(?:config|tokenizer|tokenizer_config|preprocessor_config)\.json)$/i.test(raw)
    ? raw : null;
}

function rdtRecordOperationFileEvidence(record) {
  const operation = rdtActiveOperation;
  if (!operation || !record || typeof record !== "object") return;
  const file = rdtSafeOperationModelFile(record.file);
  if (!file) return;
  if (!Array.isArray(operation.fileEvidence)) operation.fileEvidence = [];
  let item = operation.fileEvidence.find(entry => entry.file === file);
  if (!item) {
    item = { file, events: 0 };
    operation.fileEvidence.push(item);
  }
  item.events = Math.min(100000, (Number(item.events) || 0) + 1);
  item.updatedAt = new Date().toISOString();
  for (const key of ["phase", "source", "cacheState", "outcome"]) {
    if (typeof record[key] === "string") item[key] = record[key].slice(0, 80);
  }
  for (const key of ["loadedBytes", "totalBytes", "elapsedMs", "httpStatus",
                     "requestAttempt", "retryDelayMs"]) {
    const value = Number(record[key]);
    if (Number.isFinite(value) && value >= 0) item[key] = Math.round(value);
  }
  if (record.source === "network") {
    const bytes = Number(record.loadedBytes);
    if (Number.isFinite(bytes) && bytes >= 0) {
      item.networkBytes = Math.max(Number(item.networkBytes) || 0, Math.round(bytes));
    }
    if (record.complete === true) {
      item.networkComplete = true;
      item.outcome = "downloaded";
    }
  }
  if (typeof record.complete === "boolean") item.complete = record.complete;
  if (Array.isArray(record.fetchAttempts)) {
    item.fetchAttempts = record.fetchAttempts.slice(-2).map(attempt => ({
      attempt: Number(attempt.attempt) || 0,
      httpStatus: (typeof attempt.httpStatus === "number" && Number.isInteger(attempt.httpStatus) &&
        attempt.httpStatus >= 0 && attempt.httpStatus <= 999) ? attempt.httpStatus : null,
      retryScheduled: attempt.retryScheduled === true,
      retryAfterPresent: attempt.retryAfterPresent === true,
      retryDelayMs: Number(attempt.retryDelayMs) || 0,
      elapsedMs: Number(attempt.elapsedMs) || 0,
      errorName: attempt.errorName ? rdtSafeFetchErrorName(attempt.errorName) : "",
      failureStage: ["request-construction","native-fetch","response-processing","late-response"]
        .includes(attempt.failureStage) ? attempt.failureStage : "",
      rejectedBeforeResponse: attempt.rejectedBeforeResponse === true,
      timedOut: attempt.timedOut === true,
      aborted: attempt.aborted === true
    }));
  }
  if (operation.fileEvidence.length > 48) operation.fileEvidence.shift();
}

function rdtBeginOperation(id, type, payload) {
  if (type === "diagnostics") return;
  rdtModelProgressDiagnosticState = { key: "", atMs: null };
  const now = Date.now();
  const safePayload = payload && typeof payload === "object" ? payload : {};
  rdtActiveOperation = {
    id: String(id || ""),
    type: String(type || "unknown"),
    status: "running",
    stage: type === "load" ? "load-request-received" : type === "run" ? "run-request-received" : "request-received",
    startedAt: new Date(now).toISOString(),
    startedAtMs: now,
    stageAt: new Date(now).toISOString(),
    stageStartedAtMs: now,
    lastProgressAt: now,
    stageTimings: [],
    fileEvidence: [],
    details: {}
  };
  if (type === "load") {
    rdtSetOperationStage("load-request-received", {
      modelId: safePayload.modelId || null,
      requestedDevice: safePayload.device || "webgpu",
      variant: safePayload.variant || null,
      revision: safePayload.revision || null,
      expectedFileCount: Array.isArray(safePayload.expected) ? safePayload.expected.length : null,
      cacheOnly: safePayload.cacheOnly === true,
      loadAttemptId: Number(safePayload.__rdtLoadAttemptId) || null,
      historyAttemptId: String(safePayload.__rdtHistoryAttemptId || '').slice(0, 80),
      workerGeneration: Number(safePayload.__rdtWorkerGeneration) || 0,
      workerRequestId: String(id || '').slice(0, 100)
    });
    const expected = Array.isArray(safePayload.expected)
      ? safePayload.expected.slice(0, 48) : [];
    for (const entry of expected) {
      rdtRecordOperationFileEvidence({
        file:entry, phase:"expected", cacheState:"expected"
      });
    }
  } else if (type === "run") {
    const audio = safePayload.audio;
    rdtSetOperationStage("run-request-received", {
      selectedLanguage: typeof safePayload.language === "string" ? safePayload.language : "auto",
      audioInputType: audio && audio.constructor ? audio.constructor.name : typeof audio,
      audioSampleCount: audio && Number.isFinite(audio.length) ? Number(audio.length) : null
    });
  }
  rdtLastProgress = null;
}

function rdtCompleteOperation(id, status) {
  if (!rdtActiveOperation || rdtActiveOperation.id !== String(id || "")) return;
  const now = Date.now();
  rdtFinishOperationStage(rdtActiveOperation, now);
  rdtActiveOperation.status = String(status || "complete");
  rdtActiveOperation.completedAt = new Date(now).toISOString();
  rdtActiveOperation.elapsedMs = Math.max(0, now - Number(rdtActiveOperation.startedAtMs || now));
  delete rdtActiveOperation.startedAtMs;
  delete rdtActiveOperation.stageStartedAtMs;
  rdtLastOperation = {
    ...rdtActiveOperation,
    stageTimings: (rdtActiveOperation.stageTimings || []).map(item => ({ ...item })),
    details: { ...(rdtActiveOperation.details || {}) }
  };
  try {
    const d = rdtLastOperation.details || {};
    rdtOperationHistory.push({
      ...rdtLastOperation,
      stageTimings: (rdtLastOperation.stageTimings || []).map(item => ({ ...item })),
      details: { ...(rdtLastOperation.details || {}) },
      fileEvidence: (rdtLastOperation.fileEvidence || []).map(item => ({
        ...item,
        fetchAttempts: Array.isArray(item.fetchAttempts)
          ? item.fetchAttempts.map(attempt => ({ ...attempt })) : []
      }))
    });
    if (rdtOperationHistory.length > 10) rdtOperationHistory.shift();
  } catch (_) {}
  rdtActiveOperation = null;
}
const rdtOperationHistory = [];

function rdtWasmSimdSupported() {
  try {
    if (typeof WebAssembly === "undefined" || typeof WebAssembly.validate !== "function") return null;
    // Valid minimal SIMD module (v128.const / drop).
    return WebAssembly.validate(new Uint8Array([
      0x00,0x61,0x73,0x6d,0x01,0x00,0x00,0x00,
      0x01,0x04,0x01,0x60,0x00,0x00,
      0x03,0x02,0x01,0x00,
      0x0a,0x09,0x01,0x07,0x00,0x41,0x00,0xfd,0x0f,0x1a,0x0b
    ]));
  } catch { return null; }
}

function rdtSafeErrorDetails(err, depth = 0) {
  const type = err === null ? "null" : typeof err;
  const rawMessage = String(err && err.message !== undefined ? err.message : err);
  const safeMessage = rdtSanitizeWorkerErrorText(rawMessage, 360);
  const out = {
    type,
    message: safeMessage === null ? "Worker operation failed" : safeMessage
  };
  if (err && typeof err === "object") {
    out.stackIncluded = false;
    if (err.name != null) {
      const safeName = rdtSanitizeWorkerErrorText(String(err.name), 120);
      if (safeName !== null) out.name = safeName;
    }
    if (/^\d+$/.test(rawMessage)) {
      const n = Number(rawMessage);
      out.numericValue = Number.isSafeInteger(n) ? n : null;
      out.numericHex = Number.isSafeInteger(n) && n <= 0xffffffff ? "0x" + (n >>> 0).toString(16) : null;
    }
    for (const key of ["code", "errno", "status", "statusCode", "causeCode"]) {
      try {
        const value = err[key];
        if (value !== undefined && ["string", "number", "boolean"].includes(typeof value)) {
          out[key] = typeof value === "string"
            ? (rdtSanitizeWorkerErrorText(value, 120) || "[redacted]")
            : value;
        }
      } catch {}
    }
    if (depth < 2 && err.cause !== undefined && err.cause !== err) {
      out.cause = rdtSafeErrorDetails(err.cause, depth + 1);
    }
  } else if (type === "number") {
    out.numericValue = err;
    out.numericHex = Number.isFinite(err) && Number.isInteger(err) ? "0x" + (err >>> 0).toString(16) : null;
  } else if (type === "string" && /^\d+$/.test(err)) {
    const n = Number(err);
    out.numericValue = Number.isSafeInteger(n) ? n : null;
    out.numericHex = Number.isSafeInteger(n) && n <= 0xffffffff ? "0x" + (n >>> 0).toString(16) : null;
  }
  return out;
}


function rdtCloneOperationForDiagnostics(operation) {
  if (!operation) return null;
  return {
    ...operation,
    details: { ...(operation.details || {}) },
    stageTimings: (operation.stageTimings || []).map(item => ({ ...item })),
    fileEvidence: (operation.fileEvidence || []).map(item => ({
      ...item,
      fetchAttempts: Array.isArray(item.fetchAttempts)
        ? item.fetchAttempts.map(attempt => ({ ...attempt })) : []
    }))
  };
}

function rdtDiagnosticSnapshot(includeFailure = true) {
  const nav = typeof navigator !== "undefined" ? navigator : null;
  const active = rdtCloneOperationForDiagnostics(rdtActiveOperation);
  const last = rdtCloneOperationForDiagnostics(rdtLastOperation);
  return {
    schema: "rdt-easywhisper-worker-diagnostic-v1",
    capturedAt: new Date().toISOString(),
    workerVersion: WORKER_VERSION,
    runtime: rdtRuntimeDiagnosticInfo(),
    environment: {
      userAgent: nav && nav.userAgent ? String(nav.userAgent).slice(0, 500) : null,
      platform: nav && nav.platform ? String(nav.platform).slice(0, 120) : null,
      language: nav && nav.language ? String(nav.language).slice(0, 40) : null,
      deviceMemoryGiB: nav && Number.isFinite(Number(nav.deviceMemory)) ? Number(nav.deviceMemory) : null,
      hardwareConcurrency: nav && Number.isFinite(Number(nav.hardwareConcurrency)) ? Number(nav.hardwareConcurrency) : null,
      isSecureContext: typeof self.isSecureContext === "boolean" ? self.isSecureContext : null,
      crossOriginIsolated: typeof self.crossOriginIsolated === "boolean" ? self.crossOriginIsolated : null,
      sharedArrayBufferAvailable: typeof SharedArrayBuffer !== "undefined",
      wasmSIMD: rdtWasmSimdSupported(),
      architectureHint: rdtBrowserArchitectureHint(),
      nativeAndroidABIAvailableToBrowser: false,
      runtimeKind: rdtActiveRuntimeKind,
      webgpuApiAvailable: !!(nav && nav.gpu),
      wasmNumThreads: RDT_WASM_THREAD_PLAN.numThreads,
      wasmThreadReason: RDT_WASM_THREAD_PLAN.reason,
      webgpuAdapterProbe: webGPUAdapterAvailability === null ? "not-attempted" : (webGPUAdapterAvailability ? "available" : "no-usable-adapter"),
      webgpuAdapterProbeReason: webGPUAdapterProbeReason,
      cacheStorageAvailable: typeof caches !== "undefined"
    },
    model: {
      loadedModelId: currentModelId,
      effectiveDevice: currentDevice,
      lastLoad: lastLoad ? {
        modelId: lastLoad.modelId || null,
        revision: lastLoad.revision || null,
        requestedDevice: lastLoad.requestedDevice || lastLoad.device || null,
        effectiveDevice: lastLoad.effectiveDevice || lastLoad.device || null,
        variant: lastLoad.variant || null,
        dtype: lastLoad.dtype || null,
        wasmExecutionProfile: lastLoad.wasmExecutionProfile || rdtCurrentWasmExecutionProfile,
        webgpuPowerPreference: lastLoad.webgpuPowerPreference || null,
        gpuSelectionStrategy: lastLoad.gpuSelectionStrategy || "high-performance-then-low-power-then-wasm",
        runtimeKind: lastLoad.runtimeKind || null,
        transformersPackage: lastLoad.transformersPackage || null,
        onnxRuntimePackage: lastLoad.onnxRuntimePackage || null,
        runtimeSelectionReason: lastLoad.runtimeSelectionReason || null,
        wasmSIMDSupported: typeof lastLoad.wasmSIMDSupported === "boolean" ? lastLoad.wasmSIMDSupported : null
      } : null,
      cache: rdtModelCacheSummary ? { ...rdtModelCacheSummary } : null,
      wasmPreferredRevisionCount: wasmPreferredModels.size,
      wasmExecutionProfile: rdtCurrentWasmExecutionProfile,
      webgpuSelectionStrategy: "high-performance-then-low-power-then-wasm",
      runtimeKind: rdtActiveRuntimeKind,
      transformersPackage: rdtRuntimeDiagnosticInfo().transformersPackage,
      onnxRuntimePackage: rdtRuntimeDiagnosticInfo().onnxRuntimePackage,
      runtimeSelectionReason: rdtActiveRuntimeSelectionReason,
      architectureHint: rdtBrowserArchitectureHint(),
      nativeAndroidABIAvailableToBrowser: false,
      webgpuPowerPreference: rdtWebGPUSelectedPowerPreference,
      webgpuAdapterInfo: rdtWebGPUAdapterInfo ? { ...rdtWebGPUAdapterInfo } : null,
      webgpuAdapterAttempts: rdtWebGPUAdapterAttempts.map(a => ({ ...a })),
      webgpuFailedPreferences: Array.from(rdtWebGPUFailedPreferences)
    },
    runtimeCapture: {
      lastObservedExecutionError: rdtObservedRuntimeError,
      lastObservedModelInputSignatures: rdtObservedModelInputs,
      browserCacheCoordination: { ...rdtCacheCoordinationInfo, lastAction: rdtCacheCoordinationInfo.lastAction ? { ...rdtCacheCoordinationInfo.lastAction } : null },
      onnxArtifactCacheCheck: rdtLastOnnxArtifactCacheCheck ? JSON.parse(JSON.stringify(rdtLastOnnxArtifactCacheCheck)) : null,
      postLoadCacheVerification: rdtLastModelArtifactVerification ? JSON.parse(JSON.stringify(rdtLastModelArtifactVerification)) : null
    },
    operation: active || last,
    activeOperation: active,
    lastOperation: last,
    operationHistory: rdtOperationHistory.map(rdtCloneOperationForDiagnostics).slice(),
    lastProgress: rdtLastProgress ? { ...rdtLastProgress } : null,
    lastFailure: includeFailure && rdtLastFailure ? rdtLastFailure : null
  };
}

function rdtRecordFailure(err, id, type) {
  const diagnosticId = "EW-" + Date.now().toString(36).toUpperCase() + "-" + Math.random().toString(36).slice(2, 7).toUpperCase();
  const diag = {
    diagnosticId,
    operationId: String(id || ""),
    failedRequestType: String(type || "unknown"),
    ...rdtDiagnosticSnapshot(false),
    error: rdtSafeErrorDetails(err)
  };
  rdtLastFailure = diag;
  console.error("[RDT worker] structured diagnostic", diag);
  return diag;
}

// A real WebGPU exception switches this model revision to WASM for this worker
// session. The next page/worker session can retry WebGPU; warnings alone never
// change this set because ONNX Runtime may legitimately place some ops on CPU.
const wasmPreferredModels = new Set();
// Tiny revisions on affected legacy Android devices are assigned the conservative profile
// before the first pipeline is built. Runtime-discovered faults are remembered as well, so
// the worker never repeatedly builds a second heavy pipeline after a failed run.
const rdtWasmCompatibilityPreferredModels = new Set();
let rdtCurrentWasmExecutionProfile = "not-wasm";
// WebGPU preference order: high-performance first (normally the browser's discrete/high-throughput choice),
// then low-power (often an integrated GPU), and only then WASM/CPU. WebGPU does not expose a standard API to
// enumerate every physical adapter, so these are browser selection profiles, not a list of every discrete GPU.
let webGPUAdapterAvailability = null;
let webGPUAdapterProbeReason = "not-attempted-yet";
let rdtWebGPUSelectedPowerPreference = null;
let rdtWebGPUAdapterInfo = null;
const rdtWebGPUAdapterAttempts = [];
const rdtWebGPUAttemptedPreferences = new Set();
const rdtWebGPUFailedPreferences = new Set();
let rdtLastWebGPUFallbackError = null;
const RDT_WEBGPU_PROBE_TIMEOUT_MS = 4500;
async function rdtAwaitGPUResult(promise, label, destroyLateValue=false) {
  let timer = null;
  let timedOut = false;
  const work = Promise.resolve(promise).then(value => {
    if (timedOut && destroyLateValue && value && typeof value.destroy === "function") {
      try { value.destroy(); } catch {}
    }
    return value;
  });
  const timeout = new Promise((_, reject) => {
    timer = setTimeout(() => {
      timedOut = true;
      reject(new Error(label + " timed out"));
    }, RDT_WEBGPU_PROBE_TIMEOUT_MS);
  });
  try { return await Promise.race([work, timeout]); }
  finally { if (timer !== null) clearTimeout(timer); }
}
function rdtSafeGPUAdapterInfo(adapter) {
  let info = null;
  try { info = adapter && adapter.info ? adapter.info : null; } catch {}
  const safeText = value => typeof value === "string" && value.trim() ? value.trim().slice(0, 100) : null;
  let fallback = null;
  try { if (typeof adapter.isFallbackAdapter === "boolean") fallback = adapter.isFallbackAdapter; } catch {}
  if (fallback === null) { try { if (info && typeof info.isFallbackAdapter === "boolean") fallback = info.isFallbackAdapter; } catch {} }
  return {
    vendor: safeText(info && info.vendor),
    architecture: safeText(info && info.architecture),
    device: safeText(info && info.device),
    description: safeText(info && info.description),
    isFallbackAdapter: fallback,
    shaderF16: (() => { try { return !!(adapter.features && adapter.features.has("shader-f16")); } catch { return null; } })(),
    limits: (() => { try { const l = adapter.limits || {}; return { maxBufferSize: l.maxBufferSize || null, maxStorageBufferBindingSize: l.maxStorageBufferBindingSize || null }; } catch { return null; } })()
  };
}
function rdtGpuAttemptSummary(preference, outcome, details = {}) {
  const summary = { at: new Date().toISOString(), powerPreference: preference, outcome: String(outcome).slice(0, 80) };
  if (details && details.reason) summary.reason = String(details.reason).slice(0, 140);
  if (details && details.adapterInfo) summary.adapterInfo = { ...details.adapterInfo };
  return summary;
}
async function rdtSelectWebGPUAdapter(powerPreference) {
  const preference = powerPreference === "low-power" ? "low-power" : "high-performance";
  const onnxEnv = env && env.backends && env.backends.onnx;
  const onnxWebGPU = onnxEnv && onnxEnv.webgpu;
  if (rdtWebGPUSelectedPowerPreference === preference && !rdtWebGPUFailedPreferences.has(preference) && onnxWebGPU && onnxWebGPU.adapter) {
    return true;
  }
  if (rdtWebGPUAttemptedPreferences.has(preference)) return false;
  rdtWebGPUAttemptedPreferences.add(preference);
  if (typeof navigator === "undefined" || !navigator.gpu || typeof navigator.gpu.requestAdapter !== "function") {
    rdtWebGPUAdapterAttempts.push(rdtGpuAttemptSummary(preference, "unavailable", { reason: "webgpu-api-unavailable" }));
    webGPUAdapterProbeReason = "webgpu-api-unavailable";
    return false;
  }
  let adapter = null;
  try {
    adapter = await rdtAwaitGPUResult(navigator.gpu.requestAdapter({ powerPreference: preference }), "WebGPU " + preference + " adapter request");
  } catch (err) {
    const reason = /timed out/i.test(String(err && err.message || err)) ? "adapter-request-timeout" : "adapter-request-error";
    rdtWebGPUAdapterAttempts.push(rdtGpuAttemptSummary(preference, "unavailable", { reason }));
    webGPUAdapterProbeReason = reason;
    return false;
  }
  if (!adapter) {
    rdtWebGPUAdapterAttempts.push(rdtGpuAttemptSummary(preference, "unavailable", { reason: "adapter-not-available" }));
    webGPUAdapterProbeReason = "adapter-not-available";
    return false;
  }
  const adapterInfo = rdtSafeGPUAdapterInfo(adapter);
  if (adapterInfo.isFallbackAdapter === true) {
    // Do not select a known software/fallback adapter ahead of the other hardware preference.
    rdtWebGPUAdapterAttempts.push(rdtGpuAttemptSummary(preference, "software-fallback-skipped", { reason: "known-fallback-adapter", adapterInfo }));
    webGPUAdapterProbeReason = "known-fallback-adapter";
    return false;
  }
  if (typeof adapter.requestDevice !== "function") {
    rdtWebGPUAdapterAttempts.push(rdtGpuAttemptSummary(preference, "unavailable", { reason: "adapter-cannot-request-device", adapterInfo }));
    webGPUAdapterProbeReason = "adapter-cannot-request-device";
    return false;
  }
  try {
    if (!onnxEnv || typeof onnxEnv !== "object") throw new Error("onnx-webgpu-config-unavailable");
    // ONNX Runtime Web 1.22 supports binding the exact adapter before the first WebGPU session.
    // This avoids probing one adapter and then letting the runtime silently choose another.
    if (!onnxEnv.webgpu || typeof onnxEnv.webgpu !== "object") onnxEnv.webgpu = {};
    onnxEnv.webgpu.powerPreference = preference;
    onnxEnv.webgpu.adapter = adapter;
    if (onnxEnv.webgpu.adapter !== adapter) throw new Error("adapter-binding-failed");
  } catch (err) {
    const reason = String(err && err.message || err || "onnx-webgpu-config-unavailable").slice(0, 140);
    rdtWebGPUAdapterAttempts.push(rdtGpuAttemptSummary(preference, "binding-failed", { reason, adapterInfo }));
    webGPUAdapterProbeReason = "onnx-webgpu-adapter-binding-failed";
    return false;
  }
  rdtWebGPUSelectedPowerPreference = preference;
  rdtWebGPUAdapterInfo = adapterInfo;
  webGPUAdapterAvailability = true;
  webGPUAdapterProbeReason = preference === "high-performance" ? "selected-high-performance-adapter" : "selected-low-power-adapter";
  rdtWebGPUAdapterAttempts.push(rdtGpuAttemptSummary(preference, "selected", { adapterInfo }));
  return true;
}
async function rdtHasUsableWebGPUAdapter() {
  if (rdtWebGPUSelectedPowerPreference && !rdtWebGPUFailedPreferences.has(rdtWebGPUSelectedPowerPreference)) return true;
  if (await rdtSelectWebGPUAdapter("high-performance")) return true;
  if (await rdtSelectWebGPUAdapter("low-power")) return true;
  webGPUAdapterAvailability = false;
  webGPUAdapterProbeReason = "no-usable-adapter-after-high-performance-and-low-power";
  return false;
}
function modelRevisionKey(modelId, revision) { return String(modelId || "") + "@" + String(revision || ""); }

function rdtIsRemoteFetchFailure(err) {
  const s = String(err && err.message || err || "");
  return /failed to fetch|networkerror|network request failed|fetch failed|load failed|cors policy|access-control-allow-origin|net::err_|model relay returned HTTP (?:403|404)|HTTP 40[0-9]|HTTP 5[0-9]{2}/i.test(s);
}
function rdtIsMemoryPressureFailure(err) {
  const s = String(err && err.message || err || "");
  return /out of memory|memory allocation|allocation failed|could not allocate|memory limit|arraybuffer allocation/i.test(s);
}


function rdtIsArm32AndroidTinyWasmDevice(modelId) {
  const nav = typeof navigator !== "undefined" ? navigator : null;
  if (!nav) return false;
  const ua = String(nav.userAgent || "");
  const platform = String(nav.platform || "");
  const arch = platform + " " + ua;
  const android = /Android\s+(?:[0-9]|1[0-2])(?:[.;\s)]|$)/i.test(ua);
  const armv7 = /armv7l|armeabi-v7a/i.test(arch) && !/arm64|aarch64/i.test(arch);
  const tiny = /(?:^|\/)whisper-tiny(?:$|-)/i.test(String(modelId || ""));
  return !!(tiny && android && armv7);
}

function rdtIsLegacyArmAndroidTinyWasmDevice(modelId) {
  const nav = typeof navigator !== "undefined" ? navigator : null;
  if (!nav || !rdtIsArm32AndroidTinyWasmDevice(modelId)) return false;
  const memoryGiB = Number(nav.deviceMemory);
  // RDT_ARM32_TINY_ROUTE_V56: COI/SAB availability does not exclude low-memory ARM32 Tiny.
  // Use the existing legacy runtime and pinned uint8 pair for this narrowly matched profile.
  return !!(memoryGiB > 0 && memoryGiB <= 2);
}

function rdtIsLegacyArmAndroidTinyWasmFault(modelId, err) {
  if (!rdtIsArm32AndroidTinyWasmDevice(modelId)) return false;
  const errorText = String(err && err.message !== undefined ? err.message : err);
  const rawWasmFault = (typeof err === "number" && Number.isFinite(err)) ||
    (typeof WebAssembly !== "undefined" && typeof WebAssembly.RuntimeError === "function" && err instanceof WebAssembly.RuntimeError) ||
    /memory access out of bounds|wasm.*(?:trap|abort|unreachable)/i.test(errorText) ||
    /an error occurred during model execution:\s*[\"']?\d+[\"']?/i.test(errorText);
  return !!rawWasmFault;
}
function rdtShouldUseAndroidTinyUint8(modelId) {
  const nav = typeof navigator !== "undefined" ? navigator : null;
  if (!nav || !/Android/i.test(String(nav.userAgent || ""))) return false;
  if (!/^onnx-community\/whisper-tiny$/i.test(String(modelId || ""))) return false;
  // The reported Firefox profile cannot create a Q8 session without SIMD.
  // The LG ARM32/2-GiB profile has SIMD but fails during Q8 inference; use the
  // pinned INT8 pair only for that specific low-memory Android architecture.
  return rdtWasmSimdSupported() !== true || rdtIsLegacyArmAndroidTinyWasmDevice(modelId);
}

function pickDtype(device, modelId, variant) {

  // INT8 is scoped to affected Android Tiny/WASM profiles. Modern Android Tiny
  // and other WASM models retain Q8; non-Android Tiny keeps its existing FP32
  // selection so this targeted fix does not change Apple/Windows behavior.
  // WebGPU precision choices below are intentionally unchanged.
  if (device !== "webgpu") {
    if (device === "wasm" && rdtShouldUseAndroidTinyUint8(modelId)) return "uint8";
    if (device === "wasm" && /^onnx-community\/whisper-tiny$/i.test(String(modelId || "")) && !(typeof navigator !== "undefined" && /Android/i.test(String(navigator.userAgent || "")))) return "fp32";
    return "q8";
  }

  // Use the q4 Tiny files present in the pinned manifest. q4f16 is not published
  // at this revision; requesting those paths caused a model-relay HTTP 404.

  if (variant === "mobile-lite" && /(?:^|\/)whisper-(?:tiny(?:$|-)|base$|small$)/i.test(modelId || "")) {

    return { encoder_model: "q4", decoder_model_merged: "q4" };

  }

  if (variant === "mobile-standard" && /(?:^|\/)whisper-tiny(?:$|-)/i.test(modelId || "")) {

    return { encoder_model: "fp16", decoder_model_merged: "q4" };

  }

  if (/whisper-large-v3-turbo/i.test(modelId || "")) {

    return { encoder_model: "fp16", decoder_model_merged: "q4" };

  }

  return { encoder_model: "fp32", decoder_model_merged: "q4" };

}

function sessionOptionsForDevice(device, wasmExecutionProfile = "standard") {
  // Only surface ONNX Runtime errors (placement notices are expected and harmless).
  const base = sessionOptionsForDeviceInner(device, wasmExecutionProfile);
  return { ...base, logSeverityLevel: 3 };
}
function sessionOptionsForDeviceInner(device, wasmExecutionProfile = "standard") {

  if (device === "wasm") {

    return {

      enableMemPattern: false,

      enableCpuMemArena: false,

      executionMode: "sequential",

      // Older 32-bit Android WASM runtimes get one retry at BASIC optimization
      // if the normal profile throws a raw WASM numeric/runtime failure.
      graphOptimizationLevel: wasmExecutionProfile === "legacy-android-basic" ? "basic" : "all"

    };

  }

  return { enableMemPattern: false };

}

function rdtAssertPipelineDisposalHealthy() {
  if (rdtPipelineDisposalFailure) {
    throw new Error("active-onnx-pipeline-disposal-failed; worker restart required: " + rdtPipelineDisposalFailure);
  }
}

async function rdtDisposeActivePipelineForRetry() {
  rdtAssertPipelineDisposalHealthy();
  const activePipeline = transcriber;

  // Detach before disposal so this instance cannot be reused. A failed or
  // timed-out disposal permanently poisons this worker; only a fresh worker
  // can safely recover because the old session's state is no longer provable.
  transcriber = null;
  currentModelId = null;
  currentDevice = null;
  rdtCurrentWasmExecutionProfile = "not-wasm";

  if (!activePipeline) return;

  const disposer = typeof activePipeline.dispose === "function"
    ? () => activePipeline.dispose()
    : activePipeline.model && typeof activePipeline.model.dispose === "function"
      ? () => activePipeline.model.dispose()
      : null;

  if (!disposer) {
    rdtPipelineDisposalFailure = "active-onnx-pipeline-dispose-unavailable";
    throw new Error("active-onnx-pipeline-disposal-failed; worker restart required: " + rdtPipelineDisposalFailure);
  }

  let timer;
  try {
    await Promise.race([
      Promise.resolve().then(disposer),
      new Promise((_, reject) => {
        timer = setTimeout(
          () => reject(new Error("active-onnx-pipeline-dispose-timeout; refusing a second compatibility session")),
          5000
        );
      })
    ]);
  } catch (error) {
    rdtPipelineDisposalFailure = String(
      error && error.message !== undefined ? error.message : error
    ).slice(0, 220) || "active-onnx-pipeline-dispose-failed";
    throw new Error("active-onnx-pipeline-disposal-failed; worker restart required: " + rdtPipelineDisposalFailure);
  } finally {
    if (timer) clearTimeout(timer);
  }
}

async function buildPipeline(id, modelId, revision, device, variant, wasmExecutionProfile = "standard", runtimeOverride = null) {
  // RDT_ARM32_TINY_LEGACY_PROFILE_V55
  // Select the existing low-memory profile before the first inference.
  // Keep SIMD and the currently selected ORT runtime; change only the
  // execution/session profile for this specific legacy device + model.
  const rdtArm32TinyLegacyProfile =
    device === "wasm" &&
    typeof navigator !== "undefined" &&
    /Android/i.test(String(navigator.userAgent || "")) &&
    /(?:armv7l|armv7|aarch32|arm32)/i.test(
      String(navigator.platform || "") + " " +
      String(navigator.userAgent || "")
    ) &&
    /whisper-tiny/i.test(String(modelId || ""));

  if (rdtArm32TinyLegacyProfile) {
    wasmExecutionProfile = "legacy-android-basic";
    console.info(
      "[RDT worker] ARM32 Whisper Tiny selected legacy low-memory profile",
      {
        modelId: String(modelId || ""),
        device,
        wasmExecutionProfile,
        numThreads: 1
      }
    );
  }

  rdtAssertPipelineDisposalHealthy();

    rdtSetOperationStage("runtime-preparing", { modelId, effectiveDevice: device, variant: variant || null });
  reply({ id, type: "progress", phase: "runtime-preparing", effectiveDevice: device,
    note: "Preparing the inference runtime for the selected model." });
  await rdtPrepareRuntimeForDevice(device, runtimeOverride === "legacy-non-simd", runtimeOverride === "legacy-non-simd" ? "legacy-arm32-inference-compatibility-retry" : null, modelId);
  const legacyRuntime = rdtIsLegacyNonSimdRuntime();
  rdtSetOperationStage("runtime-prepared", { effectiveDevice: device, runtimeKind: rdtActiveRuntimeKind });
  const opts = {

    session_options: sessionOptionsForDevice(device, wasmExecutionProfile),

    progress_callback: (p) => {
      rdtPostModelProgressDiagnostic(p);
      reply({
        id,
        type: "progress",
        phase: p && p.status,
        file: p && p.file,
        loaded: p && p.loaded,
        total: p && p.total,
        progress: p && p.progress
      });
    }

  };

  if (legacyRuntime) {
    // Keep Whisper support from Transformers.js v3. dtypeSuffix and pickDtype select
    // the pinned INT8 pair only for affected Android Tiny/WASM profiles.
    // The older v2 fallback failed on this model with "Unsupported model type: whisper".
    opts.dtype = pickDtype("wasm", modelId, variant);
    opts.device = "wasm";
  } else {
    opts.dtype = pickDtype(device, modelId, variant);
    opts.device = device;
  }

  opts.revision = revision;
  if (lastLoad) {
    const runtimeInfo = rdtRuntimeDiagnosticInfo();
    lastLoad.runtimeKind = runtimeInfo.runtimeKind;
    lastLoad.transformersPackage = runtimeInfo.transformersPackage;
    lastLoad.onnxRuntimePackage = runtimeInfo.onnxRuntimePackage;
    lastLoad.runtimeSelectionReason = runtimeInfo.selectionReason;
    lastLoad.wasmSIMDSupported = runtimeInfo.wasmSIMDSupported;
    lastLoad.architectureHint = runtimeInfo.architectureHint;
    lastLoad.nativeAndroidABIAvailableToBrowser = false;
  }
  // On legacy WASM only, make sure each selected ONNX artifact that is absent
  // from Cache Storage is fully downloaded, size-checked, and committed under
  // its original Hugging Face cache key before ONNX Runtime opens a session.
  // This closes the missing-file/concurrent-download gap without re-reading or
  // re-downloading already-present files on every load. Modern GPU paths bypass it.
  if (legacyRuntime && device === "wasm") {
    rdtSetOperationStage("prefetch-model-files", { effectiveDevice: device, expectedFileCount: rdtActiveExpectedModelFiles.length });
    reply({ id, type: "progress", phase: "model-file-prefetch-started", effectiveDevice: device,
      note: "Checking and preparing the selected model files for this runtime." });
    await rdtEnsureLegacyWasmArtifactsCached(id, modelId, revision, variant, rdtActiveExpectedModelFiles);
    reply({ id, type: "progress", phase: "model-file-prefetch-complete", progress: 100,
      note: "Selected ONNX files were checked. Initializing the inference session; the model is not ready until this step succeeds." });
  }
  const sessionWasmExecutionProfile = device === "wasm"
    ? (legacyRuntime ? "legacy-non-simd" : String(wasmExecutionProfile || "standard"))
    : "not-wasm";
  const sessionWasmOptionsProfile = device === "wasm"
    ? String(wasmExecutionProfile || "standard")
    : "not-applicable";
  rdtSetOperationStage("session-initializing", {
    modelId, revision,
    requestedDevice: lastLoad && lastLoad.requestedDevice || device,
    effectiveDevice: device,
    variant: variant === undefined ? null : variant,
    runtimeKind: rdtActiveRuntimeKind,
    wasmExecutionProfile: sessionWasmExecutionProfile,
    wasmSessionOptionsProfile: sessionWasmOptionsProfile,
    webgpuPowerPreference: device === "webgpu" ? rdtWebGPUSelectedPowerPreference : null
  });
  reply({ id, type: "progress", phase: "session-initializing", effectiveDevice: device,
    note: "Initializing the inference session. This step can take longer on slower devices." });
  transcriber = await rdtActivePipelineFactory("automatic-speech-recognition", modelId, opts);
  rdtSetOperationStage("session-created", { modelId, revision, effectiveDevice: device, runtimeKind: rdtActiveRuntimeKind });
  currentDevice = device;
  rdtCurrentWasmExecutionProfile = device === "wasm" ? (legacyRuntime ? "legacy-non-simd" : (wasmExecutionProfile === "legacy-android-basic" ? "legacy-android-basic" : "standard")) : "not-wasm";
  currentModelId = modelId;
  if (device === "wasm") {
    reply({ id, type: "progress", phase: "fallback", fallbackReason: "webgpu-low-power-cleared", effectiveDevice: "wasm", webgpuPowerPreference: null, note: "CPU/WASM is now the active execution path." });
  } else if (device === "webgpu" && rdtWebGPUSelectedPowerPreference === "high-performance") {
    reply({ id, type: "progress", phase: "fallback", fallbackReason: "webgpu-high-performance-active", effectiveDevice: "webgpu", webgpuPowerPreference: "high-performance", note: "The high-performance WebGPU pipeline is active." });
  }


}

async function rdtTryLowerPowerGpuPipeline(id, modelId, revision, variant) {
  if (rdtWebGPUSelectedPowerPreference !== "high-performance") return { attempted: false, ok: false, reason: "high-performance-profile-not-active" };
  rdtWebGPUFailedPreferences.add("high-performance");
  if (!await rdtSelectWebGPUAdapter("low-power")) {
    return { attempted: true, ok: false, reason: "low-power-adapter-unavailable" };
  }
  reply({ id, type: "progress", phase: "fallback", fallbackReason: "webgpu-low-power-retry", note: "The high-performance GPU path failed. Trying the browser's lower-power WebGPU adapter before CPU/WASM." });
  await rdtDisposeActivePipelineForRetry();
  try {
    await buildPipeline(id, modelId, revision, "webgpu", variant);
    if (lastLoad) {
      lastLoad.variant = variant;
      lastLoad.dtype = pickDtype("webgpu", modelId, variant);
      lastLoad.effectiveDevice = "webgpu";
      lastLoad.webgpuPowerPreference = "low-power";
      lastLoad.gpuSelectionStrategy = "high-performance-then-low-power-then-wasm";
    }
    rdtSetOperationStage("gpu-fallback-session-ready", { effectiveDevice: "webgpu", webgpuPowerPreference: "low-power" });
    reply({ id, type: "progress", phase: "fallback", fallbackReason: "webgpu-low-power-active", effectiveDevice: "webgpu", webgpuPowerPreference: "low-power", note: "The lower-power WebGPU pipeline is ready." });
    return { attempted: true, ok: true };
  } catch (error) {
    rdtWebGPUFailedPreferences.add("low-power");
    rdtLastWebGPUFallbackError = String(error && error.message !== undefined ? error.message : error).slice(0, 220);
    rdtSetOperationStage("gpu-fallback-session-failed", { effectiveDevice: "webgpu", webgpuPowerPreference: "low-power", fallbackError: rdtLastWebGPUFallbackError });
    try { await rdtDisposeActivePipelineForRetry(); }
    catch (disposeError) {
      throw new Error("Low-power GPU retry failed and its pipeline could not be safely disposed: " + String(disposeError && disposeError.message || disposeError).slice(0, 180));
    }
    return { attempted: true, ok: false, error, reason: "low-power-session-failed" };
  }
}

function reply(msg) {
  if (msg && msg.type === "progress") {
    const safe = { at: new Date().toISOString(), phase: String(msg.phase || "progress") };
    if (Number.isFinite(Number(msg.progress))) safe.progressPercent = Math.max(0, Math.min(100, Number(msg.progress)));
    if (Number.isFinite(Number(msg.batchIndex))) safe.batchIndex = Number(msg.batchIndex);
    if (Number.isFinite(Number(msg.batchTotal))) safe.batchTotal = Number(msg.batchTotal);
    rdtLastProgress = safe;
    if (rdtActiveOperation && rdtActiveOperation.id === String(msg.id || "")) {
      rdtAdvanceOperationStage(rdtActiveOperation, safe.phase, Date.parse(safe.at) || Date.now());
      rdtRecordOperationFileEvidence({
        file:msg.file, phase:safe.phase, source:msg.source,
        loadedBytes:msg.source === "network" ? msg.loaded : undefined,
        totalBytes:msg.total, elapsedMs:msg.elapsedMs,
        complete:msg.complete, httpStatus:msg.httpStatus,
        fetchAttempts:msg.fetchAttempts
      });
    }
  }
  self.postMessage(msg);
}

let __opQueue = Promise.resolve();
let __cacheStatusQueue = Promise.resolve();
let __cacheStatusBusy = false;

function enqueue(fn){

  const next = __opQueue.then(fn, fn);

  __opQueue = next.catch(()=>{});

  return next;

}

function enqueueCacheStatus(fn){

  const next = __cacheStatusQueue.then(fn, fn);

  __cacheStatusQueue = next.catch(()=>{});

  return next;

}

self.onmessage = (ev) => {

  const { id, type, payload } = ev.data || {};
  // Diagnostic snapshots bypass the inference queue and contain metadata only.
  // They can respond between worker event-loop tasks; they cannot interrupt synchronous WASM computation.
  if (type === "diagnostics") {
    reply({ id, type: "diagnostics", diagnostic: rdtDiagnosticSnapshot() });
    return;
  }
  const run = async () => {

    if (type === "load") rdtLoadGeneration += 1;
    if (type === "load" || type === "run") rdtBeginOperation(id, type, payload || {});
    try {

      if (type === "load")         await handleLoad(id, payload || {});

      else if (type === "run")     await handleRun(id, payload || {});

            else if (type === "cache-status") {
        const p = payload || {};
        const reportCacheProgress = (detail) => {
          const d = detail && typeof detail === "object" ? detail : {};
          reply({
            id,
            type: "progress",
            phase: "cache-status-inspect",
            stage: String(d.stage || "cache-inspection-progress").slice(0, 80),
            file: typeof d.file === "string" ? d.file.slice(0, 180) : null,
            checked: Number.isFinite(Number(d.checked)) ? Number(d.checked) : null,
            total: Number.isFinite(Number(d.total)) ? Number(d.total) : null,
            note: typeof d.note === "string" ? d.note.slice(0, 180) : null
          });
        };

        reportCacheProgress({ stage: "cache-status-started" });
        try {
          const modelId = String(p.modelId || "");
          const revision = String(p.revision || "");
          if (!modelId || !/^[0-9a-f]{40}$/i.test(revision)) {
            throw new Error("pinned-model-revision-required");
          }

          const requestedDevice = p.device || "wasm";
          let device = requestedDevice;
          let variant = p.variant || null;
          let adapterAvailable = null;
          let adapterProbeReason = null;

          if (p.probeAdapter === true && requestedDevice === "webgpu") {
            reportCacheProgress({ stage: "adapter-probe-started" });
            adapterAvailable = await rdtHasUsableWebGPUAdapter();
            adapterProbeReason = webGPUAdapterProbeReason || null;
            reportCacheProgress({ stage: "adapter-probe-complete" });
            if (!adapterAvailable) {
              device = "wasm";
              variant = null;
            }
          }

          const files = expectedFilesForVariant(modelId, device, variant, p.expected);
          let inspection;

          if (p.readOnly === true) {
            if (!self.caches || typeof caches.has !== "function") {
              reportCacheProgress({ stage: "cache-existence-check-unavailable" });
              inspection = { state: "unavailable", checked: 0, missing: [] };
            } else {
              const cacheExists = await caches.has("transformers-cache");
              reportCacheProgress({
                stage: "cache-existence-check-complete",
                note: cacheExists ? "Cache exists" : "Cache does not exist"
              });
              if (!cacheExists) {
                inspection = {
                  state: "miss",
                  checked: 0,
                  missing: Array.isArray(files)
                    ? files.map(file => file && file.path).filter(Boolean)
                    : []
                };
              } else {
                inspection = await inspectModelCache(modelId, revision, files, reportCacheProgress);
              }
            }
          } else {
            inspection = await inspectModelCache(modelId, revision, files, reportCacheProgress);
          }

          const manifestFiles = Array.isArray(files) ? files.filter(f => f && f.path) : [];
          const metadataListed = manifestFiles.some(f => !String(f.path).startsWith("onnx/"));
          const expectedFileCount = manifestFiles.length + (metadataListed ? 0 : REQUIRED_META.length);
          const missing = Array.isArray(inspection.missing) ? inspection.missing : [];

          reportCacheProgress({
            stage: "cache-status-complete",
            checked: inspection.checked,
            total: expectedFileCount
          });

          reply({ id, type: "cache-status", cacheStatus: {
            modelId, revision, requestedDevice, device, variant,
            adapterAvailable, adapterProbeReason,
            state: String(inspection.state || "unknown"),
            expectedFileCount,
            presentFileCount: Math.max(0, expectedFileCount - missing.length),
            missingFileCount: missing.length,
            fullyCached: inspection.state === "full",
            missing: missing.slice(0, 12),
            checkedAt: new Date().toISOString(),
            readOnly: true
          }});
        } catch (error) {
          const cacheErrorMessage = rdtSanitizeWorkerErrorText(
            String(error && error.message || error), 180
          ) || "Cache inspection failed";
          reportCacheProgress({
            stage: "cache-status-error",
            note: cacheErrorMessage
          });
          reply({ id, type: "cache-status", cacheStatus: {
            modelId: String(p.modelId || "").slice(0, 120),
            state: "unknown",
            fullyCached: false,
            checkedAt: new Date().toISOString(),
            readOnly: true,
            error: cacheErrorMessage
          }});
        }
      }
      else if (type === "dispose") {

        await rdtDisposeActivePipelineForRetry();

        lastLoad = null;
        wasmPreferredModels.clear();

        reply({ id, type: "disposed" });

      } else reply({ id, type: "error", error: "unknown message type: " + type });

    } catch (err) {

      if (type === "load" || type === "run") { rdtSetOperationStage("operation-failed"); if (rdtActiveOperation) rdtActiveOperation.status = "failed"; }
      const diagnostic = rdtRecordFailure(err, id, type);
      if (type === "load" || type === "run") rdtCompleteOperation(id, "failed");
      const rawMessage = (err && err.message !== undefined) ? String(err.message) : String(err);
      const safeMessage = rdtSanitizeWorkerErrorText(rawMessage, 360);
      const numericMessage = safeMessage === null ? "" : safeMessage.trim();
      const errorMessage = /^\d+$/.test(rawMessage.trim())
        ? "The inference runtime returned an opaque numeric error (" + numericMessage + "). Open Developer Options → EasyWhisper Diagnostics and copy report " + diagnostic.diagnosticId + "."
        : (safeMessage === null ? "Worker operation failed" : safeMessage);
      const errorCode = err && err.code === "RDT_MODEL_STREAM_INTERRUPTED"
        ? "RDT_MODEL_STREAM_INTERRUPTED" : null;
      reply({ id, type: "error", error: errorMessage, diagnostic, errorCode });
      return;

    }

    if (type === "load" || type === "run") rdtCompleteOperation(id, "succeeded");
  };

  if (type === "cache-status") {
    if (__cacheStatusBusy) {
      const p = payload || {};
      reply({ id, type: "cache-status", cacheStatus: {
        modelId: String(p.modelId || "").slice(0, 120),
        state: "unknown",
        fullyCached: false,
        checkedAt: new Date().toISOString(),
        readOnly: true,
        error: "cache-status-already-running"
      }});
      return;
    }
    __cacheStatusBusy = true;
    enqueueCacheStatus(async () => {
      try {
        await run();
      } finally {
        __cacheStatusBusy = false;
      }
    });
    return;
  }
  enqueue(run);

};

function cacheUrlFor(modelId, revision, path) {

  return "https://huggingface.co/" + modelId + "/resolve/" + revision + "/" + path;

}

function rdtIsSuccessfulCacheResponse(response) {
  return !!response && response.ok === true && response.status === 200;
}

async function rdtCachedResponseHasExpectedSize(response, expectedBytes) {
  const expected = Number(expectedBytes);
  if (!rdtIsSuccessfulCacheResponse(response) ||
      !Number.isSafeInteger(expected) || expected <= 0 || !response.headers) return false;
  const rawLength = response.headers.get("content-length");
  const hasLength = !!rawLength && /^\d+$/.test(String(rawLength).trim());
  const actual = hasLength ? Number(rawLength) : NaN;
  const measured = response.headers.get("x-rdt-verified-body-length") === "1";
  const encoding = String(response.headers.get("content-encoding") || "").trim();
  const headerReliable = Number.isSafeInteger(actual) && actual > 0 &&
    (measured || !encoding || /^identity$/i.test(encoding));
  if (headerReliable && actual === expected) return true;
  if (measured && headerReliable) return false;
  // Older Cache Storage entries may have no trustworthy decoded-body length.
  // Count them as a stream, without buffering a large model file in memory.
  try {
    return await rdtCountCachedResponseBytes(response, expected) === expected;
  } catch {
    return false;
  }
}

async function cacheHasPath(cache, modelId, revision, path, onProgress, expectedFile) {
  const emit = (detail) => {
    if (typeof onProgress === "function") onProgress(detail);
  };
  const exactUrl = cacheUrlFor(modelId, revision, path);
  const response = await cache.match(exactUrl);
  const statusOk = rdtIsSuccessfulCacheResponse(response);
  const sizeOk = !expectedFile || await rdtCachedResponseHasExpectedSize(response, expectedFile.size);
  const present = statusOk && sizeOk;
  emit({
    stage: "cache-match-complete",
    file: path,
    found: present,
    httpStatus: response ? Number(response.status) || 0 : null,
    sizeValidated: !!expectedFile,
    expectedBytes: expectedFile && Number.isFinite(Number(expectedFile.size)) ? Number(expectedFile.size) : null
  });
  return present;
}

// --- OFFLINE-FIRST CHECK ---

// With a manifest, "full" means every expected file is present in the browser cache.

// Without one, we conservatively report only a metadata hit; we do not pretend the

// model is fully cached when we cannot prove it.

const REQUIRED_META = ["config.json", "tokenizer.json", "tokenizer_config.json", "preprocessor_config.json"];

async function inspectModelCache(modelId, revision, expected, onProgress) {
  const emit = (detail) => {
    if (typeof onProgress === "function") onProgress(detail);
  };

  try {
    if (!self.caches) {
      emit({ stage: "cache-storage-unavailable" });
      return { state: "unavailable", checked: 0, missing: [] };
    }

    emit({ stage: "cache-open-started" });
    const cache = await caches.open("transformers-cache");
    emit({ stage: "cache-open-complete" });
    if (Array.isArray(expected) && expected.length) {
      const files = expected.filter(f => f && f.path);
      if (!files.length) return { state: "unknown", checked: 0, missing: [] };

      let checked = 0;
      let completed = 0;
      const missing = [];
      const hasMetaInExpected = files.some(f => !String(f.path).startsWith("onnx/"));
      const total = files.length + (hasMetaInExpected ? 0 : REQUIRED_META.length);

      for (const f of files) {
        const present = await cacheHasPath(cache, modelId, revision, f.path, emit, f);
        if (present) checked++;
        else missing.push(f.path);
        completed++;
        emit({
          stage: "cache-file-complete",
          file: f.path,
          checked: completed,
          total,
          present
        });
      }

      // Required metadata remains part of the offline-completeness decision.
      if (!hasMetaInExpected) {
        for (const meta of REQUIRED_META) {
          const present = await cacheHasPath(cache, modelId, revision, meta, emit);
          if (!present) missing.push(meta + " (required but not listed in manifest)");
          completed++;
          emit({
            stage: "cache-file-complete",
            file: meta,
            checked: completed,
            total,
            present
          });
        }
      }

      return {
        state: missing.length === 0 ? "full" : (checked > 0 ? "partial" : "miss"),
        checked,
        missing
      };
    }

    emit({ stage: "cache-keys-started" });
    const metadataHit = await cacheHasPath(cache, modelId, revision, "config.json", emit);
    const tokenizerHit = await cacheHasPath(cache, modelId, revision, "tokenizer.json", emit);
    emit({
      stage: "cache-keys-complete",
      keyCount: null,
      checked: 2,
      total: 2
    });
    emit({ stage: "cache-file-complete", file: "config.json", checked: 1, total: 2, present: metadataHit });
    emit({ stage: "cache-file-complete", file: "tokenizer.json", checked: 2, total: 2, present: tokenizerHit });

    return {
      state: metadataHit && tokenizerHit ? "metadata" : "miss",
      checked: Number(metadataHit) + Number(tokenizerHit),
      missing: []
    };
  } catch (error) {
    emit({
      stage: "cache-inspection-error",
      note: rdtSanitizeWorkerErrorText(String(error && error.message || error), 160)
    });
    return { state: "unavailable", checked: 0, missing: [] };
  }
}

function dtypeSuffix(name) {

  if (name === "q4f16") return "_q4f16.onnx";

  if (name === "fp16") return "_fp16.onnx";

  if (name === "fp32") return ".onnx";

  if (name === "uint8") return "_uint8.onnx";

  if (name === "int8") return "_int8.onnx";

  if (name === "q4") return "_q4.onnx";

  return "_quantized.onnx";

}

function expectedFilesForVariant(modelId, device, variant, expected) {

  if (!Array.isArray(expected) || !expected.length) return expected;

  const dtype = pickDtype(device, modelId, variant);

  const encoder = typeof dtype === "string" ? dtype : dtype.encoder_model;

  const decoder = typeof dtype === "string" ? dtype : dtype.decoder_model_merged;

  const encPath = "onnx/encoder_model" + dtypeSuffix(encoder);

  const decPath = "onnx/decoder_model_merged" + dtypeSuffix(decoder);

  // The manifest lists all precision variants. For cache-first we must check:

  // - ALL non-ONNX files (config, tokenizer, preprocessor) are always required

  // - Only the two ONNX files chosen for this device/variant determine cache completeness

  return expected.filter(f => {

    if (!f || !f.path) return false;

    const p = String(f.path);

    if (!p.startsWith("onnx/")) return true;

    return p === encPath || p === decPath;

  });

}

async function handleLoad(id, payload) {
  await rdtRepairPinnedTinyMetadataCache(payload && payload.modelId,payload && payload.revision);

  if (payload && payload.cacheOnly === true) rdtBenchmarkCacheOnlyActive = true;

  const modelId  = payload.modelId;

  const revision = payload.revision;

  const requestedDevice = payload.device || "webgpu";

  const variant = payload.variant || null;

  const expected = payload.expected;
  rdtActiveExpectedModelFiles = Array.isArray(expected) ? expected : [];
  rdtLastOnnxArtifactCacheCheck = null;
  rdtLastModelArtifactVerification = null;
  rdtCacheCoordinationInfo.actionCount = 0;
  rdtCacheCoordinationInfo.lastAction = null;
  const modelKey = modelRevisionKey(modelId, revision);
  rdtSetOperationStage("validate-model-request", { modelId: modelId || null, requestedDevice, variant: variant || null, revision: revision || null });
  const rememberedWasm = requestedDevice === "webgpu" && wasmPreferredModels.has(modelKey);
  let effectiveDevice = rememberedWasm ? "wasm" : requestedDevice;

  if (!modelId) throw new Error("load: missing modelId");
  if (rememberedWasm) {
    reply({ id, type: "progress", phase: "fallback", fallbackReason: "previous-webgpu-model-failure", note: "WebGPU previously failed for this model in this worker session. Using CPU/WASM for this attempt; large models may be substantially slower." });
  }

  if (!/^[0-9a-f]{40}$/i.test(String(revision || ""))) {

    throw new Error("load: pinned 40-hex revision required");

  }

  // Do this before cache/variant selection: a GPU-less VM needs the WASM model
  // files, not the WebGPU precision pair. Do not try WebGPU first just because
  // navigator.gpu exists; its requestAdapter() can still return null.
  if (effectiveDevice === "webgpu") {
    const adapterAvailable = await rdtHasUsableWebGPUAdapter();
    if (!adapterAvailable) {
      wasmPreferredModels.add(modelKey);
      effectiveDevice = "wasm";
      reply({ id, type: "progress", phase: "fallback", fallbackReason: webGPUAdapterProbeReason, note: "WebGPU is unavailable (" + webGPUAdapterProbeReason + "). Using CPU/WASM instead; large models may be substantially slower in this browser or virtual machine." });
    }
  }

  const cacheExpected = expectedFilesForVariant(modelId, effectiveDevice, variant, expected);

  // Cache-only benchmark loads must not create an empty Cache Storage bucket,
  // much less fetch model assets. Refuse safely if CacheStorage.has is absent.
  if (payload.cacheOnly === true) {
    if (!self.caches || typeof caches.has !== "function" || !(await caches.has("transformers-cache"))) {
      throw new Error("EasyWhisper benchmark is cache-only. The model cache does not exist or cannot be inspected without mutation. No model files were downloaded.");
    }
  }

  rdtSetOperationStage("inspect-model-cache", { effectiveDevice, expectedFileCount: Array.isArray(cacheExpected) ? cacheExpected.length : null });
  const cache = await inspectModelCache(modelId, revision, cacheExpected);
  const cached = cache.state === "full";

  // Developer benchmark runs are strictly cache-only. This guard is enforced
  // inside the worker as well as in the UI so a missing model can never trigger
  // a silent model-weight download from a benchmark request.
  if (payload.cacheOnly === true && !cached) {
    throw new Error("EasyWhisper benchmark is cache-only. The resolved model/device variant is not fully cached (state: " + String(cache.state || "unknown") + "). No model files were downloaded.");
  }

  const online = typeof navigator === "undefined" ? true : navigator.onLine !== false;
  rdtModelCacheSummary = {
    state: String(cache.state || "unknown"),
    expectedFileCount: Array.isArray(cacheExpected) ? cacheExpected.length : null,
    presentFileCount: Number.isFinite(Number(cache.checked)) ? Number(cache.checked) : null,
    missingFileCount: Array.isArray(cache.missing) ? cache.missing.length : null,
    fullyCached: cached,
    online
  };
   if (rdtActiveOperation && rdtActiveOperation.type === "load" &&
      Array.isArray(cache.missing)) {
    const missingFiles = new Set(
      cache.missing.map(rdtSafeOperationModelFile).filter(Boolean)
    );
    for (const entry of rdtActiveOperation.fileEvidence || []) {
      if (entry.cacheState === "expected") {
        entry.cacheState = missingFiles.has(entry.file) ? "missing" : "cached";
        entry.phase = "model-cache-inspected";
      }
    }
    for (const file of missingFiles) {
      rdtRecordOperationFileEvidence({
        file, phase:"model-cache-inspected", cacheState:"missing"
      });
    }
  }
  rdtSetOperationStage("model-cache-inspected", { cacheState: rdtModelCacheSummary.state, fullyCached: cached, missingFileCount: rdtModelCacheSummary.missingFileCount, online });

  if (cache.state === "full") {

    reply({ id, type: "progress", phase: "cache-hit", note: "Found the complete model in local cache; loading offline", missing: [] });

  } else if (!online) {

    const missingList = cache.missing && cache.missing.length ? " Missing: " + cache.missing.slice(0, 12).join(", ") + (cache.missing.length > 12 ? " …+" + (cache.missing.length - 12) + " more" : "") : "";

    throw new Error(

      (cache.state === "partial"

        ? "This model is only partially cached. Connect once to finish the download." + missingList

        : "This model is not fully cached. Connect once to download it before using EasyWhisper offline." + missingList)

    );

  } else if (cache.state === "partial") {

    const missingList = cache.missing && cache.missing.length ? " Missing: " + cache.missing.slice(0, 12).join(", ") + (cache.missing.length > 12 ? " …+" + (cache.missing.length - 12) + " more" : "") : "";

    reply({ id, type: "progress", phase: "cache-partial", note: "Model partially cached (" + cache.checked + "/" + (cacheExpected ? cacheExpected.length : "?") + "). Fetching remaining files." + missingList, missing: cache.missing, checked: cache.checked });

  } else if (cache.state === "metadata") {

    reply({ id, type: "progress", phase: "cache-partial", note: "Model metadata is cached; checking remaining files", missing: [] });

  } else if (cache.state === "miss") {

    const missingList = cache.missing && cache.missing.length ? " Missing: " + cache.missing.slice(0, 12).join(", ") : "";

    reply({ id, type: "progress", phase: "cache-miss", note: "No complete local copy; downloading from Hugging Face." + (missingList ? missingList : ""), missing: cache.missing });

  } else {

    reply({ id, type: "progress", phase: "cache-miss", note: "Cache unavailable; downloading from Hugging Face", missing: [] });

  }

  if (transcriber && currentModelId === modelId && (currentDevice === requestedDevice || (rememberedWasm && currentDevice === "wasm"))) {

    reply({ id, type: "ready", modelId, device: currentDevice, cached: true, cacheState: "memory" });

    return;

  }

  await rdtDisposeActivePipelineForRetry();

  lastLoad = {
    modelId, revision, variant,
    device: requestedDevice,
    requestedDevice,
    effectiveDevice,
    dtype: pickDtype(effectiveDevice, modelId, variant),
    webgpuPowerPreference: effectiveDevice === "webgpu" ? rdtWebGPUSelectedPowerPreference : null,
    gpuSelectionStrategy: "high-performance-then-low-power-then-wasm",
    startedAt: new Date().toISOString()
  };
  rdtSetOperationStage("initialize-inference-pipeline", { requestedDevice, effectiveDevice, variant: variant || null, webgpuPowerPreference: lastLoad.webgpuPowerPreference, dtype: typeof lastLoad.dtype === "string" ? lastLoad.dtype : JSON.stringify(lastLoad.dtype) });

  const hasGpu = effectiveDevice === "webgpu" && typeof navigator !== "undefined" && !!navigator.gpu;
  // No WebGPU API is a capability result, not a failure: remember WASM for the
  // current model revision instead of repeatedly taking the same ineffective path.
  if (requestedDevice === "webgpu" && !hasGpu) wasmPreferredModels.add(modelKey);

  const initialDevice = hasGpu ? "webgpu" : "wasm";
  const runtimeEnv = await rdtPrepareRuntimeForDevice(initialDevice, false, null, modelId);
  if (initialDevice === "wasm" && rdtIsLegacyNonSimdRuntime()) {
    reply({ id, type: "progress", phase: "runtime-compatibility", fallbackReason: "wasm-simd-unavailable", note: "This browser does not support WebAssembly SIMD. Using the version-matched non-SIMD compatibility runtime for the pinned Whisper model." });
  }

  // Cache-first: if fully cached, forbid remote fetch during pipeline construction
  // to avoid unnecessary HEAD/GET to huggingface.co. Restore after.
  // Must keep allowLocalModels true, otherwise "both local and remote disabled" error.
  const prevAllowRemote = runtimeEnv.allowRemoteModels;
  const prevAllowLocal = runtimeEnv.allowLocalModels;
  let restoreRemoteAfter = false;
  if (cached) {
    runtimeEnv.allowRemoteModels = false;
    runtimeEnv.allowLocalModels = true;
    restoreRemoteAfter = true;
  }

  // Start with the normal profile on SIMD-capable Android, including the low-memory
  // ARM32 phone. Runtime fallback is evidence-driven and remains limited to one retry.
  // Browsers without SIMD already selected the scalar compatibility runtime above.
  const initialWasmProfile = initialDevice === "wasm" && rdtIsLegacyNonSimdRuntime()
    ? "legacy-android-basic" : "standard";
  if (lastLoad) lastLoad.webgpuPowerPreference = initialDevice === "webgpu" ? rdtWebGPUSelectedPowerPreference : null;
  // Record the attempted profile before pipeline construction so failed loads still identify it.
  lastLoad.wasmExecutionProfile = rdtIsLegacyNonSimdRuntime() ? "legacy-non-simd" : initialWasmProfile;

  try {

    try {

      await buildPipeline(id, modelId, revision, initialDevice, variant, initialWasmProfile);
      lastLoad.wasmExecutionProfile = rdtIsLegacyNonSimdRuntime() ? "legacy-non-simd" : initialWasmProfile;
      if (initialDevice === "webgpu" && rdtWebGPUSelectedPowerPreference === "low-power") {
        reply({ id, type: "progress", phase: "fallback", fallbackReason: "webgpu-low-power-active", effectiveDevice: "webgpu", webgpuPowerPreference: "low-power", note: "The lower-power WebGPU pipeline is ready." });
      }


    } finally {

      if (restoreRemoteAfter) {

        runtimeEnv.allowRemoteModels = prevAllowRemote;

        runtimeEnv.allowLocalModels = prevAllowLocal;

        restoreRemoteAfter = false;

      }

    }

  } catch (err) {

    if (restoreRemoteAfter) {

      runtimeEnv.allowRemoteModels = prevAllowRemote;

      runtimeEnv.allowLocalModels = prevAllowLocal;

    }

    const loadErrorMessage = String(err && err.message || err || "");
    let benchmarkFallbackRecovered = false;
    if (rdtBenchmarkCacheOnlyActive) {
      // Preserve the app's WebGPU-to-WASM resilience without permitting any
      // cache mutation: fallback is attempted only after a read-only inspection
      // proves the complete pinned WASM profile is already present.
      if (initialDevice === "webgpu" && !rdtIsRemoteFetchFailure(err) && !rdtIsMemoryPressureFailure(err)) {
        const wasmExpected = expectedFilesForVariant(modelId, "wasm", null, expected);
        let wasmCache = { state: "unavailable", missing: [] };
        try { wasmCache = await inspectModelCache(modelId, revision, wasmExpected); }
        catch (cacheError) { wasmCache = { state: "unavailable", missing: [], error: rdtSanitizeWorkerErrorText(String(cacheError && cacheError.message || cacheError), 180) }; }
        if (wasmCache.state === "full") {
          reply({ id, type: "progress", phase: "benchmark-cache-only-fallback", fallbackReason: "webgpu-initialization-failed", note: "WebGPU model initialization failed. A read-only check confirmed the complete pinned WASM profile is cached; testing the existing CPU/WASM fallback without downloading or changing cache files." });
          rdtSetOperationStage("benchmark-cache-only-wasm-fallback", { fromDevice: "webgpu", toDevice: "wasm", cacheState: wasmCache.state, sourceError: rdtSanitizeWorkerErrorText(loadErrorMessage, 180) });
          await rdtDisposeActivePipelineForRetry();
          wasmPreferredModels.add(modelKey);
          try {
            const fallbackProfile = rdtWasmCompatibilityPreferredModels.has(modelKey) ? "legacy-android-basic" : "standard";
            await buildPipeline(id, modelId, revision, "wasm", null, fallbackProfile);
            lastLoad = { ...(lastLoad || {}), device: "wasm", requestedDevice, effectiveDevice: "wasm", variant: null, dtype: pickDtype("wasm", modelId, null), webgpuPowerPreference: null, wasmExecutionProfile: rdtIsLegacyNonSimdRuntime() ? "legacy-non-simd" : fallbackProfile, benchmarkFallbackFromDevice: "webgpu", benchmarkFallbackReason: "webgpu-initialization-failed", benchmarkFallbackError: rdtSanitizeWorkerErrorText(loadErrorMessage, 320), benchmarkFallbackCacheState: "full" };
            benchmarkFallbackRecovered = true;
          } catch (fallbackError) {
            throw new Error("EasyWhisper benchmark WebGPU initialization failed and the fully cached WASM fallback also failed. No cache repair, eviction, or model downloads were attempted. WebGPU: " + loadErrorMessage.slice(0, 220) + " | WASM: " + String(fallbackError && fallbackError.message || fallbackError).slice(0, 220));
          }
        } else {
          throw new Error("EasyWhisper benchmark WebGPU initialization failed. A read-only check found no complete pinned WASM fallback (cache state: " + String(wasmCache.state || "unknown") + "). No cache repair, eviction, or model downloads were attempted. Details: " + loadErrorMessage.slice(0, 280));
        }
      } else {
        const reason = rdtIsMemoryPressureFailure(err) ? "memory-pressure" : (rdtIsRemoteFetchFailure(err) ? "runtime-or-network-fetch-failure" : "unsupported-runtime-fallback");
        throw new Error("EasyWhisper benchmark model initialization failed (" + reason + "). Cache repair, eviction, and model-download retries are disabled; the existing model cache was left unchanged. Details: " + loadErrorMessage.slice(0, 320));
      }
    }
    let cacheIntegrityRecovered = benchmarkFallbackRecovered;
    // If a mobile Tiny variant is missing on the relay, try the published standard
    // Tiny WebGPU pair before declaring a download failure. Other 403/404/network
    // errors still fail promptly with their diagnostic details.
    const mobileVariant404 = hasGpu && variant === "mobile-lite" && /Model relay returned HTTP 404/i.test(loadErrorMessage);
    // Network/auth/CORS failures are not provider failures. A different provider
    // needs the same pinned resources, so do not retry or silently change device.
    if (rdtIsRemoteFetchFailure(err) && !mobileVariant404) {
      throw new Error("EasyWhisper could not access a required model resource. No provider fallback or second download was attempted. Check the connection and try again. Details: " + loadErrorMessage.slice(0, 240));
    }
    // Memory pressure requires quiescing, not another GPU or CPU allocation.
    if (rdtIsMemoryPressureFailure(err)) {
      throw new Error("EasyWhisper reported memory pressure while loading this model. No replacement GPU or CPU pipeline was allocated. Try a smaller model or free memory before retrying. Details: " + loadErrorMessage.slice(0, 180));
    }

    const isOnnxProtobufFailure = /protobuf parsing failed/i.test(loadErrorMessage);
    if (!hasGpu && initialDevice === "wasm" && isOnnxProtobufFailure) {
      const previousArtifactCheck = rdtLastOnnxArtifactCacheCheck;
      // This is the error path, so perform one bounded-memory-impact full digest
      // of any present large selected model artifact. It distinguishes a valid-size
      // but corrupt decoder from an ONNX/runtime incompatibility.
      const deepHashLargeOnFailure = modelId === "onnx-community/whisper-tiny" && rdtIsLegacyNonSimdRuntime();
      rdtLastOnnxArtifactCacheCheck = await rdtInspectOnnxArtifactCache(modelId, revision, initialDevice, variant, expected, true, deepHashLargeOnFailure);
      rdtLastOnnxArtifactCacheCheck.failureAudit = {
        capturedAt: rdtLastOnnxArtifactCacheCheck.capturedAt,
        deepHashLargeOnFailure,
        strategy: rdtLastOnnxArtifactCacheCheck.strategy,
        allSelectedArtifactsMatchPinnedSha256: Array.isArray(rdtLastOnnxArtifactCacheCheck.files) && rdtLastOnnxArtifactCacheCheck.files.length > 0 && rdtLastOnnxArtifactCacheCheck.files.every(f => f.present === true && f.sizeMatches === true && f.sha256Checked === true && f.sha256Matches === true),
        files: (rdtLastOnnxArtifactCacheCheck.files || []).map(f => ({ path: f.path, present: f.present, sizeMatches: f.sizeMatches, sha256Checked: f.sha256Checked, sha256Matches: f.sha256Matches, cacheEntryEvicted: f.cacheEntryEvicted }))
      };
      if (rdtLastOnnxArtifactCacheCheck.failureAudit.allSelectedArtifactsMatchPinnedSha256) {
        rdtLastOnnxArtifactCacheCheck.failureAudit.interpretation = "Selected ONNX files match their pinned size and SHA-256 values; the protobuf error is not explained by a size/hash mismatch. Runtime/parser/model compatibility remains unresolved.";
      }
      if (previousArtifactCheck && previousArtifactCheck.preflight) {
        rdtLastOnnxArtifactCacheCheck.preflight = {
          ...previousArtifactCheck.preflight,
          failureAuditPerformed: true,
          failureAuditDeepHashLarge: deepHashLargeOnFailure,
          failureAuditAt: rdtLastOnnxArtifactCacheCheck.capturedAt
        };
        rdtLastOnnxArtifactCacheCheck.prefetchAttempts = previousArtifactCheck.prefetchAttempts || [];
        if (previousArtifactCheck.cacheStatusAfterPrefetch) rdtLastOnnxArtifactCacheCheck.cacheStatusAfterPrefetch = previousArtifactCheck.cacheStatusAfterPrefetch;
      }
      if (Array.isArray(rdtLastOnnxArtifactCacheCheck.evictedFiles) && rdtLastOnnxArtifactCacheCheck.evictedFiles.length) {
        rdtDeepHashLargeOnNextLegacyRetry = deepHashLargeOnFailure && rdtLastOnnxArtifactCacheCheck.evictedFiles.some(path => {
          const item = (rdtLastOnnxArtifactCacheCheck.files || []).find(f => f.path === path);
          return !!(item && Number(item.expectedBytes) > 12 * 1024 * 1024);
        });
        reply({ id, type: "progress", phase: "cache-integrity-recovery", fallbackReason: "invalid-cached-onnx-artifact", note: "A cached Whisper model file failed its expected-size or SHA-256 check. Removed only the invalid model file and retrying the load once." });
        rdtSetOperationStage("cache-integrity-recovery", { invalidCachedArtifactCount: rdtLastOnnxArtifactCacheCheck.evictedFiles.length });
        await rdtDisposeActivePipelineForRetry();
        const failureAudit = JSON.parse(JSON.stringify(rdtLastOnnxArtifactCacheCheck));
        try {
          await buildPipeline(id, modelId, revision, initialDevice, variant, initialWasmProfile);
          if (lastLoad) lastLoad.wasmExecutionProfile = rdtIsLegacyNonSimdRuntime() ? "legacy-non-simd" : initialWasmProfile;
          rdtLastOnnxArtifactCacheCheck.repairAudit = failureAudit;
          rdtLastOnnxArtifactCacheCheck.retryAttempted = true;
          rdtLastOnnxArtifactCacheCheck.retrySucceeded = true;
          cacheIntegrityRecovered = true;
        } catch (retryErr) {
          rdtLastOnnxArtifactCacheCheck.repairAudit = failureAudit;
          rdtLastOnnxArtifactCacheCheck.retryAttempted = true;
          rdtLastOnnxArtifactCacheCheck.retrySucceeded = false;
          rdtLastOnnxArtifactCacheCheck.retryError = rdtSanitizeWorkerErrorText(String(retryErr && retryErr.message || retryErr), 500);
          throw retryErr;
        }
      }
    }
    if (!cacheIntegrityRecovered && !hasGpu) throw err;

    if (!cacheIntegrityRecovered && variant === "mobile-lite") {

      reply({ id, type: "progress", phase: "fallback", note: "Light WebGPU variant unavailable; trying standard WebGPU" });

      await rdtDisposeActivePipelineForRetry();

      try {

        await buildPipeline(id, modelId, revision, "webgpu", "mobile-standard");
        lastLoad = { ...lastLoad, variant: "mobile-standard", dtype: pickDtype("webgpu", modelId, "mobile-standard"), effectiveDevice: "webgpu", webgpuPowerPreference: rdtWebGPUSelectedPowerPreference };

      } catch (gpuErr) {

        let lowerPowerRetry = { attempted: false, ok: false };
        if (!rdtIsRemoteFetchFailure(gpuErr)) lowerPowerRetry = await rdtTryLowerPowerGpuPipeline(id, modelId, revision, "mobile-standard");
        if (!lowerPowerRetry.ok) {
          const lowerPowerError = lowerPowerRetry.error || gpuErr;
          if (rdtIsRemoteFetchFailure(lowerPowerError)) {
            throw new Error("EasyWhisper could not access a required model resource during the lower-power retry. CPU/WASM fallback was skipped because it needs the same resource. Details: " + String(lowerPowerError && lowerPowerError.message || lowerPowerError).slice(0, 220));
          }
          if (rdtIsMemoryPressureFailure(lowerPowerError)) {
            throw new Error("The lower-power GPU retry reported memory pressure. CPU/WASM fallback was skipped to avoid another allocation. Details: " + String(lowerPowerError && lowerPowerError.message || lowerPowerError).slice(0, 180));
          }
          wasmPreferredModels.add(modelKey);
          reply({ id, type: "progress", phase: "fallback", note: "Both Tiny WebGPU variants and the lower-power GPU fallback are exhausted or unavailable; switching to CPU/WASM: " + rdtSanitizeWorkerErrorText(String(lowerPowerError && lowerPowerError.message || lowerPowerError), 180) });
          await rdtDisposeActivePipelineForRetry();
          await buildPipeline(id, modelId, revision, "wasm", null, rdtWasmCompatibilityPreferredModels.has(modelKey) ? "legacy-android-basic" : "standard");
          lastLoad = { ...lastLoad, device: "wasm", effectiveDevice: "wasm", variant: null, dtype: pickDtype("wasm", modelId, null), webgpuPowerPreference: null };
        }

      }

    } else if (!cacheIntegrityRecovered) {

      const lowerPowerRetry = await rdtTryLowerPowerGpuPipeline(id, modelId, revision, variant);
      if (!lowerPowerRetry.ok) {
        const lowerPowerError = lowerPowerRetry.error || err;
        if (rdtIsRemoteFetchFailure(lowerPowerError)) {
          throw new Error("EasyWhisper could not access a required model resource during the lower-power retry. CPU/WASM fallback was skipped because it needs the same resource. Details: " + String(lowerPowerError && lowerPowerError.message || lowerPowerError).slice(0, 220));
        }
        if (rdtIsMemoryPressureFailure(lowerPowerError)) {
          throw new Error("The lower-power GPU retry reported memory pressure. CPU/WASM fallback was skipped to avoid another allocation. Details: " + String(lowerPowerError && lowerPowerError.message || lowerPowerError).slice(0, 180));
        }
        wasmPreferredModels.add(modelKey);
        reply({ id, type: "progress", phase: "fallback", note: "High-performance and lower-power WebGPU attempts are exhausted or unavailable; switching to CPU/WASM for this session: " + rdtSanitizeWorkerErrorText(String(lowerPowerError && lowerPowerError.message || lowerPowerError), 180) });
        await rdtDisposeActivePipelineForRetry();
        await buildPipeline(id, modelId, revision, "wasm", null, rdtWasmCompatibilityPreferredModels.has(modelKey) ? "legacy-android-basic" : "standard");
        lastLoad = { ...lastLoad, device: "wasm", effectiveDevice: "wasm", variant: null, dtype: pickDtype("wasm", modelId, null), webgpuPowerPreference: null };
      }

    }

  }

  let verify = { checked: 0, skipped: 0, sizeChecked: 0, failed: [], files: [], sha256CoverageComplete: false, status: "not-run" };

  rdtSetOperationStage("verify-model-artifacts", { expectedFileCount: Array.isArray(cacheExpected) ? cacheExpected.length : 0 });
  try {
    verify = await verifySmallFiles(modelId, revision, cacheExpected);
    rdtLastModelArtifactVerification = {
      capturedAt: new Date().toISOString(),
      scope: "selected-onnx-cache-entries",
      phase: "after-verifySmallFiles-before-model-ready",
      modelId: String(modelId || "").slice(0, 120),
      revision: String(revision || "").slice(0, 80),
      effectiveDevice: currentDevice || null,
      status: verify.status || (verify.failed.length ? "failed" : "passed"),
      selectedFileCount: Array.isArray(cacheExpected) ? cacheExpected.length : 0,
      checked: verify.checked,
      sizeChecked: verify.sizeChecked,
      skipped: verify.skipped,
      sha256CoverageComplete: verify.sha256CoverageComplete === true,
      files: Array.isArray(verify.files)
        ? verify.files.map(file => ({ ...file }))
        : []
    };
  } catch (verificationError) {
    const detail = String(verificationError && verificationError.message || verificationError).slice(0, 260);
    const partialVerification =
      verificationError && verificationError.verificationState;
    const diagnosticVerification =
      partialVerification && typeof partialVerification === "object"
        ? partialVerification
        : verify;
    rdtLastModelArtifactVerification = {
      capturedAt: new Date().toISOString(),
      scope: "selected-onnx-cache-entries",
      phase: "verification-error-before-model-ready",
      modelId: String(modelId || "").slice(0, 120),
      revision: String(revision || "").slice(0, 80),
      effectiveDevice: currentDevice || null,
      status: "error",
      error: rdtSanitizeWorkerErrorText(detail, 260),
      selectedFileCount: Array.isArray(cacheExpected) ? cacheExpected.length : 0,
      checked: diagnosticVerification.checked,
      sizeChecked: diagnosticVerification.sizeChecked,
      skipped: diagnosticVerification.skipped,
      sha256CoverageComplete: false,
      failed: Array.isArray(diagnosticVerification.failed) ? diagnosticVerification.failed.slice(0, 8) : [],
      files: Array.isArray(diagnosticVerification.files)
        ? diagnosticVerification.files.map(file => ({ ...file }))
        : []
    };
    try { await rdtDisposeActivePipelineForRetry(); }
    catch (disposeError) {
      throw new Error("Model artifact verification failed and the active pipeline could not be safely disposed. Model was not marked ready. Verification: " + detail + "; disposal: " + String(disposeError && disposeError.message || disposeError).slice(0, 160));
    }
    throw new Error("Model artifact verification could not be completed; the model was not marked ready. " + detail);
  }

  if (verify.failed.length) {
    const failures = verify.failed.slice(0, 8).join(", ");
    try { await rdtDisposeActivePipelineForRetry(); }
    catch (disposeError) {
      throw new Error("Model integrity check failed and the active pipeline could not be safely disposed. " + failures + "; disposal: " + String(disposeError && disposeError.message || disposeError).slice(0, 160));
    }
    throw new Error("Model integrity check failed; the model was not marked ready: " + failures);
  }

  rdtSetOperationStage("model-ready", { effectiveDevice: currentDevice, modelId: currentModelId, fullyCached: cached, verifiedFileCount: verify.checked, sizeVerifiedFileCount: verify.sizeChecked, skippedVerificationCount: verify.skipped });
  reply({

    id,

    type: "ready",

    modelId,

    device: currentDevice,

    cached,

    verified: verify.checked,

    skipped: verify.skipped,

    sizeVerified: verify.sizeChecked,

    cacheState: cache.state || "unknown",

    missing: cached ? [] : (cache.missing || [])

  });

}

async function rdtCountCachedResponseBytes(response, expectedBytes, onProgress) {
  const clone = response.clone();
  if (clone.body && typeof clone.body.getReader === "function") {
    const reader = clone.body.getReader();
    let total = 0;
    let lastProgressAt = 0;
    const emitProgress = (force = false) => {
      if (typeof onProgress !== "function") return;
      const now = Date.now();
      if (!force && now - lastProgressAt < 300) return;
      lastProgressAt = now;
      try { onProgress(total); } catch {}
    };
    try {
      while (true) {
        const part = await reader.read();
        if (part.done) break;
        total += part.value ? part.value.byteLength : 0;
        emitProgress(false);
        // A size mismatch is already proven; stop early instead of reading an
        // unexpectedly huge/corrupt cache entry into memory.
        if (Number.isFinite(Number(expectedBytes)) && Number(expectedBytes) >= 0 && total > Number(expectedBytes)) {
          emitProgress(true);
          try { await reader.cancel(); } catch {}
          return total;
        }
      }
      emitProgress(true);
      return total;
    } finally { try { reader.releaseLock(); } catch {} }
  }
  const blob = await clone.blob();
  if (typeof onProgress === "function") { try { onProgress(blob.size); } catch {} }
  return blob.size;
}

async function rdtInspectOnnxArtifactCache(modelId, revision, device, variant, expected, evictInvalid, deepHashLarge = false) {
  const report = {
    capturedAt: new Date().toISOString(),
    modelId: String(modelId || "").slice(0, 120),
    revision: /^[0-9a-f]{40}$/i.test(String(revision || "")) ? String(revision) : null,
    strategy: deepHashLarge
      ? "selected-onnx-file-size-and-sha256-check-including-large-file"
      : "selected-onnx-file-size-and-small-file-sha256-check",
    deepHashLargeFilesChecked: !!deepHashLarge,
    inspectionPurpose: evictInvalid ? "integrity-audit-and-selective-repair" : "read-only-cache-inspection",
    files: [],
    evictedFiles: []
  };
  try {
    if (!self.caches) { report.error = "cache-storage-unavailable"; return report; }
    const cache = await caches.open("transformers-cache");
    const selected = expectedFilesForVariant(modelId, device, variant, expected)
      .filter(f => f && typeof f.path === "string" && f.path.startsWith("onnx/"));
    for (const f of selected) {
      const exactUrl = cacheUrlFor(modelId, revision, f.path);
      // Inspect and, if needed, evict under the same key lock used by Cache.match/put.
      // This prevents another tab from replacing a valid entry between the check and delete.
      const item = await rdtWithCacheEntryLock(exactUrl, evictInvalid ? "inspect-and-repair" : "inspect", async () => {
        const matchRequest = exactUrl;
        const response = await cache.match(exactUrl);
        const responseOk = rdtIsSuccessfulCacheResponse(response);
        const result = {
          path: f.path,
          present: responseOk,
          httpStatus: response ? Number(response.status) || 0 : null,
          responseStatusValid: responseOk,
          expectedBytes: Number.isFinite(Number(f.size)) ? Number(f.size) : null,
          actualBytes: null,
          sizeMatches: null,
          sha256Checked: false,
          sha256Matches: null,
          cacheEntryEvicted: false
        };
        if (!responseOk) {
          result.invalidReason = response ? "cached-response-not-http-200" : "exact-cache-entry-missing";
          if (response && evictInvalid) {
            try { result.cacheEntryEvicted = await cache.delete(matchRequest); }
            catch (e) { result.evictError = String(e && e.message || e).slice(0, 180); }
          }
          return result;
        }
        try {
          result.actualBytes = await rdtCountCachedResponseBytes(response, result.expectedBytes);
          if (result.expectedBytes !== null) result.sizeMatches = result.actualBytes === result.expectedBytes;
        } catch (e) {
          result.readError = String(e && e.message || e).slice(0, 180);
        }
        // Hash only small ONNX artifacts to keep peak memory bounded on low-RAM devices.
        if (result.sizeMatches === true && result.expectedBytes !== null && (result.expectedBytes <= 12 * 1024 * 1024 || deepHashLarge) && typeof f.sha256 === "string" && typeof crypto !== "undefined" && crypto.subtle) {
          try {
            const bytes = await response.clone().arrayBuffer();
            const digest = await crypto.subtle.digest("SHA-256", bytes);
            const hex = Array.from(new Uint8Array(digest)).map(b => b.toString(16).padStart(2, "0")).join("");
            result.sha256Checked = true;
            result.sha256Matches = hex.toLowerCase() === f.sha256.toLowerCase();
          } catch (e) {
            result.sha256Error = String(e && e.message || e).slice(0, 180);
          }
        }
        const invalid = result.sizeMatches !== true ||
          (result.sha256Checked && result.sha256Matches !== true) ||
          !!result.readError || !!result.sha256Error;
        if (invalid && evictInvalid) {
          try {
            await cache.delete(matchRequest);
            if (matchRequest !== exactUrl) await cache.delete(exactUrl);
            result.cacheEntryEvicted = true;
          } catch (e) {
            result.evictError = String(e && e.message || e).slice(0, 180);
          }
        }
        return result;
      });
      if (item.cacheEntryEvicted) report.evictedFiles.push(f.path);
      report.files.push(item);
    }
  } catch (e) {
    report.error = String(e && e.message || e).slice(0, 240);
  }
  return report;
}

async function rdtSha256ResponseHex(response) {
  const bytes = await response.arrayBuffer();
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest)).map(b => b.toString(16).padStart(2, "0")).join("");
}

async function rdtPrefetchMissingOnnxArtifact(id, modelId, revision, file, deepHashLarge, report) {
  const exactUrl = cacheUrlFor(modelId, revision, file.path);
  const expectedBytes = Number.isFinite(Number(file.size)) ? Number(file.size) : null;
  return rdtWithCacheEntryLock(exactUrl, "prefetch-missing-onnx", async () => {
    const cache = await caches.open("transformers-cache");
    // Re-check after acquiring the same per-key cross-tab lock. If another tab
    // finished downloading while we waited, use its complete cache entry.
    const existing = await cache.match(exactUrl);
    if (existing) {
      const row = {
        path: file.path, present: true, expectedBytes, actualBytes: null,
        sizeMatches: null, sha256Checked: false, sha256Matches: null,
        cacheEntryEvicted: false, cacheSource: "existing-exact-cache-key",
        downloadedBeforePipeline: false
      };
      report.files.push(row);
      return row;
    }

    const row = {
      path: file.path, present: false, expectedBytes, actualBytes: null,
      sizeMatches: null, sha256Checked: false, sha256Matches: null,
      cacheEntryEvicted: false, cacheSource: "missing-before-prefetch",
      downloadedBeforePipeline: false, attempts: []
    };
    if (expectedBytes === null || expectedBytes <= 0) {
      row.error = "pinned-expected-byte-size-unavailable";
      report.files.push(row);
      throw new Error("EasyWhisper cannot safely prefetch " + file.path + ": pinned expected byte size is unavailable.");
    }

    let lastError = null;
    for (let attempt = 1; attempt <= 2; attempt++) {
      let putPromise = null;
      try {
        reply({
          id, type: "progress", phase: "model-file-preflight",
          file: file.path, loaded: 0, total: expectedBytes, progress: 0,
          note: "Preparing the missing Whisper model file before opening the WASM session."
        });
        const response = await rdtHfAwareFetch(exactUrl, { cache: "no-store" });
        if (!response || !response.ok || response.status !== 200) {
          throw new Error("unexpected-model-file-http-status:" + (response ? response.status : "no-response"));
        }
        // The shared response-stream wrapper reports live network bytes.
        // This independent reader remains solely for the exact size check.
        const countPromise = rdtCountCachedResponseBytes(
          response.clone(), expectedBytes
        );
        const shouldHash = !!(file.sha256 && typeof crypto !== "undefined" && crypto.subtle &&
          (expectedBytes <= 12 * 1024 * 1024 || deepHashLarge));
        const hashPromise = shouldHash ? rdtSha256ResponseHex(response.clone()) : Promise.resolve(null);
        // Cache.put and byte counting run concurrently to avoid accumulating the
        // whole 30.7 MB decoder in a second memory buffer. Readers are blocked by
        // the same lock until the complete size/hash checks have finished.
        const cacheClone = response.clone();
        const cacheHeaders = new Headers(cacheClone.headers);
        // The entry remains hidden behind this exact-key lock until the
        // streamed byte count is checked against this pinned manifest size.
        const responseEncoding = String(
          cacheHeaders.get("content-encoding") || ""
        ).trim();
        if (responseEncoding && !/^identity$/i.test(responseEncoding)) {
          cacheHeaders.delete("content-encoding");
        }
        cacheHeaders.set("content-length", String(expectedBytes));
        cacheHeaders.set("x-rdt-verified-body-length", "1");
        const cacheResponse = new Response(cacheClone.body, {
          status: cacheClone.status,
          statusText: cacheClone.statusText,
          headers: cacheHeaders
        });
        putPromise = cache.put(exactUrl, cacheResponse);
        const [actualBytes, hashHex] = await Promise.all([countPromise, hashPromise, putPromise]).then(([actual, hash]) => [actual, hash]);
        row.actualBytes = actualBytes;
        row.sizeMatches = actualBytes === expectedBytes;
        if (shouldHash) {
          row.sha256Checked = true;
          row.sha256Matches = String(hashHex).toLowerCase() === String(file.sha256).toLowerCase();
        }
        if (row.sizeMatches !== true) {
          await cache.delete(exactUrl);
          throw new Error("download-size-mismatch:expected=" + expectedBytes + ":actual=" + actualBytes);
        }
        if (row.sha256Checked && row.sha256Matches !== true) {
          await cache.delete(exactUrl);
          throw new Error("download-sha256-mismatch:" + file.path);
        }
        row.present = true;
        row.cacheEntryEvicted = false;
        row.cacheSource = "downloaded-and-verified-before-pipeline";
        row.downloadedBeforePipeline = true;
        row.attempts.push({ attempt, status: "verified", actualBytes });
        row.attemptCount = attempt;
        report.prefetchAttempts.push({ path: file.path, attempt, status: "verified", actualBytes });
        report.files.push(row);
        return row;
      } catch (error) {
        lastError = String(error && error.message || error).slice(0, 300);
        const safeLastError = rdtSanitizeWorkerErrorText(lastError, 300);
        try { if (putPromise) await putPromise; } catch {}
        try { await cache.delete(exactUrl); } catch {}
        row.attempts.push({ attempt, status: "failed", error: safeLastError });
        report.prefetchAttempts.push({ path: file.path, attempt, status: "failed", error: safeLastError });
        if (attempt < 2) await new Promise(resolve => setTimeout(resolve, 300));
      }
    }
    row.error = lastError ? rdtSanitizeWorkerErrorText(lastError, 300) : "download-failed";
    row.present = false;
    report.files.push(row);
    throw new Error("EasyWhisper could not download and verify " + file.path + " after two attempts. " + row.error);
  });
}

async function rdtRefreshModelCacheSummary(modelId, revision, device, variant, expected, source) {
  const cacheExpected = expectedFilesForVariant(modelId, device, variant, expected);
  const inspection = await inspectModelCache(modelId, revision, cacheExpected);
  const files = Array.isArray(cacheExpected) ? cacheExpected.filter(f => f && f.path) : [];
  const metadataListed = files.some(f => !String(f.path).startsWith("onnx/"));
  const requiredMetadataCount = metadataListed ? 0 : REQUIRED_META.length;
  const expectedFileCount = files.length + requiredMetadataCount;
  const missingFileCount = Array.isArray(inspection.missing) ? inspection.missing.length : null;
  const presentFileCount = missingFileCount === null ? null : Math.max(0, expectedFileCount - missingFileCount);
  const summary = {
    state: String(inspection.state || "unknown"),
    expectedFileCount,
    presentFileCount,
    missingFileCount,
    fullyCached: inspection.state === "full",
    online: typeof navigator === "undefined" ? true : navigator.onLine !== false,
    checkedAt: new Date().toISOString(),
    source: String(source || "cache-inspection").slice(0, 80),
    missing: Array.isArray(inspection.missing) ? inspection.missing.slice(0, 12) : []
  };
  rdtModelCacheSummary = summary;
  return summary;
}

async function rdtEnsureLegacyWasmArtifactsCached(id, modelId, revision, variant, expected) {
  if (rdtBenchmarkCacheOnlyActive) {
    // handleLoad has already verified every manifest-selected file is present.
    // A benchmark must skip the normal legacy prefetch path entirely, even when
    // cached, rather than opening Cache Storage or performing repair/download work.
    const cacheOnlyReport = {
      capturedAt: new Date().toISOString(),
      modelId: String(modelId || "").slice(0, 120),
      revision: /^[0-9a-f]{40}$/i.test(String(revision || "")) ? String(revision) : null,
      strategy: "benchmark-cache-only-readonly",
      files: [], evictedFiles: [], prefetchAttempts: [],
      preflight: { started: false, completed: true, skipped: "benchmark-cache-only; full cache inspection already succeeded" }
    };
    rdtLastOnnxArtifactCacheCheck = cacheOnlyReport;
    return cacheOnlyReport;
  }
  const report = {
    capturedAt: new Date().toISOString(),
    modelId: String(modelId || "").slice(0, 120),
    revision: /^[0-9a-f]{40}$/i.test(String(revision || "")) ? String(revision) : null,
    strategy: "legacy-wasm-prefetch-missing-selected-onnx-before-session",
    files: [], evictedFiles: [], prefetchAttempts: [],
    preflight: { started: true, completed: false, deepHashLarge: !!rdtDeepHashLargeOnNextLegacyRetry }
  };
  rdtLastOnnxArtifactCacheCheck = report;
  try {
    if (!self.caches || typeof caches.open !== "function") {
      report.preflight.skipped = "cache-storage-unavailable";
      report.preflight.completed = true;
      return report;
    }
    const selected = expectedFilesForVariant(modelId, "wasm", variant, expected)
      .filter(f => f && typeof f.path === "string" && f.path.startsWith("onnx/") && Number.isFinite(Number(f.size)));
    if (!selected.length) {
      report.preflight.skipped = "no-pinned-onnx-artifact-list";
      report.preflight.completed = true;
      return report;
    }
    const deepHashLarge = !!rdtDeepHashLargeOnNextLegacyRetry;
    rdtDeepHashLargeOnNextLegacyRetry = false;
    report.preflight.deepHashLarge = deepHashLarge;
    const results = await Promise.allSettled(selected.map(file => rdtPrefetchMissingOnnxArtifact(id, modelId, revision, file, deepHashLarge, report)));
    const failed = results.find(result => result.status === "rejected");
    if (failed) throw failed.reason;
    report.preflight.completed = true;
    report.preflight.filesFetched = report.prefetchAttempts.filter(x => x.status === "verified").map(x => x.path).filter((v, i, a) => a.indexOf(v) === i);
    report.cacheStatusAfterPrefetch = await rdtRefreshModelCacheSummary(modelId, revision, "wasm", variant, expected, "post-legacy-wasm-prefetch");
    return report;
  } catch (error) {
    report.preflight.completed = false;
    report.preflight.error = rdtSanitizeWorkerErrorText(String(error && error.message || error), 500);
    try { report.cacheStatusAfterPrefetch = await rdtRefreshModelCacheSummary(modelId, revision, "wasm", variant, expected, "failed-legacy-wasm-prefetch"); } catch {}
    throw error;
  }
}

async function verifySmallFiles(modelId, revision, expected) {
  const MAX_HASH_BYTES = 10 * 1024 * 1024;

  let checked = 0;
  let skipped = 0;
  let sizeChecked = 0;
  const failed = [];
  const files = [];
  let activeResult = null;

  try {
    if (!self.caches || typeof caches.open !== "function") {
      throw new Error("Cache Storage is unavailable; model artifacts cannot be verified.");
    }
    if (!Array.isArray(expected) || !expected.length) {
      throw new Error("The selected model artifact inventory is unavailable; refusing model-ready.");
    }

    const cache = await caches.open("transformers-cache");

    for (const file of expected) {
      activeResult = null;
      const result = {
        path: String(file && file.path || "<invalid-manifest-entry>"),
        expectedBytes: file && Number.isFinite(Number(file.size))
          ? Number(file.size) : null,
        actualBytes: null,
        sizeChecked: false,
        sizeMatches: null,
        sha256Checked: false,
        sha256Matches: null,
        sizeOnly: false,
        verification: "not-run",
        status: "not-run",
        sha256SkipReason: null,
        reason: null
      };
      activeResult = result;

      if (!file || typeof file.path !== "string" ||
          !/^onnx\/[A-Za-z0-9_.\/-]+$/.test(file.path) ||
          !Number.isSafeInteger(Number(file.size)) || Number(file.size) <= 0 ||
          typeof file.sha256 !== "string" || !/^[a-f0-9]{64}$/i.test(file.sha256)) {
        result.reason = "invalid-pinned-manifest-entry";
        result.sha256SkipReason = "invalid-pinned-manifest-entry";
        files.push(result);
        failed.push(result.path + ":invalid-pinned-manifest-entry");
        continue;
      }

      const response = await cache.match(cacheUrlFor(modelId, revision, file.path));

      if (!rdtIsSuccessfulCacheResponse(response)) {
        result.reason = "missing-or-non-200-cache-response";
        result.sha256SkipReason = "cache-entry-unavailable";
        files.push(result);
        failed.push(file.path + ":missing-or-non-200-cache-response");
        continue;
      }

      const expectedBytes = Number(file.size);
      result.expectedBytes = expectedBytes;

      if (expectedBytes > MAX_HASH_BYTES) {
        // Large artifacts remain on the bounded-memory streaming path.
        // Do not buffer the 30.7 MB Whisper Tiny decoder for a success-path hash.
        const actualBytes = await rdtCountCachedResponseBytes(response, expectedBytes);

        result.actualBytes = actualBytes;
        result.sizeChecked = true;
        result.sizeMatches = actualBytes === expectedBytes;
        result.verification = "size-only";

        if (!result.sizeMatches) {
          result.status = "mismatch";
          result.reason = "large-artifact-size-mismatch";
          result.sha256SkipReason = "size-mismatch-prevents-hash";
          failed.push(
            file.path + ":large-artifact-size-mismatch:expected="
            + expectedBytes + ":actual=" + actualBytes
          );
        } else {
          sizeChecked++;
          skipped++;
          result.status = "skipped";
          result.sizeOnly = true;
          result.reason = "size-only-verification";
          result.sha256SkipReason =
            "artifact-exceeds-10-MiB-memory-safe-hash-limit";
        }

        files.push(result);
        continue;
      }

      const bytes = await response.clone().arrayBuffer();

      result.actualBytes = bytes.byteLength;
      result.sizeChecked = true;
      result.sizeMatches = bytes.byteLength === expectedBytes;

      if (!result.sizeMatches) {
        result.status = "mismatch";
        result.verification = "size-check";
        result.reason = "cached-size-mismatch";
        result.sha256SkipReason = "cached-size-mismatch-prevents-hash";
        files.push(result);
        failed.push(
          file.path + ":cached-size-mismatch:expected="
          + expectedBytes + ":actual=" + bytes.byteLength
        );
        continue;
      }

      if (typeof crypto === "undefined" || !crypto.subtle ||
          typeof crypto.subtle.digest !== "function") {
        result.verification = "size-only";
        result.sizeOnly = true;
        result.reason = "sha256-verification-unavailable";
        result.sha256SkipReason = "sha256-api-unavailable";
        files.push(result);
        throw new Error("SHA-256 verification is unavailable in this secure context.");
      }

      let hash;
      try {
        hash = await crypto.subtle.digest("SHA-256", bytes);
      } catch (error) {
        result.verification = "not-run";
        result.status = "not-run";
        result.reason = "sha256-digest-error";
        result.sha256SkipReason = "sha256-digest-error";
        files.push(result);
        throw error;
      }

      const hex = Array.from(new Uint8Array(hash))
        .map(byte => byte.toString(16).padStart(2, "0")).join("");

      sizeChecked++;
      result.sha256Checked = true;
      result.sha256Matches = hex.toLowerCase() === file.sha256.toLowerCase();
      result.verification = "sha256";

      if (result.sha256Matches) {
        checked++;
        result.status = "verified";
      } else {
        result.status = "mismatch";
        result.reason = "sha256-mismatch";
        failed.push(file.path + ":sha256-mismatch");
      }

      files.push(result);
    }

    const sha256CoverageComplete = files.length === expected.length &&
      files.every(file =>
        file.sha256Checked === true && file.sha256Matches === true
      );

    return {
      checked,
      skipped,
      sizeChecked,
      failed,
      files,
      sha256CoverageComplete,
      status: failed.length
        ? "failed"
        : skipped
          ? "passed-with-skips"
          : "passed"
    };
  } catch (verificationError) {
    const detail = String(
      verificationError && verificationError.message || verificationError
    ).slice(0, 260);

    if (activeResult) {
      activeResult.error = detail;

      if (!activeResult.reason) {
        activeResult.reason = "verification-exception";
        if (activeResult.status === "not-run") {
          activeResult.status = "error";
        }
      }

      if (files[files.length - 1] !== activeResult) {
        files.push(activeResult);
      }

      if (!failed.some(entry => entry.indexOf(activeResult.path + ":") === 0)) {
        failed.push(activeResult.path + ":verification-exception");
      }
    }

    const verificationState = {
      checked,
      skipped,
      sizeChecked,
      failed: failed.slice(),
      files: files.map(file => ({ ...file })),
      sha256CoverageComplete: false,
      status: "error"
    };

    let diagnosticError = verificationError;
    if (
      !diagnosticError ||
      (typeof diagnosticError !== "object" &&
       typeof diagnosticError !== "function")
    ) {
      diagnosticError = new Error(detail || "Artifact verification failed.");
    }

    let attached = false;
    try {
      diagnosticError.verificationState = verificationState;
      attached = diagnosticError.verificationState === verificationState;
    } catch {}

    if (!attached) {
      const wrappedError = new Error(
        detail || "Artifact verification failed."
      );
      wrappedError.verificationState = verificationState;
      diagnosticError = wrappedError;
    }

    throw diagnosticError;
  }
}
function normalizeAudio(payloadAudio) {

  if (payloadAudio instanceof Float32Array) return payloadAudio;
  // Keep long captures compact in transit and memory. Convert each inference
  // window to Float32 before it reaches Transformers.js, which expects Float32.
  if (payloadAudio instanceof Int16Array) return payloadAudio;

  if (payloadAudio instanceof ArrayBuffer) return new Float32Array(payloadAudio);

  if (ArrayBuffer.isView(payloadAudio)) {
    if (payloadAudio.BYTES_PER_ELEMENT === 2) {
      const n = Math.floor(payloadAudio.byteLength / 2);
      return new Int16Array(payloadAudio.buffer, payloadAudio.byteOffset, n);
    }
    return new Float32Array(payloadAudio.buffer, payloadAudio.byteOffset, Math.floor(payloadAudio.byteLength / 4));
  }

  if (Array.isArray(payloadAudio)) return Float32Array.from(payloadAudio);

  throw new Error("run: missing audio Float32Array or Int16Array");

}

function toFloat32Audio(audio) {
  if (!(audio instanceof Int16Array)) return audio;
  const out = new Float32Array(audio.length);
  for (let i = 0; i < audio.length; i++) out[i] = audio[i] / 32768.0;
  return out;
}

function inferenceWindow(audio, start, end) {
  const slice = audio.subarray(start, end);
  return slice instanceof Int16Array ? toFloat32Audio(slice) : slice;
}

function mergeTextPieces(pieces) {

  let out = "";

  for (const raw of pieces) {

    const next = String(raw || "").trim();

    if (!next) continue;

    if (!out) { out = next; continue; }

    // Improved overlap removal: handles both spaced languages and CJK (no spaces).

    // For CJK, we compare character overlap, not word overlap.

    const isCjk = /[\u4e00-\u9fff]/.test(out.slice(-20) + next.slice(0,20));

    if (isCjk) {

      const a = out.replace(/\s+/g, "");

      const b = next.replace(/\s+/g, "");

      let overlap = 0;

      const max = Math.min(80, a.length, b.length);

      for (let n = max; n >= 6; n--) {

        if (a.slice(-n) === b.slice(0, n)) { overlap = n; break; }

      }

      if (overlap > 0) {

        // Remove overlap from next, preserving original spacing handling

        let trimmed = next;

        let removed = 0;

        while (removed < overlap && trimmed.length) {

          if (/\s/.test(trimmed[0])) { trimmed = trimmed.slice(1); continue; }

          trimmed = trimmed.slice(1);

          removed++;

        }

        out += trimmed.replace(/^\s+/, "");

      } else {

        out += next;

      }

    } else {

      const a = out.toLocaleLowerCase();

      const b = next.toLocaleLowerCase();

      let overlap = 0;

      const max = Math.min(140, a.length, b.length);

      for (let n = max; n >= 12; n--) {

        if (a.slice(-n).replace(/\s+/g, " ") === b.slice(0, n).replace(/\s+/g, " ")) { overlap = n; break; }

      }

      out += overlap ? next.slice(overlap).replace(/^\s+/, " ") : " " + next;

    }

  }

  return out.trim();

}

async function rdtTranscribeWithLivenessHeartbeat(id,input,opts,batchIndex,batchTotal){
  const startedAt = performance.now();
  let heartbeatTimer = null;
  try{
    heartbeatTimer = setInterval(()=>{
      try{
        reply({
          id,
          type:"progress",
          phase:"inference-heartbeat",
          elapsedMs:Math.max(0,Math.round(performance.now()-startedAt)),
          batchIndex,
          batchTotal,
          note:"Worker event loop is responsive during inference; token-level progress is unavailable."
        });
      }catch(e){}
    },15000);
    return await transcriber(input,opts);
  }finally{
    if(heartbeatTimer !== null){
      clearInterval(heartbeatTimer);
      heartbeatTimer = null;
    }
  }
}

async function runBatchedInference(id, audio, opts) {

  const BATCH_SAMPLES = 60 * 16000;

  const OVERLAP_SAMPLES = 2 * 16000;

  const total = Math.max(1, Math.ceil(audio.length / BATCH_SAMPLES));

  const textPieces = [];

  const allChunks = [];

  let elapsedMs = 0;

  let allHaveChunks = true;

  reply({ id, type: "progress", phase: "inference-start", progress: 0, batchIndex: 0, batchTotal: total, note: total > 1 ? `Processing ${total} audio batches` : "Transcription in progress" });

  for (let i = 0; i < total; i++) {

    const coreStart = i * BATCH_SAMPLES;

    const inputStart = Math.max(0, coreStart - (i > 0 ? OVERLAP_SAMPLES : 0));

    const coreEnd = Math.min(audio.length, coreStart + BATCH_SAMPLES);

    const inputEnd = Math.min(audio.length, coreEnd + (i < total - 1 ? OVERLAP_SAMPLES : 0));

    const input = inferenceWindow(audio, inputStart, inputEnd);

    const started = performance.now();
    rdtSetOperationStage("onnx-inference-call", {
      batchIndex: i + 1,
      batchTotal: total,
      windowDurationSeconds: Math.round((input.length / 16000) * 1000) / 1000,
      effectiveDevice: currentDevice,
      modelId: currentModelId,
      resolvedLanguage: opts && opts.language ? opts.language : "auto"
    });

    const result = await rdtTranscribeWithLivenessHeartbeat(id,input,opts,i+1,total);

    elapsedMs += performance.now() - started;

    const chunks = (result && Array.isArray(result.chunks)) ? result.chunks : [];

    if (!chunks.length) allHaveChunks = false;

    if (chunks.length) {

      for (const c of chunks) {

        const ts = Array.isArray(c.timestamp) ? c.timestamp : [null, null];

        // Drop chunks wholly inside the overlap at the start of later batches.

        // Exception: keep chunk if it has no end timestamp (final chunk) to avoid dropping last word.

        if (i > 0 && ts[1] != null && ts[1] <= (coreStart - inputStart) / 16000) continue;

        const start = ts[0] == null ? null : ts[0] + inputStart / 16000;

        const end = ts[1] == null ? null : ts[1] + inputStart / 16000;

        allChunks.push({ text: c.text || "", timestamp: [start, end] });

      }

    }

    textPieces.push((result && result.text) || "");

    reply({

      id, type: "progress", phase: "inference-progress",

      progress: Math.min(99, Math.round(((i + 1) / total) * 100)),

      batchIndex: i + 1, batchTotal: total,

      note: total > 1 ? `Batch ${i + 1} of ${total}` : "Transcription in progress"

    });

  }

  // Preserve pipeline's formatted full text when single batch; for multi-batch stitch from chunk text

  // where available to avoid replaying overlap. If chunks exist, prefer them to avoid missing final words

  // that mergeTextPieces might drop.

  let text;

  if (total === 1) {

    text = String(textPieces[0] || "");

    // If chunks provide more coverage (e.g., final word only in chunks), use chunk-joined text when longer

    if (allHaveChunks && allChunks.length) {

      const chunkText = allChunks.map(c => c.text || "").join("").trim();

      // Heuristic: if chunkText is longer or pipeline text is empty, prefer chunkText to avoid omitted final words

      if (chunkText && chunkText.length > text.length) text = chunkText;

    }

  } else {

    text = (allHaveChunks && allChunks.length ? allChunks.map(c => c.text || "").join("").trim() : mergeTextPieces(textPieces));

  }

  return { text, chunks: allChunks, elapsedMs, durationSec: audio.length / 16000 };

}

async function runBatchedInferenceAuto(id, audio, baseOpts, detectedLangRef) {

  // For auto (mixed Chinese+English), detect language per 30s window and transcribe with that language

  // This allows code-switching: Chinese 30s chunk -> chinese, English chunk -> english

  const BATCH_SAMPLES = 30 * 16000; // smaller batch for better language switching

  const OVERLAP_SAMPLES = 2 * 16000;

  const total = Math.max(1, Math.ceil(audio.length / BATCH_SAMPLES));

  const textPieces = [];

  const allChunks = [];

  let elapsedMs = 0;

  let allHaveChunks = true;

  let detectedLanguages = [];
  let lastDetectedBatchLang = null;

  reply({ id, type: "progress", phase: "inference-start", progress: 0, batchIndex: 0, batchTotal: total, note: total > 1 ? `Auto-detect mixed: ${total} batches` : "Transcription in progress (auto)" });

  for (let i = 0; i < total; i++) {

    const coreStart = i * BATCH_SAMPLES;

    const inputStart = Math.max(0, coreStart - (i > 0 ? OVERLAP_SAMPLES : 0));

    const coreEnd = Math.min(audio.length, coreStart + BATCH_SAMPLES);

    const inputEnd = Math.min(audio.length, coreEnd + (i < total - 1 ? OVERLAP_SAMPLES : 0));

    const input = inferenceWindow(audio, inputStart, inputEnd);

    // Detect language for this batch (use first 15s of batch for detection to be fast)

    const detectSlice = input.length > 15 * 16000 ? input.subarray(0, 15 * 16000) : input;

    let batchLang = null;

    try { batchLang = await detectAudioLanguage(detectSlice, id); } catch (e) {}
    // If the first half of a segment is silent/noisy, try a separate later window once.
    if (!batchLang && input.length > 15 * 16000) {
      try { batchLang = await detectAudioLanguage(input.subarray(input.length - 15 * 16000), id); } catch (e) {}
    }
    if (!batchLang && lastDetectedBatchLang) {
      batchLang = lastDetectedBatchLang;
      reply({ id, type: "progress", phase: "language-detection-reused", note: `Could not identify batch ${i+1}; continuing with the last detected language (${batchLang}).`, batchIndex: i+1 });
    }
    if (!batchLang) {
      throw new Error("EasyWhisper couldn't identify the spoken language in the first audio segment. It did not force English. Choose the spoken language in Settings and retry, or reload the model and try Auto Detect again.");
    }
    lastDetectedBatchLang = batchLang;

    // Sanitize: strip < > | wrappers

    batchLang = String(batchLang).replace(/<\|/g, "").replace(/\|>/g, "").replace(/[<|>]/g, "").replace(/\|/g, "").trim().toLowerCase();

    if (batchLang === "zh" || batchLang === "zh-cn" || batchLang === "zh-tw") batchLang = "chinese";

    if (batchLang === "en") batchLang = "english";

    detectedLanguages.push(batchLang);

    const opts = { ...baseOpts, language: batchLang };

    reply({ id, type: "progress", phase: "detecting-language", note: `Batch ${i+1}/${total} detected as ${batchLang}`, language: batchLang, batchIndex: i+1 });

    const started = performance.now();

    const result = await rdtTranscribeWithLivenessHeartbeat(id,input,opts,i+1,total);

    elapsedMs += performance.now() - started;

    const chunks = (result && Array.isArray(result.chunks)) ? result.chunks : [];

    if (!chunks.length) allHaveChunks = false;

    if (chunks.length) {

      for (const c of chunks) {

        const ts = Array.isArray(c.timestamp) ? c.timestamp : [null, null];

        if (i > 0 && ts[1] != null && ts[1] <= (coreStart - inputStart) / 16000) continue;

        const start = ts[0] == null ? null : ts[0] + inputStart / 16000;

        const end = ts[1] == null ? null : ts[1] + inputStart / 16000;

        allChunks.push({ text: c.text || "", timestamp: [start, end], language: batchLang });

      }

    }

    textPieces.push((result && result.text) || "");

    reply({

      id, type: "progress", phase: "inference-progress",

      progress: Math.min(99, Math.round(((i + 1) / total) * 100)),

      batchIndex: i + 1, batchTotal: total,

      note: `Batch ${i + 1} of ${total} (${batchLang})`

    });

  }

  let text;

  if (total === 1) {

    text = String(textPieces[0] || "");

    if (allHaveChunks && allChunks.length) {

      const chunkText = allChunks.map(c => c.text || "").join("").trim();

      if (chunkText && chunkText.length > text.length) text = chunkText;

    }

  } else {

    text = (allHaveChunks && allChunks.length ? allChunks.map(c => c.text || "").join("").trim() : mergeTextPieces(textPieces));

  }

  if (detectedLangRef) detectedLangRef.value = detectedLanguages.join(",");

  return { text, chunks: allChunks, elapsedMs, durationSec: audio.length / 16000, detectedLanguages };

}





function rdtCollectTokenIds(value, out) {
  if (value == null || !out) return;
  try {
    if (value && typeof value.tolist === "function") {
      const listed = value.tolist();
      if (listed !== value) { rdtCollectTokenIds(listed, out); return; }
    }
  } catch (e) {}
  if (Array.isArray(value)) {
    for (const item of value) rdtCollectTokenIds(item, out);
  } else if (
    (typeof value === "number" || typeof value === "bigint") &&
    Number.isFinite(Number(value))
  ) {
    // Transformers.js 3.7.1 returns int64 token tensors backed by BigInt64Array.
    // Tensor.tolist() preserves BigInt elements, so normalize IDs before mapping.
    out.push(Number(value));
  }
}

async function rdtDecodeWhisperLanguageToken(tokenId) {
  const tokenizer = transcriber && (transcriber.tokenizer || transcriber.processor && transcriber.processor.tokenizer);
  if (!tokenizer) return null;
  const parse = value => {
    const m = String(value || "").match(/<\|([a-z]{2,3}(?:-[a-z0-9]+)?)\|>/i);
    return m ? m[1].toLowerCase() : null;
  };
  try {
    if (typeof tokenizer.decode === "function") {
      const decoded = await tokenizer.decode([Number(tokenId)], { skip_special_tokens: false });
      const lang = parse(decoded);
      if (lang) return lang;
    }
  } catch (e) {}
  try {
    const convert = tokenizer.convert_ids_to_tokens || tokenizer.convertIdsToTokens;
    if (typeof convert === "function") {
      const token = await convert.call(tokenizer, [Number(tokenId)]);
      const lang = parse(Array.isArray(token) ? token[0] : token);
      if (lang) return lang;
    }
  } catch (e) {}
  return null;
}

function rdtCollapseCjkRepeatedRuns(value) {
  const source = String(value || "");
  return source.replace(/[\u3400-\u4DBF\u4E00-\u9FFF\uF900-\uFAFF]{12,}/g, run => {
    const chars = Array.from(run);
    const out = [];
    let i = 0, collapsedAny = false;
    while (i < chars.length) {
      let chosenLen = 0, chosenRuns = 0;
      const maxLen = Math.min(12, Math.floor((chars.length - i) / 4));
      for (let n = 2; n <= maxLen; n++) {
        let reps = 1;
        while (i + (reps + 1) * n <= chars.length) {
          let same = true;
          for (let k = 0; k < n; k++) {
            if (chars[i + k] !== chars[i + reps * n + k]) { same = false; break; }
          }
          if (!same) break;
          reps++;
        }
        if (reps >= 4 && n * reps >= 12) { chosenLen = n; chosenRuns = reps; break; }
      }
      if (chosenLen) { out.push(chars.slice(i, i + chosenLen).join("")); i += chosenLen * chosenRuns; collapsedAny = true; }
      else {
        // Also catch noisy loop variants such as 我们的我们我们的我们 on long Han runs.
        // Require 8+ copies, short gaps, and a 24-character span to avoid touching normal text.
        let nearLen = 0, nearEnd = 0;
        for (let n = 2; n <= Math.min(4, chars.length - i); n++) {
          let reps = 1, lastEnd = i + n, pos = i + n;
          while (pos + n <= chars.length) {
            let found = -1;
            const stop = Math.min(chars.length - n, pos + 2);
            for (let j = pos; j <= stop; j++) {
              let same = true;
              for (let k = 0; k < n; k++) if (chars[i + k] !== chars[j + k]) { same = false; break; }
              if (same) { found = j; break; }
            }
            if (found < 0) break;
            reps++; lastEnd = found + n; pos = lastEnd;
          }
          if (reps >= 8 && lastEnd - i >= 24) { nearLen = n; nearEnd = lastEnd; break; }
        }
        if (nearLen) { out.push(chars.slice(i, i + nearLen).join("")); i = nearEnd; collapsedAny = true; }
        else out.push(chars[i++]);
      }
    }
    let result = out.join("");
    // Remove a short repeated tail fragment that can remain at the seam between loop shapes.
    if (collapsedAny) {
      const tailChars = Array.from(result);
      for (let n = 2; n <= 4 && tailChars.length >= n * 2; n++) {
        const tail = tailChars.slice(-n).join("");
        let duplicated = false;
        for (let j = Math.max(0, tailChars.length - n - 3); j <= tailChars.length - n * 2; j++) {
          if (tailChars.slice(j, j + n).join("") === tail && tailChars.length - n - (j + n) <= 2) { duplicated = true; break; }
        }
        if (duplicated) { result = tailChars.slice(0, -n).join(""); break; }
      }
    }
    return result;
  });
}

function rdtCleanRepeatedText(value) {
  // CJK speech may hallucinate long no-space loops; handle them before tokenization.
  let text = rdtCollapseCjkRepeatedRuns(String(value || ""));
  // Collapse only unmistakable loops: a word three or more times, or a multiword
  // phrase repeated three or more times with whitespace-only boundaries.
  text = text.replace(/\b([\p{L}\p{N}][\p{L}\p{N}'’_-]{2,})\b(?:\s+\1\b){2,}/giu, "$1");
  for (let pass = 0; pass < 8; pass++) {
    const tokens = Array.from(text.matchAll(/[\p{L}\p{N}]+(?:['’_-][\p{L}\p{N}]+)*/gu), m => ({
      raw: m[0], norm: m[0].toLocaleLowerCase(), start: m.index, end: m.index + m[0].length
    }));
    let changed = false;
    for (let i = 0; i < tokens.length && !changed; i++) {
      const maxN = Math.min(8, Math.floor((tokens.length - i) / 3));
      for (let n = maxN; n >= 2 && !changed; n--) {
        let repeats = 1;
        let blockStart = i + n;
        while (blockStart + n <= tokens.length) {
          let same = true;
          for (let j = 0; j < n; j++) {
            if (tokens[i + j].norm !== tokens[blockStart + j].norm) { same = false; break; }
            const prev = tokens[blockStart + j - 1];
            const cur = tokens[blockStart + j];
            if (j > 0 && !/^\s*$/.test(text.slice(prev.end, cur.start))) { same = false; break; }
          }
          const firstEnd = tokens[blockStart - 1].end;
          if (!same || !/^\s+$/.test(text.slice(tokens[blockStart - 1].end, tokens[blockStart].start))) break;
          repeats++;
          blockStart += n;
        }
        if (repeats >= 3) {
          const firstPhraseEnd = tokens[i + n - 1].end;
          const repeatedEnd = tokens[i + n * repeats - 1].end;
          text = text.slice(0, firstPhraseEnd) + text.slice(repeatedEnd);
          changed = true;
        }
      }
    }
    if (!changed) break;
  }
  // Collapse immediately repeated full sentences only when the sentence is substantial.
  const parts = text.split(/(?<=[.!?。！？])/u);
  if (parts.length > 1) {
    const out = [];
    for (const part of parts) {
      const norm = part.normalize("NFKC").replace(/\s+/g, " ").trim().toLocaleLowerCase();
      const prev = out.length ? out[out.length - 1] : "";
      const prevNorm = prev.normalize("NFKC").replace(/\s+/g, " ").trim().toLocaleLowerCase();
      const substantial = norm.length >= 12 || (/[一-鿿]/u.test(norm) && Array.from(norm).length >= 5);
      if (substantial && norm === prevNorm) continue;
      out.push(part);
    }
    text = out.join("");
  }
  return text.replace(/[ \t]{2,}/g, " ").trim();
}

// --- Auto language detection for Transformers.js v3 ---

// Transformers.js v3 has TODO in _retrieve_init_tokens that defaults to English when no language specified.

// Workaround from waxberry-dev/live-translate: run model.generate with only SOT token to get language token.

async function detectAudioLanguage(audio, runId) {

  try {

    if (!transcriber) {

      reply({ id: runId, type: "progress", phase: "detect-error", note: "detect: no transcriber" });

      return null;

    }

    const model = transcriber.model;

    if (!model) {

      reply({ id: runId, type: "progress", phase: "detect-error", note: "detect: no model" });

      return null;

    }

    // Processor can be under different properties depending on transformers.js version

    const processor = transcriber.processor || transcriber.feature_extractor || transcriber._feature_extractor || transcriber.processor_config;

    if (!processor) {

      reply({ id: runId, type: "progress", phase: "detect-error", note: "detect: no processor/feature_extractor found, keys: " + Object.keys(transcriber).join(",") });

      return null;

    }

    // Try to get input_features

    let input_features = null;

    try {

      const procOut = await processor(audio);

      input_features = procOut.input_features || procOut.input_values || procOut;

      // If it's a tensor-like object, keep as is

    } catch (pe) {

      // Fallback: try calling processor as function with sampling_rate

      try {

        const procOut2 = await processor(audio, { sampling_rate: 16000 });

        input_features = procOut2.input_features || procOut2;

      } catch (pe2) {

        reply({ id: runId, type: "progress", phase: "detect-error", note: "detect: processor failed: " + (rdtSanitizeWorkerErrorText(String(pe && pe.message || pe), 120) || "Unknown error") + " / " + (rdtSanitizeWorkerErrorText(String(pe2 && pe2.message || pe2), 120) || "Unknown error") });

        return null;

      }

    }

    const genConfig = model.generation_config || model.config || {};

    const sotId = genConfig.decoder_start_token_id ?? genConfig.bos_token_id ?? 50258;

    const langToId = genConfig.lang_to_id || genConfig.lang2id || {};

    reply({ id: runId, type: "progress", phase: "detect-info", note: "detect: sot=" + sotId + " lang_to_id keys=" + Object.keys(langToId).slice(0,5).join(",") + " audio_len=" + audio.length });

    let output = null;

    try {

      output = await model.generate({

        inputs: input_features,

        decoder_input_ids: [[sotId]],

        max_new_tokens: 1,

        do_sample: false,

      });

    } catch (ge) {

      // Try alternative param name: input_features instead of inputs

      try {

        output = await model.generate({

          input_features: input_features,

          decoder_input_ids: [[sotId]],

          max_new_tokens: 1,

          do_sample: false,

        });

      } catch (ge2) {

        reply({ id: runId, type: "progress", phase: "detect-error", note: "detect: generate failed: " + (rdtSanitizeWorkerErrorText(String(ge && ge.message || ge), 120) || "Unknown error") + " / alt: " + (rdtSanitizeWorkerErrorText(String(ge2 && ge2.message || ge2), 120) || "Unknown error") });

        return null;

      }

    }

    let langTokenId = null;

    try {
      const tokenIds = [];
      if (output && output.sequences != null) rdtCollectTokenIds(output.sequences, tokenIds);
      if (!tokenIds.length) rdtCollectTokenIds(output, tokenIds);
      const sotAt = tokenIds.findIndex(n => Number(n) === Number(sotId));
      const generated = sotAt >= 0 ? tokenIds.slice(sotAt + 1) : tokenIds.slice(-4);
      const idValues = new Set(Object.values(langToId).map(Number).filter(Number.isFinite));
      // Prefer a generated id recognized by the config map. If that map is missing
      // in this Transformers.js/model build, try the tokenizer's own special-token map.
      langTokenId = generated.find(n => idValues.has(Number(n))) ?? null;
      if (langTokenId == null && generated.length) langTokenId = generated[0];
      if (langTokenId == null && tokenIds.length > 1) langTokenId = tokenIds[tokenIds.length - 1];
    } catch (te) {
      reply({ id: runId, type: "progress", phase: "detect-error", note: "detect: token extraction failed: " + (rdtSanitizeWorkerErrorText(String(te && te.message || te), 120) || "Unknown error") });
    }

    if (langTokenId == null) {

      reply({ id: runId, type: "progress", phase: "detect-error", note: "detect: could not extract langTokenId from output: " + String(output).slice(0,200) });

      return null;

    }

    const idToLang = {};

    for (const [lang, id] of Object.entries(langToId)) {

      idToLang[id] = lang;

    }

    let detected = idToLang[langTokenId] || null;

    if (!detected) {
      // Older Transformers.js builds may omit lang_to_id from generation_config.
      // Decode the actual generated special token instead of guessing English.
      detected = await rdtDecodeWhisperLanguageToken(langTokenId);
    }

    if (detected) {

      // ATOMIC FIX: strip all Whisper wrappers comprehensively

      let raw = String(detected);

      // Remove <| |>, <|, |>, <, >, |

      raw = raw.replace(/<\|/g, "").replace(/\|>/g, "").replace(/[<|>]/g, "").replace(/\|/g, "").trim().toLowerCase();

      const shortToFull = {

        "zh": "chinese",

        "en": "english",

        "es": "spanish",

        "fr": "french",

        "de": "german",

        "it": "italian",

        "ja": "japanese",

        "ko": "korean",

        "pt": "portuguese",

        "ru": "russian",

        "tr": "turkish",

        "pl": "polish",

        "nl": "dutch",

        "ar": "arabic",

        "sv": "swedish",

        "zh-cn": "chinese",

        "zh-tw": "chinese"

      };

      if (shortToFull[raw]) raw = shortToFull[raw];

      detected = raw;

      reply({ id: runId, type: "progress", phase: "detect-success", note: "detect: token=" + langTokenId + " -> " + detected });

    } else {

      reply({ id: runId, type: "progress", phase: "detect-error", note: "detect: token " + langTokenId + " not in lang_to_id" });

    }

    return detected;

  } catch (e) {

    reply({ id: "auto-detect", type: "progress", phase: "detect-error", note: "Language detection failed: " + (rdtSanitizeWorkerErrorText(String(e && e.message || e), 240) || "Unexpected error") });

    return null;

  }

}

function sanitizeLangInput(s){

  if (s == null) return "";

  let v = String(s).trim().toLowerCase();

  // Strip Whisper token wrappers: <|en|>, <en>, |en|, <|zh|>, etc.

  // Remove all < > | characters, then extract first alpha chunk

  v = v.replace(/[<|>]/g, "").replace(/\|/g, "").trim();

  // Handle cases like "en", "english", "zh", "zh-cn", "auto"

  // If still contains non-alpha except hyphen, take first match

  const m = v.match(/[a-z]+(?:-[a-z]+)?/);

  return m ? m[0] : v;

}

async function rdtRunAudioWithActivePipeline(id, audio, opts, isAutoMixed) {
  if (isAutoMixed && audio.length > 15 * 16000) {
    const detectedRef = { value: null };
    const result = await runBatchedInferenceAuto(id, audio, opts, detectedRef);
    return { result, detectedLanguage: detectedRef.value };
  }
  return { result: await runBatchedInference(id, audio, opts), detectedLanguage: null };
}


// ---- r90: silent GPU output sanity check -------------------------------------------------
// Some GPU/driver/export combinations return fast but corrupted text (empty, loops, "!!!!").
// Cheap, language-neutral test; a hit triggers a one-time CPU re-run to confirm before the GPU is blacklisted.
function rdtLooksCorrupted(text, audio) {
  const t = String(text || "").trim();
  const dur = audio.length / 16000;
  let sum = 0, n = 0;
  const scale = audio instanceof Int16Array ? 1 / 32768 : 1;
  for (let i = 0; i < audio.length; i += 16) { const v = audio[i] * scale; sum += v * v; n++; }
  const rms = n ? Math.sqrt(sum / n) : 0;
  if (!t) return dur >= 1 && rms > 0.015;
  if (/(.)\1{11,}/su.test(t)) return true;
  if (/(\S+)(\s+\1){5,}/u.test(t)) return true;
  if (/(.{2,12}?)\1{4,}/su.test(t)) return true;
  if (t.indexOf("\uFFFD") >= 0) return true;
  const words = t.split(/\s+/);
  if (words.length >= 12 && new Set(words.map(x => x.toLowerCase())).size / words.length < 0.25) return true;
  if (dur > 0 && words.length / dur > 9) return true;
  return false;
}

async function handleRun(id, payload) {
  rdtSetOperationStage("validate-run-request", { loadedModelId: currentModelId, effectiveDevice: currentDevice });
  if (!transcriber) throw new Error("run: model not loaded; send load first");

  const audio = normalizeAudio(payload.audio);
  rdtSetOperationStage("audio-normalized", {
    sampleCount: audio.length,
    durationSeconds: Math.round((audio.length / 16000) * 1000) / 1000,
    selectedLanguage: typeof payload.language === "string" ? payload.language : "auto"
  });

  // Preserve "auto" explicitly: if payload.language is missing, undefined, or "auto", we trigger auto-detection.

  // Do NOT replace with navigator.language or "en" here. HTML server path does that, but EasyWhisper must not.

  const rawLang = payload.language;

  const rawSanitized = sanitizeLangInput(rawLang);

  const language = (rawSanitized === "" ) ? "auto" : rawSanitized;

  // RDT Voice is a transcription app: never silently translate speech into English.
  const task = "transcribe";

  if (!audio.length) throw new Error("run: audio is empty");

  if (!(audio instanceof Int16Array)) {

    for (let i = 0; i < audio.length; i += 8192) {

      if (!Number.isFinite(audio[i])) throw new Error("run: audio buffer contains invalid samples");

    }

  }

  const durationSec = audio.length / 16000;

  // Root cause fix for 5-second Mandarin repeated English phrases on whisper-tiny:

  // Whisper's internal chunker pads short audio to 30s with silence. For tiny multilingual,

  // language detection on padded silence often mis-detects as English, then hallucinates

  // English loop. Fix: for short audio (<30s) disable internal chunking (chunk_length_s: 0)

  // so detection runs on actual audio only, not padded silence. For longer audio, keep 30s/5s.

  // Also avoid aggressive timestamp filtering that can drop final words.

  const isShort = durationSec < 30;

  const opts = {

    chunk_length_s: isShort ? 0 : 30,

    stride_length_s: isShort ? 0 : 5,

    return_timestamps: true,

    task,

    no_speech_threshold: 0.6,

    logprob_threshold: -1.0,

    compression_ratio_threshold: 2.4,

    condition_on_previous_text: false

  };

  // Auto language: explicitly set to null/undefined to trigger detection. Do NOT set to "en".

  // Explicit language: pass through (e.g., "zh", "chinese", "en").

  // Transformers.js accepts both short codes and full names; we preserve what HTML sends.

  // For Chinese, HTML sends "zh" – Whisper accepts "zh" and "chinese". Keep "zh".

  let detectedLanguage = null;

  const SHORT_TO_FULL = {

    "en": "english",

    "zh": "chinese",

    "es": "spanish",

    "fr": "french",

    "de": "german",

    "it": "italian",

    "pt": "portuguese",

    "nl": "dutch",

    "ru": "russian",

    "uk": "ukrainian",

    "pl": "polish",

    "cs": "czech",

    "sv": "swedish",

    "da": "danish",

    "fi": "finnish",

    "no": "norwegian",

    "ro": "romanian",

    "hu": "hungarian",

    "el": "greek",

    "tr": "turkish",

    "ar": "arabic",

    "he": "hebrew",

    "hi": "hindi",

    "ja": "japanese",

    "ko": "korean",

    "vi": "vietnamese",

    "th": "thai",

    "id": "indonesian",

    "ms": "malay",

    "tl": "tagalog",

    "lo": "lao",

    "zh-cn": "chinese",

    "zh-tw": "chinese"

  };

  if (language && language !== "auto") {

    // Explicit language: map short code (zh) -> full name (chinese) because transformers.js v3 expects full names

    // See error: Language "<zh>" is not supported. Must be one of: ["english","chinese",...]

    // ATOMIC FIX: ensure language is sanitized and mapped; fallback to english if unknown token still slips through

    let langForModel = sanitizeLangInput(language);

    if (SHORT_TO_FULL[langForModel]) langForModel = SHORT_TO_FULL[langForModel];

    // If after mapping it's still not in allowed list, and looks like a 2-letter code, map again; else keep

    // Final safety: if langForModel is still like "<en>" or unknown, default to english to avoid crash, but log

    const ALLOWED = ["english","chinese","german","spanish","russian","korean","french","japanese","portuguese","turkish","polish","catalan","dutch","arabic","swedish","italian","indonesian","hindi","ukrainian","vietnamese","thai","hebrew","greek","finnish","norwegian","danish","czech","romanian","hungarian","tagalog","malay","urdu","telugu","bengali","tamil","marathi","gujarati","malayalam","kannada","punjabi","assamese","odia","burmese","khmer","lao","nepali","sinhala","persian","pashto","kurdish","bosnian","serbian","croatian","slovenian","slovak","bulgarian","macedonian","albanian","maltese","icelandic","estonian","latvian","lithuanian","welsh","galician","basque","afrikaans","swahili","yoruba","hausa","amharic","somali","zulu","xhosa","shona","sesotho","lingala","kinyarwanda","luo","acholi","akan","bambara","baoulé","be","breton","catalan","corsican","dyula","dzongkha","ewe","faroese","fon","fulah","ga","ganda","guarani","haitian","igbo","kabyle","kongo","kwanyama","kyrgyz","luba","luganda","luo","malagasy","maltese","maori","mongolian","mossi","nuer","nyanja","oromo","sango","shona","somali","sotho","swati","tigrinya","tswana","umbundu","uzbek","wolof","xhosa","yoruba","zulu"];

    if (!ALLOWED.includes(langForModel)) {

      // Try to recover: if it's a short code we missed, try SHORT_TO_FULL again

      if (SHORT_TO_FULL[langForModel]) {

        langForModel = SHORT_TO_FULL[langForModel];

      } else if (langForModel.length === 2) {

        // unknown 2-letter, default english to avoid crash, but keep detection path for auto

        console.warn("[RDT worker] unknown lang code", langForModel, "defaulting to english");

        langForModel = "english";

      }

    }

    opts.language = langForModel;

  } else {

    if (audio.length > 15 * 16000) {
      // Long/mixed recordings are detected per 30-second segment below. Avoid a
      // redundant whole-recording preflight and do not invent English as a default.
      opts.language = null;
      reply({ id, type: "progress", phase: "detecting-language", note: "Auto-detecting spoken language in each audio segment..." });
    } else {
      const detectSlice = toFloat32Audio(audio.length > 30 * 16000 ? audio.subarray(0, 30 * 16000) : audio);
      reply({ id, type: "progress", phase: "detecting-language", note: "Auto-detecting spoken language..." });
      detectedLanguage = await detectAudioLanguage(detectSlice, id);
      if (detectedLanguage) {
        opts.language = detectedLanguage;
        reply({ id, type: "progress", phase: "language-detected", note: "Detected: " + detectedLanguage, language: detectedLanguage });
      } else {
        throw new Error("EasyWhisper couldn't identify the spoken language automatically. It did not force English or intentionally translate the speech. Select the spoken language in Settings and retry, or reload the model and try Auto Detect again.");
      }
    }

  }

  // FINAL SANITIZATION — transformers.js v3 expects full names like "chinese", not "<zh>" or "<en>"

  // This is the line you asked to verify in Console

  if (opts.language) {

    let clean = String(opts.language).replace(/<\|/g, "").replace(/\|>/g, "").replace(/[<|>]/g, "").replace(/\|/g, "").trim().toLowerCase();

    if (clean === "zh" || clean === "zh-cn" || clean === "zh-tw") clean = "chinese";

    if (clean === "en" || clean === "en-us" || clean === "en-gb") clean = "english";

    if (SHORT_TO_FULL[clean]) clean = SHORT_TO_FULL[clean];

    opts.language = clean;

    if (RDT_DEBUG) console.log("[RDT worker] final opts.language", opts.language, "from raw", language);

  }

  let result;
  let resultDevice = currentDevice;
  let resultModelId = currentModelId;
  let resultValidation = "not-required";

  const isAutoMixed = (language === "auto");
  rdtSetOperationStage("language-configured", { selectedLanguage: language, resolvedLanguage: opts.language || "auto", task, chunkLengthSeconds: opts.chunk_length_s, audioDurationSeconds: Math.round(durationSec * 1000) / 1000 });

  try {

    // For long Auto Detect recordings, preserve per-window language detection.
    const initialExecution = await rdtRunAudioWithActivePipeline(id, audio, opts, isAutoMixed);
    result = initialExecution.result;
    if (initialExecution.detectedLanguage) detectedLanguage = initialExecution.detectedLanguage;

  } catch (err) {

    // Do not create a second runtime/session after an inaccessible model resource or a
    // memory-pressure signal. These conditions are not evidence of an architecture mismatch.
    if (rdtIsRemoteFetchFailure(err)) {
      throw new Error("EasyWhisper couldn't access a required model resource while transcribing. The current job was not retried with another runtime because it needs the same resource. Try again when the connection is stable, or use Local Server. Technical details: " + String(err && err.message || err).slice(0,320));
    }
    if (rdtIsMemoryPressureFailure(err)) {
      throw new Error("EasyWhisper reported memory pressure during inference. Runtime compatibility retry was skipped to avoid a second high-memory attempt. Try a smaller model or a shorter recording. Details: " + String(err && err.message || err).slice(0,180));
    }

    let recoveredByLegacyAndroidRetry = false;

    // On the confirmed legacy ARM Android/Tiny profile, a raw WASM numeric execution failure
    // can indicate runtime/architecture incompatibility rather than a missing model file. Give
    // the pinned model one controlled retry through the non-SIMD-compatible ORT 1.17.3 runtime.
    // Never build this second runtime for a memory-pressure or remote-fetch failure (handled above).
    if (currentDevice === "wasm" && lastLoad && rdtIsLegacyArmAndroidTinyWasmFault(lastLoad.modelId, err) && !rdtIsLegacyNonSimdRuntime()) {
      const compatKey = modelRevisionKey(lastLoad.modelId, lastLoad.revision);
      const defaultRuntimeError = String(err && err.message !== undefined ? err.message : err).slice(0, 220);
      if (!rdtLegacyCompatibilityAttemptedModels.has(compatKey)) {
        rdtLegacyCompatibilityAttemptedModels.add(compatKey);
        const compatLoad = { ...lastLoad };
        reply({ id, type: "progress", phase: "fallback", fallbackReason: "legacy-arm32-runtime-compatibility", note: "The default WASM runtime failed on this older Android device. Retrying once with the version-matched compatibility runtime and the same pinned INT8 model files." });
        rdtSetOperationStage("legacy-arm32-runtime-retry", { modelId: compatLoad.modelId, effectiveDevice: "wasm", originalRuntimeError: defaultRuntimeError });
        await rdtDisposeActivePipelineForRetry();
        try {
          await buildPipeline(id, compatLoad.modelId, compatLoad.revision, "wasm", null, "legacy-android-basic", "legacy-non-simd");
          const compatRuntimeInfo = rdtRuntimeDiagnosticInfo();
          lastLoad = {
            ...compatLoad,
            device: "wasm",
            effectiveDevice: "wasm",
            variant: null,
            dtype: pickDtype("wasm", compatLoad.modelId, null),
            wasmExecutionProfile: rdtCurrentWasmExecutionProfile,
            runtimeFallbackReason: "legacy-arm32-runtime-compatibility",
            runtimeKind: compatRuntimeInfo.runtimeKind,
            transformersPackage: compatRuntimeInfo.transformersPackage,
            onnxRuntimePackage: compatRuntimeInfo.onnxRuntimePackage,
            runtimeSelectionReason: compatRuntimeInfo.selectionReason,
            wasmSIMDSupported: compatRuntimeInfo.wasmSIMDSupported,
            architectureHint: compatRuntimeInfo.architectureHint,
            nativeAndroidABIAvailableToBrowser: false
          };
          const compatExecution = await rdtRunAudioWithActivePipeline(id, audio, opts, isAutoMixed);
          result = compatExecution.result;
          resultDevice = currentDevice;
          resultModelId = currentModelId;
          if (compatExecution.detectedLanguage) detectedLanguage = compatExecution.detectedLanguage;
          recoveredByLegacyAndroidRetry = true;
          reply({ id, type: "progress", phase: "fallback", fallbackReason: "legacy-arm32-runtime-compatibility", note: "Tiny transcription recovered using the non-SIMD-compatible runtime." });
        } catch (compatErr) {
          const compatibilityError = String(compatErr && compatErr.message !== undefined ? compatErr.message : compatErr).slice(0, 260);
          try { await rdtDisposeActivePipelineForRetry(); }
          catch (disposeErr) { rdtSetOperationStage("legacy-arm32-runtime-retry-dispose-failed", { disposeError: String(disposeErr && disposeErr.message || disposeErr).slice(0, 180) }); }
          rdtSetOperationStage("legacy-arm32-runtime-retry-failed", { originalRuntimeError: defaultRuntimeError, compatibilityRuntimeError: compatibilityError });
          throw new Error("EasyWhisper Tiny failed with the default WASM runtime and with the version-matched non-SIMD compatibility runtime. Default runtime: " + defaultRuntimeError + "; compatibility runtime: " + compatibilityError + ". No second compatibility retry will be attempted in this worker session.");
        }
      }
    }

    if (!recoveredByLegacyAndroidRetry && currentDevice === "wasm" && lastLoad && rdtIsLegacyArmAndroidTinyWasmFault(lastLoad.modelId, err) && rdtIsLegacyNonSimdRuntime()) {
      throw new Error("EasyWhisper Tiny inference also failed in the non-SIMD-compatible legacy runtime. Runtime error: " + String(err && err.message !== undefined ? err.message : err).slice(0, 220) + ". The pinned model files were not changed.");
    }

    // Runtime WebGPU failures can occur after the model loaded. Retry the whole

    // request in WASM, with actual batch progress, only in that case.

    if (rdtIsRemoteFetchFailure(err)) {
      throw new Error("EasyWhisper couldn't access a required model resource while transcribing. The current job was not retried with WASM because it needs the same resource. Try again when the connection is stable, or use Local Server. Technical details: " + String(err && err.message || err).slice(0,320));
    }
    if (rdtIsMemoryPressureFailure(err)) {
      throw new Error("WebGPU reported memory pressure during inference. WASM retry was skipped to avoid a second high-memory attempt. Try a smaller model or a shorter recording. Details: " + String(err && err.message || err).slice(0,180));
    }
    if (/couldn't identify the spoken language/i.test(String(err && err.message || err))) throw err;

    // LG LM-X320 evidence: Android 9 / armv7l / 2 GiB / no WebGPU or SAB;
    // Tiny Q8 loads successfully but ONNX inference throws a raw numeric WASM error.
    // If the one-time runtime retry was already attempted, do not stack another session.
    if (!recoveredByLegacyAndroidRetry && currentDevice === "wasm" && lastLoad && rdtIsLegacyArmAndroidTinyWasmFault(lastLoad.modelId, err) && !rdtIsLegacyNonSimdRuntime()) {
      const tinyWasmKey = modelRevisionKey(lastLoad.modelId, lastLoad.revision);
      const firstError = String(err && err.message !== undefined ? err.message : err).slice(0, 180);
      if (!rdtWasmCompatibilityPreferredModels.has(tinyWasmKey)) {
        rdtWasmCompatibilityPreferredModels.add(tinyWasmKey);
        const retryLoad = { ...lastLoad };
        reply({ id, type: "progress", phase: "fallback", fallbackReason: "legacy-android-wasm-basic-optimization", note: "Tiny loaded, but this older Android WASM runtime failed during inference. Retrying once with the version-matched compatibility runtime; the pinned INT8 files are unchanged." });
        rdtSetOperationStage("wasm-android-compatibility-retry", { modelId: retryLoad.modelId, effectiveDevice: "wasm", graphOptimizationLevel: "basic", originalRuntimeError: firstError });
        await rdtDisposeActivePipelineForRetry();
        try {
          await buildPipeline(id, retryLoad.modelId, retryLoad.revision, "wasm", null, "legacy-android-basic");
          lastLoad = { ...retryLoad, device: "wasm", effectiveDevice: "wasm", variant: null, dtype: pickDtype("wasm", retryLoad.modelId, null), wasmExecutionProfile: rdtCurrentWasmExecutionProfile };
          rdtSetOperationStage("onnx-inference-compatibility-retry", { modelId: currentModelId, effectiveDevice: currentDevice, graphOptimizationLevel: "basic" });
          const retryExecution = await rdtRunAudioWithActivePipeline(id, audio, opts, isAutoMixed);
          result = retryExecution.result;
          resultDevice = currentDevice;
          resultModelId = currentModelId;
          if (retryExecution.detectedLanguage) detectedLanguage = retryExecution.detectedLanguage;
          recoveredByLegacyAndroidRetry = true;
          reply({ id, type: "progress", phase: "fallback", fallbackReason: "legacy-android-wasm-basic-optimization", note: "Tiny transcription recovered using the conservative Android WASM compatibility profile." });
        } catch (retryErr) {
          try { await rdtDisposeActivePipelineForRetry(); }
          catch (disposeErr) { rdtSetOperationStage("wasm-android-compatibility-retry-dispose-failed", { disposeError: String(disposeErr && disposeErr.message || disposeErr).slice(0, 180) }); }
          rdtSetOperationStage("wasm-android-compatibility-retry-failed", { modelId: retryLoad.modelId, effectiveDevice: currentDevice || "wasm", graphOptimizationLevel: "basic", originalRuntimeError: firstError, retryRuntimeError: String(retryErr && retryErr.message !== undefined ? retryErr.message : retryErr).slice(0, 180) });
          throw new Error("EasyWhisper Tiny inference failed on this older Android WASM profile, including a one-time retry with conservative ONNX graph optimization. Original runtime error: " + firstError + "; compatibility retry: " + String(retryErr && retryErr.message !== undefined ? retryErr.message : retryErr).slice(0, 180));
        }
      } else if (rdtCurrentWasmExecutionProfile === "legacy-android-basic") {
        throw new Error("EasyWhisper Tiny inference failed using the conservative Android WASM profile. Runtime error: " + firstError + ". No second pipeline was loaded; the selected model files remain unchanged.");
      }
    }

    if (!recoveredByLegacyAndroidRetry) {
      if (currentDevice !== "webgpu" || !lastLoad) throw err;

      const failedLoad = { ...lastLoad };
      const failedModelKey = modelRevisionKey(failedLoad.modelId, failedLoad.revision);
      const failedPreference = rdtWebGPUSelectedPowerPreference || failedLoad.webgpuPowerPreference || "high-performance";
      rdtWebGPUFailedPreferences.add(failedPreference);
      let recoveredByLowerPowerGpu = false;

      if (failedPreference === "high-performance") {
        const lowerPowerAdapterReady = await rdtSelectWebGPUAdapter("low-power");
        if (lowerPowerAdapterReady) {
          reply({ id, type: "progress", phase: "fallback", fallbackReason: "webgpu-low-power-retry", note: "High-performance WebGPU inference failed. Retrying this audio with the lower-power WebGPU adapter before CPU/WASM." });
          await rdtDisposeActivePipelineForRetry();
          try {
            await buildPipeline(id, failedLoad.modelId, failedLoad.revision, "webgpu", failedLoad.variant);
            lastLoad = { ...failedLoad, device: "webgpu", effectiveDevice: "webgpu", webgpuPowerPreference: "low-power", gpuSelectionStrategy: "high-performance-then-low-power-then-wasm" };
            const lowerPowerExecution = await rdtRunAudioWithActivePipeline(id, audio, opts, isAutoMixed);
            result = lowerPowerExecution.result;
            resultDevice = currentDevice;
            resultModelId = currentModelId;
            if (lowerPowerExecution.detectedLanguage) detectedLanguage = lowerPowerExecution.detectedLanguage;
            recoveredByLowerPowerGpu = true;
            reply({ id, type: "progress", phase: "fallback", fallbackReason: "webgpu-low-power-active", effectiveDevice: "webgpu", webgpuPowerPreference: "low-power", note: "Transcription recovered using the low-power WebGPU option." });
          } catch (lowGpuErr) {
            await rdtDisposeActivePipelineForRetry();
            if (rdtIsRemoteFetchFailure(lowGpuErr)) {
              throw new Error("EasyWhisper couldn't access a required model resource during the lower-power GPU retry. The job was not retried with CPU/WASM because it needs the same resource. Technical details: " + String(lowGpuErr && lowGpuErr.message || lowGpuErr).slice(0, 240));
            }
            if (rdtIsMemoryPressureFailure(lowGpuErr)) {
              throw new Error("The lower-power WebGPU retry also reported memory pressure. CPU/WASM retry was skipped to avoid another allocation after a GPU memory failure. Try a smaller model or shorter recording. Details: " + String(lowGpuErr && lowGpuErr.message || lowGpuErr).slice(0, 180));
            }
            rdtWebGPUFailedPreferences.add("low-power");
            rdtLastWebGPUFallbackError = String(lowGpuErr && lowGpuErr.message !== undefined ? lowGpuErr.message : lowGpuErr).slice(0, 220);
            rdtSetOperationStage("low-power-webgpu-inference-failed", { webgpuPowerPreference: "low-power", fallbackError: rdtLastWebGPUFallbackError });
          }
        }
      }

      if (!recoveredByLowerPowerGpu) {
        wasmPreferredModels.add(failedModelKey);
        reply({ id, type: "progress", phase: "fallback", note: "High-performance and lower-power WebGPU attempts are exhausted or unavailable; retrying this transcription in CPU/WASM for this model until the worker restarts." });
        await rdtDisposeActivePipelineForRetry();
        await buildPipeline(id, failedLoad.modelId, failedLoad.revision, "wasm", null, rdtWasmCompatibilityPreferredModels.has(failedModelKey) ? "legacy-android-basic" : "standard");
        lastLoad = { ...failedLoad, device: "wasm", effectiveDevice: "wasm", variant: null, dtype: pickDtype("wasm", failedLoad.modelId, null), wasmExecutionProfile: rdtCurrentWasmExecutionProfile, webgpuPowerPreference: null };
        const wasmExecution = await rdtRunAudioWithActivePipeline(id, audio, opts, isAutoMixed);
        result = wasmExecution.result;
        resultDevice = currentDevice;
        resultModelId = currentModelId;
        if (wasmExecution.detectedLanguage) detectedLanguage = wasmExecution.detectedLanguage;
      }
    }

  }

  // r90: GPU answered, but the text looks corrupted. Confirm on CPU/WASM; if CPU is clean and differs, remember the GPU as bad.
  let gpuBadOutput = false;
  if (currentDevice === "webgpu" && lastLoad && result && rdtLooksCorrupted(result.text, audio)) {
    const gpuLoad = { ...lastLoad };
    const gpuKey = modelRevisionKey(gpuLoad.modelId, gpuLoad.revision);
    const gpuResult = result, gpuLang = detectedLanguage;
    const gpuResultDevice = resultDevice || currentDevice;
    const gpuResultModelId = resultModelId || currentModelId;
    try {
      reply({ id, type: "progress", phase: "fallback", fallbackReason: "webgpu-suspect-output", note: "Checking this transcription on the CPU." });
      await rdtDisposeActivePipelineForRetry();
      await buildPipeline(id, gpuLoad.modelId, gpuLoad.revision, "wasm", null, "standard");
      lastLoad = { ...gpuLoad, device: "wasm", effectiveDevice: "wasm", variant: null, dtype: pickDtype("wasm", gpuLoad.modelId, null), wasmExecutionProfile: rdtCurrentWasmExecutionProfile, webgpuPowerPreference: null };
      const cpuExecution = await rdtRunAudioWithActivePipeline(id, audio, opts, isAutoMixed);
      const cpuClean = !rdtLooksCorrupted(cpuExecution.result.text, audio);
      const differs = String(cpuExecution.result.text || "").trim() !== String(gpuResult.text || "").trim();
      result = cpuExecution.result;
      resultDevice = currentDevice;
      resultModelId = currentModelId;
      resultValidation = cpuClean ? "cpu-check-passed" : "cpu-check-inconclusive";
      if (cpuExecution.detectedLanguage) detectedLanguage = cpuExecution.detectedLanguage;
      if (cpuClean && differs) { gpuBadOutput = true; wasmPreferredModels.add(gpuKey); }
    } catch (cpuErr) {
      result = gpuResult; detectedLanguage = gpuLang;
      resultDevice = gpuResultDevice;
      resultModelId = gpuResultModelId;
      resultValidation = "cpu-check-failed";
      rdtSetOperationStage("webgpu-suspect-output-cpu-check-failed", { error: rdtSanitizeWorkerErrorText(String(cpuErr && cpuErr.message || cpuErr), 180) });
    }
  }

  const resultChunks = (result && result.chunks) || [];
  const cleanedChunks = resultChunks.map(c => ({ ...c, text: rdtCleanRepeatedText(c && c.text || "") }));
  const cleanedText = rdtCleanRepeatedText((result && result.text) || "");

  reply({

    id, type: "result",

    text: cleanedText,

    chunks: cleanedChunks,

    durationSec: audio.length / 16000,

    elapsedMs: result.elapsedMs || 0,

    device: resultDevice || currentDevice,

    modelId: resultModelId || currentModelId,

    pipelineDevice: currentDevice,

    resultValidation,

    language: language,

    detectedLanguage: detectedLanguage || opts.language || null,

    gpuBadOutput: gpuBadOutput

  });

}

// Signal readiness only after this complete ES module has evaluated.
self.postMessage({type:"worker-ready",workerVersion:WORKER_VERSION});
