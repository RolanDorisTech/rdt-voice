#!/usr/bin/env python3
"""Verify exact Voice V70 resources and build-bound Hush backend in a macOS app."""

import hashlib
import json
import pathlib
import subprocess
import sys


ROOT = pathlib.Path(__file__).resolve().parents[1]
VOICE_BUILD = "dev13-alpha-r99-v70-settings-modal-scroll-hush-flicker-20261225-015246-babb97ec0b"
VOICE_INDEX_SHA256 = "29bc30e67bfe2f4e3a82e599dfd1ec5e11dee5be2709a86423cae17b48202eae"
VOICE_WORKER_SHA256 = "cc9e04bb86b0c3043f30b5adbae05ad28241862ce5e6ba0f298a1218f770f787"
VOICE_MODELS_SHA256 = "85d95a3de65e1824b3ca1882d75be8a6afd5a73b6182cc09fba45a7a1731c8d7"


def stop(message):
    raise SystemExit("CUSTOM DMG PAYLOAD VERIFICATION FAILED: " + message)


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main():
    if len(sys.argv) != 3:
        stop("usage: verify-custom-dmg-payload.py APP_BUNDLE CONNECT_BUILD_ID")

    app = pathlib.Path(sys.argv[1]).resolve(strict=True)
    build_id = sys.argv[2]

    if app.is_symlink() or not app.is_dir() or app.name != "RDT Connect.app":
        stop(f"invalid app bundle path: {app}")

    resources = app / "Contents" / "Resources"
    web = resources / "rdt_voice_web"
    index = web / "index.html"
    manifest_path = resources / "rdt_voice_web_manifest.json"
    backend_dir = resources / "rdt_voice_backend"
    backend = backend_dir / "rdt_voice_backend"
    provenance_path = backend_dir / "rdt_connect_backend_provenance.json"

    for path in (index, web / "worker.js", web / "models.manifest.json",
                 manifest_path, backend, provenance_path):
        if not path.is_file():
            stop(f"required packaged resource is missing: {path}")

    if not (backend.stat().st_mode & 0o111):
        stop("packaged backend executable has no executable bit")

    html = index.read_text(encoding="utf-8")
    if html.count(VOICE_BUILD) != 4:
        stop("packaged index.html does not contain exact frozen V70 identity four times")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("source_build_label") != VOICE_BUILD:
        stop("packaged manifest has an unexpected Voice source_build_label")
    if manifest.get("product_version") != "0.2.0-dev.13":
        stop("packaged manifest does not identify Dev.13")

    alpha = manifest.get("alpha_source_files")
    support = manifest.get("connect_support_files")
    if not isinstance(alpha, dict) or len(alpha) != 65:
        stop("packaged Alpha source inventory does not contain exactly 65 entries")
    if not isinstance(support, dict) or len(support) != 7:
        stop("packaged Connect support inventory does not contain exactly seven entries")
    if manifest.get("alpha_locale_file_count") != 52:
        stop("packaged manifest does not identify exactly 52 locale JSON files")

    expected_pins = {
        "index.html": VOICE_INDEX_SHA256,
        "worker.js": VOICE_WORKER_SHA256,
        "models.manifest.json": VOICE_MODELS_SHA256,
    }
    for relative, expected_sha in expected_pins.items():
        if alpha.get(relative) != expected_sha:
            stop(f"packaged manifest has an incorrect frozen V70 source pin: {relative}")

    if not isinstance(manifest.get("offline_runtime"), dict):
        stop("packaged offline runtime metadata is missing")

    provenance = json.loads(provenance_path.read_text(encoding="utf-8"))
    if provenance.get("build_id") != build_id:
        stop("backend provenance does not carry the exact Connect build marker")

    actual_backend_sha = sha256(backend)
    if provenance.get("backend_executable_sha256") != actual_backend_sha:
        stop("backend executable SHA-256 does not match its provenance manifest")

    runtime_test = ROOT / "scripts" / "test-hush-frozen-backend-runtime.py"
    if not runtime_test.is_file():
        stop(f"frozen backend runtime test is missing: {runtime_test}")

    print("========== PACKAGED HUSH BACKEND RUNTIME TEST ==========", flush=True)
    # Do not capture output: preserve full live runtime-test diagnostics.
    result = subprocess.run(
        [sys.executable, str(runtime_test), str(backend)],
        cwd=ROOT,
        check=False,
    )
    if result.returncode != 0:
        stop(f"packaged frozen backend health test exited {result.returncode}")

    print("PASS: app contains the exact frozen Voice V70 HTML identity.")
    print("PASS: packaged manifest pins all three frozen V70 source fingerprints.")
    print("PASS: 65 Alpha source entries, 52 locales and seven Connect support pins.")
    print("PASS: packaged backend executable matches build-bound provenance.")
    print("PASS: packaged backend advertises the tested private-mode health capability.")
    print("NOTE: this health test is not a full transcription/no-retention data-path simulation.")
    print("Backend SHA-256:", actual_backend_sha)


if __name__ == "__main__":
    main()
