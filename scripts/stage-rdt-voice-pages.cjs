"use strict";

const fs = require("node:fs");
const path = require("node:path");
const crypto = require("node:crypto");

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

const ROOT_DIRS = ["assets", "locales"];
const ROOT_EXCLUSIONS = new Set([
  ".assetsignore",
  ".wrangler",
  "build",
  ".DS_Store",
]);

const EXCLUDED_DIRS = new Set([
  ".git",
  ".wrangler",
  "build",
  "scripts",
  "node_modules",
  "__pycache__",
  ".cache",
  ".pytest_cache",
  ".mypy_cache",
  ".ruff_cache",
  "__MACOSX",
]);

const REQUIRED_RUNTIME_FILES = [
  "assets/rdt-offline-runtime/modern/transformers.min.js",
  "assets/rdt-offline-runtime/modern/ort-wasm-simd-threaded.jsep.mjs",
  "assets/rdt-offline-runtime/modern/ort-wasm-simd-threaded.jsep.wasm",
  "assets/rdt-offline-runtime/legacy/ort.wasm.min.js",
  "assets/rdt-offline-runtime/legacy/ort-wasm.wasm",
];

const REQUIRED_LICENSE_FILES = [
  "assets/rdt-offline-runtime/licenses/TRANSFORMERS-3.7.1-LICENSE.txt",
  "assets/rdt-offline-runtime/licenses/ONNXRUNTIME-MIT.txt",
];

function fail(message) {
  throw new Error(message);
}

function isWithin(parent, child) {
  const relative = path.relative(parent, child);
  return relative === "" ||
    (!relative.startsWith(`..${path.sep}`) &&
     relative !== ".." &&
     !path.isAbsolute(relative));
}

function sha256(file) {
  return crypto.createHash("sha256")
    .update(fs.readFileSync(file))
    .digest("hex");
}

function excludedFile(name) {
  return (
    name === ".DS_Store" ||
    name === ".assetsignore" ||
    name.endsWith(".md") ||
    name.includes(".backup") ||
    name.startsWith(".private-browsing-i18n-backup-") ||
    name.startsWith(".#") ||
    [".tmp", ".temp", ".swp", ".swo", ".bak", ".orig", ".rej", "~"]
      .some((suffix) => name.endsWith(suffix))
  );
}

function countFiles(root) {
  if (!fs.existsSync(root)) return { files: 0, bytes: 0 };

  const stat = fs.lstatSync(root);
  if (stat.isSymbolicLink()) fail(`Symlink is not allowed: ${root}`);
  if (stat.isFile()) return { files: 1, bytes: stat.size };
  if (!stat.isDirectory()) fail(`Unsupported excluded entry: ${root}`);

  let files = 0;
  let bytes = 0;

  for (const name of fs.readdirSync(root)) {
    const item = countFiles(path.join(root, name));
    files += item.files;
    bytes += item.bytes;
  }
  return { files, bytes };
}

function checkRootAllowlist(source) {
  const allowed = new Set([
    ...ROOT_FILES,
    ...ROOT_DIRS,
    ...ROOT_EXCLUSIONS,
  ]);

  for (const name of fs.readdirSync(source)) {
    const full = path.join(source, name);
    const stat = fs.lstatSync(full);

    if (stat.isSymbolicLink()) fail(`Root symlink is not allowed: ${name}`);
    if (!allowed.has(name)) {
      fail(`Unrecognized site-root entry; refusing publication: ${name}`);
    }

    if (ROOT_FILES.includes(name) && !stat.isFile()) {
      fail(`Expected a regular root file: ${name}`);
    }
    if (ROOT_DIRS.includes(name) && !stat.isDirectory()) {
      fail(`Expected a directory: ${name}`);
    }
    if (ROOT_EXCLUSIONS.has(name)) {
      if (name === ".assetsignore" && !stat.isFile()) {
        fail(".assetsignore must be a regular file");
      }
      if (name !== ".assetsignore" && name !== ".DS_Store" &&
          !stat.isDirectory()) {
        fail(`Expected excluded directory: ${name}`);
      }
    }
  }

  for (const name of ROOT_FILES) {
    if (!fs.existsSync(path.join(source, name))) {
      fail(`Required public root file is missing: ${name}`);
    }
  }
  for (const name of ROOT_DIRS) {
    if (!fs.existsSync(path.join(source, name))) {
      fail(`Required public directory is missing: ${name}`);
    }
  }
}

function copyPublicTree(source, destination, relative, stats, kind) {
  fs.mkdirSync(destination, { recursive: true });

  const names = fs.readdirSync(source).sort((a, b) => a.localeCompare(b));

  for (const name of names) {
    const from = path.join(source, name);
    const to = path.join(destination, name);
    const rel = path.posix.join(relative, name);
    const stat = fs.lstatSync(from);

    if (stat.isSymbolicLink()) {
      fail(`Symlink is not permitted in public assets: ${rel}`);
    }

    if (stat.isDirectory() && EXCLUDED_DIRS.has(name)) {
      stats.excluded++;
      continue;
    }

    if (stat.isFile() && excludedFile(name)) {
      stats.excluded++;
      continue;
    }

    if (stat.isDirectory()) {
      copyPublicTree(from, to, rel, stats, kind);
      continue;
    }

    if (!stat.isFile()) {
      fail(`Unsupported filesystem entry: ${rel}`);
    }

    if (kind === "locales" && path.extname(name) !== ".json") {
      fail(`Non-JSON file in locale publication tree: ${rel}`);
    }

    fs.copyFileSync(from, to, fs.constants.COPYFILE_EXCL);
    stats.files++;
    stats.bytes += stat.size;
  }
}

function safeManifestPath(source, relative) {
  if (typeof relative !== "string" || relative.length === 0) {
    fail("Runtime manifest contains an invalid path");
  }

  const normalized = relative.replace(/\\/g, "/");
  if (
    normalized.startsWith("/") ||
    normalized.split("/").includes("..") ||
    normalized.split("/").includes(".")
  ) {
    fail(`Unsafe runtime manifest path: ${relative}`);
  }

  const full = path.resolve(source, ...normalized.split("/"));
  if (!isWithin(source, full) || full === source) {
    fail(`Runtime manifest path escapes the site: ${relative}`);
  }
  return { normalized, full };
}

function validateRuntimeManifest(source, destination) {
  const manifestPath = path.join(source, "runtime-assets.manifest.json");
  const manifest = JSON.parse(fs.readFileSync(manifestPath, "utf8"));

  if (!Array.isArray(manifest.assets) || manifest.assets.length === 0) {
    fail("Runtime asset manifest has no asset inventory");
  }

  for (const item of manifest.assets) {
    const { normalized, full } = safeManifestPath(source, item.path);
    const required = item.required !== false;

    if (!fs.existsSync(full)) {
      if (required) fail(`Required manifest asset is missing: ${normalized}`);
      continue;
    }

    const stat = fs.lstatSync(full);
    if (!stat.isFile() || stat.isSymbolicLink()) {
      fail(`Manifest asset is not a regular file: ${normalized}`);
    }

    if (Number.isFinite(item.bytes) && stat.size !== item.bytes) {
      fail(`Runtime asset size mismatch: ${normalized}`);
    }

    if (typeof item.sha256 === "string" &&
        sha256(full) !== item.sha256.toLowerCase()) {
      fail(`Runtime asset SHA-256 mismatch: ${normalized}`);
    }

    const staged = path.join(destination, ...normalized.split("/"));
    if (!fs.existsSync(staged)) {
      fail(`Runtime manifest asset was not staged: ${normalized}`);
    }
    if (sha256(staged) !== sha256(full)) {
      fail(`Staged runtime asset differs from source: ${normalized}`);
    }
  }
}

function validateSourceAndStage(source, destination) {
  for (const name of ROOT_FILES) {
    const file = path.join(source, name);
    const stat = fs.lstatSync(file);
    if (!stat.isFile() || stat.isSymbolicLink()) {
      fail(`Public root file is not a regular file: ${name}`);
    }
  }

  const modelManifest = fs.readFileSync(
    path.join(source, "models.manifest.json"), "utf8"
  );
  for (const value of [
    "onnx-community/whisper-tiny",
    "ff4177021cc41f7db950912b73ea4fdf7d01d8e7",
  ]) {
    if (!modelManifest.includes(value)) {
      fail(`Model manifest is missing its pinned identity: ${value}`);
    }
  }

  for (const rel of REQUIRED_RUNTIME_FILES) {
    if (!fs.existsSync(path.join(destination, rel))) {
      fail(`Required production runtime file was not staged: ${rel}`);
    }
  }

  for (const rel of REQUIRED_LICENSE_FILES) {
    if (!fs.existsSync(path.join(destination, rel))) {
      fail(`Required third-party license notice was not staged: ${rel}`);
    }
  }

  const r71 = path.join(destination, "rdt-easywhisper-compat-sequential-r71.min.js");
  if (!fs.statSync(r71).size) fail("R71 compatibility file is empty");

  const localeRoot = path.join(destination, "locales");
  let localeFiles = 0;
  function countLocales(dir) {
    for (const name of fs.readdirSync(dir)) {
      const full = path.join(dir, name);
      const stat = fs.lstatSync(full);
      if (stat.isSymbolicLink()) fail(`Locale symlink is not allowed: ${full}`);
      if (stat.isDirectory()) countLocales(full);
      else if (stat.isFile() && name.endsWith(".json")) localeFiles++;
      else fail(`Unexpected locale entry: ${full}`);
    }
  }
  countLocales(localeRoot);

  if (localeFiles !== 52) {
    fail(`Expected 52 locale JSON files; staged ${localeFiles}`);
  }

  validateRuntimeManifest(source, destination);
  return localeFiles;
}

function stagePagesSite(sourceArg, destinationArg) {
  if (!sourceArg || !destinationArg) {
    fail("Usage: node stage-rdt-voice-pages.cjs <site-source> <artifact-destination>");
  }

  const source = fs.realpathSync(sourceArg);
  const destination = path.resolve(destinationArg);

  if (!fs.statSync(source).isDirectory()) fail("Site source is not a directory");
  if (fs.existsSync(destination)) {
    fail(`Artifact destination already exists; refusing to overwrite: ${destination}`);
  }

  const parent = path.dirname(destination);
  if (!fs.existsSync(parent) || !fs.statSync(parent).isDirectory()) {
    fail(`Artifact destination parent does not exist: ${parent}`);
  }

  if (isWithin(source, destination) || isWithin(destination, source)) {
    fail("Artifact destination and source must be separate directory trees");
  }

  checkRootAllowlist(source);

  const temporary = `${destination}.tmp-${process.pid}`;
  if (fs.existsSync(temporary)) fail(`Temporary staging path already exists: ${temporary}`);

  const stats = { files: 0, bytes: 0, excluded: 0 };
  const excludedRoot = ["build", ".wrangler", ".assetsignore"]
    .filter((name) => fs.existsSync(path.join(source, name)))
    .map((name) => {
      const result = countFiles(path.join(source, name));
      return { name, ...result };
    });

  fs.mkdirSync(temporary);

  try {
    for (const name of ROOT_FILES) {
      const from = path.join(source, name);
      const to = path.join(temporary, name);
      fs.copyFileSync(from, to, fs.constants.COPYFILE_EXCL);
      const size = fs.statSync(from).size;
      stats.files++;
      stats.bytes += size;
    }

    for (const name of ROOT_DIRS) {
      copyPublicTree(
        path.join(source, name),
        path.join(temporary, name),
        name,
        stats,
        name
      );
    }

    const locales = validateSourceAndStage(source, temporary);

    fs.renameSync(temporary, destination);

    console.log("PASS: explicit Pages root-file allowlist.");
    console.log("PASS: assets and pinned runtime inventory verified.");
    console.log("PASS: third-party license files retained.");
    console.log(`PASS: ${locales} locale JSON files staged.`);
    console.log(`STAGED_FILES=${stats.files}`);
    console.log(`STAGED_BYTES=${stats.bytes}`);
    console.log(`EXCLUDED_NESTED_ENTRIES=${stats.excluded}`);

    for (const item of excludedRoot) {
      console.log(
        `EXCLUDED ${item.name}: ${item.files} files, ${item.bytes} bytes`
      );
    }

    console.log("PAGES_ARTIFACT_STAGING=PASS");
    return { files: stats.files, bytes: stats.bytes, locales };
  } catch (error) {
    fs.rmSync(temporary, { recursive: true, force: true });
    throw error;
  }
}

if (require.main === module) {
  try {
    stagePagesSite(process.argv[2], process.argv[3]);
  } catch (error) {
    console.error(`PAGES_ARTIFACT_STAGING=FAIL: ${error.message}`);
    process.exitCode = 1;
  }
}

module.exports = { stagePagesSite };
