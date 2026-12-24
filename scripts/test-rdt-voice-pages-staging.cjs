"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const crypto = require("node:crypto");
const { stagePagesSite } = require("./stage-rdt-voice-pages.cjs");

// The source-to-site sync and site validator must use the same local-artifact
// exclusions as the explicit production artifact stager. The fixture below
// separately proves these trees are absent from the actual published artifact.
const syncScript = fs.readFileSync(
  path.join(__dirname, "sync-rdt-voice-site.sh"), "utf8"
);
const validatorScript = fs.readFileSync(
  path.join(__dirname, "validate-rdt-voice-pages.py"), "utf8"
);
for (const directory of [".wrangler", "build"]) {
  assert.match(
    syncScript,
    new RegExp(`\"${directory.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\"`),
    `sync inventory excludes ${directory}`
  );
  assert.ok(
    syncScript.includes(`--exclude='${directory}/'`),
    `rsync excludes ${directory}`
  );
  assert.match(
    validatorScript,
    new RegExp(`\"${directory.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\"`),
    `site validator rejects ${directory} as an excluded entry`
  );
}

const ROOT_FILES = [
  "_headers",
  "index.html",
  "models.manifest.json",
  "pcm-worklet.js",
  "rdt-coi-register.js",
  "rdt-coi-sw.js",
  "rdt-easywhisper-benchmark-core.js",
  "rdt-easywhisper-compat-sequential-r71.min.js",
  "rdt-easywhisper-decoder-probe-worker.js",
  "runtime-assets.manifest.json",
  "transformers-compat-r60.min.js",
  "worker.js",
];

const temp = fs.mkdtempSync(path.join(os.tmpdir(), "rdt-pages-stage-test-"));

function put(root, relative, content) {
  const target = path.join(root, relative);
  fs.mkdirSync(path.dirname(target), { recursive: true });
  fs.writeFileSync(target, content);
  return target;
}

function digest(value) {
  return crypto.createHash("sha256").update(value).digest("hex");
}

try {
  const source = path.join(temp, "site");
  const destination = path.join(temp, "artifact");
  fs.mkdirSync(source);

  for (const name of ROOT_FILES) {
    put(source, name, name === "models.manifest.json"
      ? JSON.stringify({
          model: "onnx-community/whisper-tiny",
          revision: "ff4177021cc41f7db950912b73ea4fdf7d01d8e7",
        })
      : `fixture:${name}\n`);
  }

  const runtimeAssets = [
    "assets/rdt-offline-runtime/modern/transformers.min.js",
    "assets/rdt-offline-runtime/modern/ort-wasm-simd-threaded.jsep.mjs",
    "assets/rdt-offline-runtime/modern/ort-wasm-simd-threaded.jsep.wasm",
    "assets/rdt-offline-runtime/legacy/ort.wasm.min.js",
    "assets/rdt-offline-runtime/legacy/ort-wasm.wasm",
  ];

  const manifestAssets = [];
  for (const rel of runtimeAssets) {
    const bytes = Buffer.from(`fixture-data:${rel}`);
    put(source, rel, bytes);
    manifestAssets.push({
      path: rel,
      required: true,
      bytes: bytes.length,
      sha256: digest(bytes),
    });
  }

  put(source, "assets/logo.png", Buffer.from("fixture-logo"));
  put(source, "assets/opencc-js-1.4.2-full.js", "fixture-opencc");
  put(
    source,
    "assets/rdt-offline-runtime/licenses/TRANSFORMERS-3.7.1-LICENSE.txt",
    "Transformers license fixture"
  );
  put(
    source,
    "assets/rdt-offline-runtime/licenses/ONNXRUNTIME-MIT.txt",
    "ONNX Runtime license fixture"
  );
  put(source, "assets/rdt-offline-runtime/README.txt", "runtime notes");

  put(
    source,
    "runtime-assets.manifest.json",
    JSON.stringify({ assets: manifestAssets }, null, 2)
  );

  for (let i = 0; i < 52; i++) {
    put(source, `locales/locale-${String(i).padStart(2, "0")}.json`, "{}");
  }

  put(source, ".assetsignore", "must not be published");
  put(source, ".wrangler/local-state.json", "must not be published");
  put(source, "build/prepatch/index.html", "historical snapshot");
  put(source, "build/prepatch/locales/en.json", "{}");

  stagePagesSite(source, destination);

  for (const name of ROOT_FILES) {
    const targetFile = path.join(destination, name);
    assert.ok(
      fs.existsSync(targetFile) && fs.statSync(targetFile).isFile(),
      `missing ${name}`
    );
  }

  assert.equal(fs.readdirSync(path.join(destination, "locales")).length, 52);
  assert.ok(fs.existsSync(path.join(
    destination,
    "assets/rdt-offline-runtime/licenses/TRANSFORMERS-3.7.1-LICENSE.txt"
  )));
  assert.ok(fs.existsSync(path.join(
    destination,
    "assets/rdt-offline-runtime/licenses/ONNXRUNTIME-MIT.txt"
  )));
  assert.ok(!fs.existsSync(path.join(destination, "build")));
  assert.ok(!fs.existsSync(path.join(destination, ".wrangler")));
  assert.ok(!fs.existsSync(path.join(destination, ".assetsignore")));

  for (const rel of runtimeAssets) {
    assert.equal(
      fs.readFileSync(path.join(destination, rel)).toString(),
      fs.readFileSync(path.join(source, rel)).toString()
    );
  }

  const unknown = put(source, "unexpected-release-file.txt", "not allowlisted");
  const refusedDestination = path.join(temp, "refused-artifact");
  assert.throws(
    () => stagePagesSite(source, refusedDestination),
    /Unrecognized site-root entry/
  );
  assert.ok(!fs.existsSync(refusedDestination));
  fs.unlinkSync(unknown);

  assert.throws(
    () => stagePagesSite(source, destination),
    /already exists/
  );

  console.log("PASS: public file allowlist and nested assets copied.");
  console.log("PASS: historical build and Wrangler state excluded.");
  console.log("PASS: all locale files and runtime license notices retained.");
  console.log("PASS: runtime manifest sizes and SHA-256 verified.");
  console.log("PASS: unexpected root files and existing destinations rejected.");
  console.log("PAGES_STAGING_FIXTURE_TEST=PASS");
} finally {
  fs.rmSync(temp, { recursive: true, force: true });
}
