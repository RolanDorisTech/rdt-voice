#!/usr/bin/env node
"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const appRoot = path.resolve(__dirname, "..");
const rustPath = path.join(appRoot, "src-tauri", "src", "main.rs");
const tsPath = path.join(appRoot, "src", "main.ts");
const rust = fs.readFileSync(rustPath, "utf8");
const ts = fs.readFileSync(tsPath, "utf8");

function between(source, startMarker, endMarker, label) {
  const start = source.indexOf(startMarker);
  assert.notEqual(start, -1, label + ": start marker missing");
  const end = source.indexOf(endMarker, start + startMarker.length);
  assert.notEqual(end, -1, label + ": end marker missing");
  return source.slice(start, end);
}

const progressFunction = between(
  rust,
  "fn first_start_progress_event(",
  "#[cfg(any(windows, target_os = \"linux\"))]\nfn first_start_cpu_readiness_passed",
  "Rust progress payload mapper"
);
const summaryFunction = between(
  rust,
  "fn first_start_confirmation_summary(",
  "#[cfg(any(windows, target_os = \"linux\"))]\nfn ensure_windows_linux_first_start_benchmark",
  "Rust confirmation summary"
);
const listener = between(
  ts,
  "void listenNative<Record<string, unknown>>(",
  "firstStartConfirmationButton.addEventListener",
  "TypeScript first-start event listener"
);

assert.match(
  rust,
  /#\[cfg\(any\(windows,\s*target_os = "linux"\)\)\]\s*fn first_start_progress_event/
);
assert.match(
  rust,
  /#\[cfg\(any\(windows,\s*target_os = "linux"\)\)\]\s*fn first_start_confirmation_summary/
);
assert.match(
  rust,
  /app\.emit\(\s*"rdt-first-start-progress"/,
  "Rust must emit the event consumed by the frontend"
);
assert.match(
  listener,
  /"rdt-first-start-progress"/,
  "Frontend event name must exactly match the Rust emitter"
);
assert.match(
  listener,
  /if \(!isWindowsOrLinuxRuntime\(\)\) return;/,
  "Native first-start progress must be Windows/Linux-only"
);
assert.match(
  ts,
  /showFirstStartUi:\s*isWindowsOrLinuxRuntime\(\)/,
  "Only the Windows/Linux normal Start Server path opts in to first-start UI"
);
assert.match(
  rust,
  /fn ensure_windows_linux_first_start_benchmark\(/,
  "Rust Windows/Linux first-start orchestration must remain present"
);

for (const field of [
  "verified",
  "status",
  "eligible_count",
  "benchmarkable_count",
  "discovered_count",
  "completed_count",
  "pending_count",
  "candidate_index",
  "candidate_count",
  "total_ms",
  "selection_kind",
  "cpu_readiness_verified",
]) {
  assert.ok(
    progressFunction.includes("\"" + field + "\""),
    "Rust progress mapper dropped worker field: " + field
  );
}

for (const field of [
  "phase",
  "model",
  "device",
  "provider",
  "selectionKind",
  "comparisonComplete",
  "partial",
  "qualifiedCount",
  "failedCount",
  "pendingCount",
  "medianInferenceMs",
  "measuredRunCount",
]) {
  assert.ok(
    summaryFunction.includes("\"" + field + "\""),
    "Rust confirmation summary omitted field: " + field
  );
}

for (const field of [
  "phase",
  "startNowAvailable",
  "device",
  "provider",
  "comparisonComplete",
  "medianInferenceMs",
  "qualifiedCount",
  "failedCount",
  "pendingCount",
]) {
  assert.ok(
    listener.includes("payload." + field),
    "TypeScript confirmation/progress UI does not consume payload." + field
  );
}

for (const phase of [
  "optimization-started",
  "benchmark-awaiting-confirmation",
  "benchmark-finished",
  "benchmark-skipped",
]) {
  assert.ok(
    listener.includes("\"" + phase + "\""),
    "TypeScript is missing first-start phase: " + phase
  );
}

assert.match(
  rust,
  /first_start_cpu_readiness_passed\(&progress\)/,
  "Start Now availability must depend on verified CPU readiness"
);
assert.match(
  rust,
  /"startNowAvailable"\s*:\s*false/,
  "Start Now must initially be unavailable"
);
assert.match(
  ts,
  /payload\.comparisonComplete === true/,
  "Frontend must distinguish completed comparison from provisional recommendation"
);
assert.match(
  ts,
  /windowsLinuxFirstStartAwaitingConfirmation\s*=\s*true/,
  "Frontend must enter the explicit confirmation state"
);
assert.match(
  ts,
  /invoke<boolean>\("confirm_first_start"/,
  "User confirmation must invoke the native confirmation command"
);

console.log("PASS: Rust and TypeScript use the same first-start progress event.");
console.log("PASS: Worker progress metadata is preserved by the Rust event mapper.");
console.log("PASS: Native confirmation summary fields are represented in the UI consumer.");
console.log("PASS: Optimization, confirmation, finished and skipped phases are handled.");
console.log("PASS: Start Now remains gated by verified CPU readiness.");
console.log("PASS: First-start UI opt-in remains Windows/Linux-only; macOS manual MLX remains separate.");
