#!/usr/bin/env python3
"""Validate a macOS Tauri updater release staging directory."""

from __future__ import annotations

import argparse
import base64
import hashlib
import importlib.util
import json
import plistlib
import subprocess
import tarfile
import tempfile
from pathlib import Path, PurePosixPath


def fail(message: str) -> None:
    raise SystemExit(f"FAIL: {message}")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def load_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        fail(f"cannot parse {path}: {exc}")
    if not isinstance(data, dict):
        fail(f"{path} must contain a JSON object")
    return data


def verify_sha_sidecar(asset: Path) -> str:
    sidecar = Path(str(asset) + ".sha256")
    if not sidecar.is_file():
        fail(f"missing SHA-256 sidecar: {sidecar.name}")

    fields = sidecar.read_text(encoding="ascii").split()
    if len(fields) < 2 or fields[1] != asset.name:
        fail(f"malformed SHA-256 sidecar: {sidecar.name}")

    actual = sha256(asset)
    if fields[0].lower() != actual:
        fail(f"SHA-256 sidecar mismatch: {asset.name}")

    print(f"PASS: SHA-256 sidecar {asset.name}")
    return actual


def verify_signature(
    archive: Path,
    signature_file: Path,
    public_key: bytes,
    minisign: str,
) -> None:
    encoded = signature_file.read_text(encoding="ascii").strip()
    if not encoded or "\n" in encoded or "\r" in encoded:
        fail("signature must be one non-empty Base64 line")

    try:
        decoded_signature = base64.b64decode(encoded, validate=True)
    except Exception as exc:
        fail(f"signature is invalid Base64: {exc}")

    with tempfile.TemporaryDirectory(prefix="rdt-release-verify-") as temporary:
        temp = Path(temporary)
        pub = temp / "configured-updater.pub"
        sig = temp / "updater-signature.minisig"
        pub.write_bytes(public_key)
        sig.write_bytes(decoded_signature)
        pub.chmod(0o644)
        sig.chmod(0o600)

        result = subprocess.run(
            [minisign, "-Vm", str(archive), "-x", str(sig), "-p", str(pub)],
            check=False,
        )
        if result.returncode:
            fail("Minisign verification failed against the app-configured public key")

    print("PASS: Minisign verifies the updater archive against the app-configured public key")


def verify_archive(
    archive: Path,
    app: Path,
    expected_version: str,
) -> None:
    app_info_path = app / "Contents" / "Info.plist"
    if not app_info_path.is_file():
        fail(f"app Info.plist missing: {app_info_path}")

    with app_info_path.open("rb") as stream:
        app_info = plistlib.load(stream)

    if app_info.get("CFBundleShortVersionString") != expected_version:
        fail("source app bundle version does not match requested release version")

    executable_name = app_info.get("CFBundleExecutable")
    if not isinstance(executable_name, str) or not executable_name:
        fail("source app has no CFBundleExecutable")

    source_executable = app / "Contents" / "MacOS" / executable_name
    if not source_executable.is_file():
        fail(f"source app executable missing: {source_executable}")

    source_executable_hash = sha256(source_executable)

    info_members = []
    executable_members = []
    names = []

    try:
        with tarfile.open(archive, "r:gz") as bundle:
            for member in bundle.getmembers():
                name = member.name
                posix = PurePosixPath(name)

                if posix.is_absolute() or ".." in posix.parts:
                    fail(f"unsafe archive member path: {name}")

                names.append(name)
                if "librispeech" in name.lower():
                    fail(f"forbidden LibriSpeech archive content: {name}")

                if member.isfile() and name.endswith(".app/Contents/Info.plist"):
                    info_members.append(member)

                if (
                    member.isfile()
                    and name.endswith(f".app/Contents/MacOS/{executable_name}")
                ):
                    executable_members.append(member)

            if len(info_members) != 1:
                fail(
                    "updater archive must contain exactly one app Info.plist; "
                    f"found {len(info_members)}"
                )
            if len(executable_members) != 1:
                fail(
                    "updater archive must contain exactly one app executable; "
                    f"found {len(executable_members)}"
                )

            info_stream = bundle.extractfile(info_members[0])
            exe_stream = bundle.extractfile(executable_members[0])
            if info_stream is None or exe_stream is None:
                fail("cannot read app identity or executable from updater archive")

            archive_info = plistlib.loads(info_stream.read())
            archive_executable_hash = hashlib.sha256(exe_stream.read()).hexdigest()

    except (tarfile.TarError, OSError, EOFError) as exc:
        fail(f"updater archive is unreadable: {exc}")

    if archive_info.get("CFBundleShortVersionString") != expected_version:
        fail("updater archive app version differs from the requested version")

    if archive_info.get("CFBundleExecutable") != executable_name:
        fail("updater archive executable identity differs from the source app")

    if archive_executable_hash != source_executable_hash:
        fail("updater archive executable differs from the existing app bundle")

    print(f"PASS: updater archive has {len(names):,} safe members")
    print("PASS: no LibriSpeech content in updater archive")
    print(f"PASS: archive app version {expected_version}")
    print(f"PASS: updater archive executable matches source app: {source_executable_hash}")


def verify_feeds(
    root: Path,
    feeds: list[Path],
    version: str,
    url: str,
    signature: str,
    target: str,
) -> None:
    generator_path = root / "scripts" / "generate-updater-feed.py"
    spec = importlib.util.spec_from_file_location("rdt_feed_generator", generator_path)
    if spec is None or spec.loader is None:
        fail(f"cannot load feed generator: {generator_path}")

    generator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(generator)

    expected_top_level = {"version", "notes", "pub_date", "platforms"}

    for feed in feeds:
        data = load_json(feed)

        # This is the actual project schema. Signature enforcement is configured
        # in the app's Tauri updater plugin/public key, not a feed JSON flag.
        if set(data) != expected_top_level:
            fail(
                f"unexpected top-level feed schema in {feed}: "
                f"{sorted(data)}"
            )

        try:
            generator.validate_manifest(data, target)
        except Exception as exc:
            fail(f"feed generator rejected {feed}: {exc}")

        if data.get("version") != version:
            fail(f"feed version mismatch: {feed}")

        entry = data.get("platforms", {}).get(target)
        if not isinstance(entry, dict):
            fail(f"feed does not contain target {target}: {feed}")

        if set(entry) != {"url", "signature"}:
            fail(f"unexpected {target} entry schema in {feed}")

        if entry.get("url") != url:
            fail(f"updater URL mismatch: {feed}")

        if entry.get("signature") != signature:
            fail(f"updater signature differs from staged .sig: {feed}")

        print(f"PASS: project feed schema, version, URL and signature: {feed}")

    print("PASS: validated feeds using generate-updater-feed.py schema.")
    print("PASS: no unsupported requireSignedVersion feed field assumed.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--stage", type=Path, required=True)
    parser.add_argument("--app", type=Path, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--marker", required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--archive-name", default="RDT.Connect.app.tar.gz")
    parser.add_argument("--dmg-name", required=True)
    parser.add_argument("--public-key-file", type=Path, required=True)
    parser.add_argument("--minisign", required=True)
    parser.add_argument("--feed", action="append", type=Path, required=True)
    parser.add_argument("--notes", type=Path, required=True)
    parser.add_argument("--readme", action="append", type=Path, required=True)
    args = parser.parse_args()

    root = args.root.resolve()
    stage = args.stage.resolve()
    app = args.app.resolve()

    archive = stage / args.archive_name
    signature_file = Path(str(archive) + ".sig")
    dmg = stage / args.dmg_name

    for required in (archive, signature_file, dmg, args.notes, args.public_key_file):
        if not required.is_file() or required.stat().st_size == 0:
            fail(f"required release input missing or empty: {required}")

    config = load_json(root / "src-tauri" / "tauri.conf.json")
    updater = config.get("plugins", {}).get("updater", {})
    encoded_key = "".join(updater.get("pubkey", "").split())

    try:
        public_key = base64.b64decode(encoded_key, validate=True)
    except Exception as exc:
        fail(f"configured Tauri public key is invalid Base64: {exc}")

    if args.public_key_file.read_bytes().strip() != public_key.strip():
        fail("standalone public-key file does not match configured Tauri public key")

    if config.get("bundle", {}).get("createUpdaterArtifacts") not in (True, "v1Compatible"):
        fail("Tauri updater artifact generation is not enabled")

    verify_signature(archive, signature_file, public_key, args.minisign)
    verify_archive(archive, app, args.version)

    assets = [archive, signature_file, dmg]
    records = []
    for asset in assets:
        digest = verify_sha_sidecar(asset)
        records.append({
            "name": asset.name,
            "size_bytes": asset.stat().st_size,
            "sha256": digest,
        })

    manifest_path = stage / "release-manifest.json"
    manifest = load_json(manifest_path)
    if manifest.get("repository") != "RolanDorisTech/rdt-voice":
        fail("release manifest repository mismatch")
    if manifest.get("version") != args.version:
        fail("release manifest version mismatch")
    if manifest.get("build_marker") != args.marker:
        fail("release manifest marker mismatch")
    if manifest.get("tag") != args.tag:
        fail("release manifest tag mismatch")
    if manifest.get("platform") != "darwin-aarch64":
        fail("release manifest platform mismatch")
    if manifest.get("assets") != records:
        fail("release manifest asset hashes/sizes differ from the staged files")
    if manifest.get("updater_signature_verified_against_embedded_app_key") is not True:
        fail("release manifest does not record embedded-key signature verification")

    print("PASS: release manifest matches exact staged asset names, sizes and hashes.")

    expected_download = (
        "https://github.com/RolanDorisTech/rdt-voice/releases/download/"
        f"{args.tag}/{args.dmg_name}"
    )
    dmg_link_pattern = (
        "https://github.com/RolanDorisTech/rdt-voice/releases/download/"
    )

    link_count = 0
    for readme in args.readme:
        text = readme.read_text(encoding="utf-8")
        count = text.count(expected_download)
        link_count += count
        if count:
            print(f"PASS: macOS release link in {readme}: {count}")

        # Reject any stale release download URL for the Apple Silicon DMG
        # while allowing non-macOS assets and unrelated release links.
        import re
        stale = re.findall(
            re.escape(dmg_link_pattern) + r"[^)\s]+/RDT_Connect_[^)\s]*_aarch64\.dmg",
            text,
        )
        if len(stale) != count:
            fail(f"stale or unexpected Apple Silicon DMG link in {readme}")

    if link_count != 3:
        fail(f"expected three updated macOS README links, found {link_count}")

    notes_text = args.notes.read_text(encoding="utf-8")
    if args.version not in notes_text or args.tag not in notes_text:
        fail("release notes do not contain the expected version and tag")

    print("PASS: exactly three macOS README links point to the intended release.")
    print("PASS: release notes identify the expected version and tag.")
    print(f"PASS: macOS release staging verified: {stage}")


if __name__ == "__main__":
    main()
