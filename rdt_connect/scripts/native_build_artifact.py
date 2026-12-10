#!/usr/bin/env python3
"""Create and verify provenance manifests for RDT Connect native CI artifacts."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import platform
import re
import subprocess
import sys

SCHEMA = "rdt-connect-native-build-artifact"
SCHEMA_VERSION = 1

SOURCE_PATHS = (
    ".github/scripts",
    ".github/workflows/actions.lock",
    ".github/workflows/windows-port-check.yml",
    ".github/workflows/linux-port-check.yml",
    "rdt_connect",
    "backend",
    "site",
    "assets",
    "licenses",
)

LOCKFILE_PATHS = (
    "rdt_connect/src-tauri/Cargo.lock",
    "rdt_connect/package-lock.json",
    "rdt_connect/.nvmrc",
)


def _git(root: pathlib.Path, *arguments: str) -> bytes:
    completed = subprocess.run(
        ["git", *arguments],
        cwd=str(root),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if completed.returncode:
        detail = completed.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError("git command failed: " + detail)
    return completed.stdout


def _hash_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _hash_file(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_relative(value: str, label: str) -> pathlib.PurePosixPath:
    relative = pathlib.PurePosixPath(value)
    if (
        not value
        or relative.is_absolute()
        or ".." in relative.parts
        or "." in relative.parts
    ):
        raise ValueError("Unsafe " + label + " path: " + value)
    return relative


def _source_fingerprint(root: pathlib.Path) -> str:
    """Hash tracked source as actually present in the build workspace.

    This intentionally includes tracked working-tree modifications, such as
    platform version stamping, rather than hashing HEAD blobs alone.
    """
    raw = _git(
        root,
        "ls-files",
        "-s",
        "-z",
        "--",
        *SOURCE_PATHS,
    )

    entries = []
    for record in raw.split(bytes([0])):
        if not record:
            continue

        metadata, raw_path = record.split(bytes([9]), 1)
        fields = metadata.decode("ascii").split()
        if len(fields) != 3:
            raise RuntimeError("Unexpected git ls-files stage record.")

        mode, object_id, stage = fields
        if stage != "0":
            raise RuntimeError("Unmerged source index entry detected.")

        relative = _safe_relative(os.fsdecode(raw_path), "source")
        path = root.joinpath(*relative.parts)

        if mode == "160000":
            payload = object_id.encode("ascii")
            kind = "gitlink"
        elif mode == "120000":
            if path.is_symlink():
                payload = os.fsencode(os.readlink(path))
            elif path.is_file():
                payload = path.read_bytes()
            else:
                raise RuntimeError("Tracked symlink is missing: " + relative.as_posix())
            kind = "symlink"
        elif mode in ("100644", "100755"):
            if path.is_symlink() or not path.is_file():
                raise RuntimeError("Tracked source file is missing: " + relative.as_posix())
            payload = path.read_bytes()
            kind = "file"
        else:
            raise RuntimeError(
                "Unsupported tracked source mode "
                + mode
                + " for "
                + relative.as_posix()
            )

        entries.append(
            [
                relative.as_posix(),
                mode,
                kind,
                _hash_bytes(payload),
                len(payload),
            ]
        )

    if not entries:
        raise RuntimeError("No tracked source inputs found for provenance fingerprint.")

    entries.sort(key=lambda entry: entry[0])
    canonical = json.dumps(
        entries,
        ensure_ascii=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return _hash_bytes(canonical)


def _lockfile_fingerprints(root: pathlib.Path) -> dict:
    fingerprints = {}
    for relative in LOCKFILE_PATHS:
        path = root.joinpath(*pathlib.PurePosixPath(relative).parts)
        if path.is_symlink() or not path.is_file():
            raise RuntimeError("Required lockfile is missing: " + relative)
        fingerprints[relative] = _hash_file(path)
    return fingerprints


def _capture_command(name: str, command, shell: bool = False) -> str:
    completed = subprocess.run(
        command,
        shell=shell,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    value = completed.stdout.strip()
    if completed.returncode or not value:
        raise RuntimeError("Could not record toolchain version: " + name)
    return value


def _toolchain_versions() -> dict:
    versions = {
        "python": sys.version,
        "rustc": _capture_command("rustc", ["rustc", "--version", "--verbose"]),
        "cargo": _capture_command("cargo", ["cargo", "--version"]),
        "node": _capture_command("node", ["node", "--version"]),
    }

    if os.name == "nt":
        versions["npm"] = _capture_command(
            "npm",
            "npm.cmd --version",
            shell=True,
        )
    else:
        versions["npm"] = _capture_command("npm", ["npm", "--version"])

    return versions


def _rust_target_environment(
    expected_target: str,
    *,
    require_native_host: bool,
) -> dict:
    # Verify the installed Rust target and, for Linux, the native host triple.
    rustc_verbose = _capture_command(
        "rustc host triple",
        ["rustc", "--version", "--verbose"],
    )
    host = None
    for line in rustc_verbose.splitlines():
        if line.startswith("host:"):
            host = line.partition(":")[2].strip()
            break

    if not host:
        raise RuntimeError("rustc --version --verbose did not report a host triple.")

    installed_output = _capture_command(
        "installed Rust targets",
        ["rustup", "target", "list", "--installed"],
    )
    installed = sorted(
        {
            line.strip()
            for line in installed_output.splitlines()
            if line.strip()
        }
    )

    if expected_target not in installed:
        raise RuntimeError(
            "Required Rust target is not installed: " + expected_target
        )

    if require_native_host and host != expected_target:
        raise RuntimeError(
            "Native Rust host target mismatch: expected "
            + expected_target
            + ", runner rustc host is "
            + host
        )

    return {
        "rustc_host": host,
        "installed_targets": installed,
        "native_host_required": require_native_host,
    }


def _runner_identity() -> dict:
    return {
        "runner_os": os.environ.get("RUNNER_OS"),
        "runner_arch": os.environ.get("RUNNER_ARCH"),
        "image_os": os.environ.get("ImageOS"),
        "image_version": os.environ.get("ImageVersion"),
        "system": platform.system(),
        "release": platform.release(),
        "machine": platform.machine(),
    }


def _resolve_workspace_file(
    root: pathlib.Path,
    value: str,
    label: str,
) -> pathlib.Path:
    supplied = pathlib.Path(value)
    candidate = supplied if supplied.is_absolute() else root / supplied

    if candidate.is_symlink() or not candidate.is_file():
        raise ValueError(label + " is missing or is a symlink.")

    resolved = candidate.resolve(strict=True)
    try:
        resolved.relative_to(root)
    except ValueError as error:
        raise ValueError(label + " must be inside the repository workspace.") from error
    return resolved


def create_manifest(
    repo_root: pathlib.Path,
    artifact_value: str,
    metadata: dict,
) -> dict:
    root = repo_root.resolve(strict=True)

    required = (
        "platform",
        "architecture",
        "rust_target",
        "build_marker",
        "workflow_file",
    )
    for key in required:
        if not metadata.get(key):
            raise ValueError("Missing build metadata: " + key)

    if metadata["platform"] not in ("windows", "linux"):
        raise ValueError("Unsupported native build platform.")

    artifact = _resolve_workspace_file(root, artifact_value, "Build artifact")
    artifact_size = artifact.stat().st_size
    if artifact_size <= 0:
        raise ValueError("Build artifact is empty.")

    workflow_relative = _safe_relative(metadata["workflow_file"], "workflow")
    workflow = _resolve_workspace_file(
        root,
        workflow_relative.as_posix(),
        "Workflow file",
    )

    reuse_fields = (
        "reused_from_run_id",
        "reused_from_run_attempt",
        "reused_from_artifact_id",
        "reused_from_artifact_name",
        "reused_from_manifest_sha256",
        "reused_from_artifact_sha256",
    )
    supplied_reuse = {key: metadata.get(key) for key in reuse_fields if metadata.get(key)}
    if supplied_reuse and len(supplied_reuse) != len(reuse_fields):
        raise ValueError("Incomplete reused-artifact provenance lineage.")
    reuse = None
    if supplied_reuse:
        if not supplied_reuse["reused_from_run_id"].isdigit():
            raise ValueError("Invalid reused-from run ID.")
        if not supplied_reuse["reused_from_run_attempt"].isdigit():
            raise ValueError("Invalid reused-from run attempt.")
        if not supplied_reuse["reused_from_artifact_id"].isdigit():
            raise ValueError("Invalid reused-from artifact ID.")
        for key in ("reused_from_manifest_sha256", "reused_from_artifact_sha256"):
            if not re.fullmatch(r"[0-9a-f]{64}", supplied_reuse[key]):
                raise ValueError("Invalid SHA-256 in reused-artifact provenance lineage.")
        reuse = {
            "run_id": supplied_reuse["reused_from_run_id"],
            "run_attempt": supplied_reuse["reused_from_run_attempt"],
            "artifact_id": supplied_reuse["reused_from_artifact_id"],
            "artifact_name": supplied_reuse["reused_from_artifact_name"],
            "manifest_sha256": supplied_reuse["reused_from_manifest_sha256"],
            "artifact_sha256": supplied_reuse["reused_from_artifact_sha256"],
        }

    commit_sha = _git(root, "rev-parse", "HEAD").decode("ascii").strip()

    return {
        "schema": SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "build": {
            "platform": metadata["platform"],
            "architecture": metadata["architecture"],
            "rust_target": metadata["rust_target"],
            "build_marker": metadata["build_marker"],
            "kind": metadata.get(
                "kind",
                "native-compile-check-no-installer",
            ),
            "workflow_file": workflow_relative.as_posix(),
            "workflow_sha256": _hash_file(workflow),
        },
        "source": {
            "commit_sha": commit_sha,
            "github_sha": os.environ.get("GITHUB_SHA"),
            "source_fingerprint_sha256": _source_fingerprint(root),
            "fingerprint_paths": list(SOURCE_PATHS),
            "lockfiles": _lockfile_fingerprints(root),
        },
        "reuse": reuse,
        "run": {
            "run_id": os.environ.get("GITHUB_RUN_ID"),
            "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT"),
            "ref": os.environ.get("GITHUB_REF"),
            "workflow": os.environ.get("GITHUB_WORKFLOW"),
            "job": os.environ.get("GITHUB_JOB"),
        },
        "runner": _runner_identity(),
        "toolchain": _toolchain_versions(),
        "rust_target_environment": _rust_target_environment(
            metadata["rust_target"],
            require_native_host=metadata["platform"] == "linux",
        ),
        "artifacts": [
            {
                "path": artifact.relative_to(root).as_posix(),
                "size_bytes": artifact_size,
                "sha256": _hash_file(artifact),
            }
        ],
    }


def write_manifest(
    manifest: dict,
    output_value: str,
    repo_root: pathlib.Path,
) -> pathlib.Path:
    root = repo_root.resolve(strict=True)
    output_input = pathlib.Path(output_value)
    output = output_input if output_input.is_absolute() else root / output_input

    if output.is_symlink():
        raise ValueError("Manifest destination must not be a symlink.")

    output.parent.mkdir(parents=True, exist_ok=True)
    resolved_parent = output.parent.resolve(strict=True)
    try:
        resolved_parent.relative_to(root)
    except ValueError as error:
        raise ValueError("Manifest must be written inside the workspace.") from error

    output = resolved_parent / output.name
    temporary = output.with_name(output.name + ".tmp")
    payload = json.dumps(
        manifest,
        ensure_ascii=True,
        indent=2,
        sort_keys=True,
    ) + "\n"

    with temporary.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())

    os.replace(temporary, output)
    return output


def verify_manifest(
    repo_root: pathlib.Path,
    manifest_value: str,
    artifact_value: str,
    expected: dict,
) -> dict:
    root = repo_root.resolve(strict=True)
    manifest_path = _resolve_workspace_file(
        root,
        manifest_value,
        "Provenance manifest",
    )

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as error:
        raise ValueError("Provenance manifest is not valid JSON.") from error

    if (
        not isinstance(manifest, dict)
        or manifest.get("schema") != SCHEMA
        or manifest.get("schema_version") != SCHEMA_VERSION
    ):
        raise ValueError("Unsupported provenance manifest schema.")

    build = manifest.get("build")
    source = manifest.get("source")
    if not isinstance(build, dict) or not isinstance(source, dict):
        raise ValueError("Provenance manifest is incomplete.")

    reuse = manifest.get("reuse")
    if reuse is not None:
        required_reuse = {
            "run_id", "run_attempt", "artifact_id", "artifact_name",
            "manifest_sha256", "artifact_sha256",
        }
        if not isinstance(reuse, dict) or set(reuse) != required_reuse:
            raise ValueError("Malformed reused-artifact provenance lineage.")
        if not all(str(reuse.get(key, "")).strip() for key in required_reuse):
            raise ValueError("Incomplete reused-artifact provenance lineage.")
        for key in ("manifest_sha256", "artifact_sha256"):
            if not re.fullmatch(r"[0-9a-f]{64}", str(reuse[key])):
                raise ValueError("Invalid reused-artifact lineage digest.")

    for key, value in expected.items():
        if build.get(key) != value:
            raise ValueError(
                "Build metadata mismatch for "
                + key
                + ": expected "
                + repr(value)
                + ", received "
                + repr(build.get(key))
            )

    current_commit = _git(root, "rev-parse", "HEAD").decode("ascii").strip()
    if source.get("commit_sha") != current_commit:
        raise ValueError("Commit SHA mismatch; rebuild the native artifact.")
    if source.get("github_sha") and source.get("github_sha") != current_commit:
        raise ValueError("GitHub source SHA mismatch; rebuild the native artifact.")

    if source.get("source_fingerprint_sha256") != _source_fingerprint(root):
        raise ValueError("Source fingerprint mismatch; rebuild the native artifact.")

    if source.get("lockfiles") != _lockfile_fingerprints(root):
        raise ValueError("Lockfile mismatch; rebuild the native artifact.")

    workflow_value = build.get("workflow_file")
    if not isinstance(workflow_value, str):
        raise ValueError("Manifest workflow path is missing.")

    workflow_relative = _safe_relative(workflow_value, "workflow")
    workflow = _resolve_workspace_file(
        root,
        workflow_relative.as_posix(),
        "Current workflow file",
    )
    if build.get("workflow_sha256") != _hash_file(workflow):
        raise ValueError("Workflow fingerprint mismatch; rebuild the native artifact.")

    if manifest.get("toolchain") != _toolchain_versions():
        raise ValueError("Toolchain mismatch; rebuild the native artifact.")
    current_target_environment = _rust_target_environment(
        expected["rust_target"],
        require_native_host=expected["platform"] == "linux",
    )
    if manifest.get("rust_target_environment") != current_target_environment:
        raise ValueError(
            "Rust target environment mismatch; rebuild on the matching runner."
        )

    if manifest.get("runner") != _runner_identity():
        raise ValueError("Runner environment mismatch; rebuild the native artifact.")

    records = manifest.get("artifacts")
    if not isinstance(records, list) or len(records) != 1:
        raise ValueError("Manifest must identify exactly one build output.")

    artifact = _resolve_workspace_file(root, artifact_value, "Downloaded artifact")
    record = records[0]
    if not isinstance(record, dict):
        raise ValueError("Malformed artifact record.")

    if (
        record.get("size_bytes") != artifact.stat().st_size
        or record.get("sha256") != _hash_file(artifact)
    ):
        raise ValueError("Artifact size or SHA-256 mismatch.")

    return manifest


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Create or verify RDT Connect native artifact provenance."
    )
    commands = parser.add_subparsers(dest="operation", required=True)

    create = commands.add_parser("create")
    create.add_argument("--repo-root", required=True)
    create.add_argument("--artifact", required=True)
    create.add_argument("--output", required=True)
    create.add_argument("--platform", choices=("windows", "linux"), required=True)
    create.add_argument("--architecture", required=True)
    create.add_argument("--rust-target", required=True)
    create.add_argument("--build-marker", required=True)
    create.add_argument("--workflow-file", required=True)
    create.add_argument("--reused-from-run-id", default="")
    create.add_argument("--reused-from-run-attempt", default="")
    create.add_argument("--reused-from-artifact-id", default="")
    create.add_argument("--reused-from-artifact-name", default="")
    create.add_argument("--reused-from-manifest-sha256", default="")
    create.add_argument("--reused-from-artifact-sha256", default="")
    create.add_argument(
        "--kind",
        default="native-compile-check-no-installer",
    )

    verify = commands.add_parser("verify")
    verify.add_argument("--repo-root", required=True)
    verify.add_argument("--manifest", required=True)
    verify.add_argument("--artifact", required=True)
    verify.add_argument("--platform", choices=("windows", "linux"), required=True)
    verify.add_argument("--architecture", required=True)
    verify.add_argument("--rust-target", required=True)
    verify.add_argument("--build-marker", required=True)
    verify.add_argument(
        "--kind",
        default="native-compile-check-no-installer",
    )
    return parser


def main() -> int:
    arguments = _parser().parse_args()
    root = pathlib.Path(arguments.repo_root).resolve(strict=True)

    try:
        if arguments.operation == "create":
            manifest = create_manifest(
                root,
                arguments.artifact,
                {
                    "platform": arguments.platform,
                    "architecture": arguments.architecture,
                    "rust_target": arguments.rust_target,
                    "build_marker": arguments.build_marker,
                    "kind": arguments.kind,
                    "workflow_file": arguments.workflow_file,
                    "reused_from_run_id": arguments.reused_from_run_id,
                    "reused_from_run_attempt": arguments.reused_from_run_attempt,
                    "reused_from_artifact_id": arguments.reused_from_artifact_id,
                    "reused_from_artifact_name": arguments.reused_from_artifact_name,
                    "reused_from_manifest_sha256": arguments.reused_from_manifest_sha256,
                    "reused_from_artifact_sha256": arguments.reused_from_artifact_sha256,
                },
            )
            output = write_manifest(manifest, arguments.output, root)
            print(
                "PASS: wrote provenance manifest "
                + output.relative_to(root).as_posix()
                + "; executable SHA-256="
                + manifest["artifacts"][0]["sha256"]
            )
            return 0

        manifest = verify_manifest(
            root,
            arguments.manifest,
            arguments.artifact,
            {
                "platform": arguments.platform,
                "architecture": arguments.architecture,
                "rust_target": arguments.rust_target,
                "build_marker": arguments.build_marker,
                "kind": arguments.kind,
            },
        )
        print(
            "PASS: verified native artifact from commit "
            + str(manifest["source"]["commit_sha"])
            + " against current tracked inputs, workflows, lockfiles, runner and toolchain."
        )
        return 0

    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print("ERROR: " + str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
