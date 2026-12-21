#!/usr/bin/env python3
"""Fail-closed provenance checks for the RDT Connect macOS backend resource."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import re
import shutil
import stat
import subprocess
import sys
import tempfile

MANIFEST = "rdt_connect_backend_provenance.json"
SCHEMA = 1

def sha256(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()

def normalized(path: pathlib.Path) -> pathlib.Path:
    return path.expanduser().resolve(strict=True)

def inventory(root: pathlib.Path) -> list[dict]:
    result = []
    for base, dirs, files in os.walk(root, followlinks=False):
        current = pathlib.Path(base)
        for name in list(dirs):
            if name == ".DS_Store":
                dirs.remove(name)
                continue
            path = current / name
            if path.is_symlink():
                dirs.remove(name)
                result.append({
                    "path": path.relative_to(root).as_posix(),
                    "type": "symlink",
                    "target": os.readlink(path),
                })
        for name in files:
            if name == ".DS_Store":
                continue
            path = current / name
            relative = path.relative_to(root).as_posix()
            if relative == MANIFEST:
                continue
            if path.is_symlink():
                result.append({
                    "path": relative,
                    "type": "symlink",
                    "target": os.readlink(path),
                })
            elif path.is_file():
                metadata = path.stat()
                result.append({
                    "path": relative,
                    "type": "file",
                    "bytes": metadata.st_size,
                    "sha256": sha256(path),
                    "mode": stat.S_IMODE(metadata.st_mode),
                })
            else:
                raise RuntimeError(f"Unsupported backend resource entry: {relative}")
    return sorted(result, key=lambda item: item["path"])
def transformed_hash(source: pathlib.Path, patcher: pathlib.Path) -> str:
    with tempfile.TemporaryDirectory(prefix="rdt-backend-provenance-") as temp:
        output = pathlib.Path(temp) / "server.py"
        subprocess.run(
            [sys.executable, str(patcher), str(source), str(output)],
            check=True,
        )
        if not output.is_file():
            raise RuntimeError("Connect patcher completed without producing server.py")
        return sha256(output)

def inputs(args):
    source = normalized(args.source)
    patcher = normalized(args.patcher)
    resource = normalized(args.resource_dir)
    executable = resource / "rdt_voice_backend"
    if not source.is_file() or not patcher.is_file():
        raise RuntimeError("Backend source or patcher is not a regular file")
    if not executable.is_file() or not os.access(executable, os.X_OK):
        raise RuntimeError("Frozen rdt_voice_backend is missing or not executable")
    return source, patcher, resource, executable

def create(args):
    source, patcher, resource, executable = inputs(args)
    staged = normalized(args.staged)
    if not staged.is_file():
        raise RuntimeError("Staged server.py is missing")
    expected_stage_hash = transformed_hash(source, patcher)
    actual_stage_hash = sha256(staged)
    if actual_stage_hash != expected_stage_hash:
        raise RuntimeError(
            "Staged server.py does not match a fresh transformation of the selected source"
        )

    build_id = os.environ.get("RDT_BUILD_ID")
    if not build_id:
        raise RuntimeError("RDT_BUILD_ID is required to create backend provenance")
    data = {
        "schema_version": SCHEMA,
        "product": "RDT Connect",
        "build_id": build_id,
        "source_path": str(source),
        "source_sha256": sha256(source),
        "patcher_path": str(patcher),
        "patcher_sha256": sha256(patcher),
        "staged_server_sha256": actual_stage_hash,
        "backend_executable": "rdt_voice_backend",
        "backend_executable_bytes": executable.stat().st_size,
        "backend_executable_sha256": sha256(executable),
        "resource_files": inventory(resource),
    }
    destination = resource / MANIFEST
    temporary = resource / f".{MANIFEST}.{os.getpid()}.tmp"
    payload = json.dumps(data, indent=2, sort_keys=True) + "\n"
    fd = os.open(str(temporary), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, destination)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass
    print("PASS: Connect backend provenance manifest created.")
    print("Source SHA-256:", data["source_sha256"])
    print("Patcher SHA-256:", data["patcher_sha256"])
    print("Staged server.py SHA-256:", data["staged_server_sha256"])
    print("Frozen backend SHA-256:", data["backend_executable_sha256"])
    print("Inventoried backend resource entries:", len(data["resource_files"]))
    print("Manifest:", destination)

def validate_manifest(args, enforce_build_identity=True):
    source, patcher, resource, executable = inputs(args)
    manifest_path = resource / MANIFEST
    if not manifest_path.is_file() or manifest_path.is_symlink():
        raise RuntimeError(f"Backend provenance manifest missing or unsafe: {manifest_path}")
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA:
        raise RuntimeError("Unsupported or invalid backend provenance manifest")

    recorded_build_id = data.get("build_id")
    if enforce_build_identity:
        expected_build_id = os.environ.get("RDT_BUILD_ID")
        if not expected_build_id or recorded_build_id != expected_build_id:
            raise RuntimeError("Backend provenance build identity is missing or mismatched")
    elif not isinstance(recorded_build_id, str) or not re.fullmatch(
        r"1[A-KM-Z][0-9]{2}", recorded_build_id
    ):
        raise RuntimeError("Backend provenance contains an invalid prior macOS build identity")

    checks = {
        "source_path": str(source),
        "source_sha256": sha256(source),
        "patcher_path": str(patcher),
        "patcher_sha256": sha256(patcher),
        "backend_executable": "rdt_voice_backend",
        "backend_executable_bytes": executable.stat().st_size,
        "backend_executable_sha256": sha256(executable),
    }
    for key, expected in checks.items():
        if data.get(key) != expected:
            raise RuntimeError(f"Backend provenance mismatch: {key}")

    current_stage_hash = transformed_hash(source, patcher)
    if data.get("staged_server_sha256") != current_stage_hash:
        raise RuntimeError(
            "Current source/patcher transformation differs from packaged staged server.py"
        )

    expected_files = data.get("resource_files")
    if not isinstance(expected_files, list):
        raise RuntimeError("Backend resource inventory missing from provenance manifest")
    # Ignore only Finder metadata in legacy manifests. All other entries remain strict.
    expected_files = [
        item for item in expected_files
        if not (
            isinstance(item, dict)
            and pathlib.PurePosixPath(str(item.get("path", ""))).name == ".DS_Store"
        )
    ]
    actual_files = inventory(resource)
    if actual_files != expected_files:
        expected_map = {
            item.get("path"): item for item in expected_files if isinstance(item, dict)
        }
        actual_map = {item.get("path"): item for item in actual_files}
        changed = sorted(
            name for name in set(expected_map) | set(actual_map)
            if expected_map.get(name) != actual_map.get(name)
        )
        raise RuntimeError(
            "Packaged backend resource inventory differs from its manifest: "
            + ", ".join(changed[:12])
        )
    return data, manifest_path, checks, current_stage_hash, actual_files
def verify(args):
    data, manifest_path, checks, current_stage_hash, actual_files = validate_manifest(args)
    print("PASS: backend provenance verified.")
    print("Source:", data["source_path"])
    print("Source SHA-256:", checks["source_sha256"])
    print("Staged server.py SHA-256:", current_stage_hash)
    print("Backend executable SHA-256:", checks["backend_executable_sha256"])
    print("Verified resource entries:", len(actual_files))
    print("Manifest:", manifest_path)



APP_COPY_TRANSFORMS = {
    "_internal/Python",
    "_internal/Python.framework/Python",
    "_internal/Python.framework/Resources",
    "_internal/Python.framework/Versions/Current",
    "_internal/libmlx.dylib",
    "_internal/mlx/lib/libmlx.dylib",
    "_internal/libjaccl.dylib",
    "_internal/mlx/lib/libjaccl.dylib",
}


def _app_entry_map(entries, label):
    result = {}
    for item in entries:
        if not isinstance(item, dict):
            raise RuntimeError(f"{label} inventory contains a malformed entry")
        relative = item.get("path")
        if not isinstance(relative, str) or not relative:
            raise RuntimeError(f"{label} inventory contains an invalid path")
        parsed = pathlib.PurePosixPath(relative)
        if parsed.is_absolute() or ".." in parsed.parts:
            raise RuntimeError(f"{label} inventory contains an unsafe path: {relative}")
        if relative in result:
            raise RuntimeError(f"{label} inventory contains a duplicate path: {relative}")
        result[relative] = item
    return result


def _app_directory_inventory(root):
    result = set()
    for base, dirs, _ in os.walk(root, followlinks=False):
        current = pathlib.Path(base)
        for name in list(dirs):
            if name == ".DS_Store":
                dirs.remove(name)
                continue
            path = current / name
            if path.is_symlink():
                dirs.remove(name)
                continue
            result.add(path.relative_to(root).as_posix())
    return result


def _app_file_signature(item):
    if not isinstance(item, dict) or item.get("type") != "file":
        raise RuntimeError("Expected a regular file in the app-copy inventory")
    return item.get("bytes"), item.get("sha256"), item.get("mode")


def _app_require_real_file(root, relative, label):
    path = root / relative
    if path.is_symlink() or not path.is_file():
        raise RuntimeError(f"{label} is missing or is not a regular file: {relative}")
    return path


def _app_require_real_directory(root, relative, label):
    path = root / relative
    if path.is_symlink() or not path.is_dir():
        raise RuntimeError(f"{label} is missing or is not a real directory: {relative}")
    resolved = path.resolve(strict=True)
    if not resolved.is_relative_to(root):
        raise RuntimeError(f"{label} resolves outside its resource root: {relative}")
    return path


def _app_verify_symlink(root, relative, raw_target, canonical, label):
    path = root / relative
    if not path.is_symlink():
        raise RuntimeError(f"{label} is not a symlink: {relative}")
    actual_target = os.readlink(path)
    if actual_target != raw_target:
        raise RuntimeError(
            f"{label} has an unexpected symlink target: {relative} -> {actual_target}"
        )
    resolved = path.resolve(strict=True)
    expected = (root / canonical).resolve(strict=True)
    if not resolved.is_relative_to(root) or resolved != expected:
        raise RuntimeError(f"{label} does not resolve to its approved target: {relative}")
    return path


def _app_manifest_entries(data):
    entries = data.get("resource_files")
    if not isinstance(entries, list):
        raise RuntimeError("Backend resource inventory missing from source manifest")
    return [
        item for item in entries
        if not (
            isinstance(item, dict)
            and pathlib.PurePosixPath(str(item.get("path", ""))).name == ".DS_Store"
        )
    ]


def _verify_python_materialization(
    source_root, app_root, source_map, app_map, alias, raw_target, canonical
):
    source_record = source_map.get(alias)
    if source_record != {"path": alias, "type": "symlink", "target": raw_target}:
        raise RuntimeError(f"Source manifest does not contain the expected Python link: {alias}")

    _app_verify_symlink(
        source_root, alias, raw_target, canonical, "Source Python alias"
    )
    source_target = _app_require_real_file(
        source_root, canonical, "Canonical source Python runtime"
    )
    app_target = _app_require_real_file(
        app_root, canonical, "Canonical app Python runtime"
    )
    target_record = source_map.get(canonical)
    if target_record is None or target_record.get("type") != "file":
        raise RuntimeError(f"Source manifest does not inventory the canonical Python file: {canonical}")

    target_signature = _app_file_signature(target_record)
    source_stat = source_target.stat()
    if (
        source_stat.st_size != target_signature[0]
        or sha256(source_target) != target_signature[1]
        or stat.S_IMODE(source_stat.st_mode) != target_signature[2]
    ):
        raise RuntimeError(f"Canonical source Python file differs from its manifest: {canonical}")

    app_target_record = app_map.get(canonical)
    if app_target_record != target_record:
        raise RuntimeError(f"Canonical app Python file differs from source: {canonical}")

    alias_path = app_root / alias
    if alias_path.is_symlink() or not alias_path.is_file():
        raise RuntimeError(f"Tauri did not materialize the Python alias as a regular file: {alias}")
    alias_record = app_map.get(alias)
    if alias_record is None or _app_file_signature(alias_record) != target_signature:
        raise RuntimeError(f"Materialized Python alias differs from the canonical runtime: {alias}")

    app_stat = app_target.stat()
    if (
        app_stat.st_size != target_signature[0]
        or sha256(app_target) != target_signature[1]
        or stat.S_IMODE(app_stat.st_mode) != target_signature[2]
    ):
        raise RuntimeError(f"Canonical app Python file differs from source: {canonical}")


def _verify_python_directory_alias(
    source_root, app_root, source_map, alias, raw_target, canonical
):
    expected = {"path": alias, "type": "symlink", "target": raw_target}
    if source_map.get(alias) != expected:
        raise RuntimeError(f"Source manifest does not contain the expected Python directory link: {alias}")
    _app_verify_symlink(
        source_root, alias, raw_target, canonical, "Source Python directory alias"
    )
    _app_require_real_directory(
        source_root, canonical, "Canonical source Python directory"
    )
    alias_path = app_root / alias
    if alias_path.exists() or alias_path.is_symlink():
        raise RuntimeError(f"Tauri app unexpectedly retained the Python directory alias: {alias}")
    _app_require_real_directory(
        app_root, canonical, "Canonical app Python directory"
    )


def _verify_mlx_dylib(
    source_root, app_root, source_map, app_map,
    top_alias, nested_path, source_target, app_target
):
    expected_link = {
        "path": top_alias,
        "type": "symlink",
        "target": source_target,
    }
    if source_map.get(top_alias) != expected_link:
        raise RuntimeError(f"Source manifest has an unexpected MLX dylib alias: {top_alias}")

    _app_verify_symlink(
        source_root, top_alias, source_target, nested_path, "Source MLX dylib alias"
    )
    source_file = _app_require_real_file(
        source_root, nested_path, "Canonical source MLX dylib"
    )
    source_record = source_map.get(nested_path)
    if source_record is None or source_record.get("type") != "file":
        raise RuntimeError(f"Source manifest does not inventory the MLX dylib: {nested_path}")

    source_stat = source_file.stat()
    if (
        source_stat.st_size != source_record["bytes"]
        or sha256(source_file) != source_record["sha256"]
        or stat.S_IMODE(source_stat.st_mode) != source_record["mode"]
    ):
        raise RuntimeError(f"Canonical source MLX dylib differs from its manifest: {nested_path}")

    app_file = _app_require_real_file(
        app_root, top_alias, "Materialized app MLX dylib"
    )
    app_record = app_map.get(top_alias)
    if app_record is None or _app_file_signature(app_record) != _app_file_signature(source_record):
        raise RuntimeError(f"Materialized app MLX dylib differs from source: {top_alias}")

    app_link = app_map.get(nested_path)
    expected_app_link = {
        "path": nested_path,
        "type": "symlink",
        "target": app_target,
    }
    if app_link != expected_app_link:
        raise RuntimeError(f"App MLX dylib has an unexpected nested alias: {nested_path}")
    _app_verify_symlink(
        app_root, nested_path, app_target, top_alias, "App MLX dylib alias"
    )

    app_stat = app_file.stat()
    if (
        app_stat.st_size != source_record["bytes"]
        or sha256(app_file) != source_record["sha256"]
        or stat.S_IMODE(app_stat.st_mode) != source_record["mode"]
    ):
        raise RuntimeError(f"Materialized app MLX dylib bytes differ from source: {top_alias}")


def _verify_metallib_layout(source_root, app_root, source_map, app_map):
    canonical = "_internal/mlx/mlx.metallib"
    aliases = {
        "_internal/mlx.metallib": "mlx/mlx.metallib",
        "_internal/mlx/lib/mlx.metallib": "../mlx.metallib",
    }
    expected_paths = {canonical, *aliases}
    source_paths = {
        path for path in source_map
        if pathlib.PurePosixPath(path).name == "mlx.metallib"
    }
    app_paths = {
        path for path in app_map
        if pathlib.PurePosixPath(path).name == "mlx.metallib"
    }
    if source_paths != expected_paths or app_paths != expected_paths:
        raise RuntimeError("MLX metallib inventory does not contain exactly the canonical file and two aliases")

    canonical_record = source_map.get(canonical)
    if canonical_record is None or canonical_record.get("type") != "file":
        raise RuntimeError("Source manifest does not inventory the canonical MLX metallib")
    for root, label in ((source_root, "Source"), (app_root, "App")):
        _app_require_real_file(root, canonical, f"{label} canonical MLX metallib")
        for relative, target in aliases.items():
            _app_verify_symlink(
                root, relative, target, canonical, f"{label} MLX metallib alias"
            )
    if app_map.get(canonical) != canonical_record:
        raise RuntimeError("App canonical MLX metallib differs from source manifest")
    for relative in aliases:
        if app_map.get(relative) != source_map.get(relative):
            raise RuntimeError(f"App MLX metallib alias differs from source: {relative}")


def verify_app_copy(args):
    source_args = argparse.Namespace(
        resource_dir=args.source_resource_dir,
        source=args.source,
        patcher=args.patcher,
    )
    data, source_manifest, checks, current_stage_hash, source_inventory = (
        validate_manifest(source_args)
    )
    source_root = normalized(args.source_resource_dir)
    app_root = normalized(args.resource_dir)

    if (
        source_root == app_root
        or source_root in app_root.parents
        or app_root in source_root.parents
    ):
        raise RuntimeError("Source and app-copy resource roots must be separate directories")

    app_manifest = app_root / MANIFEST
    if not app_manifest.is_file() or app_manifest.is_symlink():
        raise RuntimeError("App-copy provenance manifest is missing or unsafe")
    if app_manifest.read_bytes() != source_manifest.read_bytes():
        raise RuntimeError("App-copy provenance manifest is not byte-identical to the verified source manifest")

    app_executable = app_root / "rdt_voice_backend"
    if (
        app_executable.is_symlink()
        or not app_executable.is_file()
        or not os.access(app_executable, os.X_OK)
    ):
        raise RuntimeError("App-copy frozen backend is missing or not executable")

    source_map = _app_entry_map(source_inventory, "Source")
    app_inventory = inventory(app_root)
    app_map = _app_entry_map(app_inventory, "App")

    if not APP_COPY_TRANSFORMS.issubset(source_map):
        missing = sorted(APP_COPY_TRANSFORMS - set(source_map))
        raise RuntimeError(
            "Source manifest lacks required transformation entries: " + ", ".join(missing)
        )

    ordinary_source = {
        path: item for path, item in source_map.items()
        if path not in APP_COPY_TRANSFORMS
    }
    ordinary_app = {
        path: item for path, item in app_map.items()
        if path not in APP_COPY_TRANSFORMS
    }
    if ordinary_app != ordinary_source:
        changed = sorted(
            path for path in set(ordinary_source) | set(ordinary_app)
            if ordinary_source.get(path) != ordinary_app.get(path)
        )
        raise RuntimeError(
            "App-copy resource inventory differs outside the explicit Tauri/MLX "
            "transformation allowlist: " + ", ".join(changed[:16])
        )

    if _app_directory_inventory(source_root) != _app_directory_inventory(app_root):
        raise RuntimeError("App-copy directory structure differs from the verified source")

    _verify_python_materialization(
        source_root, app_root, source_map, app_map,
        "_internal/Python",
        "Python.framework/Versions/3.14/Python",
        "_internal/Python.framework/Versions/3.14/Python",
    )
    _verify_python_materialization(
        source_root, app_root, source_map, app_map,
        "_internal/Python.framework/Python",
        "Versions/Current/Python",
        "_internal/Python.framework/Versions/3.14/Python",
    )
    _verify_python_directory_alias(
        source_root, app_root, source_map,
        "_internal/Python.framework/Resources",
        "Versions/Current/Resources",
        "_internal/Python.framework/Versions/3.14/Resources",
    )
    _verify_python_directory_alias(
        source_root, app_root, source_map,
        "_internal/Python.framework/Versions/Current",
        "3.14",
        "_internal/Python.framework/Versions/3.14",
    )

    _verify_mlx_dylib(
        source_root, app_root, source_map, app_map,
        "_internal/libmlx.dylib",
        "_internal/mlx/lib/libmlx.dylib",
        "mlx/lib/libmlx.dylib",
        "../../libmlx.dylib",
    )
    _verify_mlx_dylib(
        source_root, app_root, source_map, app_map,
        "_internal/libjaccl.dylib",
        "_internal/mlx/lib/libjaccl.dylib",
        "mlx/lib/libjaccl.dylib",
        "../../libjaccl.dylib",
    )
    _verify_metallib_layout(source_root, app_root, source_map, app_map)

    print("PASS: app-copy provenance verified against the immutable source manifest.")
    print("Source SHA-256:", checks["source_sha256"])
    print("Staged server.py SHA-256:", current_stage_hash)
    print("Backend executable SHA-256:", checks["backend_executable_sha256"])
    print("Verified source resource entries:", len(source_inventory))
    print("Verified app resource entries:", len(app_inventory))
    print("Explicitly verified Tauri/MLX transformations:", len(APP_COPY_TRANSFORMS))
    print("Source manifest:", source_manifest)
    print("App manifest:", app_manifest)



def rebind(args):
    current_build_id = os.environ.get("RDT_BUILD_ID")
    if not current_build_id or not re.fullmatch(r"1[A-KM-Z][0-9]{2}", current_build_id):
        raise RuntimeError("A valid current macOS RDT_BUILD_ID is required for provenance rebind")

    # Validate the previous identity, source, patcher, transformed server,
    # frozen executable and all nonvolatile runtime resources before rewriting.
    data, manifest_path, _, _, actual_files = validate_manifest(
        args, enforce_build_identity=False
    )
    previous_build_id = data["build_id"]
    previous_inventory = data.get("resource_files")
    normalized_inventory = previous_inventory != actual_files
    identity_changed = previous_build_id != current_build_id

    # Refresh only the validated inventory and the outer application build identity.
    data["resource_files"] = actual_files
    data["build_id"] = current_build_id

    if identity_changed or normalized_inventory:
        temporary = manifest_path.parent / f".{MANIFEST}.{os.getpid()}.tmp"
        fd = os.open(str(temporary), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(json.dumps(data, indent=2, sort_keys=True) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, manifest_path)
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass
        print("PASS: provenance normalized after complete integrity validation.")
        print("Previous build ID:", previous_build_id)
        print("Current build ID:", current_build_id)
        print("Finder metadata removed from inventory:", "yes" if normalized_inventory else "no")
    else:
        print("PASS: provenance already has the current identity and inventory.")

    verify(args)
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    for action in ("create", "verify", "rebind", "verify-app-copy"):
        command = sub.add_parser(action)
        command.add_argument("--resource-dir", required=True, type=pathlib.Path)
        command.add_argument("--source", required=True, type=pathlib.Path)
        command.add_argument("--patcher", required=True, type=pathlib.Path)
        if action == "create":
            command.add_argument("--staged", required=True, type=pathlib.Path)
        if action == "verify-app-copy":
            command.add_argument("--source-resource-dir", required=True, type=pathlib.Path)
    args = parser.parse_args()
    try:
        ({"create": create, "verify": verify, "rebind": rebind, "verify-app-copy": verify_app_copy}[args.action])(args)
    except Exception as exc:
        print(f"ERROR: backend provenance {args.action} failed: {exc}", file=sys.stderr)
        return 1
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
