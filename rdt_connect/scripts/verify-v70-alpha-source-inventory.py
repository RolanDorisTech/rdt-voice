#!/usr/bin/env python3
"""Verify frozen V70 source fingerprints and classify locale assets correctly."""

from pathlib import Path
import hashlib
import json
import sys

EXPECTED_LOCALES = {
    "ar", "cs", "de", "en", "es", "fr", "hi", "id", "it", "ja",
    "ko", "lo", "ms", "nl", "no", "pl", "pt", "ru", "sv", "th",
    "tl", "tr", "uk", "vi", "zh-CN", "zh-TW",
}

EXPECTED_SHA256 = {
    "index.html": "29bc30e67bfe2f4e3a82e599dfd1ec5e11dee5be2709a86423cae17b48202eae",
    "worker.js": "cc9e04bb86b0c3043f30b5adbae05ad28241862ce5e6ba0f298a1218f770f787",
    "models.manifest.json": "85d95a3de65e1824b3ca1882d75be8a6afd5a73b6182cc09fba45a7a1731c8d7",
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def stop(message: str) -> None:
    raise SystemExit("STOP: " + message)


def main() -> int:
    if len(sys.argv) != 2:
        stop("usage: verify-v70-alpha-source-inventory.py ALPHA_SOURCE_ROOT")

    alpha = Path(sys.argv[1]).expanduser().resolve()
    if not alpha.is_dir():
        stop(f"canonical Alpha source directory is missing: {alpha}")

    print("========== EXACT FROZEN V70 FILE FINGERPRINTS ==========")
    for name, expected_digest in EXPECTED_SHA256.items():
        path = alpha / name
        if not path.is_file() or path.is_symlink():
            stop(f"required V70 source file is missing or not a regular file: {path}")

        actual_digest = sha256(path)
        print(f"{name} SHA-256: {actual_digest}")
        if actual_digest != expected_digest:
            stop(
                f"canonical V70 fingerprint mismatch for {name}: "
                f"expected {expected_digest}, got {actual_digest}"
            )
        print(f"PASS: frozen V70 fingerprint matches for {name}")

    print("\n========== LOCALE DICTIONARIES: JSON ONLY ==========")
    locale_dir = alpha / "locales"
    if not locale_dir.is_dir():
        stop(f"canonical locale directory is missing: {locale_dir}")

    json_files = {
        path.name: path
        for path in locale_dir.glob("*.json")
        if path.is_file() and not path.is_symlink() and not path.name.endswith(".patterns.json")
    }
    expected_json_names = {f"{locale}.json" for locale in EXPECTED_LOCALES}
    actual_json_names = set(json_files)

    missing_json = sorted(expected_json_names - actual_json_names)
    extra_json = sorted(actual_json_names - expected_json_names)

    if missing_json or extra_json:
        stop(
            "locale JSON inventory mismatch; "
            f"missing={missing_json}, extra={extra_json}"
        )

    parsed_locales = {}
    for name in sorted(expected_json_names):
        try:
            value = json.loads(json_files[name].read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            stop(f"locale dictionary is unreadable or invalid JSON ({name}): {exc}")

        if not isinstance(value, dict):
            stop(f"locale dictionary root must be a JSON object: {name}")
        parsed_locales[name] = value

    english_keys = set(parsed_locales["en.json"])
    key_mismatches = {
        name: sorted(english_keys.symmetric_difference(set(value)))
        for name, value in parsed_locales.items()
        if set(value) != english_keys
    }
    if key_mismatches:
        stop(f"locale dictionary key parity mismatch against en.json: {key_mismatches}")

    print(f"PASS: exactly {len(EXPECTED_LOCALES)} locale JSON dictionaries parse.")
    print("PASS: all locale dictionaries have identical top-level translation keys.")
    print("PASS: no missing or unexpected locale JSON dictionaries.")

    print("\n========== LOCALE PATTERN SIDECARS: PRESERVE SEPARATELY ==========")
    pattern_files = {
        path.name.removesuffix(".patterns.json"): path
        for path in locale_dir.glob("*.patterns.json")
        if path.is_file() and not path.is_symlink()
    }

    missing_patterns = sorted(EXPECTED_LOCALES - set(pattern_files))
    extra_patterns = sorted(set(pattern_files) - EXPECTED_LOCALES)

    if missing_patterns or extra_patterns:
        stop(
            "locale pattern sidecar inventory mismatch; "
            f"missing={missing_patterns}, extra={extra_patterns}"
        )

    for locale in sorted(EXPECTED_LOCALES):
        path = pattern_files[locale]
        # Read every sidecar to catch unreadable files without changing them.
        try:
            contents = path.read_bytes()
        except OSError as exc:
            stop(f"cannot read locale pattern sidecar {path.name}: {exc}")

        if not contents:
            stop(f"locale pattern sidecar is empty: {path.name}")
        try:
            json.loads(contents.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as exc:
            stop(f"locale pattern sidecar is not valid UTF-8 JSON ({path.name}): {exc}")

    print(f"PASS: all {len(EXPECTED_LOCALES)} matching .patterns sidecars are present.")
    print("PASS: .patterns files are validated as companion assets, not misclassified as JSON locales.")
    print("PASS: no locale source files were changed or removed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
