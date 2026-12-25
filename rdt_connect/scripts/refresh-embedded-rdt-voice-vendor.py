#!/usr/bin/env python3
"""Refresh the vendored Voice snapshot from an exactly manifest-pinned source."""

import argparse
import hashlib
import json
import os
import re
import shutil
import tempfile
from pathlib import Path, PurePosixPath


def fail(message):
    raise SystemExit("Embedded RDT Voice refresh FAILED: " + message)


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def safe_relative(value):
    if not isinstance(value, str) or not value or "\\" in value:
        fail("invalid manifest relative path: " + repr(value))

    relative = PurePosixPath(value)
    if (
        relative.is_absolute()
        or not relative.parts
        or any(part in ("", ".", "..") for part in relative.parts)
        or re.match(r"^[A-Za-z]:", value)
    ):
        fail("unsafe manifest relative path: " + repr(value))

    return relative


def inventory(directory, label):
    if directory.is_symlink() or not directory.is_dir():
        fail(label + " directory is missing or unsafe: " + str(directory))

    result = {}
    for path in sorted(directory.rglob("*")):
        if path.is_symlink():
            fail(label + " contains a symlink: " + str(path.relative_to(directory)))
        if path.is_file() and path.name != ".DS_Store":
            name = path.relative_to(directory).as_posix()
            result[name] = sha256(path)

    return result


def verify_manifest_sources(source, alpha):
    """Verify exactly the paths selected by alpha_source_files."""
    records = {}

    if source.is_symlink() or not source.is_dir():
        fail("canonical Voice source directory is missing or unsafe")

    for name, expected in sorted(alpha.items()):
        relative = safe_relative(name)
        source_file = source

        for component in relative.parts:
            source_file = source_file / component
            if source_file.is_symlink():
                fail("canonical Voice source path contains a symlink: " + name)

        if not source_file.is_file():
            fail("canonical manifest-selected source file is missing: " + name)

        actual = sha256(source_file)
        if actual != expected:
            fail("canonical source SHA-256 mismatch: " + name)

        records[name] = actual

    return records


def git_tree_sha1(directory):
    """Compute a Git-compatible tree object ID from the complete source root."""
    import stat

    def blob_oid(path):
        size = path.stat().st_size
        digest = hashlib.sha1()
        digest.update(b"blob " + str(size).encode("ascii") + b"\0")

        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)

        return digest.digest()

    def tree_oid(path, root=False):
        entries = []

        with os.scandir(path) as scanner:
            for entry in scanner:
                name = os.fsencode(entry.name)
                info = entry.stat(follow_symlinks=False)

                if stat.S_ISLNK(info.st_mode):
                    fail(
                        "canonical source tree contains a symlink: "
                        + str(Path(entry.path).relative_to(directory))
                    )

                if stat.S_ISDIR(info.st_mode):
                    child_oid = tree_oid(Path(entry.path))
                    if child_oid is None:
                        # Git does not record empty directories.
                        continue
                    mode = b"40000"
                    sort_name = name + b"/"

                elif stat.S_ISREG(info.st_mode):
                    child_oid = blob_oid(Path(entry.path))
                    mode = (
                        b"100755"
                        if info.st_mode & 0o111
                        else b"100644"
                    )
                    sort_name = name + b"\0"

                else:
                    fail(
                        "canonical source tree contains a non-regular entry: "
                        + str(Path(entry.path).relative_to(directory))
                    )

                entries.append((sort_name, mode, name, child_oid))

        if not entries and not root:
            return None

        payload = bytearray()
        for _, mode, name, oid in sorted(entries, key=lambda item: item[0]):
            payload.extend(mode)
            payload.extend(b" ")
            payload.extend(name)
            payload.extend(b"\0")
            payload.extend(oid)

        digest = hashlib.sha1()
        digest.update(b"tree " + str(len(payload)).encode("ascii") + b"\0")
        digest.update(payload)
        return digest.digest()

    return tree_oid(Path(directory), root=True).hex()


def fingerprint(records):
    payload = "".join(
        f"{name}\0{records[name]}\n" for name in sorted(records)
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def load_json(path, label):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        fail(label + " is unreadable: " + str(exc))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-root", type=Path,
                        default=Path(__file__).resolve().parents[2])
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--backup-root", type=Path, required=True)
    args = parser.parse_args()

    repo = args.repo_root.resolve()
    connect = repo / "rdt_connect"
    source = args.source_root.resolve()
    backup = args.backup_root.resolve()

    vendor = connect / "vendor/rdt-voice-embedded-source"
    provenance_path = connect / "vendor/rdt-voice-embedded-source.provenance.json"
    manifest_path = connect / "src-tauri/resources/rdt_voice_web_manifest.json"

    backup_vendor = backup / "rdt-voice-embedded-source"
    backup_provenance = backup / "rdt-voice-embedded-source.provenance.json"
    backup_manifest = backup / "rdt_voice_web_manifest.json"

    for path, label in (
        (source, "canonical Voice source"),
        (vendor, "existing embedded snapshot"),
        (provenance_path, "existing provenance"),
        (manifest_path, "active resource manifest"),
        (backup_vendor, "archived embedded snapshot"),
        (backup_provenance, "archived provenance"),
        (backup_manifest, "archived resource manifest"),
    ):
        if path.is_symlink() or not path.exists():
            fail(label + " is missing or unsafe: " + str(path))

    manifest = load_json(manifest_path, "active resource manifest")
    provenance = load_json(provenance_path, "existing provenance")

    if backup_manifest.read_bytes() != manifest_path.read_bytes():
        fail("archived manifest differs from the active manifest")
    if backup_provenance.read_bytes() != provenance_path.read_bytes():
        fail("archived provenance differs from the active provenance")
    if inventory(backup_vendor, "archived snapshot") != inventory(
        vendor, "current embedded snapshot"
    ):
        fail("archived snapshot differs from the current embedded snapshot")

    if manifest.get("manifest_schema") != "rdt-connect-alpha-offline-v3":
        fail("unexpected resource manifest schema")
    if manifest.get("bundle_version") != "alpha-testing-current":
        fail("unexpected resource bundle version")
    if manifest.get("product_version") != "0.2.0-dev.13":
        fail("unexpected Voice product version")

    label = manifest.get("source_build_label")
    if not isinstance(label, str) or not re.fullmatch(
        r"dev13-alpha-r99-v70-[a-z0-9-]+", label
    ):
        fail("resource manifest is not the reviewed V70 source identity")

    alpha = manifest.get("alpha_source_files")
    if not isinstance(alpha, dict) or not alpha:
        fail("resource manifest has no valid Alpha source inventory")

    for name, digest in alpha.items():
        safe_relative(name)
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            fail("invalid manifest SHA-256 for " + name)

    # Retain the existing upstream lineage, but validate its recorded structure.
    if provenance.get("schema") != "rdt-voice-embedded-source-provenance-v1":
        fail("unsupported existing provenance schema")
    if provenance.get("source_repository") != "RolanDorisTech/rdt-voice":
        fail("existing provenance repository mismatch")

    for field in ("source_commit", "source_site_tree"):
        value = provenance.get(field)
        if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{40,64}", value):
            fail("existing provenance has invalid " + field)

    if provenance.get("snapshot_path") != (
        "rdt_connect/vendor/rdt-voice-embedded-source"
    ):
        fail("existing provenance snapshot path mismatch")

    if not isinstance(provenance.get("source_subdirectory"), str):
        fail("existing upstream source-subdirectory metadata is missing")

    # The manifest is the exact embedded Alpha allowlist. The canonical
    # source root may contain additional runtime assets and metadata; verify
    # only manifest-selected paths for the embedded snapshot.
    source_records = verify_manifest_sources(source, alpha)

    # Record the complete canonical source tree separately from the 65-file
    # embedded Alpha inventory.
    source_tree = git_tree_sha1(source)

    index_text = (source / "index.html").read_text(encoding="utf-8")
    if label not in index_text:
        fail("canonical index.html does not contain the V70 manifest identity")

    locale_count = sum(
        name.startswith("locales/") and name.lower().endswith(".json")
        for name in alpha
    )
    source_fingerprint = fingerprint(alpha)

    updated_provenance = dict(provenance)
    updated_provenance.update({
        "source_build_label": label,
        "product_version": manifest["product_version"],
        "file_count": len(alpha),
        "locale_file_count": locale_count,
        "source_inventory_sha256": source_fingerprint,
        "source_site_tree": source_tree,
        "source_commit_scope": (
            "originating-upstream-revision-only; "
            "current working tree identity is source_site_tree"
        ),
    })

    parent = vendor.parent
    if parent.is_symlink() or not parent.is_dir():
        fail("vendor parent directory is missing or unsafe")

    stage_parent = Path(tempfile.mkdtemp(
        prefix=".rdt-voice-v70-stage-", dir=parent
    ))
    staged_vendor = stage_parent / "snapshot"
    staged_vendor.mkdir()

    previous_vendor = parent / f".rdt-voice-embedded-source-before-v70-{os.getpid()}"
    previous_provenance = parent / (
        f".rdt-voice-provenance-before-v70-{os.getpid()}.json"
    )
    failed_vendor = parent / f".rdt-voice-embedded-source-failed-{os.getpid()}"
    provenance_temp = parent / f".rdt-voice-provenance-new-{os.getpid()}.json"

    for path in (previous_vendor, previous_provenance, failed_vendor, provenance_temp):
        if path.exists() or path.is_symlink():
            fail("transaction path already exists: " + str(path))

    old_vendor_moved = False
    new_vendor_installed = False
    new_provenance_installed = False

    try:
        for name, expected in alpha.items():
            relative = safe_relative(name)
            source_file = source.joinpath(*relative.parts)
            destination = staged_vendor.joinpath(*relative.parts)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_file, destination)
            if sha256(destination) != expected:
                fail("staged copy SHA-256 mismatch: " + name)

        staged_records = inventory(staged_vendor, "staged embedded snapshot")
        if staged_records != alpha:
            fail("staged snapshot inventory differs from the V70 manifest")

        with provenance_temp.open("x", encoding="utf-8") as stream:
            json.dump(updated_provenance, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())

        # Keep a second local rollback copy as well as the archived backup.
        shutil.copy2(provenance_path, previous_provenance)

        os.replace(vendor, previous_vendor)
        old_vendor_moved = True

        os.replace(staged_vendor, vendor)
        new_vendor_installed = True

        os.replace(provenance_temp, provenance_path)
        new_provenance_installed = True

        # Validate the promoted files and metadata before declaring success.
        promoted_records = inventory(vendor, "promoted embedded snapshot")
        promoted_provenance = load_json(provenance_path, "promoted provenance")

        if promoted_records != alpha:
            fail("promoted embedded snapshot failed its full manifest verification")

        expected_provenance = {
            "source_build_label": label,
            "product_version": manifest["product_version"],
            "file_count": len(alpha),
            "locale_file_count": locale_count,
            "source_inventory_sha256": source_fingerprint,
        }
        for key, expected in expected_provenance.items():
            if promoted_provenance.get(key) != expected:
                fail("promoted provenance mismatch: " + key)

    except BaseException:
        # Roll back only the paths this invocation promoted.
        if new_vendor_installed and vendor.exists():
            os.replace(vendor, failed_vendor)
        if old_vendor_moved and previous_vendor.exists():
            os.replace(previous_vendor, vendor)
        if new_provenance_installed and previous_provenance.exists():
            os.replace(previous_provenance, provenance_path)
        raise

    finally:
        if stage_parent.exists():
            shutil.rmtree(stage_parent)

    print(f"PASS: canonical V70 source matches all {len(alpha)} manifest pins.")
    print(f"PASS: promoted embedded snapshot contains all {len(alpha)} verified files.")
    print(f"PASS: updated provenance label: {label}")
    print(f"PASS: updated source inventory SHA-256: {source_fingerprint}")
    print("PASS: originating source_commit baseline retained; current complete source tree recorded in source_site_tree.")
    print(f"Rollback snapshot retained at: {previous_vendor}")
    print(f"Rollback provenance retained at: {previous_provenance}")
    print(f"Archived backup retained at: {backup}")


if __name__ == "__main__":
    main()
