#!/usr/bin/env node
"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const appRoot = path.resolve(__dirname, "..");
const html = fs.readFileSync(path.join(appRoot, "index.html"), "utf8");
const frontend = fs.readFileSync(path.join(appRoot, "src", "main.ts"), "utf8");
const rust = fs.readFileSync(path.join(appRoot, "src-tauri", "src", "main.rs"), "utf8");

function section(source, startMarker, endMarker, label) {
  const start = source.indexOf(startMarker);
  assert.notEqual(start, -1, label + ": start marker is missing");
  const end = source.indexOf(endMarker, start + startMarker.length);
  assert.notEqual(end, -1, label + ": end marker is missing");
  return source.slice(start, end);
}

const rustFailureMapper = section(
  rust,
  "fn native_benchmark_safe_failure_code(",
  "fn native_benchmark_diagnostic_record(",
  "Rust safe benchmark failure mapper",
);
const rustRecord = section(
  rust,
  "fn native_benchmark_diagnostic_record(",
  "fn native_benchmark_diagnostics_path(",
  "Rust benchmark diagnostic record",
);
const rustStorage = section(
  rust,
  "fn append_native_benchmark_diagnostic(",
  "#[tauri::command]\nfn get_native_benchmark_diagnostics(",
  "Rust benchmark diagnostics persistence",
);
const rustRead = section(
  rust,
  "fn get_native_benchmark_diagnostics(",
  "#[cfg(test)]\nmod native_benchmark_1d30_privacy_tests",
  "Rust benchmark diagnostics reader",
);
const privateWriter = section(
  rust,
  "fn write_private_atomic(",
  "// Keep native pre-Python launch failures",
  "Rust private atomic writer",
);
const frontendUi = section(
  frontend,
  "async function refreshBenchmarkDiagnostics(",
  "benchmarkDiagnosticsRefreshButton.addEventListener",
  "Frontend benchmark diagnostics interaction",
);

for (const id of [
  "benchmark-diagnostics-refresh-button",
  "benchmark-diagnostics-copy-button",
  "benchmark-diagnostics-output",
]) {
  assert.ok(html.includes('id="' + id + '"'), "Diagnostics UI is missing #" + id);
  assert.ok(frontend.includes('$("' + id + '")'), "Frontend is not wired to #" + id);
}

assert.ok(
  /<article class="card developer-task-card developer-benchmark-diagnostics-card">/.test(html),
  "Benchmark diagnostics must remain in the developer diagnostics area",
);
assert.match(
  html,
  /aria-live="polite"[^>]*data-l10n-key="msg\.no_benchmark_attempts_recorded/,
  "Benchmark diagnostics output must announce updates accessibly",
);
assert.match(
  html,
  /Audio and transcript text are never included\./,
  "The diagnostics UI must accurately state its audio/transcript privacy boundary",
);
assert.match(
  html,
  /id="benchmark-diagnostics-refresh-button"[^>]*data-l10n-key=/,
  "Refresh control must retain its localization key",
);
assert.match(
  html,
  /id="benchmark-diagnostics-copy-button"[^>]*data-l10n-key=/,
  "Copy control must retain its localization key",
);

assert.ok(
  frontendUi.includes('"get_native_benchmark_diagnostics"'),
  "Frontend must call the native benchmark diagnostics command",
);
assert.ok(
  frontendUi.includes("JSON.stringify(report, null, 2)"),
  "Displayed/copied diagnostics must use the structured report JSON",
);
assert.ok(
  frontendUi.includes("benchmarkDiagnosticsOutput.textContent"),
  "Diagnostic report must be rendered as text, not HTML",
);
assert.ok(
  frontendUi.includes("navigator.clipboard.writeText(serialized)"),
  "Copy action must copy the same structured report shown to the user",
);
assert.ok(
  frontendUi.includes("showButtonFeedback(benchmarkDiagnosticsCopyButton)"),
  "Successful copy must provide button-level completion feedback",
);
assert.ok(
  frontendUi.includes("showButtonFeedback(benchmarkDiagnosticsRefreshButton, refreshLabel)"),
  "Successful refresh must provide button-level completion feedback",
);
assert.ok(frontendUi.includes("finally {"),
  "Diagnostics controls must be restored in a finally block");
assert.ok(
  frontendUi.includes("benchmarkDiagnosticsRefreshButton.disabled = false"),
  "Refresh control must be re-enabled after success or failure",
);
assert.ok(
  frontendUi.includes("benchmarkDiagnosticsCopyButton.disabled = false"),
  "Copy control must be re-enabled after success or failure",
);
assert.ok(
  frontendUi.includes('"Benchmark diagnostics are unavailable."'),
  "Read failures must use a fixed safe fallback instead of exposing raw native errors",
);
assert.ok(
  frontendUi.includes('if (copyReport) showNotice(benchmarkDiagnosticsOutput.textContent, "error")'),
  "Copy-mode read failures must be surfaced to the user",
);

for (const safeCode of [
  "transcript_segment_validation",
  "provider_verification_failed",
  "benchmark_lease_failed",
  "benchmark_cancelled",
  "benchmark_time_limit",
  "fixture_or_audio_decode_failed",
  "transcription_failed",
  "backend_api_failed",
  "benchmark_run_failed",
]) {
  assert.ok(
    rustFailureMapper.includes('"' + safeCode + '"'),
    "Safe failure-code allowlist is missing " + safeCode,
  );
}

assert.ok(
  rustRecord.includes('"schema": "rdt-connect-native-benchmark-attempt-v1"'),
  "Attempt record schema must be versioned",
);

for (const safeField of [
  "startedAtUnixMs", "finishedAtUnixMs", "elapsedMs", "fixtureMode",
  "candidateDevice", "candidateIndex", "candidateCount", "model", "platform",
  "architecture", "buildId", "appVersion", "backendReadyMs", "backendReused",
  "fixture", "outcome", "failureCategory", "lastPhase", "terminalOutcome",
  "failureCode", "measuredRunCount", "candidateComplete", "leaseReleaseConfirmed",
  "summary", "runs",
]) {
  assert.ok(
    rustRecord.includes('"' + safeField + '"'),
    "Whitelisted diagnostic record field is missing: " + safeField,
  );
}

assert.doesNotMatch(
  rustRecord,
  /"(?:transcript|text|audio|audioData|audioBytes|hardwareFingerprint|rawError|rawErrors|errorMessage)"\s*:/,
  "Benchmark diagnostic records must not serialize transcript/audio/raw-error/fingerprint fields",
);
assert.ok(rustRecord.includes('"providerName"'),
  "Useful verified provider metadata must remain available");
assert.ok(rustRecord.includes('"transcriptCharacters"'),
  "Aggregate transcript-length metadata may be retained without transcript content");

assert.ok(
  rustStorage.includes('"rdt-connect-native-benchmark-diagnostics-v1"'),
  "Persistent diagnostics must use the versioned document schema",
);
assert.ok(
  rustStorage.includes('"maximumAttempts": 20'),
  "Diagnostic history must remain bounded to twenty attempts",
);
assert.ok(
  rustStorage.includes("attempts.drain(0..excess)"),
  "Old attempts must be evicted when the retention limit is exceeded",
);

for (const privacyField of [
  "audioIncluded", "transcriptIncluded", "credentialsIncluded",
  "rawErrorsIncluded", "hardwareFingerprintIncluded",
]) {
  assert.ok(
    rustStorage.includes('"' + privacyField + '": false'),
    "Persisted diagnostics privacy declaration is missing/unsafe: " + privacyField,
  );
}

assert.ok(
  rustStorage.includes("write_private_atomic(&path, &bytes)"),
  "Diagnostic history must be written through the protected atomic writer",
);
assert.ok(rustRead.includes('"attempts": []'),
  "Missing diagnostic history must return an empty structured document");
assert.ok(rustRead.includes('"rawErrorsIncluded": false'),
  "Empty diagnostic document must preserve the privacy declaration");
assert.ok(rustStorage.includes("preserving the file"),
  "Corrupt existing diagnostic history must fail closed without overwriting it");
assert.ok(
  privateWriter.includes("set_private_permissions(&tmp, 0o600)"),
  "Temporary diagnostic files must be private before commit",
);
assert.ok(
  privateWriter.includes("set_private_permissions(path, 0o600)"),
  "Persisted diagnostic files must retain private permissions",
);
assert.ok(
  privateWriter.includes("fs::rename(&tmp, path)"),
  "Diagnostic persistence must atomically replace the file",
);

const handlerStart = rust.indexOf(".invoke_handler(tauri::generate_handler![");
assert.notEqual(handlerStart, -1, "Tauri command registration: handler list is missing");
const handlerEnd = rust.indexOf("]", handlerStart);
assert.notEqual(handlerEnd, -1, "Tauri command registration: handler list is unterminated");
const handlerMacro = rust.match(/tauri::generate_handler!\s*\[([\s\S]*?)\]/);
assert.ok(handlerMacro, "Tauri command registration: generate_handler! macro is missing");
const tauriHandlers = handlerMacro[1];
assert.ok(
  tauriHandlers.includes("get_native_benchmark_diagnostics"),
  "Native diagnostics command must be registered with Tauri",
);

console.log("PASS: Developer diagnostics UI exposes accessible refresh/copy controls and a live report region.");
console.log("PASS: Frontend refresh/copy handlers use the structured native report and give success/error feedback.");
console.log("PASS: Native attempt records use safe failure codes and an explicit whitelisted field set.");
console.log("PASS: Audio, transcript content, raw errors, credentials and hardware fingerprints are excluded.");
console.log("PASS: Diagnostic history is bounded, atomically written with private permissions, and fails closed on corrupt data.");
