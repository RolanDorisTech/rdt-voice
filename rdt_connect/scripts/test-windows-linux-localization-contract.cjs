"use strict";

const fs = require("node:fs");
const path = require("node:path");
const assert = require("node:assert/strict");

const repoRoot = path.resolve(__dirname, "../..");
const connectRoot = path.join(repoRoot, "rdt_connect");
const localeRoot = path.join(connectRoot, "src", "locales");
const localeFiles = fs.readdirSync(localeRoot)
  .filter((name) => name.endsWith(".json"))
  .sort();

assert.ok(localeFiles.length >= 26, `Expected at least 26 locale files; got ${localeFiles.length}.`);
assert.ok(localeFiles.includes("en.json"), "English locale catalog is missing.");

const catalogs = new Map();
for (const filename of localeFiles) {
  const catalog = JSON.parse(fs.readFileSync(path.join(localeRoot, filename), "utf8"));
  assert.ok(
    catalog.messages && typeof catalog.messages === "object" && !Array.isArray(catalog.messages),
    `${filename}: expected flat messages map.`,
  );
  catalogs.set(filename, { ...catalog, ...catalog.messages });
}

function placeholders(value) {
  return [...value.matchAll(/\{[A-Za-z0-9_]+\}|DIL\d+/g)]
    .map((match) => match[0])
    .sort();
}

function validateReferencedKeys(english, entries, keys) {
  const failures = { missing: [], empty: [], placeholderMismatch: [] };
  for (const key of keys) {
    const source = english[key];
    if (typeof source !== "string") {
      failures.missing.push(`en.json: ${key}`);
      continue;
    }
    if (!source.trim()) {
      failures.empty.push(`en.json: ${key}`);
      continue;
    }
    const expected = placeholders(source);
    for (const entry of entries) {
      const value = entry.messages[key];
      if (typeof value !== "string") {
        failures.missing.push(`${entry.name}: ${key}`);
        continue;
      }
      if (!value.trim()) {
        failures.empty.push(`${entry.name}: ${key}`);
        continue;
      }
      if (JSON.stringify(placeholders(value)) !== JSON.stringify(expected)) {
        failures.placeholderMismatch.push(`${entry.name}: ${key}`);
      }
    }
  }
  return failures;
}

function validateWindowsLinuxKeys(english, entries, keys) {
  const failures = { missing: [], empty: [], untranslated: [], appleOnlyWording: [] };
  const forbidden = /\b(?:macos|mac|mlx|keychain|apple silicon)\b/i;

  for (const key of keys) {
    const source = english[key];
    if (typeof source !== "string") {
      failures.missing.push(`en.json: ${key}`);
      continue;
    }
    if (!source.trim()) {
      failures.empty.push(`en.json: ${key}`);
      continue;
    }
    for (const entry of entries) {
      const value = entry.messages[key];
      if (typeof value !== "string") {
        failures.missing.push(`${entry.name}: ${key}`);
        continue;
      }
      if (!value.trim()) {
        failures.empty.push(`${entry.name}: ${key}`);
        continue;
      }
      if (entry.name !== "en.json" && value.trim() === source.trim()) {
        failures.untranslated.push(`${entry.name}: ${key}`);
      }
      if (forbidden.test(value)) {
        failures.appleOnlyWording.push(`${entry.name}: ${key}`);
      }
    }
  }
  return failures;
}

// Guard the validator against regressions in its own detection logic.
const syntheticEnglish = { "msg.example": "Use {device} and start" };
const synthetic = (value) => [{ name: "fr.json", messages: { "msg.example": value } }];

assert.ok(
  validateReferencedKeys(syntheticEnglish, [{ name: "fr.json", messages: {} }], ["msg.example"]).missing.length,
  "Missing-key regression is not detected.",
);
assert.ok(
  validateReferencedKeys(syntheticEnglish, synthetic(" "), ["msg.example"]).empty.length,
  "Empty-value regression is not detected.",
);
assert.ok(
  validateReferencedKeys(syntheticEnglish, synthetic("Use {winner} and start"), ["msg.example"]).placeholderMismatch.length,
  "Placeholder mismatch regression is not detected.",
);
assert.ok(
  validateWindowsLinuxKeys(
    { "msg.example": "Use recommended setup" },
    synthetic("Use recommended setup"),
    ["msg.example"],
  ).untranslated.length,
  "English fallback regression is not detected.",
);
assert.ok(
  validateWindowsLinuxKeys(
    { "msg.example": "Use Mac setup" },
    synthetic("Utiliser Mac"),
    ["msg.example"],
  ).appleOnlyWording.length,
  "Apple-only wording regression is not detected.",
);

const sourceFiles = [];
function walk(directory) {
  for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
    const fullPath = path.join(directory, entry.name);
    if (entry.isDirectory()) {
      if (entry.name !== "locales") walk(fullPath);
    } else if (/\.(?:ts|tsx|js|jsx|html)$/.test(entry.name)) {
      sourceFiles.push(fullPath);
    }
  }
}
walk(path.join(connectRoot, "src"));
sourceFiles.push(path.join(connectRoot, "index.html"));

const referencedKeys = new Map();
const referencePatterns = [
  /\bbenchmarkMessage\s*\(\s*["'](msg\.[^"']+)["']/g,
  /\bdata-l10n-key\s*=\s*["'](msg\.[^"']+)["']/g,
  /\b(?:t|translate|localize)\s*\(\s*["'](msg\.[^"']+)["']/g,
];

for (const file of sourceFiles) {
  const content = fs.readFileSync(file, "utf8");
  for (const pattern of referencePatterns) {
    pattern.lastIndex = 0;
    for (const match of content.matchAll(pattern)) {
      const key = match[1];
      const line = content.slice(0, match.index).split(/\\r?\\n/).length;
      const location = `${path.relative(repoRoot, file)}:${line}`;
      if (!referencedKeys.has(key)) referencedKeys.set(key, []);
      if (!referencedKeys.get(key).includes(location)) {
        referencedKeys.get(key).push(location);
      }
    }
  }
}
assert.ok(referencedKeys.size > 0, "No static localization references were discovered.");

const entries = localeFiles.map((name) => ({
  name,
  messages: catalogs.get(name),
}));
const english = catalogs.get("en.json");

const windowsLinuxManifest = [
  "msg.benchmark_first_start_button.1d20",
  "msg.benchmark_first_start_start_now.1d20",
  "msg.benchmark_first_start_complete.1d20",
  "msg.benchmark_first_start_provisional.1d20",
  "msg.benchmark_first_start_median.1d20",
  "msg.benchmark_first_start_counts.1d20",
  "msg.benchmark_first_start_starting.1d20",
  "msg.benchmark_first_start_error.1d20",
];

const referenceFailures = validateReferencedKeys(english, entries, [...referencedKeys.keys()]);
const wLFailures = validateWindowsLinuxKeys(english, entries, windowsLinuxManifest);

for (const [scope, failures] of [
  ["Static UI localization references", referenceFailures],
  ["Windows/Linux language manifest", wLFailures],
]) {
  for (const [kind, values] of Object.entries(failures)) {
    if (values.length) {
      console.error(`FAIL: ${scope}: ${kind} (${values.length})`);
      for (const value of values) {
        console.error(`  ${value}`);
        if (scope === "Static UI localization references" && kind === "missing") {
          const missingKey = value.startsWith("en.json: ") ? value.slice("en.json: ".length) : "";
          const locations = referencedKeys.get(missingKey) || [];
          for (const location of locations) console.error(`    referenced at ${location}`);
        }
      }
    }
    assert.equal(values.length, 0, `${scope}: ${kind}`);
  }
}

const packageJson = JSON.parse(fs.readFileSync(path.join(connectRoot, "package.json"), "utf8"));
assert.ok(
  packageJson.scripts?.build?.includes("node scripts/test-windows-linux-localization-contract.cjs"),
  "Normal frontend build must run the localization contract.",
);

const centralPath = path.join(repoRoot, ".github", "scripts", "validate-platform-contracts.sh");
const central = fs.readFileSync(centralPath, "utf8");
assert.ok(
  central.includes("node rdt_connect/scripts/test-windows-linux-localization-contract.cjs"),
  "Central platform validator must run the localization contract.",
);

for (const relative of [
  ".github/workflows/linux-port-check.yml",
  ".github/workflows/windows-port-check.yml",
  ".github/workflows/windows-arm64-installer.yml",
  ".github/workflows/windows-x64-installer.yml",
]) {
  const workflow = fs.readFileSync(path.join(repoRoot, relative), "utf8");
  assert.ok(workflow.includes("npm run build"), `${relative} must inherit the localization gate.`);
}

const frontendSources = sourceFiles
  .map((file) => fs.readFileSync(file, "utf8"))
  .join("\n");
const eagerNonEnglishLocaleImports = [...frontendSources.matchAll(
  /^\s*import\s+[^;\n]+\s+from\s+["'][^"']*locales\/([^"']+)["']/gm,
)].map((match) => match[1]).filter((filename) => filename !== "en.json");
assert.deepEqual(
  eagerNonEnglishLocaleImports,
  [],
  `Do not eagerly import non-English locale catalogs: ${eagerNonEnglishLocaleImports.join(", ")}`,
);
assert.match(
  frontendSources,
  /import\.meta\.glob\(\s*\[\s*["']\.\/locales\/\*\.json["']\s*,\s*["']!\.\/locales\/en\.json["']/,
  "Non-English locale catalogs must continue to load lazily.",
);

console.log(`PASS: discovered ${localeFiles.length} locale catalogs dynamically.`);
console.log(`PASS: ${referencedKeys.size} static UI message references exist in every locale.`);
console.log("PASS: all referenced message placeholders match English.");
console.log(`PASS: all ${windowsLinuxManifest.length} W/L-specific messages are translated.`);
console.log("PASS: no Apple-only wording occurs in the W/L language manifest.");
console.log("PASS: missing, empty, English-fallback, placeholder and forbidden-word self-tests.");
console.log("PASS: existing lazy locale loading remains in place.");
console.log("PASS: normal build, central CI, and all four W/L workflows enforce localization.");
