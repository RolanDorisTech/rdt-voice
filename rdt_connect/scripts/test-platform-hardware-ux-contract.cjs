const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "..");
const frontendPath = path.join(root, "src", "main.ts");
const htmlPath = path.join(root, "index.html");
const packagePath = path.join(root, "package.json");
const localeRoot = path.join(root, "src", "locales");

const frontend = fs.readFileSync(frontendPath, "utf8");
const html = fs.readFileSync(htmlPath, "utf8");
const packageJson = JSON.parse(fs.readFileSync(packagePath, "utf8"));
const localeFiles = fs.readdirSync(localeRoot)
  .filter((name) => name.toLowerCase().endsWith(".json"))
  .sort();

assert.ok(
  localeFiles.length >= 26,
  `Expected at least 26 locale catalogs; found ${localeFiles.length}.`,
);

function findNestedValues(value, key, found = []) {
  if (value === null || typeof value !== "object") return found;
  if (Object.prototype.hasOwnProperty.call(value, key)) found.push(value[key]);
  for (const child of Object.values(value)) findNestedValues(child, key, found);
  return found;
}

function localeValue(locale, filename, key) {
  const values = findNestedValues(locale, key);
  assert.equal(
    values.length,
    1,
    `${filename} must contain exactly one ${key} translation.`,
  );
  assert.equal(typeof values[0], "string", `${filename}:${key} must be text.`);
  assert.ok(values[0].trim().length > 0, `${filename}:${key} must not be empty.`);
  return values[0];
}

const deletionKey =
  "msg.permanently_delete_only_these_selected_rdt_connect_mlx_model_caches_models_unselected_models_other_hugging_face_repositories_and_easywhisper_browser_data_will_remain_untouched.4235eebe";
const sharedPlatformCopy = {
  "remoteAccess.vpnRequirement": ["vpnServiceType"],
  "remoteAccess.installTailscale": ["officialGuide"],
  "msg.for_phone_access_use_remote_access_do_not_in.c7927552": [],
};

const requiredLocaleKeys = [
  deletionKey,
  "remoteAccess.vpnRequirement",
  "remoteAccess.installTailscale",
  "msg.for_phone_access_use_remote_access_do_not_in.c7927552",
  "msg.benchmark_skipped_title.1d20",
  "msg.benchmark_skipped_description.1d20",
  "msg.benchmark_run_button.1d22",
];

for (const filename of localeFiles) {
  const locale = JSON.parse(
    fs.readFileSync(path.join(localeRoot, filename), "utf8"),
  );
  for (const key of requiredLocaleKeys) localeValue(locale, filename, key);

  const deletionPrompt = localeValue(locale, filename, deletionKey);
  assert.doesNotMatch(
    deletionPrompt,
    /MLX/i,
    `${filename} still describes the shared Whisper cache action as MLX-only.`,
  );
  assert.doesNotMatch(
    deletionPrompt,
    /Apple Silicon|Apple GPU|Apple CPU|macOS/i,
    `${filename} exposes Apple-specific cache wording outside the macOS-only UI.`,
  );

  for (const [key, expectedPlaceholders] of Object.entries(sharedPlatformCopy)) {
    const value = localeValue(locale, filename, key);
    assert.doesNotMatch(
      value,
      /\b(?:Mac|macOS|MacBook|Apple(?: Silicon| GPU| CPU)?|MLX|Metal|faster-whisper)\b/i,
      `${filename}:${key} contains Apple/macOS/MLX wording in shared cross-platform UI.`,
    );
    const actualPlaceholders = Array.from(
      value.matchAll(/\{([A-Za-z0-9_]+)\}/g),
      (match) => match[1],
    ).sort();
    assert.deepEqual(
      actualPlaceholders,
      [...expectedPlaceholders].sort(),
      `${filename}:${key} placeholder contract changed.`,
    );
  }
}

// Windows/Linux Start Server must not enter the Apple/MLX first-run flow.
assert.match(
  frontend,
  /if\s*\(!wasRunning\s*&&\s*!isWindowsOrLinuxRuntime\(\)\s*&&\s*precheckedStartupCache\?\.modelCached/,
  "The Apple/MLX first-run flow must be excluded from Windows/Linux startup.",
);

// The shared first-run dialog contains a Mac-specific sentence; do not show it
// when the Windows/Linux manual selector reuses that dialog.
assert.match(
  frontend,
  /if\s*\(isWindowsOrLinuxRuntime\(\)\)\s*benchmarkInviteIntroDetail\.hidden\s*=\s*true/,
  "The Mac-specific benchmark introduction must be hidden on Windows/Linux.",
);

// Customize must return to the discovered native candidate inventory on
// Windows/Linux; Apple GPU/CPU preference controls remain macOS-only.
assert.match(
  frontend,
  /if\s*\(isWindowsOrLinuxRuntime\(\)\)\s*\{\s*await openManualHardwareSelector\(\);\s*\}\s*else\s*\{\s*openManualHardwareSelection\(\);/,
  "Windows/Linux Customize must reopen the discovered candidate selector.",
);

// Shared device formatting and lifetime attribution must not brand devices
// as Apple hardware on Windows/Linux.
assert.match(
  frontend,
  /const gpuLabel\s*=\s*windowsLinux\s*\?\s*"GPU"\s*:\s*appleGpuDisplayLabel/,
  "Windows/Linux GPU labels must be platform-neutral.",
);
assert.match(
  frontend,
  /const cpuLabel\s*=\s*windowsLinux\s*\?\s*"CPU"\s*:\s*"Apple CPU"/,
  "Windows/Linux CPU labels must be platform-neutral.",
);
assert.match(
  frontend,
  /isWindowsOrLinuxRuntime\(\)[\s\S]{0,260}return "CPU";/,
  "Windows/Linux lifetime CPU attribution must not use Apple branding.",
);

// A retry-limit event must remain visible through the ensuing server startup.
assert.match(
  frontend,
  /if\s*\(phase\s*===\s*"benchmark-skipped"\)\s*\{\s*windowsLinuxFirstStartBenchmarkSkipped\s*=\s*true/,
  "The native skipped phase must be retained by the frontend.",
);
assert.match(
  frontend,
  /selectedModelStarted[\s\S]{0,500}windowsLinuxFirstStartBenchmarkSkipped/,
  "The retry-limit explanation must be shown after successful startup.",
);

// Do not accidentally remove the actual macOS MLX implementation while
// correcting Windows/Linux presentation.
assert.match(frontend, /provider === "mlx-metal-gpu"/);
assert.match(frontend, /provider === "mlx-cpu-selected"/);
assert.match(frontend, /openManualHardwareSelection\(\)/);

// Ensure the first-start UX contract is exercised by the ordinary frontend
// build, which is the build entry point used by packaging workflows.
const buildScript = packageJson.scripts?.build;
assert.equal(typeof buildScript, "string", "package.json must define scripts.build.");
assert.match(
  buildScript,
  /node scripts\/test-platform-hardware-ux-contract\.cjs/,
  "The platform hardware UX contract must run as part of npm run build.",
);

assert.match(
  html,
  /aria-label="Hardware options and transcription benchmark"/,
  "The benchmark card accessibility label must not assume Apple hardware.",
);


// Shared Remote Access and HTTPS guidance must remain platform-neutral.
assert.match(html, /data-l10n-rich="remoteAccess\.vpnRequirement"/);
assert.match(html, /data-l10n-rich="remoteAccess\.installTailscale"/);
assert.match(
  html,
  /data-l10n-key="msg\.for_phone_access_use_remote_access_do_not_in\.c7927552"/,
);
assert.doesNotMatch(
  html,
  /HTTPS encrypts the connection between this Mac/i,
  "Static HTTPS fallback copy must not identify the host as a Mac.",
);
assert.doesNotMatch(
  html,
  /Your CA private key remains on this Mac/i,
  "Static HTTPS setup fallback copy must use platform-neutral language.",
);

// Legacy Apple model options must be removed on Windows/Linux, and a failed
// native model catalog must fail closed rather than expose MLX fallback models.
assert.match(frontend, /hideAppleModelFallbackChoicesOnWindowsLinux\(\);/);
assert.match(
  frontend,
  /if\s*\(isWindowsOrLinuxRuntime\(\)\)\s*\{\s*failPlatformModelCatalog\(\);\s*return;\s*\}/,
  "Windows/Linux must not fall back to the bundled Apple MLX model catalog.",
);

// Apple-only controls remain hidden while the shared native benchmark action
// and Windows/Linux candidate inventory remain available.
assert.match(
  frontend,
  /if\s*\(isWindowsOrLinuxRuntime\(\)\)\s*\{\s*inferenceDeviceCard\?\.classList\.add\("hidden"\);\s*mlxBenchmarkDescription\?\.classList\.add\("hidden"\);/,
  "Apple GPU/CPU selector controls and MLX description must stay hidden on Windows/Linux.",
);
assert.match(
  html,
  /class="[^"]*inference-device-card[^"]*"/,
  "The macOS-only device card must remain a distinct hideable surface.",
);
assert.match(
  frontend,
  /function syncPlatformSecurityCopy\(\)[\s\S]{0,700}macOnlyNote\?\.classList\.toggle\("hidden",\s*isWindowsOrLinuxRuntime\(\)\)/,
  "Mac-only certificate guidance must be hidden on Windows/Linux.",
);

// Trust-store wording and commands must branch by the actual OS rather than
// letting Linux fall through to the macOS Keychain message.
const trustTooltipStart = frontend.indexOf("function platformLocalTrustStoreTooltip()");
const trustTooltipEnd = frontend.indexOf("\nfunction syncPlatformSecurityCopy", trustTooltipStart);
assert.ok(trustTooltipStart >= 0 && trustTooltipEnd > trustTooltipStart);
const trustTooltip = frontend.slice(trustTooltipStart, trustTooltipEnd);
assert.match(trustTooltip, /if\s*\(isWindowsRuntime\(\)\)/);
assert.match(trustTooltip, /if\s*\(isLinuxRuntime\(\)\)/);
assert.match(trustTooltip, /return "Add the selected root CA to this Mac's login Keychain\."/);

const trustHandlerStart = frontend.indexOf("trustTlsButton.addEventListener");
const trustHandlerEnd = frontend.indexOf("removeTlsTrustButton.addEventListener", trustHandlerStart);
assert.ok(trustHandlerStart >= 0 && trustHandlerEnd > trustHandlerStart);
const trustHandler = frontend.slice(trustHandlerStart, trustHandlerEnd);
assert.match(trustHandler, /isLinuxRuntime\(\)/);
assert.match(trustHandler, /isWindowsRuntime\(\)/);

// The native Apple GPU display name must only be queried on macOS.
const appleGpuPromiseStart = frontend.indexOf("const appleGpuDisplayLabelPromise");
const appleGpuPromiseEnd = frontend.indexOf("let appleGpuDisplayLabel", appleGpuPromiseStart);
assert.ok(appleGpuPromiseStart >= 0 && appleGpuPromiseEnd > appleGpuPromiseStart);
const appleGpuPromise = frontend.slice(appleGpuPromiseStart, appleGpuPromiseEnd);
assert.match(appleGpuPromise, /Macintosh|Mac OS X|MacIntel/);
assert.match(appleGpuPromise, /Promise\.resolve\(\)/);

// The special developer simulation message must not describe Windows/Linux
// as Apple Silicon machines.
assert.match(
  frontend,
  /Hardware selector simulation is not available here; Windows and Linux use detected hardware candidates\./,
);
assert.doesNotMatch(
  frontend,
  /Hardware selector simulation is available on Apple Silicon Macs only\./,
);

// Inventory all localized UI keys referenced by the frontend and HTML. Any
// new Apple/MLX wording must be explicitly reviewed as macOS-only; shared keys
// must be rewritten to neutral language instead of silently leaking.
function collectLocaleStrings(value, output = new Map()) {
  if (value === null || typeof value !== "object") return output;
  for (const [key, child] of Object.entries(value)) {
    if (typeof child === "string") {
      output.set(key, child);
    } else {
      collectLocaleStrings(child, output);
    }
  }
  return output;
}

const englishLocale = JSON.parse(
  fs.readFileSync(path.join(localeRoot, "en.json"), "utf8"),
);
const englishStrings = collectLocaleStrings(englishLocale);
const allUiSource = `${frontend}\n${html}`;
const referencedLocaleKeys = new Set(
  Array.from(
    allUiSource.matchAll(/["']((?:msg|remoteAccess)\.[A-Za-z0-9_.]+)["']/g),
    (match) => match[1],
  ),
);
const intentionallyMacOnlyCopyKeys = new Set([
  "msg.choose_a_model_apple_mlx.248ca57c",
  "msg.remove_count_exact_ca_trust_entries_that_rdt.f808b428",
  "msg.remove_count_exact_ca_trust_entry_that_rdt_c.0040e5de",
  "msg.hardware_cpu_warning.1d20",
  "msg.benchmark_results_recommended_setting.1d20",
  "msg.benchmark_guidance_complete.1d20",
  "msg.benchmark_saved_currently_running.1d20",
  "msg.benchmark_saved_results_missing.1d20",
  "msg.benchmark_saved_results_status.1d20",
  "msg.benchmark_not_required_notice.1d21",
  "msg.benchmark_unsupported_notice.1d21",
  "msg.benchmark_intro_detail.1d22",
  "msg.benchmark_apple_gpu.1d22",
  "msg.benchmark_mlx_metal_gpu.1d22",
  "msg.benchmark_apple_cpu.1d22",
  "msg.benchmark_mlx_cpu.1d22",
  "msg.benchmark_gpu_first.1d22",
  "msg.benchmark_cpu_first.1d22",
  "msg.benchmark_initial_candidate.1d22",
  "msg.benchmark_fallback_recovery_failed.1d20",
  "msg.apple_mlx.1d22",
  "msg.metal_gpu_cpu_fallback.1d22",
  "msg.require_mlx_metal_gpu.1d22",
  "msg.use_cpu_inference.1d22",
  "msg.rdt_connect_creates_a_local_certificate_auth.24273ba1",
]);
const platformSpecificTerms =
  /\b(?:macOS|Mac|MacBook|Apple(?: Silicon| GPU| CPU)?|MLX|Metal|faster-whisper)\b/i;

for (const key of referencedLocaleKeys) {
  const value = englishStrings.get(key);
  if (typeof value !== "string" || !platformSpecificTerms.test(value)) continue;
  assert.ok(
    intentionallyMacOnlyCopyKeys.has(key),
    `Unclassified Apple/macOS/MLX wording is referenced by shared UI: ${key} = ${value}`,
  );
}

console.log("PASS: shared Remote Access VPN, Tailscale and phone-CA copy is platform-neutral in every locale.");
console.log("PASS: Windows/Linux model catalog fails closed instead of exposing MLX fallback choices.");
console.log("PASS: Apple-only selector and certificate guidance stays hidden on Windows/Linux.");
console.log("PASS: HTTPS trust instructions branch correctly for Windows, Linux and macOS.");
console.log("PASS: Apple GPU display-name lookup is macOS-only.");
console.log("PASS: all localized Apple/MLX wording referenced by UI is explicitly classified as macOS-only.");


// Permanently verify that the Windows/Linux language and behavior contract is
// invoked by both the local frontend build and the central cross-platform CI.
const centralValidatorPath = path.resolve(
  root, "..", ".github", "scripts", "validate-platform-contracts.sh",
);
const centralWorkflowPath = path.resolve(
  root, "..", ".github", "workflows", "platform-contracts.yml",
);
const normalizeTextNewlines = (text) => text.replace(/\r\n?/g, "\n");
const centralValidator = normalizeTextNewlines(
  fs.readFileSync(centralValidatorPath, "utf8"),
);
const centralWorkflow = fs.readFileSync(centralWorkflowPath, "utf8");

const expectedCentralRun = [
  'run_suite "Windows/Linux platform language and behavior contract" ' + String.fromCharCode(92),
  "  node rdt_connect/scripts/test-platform-hardware-ux-contract.cjs",
].join("\n");

assert.ok(
  centralValidator.includes(expectedCentralRun),
  "The central platform validator must execute this platform UX contract.",
);

const nodeSetupPosition = centralWorkflow.indexOf("uses: actions/setup-node@");
const centralValidationPosition = centralWorkflow.indexOf(
  "run: .github/scripts/validate-platform-contracts.sh",
);
assert.ok(
  nodeSetupPosition >= 0 && centralValidationPosition > nodeSetupPosition,
  "Central CI must install Node before invoking the platform validator.",
);
assert.ok(
  centralWorkflow.includes('node-version: "26.9.0"'),
  "Central CI must use the pinned Node version.",
);
assert.match(
  centralWorkflow,
  /push:[\s\S]*?paths:[\s\S]*?"rdt_connect\/\*\*"/,
  "Desktop source changes must trigger central platform CI on push.",
);
assert.match(
  centralWorkflow,
  /pull_request:[\s\S]*?paths:[\s\S]*?"rdt_connect\/\*\*"/,
  "Desktop source changes must trigger central platform CI on pull requests.",
);

const nativeBuildWorkflows = [
  ".github/workflows/linux-port-check.yml",
  ".github/workflows/windows-port-check.yml",
  ".github/workflows/windows-arm64-installer.yml",
  ".github/workflows/windows-x64-installer.yml",
];
for (const relativePath of nativeBuildWorkflows) {
  const workflowSource = fs.readFileSync(
    path.resolve(root, "..", relativePath),
    "utf8",
  );
  assert.match(
    workflowSource,
    /npm\s+run\s+build/,
    `${relativePath} must invoke the build-integrated platform UX contract.`,
  );
}

console.log("PASS: this contract is invoked by the central cross-platform validator.");
console.log("PASS: central CI installs pinned Node before running the validator.");
console.log("PASS: desktop source changes trigger central CI on push and pull request.");
console.log("PASS: Windows/Linux port-check and installer workflows inherit the same contract.");


// Mandatory Windows/Linux first start must pause after publishing a useful
// complete or partial recommendation and resume only through user confirmation.
assert.match(html, /id="first-start-confirmation"/);
assert.match(html, /id="first-start-confirm-button"/);
assert.match(html, /id="first-start-start-now-button"[^>]*data-l10n-key="msg\.benchmark_first_start_start_now\.1d20"/);
assert.match(
  frontend,
  /payload\.startNowAvailable === true[\s\S]*?firstStartStartNowButton\.disabled = !windowsLinuxFirstStartStartNowAvailable/,
  "Start Now must appear only after native CPU readiness is verified.",
);
assert.match(
  frontend,
  /firstStartStartNowButton\.addEventListener\("click"/,
  "The visible Start Now action must have an active click handler.",
);
assert.match(
  frontend,
  /invoke<boolean>\("start_now_first_start"\)/,
  "Start Now must call the native cancellation-and-start command.",
);
assert.match(
  frontend,
  /phase === "benchmark-awaiting-confirmation"[\s\S]*?firstStartConfirmationPanel\.classList\.remove\("hidden"\)/,
  "Windows/Linux must reveal the recommendation after the native comparison.",
);
assert.match(
  frontend,
  /invoke<boolean>\("confirm_first_start"/,
  "The golden action must explicitly release the native startup wait.",
);
assert.match(
  frontend,
  /firstStartConfirmationButton\.addEventListener\("click"/,
  "The confirmation action must have an active click handler.",
);

const nativeSource = fs.readFileSync(
  path.resolve(root, "..", "rdt_connect", "src-tauri", "src", "main.rs"),
  "utf8",
);
assert.match(
  nativeSource,
  /while\s+control\.confirmation_pending\s*&&\s*!control\.confirmation_accepted\s*&&\s*!state\.shutdown_requested\.load\(Ordering::SeqCst\)/,
  "Native server startup must remain paused until the user confirms.",
);
assert.match(
  nativeSource,
  /first_start_confirmation_summary\(&report_path,\s*model\)/,
  "The native handoff must derive the summary from the persisted report.",
);
assert.match(
  nativeSource,
  /"partial_engine_profile"/,
  "The result summary must preserve useful partial benchmark selections.",
);
console.log("PASS: Windows/Linux first-start displays results and waits for the golden confirmation action.");
console.log("PASS: native startup cannot proceed before explicit user confirmation.");
console.log("PASS: partial identity-bound benchmark profiles can be presented.");


const localizationConnectRoot = path.resolve(__dirname, "..");
const localizationPackage = JSON.parse(
  fs.readFileSync(path.join(localizationConnectRoot, "package.json"), "utf8"),
);
assert.ok(
  localizationPackage.scripts.build.includes("node scripts/test-windows-linux-localization-contract.cjs"),
  "The normal frontend build must retain all-locale localization enforcement.",
);
const centralLocalizationValidator = fs.readFileSync(
  path.resolve(localizationConnectRoot, "..", ".github", "scripts", "validate-platform-contracts.sh"),
  "utf8",
);
assert.ok(
  centralLocalizationValidator.includes("node rdt_connect/scripts/test-windows-linux-localization-contract.cjs"),
  "Central platform CI must retain all-locale localization enforcement.",
);
console.log("PASS: permanent all-locale localization gate is wired into frontend build and central CI.");

console.log(`PASS: checked ${localeFiles.length} locale catalogs, including future additions.`);
console.log("PASS: shared model-cache confirmation is not MLX/Apple-specific.");
console.log("PASS: Windows/Linux bypasses the macOS first-run MLX flow.");
console.log("PASS: the Mac-specific benchmark introduction is hidden on Windows/Linux.");
console.log("PASS: Windows/Linux Customize returns to native hardware discovery.");
console.log("PASS: Windows/Linux GPU and CPU labels are platform-neutral.");
console.log("PASS: native retry-limit feedback survives through successful startup.");
console.log("PASS: macOS MLX controls remain present for macOS.");
console.log("PASS: this contract is mandatory in the ordinary frontend build.");
console.log("PASS: benchmark accessibility wording is platform-neutral.");
