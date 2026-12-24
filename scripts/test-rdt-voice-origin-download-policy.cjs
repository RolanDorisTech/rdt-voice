"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const START = "/* RDT_MODEL_ORIGIN_POLICY_START */";
const END = "/* RDT_MODEL_ORIGIN_POLICY_END */";

function occurrences(text, value) {
  return text.split(value).length - 1;
}

function extractPolicy(source, label) {
  const start = source.indexOf(START);
  const end = source.indexOf(END);
  assert.notEqual(start, -1, `${label}: policy start marker missing`);
  assert.ok(end > start, `${label}: policy end marker missing`);
  assert.equal(source.indexOf(START, start + START.length), -1,
    `${label}: duplicate policy marker`);
  return source.slice(start + START.length, end);
}

function compilePolicy(source, label, transport) {
  const block = extractPolicy(source, label);
  const context = {
    URL,
    self: { location: { origin: "https://example.com", href: "https://example.com/" } }
  };
  const expose = transport
    ? `this.api = {
         blocked: rdtModelDownloadsBlockedForOrigin,
         remote: rdtIsRemoteModelTransportUrl,
         assertAllowed: rdtAssertModelTransportOriginAllowed
       };`
    : `this.api = { blocked: rdtModelDownloadsBlockedForOrigin };`;
  vm.runInNewContext(block + "\n" + expose, context, { timeout: 1000 });
  return { context, api: context.api };
}

const blocked = [
  "http://example.com",
  "file:///tmp/rdt",
  "http://localhost:8765",
  "https://localhost",
  "https://device.localhost",
  "https://localhost.localdomain",
  "https://127.0.0.1",
  "https://127.255.255.254",
  "https://0.0.0.0",
  "https://10.0.0.8",
  "https://172.16.0.1",
  "https://172.31.255.254",
  "https://192.168.1.20",
  "https://169.254.10.20",
  "https://[::]",
  "https://[::1]",
  "https://[fc00::1]",
  "https://[fd12:3456::1]",
  "https://[fe80::1]",
  "https://[fec0::1]",
  "https://[::ffff:192.168.1.10]",
  "https://printer",
  "https://nas.local",
  "https://machine.lan",
  "https://api.internal",
  "https://device.home.arpa",
  "https://preview.test",
  "https://myserver.home"
];

const allowed = [
  "https://example.com",
  "https://rdt-voice-alpha.example.workers.dev",
  "https://desktop.tailnet.ts.net",
  "https://desktop.example.ts.net",
  "https://desktop.tailscale.net",
  "https://100.64.0.1",
  "https://100.127.255.254",
  "https://8.8.8.8"
];

const hfUrls = [
  "https://huggingface.co/onnx-community/whisper-tiny/resolve/revision/config.json",
  "https://cdn-lfs.huggingface.co/model.onnx",
  "https://cas-bridge.xethub.hf.co/model.onnx",
  "https://hf.co/onnx-community/whisper-tiny",
  "https://cdn.hf.co/model.onnx"
];

const otherUrls = [
  "https://rdt-voice-hf-proxy.rolandoristech.workers.dev/model",
  "https://rdt-voice-hf-metadata-proxy.rolandoristech.workers.dev/model",
  "https://cdn.jsdelivr.net/npm/onnxruntime-web/runtime.js",
  "https://github.com/rolandoristech/rdt-voice",
  "http://127.0.0.1:5000/transcribe",
  "http://localhost:8080/api/transcribe",
  "https://example.com/backend"
];

async function testProbe(probe, label) {
  const emitted = [];
  let fetchCount = 0;
  let importCount = 0;

  const self = {
    location: {
      origin: "http://127.0.0.1:8765",
      href: "http://127.0.0.1:8765/rdt-easywhisper-decoder-probe-worker.js"
    },
    crossOriginIsolated: false,
    onmessage: null
  };

  const context = {
    URL,
    self,
    navigator: {
      userAgent: "RDT origin-policy test",
      platform: "test",
      deviceMemory: 8,
      hardwareConcurrency: 8,
      gpu: null
    },
    performance: { now: () => 1, memory: null },
    crypto: { subtle: {} },
    postMessage: message => emitted.push(message),
    fetch: async () => {
      fetchCount++;
      throw new Error("Unexpected fetch on blocked origin");
    },
    console,
    TextEncoder,
    TextDecoder,
    Uint8Array,
    ArrayBuffer,
    DataView,
    SharedArrayBuffer,
    WebAssembly,
    setTimeout,
    clearTimeout
  };

  vm.runInNewContext(probe, context, {
    timeout: 3000,
    importModuleDynamically: async () => {
      importCount++;
      throw new Error("Unexpected runtime import on blocked origin");
    }
  });

  assert.equal(typeof self.onmessage, "function");
  self.onmessage({ data: { type: "run" } });
  await new Promise(resolve => setImmediate(resolve));

  const done = emitted.filter(item => item && item.type === "done" && item.report);
  assert.equal(done.length, 1, `${label}: expected exactly one done report`);
  assert.equal(
    done[0].report.result.status,
    "skipped-untrusted-origin",
    `${label}: expected blocked-origin skip status`
  );
  assert.equal(fetchCount, 0, `${label}: blocked probe performed fetch`);
  assert.equal(importCount, 0, `${label}: blocked probe imported ORT runtime`);
  assert.equal(
    emitted.some(item => item && item.type === "stage"),
    false,
    `${label}: blocked probe entered model/runtime stages`
  );
}

async function testRoot(root) {
  const worker = fs.readFileSync(path.join(root, "worker.js"), "utf8");
  const html = fs.readFileSync(path.join(root, "index.html"), "utf8");
  const probe = fs.readFileSync(
    path.join(root, "rdt-easywhisper-decoder-probe-worker.js"),
    "utf8"
  );
  const label = path.basename(root);

  const version = worker.match(/const WORKER_VERSION = "([^"]+)";/);
  assert.ok(version, `${label}: WORKER_VERSION missing`);

  const primaryUrl = `new Worker("worker.js?v=${version[1]}`;
  assert.equal(occurrences(html, primaryUrl), 3,
    `${label}: expected three primary worker constructors`);

  const probeUrl =
    `new URL("./rdt-easywhisper-decoder-probe-worker.js?v=${version[1]}",location.href)`;
  assert.equal(occurrences(html, probeUrl), 1,
    `${label}: expected one versioned separate probe worker`);

  const workerPolicy = compilePolicy(worker, `${label} worker`, true);
  const hostPolicy = compilePolicy(html, `${label} host`, false);
  const probePolicy = compilePolicy(probe, `${label} probe`, false);

  for (const origin of blocked) {
    assert.equal(workerPolicy.api.blocked(origin), true,
      `${label}: should block ${origin}`);
  }
  for (const origin of allowed) {
    assert.equal(workerPolicy.api.blocked(origin), false,
      `${label}: should allow ${origin}`);
  }
  for (const origin of [...blocked, ...allowed]) {
    const expected = workerPolicy.api.blocked(origin);
    assert.equal(hostPolicy.api.blocked(origin), expected,
      `${label}: host policy mismatch for ${origin}`);
    assert.equal(probePolicy.api.blocked(origin), expected,
      `${label}: probe policy mismatch for ${origin}`);
  }

  for (const url of hfUrls) {
    assert.equal(workerPolicy.api.remote(url), true,
      `${label}: HF transport not recognized: ${url}`);
  }
  for (const url of otherUrls) {
    assert.equal(workerPolicy.api.remote(url), false,
      `${label}: non-model transport misclassified: ${url}`);
  }

  workerPolicy.context.self.location.origin = "http://127.0.0.1:8765";
  for (const url of hfUrls) {
    assert.throws(
      () => workerPolicy.api.assertAllowed(url),
      error => error && error.code === "RDT_UNTRUSTED_ORIGIN_MODEL_DOWNLOAD_BLOCKED",
      `${label}: local origin did not block ${url}`
    );
  }
  for (const url of otherUrls) {
    assert.doesNotThrow(
      () => workerPolicy.api.assertAllowed(url),
      `${label}: non-model transport blocked: ${url}`
    );
  }

  workerPolicy.context.self.location.origin = "https://desktop.tailnet.ts.net";
  assert.doesNotThrow(() => workerPolicy.api.assertAllowed(hfUrls[0]),
    `${label}: Tailscale MagicDNS HTTPS must remain allowed`);
  workerPolicy.context.self.location.origin = "https://100.64.0.1";
  assert.doesNotThrow(() => workerPolicy.api.assertAllowed(hfUrls[0]),
    `${label}: Tailscale CGNAT HTTPS must remain allowed`);

  const hfStart = worker.indexOf("async function rdtHfAwareFetch");
  const metadataStart = worker.indexOf("async function rdtFetchPinnedTinyMetadata", hfStart);
  assert.ok(hfStart >= 0 && metadataStart > hfStart,
    `${label}: primary fetch functions missing`);
  const hfBody = worker.slice(hfStart, metadataStart);

  assert.ok(hfBody.includes("rdtAssertModelTransportOriginAllowed(input)"),
    `${label}: malformed-input fallback lacks guard`);
  const guardIndex = hfBody.indexOf("rdtAssertModelTransportOriginAllowed(req.url)");
  assert.ok(guardIndex >= 0, `${label}: normalized request lacks guard`);
  const proxyIndex = hfBody.indexOf("rdtHfProxyUrl(req.url)");
  const networkFetchIndex = hfBody.indexOf("rdtNativeFetchWithRetry(req");
  assert.ok(proxyIndex > guardIndex,
    `${label}: guard must precede proxy routing`);
  assert.ok(networkFetchIndex > guardIndex,
    `${label}: guard must precede network model transport`);

  const metadataEnd = worker.indexOf(
    "globalThis.fetch = rdtFetchPinnedTinyMetadata",
    metadataStart
  );
  assert.ok(metadataEnd > metadataStart);
  const metadataBody = worker.slice(metadataStart, metadataEnd);
  const localIndex = metadataBody.indexOf("rdtLocalModelProbeResponse(input,init)");
  const metadataGuard = metadataBody.indexOf("rdtAssertModelTransportOriginAllowed(input)");
  const requestIndex = metadataBody.indexOf("rdtTinyMetadataRequest(input)");
  assert.ok(
    localIndex >= 0 && metadataGuard > localIndex && requestIndex > metadataGuard,
    `${label}: local /models/ response must remain before remote guard`
  );

  for (const invariant of [
    "env.allowRemoteModels = true;",
    "env.useBrowserCache = true;",
    "env.useWasmCache = true;",
    "rdtNativeFetchWithRetry",
    "rdtWrapModelResponseStream",
    "rdtVerifyPinnedTinyMetadataResponse",
    "rdtLocalModelProbeResponse(input,init)"
  ]) {
    assert.ok(worker.includes(invariant),
      `${label}: existing inference/cache invariant missing: ${invariant}`);
  }

  const hostGuard = html.indexOf(
    "const _rdtProbeOriginBlocked = rdtModelDownloadsBlockedForOrigin(location.origin);"
  );
  const hostConstructor = html.indexOf("probeWorker=new Worker(new URL(");
  assert.ok(hostGuard >= 0 && hostConstructor > hostGuard,
    `${label}: host guard must precede probe Worker constructor`);
  assert.ok(html.includes("nav.onLine===false || _rdtProbeOriginBlocked)"));
  assert.ok(html.includes('"skipped-untrusted-origin"'));
  assert.ok(html.includes("Cached local inference is not disabled."));

  const probeSkip = probe.indexOf("DECODER_PROBE_UNTRUSTED_ORIGIN");
  const runtimeImport = probe.indexOf("await import(RUNTIME_URL)");
  const modelFetch = probe.indexOf("fetch(MODEL_TRANSPORT_URL");
  assert.ok(
    probeSkip >= 0 && runtimeImport > probeSkip && modelFetch > probeSkip,
    `${label}: probe guard must precede runtime import and model fetch`
  );

  await testProbe(probe, label);

  console.log(`PASS: ${label} origin allow/block matrix`);
  console.log(`PASS: ${label} narrow HF-only transport classification`);
  console.log(`PASS: ${label} Tailscale MagicDNS and CGNAT HTTPS`);
  console.log(`PASS: ${label} guard precedes proxy and network model transport`);
  console.log(`PASS: ${label} local /models/ and inference/cache invariants`);
  console.log(`PASS: ${label} host skips before probe construction`);
  console.log(`PASS: ${label} probe has zero fetches and runtime imports`);
  console.log(`PASS: ${label} three primary and one separate probe identity`);
}

(async () => {
  const roots = process.argv.slice(2).map(value => path.resolve(value));
  if (!roots.length) roots.push(path.resolve(__dirname, "../site"));
  for (const root of roots) await testRoot(root);
  console.log("PASS: RDT Voice origin-download regression contract");
})().catch(error => {
  console.error(error && error.stack || error);
  process.exitCode = 1;
});
