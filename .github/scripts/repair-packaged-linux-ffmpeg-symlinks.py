#!/usr/bin/env python3
"""Repair and verify Tauri-flattened private FFmpeg symlinks from the bundle manifest."""

from __future__ import annotations

import argparse
import filecmp
import hashlib
import json
import os
import pathlib
import re
import sys


class RepairError(RuntimeError):
    pass


def _safe_relative(value: object, label: str) -> pathlib.PurePosixPath:
    if not isinstance(value, str) or not value or "\\" in value:
        raise RepairError(f"{label} is not a safe relative POSIX path")
    path = pathlib.PurePosixPath(value)
    if (
        path.is_absolute()
        or path.as_posix() != value
        or any(part in ("", ".", "..") for part in path.parts)
    ):
        raise RepairError(f"{label} is not a safe relative POSIX path: {value!r}")
    return path


def _sha256(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _guard_parent(root: pathlib.Path, relative: pathlib.PurePosixPath) -> None:
    current = root
    for component in relative.parts[:-1]:
        current = current / component
        if current.is_symlink() or not current.is_dir():
            raise RepairError(
                f"symlink parent is missing, not a directory, or unsafe: {current}"
            )


def _load_inventory(backend_dir_value: str | pathlib.Path):
    backend_dir = pathlib.Path(backend_dir_value)
    if backend_dir.is_symlink() or not backend_dir.is_dir():
        raise RepairError("backend directory is missing or unsafe")
    backend_dir = backend_dir.resolve(strict=True)

    ffmpeg_root = backend_dir / "ffmpeg"
    if ffmpeg_root.is_symlink() or not ffmpeg_root.is_dir():
        raise RepairError("private FFmpeg directory is missing or unsafe")
    ffmpeg_root = ffmpeg_root.resolve(strict=True)

    manifest_path = backend_dir / "rdt-linux-backend-bundle.json"
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise RepairError("Linux backend bundle manifest is missing or unsafe")

    try:
        bundle = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RepairError(f"cannot read backend bundle manifest: {exc}") from exc

    if not isinstance(bundle, dict) or bundle.get("schema") != "rdt-linux-backend-bundle-v2":
        raise RepairError("backend bundle manifest schema is invalid")

    ffmpeg = bundle.get("ffmpeg")
    if not isinstance(ffmpeg, dict) or ffmpeg.get("version") != "9.1":
        raise RepairError("private FFmpeg manifest or version is invalid")

    entries = ffmpeg.get("files")
    if not isinstance(entries, dict):
        raise RepairError("private FFmpeg file inventory is missing")

    expected = {}
    for archive_path, record in entries.items():
        if not isinstance(archive_path, str) or not archive_path.startswith("ffmpeg/"):
            raise RepairError(f"invalid FFmpeg manifest path: {archive_path!r}")
        if not isinstance(record, dict):
            raise RepairError(f"invalid FFmpeg manifest record: {archive_path}")

        if record.get("type") != "symlink":
            continue

        relative = _safe_relative(archive_path[len("ffmpeg/"):], "FFmpeg symlink path")
        target = record.get("link_target")
        resolved_value = record.get("resolved_path")
        size = record.get("resolved_size_bytes")
        digest = record.get("resolved_sha256")

        if (
            not isinstance(target, str)
            or not target
            or "\\" in target
            or pathlib.PurePosixPath(target).is_absolute()
            or pathlib.PurePosixPath(target).as_posix() != target
        ):
            raise RepairError(f"unsafe FFmpeg symlink target for {relative}")

        resolved = _safe_relative(resolved_value, "FFmpeg resolved target")
        if type(size) is not int or size < 0:
            raise RepairError(f"invalid FFmpeg symlink target size for {relative}")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise RepairError(f"invalid FFmpeg symlink target SHA-256 for {relative}")
        if relative.as_posix() in expected:
            raise RepairError(f"duplicate FFmpeg symlink manifest entry: {relative}")

        expected[relative.as_posix()] = {
            "link_target": target,
            "resolved_path": resolved.as_posix(),
            "resolved_size_bytes": size,
            "resolved_sha256": digest,
        }

    if not expected:
        raise RepairError("backend manifest declares no private FFmpeg symlinks")

    return backend_dir, ffmpeg_root, expected


def _verified_target(root: pathlib.Path, record: dict) -> pathlib.Path:
    relative = _safe_relative(record["resolved_path"], "FFmpeg resolved target")
    _guard_parent(root, relative)
    target = root.joinpath(*relative.parts)

    if target.is_symlink() or not target.is_file():
        raise RepairError(f"resolved FFmpeg target is missing or unsafe: {relative}")

    root_real = root.resolve(strict=True)
    target_real = target.resolve(strict=True)
    try:
        target_real.relative_to(root_real)
    except ValueError as exc:
        raise RepairError(f"FFmpeg target escapes private runtime: {relative}") from exc

    if target.stat().st_size != record["resolved_size_bytes"]:
        raise RepairError(f"FFmpeg target size differs from manifest: {relative}")
    if _sha256(target) != record["resolved_sha256"]:
        raise RepairError(f"FFmpeg target SHA-256 differs from manifest: {relative}")
    return target


def verify_symlinks(backend_dir_value: str | pathlib.Path) -> int:
    _, root, expected = _load_inventory(backend_dir_value)

    for relative_value, record in sorted(expected.items()):
        relative = _safe_relative(relative_value, "FFmpeg symlink path")
        _guard_parent(root, relative)
        link = root.joinpath(*relative.parts)
        target = _verified_target(root, record)

        if not link.is_symlink():
            raise RepairError(f"FFmpeg entry is not a symlink: {relative}")
        actual_target = os.readlink(link)
        if actual_target != record["link_target"]:
            raise RepairError(
                f"FFmpeg symlink target mismatch: {relative} -> {actual_target!r}; "
                f"expected {record['link_target']!r}"
            )
        try:
            actual_resolved = link.resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise RepairError(f"FFmpeg symlink is broken or unsafe: {relative}") from exc
        if actual_resolved != target.resolve(strict=True):
            raise RepairError(f"FFmpeg symlink resolves to the wrong file: {relative}")

    return len(expected)


def repair_symlinks(backend_dir_value: str | pathlib.Path) -> int:
    _, root, expected = _load_inventory(backend_dir_value)
    repaired = 0

    for relative_value, record in sorted(expected.items()):
        relative = _safe_relative(relative_value, "FFmpeg symlink path")
        _guard_parent(root, relative)
        link = root.joinpath(*relative.parts)
        target = _verified_target(root, record)

        if link.is_symlink():
            if os.readlink(link) != record["link_target"]:
                raise RepairError(f"unexpected existing FFmpeg symlink: {relative}")
            try:
                if link.resolve(strict=True) != target.resolve(strict=True):
                    raise RepairError(f"existing FFmpeg symlink resolves incorrectly: {relative}")
            except (OSError, RuntimeError) as exc:
                raise RepairError(f"existing FFmpeg symlink is broken: {relative}") from exc
            continue

        if not link.is_file():
            raise RepairError(
                f"FFmpeg alias is missing or is not a regular file/symlink: {relative}"
            )

        if (
            link.stat().st_size != record["resolved_size_bytes"]
            or _sha256(link) != record["resolved_sha256"]
            or not filecmp.cmp(link, target, shallow=False)
        ):
            raise RepairError(
                f"refusing to replace flattened FFmpeg alias with different bytes: {relative}"
            )

        link.unlink()
        link.symlink_to(record["link_target"])
        repaired += 1

    verify_symlinks(backend_dir_value)
    return repaired


def verify_deb_md5sums(
    backend_dir_value: str | pathlib.Path,
    package_root_value: str | pathlib.Path,
) -> int:
    backend_dir, _, expected = _load_inventory(backend_dir_value)
    package_root = pathlib.Path(package_root_value)
    if package_root.is_symlink() or not package_root.is_dir():
        raise RepairError("Debian extraction root is missing or unsafe")
    package_root = package_root.resolve(strict=True)

    try:
        backend_relative = backend_dir.relative_to(package_root)
    except ValueError as exc:
        raise RepairError("backend directory is outside the Debian extraction root") from exc

    md5_path = package_root / "DEBIAN" / "md5sums"
    if md5_path.is_symlink() or not md5_path.is_file():
        raise RepairError("Debian md5sums metadata is missing or unsafe")

    records = {}
    for line in md5_path.read_text(encoding="utf-8").splitlines():
        parts = line.split("  ", 1)
        if len(parts) != 2 or not re.fullmatch(r"[0-9a-f]{32}", parts[0]):
            raise RepairError("Debian md5sums contains a malformed record")
        digest, relative = parts
        if relative in records:
            raise RepairError(f"duplicate Debian md5sums entry: {relative}")
        records[relative] = digest

    for relative_value in sorted(expected):
        relative = _safe_relative(relative_value, "FFmpeg symlink path")
        link = backend_dir / "ffmpeg" / pathlib.Path(*relative.parts)
        package_relative = (
            backend_relative / "ffmpeg" / pathlib.Path(*relative.parts)
        ).as_posix()
        actual_md5 = hashlib.md5(link.read_bytes(), usedforsecurity=False).hexdigest()
        if records.get(package_relative) != actual_md5:
            raise RepairError(f"Debian md5sums mismatch for FFmpeg alias: {package_relative}")

    return len(expected)


def verify_appimage_listing(
    backend_dir_value: str | pathlib.Path,
    listing_value: str | pathlib.Path,
) -> int:
    count = verify_symlinks(backend_dir_value)
    listing_path = pathlib.Path(listing_value)
    if listing_path.is_symlink() or not listing_path.is_file():
        raise RepairError("AppImage squashfs listing is missing or unsafe")
    lines = listing_path.read_text(encoding="utf-8", errors="replace").splitlines()
    _, _, expected = _load_inventory(backend_dir_value)

    for relative, record in sorted(expected.items()):
        needle = f"ffmpeg/{relative} -> {record['link_target']}"
        if not any(needle in line for line in lines):
            raise RepairError(f"AppImage is missing or flattened a private FFmpeg symlink: {needle}")

    return count


def main() -> int:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)

    repair_parser = commands.add_parser("repair")
    repair_parser.add_argument("--backend-dir", required=True)
    repair_parser.add_argument("--package-root", required=True)

    verify_parser = commands.add_parser("verify")
    verify_parser.add_argument("--backend-dir", required=True)

    listing_parser = commands.add_parser("verify-listing")
    listing_parser.add_argument("--backend-dir", required=True)
    listing_parser.add_argument("--listing", required=True)

    args = parser.parse_args()

    try:
        if args.command == "repair":
            repaired = repair_symlinks(args.backend_dir)
            verified = verify_deb_md5sums(args.backend_dir, args.package_root)
            print(f"RESTORED_PRIVATE_FFMPEG_SYMLINKS={repaired}")
            print(f"DEB_FFMPEG_SYMLINK_MDSUMS=PASS ({verified} aliases)")
        elif args.command == "verify":
            count = verify_symlinks(args.backend_dir)
            print(f"PRIVATE_FFMPEG_SYMLINKS=PASS ({count} manifest aliases)")
        else:
            count = verify_appimage_listing(args.backend_dir, args.listing)
            print(f"APPIMAGE_PRIVATE_FFMPEG_SYMLINKS=PASS ({count} manifest aliases)")
    except (OSError, RepairError, ValueError, KeyError) as exc:
        print(f"STOP: private FFmpeg symlink qualification failed: {exc}", file=sys.stderr)
        return 2

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
