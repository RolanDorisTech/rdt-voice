#!/usr/bin/env python3
"""Build and transactionally install the pinned Dev13/R99 Connect web resources."""

import argparse
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile


MANIFEST_SCHEMA = "rdt-connect-alpha-offline-v3"
BUNDLE_VERSION = "alpha-testing-current"

OOM_TRANSFORM = "rdt-connect-offline-easywhisper-v3-native-oom-bridge-v1"
REMOTE_ORIGIN_TRANSFORM = "rdt-connect-offline-easywhisper-remote-origin-v3"
WORKER_TRANSFORM = "rdt-offline-runtime-worker-v1"

MUTABLE_MANIFEST_FIELDS = {
    "files",
    "file_count",
    "transformed_files",
    "offline_runtime",
}


def fail(message):
    raise SystemExit("RDT Voice Dev13/R99 resource generation FAILED: " + message)


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run(command, *, cwd, env=None):
    print("+", " ".join(str(item) for item in command), flush=True)
    subprocess.run(command, cwd=cwd, env=env, check=True)


def safe_relative(value):
    if not isinstance(value, str) or not value or "\\" in value:
        fail("invalid POSIX relative path in manifest: " + repr(value))
    relative = pathlib.PurePosixPath(value)
    if (
        relative.is_absolute()
        or not relative.parts
        or any(part in ("", ".", "..") for part in relative.parts)
        or re.match(r"^[A-Za-z]:", value)
    ):
        fail("unsafe relative path in manifest: " + repr(value))
    return relative


def reject_symlinks(directory, label):
    if directory.is_symlink() or not directory.is_dir():
        fail(f"{label} directory is missing or unsafe: {directory}")
    for item in directory.rglob("*"):
        if item.is_symlink():
            fail(f"{label} contains a symlink: {item.relative_to(directory)}")


def inventory(directory):
    result = {}
    for path in sorted(directory.rglob("*")):
        if path.is_file() and path.name != ".DS_Store":
            result[path.relative_to(directory).as_posix()] = sha256(path)
    return result


def copy_repository_assets(root_assets, destination):
    """Copy shared assets without embedding the Windows-only product badge."""
    windows_badges = (root_assets / "badges").resolve()

    def ignore_windows_badge(directory, names):
        current = pathlib.Path(directory)
        if current.resolve() == windows_badges and "windows.svg" in names:
            return ["windows.svg"]
        return []

    shutil.copytree(
        root_assets,
        destination,
        dirs_exist_ok=True,
        ignore=ignore_windows_badge,
    )


def copy_file_verified(source, destination, expected, label):
    if source.is_symlink() or not source.is_file():
        fail(f"{label} is missing or is a symlink: {source}")
    actual = sha256(source)
    if actual != expected:
        fail(f"{label} SHA-256 mismatch: {source}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    if sha256(destination) != expected:
        fail(f"{label} copy SHA-256 mismatch: {destination}")


def source_inventory_fingerprint(alpha):
    payload = "".join(
        f"{name}\0{alpha[name]}\n" for name in sorted(alpha)
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def validate_source_provenance(manifest, source, connect):
    provenance_path = connect / "vendor/rdt-voice-embedded-source.provenance.json"
    if provenance_path.is_symlink() or not provenance_path.is_file():
        fail("embedded RDT Voice source provenance is missing or unsafe")

    try:
        provenance = json.loads(provenance_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        fail("embedded RDT Voice source provenance is unreadable: " + str(exc))

    if provenance.get("schema") != "rdt-voice-embedded-source-provenance-v1":
        fail("unsupported embedded RDT Voice source provenance schema")
    if provenance.get("source_repository") != "RolanDorisTech/rdt-voice":
        fail("embedded RDT Voice source repository mismatch")

    for key in ("source_commit", "source_site_tree"):
        value = provenance.get(key)
        if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{40,64}", value):
            fail("invalid embedded RDT Voice provenance " + key)

    expected_snapshot = "rdt_connect/vendor/rdt-voice-embedded-source"
    if provenance.get("snapshot_path") != expected_snapshot:
        fail("embedded RDT Voice snapshot path mismatch")

    alpha = manifest.get("alpha_source_files")
    if not isinstance(alpha, dict):
        fail("R99 manifest source inventory is missing")

    locale_count = sum(
        name.startswith("locales/") and name.lower().endswith(".json")
        for name in alpha
    )
    expected = {
        "source_build_label": manifest.get("source_build_label"),
        "product_version": manifest.get("product_version"),
        "file_count": len(alpha),
        "locale_file_count": locale_count,
        "source_inventory_sha256": source_inventory_fingerprint(alpha),
    }
    for key, value in expected.items():
        if provenance.get(key) != value:
            fail(f"embedded RDT Voice source provenance {key} mismatch")

    if source.is_symlink() or not source.is_dir():
        fail("embedded RDT Voice source snapshot is missing or unsafe")


def validate_source_manifest(manifest, source):
    expected_identity = {
        "manifest_schema": MANIFEST_SCHEMA,
        "bundle_version": BUNDLE_VERSION,
    }
    for key, expected in expected_identity.items():
        if manifest.get(key) != expected:
            fail(f"R99 manifest {key} mismatch: {manifest.get(key)!r}")

    product_version = manifest.get("product_version")
    if not isinstance(product_version, str) or not re.fullmatch(
        r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?",
        product_version,
    ):
        fail("R99 manifest product_version is missing or invalid")

    source_build_label = manifest.get("source_build_label")
    if not isinstance(source_build_label, str) or not source_build_label.strip():
        fail("R99 manifest source_build_label must be a non-empty string")

    alpha = manifest.get("alpha_source_files")
    support = manifest.get("connect_support_files")
    if not isinstance(alpha, dict) or not alpha:
        fail("R99 manifest Alpha source fingerprints are missing")
    if not isinstance(support, dict) or not support:
        fail("R99 manifest Connect support fingerprints are missing")

    recorded_files = manifest.get("files")
    if (
        not isinstance(recorded_files, dict)
        or not recorded_files
        or manifest.get("file_count") != len(recorded_files)
    ):
        fail("R99 manifest final file count does not match its recorded inventory")
    if manifest.get("connect_support_file_count") != len(support):
        fail("R99 manifest Connect support count does not match its records")

    reject_symlinks(source, "R99 source")

    expected_paths = set()
    locale_count = 0
    for name, digest in alpha.items():
        relative = safe_relative(name)
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            fail("invalid Alpha source SHA-256 record: " + name)
        source_file = source.joinpath(*relative.parts)
        if source_file.is_symlink() or not source_file.is_file():
            fail("R99 source file missing or unsafe: " + name)
        if sha256(source_file) != digest:
            fail("R99 source SHA-256 mismatch: " + name)
        expected_paths.add(relative.as_posix())
        if name.startswith("locales/") and name.lower().endswith(".json"):
            locale_count += 1

    actual_paths = set(inventory(source))
    if actual_paths != expected_paths:
        missing = sorted(expected_paths - actual_paths)
        extra = sorted(actual_paths - expected_paths)
        fail(
            "R99 source inventory mismatch; "
            f"missing={missing[:5]}, extra={extra[:5]}"
        )
    if manifest.get("alpha_locale_file_count") != locale_count:
        fail(
            "R99 manifest locale count does not match its source inventory: "
            f"manifest={manifest.get('alpha_locale_file_count')!r}, actual={locale_count}"
        )

    for name, digest in support.items():
        relative = safe_relative(name)
        if not relative.parts or relative.parts[0] != "assets":
            fail("Connect support asset must be under assets/: " + name)
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            fail("invalid Connect support SHA-256 record: " + name)

    return alpha, support, locale_count


def validate_generated_manifest(expected, generated, web):
    if set(generated) != set(expected):
        fail("generated manifest key set differs from the pinned R99 manifest")

    expected_immutable = {
        key: value for key, value in expected.items()
        if key not in MUTABLE_MANIFEST_FIELDS
    }
    generated_immutable = {
        key: value for key, value in generated.items()
        if key not in MUTABLE_MANIFEST_FIELDS
    }
    if generated_immutable != expected_immutable:
        fail("generated manifest immutable fields differ from the pinned R99 manifest")

    expected_files = expected.get("files")
    if not isinstance(expected_files, dict) or not expected_files:
        fail("pinned R99 manifest final file inventory is missing")
    expected_file_count = len(expected_files)
    if expected.get("file_count") != expected_file_count:
        fail("pinned R99 manifest file count does not match its inventory")
    if generated.get("file_count") != expected_file_count:
        fail(
            "generated R99 manifest file count does not match the pinned inventory: "
            f"expected={expected_file_count}, actual={generated.get('file_count')!r}"
        )

    transformed = generated.get("transformed_files")
    if not isinstance(transformed, dict) or set(transformed) != {"index.html", "worker.js"}:
        fail("generated transform inventory must contain index.html and worker.js only")

    index_record = transformed["index.html"]
    if (
        not isinstance(index_record, dict)
        or set(index_record) != {"source_sha256", "staged_sha256", "transforms"}
        or index_record.get("transforms") != [OOM_TRANSFORM, REMOTE_ORIGIN_TRANSFORM]
    ):
        fail("generated index transform metadata or order is invalid")

    worker_record = transformed["worker.js"]
    if (
        not isinstance(worker_record, dict)
        or set(worker_record) != {"transform", "source_sha256", "staged_sha256"}
        or worker_record.get("transform") != WORKER_TRANSFORM
    ):
        fail("generated worker transform metadata is invalid")

    actual_files = inventory(web)
    recorded_files = generated.get("files")
    if not isinstance(recorded_files, dict) or len(recorded_files) != expected_file_count:
        fail("generated files map count does not match the pinned inventory")
    if set(recorded_files) != set(expected_files):
        fail("generated files map paths differ from the pinned inventory")
    if len(actual_files) != expected_file_count:
        fail(
            "generated web tree file count does not match the pinned inventory: "
            f"expected={expected_file_count}, actual={len(actual_files)}"
        )
    if actual_files != recorded_files:
        missing = sorted(set(recorded_files) - set(actual_files))
        extra = sorted(set(actual_files) - set(recorded_files))
        mismatched = sorted(
            name for name in set(actual_files) & set(recorded_files)
            if actual_files[name] != recorded_files[name]
        )
        fail(
            "generated web inventory/hash mismatch; "
            f"missing={missing[:5]}, extra={extra[:5]}, mismatched={mismatched[:5]}"
        )

    return actual_files


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--repo-root",
        type=pathlib.Path,
        default=pathlib.Path(__file__).resolve().parents[2],
    )
    parser.add_argument("--source-root", type=pathlib.Path)
    args = parser.parse_args()

    repo = args.repo_root.resolve()
    connect = repo / "rdt_connect"
    resources = connect / "src-tauri/resources"

    source_candidate = (
        args.source_root
        if args.source_root is not None
        else connect / "vendor/rdt-voice-embedded-source"
    )
    if source_candidate.is_symlink():
        fail("RDT Voice source root must not be a symlink: " + str(source_candidate))
    source = source_candidate.resolve()

    expected_manifest_path = resources / "rdt_voice_web_manifest.json"
    preparer = connect / "scripts/prepare-offline-runtime.py"
    verifier = connect / "scripts/verify-alpha-r99-staging.py"
    checker = connect / "scripts/check-embedded-rdt-voice.mjs"
    preflight = connect / "scripts/prepare-embedded-rdt-voice.mjs"

    for required in (
        expected_manifest_path,
        connect / "vendor/rdt-voice-embedded-source.provenance.json",
        preparer,
        verifier,
        checker,
        preflight,
    ):
        if required.is_symlink() or not required.is_file():
            fail("required input is missing or unsafe: " + str(required))

    if not resources.is_dir() or resources.is_symlink():
        fail("Tauri resource directory is missing or unsafe: " + str(resources))
    if not source.is_dir():
        fail("required Dev13/R99 source directory is missing: " + str(source))

    expected_manifest = json.loads(expected_manifest_path.read_text(encoding="utf-8"))
    validate_source_provenance(expected_manifest, source, connect)
    alpha, support, locale_count = validate_source_manifest(expected_manifest, source)

    root_assets = repo / "assets"
    reject_symlinks(root_assets, "repository Connect assets")

    work = pathlib.Path(
        tempfile.mkdtemp(prefix=".rdt-r99-resource-stage-", dir=resources)
    )
    try:
        web = work / "rdt_voice_web"
        web.mkdir()
        notices = work / "notices"
        notices.mkdir()
        staged_manifest = work / "rdt_voice_web_manifest.json"
        shutil.copy2(expected_manifest_path, staged_manifest)

        # Established packager order: repository assets, Alpha source, support assets.
        copy_repository_assets(root_assets, web / "assets")

        for name in alpha:
            relative = safe_relative(name)
            source_file = source.joinpath(*relative.parts)
            destination = web.joinpath(*relative.parts)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_file, destination)
            if sha256(destination) != alpha[name]:
                fail("copied R99 source hash mismatch: " + name)

        for name, expected_hash in support.items():
            relative = safe_relative(name)
            source_asset = root_assets.joinpath(*relative.parts[1:])
            target_asset = web.joinpath(*relative.parts)
            copy_file_verified(
                source_asset,
                target_asset,
                expected_hash,
                "Connect support asset",
            )

        reject_symlinks(web, "staged web tree")
        print(f"PASS: {len(alpha)} Dev13/R99 Alpha files hash-verified")
        print(f"PASS: {locale_count} R99 locale JSON files pinned")
        print(f"PASS: {len(support)} Connect support assets hash-verified")

        run(
            [
                sys.executable,
                str(preparer),
                "--repo-root", str(repo),
                "--web-root", str(web),
                "--notices", str(notices),
            ],
            cwd=repo,
        )
        run(
            [
                sys.executable,
                str(verifier),
                str(source),
                str(web),
                str(web / "assets"),
                str(expected_manifest["bundle_version"]),
                str(staged_manifest),
            ],
            cwd=repo,
        )

        generated_manifest = json.loads(staged_manifest.read_text(encoding="utf-8"))
        validate_generated_manifest(expected_manifest, generated_manifest, web)

        notice_source = notices / "rdt-offline-runtime"
        notice_manifest = notice_source / "bundle-runtime-manifest.json"
        if not notice_manifest.is_file() or notice_manifest.is_symlink():
            fail("generated offline-runtime third-party notices are incomplete")

        staged_env = os.environ.copy()
        staged_env["RDT_EMBEDDED_WEB_ROOT"] = str(web)
        staged_env["RDT_EMBEDDED_WEB_MANIFEST"] = str(staged_manifest)
        staged_env["RDT_VOICE_WEB_SOURCE"] = str(source)
        run(["node", str(checker)], cwd=connect, env=staged_env)

        staged_notices = work / "shared-third-party-notices"
        staged_notices.mkdir()
        shutil.copytree(notice_source, staged_notices / "rdt-offline-runtime")

        opencc_source = repo / "licenses/third-party/opencc-js"
        reject_symlinks(opencc_source, "OpenCC-JS notices")
        shutil.copytree(opencc_source, staged_notices / "opencc-js")

        build_notices = """# RDT Connect shared build notices

The embedded RDT Voice frontend is generated from the provenance-verified vendored rdt-voice-embedded-source/ snapshot.
Repository-root Connect assets and hash-pinned support assets are included.
OpenCC-JS license materials are included in opencc-js/.
Offline runtime notices are included in rdt-offline-runtime/.
Platform-specific backend and worker notices are collected separately by each native build.
"""
        (staged_notices / "BUILD-NOTICES.md").write_text(
            build_notices, encoding="utf-8"
        )

        required_shared_notices = (
            staged_notices / "BUILD-NOTICES.md",
            staged_notices / "opencc-js/LICENSE",
            staged_notices / "opencc-js/NOTICE.md",
            staged_notices / "rdt-offline-runtime/bundle-runtime-manifest.json",
        )
        for required in required_shared_notices:
            if required.is_symlink() or not required.is_file() or required.stat().st_size == 0:
                fail(f"generated shared notice file is missing or empty: {required}")

        targets = (
            (web, resources / "rdt_voice_web", work / "previous-web"),
            (
                staged_manifest,
                expected_manifest_path,
                work / "previous-manifest",
            ),
            (
                staged_notices / "rdt-offline-runtime",
                resources / "third_party_notices/rdt-offline-runtime",
                work / "previous-notices",
            ),
            (
                staged_notices / "opencc-js",
                resources / "third_party_notices/opencc-js",
                work / "previous-opencc-notices",
            ),
            (
                staged_notices / "BUILD-NOTICES.md",
                resources / "third_party_notices/BUILD-NOTICES.md",
                work / "previous-build-notices",
            ),
        )

        changed = []
        try:
            for staged, target, backup in targets:
                if target.is_symlink():
                    fail(f"refusing to replace symlink target: {target}")
                target.parent.mkdir(parents=True, exist_ok=True)
                existed = target.exists()
                if existed:
                    os.replace(target, backup)
                try:
                    os.replace(staged, target)
                except BaseException:
                    if existed and backup.exists():
                        os.replace(backup, target)
                    raise
                changed.append((target, backup, existed))

            post_env = os.environ.copy()
            # Final check validates the tracked vendor snapshot.
            post_env.pop("RDT_VOICE_WEB_SOURCE", None)
            run(["node", str(checker)], cwd=connect, env=post_env)
            run(["node", str(preflight)], cwd=connect, env=post_env)

        except BaseException:
            for target, backup, existed in reversed(changed):
                if target.is_dir() and not target.is_symlink():
                    shutil.rmtree(target)
                elif target.exists() or target.is_symlink():
                    target.unlink()
                if existed and backup.exists():
                    os.replace(backup, target)
            raise

        print(f"PASS: generated and installed {len(expected_manifest.get('files', {}))} embedded Dev13/R99 files")
        print("PASS: generated manifest promoted with the web tree in the same transaction")
        print("PASS: OpenCC-JS, offline runtime and shared build notices installed")
        print("PASS: checker and preflight passed after transactional promotion")

    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
