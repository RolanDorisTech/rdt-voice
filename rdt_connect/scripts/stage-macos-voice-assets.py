#!/usr/bin/env python3
"""Stage only manifest-pinned Voice and Connect assets into a preserved candidate."""

import hashlib
import json
import re
import shutil
import sys
from pathlib import Path, PurePosixPath


def fail(message):
    raise SystemExit("STOP: " + message)


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def safe_relative(value):
    if not isinstance(value, str) or not value or "\\" in value:
        fail("invalid or unsafe POSIX asset path: " + repr(value))
    relative = PurePosixPath(value)
    if (
        relative.is_absolute()
        or not relative.parts
        or any(part in ("", ".", "..") for part in relative.parts)
        or re.match(r"^[A-Za-z]:", value)
    ):
        fail("unsafe asset path: " + repr(value))
    return relative


def checked_root(path, label):
    path = Path(path)
    if path.is_symlink() or not path.is_dir():
        fail(f"{label} directory is missing or unsafe: {path}")
    return path.resolve()


def checked_file(root, relative, label):
    path = root
    for part in relative.parts:
        path = path / part
        if path.is_symlink():
            fail(f"{label} contains a symlink: {path}")
    if not path.is_file():
        fail(f"{label} is missing: {path}")
    return path


def copy_verified(source, destination, expected, label):
    actual_source = sha256(source)
    if actual_source != expected:
        fail(
            f"{label} source SHA-256 mismatch: {source}; "
            f"expected={expected}; actual={actual_source}"
        )

    if destination.is_symlink():
        fail(f"{label} destination is a symlink: {destination}")
    if destination.exists():
        if not destination.is_file():
            fail(f"{label} destination is not a regular file: {destination}")
        actual_destination = sha256(destination)
        if actual_destination != expected:
            fail(
                f"{label} conflicts with an already staged asset: {destination}; "
                f"expected={expected}; actual={actual_destination}"
            )
        return False

    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    if sha256(destination) != expected:
        fail(f"{label} copy SHA-256 verification failed: {destination}")
    return True


def stage_assets(repo_root, voice_source, web_root, manifest_path):
    repo_root = checked_root(repo_root, "Connect repository")
    voice_source = checked_root(voice_source, "pinned Voice source")
    web_root = checked_root(web_root, "candidate web root")
    manifest_path = Path(manifest_path)
    if manifest_path.is_symlink() or not manifest_path.is_file():
        fail(f"embedded asset manifest missing or unsafe: {manifest_path}")

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        fail("could not read embedded asset manifest: " + str(exc))

    alpha = manifest.get("alpha_source_files")
    support = manifest.get("connect_support_files")
    if not isinstance(alpha, dict) or not isinstance(support, dict):
        fail("manifest Alpha or Connect support inventory is invalid")

    asset_destination = web_root / "assets"
    if asset_destination.is_symlink():
        fail(f"candidate assets directory is a symlink: {asset_destination}")
    asset_destination.mkdir(parents=True, exist_ok=True)

    alpha_entries = {
        name: digest for name, digest in alpha.items()
        if isinstance(name, str) and name.startswith("assets/")
    }
    if not alpha_entries:
        fail("manifest contains no pinned Voice assets")

    copied_alpha = 0
    copied_support = 0

    # Stage the Alpha assets first. A Connect asset may only share a path
    # when its manifest SHA-256 is identical; conflicting overlays fail closed.
    for name, expected in sorted(alpha_entries.items()):
        relative = safe_relative(name)
        if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
            fail("invalid Voice asset SHA-256: " + name)
        source = checked_file(voice_source, relative, "pinned Voice asset")
        destination = web_root.joinpath(*relative.parts)
        if copy_verified(source, destination, expected, "pinned Voice asset"):
            copied_alpha += 1

    for name, expected in sorted(support.items()):
        relative = safe_relative(name)
        if not relative.parts or relative.parts[0] != "assets":
            fail("Connect support asset is outside assets/: " + name)
        if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
            fail("invalid Connect support SHA-256: " + name)
        source = checked_file(repo_root, relative, "Connect support asset")
        destination = web_root.joinpath(*relative.parts)
        if copy_verified(source, destination, expected, "Connect support asset"):
            copied_support += 1

    print(f"PASS: staged {len(alpha_entries)} manifest-pinned Voice assets.")
    print(f"PASS: staged {len(support)} manifest-pinned Connect support assets.")
    print("PASS: asset copies match their source SHA-256 fingerprints.")
    return {
        "alpha_assets": len(alpha_entries),
        "connect_support_assets": len(support),
        "newly_copied": copied_alpha + copied_support,
    }


def main():
    if len(sys.argv) != 5:
        fail("expected CONNECT_ROOT VOICE_SOURCE WEB_ROOT MANIFEST")
    stage_assets(*sys.argv[1:])


if __name__ == "__main__":
    main()
