/* Test-only isolated ORT Web 1.17.3 decoder staging probe. No application code is imported. */
const RUNTIME_URL = new URL("./assets/rdt-offline-runtime/legacy/ort.wasm.min.js", self.location.href).href;
const WASM_URL = new URL("./assets/rdt-offline-runtime/legacy/ort-wasm.wasm", self.location.href).href;
const MODEL_ID = 'onnx-community/whisper-tiny';
const REVISION = 'ff4177021cc41f7db950912b73ea4fdf7d01d8e7';
const MODEL_PATH = 'onnx/decoder_model_merged_uint8.onnx';
const MODEL_URL = `https://huggingface.co/${MODEL_ID}/resolve/${REVISION}/${MODEL_PATH}`;
const MODEL_TRANSPORT_URL = `https://rdt-voice-hf-metadata-proxy.rolandoristech.workers.dev/model/${MODEL_ID}/resolve/${REVISION}/${MODEL_PATH}`;
const EXPECTED_BYTES = 30719271;
const EXPECTED_SHA256 = '8dca2dedbb3aaa64e840d60d9f58f12f5b6b259f62b6dcffe4b37a4d1edce808';
const growEvents = [];
let report = null;
const t0 = performance.now();
const probeDiagnosticTimeline = [];
let probeDiagnosticSequence = 0;

function safeProbeDiagnosticText(value, limit = 500) {
  if (value === null || value === undefined) return null;
  return String(value)
    .replace(/https?:\/\/\S+/gi, "[url]")
    .replace(/((?:authorization|access_token|token|secret|password)=)[^&\s]+/gi, "$1[redacted]")
    .slice(0, limit);
}

function recordProbeDiagnosticEvent(stageName, eventName, details = {}) {
  const now = performance.now();
  const numberOrNull = value => {
    if (value === null || value === undefined || value === "") return null;
    const number = Number(value);
    return Number.isFinite(number) ? number : null;
  };
  const event = {
    sequence: ++probeDiagnosticSequence,
    capturedAt: new Date().toISOString(),
    elapsedMs: Math.max(0, Math.round((now - t0) * 10) / 10),
    workerKind: "isolated-decoder-probe",
    stage: safeProbeDiagnosticText(stageName, 80),
    event: safeProbeDiagnosticText(eventName, 32),
    asset: safeProbeDiagnosticText(details.asset, 120),
    code: safeProbeDiagnosticText(details.code, 80),
    name: safeProbeDiagnosticText(details.name, 80),
    message: safeProbeDiagnosticText(details.message, 500),
    durationMs: numberOrNull(details.durationMs),
    httpStatus: numberOrNull(details.httpStatus),
    loadedBytes: numberOrNull(details.loadedBytes),
    totalBytes: numberOrNull(details.totalBytes)
  };
  probeDiagnosticTimeline.push(event);
  if (probeDiagnosticTimeline.length > 120) probeDiagnosticTimeline.shift();
  return event;
}

function probeDiagnosticSnapshot() {
  return {
    schema: "rdt-easywhisper-decoder-probe-diagnostics-v2",
    workerKind: "isolated-decoder-probe",
    timeline: {
      events: probeDiagnosticTimeline.slice(-120),
      totalEvents: probeDiagnosticSequence,
      droppedEvents: Math.max(0, probeDiagnosticSequence - probeDiagnosticTimeline.length)
    }
  };
}

function send(type, payload = {}) { postMessage({ type, ...payload }); }
function stage(name, message, details = {}) {
  if (report) report.stages.push({ name, elapsedMs: Math.round(performance.now() - t0), ...details });
  recordProbeDiagnosticEvent(name, "stage", { message, ...details });
  send('stage', { stage: name, message });
}
function safeErr(err) {
  const out = {
    type: err === null ? 'null' : typeof err,
    name: err && err.name != null ? String(err.name).slice(0, 160) : null,
    message: String(err && err.message !== undefined ? err.message : err).slice(0, 2400),
    stack: err && err.stack ? String(err.stack).slice(0, 6000) : null
  };
  if (typeof err === 'number' || (typeof err === 'string' && /^\d+$/.test(err))) {
    const n = Number(err);
    if (Number.isSafeInteger(n)) { out.numericValue = n; out.numericHex = n <= 0xffffffff ? `0x${(n >>> 0).toString(16)}` : null; }
  }
  if (err && typeof err === 'object' && err.cause != null) out.cause = String(err.cause.message || err.cause).slice(0, 1000);
  return out;
}
function simdSupport() {
  try {
    if (!WebAssembly || typeof WebAssembly.validate !== 'function') return null;
    return WebAssembly.validate(new Uint8Array([
      0x00,0x61,0x73,0x6d,0x01,0x00,0x00,0x00,
      0x01,0x04,0x01,0x60,0x00,0x00,
      0x03,0x02,0x01,0x00,
      0x0a,0x09,0x01,0x07,0x00,0x41,0x00,0xfd,0x0f,0x1a,0x0b
    ]));
  } catch { return null; }
}
function safePerfMemory() {
  try {
    const m = performance.memory;
    if (!m) return null;
    return { usedJSHeapSize: m.usedJSHeapSize ?? null, totalJSHeapSize: m.totalJSHeapSize ?? null, jsHeapSizeLimit: m.jsHeapSizeLimit ?? null };
  } catch { return null; }
}
function installMemoryGrowTrace() {
  const meta = { attempted: false, installed: false, error: null, events: growEvents };
  try {
    const W = WebAssembly;
    const OriginalMemory = W.Memory;
    if (typeof OriginalMemory !== 'function') throw new Error('WebAssembly.Memory constructor unavailable');
    class TracedMemory extends OriginalMemory {
      constructor(descriptor) {
        super(descriptor);
        const memory = this;
        const originalGrow = memory.grow;
        try {
          Object.defineProperty(memory, 'grow', {
            configurable: true,
            writable: true,
            value: function (delta) {
              const beforeBytes = memory.buffer.byteLength;
              const event = { requestedPages: Number(delta), beforeBytes, beforePages: beforeBytes / 65536, startedElapsedMs: Math.round(performance.now() - t0) };
              try {
                const previousPages = originalGrow.call(memory, delta);
                event.status = 'success'; event.previousPagesReturned = previousPages;
                event.afterBytes = memory.buffer.byteLength; event.afterPages = event.afterBytes / 65536;
                event.elapsedMs = Math.round(performance.now() - t0);
                growEvents.push(event); send('trace', { event });
                return previousPages;
              } catch (err) {
                event.status = 'threw'; event.error = safeErr(err); event.afterBytes = memory.buffer.byteLength;
                event.afterPages = event.afterBytes / 65536; event.elapsedMs = Math.round(performance.now() - t0);
                growEvents.push(event); send('trace', { event });
                throw err;
              }
            }
          });
          meta.installed = true;
        } catch (err) { meta.error = `Unable to wrap an instance grow method: ${String(err?.message || err)}`; }
      }
    }
    Object.setPrototypeOf(TracedMemory, OriginalMemory);
    W.Memory = TracedMemory;
    meta.attempted = true;
    if (W.Memory !== TracedMemory) throw new Error('WebAssembly.Memory override did not persist');
  } catch (err) { meta.error = String(err?.message || err); }
  return meta;
}
function urlWithoutQuery(raw) {
  try { const u = new URL(raw); return u.origin + u.pathname; } catch { return String(raw || '').split('?')[0].slice(0, 500); }
}
async function sha256Hex(buffer) {
  try {
    if (!crypto?.subtle) return { status: 'unavailable', value: null };
    const digest = await crypto.subtle.digest('SHA-256', buffer);
    return { status: 'computed', value: [...new Uint8Array(digest)].map(x => x.toString(16).padStart(2, '0')).join('') };
  } catch (err) { return { status: 'failed', value: null, error: String(err?.message || err).slice(0, 200) }; }
}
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
/* RDT_MODEL_ORIGIN_POLICY_END */

async function run() {
  report = {
    schema: 'rdt-easywhisper-ort-decoder-probe-v1', capturedAt: new Date().toISOString(),
    environment: {
      userAgent: navigator.userAgent || null, platform: navigator.platform || null,
      deviceMemoryGiB: Number.isFinite(Number(navigator.deviceMemory)) ? Number(navigator.deviceMemory) : null,
      logicalProcessors: Number.isFinite(Number(navigator.hardwareConcurrency)) ? Number(navigator.hardwareConcurrency) : null,
      wasmSIMD: simdSupport(), webgpuApiAvailable: !!navigator.gpu,
      crossOriginIsolated: self.crossOriginIsolated === true,
      sharedArrayBufferAvailable: typeof SharedArrayBuffer === 'function', perfMemory: safePerfMemory()
    },
    runtime: { package: 'onnxruntime-web@1.17.3', moduleUrl: RUNTIME_URL, wasmUrl: WASM_URL, build: 'same-origin WASM-only non-SIMD ESM', simd: false, numThreads: 1 },
    model: { id: MODEL_ID, revision: REVISION, path: MODEL_PATH, requestedUrl: MODEL_URL, transportUrl: MODEL_TRANSPORT_URL, expectedBytes: EXPECTED_BYTES, expectedSha256: EXPECTED_SHA256 },
    memoryTrace: null, stages: [], result: { status: 'started' }
  };
  if (rdtModelDownloadsBlockedForOrigin(self.location && self.location.origin)) {
    const message =
      "The decoder probe was skipped because this page origin is not eligible for remote model downloads.";
    report.result = {
      status: "skipped-untrusted-origin",
      message
    };
    recordProbeDiagnosticEvent("probe-run", "skipped", {
      code: "DECODER_PROBE_UNTRUSTED_ORIGIN",
      message
    });
    report.diagnosticsV2 = probeDiagnosticSnapshot();
    send("done", { report });
    return;
  }
  recordProbeDiagnosticEvent("probe-run", "start", { code: "DECODER_PROBE_STARTED" });
  try {
    stage('instrument', 'Installing test-only WebAssembly.Memory.grow tracing.');
    report.memoryTrace = installMemoryGrowTrace();
    report.memoryTrace.note = 'Instrumentation may not intercept every implementation path. No events is not proof that no growth was attempted.';

    stage('runtime-import', 'Importing only ONNX Runtime Web 1.17.3 WASM-only module.');
    const importStartedAt = performance.now();
    recordProbeDiagnosticEvent("runtime-import", "start", { asset: "onnxruntime-web-1.17.3" });
    let ort;
    try {
      ort = await import(RUNTIME_URL);
      recordProbeDiagnosticEvent("runtime-import", "success", {
        asset: "onnxruntime-web-1.17.3",
        durationMs: performance.now() - importStartedAt
      });
    } catch (importError) {
      recordProbeDiagnosticEvent("runtime-import", "failure", {
        asset: "onnxruntime-web-1.17.3",
        code: "PROBE_RUNTIME_IMPORT_FAILED",
        name: importError && importError.name,
        message: importError && importError.message,
        durationMs: performance.now() - importStartedAt
      });
      throw importError;
    }
    if (!ort?.InferenceSession || typeof ort.InferenceSession.create !== 'function' || !ort.env?.wasm) {
      throw new Error('ORT module does not expose expected InferenceSession.create/env.wasm API');
    }
    ort.env.wasm.wasmPaths = { 'ort-wasm.wasm': WASM_URL };
    ort.env.wasm.simd = false;
    ort.env.wasm.numThreads = 1;
    report.runtime.moduleExports = Object.keys(ort).filter(k => ['InferenceSession', 'Tensor', 'env', 'registerBackend'].includes(k));
    report.runtime.effectiveSettings = { wasmPaths: ort.env.wasm.wasmPaths, simd: ort.env.wasm.simd, numThreads: ort.env.wasm.numThreads };

    stage('decoder-fetch', 'Fetching the pinned UINT8 decoder only; no encoder or audio is loaded.');
    const fetchStartedAt = performance.now();
    recordProbeDiagnosticEvent("decoder-fetch", "start", { asset: "whisper-tiny-decoder" });
    let response;
    try {
      response = await fetch(MODEL_TRANSPORT_URL, { cache: 'no-store', credentials: 'omit', mode: 'cors' });
      recordProbeDiagnosticEvent("decoder-fetch", "response", {
        asset: "whisper-tiny-decoder",
        httpStatus: response.status,
        durationMs: performance.now() - fetchStartedAt
      });
    } catch (fetchError) {
      recordProbeDiagnosticEvent("decoder-fetch", "failure", {
        asset: "whisper-tiny-decoder",
        code: "PROBE_DECODER_FETCH_FAILED",
        name: fetchError && fetchError.name,
        message: fetchError && fetchError.message,
        durationMs: performance.now() - fetchStartedAt
      });
      throw fetchError;
    }
    report.model.httpStatus = response.status;
    report.model.ok = response.ok;
    report.model.responseUrl = urlWithoutQuery(response.url);
    report.model.contentLengthHeader = response.headers.get('content-length');
    if (!response.ok) throw new Error(`Decoder fetch failed with HTTP ${response.status}`);
    const buffer = await response.arrayBuffer();
    recordProbeDiagnosticEvent("decoder-fetch", "body-complete", {
      asset: "whisper-tiny-decoder",
      loadedBytes: buffer.byteLength,
      totalBytes: Number(response.headers.get("content-length")) || EXPECTED_BYTES
    });
    report.model.actualBytes = buffer.byteLength;
    if (buffer.byteLength !== EXPECTED_BYTES) throw new Error(`Decoder byte length mismatch: got ${buffer.byteLength}, expected ${EXPECTED_BYTES}`);
    stage('decoder-hash', 'Computing SHA-256 before session creation.');
    const hashStartedAt = performance.now();
    recordProbeDiagnosticEvent("decoder-hash", "start", { asset: MODEL_PATH });
    report.model.sha256 = await sha256Hex(buffer);
    recordProbeDiagnosticEvent("decoder-hash", "success", {
      asset: MODEL_PATH,
      durationMs: performance.now() - hashStartedAt,
      loadedBytes: buffer.byteLength
    });
    report.model.hashMatchesExpected = report.model.sha256.value ? report.model.sha256.value === EXPECTED_SHA256 : null;
    if (report.model.hashMatchesExpected === false) throw new Error('Decoder SHA-256 mismatch; refusing to create a session from unexpected bytes.');
    report.environment.perfMemoryBeforeSession = safePerfMemory();
    report.memoryTrace.growEventsBeforeSession = growEvents.length;

    stage('decoder-session-create', 'Calling InferenceSession.create() for the decoder only.');
    const sessionStartedAt = performance.now();
    recordProbeDiagnosticEvent("decoder-session-create", "start", { asset: MODEL_PATH });
    report.sessionOptions = { executionProviders: ['wasm'], graphOptimizationLevel: 'basic', executionMode: 'sequential', enableMemPattern: false, enableCpuMemArena: false };
    let session;
    try {
      session = await ort.InferenceSession.create(new Uint8Array(buffer), report.sessionOptions);
      recordProbeDiagnosticEvent("decoder-session-create", "success", {
        asset: MODEL_PATH,
        durationMs: performance.now() - sessionStartedAt
      });
    } catch (sessionError) {
      recordProbeDiagnosticEvent("decoder-session-create", "failure", {
        asset: MODEL_PATH,
        code: "PROBE_DECODER_SESSION_FAILED",
        name: sessionError && sessionError.name,
        message: sessionError && sessionError.message,
        durationMs: performance.now() - sessionStartedAt
      });
      throw sessionError;
    }
    report.environment.perfMemoryAfterSession = safePerfMemory();
    report.memoryTrace.growEventsAtSessionSuccess = growEvents.length;
    report.result = { status: 'decoder_session_created', message: 'Decoder-only session creation succeeded. This does not yet prove encoder initialization or transcription works.' };
    stage('decoder-session-success', 'PASS: decoder-only session created. This is not yet an end-to-end transcription test.');
    recordProbeDiagnosticEvent("decoder-session-release", "start", { asset: MODEL_PATH });
    try {
      await session.release();
      report.result.sessionReleased = true;
      recordProbeDiagnosticEvent("decoder-session-release", "success", { asset: MODEL_PATH });
    } catch (err) {
      report.result.sessionReleased = false;
      report.result.releaseError = safeErr(err);
      recordProbeDiagnosticEvent("decoder-session-release", "failure", {
        asset: MODEL_PATH,
        code: "PROBE_SESSION_RELEASE_FAILED",
        name: err && err.name,
        message: err && err.message
      });
    }
  } catch (err) {
    recordProbeDiagnosticEvent("probe-run", "failure", {
      code: "DECODER_PROBE_FAILED",
      name: err && err.name,
      message: err && err.message !== undefined ? err.message : err
    });
    report.environment.perfMemoryAtFailure = safePerfMemory();
    report.memoryTrace.growEventsAtFailure = growEvents.length;
    report.result = { status: 'decoder_session_failed', error: safeErr(err), interpretation: 'Use the last completed stage and recorded grow events. Do not infer a device-wide memory ceiling from this result alone.' };
    stage('failure', `FAIL: ${report.result.error.message}`);
  }
  report.elapsedMs = Math.round(performance.now() - t0);
  report.memoryTrace.events = growEvents;
  recordProbeDiagnosticEvent("probe-run", "complete", {
    code: report.result && report.result.status === "decoder_session_created" ? "DECODER_PROBE_COMPLETED" : "DECODER_PROBE_FINISHED_WITH_FAILURE",
    message: report.result && report.result.status
  });
  report.diagnosticsV2 = probeDiagnosticSnapshot();
  send('done', { report });
}
self.onmessage = (event) => {
  if (event.data?.type !== 'run') return;
  self.onmessage = null;
  run().catch(err => {
    recordProbeDiagnosticEvent("probe-run", "fatal", {
      code: "DECODER_PROBE_FATAL",
      name: err && err.name,
      message: err && err.message !== undefined ? err.message : err
    });
    send('fatal', { error: safeErr(err), diagnosticsV2: probeDiagnosticSnapshot() });
  });
};
