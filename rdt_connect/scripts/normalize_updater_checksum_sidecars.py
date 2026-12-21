#!/usr/bin/env python3
"""Verify SHA-256 sidecars and canonicalize their recorded asset basenames."""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import stat
import tempfile
from pathlib import Path


_CHECKSUM_LINE = re.compile(r"([0-9a-fA-F]{64})[ \t]+(.+)\Z")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def normalize_sidecars(directory: Path) -> tuple[int, int]:
    """Validate sibling payload digests, then fix sidecar filename fields."""
    directory = Path(directory)
    if directory.is_symlink():
        raise ValueError(f"sidecar directory must not be a symlink: {directory}")
    root = directory.resolve(strict=True)
    if not root.is_dir():
        raise ValueError(f"sidecar path is not a directory: {root}")

    sidecars = sorted(root.glob("*.sha256"), key=lambda item: item.name)
    if not sidecars:
        raise ValueError(f"no SHA-256 sidecars found in: {root}")

    updates: list[tuple[Path, bytes]] = []

    # Validate every pair before writing any sidecar.
    for sidecar in sidecars:
        if sidecar.is_symlink() or not sidecar.is_file():
            raise ValueError(
                f"sidecar is missing, non-regular or symlinked: {sidecar}"
            )

        payload_name = sidecar.name[:-len(".sha256")]
        if not payload_name:
            raise ValueError(f"invalid sidecar filename: {sidecar.name}")

        payload = root / payload_name
        if payload.is_symlink() or not payload.is_file():
            raise ValueError(f"sidecar payload is missing or symlinked: {payload}")

        try:
            text = sidecar.read_text(encoding="ascii")
        except UnicodeDecodeError as exc:
            raise ValueError(f"sidecar is not ASCII: {sidecar.name}") from exc

        lines = text.splitlines()
        if len(lines) != 1:
            raise ValueError(f"expected one checksum line in: {sidecar.name}")

        match = _CHECKSUM_LINE.fullmatch(lines[0])
        if match is None:
            raise ValueError(f"malformed SHA-256 sidecar: {sidecar.name}")

        recorded_digest = match.group(1).lower()
        actual_digest = _sha256(payload)
        if recorded_digest != actual_digest:
            raise ValueError(
                f"digest mismatch for {payload.name}: "
                f"sidecar={recorded_digest}, actual={actual_digest}"
            )

        canonical = f"{actual_digest}  {payload.name}\n".encode("ascii")
        if sidecar.read_bytes() != canonical:
            updates.append((sidecar, canonical))

    staged: list[tuple[Path, Path]] = []
    try:
        for sidecar, content in updates:
            file_descriptor, temporary_name = tempfile.mkstemp(
                prefix=f".{sidecar.name}.",
                suffix=".tmp",
                dir=root,
            )
            temporary_path = Path(temporary_name)
            try:
                with os.fdopen(file_descriptor, "wb") as stream:
                    stream.write(content)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.chmod(temporary_path, stat.S_IMODE(sidecar.stat().st_mode))
            except Exception:
                temporary_path.unlink(missing_ok=True)
                raise
            staged.append((temporary_path, sidecar))

        for temporary_path, sidecar in staged:
            os.replace(temporary_path, sidecar)
    except Exception:
        for temporary_path, _ in staged:
            temporary_path.unlink(missing_ok=True)
        raise

    return len(sidecars), len(updates)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()

    try:
        checked, changed = normalize_sidecars(args.directory)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"FAIL: {exc}\n")

    print(
        f"PASS: verified {checked} SHA-256 sidecar(s); "
        f"canonicalized {changed} filename field(s)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
