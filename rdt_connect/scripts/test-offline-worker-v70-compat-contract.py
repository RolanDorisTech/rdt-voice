#!/usr/bin/env python3
"""Regression tests for Connect worker conversion and frozen V70 compatibility."""

from pathlib import Path
import hashlib
import importlib.util
import sys

APP = Path(__file__).resolve().parents[1]
ALPHA = Path.home() / "dev/rdt-voice/alpha_testing"
PATCHER = APP / "scripts/prepare-offline-runtime.py"

EXPECTED_V70_WORKER = (
    "cc9e04bb86b0c3043f30b5adbae05ad28241862ce5e6ba0f298a1218f770f787"
)

def require(value, message):
    if not value:
        raise AssertionError(message)

def load_module():
    spec = importlib.util.spec_from_file_location(
        "rdt_connect_worker_v70_compat",
        PATCHER,
    )
    require(spec is not None and spec.loader is not None,
            "Could not load Connect offline runtime preparer")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    require(callable(getattr(module, "patch_worker_source", None)),
            "Connect worker patch function is missing")
    return module

def main():
    worker_path = ALPHA / "worker.js"
    original_bytes = worker_path.read_bytes()
    original_sha = hashlib.sha256(original_bytes).hexdigest()
    require(original_sha == EXPECTED_V70_WORKER,
            f"Frozen V70 worker SHA mismatch: {original_sha}")
    original = original_bytes.decode("utf-8")

    module = load_module()
    patch_worker = module.patch_worker_source

    # 1. Frozen V70: accept its already-local modern runtime declarations,
    # while relocating its compatibility worker to the pinned Connect asset.
    transformed = patch_worker(original)
    require(transformed != original,
            "Expected Connect to relocate the V70 compatibility-worker path")
    require(
        'const RDT_OFFLINE_RUNTIME_ROOT = new URL("./assets/rdt-offline-runtime/", import.meta.url);'
        in transformed,
        "V70 local runtime root changed",
    )
    require(
        'const TF_DIST = new URL("modern/", RDT_OFFLINE_RUNTIME_ROOT).href;'
        in transformed,
        "V70 Transformers.js local path was not preserved",
    )
    require(
        'const ORT_WASM_DIST = new URL("modern/", RDT_OFFLINE_RUNTIME_ROOT).href;'
        in transformed,
        "V70 ONNX Runtime local path was not preserved",
    )
    require(
        'new URL("./assets/rdt-offline-runtime/modern/rdt-easywhisper-compat-sequential-r71.min.js", import.meta.url).href'
        in transformed,
        "V70 compatibility worker was not relocated into Connect's runtime",
    )
    require(
        'new URL("legacy/ort.wasm.min.js", RDT_OFFLINE_RUNTIME_ROOT).href'
        in transformed,
        "V70 legacy ONNX WASM module path was not preserved",
    )
    require(
        'new URL("legacy/ort-wasm.wasm", RDT_OFFLINE_RUNTIME_ROOT).href'
        in transformed,
        "V70 legacy ONNX WASM binary path was not preserved",
    )
    require(
        transformed.count("let pipeline, env;") == 1,
        "V70 predeclared Transformers bindings were changed",
    )
    require(
        transformed.count(
            '({ pipeline, env } = await import(TF_DIST + "transformers.min.js"));'
        ) == 1,
        "V70 guarded assignment-form Transformers import was changed",
    )
    require(
        "https://cdn.jsdelivr.net/npm/@huggingface/transformers@" not in transformed,
        "V70 worker retains a Transformers CDN dependency",
    )
    require(
        "https://cdn.jsdelivr.net/npm/onnxruntime-web@" not in transformed,
        "V70 worker retains an ONNX Runtime CDN dependency",
    )

    # 2. Idempotency: a second pass must leave the already-transformed copy
    # byte-for-byte unchanged.
    transformed_again = patch_worker(transformed)
    require(transformed_again == transformed,
            "Worker transformation is not idempotent")

    # 3. Legacy conversion: use the exact five pinned old/new anchors from
    # the Connect script and the prior supported static import format.
    old_fragments = [old for old, _new in module.WORKER_REPLACEMENTS]
    legacy = "\n".join(old_fragments + [module.WORKER_STATIC_IMPORT])
    legacy_result = patch_worker(legacy)

    for _old, new in module.WORKER_REPLACEMENTS:
        require(new in legacy_result,
                f"Legacy worker did not receive expected replacement: {new[:90]}")
    require(
        module.WORKER_STATIC_IMPORT_LOCAL in legacy_result,
        "Legacy static Transformers import was not converted to local import",
    )

    # 4. Unrelated or unknown worker source must still fail closed.
    rejected = False
    try:
        patch_worker(
            'const TF_DIST = "./unknown/";\n'
            'const ORT_WASM_DIST = "./unknown/";\n'
            'const { pipeline, env } = await import("./unknown/transformers.min.js");\n'
        )
    except SystemExit:
        rejected = True
    require(rejected, "Unknown worker source was not rejected")

    # 5. Canonical source must remain unchanged.
    final_sha = hashlib.sha256(worker_path.read_bytes()).hexdigest()
    require(final_sha == EXPECTED_V70_WORKER,
            "Canonical V70 worker changed during the regression")

    print("PASS: exact frozen V70 worker identity verified.")
    print("PASS: V70 local Transformers.js and ONNX declarations are accepted.")
    print("PASS: V70 compatibility worker is moved to the bundled runtime.")
    print("PASS: legacy CDN worker conversion remains supported.")
    print("PASS: repeated worker transformation is idempotent.")
    print("PASS: unknown worker inputs still fail closed.")
    print("PASS: canonical RDT Voice V70 worker remains unchanged.")

if __name__ == "__main__":
    main()
