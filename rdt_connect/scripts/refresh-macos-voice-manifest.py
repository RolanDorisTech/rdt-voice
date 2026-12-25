#!/usr/bin/env python3
"""Refresh a candidate Connect manifest from the exact frozen Voice V70 source."""

import hashlib
import json
import os
import pathlib
import re
import sys


OLD_BUILD = "dev13-alpha-r99-v63-settings-privacy-i18n-20261207-041340-0b9940a492"
EXPECTED_BUILD = "dev13-alpha-r99-v70-settings-modal-scroll-hush-flicker-20261225-015246-babb97ec0b"
EXPECTED_INDEX_SHA256 = "29bc30e67bfe2f4e3a82e599dfd1ec5e11dee5be2709a86423cae17b48202eae"
EXPECTED_WORKER_SHA256 = "cc9e04bb86b0c3043f30b5adbae05ad28241862ce5e6ba0f298a1218f770f787"
EXPECTED_MODELS_SHA256 = "85d95a3de65e1824b3ca1882d75be8a6afd5a73b6182cc09fba45a7a1731c8d7"


def stop(message):
    raise SystemExit("V70 candidate manifest refresh FAILED: " + message)


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def safe_source_file(root, relative):
    if not isinstance(relative, str) or not relative or "\\" in relative:
        stop(f"unsafe manifest path: {relative!r}")
    rel = pathlib.PurePosixPath(relative)
    if rel.is_absolute() or any(part in ("", ".", "..") for part in rel.parts):
        stop(f"unsafe manifest path: {relative!r}")
    path = root.joinpath(*rel.parts)
    if path.is_symlink() or not path.is_file():
        stop(f"source file is missing or unsafe: {relative}")
    return path



def verify_existing_v70_pins(source, alpha):
    """Accept an existing V70 manifest only when all 65 pins match source."""
    if not isinstance(alpha, dict) or len(alpha) != 65:
        stop("existing V70 manifest must contain exactly 65 Alpha source pins")

    for relative, pinned in sorted(alpha.items()):
        if not isinstance(pinned, str) or not re.fullmatch(r"[0-9a-f]{64}", pinned):
            stop(f"existing V70 manifest has an invalid source pin: {relative!r}")

        path = safe_source_file(source, relative)
        actual = sha256(path)

        if actual != pinned:
            stop(
                "existing V70 manifest pin mismatch for "
                f"{relative}: expected={pinned}, actual={actual}"
            )

    print("PASS: existing V70 manifest independently matches all 65 canonical source pins.")


def main():
    if len(sys.argv) != 4:
        stop("usage: refresh-macos-voice-manifest.py VOICE_SOURCE OLD_MANIFEST CANDIDATE_MANIFEST")

    source = pathlib.Path(sys.argv[1]).resolve(strict=True)
    old_manifest_path = pathlib.Path(sys.argv[2]).resolve(strict=True)
    candidate_path = pathlib.Path(sys.argv[3])

    if source.is_symlink() or not source.is_dir():
        stop("Voice source directory is unsafe")
    if candidate_path.exists() or candidate_path.is_symlink():
        stop(f"candidate manifest already exists; preserving it: {candidate_path}")

    html_path = source / "index.html"
    worker_path = source / "worker.js"
    models_path = source / "models.manifest.json"

    if sha256(html_path) != EXPECTED_INDEX_SHA256:
        stop("canonical V70 index.html fingerprint mismatch")
    if sha256(worker_path) != EXPECTED_WORKER_SHA256:
        stop("canonical frozen worker.js fingerprint mismatch")
    if sha256(models_path) != EXPECTED_MODELS_SHA256:
        stop("canonical frozen model manifest fingerprint mismatch")

    html = html_path.read_text(encoding="utf-8")
    identities = set(re.findall(r"dev13-alpha-r99-v70-[A-Za-z0-9-]+", html))
    if identities != {EXPECTED_BUILD} or html.count(EXPECTED_BUILD) != 4:
        stop("expected exact frozen V70 identity four times in index.html")

    locales = sorted((source / "locales").glob("*.json"))
    if len(locales) != 52:
        stop(f"expected 52 canonical locale JSON files, found {len(locales)}")
    for locale in locales:
        if locale.is_symlink():
            stop(f"locale symlink is not allowed: {locale.name}")
        try:
            json.loads(locale.read_text(encoding="utf-8"))
        except Exception as exc:
            stop(f"invalid locale JSON {locale.name}: {exc}")

    manifest = json.loads(old_manifest_path.read_text(encoding="utf-8"))
    if manifest.get("manifest_schema") != "rdt-connect-alpha-offline-v3":
        stop("unexpected embedded Voice manifest schema")
    if manifest.get("product_version") != "0.2.0-dev.13":
        stop("unexpected embedded Voice product version")
    source_label = manifest.get("source_build_label")
    if source_label not in (OLD_BUILD, EXPECTED_BUILD):
        stop(
            "manifest is neither the reviewed V63 baseline nor the exact "
            "frozen V70 identity; refusing to refresh an unknown manifest"
        )
    if manifest.get("bundle_version") != "alpha-testing-current":
        stop("unexpected embedded Voice bundle version")

    alpha = manifest.get("alpha_source_files")
    support = manifest.get("connect_support_files")
    if not isinstance(alpha, dict) or len(alpha) != 65:
        stop("expected exactly 65 existing Alpha source allowlist entries")

    if source_label == EXPECTED_BUILD:
        verify_existing_v70_pins(source, alpha)
    if not isinstance(support, dict) or len(support) != 7:
        stop("expected exactly seven pinned Connect support assets")

    refreshed = {}
    for relative in sorted(alpha):
        path = safe_source_file(source, relative)
        refreshed[relative] = sha256(path)

    required = {
        "index.html": EXPECTED_INDEX_SHA256,
        "worker.js": EXPECTED_WORKER_SHA256,
        "models.manifest.json": EXPECTED_MODELS_SHA256,
    }
    for relative, expected in required.items():
        if refreshed.get(relative) != expected:
            stop(f"refreshed source inventory does not pin expected {relative}")

    locale_entries = [
        name for name in refreshed
        if name.startswith("locales/") and name.lower().endswith(".json")
    ]
    if len(locale_entries) != 52:
        stop(f"manifest allowlist does not contain exactly 52 locales: {len(locale_entries)}")

    manifest["alpha_source_files"] = refreshed
    manifest["source_build_label"] = EXPECTED_BUILD
    manifest["alpha_locale_file_count"] = 52
    if "alpha_runtime_file_count" in manifest:
        manifest["alpha_runtime_file_count"] = len(refreshed)

    transformed = manifest.get("transformed_files")
    if not isinstance(transformed, dict):
        stop("manifest transformation records are missing")
    for relative in ("index.html", "worker.js"):
        entry = transformed.get(relative)
        if not isinstance(entry, dict):
            stop(f"manifest transformation record missing: {relative}")
        entry["source_sha256"] = refreshed[relative]
        # The offline runtime packager recalculates staged hashes on this candidate.
        entry.pop("staged_sha256", None)

    candidate_path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    temporary = candidate_path.with_name(candidate_path.name + ".tmp")
    if temporary.exists() or temporary.is_symlink():
        stop(f"temporary candidate path already exists: {temporary}")
    fd = os.open(str(temporary), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, candidate_path)

    print("PASS: candidate manifest refreshed from exact frozen V70 source.")
    print("PASS: all 65 allowlisted Alpha source fingerprints recomputed.")
    print("PASS: all 52 locales validated; seven Connect support pins preserved.")
    print("V70 index SHA-256:", refreshed["index.html"])
    print("V70 worker SHA-256:", refreshed["worker.js"])
    print("Candidate manifest:", candidate_path)


if __name__ == "__main__":
    main()
