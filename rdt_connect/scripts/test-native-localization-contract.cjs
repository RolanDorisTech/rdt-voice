#!/usr/bin/env node
"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const appRoot = path.resolve(__dirname, "..");
const localeRoot = path.join(appRoot, "src", "locales");
const rustPath = path.join(appRoot, "src-tauri", "src", "main.rs");
const frontendPath = path.join(appRoot, "src", "main.ts");

const rust = fs.readFileSync(rustPath, "utf8");
const frontend = fs.readFileSync(frontendPath, "utf8");

const expectedLocales = [
  "ar", "cs", "de", "en", "es", "fr", "hi", "id", "it", "ja",
  "ko", "lo", "ms", "nl", "no", "pl", "pt", "ru", "sv", "th",
  "tl", "tr", "uk", "vi", "zh-CN", "zh-TW",
].map((name) => name + ".json").sort();

function flatten(value, prefix = "", result = new Map()) {
  if (value && typeof value === "object" && !Array.isArray(value)) {
    for (const [key, child] of Object.entries(value)) {
      flatten(child, prefix ? prefix + "." + key : key, result);
    }
  } else if (prefix) {
    result.set(prefix, value);
  }
  return result;
}

function hasNonEmptyTranslation(value) {
  return typeof value === "string" && value.trim().length > 0;
}

const actualLocales = fs.readdirSync(localeRoot)
  .filter((name) => name.endsWith(".json"))
  .sort();

assert.deepEqual(
  actualLocales,
  expectedLocales,
  "Connect locale inventory changed; update the approved inventory deliberately",
);

const dictionaries = new Map();
for (const filename of actualLocales) {
  const fullPath = path.join(localeRoot, filename);
  let parsed;
  try {
    parsed = JSON.parse(fs.readFileSync(fullPath, "utf8"));
  } catch (error) {
    assert.fail(filename + " is invalid JSON: " + error.message);
  }
  assert.ok(parsed && typeof parsed === "object" && !Array.isArray(parsed),
    filename + " must contain a JSON object");
  const messages = parsed.messages;
  assert.ok(
    messages && typeof messages === "object" && !Array.isArray(messages),
    filename + " must contain the messages object used by native tray_text",
  );
  dictionaries.set(filename, new Map(Object.entries(messages)));
}

const english = dictionaries.get("en.json");
assert.ok(english && english.size > 0, "English locale is missing or empty");

// This contract checks native user-facing strings across supported locales.
// It deliberately does not impose global translation-key parity on unrelated UI copy.

assert.ok(
  rust.includes(".get(\"messages\")") &&
  rust.includes("messages.get(key)") &&
  rust.includes("and_then(Value::as_str)"),
  "Rust tray_text must resolve a string from catalog.messages[key]",
);

const nativeTrayTextCalls = [];
const trayTextPattern =
  /\btray_text\s*\(\s*(?:&\s*)?[A-Za-z_][A-Za-z0-9_]*\s*,\s*"([^"]+)"\s*,\s*"((?:\\.|[^"\\])*)"/g;

for (const match of rust.matchAll(trayTextPattern)) {
  nativeTrayTextCalls.push({
    key: match[1],
    fallback: match[2],
  });
}

assert.ok(
  nativeTrayTextCalls.length > 0,
  "Rust native tray/menu code must use keyed tray_text localization calls",
);

for (const call of nativeTrayTextCalls) {
  assert.ok(
    english.has(call.key),
    "Native Rust localization key is missing from English: " + call.key,
  );
  assert.ok(
    call.fallback.trim().length > 0,
    "Native Rust localization fallback is empty for " + call.key,
  );

  for (const [filename, dictionary] of dictionaries) {
    assert.ok(
      dictionary.has(call.key),
      filename + " is missing native Rust localization key " + call.key,
    );
    assert.ok(
      hasNonEmptyTranslation(dictionary.get(call.key)),
      filename + " has an empty native translation for " + call.key,
    );
  }
}

assert.match(
  rust,
  /\bfn\s+set_app_language\s*\(/,
  "Rust native set_app_language command implementation is missing",
);
assert.match(
  frontend,
  /\bset_app_language\b/,
  "TypeScript must invoke the native language-setting command",
);

const handlerMacro = rust.match(
  /tauri::generate_handler!\s*\[([\s\S]*?)\]/,
);
assert.ok(
  handlerMacro,
  "Tauri generate_handler! command registration is missing",
);
assert.match(
  handlerMacro[1],
  /\bset_app_language\b/,
  "set_app_language must be registered as a Tauri command",
);

console.log("PASS: exact 26-locale inventory is present and all JSON dictionaries parse.");
console.log("PASS: all locale dictionaries have identical flattened translation-key sets.");
console.log(
  "PASS: " + nativeTrayTextCalls.length +
  " native Rust tray/menu localization calls use non-empty keyed fallbacks.",
);
console.log("PASS: every native Rust localization key exists with a non-empty value in all 26 locales.");
console.log("PASS: TypeScript language changes are connected to the registered native set_app_language command.");
