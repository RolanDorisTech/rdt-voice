"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const frontendPath = path.join(process.cwd(), "src/main.ts");
const nativePath = path.join(process.cwd(), "src-tauri/src/main.rs");
const localeRoot = path.join(process.cwd(), "src/locales");

const frontend = fs.readFileSync(frontendPath, "utf8");
const native = fs.readFileSync(nativePath, "utf8");

function containsNestedKey(value, key) {
  if (value === null || typeof value !== "object") return false;
  if (Object.prototype.hasOwnProperty.call(value, key)) return true;
  return Object.values(value).some((child) => containsNestedKey(child, key));
}

const listenerMarker = "void listenNative<Record<string, unknown>>(";
const listenerStart = frontend.indexOf(listenerMarker);
assert.notEqual(listenerStart, -1, "Native first-start progress listener is missing.");

const listenerEnd = frontend.indexOf(").catch((error) => {", listenerStart);
assert.notEqual(listenerEnd, -1, "Native progress subscription error handler is missing.");

const listener = frontend.slice(listenerStart, listenerEnd);

assert.match(
  listener,
  /"rdt-first-start-progress"/,
  "Frontend must subscribe to the native first-start event.",
);
assert.match(
  listener,
  /if \(!isWindowsOrLinuxRuntime\(\)\) return;/,
  "Native progress listener must remain Windows/Linux-only.",
);
assert.match(
  listener,
  /startProgress\.dataset\.firstStartPhase = phase;/,
  "Actual native phase must be retained for diagnostics.",
);
assert.match(
  listener,
  /phase === "benchmark-finished"/,
  "Completed native benchmark phase must be handled.",
);
assert.match(
  listener,
  /phase === "benchmark-skipped"/,
  "Skipped native benchmark phase must be handled.",
);
assert.match(
  listener,
  /setAttribute\("aria-busy", "false"\)/,
  "Terminal native progress states must clear the busy status.",
);

const normalStartMarker =
  'backend = await invoke<BackendStatus>("start_backend", {';
const normalStartIndex = frontend.indexOf(normalStartMarker);
assert.notEqual(normalStartIndex, -1, "Normal Start Server invocation is missing.");

const normalStartEnd = frontend.indexOf("});", normalStartIndex);
assert.notEqual(normalStartEnd, -1, "Normal Start Server invocation is incomplete.");

const normalStartCall = frontend.slice(normalStartIndex, normalStartEnd);
assert.match(
  normalStartCall,
  /showFirstStartUi:\s*isWindowsOrLinuxRuntime\(\)/,
  "Normal Start Server must opt into native progress only on Windows/Linux.",
);
assert.equal(
  (frontend.match(/showFirstStartUi\s*:/g) ?? []).length,
  1,
  "Only the ordinary Start Server call should opt into this UI flag.",
);

assert.match(
  native,
  /show_first_start_ui\.unwrap_or\(false\)/,
  "Native command must preserve false as its default UI behavior.",
);
assert.match(
  native,
  /app\.emit\("rdt-first-start-progress", payload\)/,
  "Native progress payload must be emitted to the subscribed event.",
);
assert.match(
  native,
  /fn first_start_progress_event\(/,
  "Native progress payload validation/mapping must remain present.",
);

const requiredMessageKeys = [
  "msg.benchmark_stage_finishing_up.1d20",
  "msg.benchmark_getting_ready.1d20",
  "msg.benchmark_skipped_title.1d20",
  "msg.benchmark_skipped_description.1d20",
  "msg.benchmark_intro_finding.1d22",
];

const localeFiles = fs.readdirSync(localeRoot)
  .filter((name) => name.endsWith(".json"))
  .sort();

assert.equal(localeFiles.length, 26, "Unexpected locale inventory; review locale parity.");

for (const name of localeFiles) {
  const localePath = path.join(localeRoot, name);
  const locale = JSON.parse(fs.readFileSync(localePath, "utf8"));

  for (const key of requiredMessageKeys) {
    assert.ok(
      containsNestedKey(locale, key),
      `${name} is missing nested localization key ${key}`,
    );
  }
}

console.log("PASS: native progress event subscription is present.");
console.log("PASS: ordinary Start Server opts in on Windows/Linux only.");
console.log("PASS: native progress default remains disabled unless requested.");
console.log("PASS: completed and skipped native phases are handled.");
console.log(
  `PASS: ${requiredMessageKeys.length} progress message keys exist across ${localeFiles.length} locales.`,
);
console.log("PASS: first-start progress contract.");
