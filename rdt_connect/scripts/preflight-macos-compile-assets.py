#!/usr/bin/env python3
"""Preflight every Rust tauri::include_image! asset before native compilation."""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CRATE = ROOT / "src-tauri"
SOURCE_ROOT = CRATE / "src"
IMAGE_REFERENCE = re.compile(
    r'tauri::include_image!\s*\(\s*"([^"]+)"\s*\)',
)


def main() -> int:
    if not SOURCE_ROOT.is_dir():
        print(f"ERROR: Rust source directory is missing: {SOURCE_ROOT}", file=sys.stderr)
        return 2

    references: list[tuple[Path, int, str]] = []
    for source in sorted(SOURCE_ROOT.rglob("*.rs")):
        try:
            lines = source.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeError) as error:
            print(f"ERROR: cannot read Rust source {source}: {error}", file=sys.stderr)
            return 2
        for line_number, line in enumerate(lines, 1):
            for match in IMAGE_REFERENCE.finditer(line):
                references.append((source, line_number, match.group(1)))

    if not references:
        print("ERROR: no Rust tauri::include_image! references were found.", file=sys.stderr)
        return 2

    missing: list[tuple[Path, int, Path]] = []
    checked: set[Path] = set()
    for source, line_number, relative in references:
        rel_path = Path(relative)
        if rel_path.is_absolute() or ".." in rel_path.parts:
            print(
                f"ERROR: unsafe image reference {relative!r} at "
                f"{source.relative_to(ROOT)}:{line_number}",
                file=sys.stderr,
            )
            return 2

        asset = (CRATE / rel_path).resolve()
        try:
            asset.relative_to(CRATE.resolve())
        except ValueError:
            print(f"ERROR: image reference escapes the Tauri crate: {relative}", file=sys.stderr)
            return 2

        if asset in checked:
            continue
        checked.add(asset)

        try:
            valid_png = asset.is_file() and asset.stat().st_size > 8 and asset.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
        except OSError:
            valid_png = False

        if valid_png:
            print(f"PRESENT: {asset.relative_to(ROOT)} ({asset.stat().st_size:,} bytes)")
        else:
            missing.append((source, line_number, asset))

    if missing:
        print(
            f"FAIL: {len(missing)} of {len(checked)} unique compile-time image(s) are missing or are not valid PNG files.",
            file=sys.stderr,
        )
        for source, line_number, asset in missing:
            print(
                f"  {source.relative_to(ROOT)}:{line_number} -> {asset.relative_to(ROOT)}",
                file=sys.stderr,
            )
        return 1

    print(
        f"PASS: all {len(checked)} unique Rust compile-time image assets "
        f"from {len(references)} include_image! references exist and have PNG signatures."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
