"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const APP_ROOT = path.resolve(__dirname, '..');

const frontendPath = path.join(APP_ROOT, "src/main.ts");
const nativePath = path.join(APP_ROOT, "src-tauri/src/main.rs");
const localeRoot = path.join(APP_ROOT, "src/locales");

const frontend = fs.readFileSync(frontendPath, "utf8");
const native = fs.readFileSync(nativePath, "utf8");

function findNestedValue(value, key) {
  if (value === null || typeof value !== "object") return undefined;
  if (Object.prototype.hasOwnProperty.call(value, key)) return value[key];
  for (const child of Object.values(value)) {
    const found = findNestedValue(child, key);
    if (found !== undefined) return found;
  }
  return undefined;
}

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

assert.ok(localeFiles.length >= 26, `Expected at least 26 locale catalogs; found ${localeFiles.length}.`);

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

assert.match(
  frontend,
  /if \(!wasRunning && !isWindowsOrLinuxRuntime\(\) && precheckedStartupCache/,
  "The Apple/MLX first-run flow must not intercept Windows/Linux native startup.",
);
assert.match(
  frontend,
  /benchmarkInviteIntroDetail\.hidden = true/,
  "The Mac-specific intro sentence must be hidden on Windows/Linux.",
);
assert.match(
  frontend,
  /if \(isWindowsOrLinuxRuntime\(\)\) \{\s*await openManualHardwareSelector\(\);\s*\} else \{\s*openManualHardwareSelection\(\);/,
  "Windows/Linux Customize must reopen discovered hardware candidates, not MLX radios.",
);
assert.match(
  frontend,
  /windowsLinuxFirstStartBenchmarkSkipped/,
  "The native retry-limit notice must survive until the server startup result is known.",
);
assert.match(
  frontend,
  /const gpuLabel = windowsLinux \? "GPU" : appleGpuDisplayLabel/,
  "Windows/Linux device formatting must not expose an Apple GPU label.",
);

const deleteConfirmationKey =
  "msg.permanently_delete_only_these_selected_rdt_connect_mlx_model_caches_models_unselected_models_other_hugging_face_repositories_and_easywhisper_browser_data_will_remain_untouched.4235eebe";

for (const name of localeFiles) {
  const locale = JSON.parse(fs.readFileSync(path.join(localeRoot, name), "utf8"));
  const confirmation = findNestedValue(locale, deleteConfirmationKey);
  assert.equal(
    typeof confirmation,
    "string",
    `${name} is missing the model-cache deletion confirmation.`,
  );
  assert.doesNotMatch(
    confirmation,
    /\bMLX\b/i,
    `${name} still presents the shared model-cache deletion prompt as MLX-only.`,
  );
}

console.log("PASS: Windows/Linux bypasses the macOS first-run MLX flow.");
console.log("PASS: Windows/Linux hides the Mac-specific benchmark intro sentence.");
console.log("PASS: Windows/Linux Customize reopens its discovered hardware selector.");
console.log("PASS: native retry-limit feedback is retained through server startup.");
console.log("PASS: shared hardware formatting uses platform-neutral GPU/CPU labels.");
console.log("PASS: all 26 model-cache deletion prompts are platform-neutral.");
console.log("PASS: native progress event subscription is present.");
console.log("PASS: ordinary Start Server opts in on Windows/Linux only.");
console.log("PASS: native progress default remains disabled unless requested.");
console.log("PASS: completed and skipped native phases are handled.");
console.log(
  `PASS: ${requiredMessageKeys.length} progress message keys exist across ${localeFiles.length} locales.`,
);
console.log("PASS: first-start progress contract.");
