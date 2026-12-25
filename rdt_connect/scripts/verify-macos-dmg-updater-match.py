#!/usr/bin/env python3
"""Compare the app executable in a DMG with its updater archive executable."""

from __future__ import annotations

import argparse
import hashlib
import os
import plistlib
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from typing import BinaryIO

HDIUTIL = "/usr/bin/hdiutil"
DISKUTIL = "/usr/sbin/diskutil"
EXECUTABLE_SUFFIX = "Contents/MacOS/rdt-connect-desktop"


def read_image_info() -> dict:
    result = subprocess.run(
        [HDIUTIL, "info", "-plist"],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    return plistlib.loads(result.stdout)


def attached_images_for(dmg_path: Path) -> list[dict]:
    expected = os.path.realpath(dmg_path)
    info = read_image_info()
    return [
        image
        for image in info.get("images", [])
        if image.get("image-path")
        and os.path.realpath(image["image-path"]) == expected
    ]


def parent_device(entities: list[dict]) -> str:
    """Return the whole disk-image device, not a synthesized APFS child."""
    for entity in entities:
        device = entity.get("dev-entry")
        if isinstance(device, str) and re.fullmatch(r"/dev/disk[0-9]+", device):
            return device
    raise RuntimeError("Could not identify parent disk-image device")


def detach_parent(dmg_path: Path, device: str) -> None:
    eject = subprocess.run(
        [DISKUTIL, "eject", device],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )

    # Ejecting the parent normally removes all synthesized APFS children.
    # Check the exact image state before considering a fallback.
    if attached_images_for(dmg_path):
        fallback = subprocess.run(
            [HDIUTIL, "detach", device],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        if attached_images_for(dmg_path):
            raise RuntimeError(
                f"Could not detach parent {device}. "
                f"diskutil: {eject.stderr.strip() or eject.stdout.strip()} "
                f"hdiutil: {fallback.stderr.strip() or fallback.stdout.strip()}"
            )

    if attached_images_for(dmg_path):
        raise RuntimeError(f"DMG remains attached after ejecting {device}")

    print(f"PASS: parent disk image detached: {device}")


def clean_existing_attachment(dmg_path: Path) -> None:
    # This cleanup is restricted to attachments of this exact DMG path.
    attempts = 0
    while True:
        images = attached_images_for(dmg_path)
        if not images:
            break

        attempts += 1
        if attempts > 4:
            raise RuntimeError("Too many repeated attachments of the same DMG")

        device = parent_device(images[0].get("system-entities", []))
        print(f"Detaching existing attachment of this DMG: {device}")
        detach_parent(dmg_path, device)

    print("PASS: no pre-existing attachment of this DMG remains")


def sha256_stream(stream: BinaryIO) -> str:
    digest = hashlib.sha256()
    while True:
        block = stream.read(1024 * 1024)
        if not block:
            break
        digest.update(block)
    return digest.hexdigest()


def sha256_file(path: Path) -> str:
    with path.open("rb") as stream:
        return sha256_stream(stream)


def archive_executable_hash(archive_path: Path) -> str:
    with tarfile.open(archive_path, mode="r:gz") as archive:
        members = [
            member
            for member in archive.getmembers()
            if member.isfile()
            and member.name.rstrip("/").endswith(EXECUTABLE_SUFFIX)
        ]

        if len(members) != 1:
            raise RuntimeError(
                "Expected exactly one updater executable; "
                f"found {len(members)}"
            )

        stream = archive.extractfile(members[0])
        if stream is None:
            raise RuntimeError("Could not read updater executable")

        with stream:
            return sha256_stream(stream)


def dmg_executable_hash(dmg_path: Path) -> str:
    clean_existing_attachment(dmg_path)

    with tempfile.TemporaryDirectory(
        prefix="rdt-1d55-dmg-match-"
    ) as temporary_directory:
        mount_point = Path(temporary_directory) / "mount"
        mount_point.mkdir()

        # Do not set text=True here: plistlib.loads requires bytes.
        attached = subprocess.run(
            [
                HDIUTIL,
                "attach",
                "-plist",
                "-readonly",
                "-nobrowse",
                "-mountpoint",
                str(mount_point),
                str(dmg_path),
            ],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

        if attached.returncode != 0:
            clean_existing_attachment(dmg_path)
            message = attached.stderr.decode(
                "utf-8", errors="replace"
            ).strip()
            raise RuntimeError(f"hdiutil attach failed: {message}")

        try:
            attach_data = plistlib.loads(attached.stdout)
            device = parent_device(attach_data.get("system-entities", []))
        except Exception:
            clean_existing_attachment(dmg_path)
            raise

        print(f"Attached read-only parent disk image: {device}")

        result_hash: str | None = None
        verification_error: Exception | None = None

        try:
            apps = sorted(mount_point.glob("*.app"))
            if len(apps) != 1:
                raise RuntimeError(
                    "Expected exactly one app bundle at the DMG root; "
                    f"found {len(apps)}"
                )

            executable = apps[0] / EXECUTABLE_SUFFIX
            if not executable.is_file():
                raise RuntimeError(
                    f"DMG app executable is missing: {executable}"
                )

            result_hash = sha256_file(executable)

        except Exception as error:
            verification_error = error

        finally:
            detach_parent(dmg_path, device)

        if verification_error is not None:
            raise verification_error

        if result_hash is None:
            raise RuntimeError("DMG executable hash was not calculated")

        if attached_images_for(dmg_path):
            raise RuntimeError("DMG remains attached after verification")

        return result_hash


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dmg", required=True, type=Path)
    parser.add_argument("--archive", required=True, type=Path)
    args = parser.parse_args()

    dmg = args.dmg.expanduser().resolve()
    archive = args.archive.expanduser().resolve()

    if not dmg.is_file() or not archive.is_file():
        raise RuntimeError("DMG and updater archive must both exist")

    updater_hash = archive_executable_hash(archive)
    dmg_hash = dmg_executable_hash(dmg)

    print(f"DMG app executable:     {dmg_hash}")
    print(f"Updater app executable: {updater_hash}")

    if dmg_hash != updater_hash:
        print(
            "FAIL: DMG and updater archive contain different app executables.",
            file=sys.stderr,
        )
        return 2

    print("PASS: DMG app executable matches updater archive.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"STOP: {error}", file=sys.stderr)
        raise SystemExit(1)
