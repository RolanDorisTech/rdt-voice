"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const workerPath = path.resolve(__dirname, "../site/worker.js");
const htmlPath = path.resolve(__dirname, "../site/index.html");
const source = fs.readFileSync(workerPath, "utf8");
const html = fs.readFileSync(htmlPath, "utf8");

const runtimeRoot =
  'const RDT_OFFLINE_RUNTIME_ROOT = new URL("./assets/rdt-offline-runtime/", import.meta.url);';

const transformersUrl =
  'const TF_DIST = new URL("modern/", RDT_OFFLINE_RUNTIME_ROOT).href;';

const dynamicImport =
  '({ pipeline, env } = await import(TF_DIST + "transformers.min.js"));';

const ortUrl =
  'const ORT_WASM_DIST = new URL("modern/", RDT_OFFLINE_RUNTIME_ROOT).href;';

const legacyLoader =
  'const RDT_COMPAT_ORT_WASM_MODULE_URL = new URL("legacy/ort.wasm.min.js", RDT_OFFLINE_RUNTIME_ROOT).href;';

const legacyBinary =
  'const RDT_COMPAT_ORT_WASM_BINARY = new URL("legacy/ort-wasm.wasm", RDT_OFFLINE_RUNTIME_ROOT).href;';

const workerVersion = source.match(/const WORKER_VERSION = "([^"]+)";/);
assert.ok(workerVersion, "paired worker must declare WORKER_VERSION");
const expectedWorkerVersion = workerVersion[1];
const expectedWorkerUrl = "worker.js?v=" + expectedWorkerVersion;

const expectedBuildIdentity = /dev13-alpha-r99-[A-Za-z0-9._-]+/;
const firefoxWarning = "EasyWhisper runs much slower in Firefox. For faster transcription, try Chrome, Edge, Safari, Brave, or Opera.";

function occurrences(value, pattern) {
  return value.split(pattern).length - 1;
}

assert.equal(occurrences(source, runtimeRoot), 1,
  "Runtime root must resolve relative to the worker origin.");

assert.equal(occurrences(source, transformersUrl), 1,
  "Pinned Transformers.js 3.7.1 must use the same-origin modern runtime.");

assert.equal(source.includes("https://cdn.jsdelivr.net/npm/@huggingface/transformers@3.7.1/dist/"), false,
  "Production Transformers.js must not depend on the old CDN URL.");

assert.equal(occurrences(source, dynamicImport), 1,
  "Transformers.js must load exactly once using awaited dynamic import.");

assert.equal(occurrences(source, ortUrl), 1,
  "Pinned ONNX Runtime must use the same-origin modern runtime.");

assert.equal(source.includes("https://cdn.jsdelivr.net/npm/onnxruntime-web@1.22.0-dev.20250409-89f8206ba4/dist/"), false,
  "Production modern ONNX Runtime must not depend on the old CDN URL.");

assert.equal(occurrences(source, legacyLoader), 1,
  "The legacy ORT Web 1.17.3 loader must remain on the local legacy path.");

assert.equal(occurrences(source, legacyBinary), 1,
  "The legacy ORT Web 1.17.3 WASM binary must remain on the local legacy path.");

assert.equal(source.includes("import { pipeline, env } from "), false,
  "Static Transformers.js CDN import must not return.");

assert.ok(source.indexOf(runtimeRoot) < source.indexOf(transformersUrl));
assert.ok(source.indexOf(transformersUrl) < source.indexOf(dynamicImport));
assert.ok(source.indexOf(dynamicImport) <
  source.indexOf("env.backends.onnx.wasm.wasmPaths = ORT_WASM_DIST;"));

assert.ok(source.includes("const RDT_WASM_THREAD_PLAN = (() => {"));
assert.ok(source.includes("env.allowRemoteModels = true;"));
assert.ok(source.includes("env.useBrowserCache = true;"));
assert.ok(source.includes("env.useWasmCache = true;"));

assert.ok(source.includes(`const WORKER_VERSION = "${expectedWorkerVersion}";`));

assert.equal(occurrences(html, `new Worker("${expectedWorkerUrl}`), 3,
  "All three app/benchmark worker constructors must use the versioned URL.");

assert.equal(html.includes('new Worker("worker.js",'), false,
  "An unversioned worker constructor has returned.");

console.log("PASS: same-origin pinned Transformers.js and modern ONNX Runtime paths");
console.log("PASS: preserved local legacy ORT Web 1.17.3 loader and WASM paths");
console.log("PASS: awaited dynamic import; static import prohibited");
console.log("PASS: existing ONNX configuration, WASM threading and caches");
console.log(`PASS: worker diagnostic identity ${workerVersion[1]}`);
console.log(`PASS: three worker constructors use ${expectedWorkerUrl}`);
assert.match(html, expectedBuildIdentity,
  "Dev13 / R99 HTML build identity must remain present.");

assert.match(html, /const RDT_BUILD = "Build [rR]99";/,
  "HTML build label must remain Build R99.");

assert.ok(html.includes(firefoxWarning),
  "The existing Firefox-only warning must continue to recommend Safari.");

console.log("PASS: Dev13 / R99 HTML build identity");
console.log("PASS: Firefox-only warning unchanged; Safari remains recommended");
console.log("PASS: Safari worker import/cache regression contract");
