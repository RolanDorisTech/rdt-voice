#!/usr/bin/env python3
"""Verify model-name translations in the compiled, lazy-loaded Vite assets."""

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any


class VerificationError(RuntimeError):
    pass


def extract_model_name_keys(source: str) -> list[str]:
    match = re.search(
        r"function\s+modelNameLocaleKey\b[^{]*\{(?P<body>.*?)^\}",
        source,
        flags=re.MULTILINE | re.DOTALL,
    )
    if match is None:
        raise VerificationError(
            "Could not locate modelNameLocaleKey in rdt_connect/src/main.ts."
        )

    keys = re.findall(
        r"""case\s+["'][^"']+["']\s*:\s*return\s+["']([^"']+)["']""",
        match.group("body"),
    )
    if not keys:
        raise VerificationError(
            "modelNameLocaleKey contains no explicit localized model-name keys."
        )
    if len(keys) != len(set(keys)):
        raise VerificationError(
            "modelNameLocaleKey contains duplicate locale keys."
        )
    return keys


def _js_string_literals(value: str) -> set[str]:
    literals = {
        json.dumps(value, ensure_ascii=False, separators=(",", ":")),
        json.dumps(value, ensure_ascii=True, separators=(",", ":")),
    }
    single_quoted = (
        "'"
        + value.replace("\\", "\\\\")
        .replace("'", "\\'")
        .replace("\r", "\\r")
        .replace("\n", "\\n")
        + "'"
    )
    literals.add(single_quoted)
    return literals


def contains_compiled_mapping(asset_text: str, key: str, value: str) -> bool:
    """Require the exact key-to-translation mapping in compiled JavaScript."""
    for key_literal in _js_string_literals(key):
        for value_literal in _js_string_literals(value):
            pattern = (
                re.escape(key_literal)
                + r"\s*:\s*"
                + re.escape(value_literal)
            )
            if re.search(pattern, asset_text):
                return True
    return False


def _matching_locale_chunks(
    locale: str,
    known_locales: set[str],
    js_assets: list[Path],
) -> list[Path]:
    prefixes = (locale + "-", locale + ".")
    longer_locale_prefixes = tuple(
        other + "-"
        for other in known_locales
        if other != locale and other.startswith(locale + "-")
    )
    return [
        path
        for path in js_assets
        if path.name.startswith(prefixes)
        and not path.name.startswith(longer_locale_prefixes)
    ]


def verify_compiled_model_names(
    repo_root: Path,
    *,
    expected_locale_count: int = 26,
) -> dict[str, Any]:
    repo_root = repo_root.resolve()
    source_path = repo_root / "rdt_connect" / "src" / "main.ts"
    locale_root = repo_root / "rdt_connect" / "src" / "locales"
    assets_root = repo_root / "rdt_connect" / "dist" / "assets"

    if not source_path.is_file():
        raise VerificationError(f"Frontend source is missing: {source_path}")
    if not locale_root.is_dir():
        raise VerificationError(f"Locale directory is missing: {locale_root}")
    if not assets_root.is_dir():
        raise VerificationError(
            f"Compiled Vite assets are missing: {assets_root}"
        )

    keys = extract_model_name_keys(source_path.read_text(encoding="utf-8"))
    locale_files = sorted(locale_root.glob("*.json"))
    if len(locale_files) != expected_locale_count:
        raise VerificationError(
            f"Expected {expected_locale_count} locale catalogs; "
            f"found {len(locale_files)}."
        )

    catalogs: dict[str, dict[str, Any]] = {}
    for path in locale_files:
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise VerificationError(
                f"{path.name}: invalid locale JSON: {exc}"
            ) from exc

        messages = (
            document.get("messages", document)
            if isinstance(document, dict)
            else None
        )
        if not isinstance(messages, dict):
            raise VerificationError(
                f"{path.name}: expected a messages object."
            )
        catalogs[path.stem] = messages

    if "en" not in catalogs:
        raise VerificationError("English locale catalog en.json is missing.")

    js_assets = sorted(
        path
        for path in assets_root.rglob("*.js")
        if path.is_file()
    )
    if not js_assets:
        raise VerificationError(
            f"No compiled JavaScript assets found under {assets_root}."
        )

    known_locales = set(catalogs)
    locale_chunks: dict[str, list[Path]] = {}
    for locale in sorted(known_locales):
        if locale == "en":
            continue
        candidates = _matching_locale_chunks(
            locale, known_locales, js_assets
        )
        if not candidates:
            raise VerificationError(
                f"{locale}: compiled lazy-loaded locale chunk is missing "
                f"from {assets_root}."
            )
        locale_chunks[locale] = candidates

    locale_chunk_paths = {
        path
        for candidates in locale_chunks.values()
        for path in candidates
    }

    explicit_english_chunks = _matching_locale_chunks(
        "en", known_locales, js_assets
    )
    english_assets = explicit_english_chunks or [
        path for path in js_assets if path not in locale_chunk_paths
    ]
    if not english_assets:
        raise VerificationError(
            "No compiled JavaScript assets are available for English."
        )

    compiled_mapping_count = 0
    for locale in sorted(catalogs):
        messages = catalogs[locale]
        candidates = english_assets if locale == "en" else locale_chunks[locale]
        asset_contents: list[tuple[Path, str]] = []

        for path in candidates:
            try:
                asset_contents.append(
                    (path, path.read_text(encoding="utf-8"))
                )
            except (OSError, UnicodeDecodeError) as exc:
                raise VerificationError(
                    f"{locale}: cannot read compiled asset "
                    f"{path.name}: {exc}"
                ) from exc

        for key in keys:
            value = messages.get(key)
            if not isinstance(value, str) or not value.strip():
                raise VerificationError(
                    f"{locale}: source catalog is missing non-empty "
                    f"model-name key {key}."
                )

            if not any(
                contains_compiled_mapping(asset_text, key, value)
                for _, asset_text in asset_contents
            ):
                checked_assets = ", ".join(
                    path.name for path, _ in asset_contents[:5]
                )
                raise VerificationError(
                    f"{locale}: compiled asset lacks model-name mapping "
                    f"{key}={value!r}; checked {checked_assets}."
                )
            compiled_mapping_count += 1

    return {
        "locale_count": len(catalogs),
        "model_name_key_count": len(keys),
        "compiled_mapping_count": compiled_mapping_count,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Verify model-name translations in compiled Vite assets."
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path(__file__).resolve().parents[2],
    )
    parser.add_argument("--expected-locales", type=int, default=26)
    args = parser.parse_args()

    try:
        result = verify_compiled_model_names(
            args.repo_root,
            expected_locale_count=args.expected_locales,
        )
    except VerificationError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1

    print(
        "PASS: compiled localized model names verified: "
        f"{result['model_name_key_count']} model-name keys across "
        f"{result['locale_count']} locales "
        f"({result['compiled_mapping_count']} compiled mappings)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
