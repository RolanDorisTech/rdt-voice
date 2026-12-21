#!/usr/bin/env python3
"""Normalize Windows/Linux updater payload basenames before checksumming."""

from __future__ import annotations

import argparse
import os
import uuid
from pathlib import Path


OLD_PREFIX = "RDT Connect_"
FINAL_PREFIX = "RDT.Connect_"
COMPANION_SUFFIXES = (".sig", ".sha256", ".sig.sha256")


def normalize_asset_name(directory: Path, platform: str) -> tuple[str, str]:
    directory = Path(directory)
    if directory.is_symlink():
        raise ValueError(f"asset directory must not be a symlink: {directory}")

    root = directory.resolve(strict=True)
    if not root.is_dir():
        raise ValueError(f"asset path is not a directory: {root}")

    pattern = "*-setup.exe" if platform == "windows" else "*.AppImage"
    candidates = sorted(root.glob(pattern), key=lambda path: path.name)

    if not candidates:
        raise ValueError(
            f"expected exactly one {platform} updater payload in {root}; "
            "found 0"
        )

    legacy_candidates = [
        candidate for candidate in candidates
        if candidate.name.startswith(OLD_PREFIX)
    ]

    if len(candidates) > 1:
        if len(legacy_candidates) != 1:
            raise ValueError(
                f"expected exactly one {platform} updater payload in {root}; "
                f"found {len(candidates)}"
            )

        legacy_payload = legacy_candidates[0]
        expected_destination = (
            FINAL_PREFIX + legacy_payload.name[len(OLD_PREFIX):]
        )
        unexpected_candidates = [
            candidate for candidate in candidates
            if candidate != legacy_payload
            and candidate.name != expected_destination
        ]
        if unexpected_candidates:
            raise ValueError(
                f"expected exactly one {platform} updater payload in {root}; "
                f"found {len(candidates)}"
            )

    payload = legacy_candidates[0] if legacy_candidates else candidates[0]
    if payload.is_symlink() or not payload.is_file():
        raise ValueError(f"updater payload is not a regular file: {payload}")

    if payload.name.startswith(FINAL_PREFIX):
        return payload.name, payload.name

    if not payload.name.startswith(OLD_PREFIX):
        raise ValueError(
            f"unexpected updater payload basename; expected "
            f"{OLD_PREFIX!r} or {FINAL_PREFIX!r}: {payload.name}"
        )

    final_name = FINAL_PREFIX + payload.name[len(OLD_PREFIX):]
    final_payload = root / final_name

    pairs: list[tuple[Path, Path]] = [(payload, final_payload)]

    for suffix in COMPANION_SUFFIXES:
        source = root / (payload.name + suffix)
        destination = root / (final_name + suffix)

        if source.is_symlink():
            raise ValueError(f"updater companion must not be a symlink: {source}")
        if source.exists():
            if not source.is_file():
                raise ValueError(f"updater companion is not a regular file: {source}")
            if destination.exists() or destination.is_symlink():
                raise ValueError(
                    f"refusing mixed old/new updater companion names: {destination}"
                )
            pairs.append((source, destination))
        elif destination.exists() or destination.is_symlink():
            raise ValueError(
                f"refusing mixed old/new updater companion names: {destination}"
            )

    for _, destination in pairs:
        if destination.exists() or destination.is_symlink():
            raise ValueError(f"refusing to overwrite existing asset: {destination}")

    token = uuid.uuid4().hex
    staged: list[tuple[Path, Path, Path]] = []

    try:
        for source, destination in pairs:
            temporary = root / f".rdt-asset-rename-{token}-{len(staged)}"
            if temporary.exists():
                raise ValueError(f"temporary rename path already exists: {temporary}")
            os.replace(source, temporary)
            staged.append((source, destination, temporary))

        for source, destination, temporary in staged:
            os.replace(temporary, destination)

    except Exception:
        for source, destination, temporary in reversed(staged):
            if destination.exists() or destination.is_symlink():
                os.replace(destination, source)
            elif temporary.exists():
                os.replace(temporary, source)
        raise

    return payload.name, final_name


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--platform", choices=("windows", "linux"), required=True)
    args = parser.parse_args()

    try:
        previous, final = normalize_asset_name(args.directory, args.platform)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"FAIL: {exc}\n")

    if previous == final:
        print(f"PASS: updater payload already has canonical basename: {final}")
    else:
        print(f"PASS: normalized updater payload basename: {previous} -> {final}")
        print("PASS: existing signature and checksum companions were renamed unchanged")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
