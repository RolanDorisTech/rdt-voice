import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const scriptDir = path.dirname(fileURLToPath(import.meta.url));
const connectRoot = path.resolve(scriptDir, "..");
const resourceRoot = path.join(connectRoot, "src-tauri/resources/rdt_voice_web");
const manifestPath = path.join(connectRoot, "src-tauri/resources/rdt_voice_web_manifest.json");
const sourceRoot = path.resolve(
  process.env.RDT_VOICE_WEB_SOURCE || path.join(connectRoot, "..", "site")
);

const expectedIdentity = {
  manifest_schema: "rdt-connect-alpha-offline-v3",
  product_version: "0.2.0-dev.13",
  source_build_label: "dev13-alpha-r99-v63-settings-privacy-i18n-20261207-041340-0b9940a492",
  bundle_version: "alpha-testing-current",
  alpha_locale_file_count: 52,
  connect_support_file_count: 7,
};

const expectedIndexTransforms = [
  "rdt-connect-offline-easywhisper-v3-native-oom-bridge-v1",
  "rdt-connect-offline-easywhisper-remote-origin-v3"
];

function fail(message) {
  console.error(`Embedded Dev13/R99 Voice preflight failed: ${message}`);
  process.exit(1);
}

function sha256(file) {
  return createHash("sha256").update(fs.readFileSync(file)).digest("hex");
}

function collectInventory(directory, label) {
  const result = {};

  function visit(current) {
    for (const entry of fs.readdirSync(current, { withFileTypes: true })) {
      const absolute = path.join(current, entry.name);
      const relative = path.relative(directory, absolute).split(path.sep).join("/");

      if (entry.isSymbolicLink()) {
        fail(`${label} contains a symlink: ${relative}`);
      }
      if (entry.isDirectory()) {
        visit(absolute);
      } else if (entry.isFile()) {
        if (entry.name !== ".DS_Store") result[relative] = sha256(absolute);
      } else {
        fail(`${label} contains an unsupported filesystem entry: ${relative}`);
      }
    }
  }

  visit(directory);
  return result;
}

function sameKeys(left, right) {
  return JSON.stringify(Object.keys(left).sort()) ===
    JSON.stringify(Object.keys(right).sort());
}

function requireHash(value, label) {
  if (typeof value !== "string" || !/^[0-9a-f]{64}$/.test(value)) {
    fail(`${label} is not a valid SHA-256 value`);
  }
}

if (fs.existsSync(sourceRoot) && fs.lstatSync(sourceRoot).isSymbolicLink()) {
  fail(`configured RDT_VOICE_WEB_SOURCE is a symlink: ${sourceRoot}`);
}
if (!fs.existsSync(sourceRoot) || !fs.statSync(sourceRoot).isDirectory()) {
  fail(`required tracked Dev13/R99 source directory is missing: ${sourceRoot}`);
}
if (fs.lstatSync(resourceRoot, { throwIfNoEntry: false })?.isSymbolicLink()) {
  fail("embedded resource directory must not be a symlink");
}
if (!fs.existsSync(resourceRoot) || !fs.statSync(resourceRoot).isDirectory()) {
  fail("embedded resource directory is missing");
}
if (!fs.existsSync(manifestPath) || fs.lstatSync(manifestPath).isSymbolicLink()) {
  fail("embedded resource manifest is missing or unsafe");
}

const manifest = JSON.parse(fs.readFileSync(manifestPath, "utf8"));

for (const [key, expected] of Object.entries(expectedIdentity)) {
  if (manifest[key] !== expected) fail(`R99 manifest ${key} mismatch`);
}

const alpha = manifest.alpha_source_files;
const support = manifest.connect_support_files;
const transformed = manifest.transformed_files;
const files = manifest.files;

if (!alpha || typeof alpha !== "object" || Object.keys(alpha).length !== 65) {
  fail("R99 manifest must contain exactly 65 Alpha source records");
}
if (!support || typeof support !== "object" || Object.keys(support).length !== 7) {
  fail("R99 manifest must contain exactly seven Connect support records");
}
if (!transformed || !sameKeys(transformed, { "index.html": true, "worker.js": true })) {
  fail("R99 transformation inventory must contain index.html and worker.js only");
}
if (!files || typeof files !== "object" || Object.keys(files).length !== 82 ||
    manifest.file_count !== 82) {
  fail("R99 embedded manifest must contain exactly 82 files");
}

const indexRecord = transformed["index.html"];
if (!indexRecord || !sameKeys(indexRecord, {
  source_sha256: true, staged_sha256: true, transforms: true
})) {
  fail("R99 index transformation metadata keys are invalid");
}
if (JSON.stringify(indexRecord.transforms) !== JSON.stringify(expectedIndexTransforms)) {
  fail("R99 index transforms must be native OOM bridge followed by remote origin");
}
requireHash(indexRecord.source_sha256, "index source hash");
requireHash(indexRecord.staged_sha256, "index staged hash");

const workerRecord = transformed["worker.js"];
if (!workerRecord || !sameKeys(workerRecord, {
  transform: true, source_sha256: true, staged_sha256: true
}) || workerRecord.transform !== "rdt-offline-runtime-worker-v1") {
  fail("R99 worker transformation metadata is invalid");
}
requireHash(workerRecord.source_sha256, "worker source hash");
requireHash(workerRecord.staged_sha256, "worker staged hash");

const sourceInventory = collectInventory(sourceRoot, "R99 source");
if (!sameKeys(sourceInventory, alpha)) {
  fail("tracked R99 source path inventory differs from the 65-entry manifest");
}
const sourceLocaleCount = Object.keys(sourceInventory).filter(
  name => name.startsWith("locales/") && name.toLowerCase().endsWith(".json")
).length;
if (sourceLocaleCount !== 52) {
  fail(`R99 source must contain exactly 52 locale JSON files; found ${sourceLocaleCount}`);
}
for (const [name, expected] of Object.entries(alpha)) {
  requireHash(expected, `R99 source ${name}`);
  if (sourceInventory[name] !== expected) fail(`R99 source hash mismatch: ${name}`);
}

const embeddedInventory = collectInventory(resourceRoot, "embedded resource");
if (Object.keys(embeddedInventory).length !== 82 || !sameKeys(embeddedInventory, files)) {
  fail("embedded resource inventory does not match the exact 82-file manifest");
}
for (const [name, expected] of Object.entries(files)) {
  requireHash(expected, `embedded file ${name}`);
  if (embeddedInventory[name] !== expected) fail(`embedded resource hash mismatch: ${name}`);
}

const embeddedLocales = Object.keys(embeddedInventory).filter(
  name => name.startsWith("locales/") && name.toLowerCase().endsWith(".json")
).length;
if (embeddedLocales !== 52) {
  fail(`embedded bundle must contain 52 locale JSON files; found ${embeddedLocales}`);
}

const htmlPath = path.join(resourceRoot, "index.html");
const html = fs.readFileSync(htmlPath, "utf8");

const requiredMarkers = [
  '<meta name="rdt-connect-offline-easywhisper" content="disabled">',
  "/* RDT_CONNECT_REMOTE_ORIGIN_V1 */",
  "function rdtDefaultBackendUrl(",
  "u.origin === window.location.origin",
  'params.get("rdt_connect_native_oom_message")',
  'params.delete("rdt_connect_native_oom_message")',
  "RDT_CONNECT_NATIVE_OOM_MESSAGE",
  "incomingNativeOomMessage.length <= 240",
  "function rdtIsNativeServerOutOfMemory(",
  "function rdtNativeServerOutOfMemoryMessage()",
  "_httpStatus === 503 && /out of memory/i.test(_serverDetail)",
  "RDT_NATIVE_SERVER_OUT_OF_MEMORY",
  "rdtIsNativeServerOutOfMemory(resp.status,t)",
  "setError(rdtNativeServerOutOfMemoryMessage())"
];

for (const marker of requiredMarkers) {
  if (!html.includes(marker)) fail(`Connect integration marker missing: ${marker}`);
}

const controlCharacterGuard =
  "&& !/[" + String.fromCharCode(92) + "u0000-" +
  String.fromCharCode(92) + "u001f]/.test(incomingNativeOomMessage)";
if (!html.includes(controlCharacterGuard)) {
  fail("native OOM message validation must reject control characters U+0000-U+001F");
}

const offlineMarker = '<meta name="rdt-connect-offline-easywhisper" content="disabled">';
if (html.split(offlineMarker).length - 1 !== 1) {
  fail("offline EasyWhisper marker must occur exactly once");
}
const remoteMarker = "/* RDT_CONNECT_REMOTE_ORIGIN_V1 */";
if (html.split(remoteMarker).length - 1 !== 1) {
  fail("remote-origin marker must occur exactly once");
}
const batchOom = html.indexOf("_httpStatus === 503 && /out of memory/i.test(_serverDetail)");
const batchGeneric = html.indexOf(": _httpStatus >= 500");
if (batchOom < 0 || batchGeneric < 0 || batchOom >= batchGeneric) {
  fail("native 503 OOM batch mapping must precede generic HTTP 500 mapping");
}

const checker = spawnSync(
  process.execPath,
  [path.join(scriptDir, "check-embedded-rdt-voice.mjs")],
  {
    cwd: connectRoot,
    env: { ...process.env, RDT_VOICE_WEB_SOURCE: sourceRoot },
    stdio: "inherit"
  }
);
if (checker.error) fail(`could not run embedded resource checker: ${checker.error.message}`);
if (checker.status !== 0) process.exit(checker.status ?? 1);

console.log(
  `PASS: Dev13/R99 embedded Voice preflight — ${embeddedLocales} locales, ` +
  `${Object.keys(embeddedInventory).length} files, ordered OOM and remote-origin transforms.`
);
