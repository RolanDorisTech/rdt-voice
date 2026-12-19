#!/usr/bin/env python3
"""Create, select, and verify provenance-bound Windows ARM64 CUDA worker artifacts.

The worker is a separately built component. Its cache identity includes its exact
source inputs, target configuration, CUDA installer identities, hosted runner image,
and compiler/toolchain versions. Application-only source changes do not invalidate it.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import pathlib
import re
import shutil
import struct
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

try:
    from .cuda_architecture_policy import parse_cuda_architectures
except ImportError:  # direct script execution from GitHub Actions
    from cuda_architecture_policy import parse_cuda_architectures

SCHEMA = "rdt-windows-arm64-cuda-worker"
SCHEMA_VERSION = 3
ARTIFACT_NAME = "rdt-windows-arm64-cuda-worker"
WORKFLOW_PATHS = (
    ".github/workflows/windows-arm64-installer.yml",
    ".github/workflows/windows-linux-native-qualification.yml",
)
# Compatibility alias for tests and explicit reusable-workflow lookups.
# Production selection searches both approved workflow paths.
WORKFLOW_PATH = WORKFLOW_PATHS[1]
WORKER_JOB_NAME = "Cross-build or safely reuse Windows ARM64 CUDA worker"
WORKER_UPLOAD_STEP_NAME = "Upload verified ARM64 CUDA worker"


LEGACY_REMOVED_SOURCE_RECORDS = {
    ".github/workflows/windows-arm64-installer.yml": {
        "path": ".github/workflows/windows-arm64-installer.yml",
        "size_bytes": 46461,
        "sha256": "ed36e256bfcff87ee78d9a6dbbd725f66a61347a2cc1a4bfed585bd653eb52a3",
    },
    ".github/workflows/windows-linux-native-qualification.yml": {
        "path": ".github/workflows/windows-linux-native-qualification.yml",
        "size_bytes": 4339,
        "sha256": "53e35d792aec75f0a2f202e1d94ec72e3dd5a59363b281754d326e0434a1a816",
    },
    "rdt_connect/scripts/windows_arm64_cuda_worker_artifact.py": {
        "path": "rdt_connect/scripts/windows_arm64_cuda_worker_artifact.py",
        "size_bytes": 38973,
        "sha256": "41c4d263f8b5216359748af0204b8e18ec399901189cd73e048e74a785aa2b73",
    },
}

LEGACY_V2_IDENTITY = {
    "artifact_id": "16513322435",
    "artifact_digest": "sha256:6d377f54316271ab4148f809d7ee013328022e86fffbf0172f007ecdbbf61186",
    "run_id": "48742255371",
    "attempt": "1",
    "commit_sha": "01b59e422dc87d41eae7216a2ee9e75ea49963cb",
    "ref": "refs/heads/codex/r99-lf-linux-component-cache-20261211",
    "repository": "RolanDorisTech/rdt-voice",
    "source_workflow_path": ".github/workflows/windows-arm64-installer.yml",
    "legacy_workflow_path": ".github/workflows/windows-linux-native-qualification.yml",
    "manifest_sha256": "ffa3b4b4db2ea79fc66592db0cc19817a4bdebe838008a955a4922354ee5742e",
    "input_fingerprint_sha256": "3944eae9b233842c2dab53821c408afd59972b4dd7887e68b2fa69411421eb4d",
    "worker_sha256": "ac60ffff1df3995b3d52be30cb162509a73cbec4d10ff6d95f88421f73e1ba10",
    "worker_size_bytes": 219906048,
}


def _validate_workflow_path(value: Any, label: str = "workflow") -> str:
    if not isinstance(value, str) or value not in WORKFLOW_PATHS:
        raise ArtifactError(
            f"{label} path is not in the approved ARM64 worker workflow allowlist"
        )
    return value


def _workflow_path_from_ref(
    workflow_ref: str, repository: str, *, expected_ref: str | None = None
) -> str:
    if not isinstance(workflow_ref, str) or not workflow_ref.strip():
        raise ArtifactError("actual GITHUB_WORKFLOW_REF is required for worker provenance")
    workflow_part, separator, ref_part = workflow_ref.partition("@")
    if not separator or not ref_part.startswith("refs/"):
        raise ArtifactError("GITHUB_WORKFLOW_REF is malformed")
    prefix = repository + "/"
    if not workflow_part.startswith(prefix):
        raise ArtifactError("GITHUB_WORKFLOW_REF repository does not match this run")
    if expected_ref is not None and ref_part != expected_ref:
        raise ArtifactError("GITHUB_WORKFLOW_REF branch does not match this run")
    return _validate_workflow_path(workflow_part[len(prefix):], "actual producer")


def _validate_legacy_migration(manifest: dict[str, Any]) -> None:
    migration = manifest.get("legacy_migration")
    if migration is None:
        return
    if not isinstance(migration, dict):
        raise ArtifactError("legacy provenance migration record is malformed")
    identity = LEGACY_V2_IDENTITY
    expected = {
        "schema": "rdt-windows-arm64-cuda-worker-legacy-migration-v1",
        "source_manifest_sha256": identity["manifest_sha256"],
        "source_artifact_id": identity["artifact_id"],
        "source_artifact_digest": identity["artifact_digest"],
        "source_run_id": identity["run_id"],
        "source_attempt": identity["attempt"],
        "source_commit_sha": identity["commit_sha"],
        "legacy_workflow_path": identity["legacy_workflow_path"],
        "corrected_workflow_path": identity["source_workflow_path"],
    }
    for key, value in expected.items():
        if migration.get(key) != value:
            raise ArtifactError(f"legacy provenance migration has an invalid {key}")
    if not isinstance(migration.get("explanation"), str) or not migration["explanation"].strip():
        raise ArtifactError("legacy provenance migration explanation is missing")


def _migrate_legacy_manifest(
    expected_inputs: dict[str, Any],
    legacy: Any,
    worker: pathlib.Path,
    manifest_bytes: bytes,
    *,
    artifact_id: str,
    artifact_digest: str,
    source_workflow_path: str,
) -> dict[str, Any]:
    identity = LEGACY_V2_IDENTITY
    if _sha256_bytes(manifest_bytes) != identity["manifest_sha256"]:
        raise ArtifactError("legacy-v2 manifest SHA-256 does not match the one approved artifact")
    if artifact_id != identity["artifact_id"]:
        raise ArtifactError("legacy-v2 migration is restricted to the exact pinned artifact ID")
    if artifact_digest != identity["artifact_digest"]:
        raise ArtifactError("legacy-v2 migration is restricted to the exact GitHub archive digest")
    if _validate_workflow_path(source_workflow_path, "selected source") != identity["source_workflow_path"]:
        raise ArtifactError("legacy-v2 migration requires GitHub's exact standalone ARM64 workflow path")
    if (
        not isinstance(legacy, dict)
        or legacy.get("schema") != SCHEMA
        or legacy.get("schema_version") != 2
    ):
        raise ArtifactError("legacy migration accepts only the known schema-v2 worker manifest")

    old_inputs = legacy.get("inputs")
    old_fingerprint = legacy.get("input_fingerprint_sha256")
    if not isinstance(old_inputs, dict) or old_fingerprint != identity["input_fingerprint_sha256"]:
        raise ArtifactError("legacy-v2 worker input identity does not match the pinned artifact")
    if _sha256_bytes(_canonical_json(old_inputs)) != old_fingerprint:
        raise ArtifactError("legacy-v2 worker input fingerprint is invalid")

    current_doc = _validate_inputs_manifest(expected_inputs)
    current_inputs = current_doc["inputs"]
    old_core = dict(old_inputs)
    current_core = dict(current_inputs)
    old_sources = old_core.pop("source_files", None)
    current_sources = current_core.pop("source_files", None)
    old_core.pop("cuda_build_source_files", None)
    current_core.pop("cuda_build_source_files", None)
    old_core.pop("cuda_build_fingerprint_sha256", None)
    current_core.pop("cuda_build_fingerprint_sha256", None)
    if old_core != current_core:
        raise ArtifactError("legacy-v2 CUDA, runner or toolchain inputs differ from current inputs")
    if not isinstance(old_sources, list) or not isinstance(current_sources, list):
        raise ArtifactError("legacy-v2 source inventory is malformed")

    def index_sources(entries: list[Any], label: str) -> dict[str, dict[str, Any]]:
        indexed: dict[str, dict[str, Any]] = {}
        for entry in entries:
            if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
                raise ArtifactError(f"{label} source inventory contains an invalid entry")
            path = entry["path"]
            if path in indexed:
                raise ArtifactError(f"{label} source inventory duplicates {path}")
            indexed[path] = entry
        return indexed

    old_by_path = index_sources(old_sources, "legacy")
    current_by_path = index_sources(current_sources, "current")
    removed_paths = set(LEGACY_REMOVED_SOURCE_RECORDS)
    if set(old_by_path) != set(current_by_path) | removed_paths:
        raise ArtifactError("legacy source inventory is not the exact pinned 11-file inventory")
    for path, entry in current_by_path.items():
        if old_by_path[path] != entry:
            raise ArtifactError(f"legacy retained worker build input changed: {path}")
    for path, entry in LEGACY_REMOVED_SOURCE_RECORDS.items():
        if old_by_path.get(path) != entry:
            raise ArtifactError(f"legacy removed source record differs from the pinned manifest: {path}")

    origin = legacy.get("origin")
    produced = legacy.get("artifact_produced_in")
    if not isinstance(origin, dict) or not isinstance(produced, dict):
        raise ArtifactError("legacy-v2 origin or artifact-producing run record is missing")
    if origin.get("workflow_path") != identity["legacy_workflow_path"]:
        raise ArtifactError("legacy-v2 manifest does not contain the exact known workflow-path defect")
    if produced.get("workflow_path") is not None:
        raise ArtifactError("legacy-v2 produced-in record unexpectedly contains a workflow path")
    if origin.get("repository") != identity["repository"]:
        raise ArtifactError("legacy-v2 repository does not match the pinned producer")
    for label, record in (("origin", origin), ("artifact producer", produced)):
        checked = _validate_run_identity(record, "legacy-v2 " + label, expected_ref=identity["ref"])
        if (
            checked["run_id"] != identity["run_id"]
            or checked["run_attempt"] != identity["attempt"]
            or checked["commit_sha"] != identity["commit_sha"]
        ):
            raise ArtifactError(f"legacy-v2 {label} does not match the exact source run")

    if legacy.get("artifact_name") != _attempt_artifact_name(identity["run_id"], identity["attempt"]):
        raise ArtifactError("legacy-v2 artifact name does not match the pinned run")
    expected_artifact = {
        "filename": "rdt_whisper_worker_cuda.exe",
        "size_bytes": identity["worker_size_bytes"],
        "sha256": identity["worker_sha256"],
        "pe_machine": "0xAA64",
    }
    if legacy.get("artifact") != expected_artifact or _artifact_record(worker) != expected_artifact:
        raise ArtifactError("legacy-v2 worker hash, size, filename or ARM64 PE identity is invalid")
    if not isinstance(legacy.get("nvcc_version"), str) or "release 13.5" not in legacy["nvcc_version"]:
        raise ArtifactError("legacy-v2 worker does not prove CUDA 13.5 compiler provenance")
    if legacy.get("reuse_history") != []:
        raise ArtifactError("legacy-v2 migration is restricted to the original unreused worker")

    migrated = copy.deepcopy(legacy)
    migrated["schema_version"] = SCHEMA_VERSION
    migrated["inputs"] = current_inputs
    migrated["input_fingerprint_sha256"] = current_doc["input_fingerprint_sha256"]
    migrated["origin"]["workflow_path"] = identity["source_workflow_path"]
    migrated["artifact_produced_in"]["workflow_path"] = identity["source_workflow_path"]
    migrated["legacy_migration"] = {
        "schema": "rdt-windows-arm64-cuda-worker-legacy-migration-v1",
        "source_manifest_sha256": identity["manifest_sha256"],
        "source_artifact_id": identity["artifact_id"],
        "source_artifact_digest": identity["artifact_digest"],
        "source_run_id": identity["run_id"],
        "source_attempt": identity["attempt"],
        "source_commit_sha": identity["commit_sha"],
        "legacy_workflow_path": identity["legacy_workflow_path"],
        "corrected_workflow_path": identity["source_workflow_path"],
        "explanation": (
            "The original schema-v2 helper hard-coded the orchestrator workflow. "
            "GitHub run metadata proves that this exact worker was built by the "
            "standalone ARM64 workflow. Only this copied manifest is corrected; "
            "the downloaded source manifest and remote artifact remain unchanged."
        ),
    }
    _validate_legacy_migration(migrated)
    print("LEGACY_MIGRATION_VALIDATED_COPY_ONLY: exact artifact, archive, manifest, input and worker pins matched")
    return migrated


def _load_candidate_manifest(
    expected_inputs: dict[str, Any],
    manifest_path: pathlib.Path,
    worker: pathlib.Path,
    *,
    artifact_id: str,
    artifact_digest: str,
    workflow_path: str,
    expected_run_id: str,
    expected_attempt: str,
    expected_ref: str,
    expected_repository: str,
    expected_commit_sha: str,
) -> tuple[dict[str, Any], str, bool]:
    raw = manifest_path.read_bytes()
    try:
        manifest = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ArtifactError(f"candidate worker manifest is not valid JSON: {exc}") from exc
    if artifact_digest and not re.fullmatch(r"sha256:[0-9a-f]{64}", artifact_digest):
        raise ArtifactError("selected GitHub artifact archive digest is malformed")
    migrated = isinstance(manifest, dict) and manifest.get("schema_version") == 2
    if migrated:
        manifest = _migrate_legacy_manifest(
            expected_inputs,
            manifest,
            worker,
            raw,
            artifact_id=artifact_id,
            artifact_digest=artifact_digest,
            source_workflow_path=workflow_path,
        )
    elif not isinstance(manifest, dict) or manifest.get("schema_version") != SCHEMA_VERSION:
        raise ArtifactError("candidate worker manifest has an unsupported schema version")

    verify_artifact(
        expected_inputs,
        manifest,
        worker,
        expected_run_id=expected_run_id,
        expected_attempt=expected_attempt,
        expected_ref=expected_ref,
        expected_repository=expected_repository,
        expected_commit_sha=expected_commit_sha,
        expected_artifact_id=artifact_id,
        expected_workflow_path=workflow_path,
    )
    return manifest, _sha256_bytes(raw), migrated

def _attempt_artifact_name(run_id: str, attempt: str) -> str:
    if not run_id.isdigit() or int(run_id) <= 0 or not attempt.isdigit() or int(attempt) <= 0:
        raise ArtifactError("artifact run ID and attempt must be positive integers")
    return f"{ARTIFACT_NAME}-{run_id}-{attempt}"


def _matches_worker_job_name(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    # The REST API may prefix jobs inside a reusable workflow with the caller
    # job identifier, e.g. "windows-arm64 / Cross-build ...".
    return value == WORKER_JOB_NAME or value.endswith(" / " + WORKER_JOB_NAME)
CUDA_VERSION = "13.5"
PE_MACHINE_ARM64 = 0xAA64
INSTALLER_NAMES = (
    "cuda_13.5.0_windows_x86_64.exe",
    "cuda_cross_arm64_13.5.0_windows.exe",
)
SOURCE_FILES = (
    ".github/scripts/build-windows-arm64-cuda-worker.ps1",
    ".github/scripts/prepare-windows-arm64-cuda-worker-inputs.ps1",
    "rdt_connect/scripts/cuda_architecture_policy.py",
    ".github/workflows/actions.lock",
    "backend/whisper_cpp/engine-pins.json",
    "backend/whisper_cpp/scripts/verify_engine_checkout.py",
)
SOURCE_DIRECTORIES = ("backend/whisper_cpp/worker",)

# Keep the full source inventory for integrity and provenance. CUDA compatibility
# is based on the material CUDA build inputs, not the Vulkan-only selector patch.
VULKAN_SELECTOR_PATCH_PATH = (
    "backend/whisper_cpp/worker/patches/ggml-vulkan-physical-selector-v1.patch"
)
CUDA_WORKER_CMAKE_PATH = "backend/whisper_cpp/worker/CMakeLists.txt"
CUDA_CMAKE_FULL_INDEX_COMMAND = (
    b"diff --no-ext-diff --no-color --full-index --unified=3"
)
CUDA_CMAKE_PORTABLE_INDEX_COMMAND = (
    b"diff --no-ext-diff --no-color --unified=3"
)

# The exact Vulkan verifier diagnostic expansion is not a CUDA compilation input:
# CUDA builds explicitly configure RDT_ENABLE_VULKAN=OFF. Normalize only this
# approved function-local change; every other CMake byte remains fingerprinted.
CUDA_CMAKE_VULKAN_VERIFIER_FUNCTION = (
    b"function(rdt_verify_exact_vulkan_selector_diff)"
)
CUDA_CMAKE_VULKAN_VERIFIER_BASE_DIAGNOSTIC_BLOCK = (
    b'    if(NOT _RDT_VK_DIFF_RESULT EQUAL 0\n'
    b'       OR NOT "${_RDT_VK_ACTUAL_DIFF}" STREQUAL "${_RDT_VK_EXPECTED_DIFF}")\n'
    b'      message(FATAL_ERROR "Pinned GGML diff is not byte-for-byte the repository-owned RDT Vulkan patch: ${_RDT_VK_DIFF_ERROR}")\n'
    b'    endif()\n'
)
CUDA_CMAKE_VULKAN_VERIFIER_EXPANDED_DIAGNOSTIC_BLOCK = (
    b'    if(NOT _RDT_VK_DIFF_RESULT EQUAL 0\n'
    b'       OR NOT "${_RDT_VK_ACTUAL_DIFF}" STREQUAL "${_RDT_VK_EXPECTED_DIFF}")\n'
    b'      string(LENGTH "${_RDT_VK_EXPECTED_DIFF}" _RDT_VK_EXPECTED_DIFF_LENGTH)\n'
    b'      string(LENGTH "${_RDT_VK_ACTUAL_DIFF}" _RDT_VK_ACTUAL_DIFF_LENGTH)\n'
    b'      string(SHA256 _RDT_VK_EXPECTED_DIFF_SHA256 "${_RDT_VK_EXPECTED_DIFF}")\n'
    b'      string(SHA256 _RDT_VK_ACTUAL_DIFF_SHA256 "${_RDT_VK_ACTUAL_DIFF}")\n'
    b'      message(FATAL_ERROR "Pinned GGML diff mismatch; strict byte-for-byte comparison retained; git_exit=${_RDT_VK_DIFF_RESULT}; expected_bytes=${_RDT_VK_EXPECTED_DIFF_LENGTH}; expected_sha256=${_RDT_VK_EXPECTED_DIFF_SHA256}; actual_bytes=${_RDT_VK_ACTUAL_DIFF_LENGTH}; actual_sha256=${_RDT_VK_ACTUAL_DIFF_SHA256}; git_error=${_RDT_VK_DIFF_ERROR}")\n'
    b'    endif()\n'
)


class ArtifactError(ValueError):
    """Raised when a component artifact is incomplete or incompatible."""


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _read_json(path: pathlib.Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ArtifactError(f"could not read valid JSON from {path}: {exc}") from exc


def _write_json(path: pathlib.Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _regular_file(root: pathlib.Path, relative: str) -> pathlib.Path:
    candidate = root / pathlib.PurePosixPath(relative)
    try:
        candidate.resolve(strict=True).relative_to(root.resolve(strict=True))
    except (OSError, ValueError) as exc:
        raise ArtifactError(f"source input escapes repository or is missing: {relative}") from exc
    if candidate.is_symlink() or not candidate.is_file():
        raise ArtifactError(f"source input must be a regular non-symlink file: {relative}")
    return candidate


def _source_inventory(root: pathlib.Path) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    paths: list[str] = list(SOURCE_FILES)
    for directory in SOURCE_DIRECTORIES:
        base = root / directory
        if not base.is_dir() or base.is_symlink():
            raise ArtifactError(f"required worker source directory is missing or unsafe: {directory}")
        for path in sorted(base.rglob("*")):
            if path.is_symlink():
                raise ArtifactError(f"worker source tree contains a symlink: {path.relative_to(root)}")
            if path.is_file():
                paths.append(path.relative_to(root).as_posix())
    unique_paths = sorted(set(paths))
    for relative in unique_paths:
        path = _regular_file(root, relative)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        entries.append({
            "path": relative,
            "size_bytes": path.stat().st_size,
            "sha256": digest,
        })
    return entries


def _validate_source_inventory(entries: Any, label: str) -> list[dict[str, Any]]:
    if not isinstance(entries, list):
        raise ArtifactError(f"{label} source inventory is missing or malformed")
    paths: list[str] = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict) or set(entry) != {"path", "size_bytes", "sha256"}:
            raise ArtifactError(f"{label} source inventory entry {index} is malformed")
        relative = entry.get("path")
        if not isinstance(relative, str) or not relative or "\\" in relative:
            raise ArtifactError(f"{label} source inventory entry {index} has an invalid path")
        pure = pathlib.PurePosixPath(relative)
        if (
            pure.is_absolute()
            or pure.as_posix() != relative
            or any(part in ("", ".", "..") for part in pure.parts)
        ):
            raise ArtifactError(f"{label} source inventory entry {index} has an unsafe path")
        size = entry.get("size_bytes")
        if isinstance(size, bool) or not isinstance(size, int) or size < 0:
            raise ArtifactError(f"{label} source inventory entry {index} has an invalid size")
        digest = entry.get("sha256")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ArtifactError(f"{label} source inventory entry {index} has an invalid SHA-256")
        paths.append(relative)
    if paths != sorted(paths) or len(paths) != len(set(paths)):
        raise ArtifactError(f"{label} source inventory paths are not unique and sorted")
    return entries


def _normalize_cuda_cmake_vulkan_verifier(contents: bytes) -> bytes:
    """Normalize only the approved Vulkan-only diagnostic expansion."""
    has_crlf = b"\r\n" in contents
    if b"\r" in contents.replace(b"\r\n", b""):
        raise ArtifactError("CUDA worker CMakeLists has mixed or unsupported line endings")

    normalized = contents.replace(b"\r\n", b"\n")
    marker = CUDA_CMAKE_VULKAN_VERIFIER_FUNCTION
    if normalized.count(marker) != 1:
        raise ArtifactError(
            "CUDA worker CMakeLists must contain exactly one Vulkan verifier function"
        )

    start = normalized.index(marker)
    end_marker = b"endfunction()"
    end = normalized.find(end_marker, start)
    if end < 0:
        raise ArtifactError("CUDA worker Vulkan verifier function is unterminated")
    end += len(end_marker)

    function_block = normalized[start:end]
    base_count = function_block.count(
        CUDA_CMAKE_VULKAN_VERIFIER_BASE_DIAGNOSTIC_BLOCK
    )
    expanded_count = function_block.count(
        CUDA_CMAKE_VULKAN_VERIFIER_EXPANDED_DIAGNOSTIC_BLOCK
    )

    if base_count == 1 and expanded_count == 0:
        pass
    elif base_count == 0 and expanded_count == 1:
        function_block = function_block.replace(
            CUDA_CMAKE_VULKAN_VERIFIER_EXPANDED_DIAGNOSTIC_BLOCK,
            CUDA_CMAKE_VULKAN_VERIFIER_BASE_DIAGNOSTIC_BLOCK,
            1,
        )
    else:
        raise ArtifactError(
            "CUDA worker CMakeLists contains an unapproved or ambiguous "
            "Vulkan verifier diagnostic block"
        )

    normalized = normalized[:start] + function_block + normalized[end:]
    if has_crlf:
        normalized = normalized.replace(b"\n", b"\r\n")
    return normalized


def _cuda_build_source_inventory(
    root: pathlib.Path,
    full_inventory: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    full = _validate_source_inventory(
        full_inventory if full_inventory is not None else _source_inventory(root),
        "full",
    )
    full_by_path = {entry["path"]: entry for entry in full}
    if VULKAN_SELECTOR_PATCH_PATH not in full_by_path:
        raise ArtifactError(
            "full source inventory is missing the repository-owned Vulkan selector patch"
        )
    if CUDA_WORKER_CMAKE_PATH not in full_by_path:
        raise ArtifactError("full source inventory is missing worker CMakeLists.txt")

    entries: list[dict[str, Any]] = []
    for source_entry in full:
        relative = source_entry["path"]
        if relative == VULKAN_SELECTOR_PATCH_PATH:
            continue
        if relative != CUDA_WORKER_CMAKE_PATH:
            entries.append(dict(source_entry))
            continue

        source_path = _regular_file(root, relative)
        contents = _normalize_cuda_cmake_vulkan_verifier(source_path.read_bytes())
        full_count = contents.count(CUDA_CMAKE_FULL_INDEX_COMMAND)
        portable_count = contents.count(CUDA_CMAKE_PORTABLE_INDEX_COMMAND)
        if full_count == 1 and portable_count == 0:
            contents = contents.replace(
                CUDA_CMAKE_FULL_INDEX_COMMAND,
                CUDA_CMAKE_PORTABLE_INDEX_COMMAND,
                1,
            )
        elif full_count == 0 and portable_count == 1:
            pass
        else:
            raise ArtifactError(
                "CUDA worker CMakeLists has an ambiguous Vulkan diff-validation command"
            )
        entries.append({
            "path": relative,
            "size_bytes": len(contents),
            "sha256": hashlib.sha256(contents).hexdigest(),
        })
    return entries


def _candidate_cuda_build_source_inventory(
    inputs: dict[str, Any],
) -> list[dict[str, Any]]:
    full = _validate_source_inventory(inputs.get("source_files"), "candidate full")
    full_by_path = {entry["path"]: entry for entry in full}
    if VULKAN_SELECTOR_PATCH_PATH not in full_by_path:
        raise ArtifactError("candidate full inventory omits the Vulkan selector patch")
    if CUDA_WORKER_CMAKE_PATH not in full_by_path:
        raise ArtifactError("candidate full inventory omits worker CMakeLists.txt")

    expected_paths = [
        entry["path"] for entry in full
        if entry["path"] != VULKAN_SELECTOR_PATCH_PATH
    ]

    # Earlier schema-v3 manifests have no component-specific inventory. Derive
    # their CUDA inventory from the original, self-hashed full source records.
    if "cuda_build_source_files" not in inputs:
        return [
            dict(entry) for entry in full
            if entry["path"] != VULKAN_SELECTOR_PATCH_PATH
        ]

    compatibility = _validate_source_inventory(
        inputs["cuda_build_source_files"], "CUDA build"
    )
    if [entry["path"] for entry in compatibility] != expected_paths:
        raise ArtifactError(
            "candidate CUDA build inventory does not cover the complete non-Vulkan source set"
        )

    full_cmake = full_by_path[CUDA_WORKER_CMAKE_PATH]
    compatibility_cmake = next(
        entry for entry in compatibility
        if entry["path"] == CUDA_WORKER_CMAKE_PATH
    )
    size_delta = (
        len(CUDA_CMAKE_FULL_INDEX_COMMAND)
        - len(CUDA_CMAKE_PORTABLE_INDEX_COMMAND)
    )
    verifier_delta_lf = (
        len(CUDA_CMAKE_VULKAN_VERIFIER_EXPANDED_DIAGNOSTIC_BLOCK)
        - len(CUDA_CMAKE_VULKAN_VERIFIER_BASE_DIAGNOSTIC_BLOCK)
    )
    verifier_delta_crlf = (
        len(CUDA_CMAKE_VULKAN_VERIFIER_EXPANDED_DIAGNOSTIC_BLOCK.replace(b"\n", b"\r\n"))
        - len(CUDA_CMAKE_VULKAN_VERIFIER_BASE_DIAGNOSTIC_BLOCK.replace(b"\n", b"\r\n"))
    )
    allowed_size_deltas = {0, size_delta}
    for verifier_delta in {verifier_delta_lf, verifier_delta_crlf}:
        allowed_size_deltas.add(verifier_delta)
        allowed_size_deltas.add(size_delta + verifier_delta)
    if compatibility_cmake["size_bytes"] not in {
        full_cmake["size_bytes"] - delta for delta in allowed_size_deltas
    }:
        raise ArtifactError(
            "candidate CUDA CMake compatibility record has an invalid normalized size"
        )

    for entry in compatibility:
        relative = entry["path"]
        if relative != CUDA_WORKER_CMAKE_PATH and entry != full_by_path[relative]:
            raise ArtifactError(
                f"candidate CUDA build inventory disagrees with full source record: {relative}"
            )
    return compatibility


def _cuda_compatibility_core(inputs: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value for key, value in inputs.items()
        if key not in {
            "source_files",
            "cuda_build_source_files",
            "cuda_build_fingerprint_sha256",
        }
    }


def _cuda_build_fingerprint(inputs: dict[str, Any]) -> str:
    identity = _cuda_compatibility_core(inputs)
    identity["source_files"] = _candidate_cuda_build_source_inventory(inputs)
    return _sha256_bytes(_canonical_json(identity))


def _parse_cuda_architectures(value: str) -> list[str]:
    try:
        return parse_cuda_architectures(value)
    except ValueError as exc:
        raise ArtifactError(f"invalid RDT_CUDA_ARCHITECTURES SASS/PTX policy: {exc}") from exc


def _validate_environment(environment: Any) -> dict[str, Any]:
    if not isinstance(environment, dict):
        raise ArtifactError("worker build environment must be a JSON object")
    runner = environment.get("runner")
    toolchain = environment.get("toolchain")
    installer_md5 = environment.get("cuda_installer_md5")
    architectures = _parse_cuda_architectures(environment.get("cuda_architectures"))
    if not isinstance(runner, dict) or not isinstance(toolchain, dict):
        raise ArtifactError("runner and toolchain identities are required")
    runner_fields = (
        "runner_os", "runner_arch", "system", "release", "machine", "image_os", "image_version"
    )
    toolchain_fields = (
        "visual_studio_version", "cl_version", "cmake_version", "ninja_version", "python_version"
    )
    for field in runner_fields:
        if not isinstance(runner.get(field), str) or not runner[field].strip():
            raise ArtifactError(f"runner identity is missing {field}")
    for field in toolchain_fields:
        if not isinstance(toolchain.get(field), str) or not toolchain[field].strip():
            raise ArtifactError(f"toolchain identity is missing {field}")
    if runner["runner_os"].casefold() != "windows" or runner["runner_arch"].casefold() != "x64":
        raise ArtifactError("ARM64 CUDA cross-build reuse requires an x64 Windows runner")
    if runner["system"].casefold() != "windows":
        raise ArtifactError("ARM64 CUDA cross-build runner system is not Windows")
    if not isinstance(installer_md5, dict):
        raise ArtifactError("official CUDA installer checksums are required")
    normalized_md5: dict[str, str] = {}
    for filename in INSTALLER_NAMES:
        digest = installer_md5.get(filename)
        if not isinstance(digest, str) or len(digest) != 32 or any(c not in "0123456789abcdefABCDEF" for c in digest):
            raise ArtifactError(f"missing valid official MD5 for pinned CUDA installer {filename}")
        normalized_md5[filename] = digest.lower()
    return {
        "platform": "windows",
        "architecture": "ARM64",
        "host_architecture": "X64",
        "pe_machine": "0xAA64",
        "cuda_version": CUDA_VERSION,
        "cuda_architectures": architectures,
        "runner": {key: runner[key] for key in runner_fields},
        "toolchain": {key: toolchain[key] for key in toolchain_fields},
        "cuda_installer_md5": normalized_md5,
        "engine": "whisper.cpp",
        "cmake_configuration": {
            "generator": "Ninja",
            "build_type": "Release",
            "target": "rdt_whisper_worker",
            "rdt_enable_cuda": True,
            "rdt_enable_vulkan": False,
            "rdt_enable_arm_dotprod": False,
            "ggml_native": False,
            "cuda_host_compiler": "x64-hosted-ARM64-MSVC",
        },
    }


def prepare_inputs(repo_root: pathlib.Path, environment: Any) -> dict[str, Any]:
    root = repo_root.resolve(strict=True)
    inputs = _validate_environment(environment)
    pins_path = _regular_file(root, "backend/whisper_cpp/engine-pins.json")
    pins = _read_json(pins_path)
    commit = pins.get("source_commit") if isinstance(pins, dict) else None
    repository = pins.get("source_repository") if isinstance(pins, dict) else None
    if not isinstance(commit, str) or len(commit) != 40 or any(c not in "0123456789abcdef" for c in commit):
        raise ArtifactError("engine-pins.json has no valid pinned whisper.cpp commit")
    if not isinstance(repository, str) or not repository.startswith("https://"):
        raise ArtifactError("engine-pins.json has no valid pinned whisper.cpp repository")
    inputs["whisper_cpp_commit"] = commit
    inputs["whisper_cpp_repository"] = repository
    full_inventory = _source_inventory(root)
    inputs["source_files"] = full_inventory
    inputs["cuda_build_source_files"] = _cuda_build_source_inventory(
        root, full_inventory
    )
    inputs["cuda_build_fingerprint_sha256"] = _cuda_build_fingerprint(inputs)
    fingerprint = _sha256_bytes(_canonical_json(inputs))
    return {
        "schema": SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "input_fingerprint_sha256": fingerprint,
        "inputs": inputs,
    }


def _safe_regular_artifact(path: pathlib.Path) -> pathlib.Path:
    if path.is_symlink() or not path.is_file():
        raise ArtifactError(f"artifact must be a regular non-symlink file: {path}")
    if path.stat().st_size <= 0:
        raise ArtifactError(f"artifact is empty: {path}")
    return path


def read_pe_machine(path: pathlib.Path) -> int:
    path = _safe_regular_artifact(path)
    with path.open("rb") as stream:
        header = stream.read(64)
        if len(header) < 64 or header[:2] != b"MZ":
            raise ArtifactError("worker does not have a valid PE/DOS header")
        pe_offset = struct.unpack_from("<I", header, 0x3C)[0]
        if pe_offset > path.stat().st_size - 6:
            raise ArtifactError("worker PE header offset is outside the file")
        stream.seek(pe_offset)
        signature = stream.read(4)
        machine_data = stream.read(2)
        if signature != b"PE\x00\x00" or len(machine_data) != 2:
            raise ArtifactError("worker does not have a valid PE signature")
        return struct.unpack("<H", machine_data)[0]


def _artifact_record(worker: pathlib.Path) -> dict[str, Any]:
    worker = _safe_regular_artifact(worker)
    machine = read_pe_machine(worker)
    if machine != PE_MACHINE_ARM64:
        raise ArtifactError(f"worker PE machine is 0x{machine:04X}; expected ARM64 0xAA64")
    return {
        "filename": "rdt_whisper_worker_cuda.exe",
        "size_bytes": worker.stat().st_size,
        "sha256": hashlib.sha256(worker.read_bytes()).hexdigest(),
        "pe_machine": "0xAA64",
    }


def _validate_inputs_manifest(manifest: Any) -> dict[str, Any]:
    if not isinstance(manifest, dict) or manifest.get("schema") != SCHEMA or manifest.get("schema_version") != SCHEMA_VERSION:
        raise ArtifactError("unsupported or malformed ARM64 CUDA worker input manifest")
    inputs = manifest.get("inputs")
    fingerprint = manifest.get("input_fingerprint_sha256")
    if not isinstance(inputs, dict) or not isinstance(fingerprint, str) or len(fingerprint) != 64:
        raise ArtifactError("ARM64 CUDA worker input manifest is incomplete")
    actual = _sha256_bytes(_canonical_json(inputs))
    if actual != fingerprint:
        raise ArtifactError("ARM64 CUDA worker input manifest fingerprint is invalid")
    _candidate_cuda_build_source_inventory(inputs)
    compatibility_fingerprint = inputs.get("cuda_build_fingerprint_sha256")
    if compatibility_fingerprint is not None:
        if (
            not isinstance(compatibility_fingerprint, str)
            or not re.fullmatch(r"[0-9a-f]{64}", compatibility_fingerprint)
            or compatibility_fingerprint != _cuda_build_fingerprint(inputs)
        ):
            raise ArtifactError("ARM64 CUDA worker compatibility fingerprint is invalid")
    return manifest


def _validate_repository_full_name(value: Any, label: str) -> str:
    if not isinstance(value, str) or value.count("/") != 1:
        raise ArtifactError(f"{label} repository identity must be owner/repository")
    owner, name = value.split("/", 1)
    if not owner or not name or any(ch.isspace() for ch in value):
        raise ArtifactError(f"{label} repository identity must be owner/repository")
    return value


def create_manifest(
    inputs_manifest: dict[str, Any], worker: pathlib.Path, *, repository: str,
    run_id: str, attempt: str, ref: str, commit_sha: str, nvcc_version: str,
    workflow_ref: str,
) -> dict[str, Any]:
    input_doc = _validate_inputs_manifest(inputs_manifest)
    _validate_repository_full_name(repository, "producer")
    _validate_run_identity(
        {"run_id": run_id, "run_attempt": attempt, "ref": ref, "commit_sha": commit_sha},
        "producer",
    )
    workflow_path = _workflow_path_from_ref(
        workflow_ref, repository, expected_ref=ref
    )
    artifact = _artifact_record(worker)
    if not isinstance(nvcc_version, str) or "release 13.5" not in nvcc_version:
        raise ArtifactError("nvcc output does not identify the pinned CUDA 13.5 compiler")
    return {
        "schema": SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "artifact_name": _attempt_artifact_name(run_id, attempt),
        "input_fingerprint_sha256": input_doc["input_fingerprint_sha256"],
        "inputs": input_doc["inputs"],
        "artifact": artifact,
        "origin": {
            "repository": repository,
            "workflow_path": workflow_path,
            "run_id": run_id,
            "run_attempt": attempt,
            "ref": ref,
            "commit_sha": commit_sha,
        },
        "artifact_produced_in": {
            "run_id": run_id,
            "run_attempt": attempt,
            "ref": ref,
            "commit_sha": commit_sha,
            "workflow_path": workflow_path,
        },
        "reuse_history": [],
        "nvcc_version": nvcc_version,
    }



def _validate_run_identity(value: Any, label: str, *, expected_ref: str | None = None) -> dict[str, str]:
    if not isinstance(value, dict):
        raise ArtifactError(f"{label} run identity is missing")
    run_id = str(value.get("run_id", ""))
    attempt = str(value.get("run_attempt", ""))
    ref = value.get("ref")
    commit_sha = value.get("commit_sha")
    if not run_id.isdigit() or int(run_id) <= 0 or not attempt.isdigit() or int(attempt) <= 0:
        raise ArtifactError(f"{label} run ID or attempt is invalid")
    if not isinstance(ref, str) or not ref.startswith("refs/heads/"):
        raise ArtifactError(f"{label} ref is not a branch ref")
    if expected_ref is not None and ref != expected_ref:
        raise ArtifactError(f"{label} ref does not match the selected branch")
    if not isinstance(commit_sha, str) or len(commit_sha) != 40 or any(c not in "0123456789abcdef" for c in commit_sha):
        raise ArtifactError(f"{label} commit SHA is invalid")
    return {"run_id": run_id, "run_attempt": attempt, "ref": ref, "commit_sha": commit_sha}


def _validate_reuse_history(history: Any) -> list[dict[str, Any]]:
    if not isinstance(history, list):
        raise ArtifactError("candidate worker reuse lineage is malformed")
    for index, item in enumerate(history):
        if not isinstance(item, dict):
            raise ArtifactError(f"reuse history entry {index} is malformed")
        for key in (
            "source_run_id", "source_attempt", "source_artifact_id",
            "consumed_by_run_id", "consumed_by_attempt",
        ):
            if not str(item.get(key, "")).isdigit():
                raise ArtifactError(f"reuse history entry {index} has invalid {key}")
        if item.get("source_artifact_name") != _attempt_artifact_name(
            str(item["source_run_id"]), str(item["source_attempt"])
        ):
            raise ArtifactError(f"reuse history entry {index} has an invalid artifact name")
        digest = item.get("source_manifest_sha256")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ArtifactError(f"reuse history entry {index} has an invalid manifest digest")
        archive_digest = item.get("source_artifact_digest", "")
        if archive_digest and not re.fullmatch(r"sha256:[0-9a-f]{64}", archive_digest):
            raise ArtifactError(f"reuse history entry {index} has an invalid archive digest")
        _validate_workflow_path(item.get("source_workflow_path"), "reuse source")
        _validate_workflow_path(item.get("consumed_by_workflow_path"), "reuse consumer")
    return history



def verify_artifact(
    expected_inputs: dict[str, Any], manifest: Any, worker: pathlib.Path, *,
    expected_run_id: str | None = None, expected_attempt: str | None = None,
    expected_ref: str | None = None, expected_repository: str | None = None,
    expected_commit_sha: str | None = None, expected_artifact_id: str | None = None,
    expected_workflow_path: str | None = None,
) -> None:
    expected_doc = _validate_inputs_manifest(expected_inputs)
    if (
        not isinstance(manifest, dict)
        or manifest.get("schema") != SCHEMA
        or manifest.get("schema_version") != SCHEMA_VERSION
    ):
        raise ArtifactError("candidate is not a schema-v3 Windows ARM64 CUDA worker artifact")
    candidate_inputs = manifest.get("inputs")
    fingerprint = manifest.get("input_fingerprint_sha256")
    if not isinstance(candidate_inputs, dict) or not isinstance(fingerprint, str):
        raise ArtifactError("candidate ARM64 CUDA worker input inventory is malformed")
    if _sha256_bytes(_canonical_json(candidate_inputs)) != fingerprint:
        raise ArtifactError("candidate ARM64 CUDA worker manifest fingerprint is invalid")
    candidate_cuda_fingerprint = _cuda_build_fingerprint(candidate_inputs)
    declared_cuda_fingerprint = candidate_inputs.get("cuda_build_fingerprint_sha256")
    if (
        declared_cuda_fingerprint is not None
        and declared_cuda_fingerprint != candidate_cuda_fingerprint
    ):
        raise ArtifactError("candidate ARM64 CUDA worker compatibility fingerprint is invalid")
    expected_cuda_fingerprint = _cuda_build_fingerprint(expected_doc["inputs"])
    if candidate_cuda_fingerprint != expected_cuda_fingerprint:
        raise ArtifactError(
            "candidate ARM64 CUDA worker input fingerprint mismatch "
            "(CUDA build inputs or material source files differ)"
        )

    produced_doc = manifest.get("artifact_produced_in")
    produced = _validate_run_identity(
        produced_doc, "candidate artifact producer", expected_ref=expected_ref
    )
    produced_path = _validate_workflow_path(
        produced_doc.get("workflow_path") if isinstance(produced_doc, dict) else None,
        "artifact-producing",
    )
    if expected_workflow_path is not None and produced_path != _validate_workflow_path(
        expected_workflow_path, "selected source"
    ):
        raise ArtifactError("candidate manifest workflow path does not match the selected GitHub run")
    if expected_artifact_id is not None and (
        not str(expected_artifact_id).isdigit() or int(expected_artifact_id) <= 0
    ):
        raise ArtifactError("selected GitHub artifact ID is invalid")
    if expected_run_id is not None and produced["run_id"] != expected_run_id:
        raise ArtifactError("candidate manifest run identity does not match the selected artifact run")
    if expected_attempt is not None and produced["run_attempt"] != expected_attempt:
        raise ArtifactError("candidate manifest attempt does not match the selected artifact attempt")
    if expected_commit_sha is not None and produced["commit_sha"] != expected_commit_sha:
        raise ArtifactError("candidate manifest commit SHA does not match the selected workflow run")
    if manifest.get("artifact_name") != _attempt_artifact_name(
        produced["run_id"], produced["run_attempt"]
    ):
        raise ArtifactError("candidate worker artifact name does not match its run and attempt")
    if manifest.get("artifact") != _artifact_record(worker):
        raise ArtifactError("candidate worker hash, size, filename or PE architecture does not match its manifest")

    origin = manifest.get("origin")
    if not isinstance(origin, dict):
        raise ArtifactError("candidate worker origin is missing")
    _validate_workflow_path(origin.get("workflow_path"), "original producer")
    repository = origin.get("repository")
    if not isinstance(repository, str) or not repository:
        raise ArtifactError("candidate worker origin repository is malformed")
    if expected_repository is not None and repository.casefold() != expected_repository.casefold():
        raise ArtifactError("candidate worker origin repository does not match this repository")
    _validate_run_identity(origin, "candidate artifact origin", expected_ref=expected_ref)
    _validate_reuse_history(manifest.get("reuse_history"))
    _validate_legacy_migration(manifest)
    if not isinstance(manifest.get("nvcc_version"), str) or "release 13.5" not in manifest["nvcc_version"]:
        raise ArtifactError("candidate worker manifest does not prove CUDA 13.5 compiler provenance")



def verify_package(
    repo_root: pathlib.Path, manifest: Any, worker: pathlib.Path, cuda_architectures: str,
    *, expected_repository: str | None = None, expected_ref: str | None = None,
) -> None:
    input_doc = _validate_inputs_manifest(manifest)
    inputs = input_doc["inputs"]
    expected_architectures = _parse_cuda_architectures(cuda_architectures)
    if inputs.get("cuda_architectures") != expected_architectures:
        raise ArtifactError("packaged CUDA worker architectures do not match the current configuration")
    package_root = repo_root.resolve(strict=True)
    current_entries = _source_inventory(package_root)
    current_cuda_entries = _cuda_build_source_inventory(
        package_root, current_entries
    )
    current_package_inputs = dict(inputs)
    current_package_inputs["source_files"] = current_entries
    current_package_inputs["cuda_build_source_files"] = current_cuda_entries
    if _cuda_build_fingerprint(inputs) != _cuda_build_fingerprint(
        current_package_inputs
    ):
        raise ArtifactError("packaged CUDA worker was built from different source files")
    pins = _read_json(_regular_file(
        repo_root.resolve(strict=True), "backend/whisper_cpp/engine-pins.json"
    ))
    if inputs.get("whisper_cpp_commit") != pins.get("source_commit"):
        raise ArtifactError("packaged CUDA worker uses a different whisper.cpp source pin")
    if inputs.get("cuda_version") != CUDA_VERSION or inputs.get("architecture") != "ARM64":
        raise ArtifactError("packaged CUDA worker target or toolkit version is incompatible")
    if not isinstance(inputs.get("runner"), dict) or not isinstance(inputs.get("toolchain"), dict):
        raise ArtifactError("packaged CUDA worker runner or toolchain provenance is missing")
    if not isinstance(inputs.get("cuda_installer_md5"), dict):
        raise ArtifactError("packaged CUDA worker installer provenance is missing")
    if not isinstance(manifest.get("nvcc_version"), str) or "release 13.5" not in manifest["nvcc_version"]:
        raise ArtifactError("packaged CUDA worker does not prove CUDA 13.5 compiler provenance")

    origin = manifest.get("origin")
    if not isinstance(origin, dict):
        raise ArtifactError("packaged CUDA worker origin is missing")
    _validate_workflow_path(origin.get("workflow_path"), "original producer")
    repository = origin.get("repository")
    if not isinstance(repository, str) or not repository:
        raise ArtifactError("packaged CUDA worker origin repository is malformed")
    if expected_repository is not None and repository.casefold() != expected_repository.casefold():
        raise ArtifactError("packaged CUDA worker origin repository does not match this repository")
    _validate_run_identity(origin, "packaged CUDA worker origin", expected_ref=expected_ref)

    produced_doc = manifest.get("artifact_produced_in")
    produced = _validate_run_identity(
        produced_doc, "packaged CUDA worker producer", expected_ref=expected_ref
    )
    _validate_workflow_path(
        produced_doc.get("workflow_path") if isinstance(produced_doc, dict) else None,
        "packaged artifact producer",
    )
    if manifest.get("artifact_name") != _attempt_artifact_name(
        produced["run_id"], produced["run_attempt"]
    ):
        raise ArtifactError("packaged CUDA worker artifact name does not match its run and attempt")
    _validate_reuse_history(manifest.get("reuse_history"))
    _validate_legacy_migration(manifest)
    if manifest.get("artifact") != _artifact_record(worker):
        raise ArtifactError("packaged CUDA worker hash, size or PE architecture is invalid")



def _api_json(api_url: str, token: str, path: str) -> Any:
    request = urllib.request.Request(
        api_url.rstrip("/") + path,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "User-Agent": "RDT-Connect-worker-artifact-reuse",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.loads(response.read().decode("utf-8"))


def find_candidate(
    *, api_url: str, token: str, repository: str, branch: str,
    current_run_id: str, workflow_path: str | None = None,
    workflow_paths: tuple[str, ...] | None = None,
) -> dict[str, str] | None:
    _validate_repository_full_name(repository, "candidate selection")
    if not token or not branch or not current_run_id.isdigit() or int(current_run_id) <= 0:
        raise ArtifactError("GitHub artifact selection context is incomplete")
    if branch.startswith("refs/") or not branch.strip():
        raise ArtifactError("artifact reuse is restricted to a named branch")
    if workflow_path is not None and workflow_paths is not None:
        raise ArtifactError("specify workflow_path or workflow_paths, not both")
    if workflow_paths is not None:
        paths = tuple(workflow_paths)
    elif workflow_path is not None:
        paths = (workflow_path,)
    else:
        paths = WORKFLOW_PATHS
    if not paths or len(set(paths)) != len(paths):
        raise ArtifactError("candidate workflow path selection is empty or duplicated")
    for path in paths:
        _validate_workflow_path(path, "candidate search")

    query = urllib.parse.urlencode({"branch": branch, "per_page": 100})
    run_rows: list[tuple[dict[str, Any], str]] = []
    seen_runs: set[tuple[str, str]] = set()
    reported_total_count = 0
    page_size = 100
    page_limit = 10

    for page in range(1, page_limit + 1):
        runs_doc = _api_json(
            api_url, token,
            f"/repos/{repository}/actions/runs?{query}&page={page}",
        )
        if not isinstance(runs_doc, dict):
            raise ArtifactError("GitHub returned a malformed repository workflow-run listing")

        runs = runs_doc.get("workflow_runs")
        total_count = runs_doc.get("total_count")
        if not isinstance(runs, list):
            raise ArtifactError("GitHub repository workflow-run list is malformed")
        if isinstance(total_count, bool) or not isinstance(total_count, int) or total_count < 0:
            raise ArtifactError("GitHub repository workflow-run total_count is invalid")
        if total_count < len(runs) or len(runs) > page_size:
            raise ArtifactError("GitHub repository workflow-run page has inconsistent pagination")

        reported_total_count = max(reported_total_count, total_count)

        for run in runs:
            if not isinstance(run, dict):
                continue

            producer_path = run.get("path")
            if producer_path not in paths:
                continue

            run_id = str(run.get("id") or "")
            run_attempt = str(run.get("run_attempt") or "")
            if not run_id.isdigit() or int(run_id) <= 0:
                continue
            if not run_attempt.isdigit() or int(run_attempt) <= 0:
                continue

            identity = (run_id, run_attempt)
            if identity not in seen_runs:
                seen_runs.add(identity)
                run_rows.append((run, producer_path))

        if len(run_rows) >= 60:
            break
        if not runs or page * page_size >= total_count:
            break
        if len(runs) < page_size:
            raise ArtifactError("GitHub returned a short workflow-run page before the final page")
    else:
        if reported_total_count > page_limit * page_size and len(run_rows) < 60:
            raise ArtifactError(
                "GitHub's 1,000-result repository run search limit was reached "
                "before enough approved workflow runs were found"
            )

    run_rows.sort(
        key=lambda item: (str(item[0].get("created_at", "")), int(item[0].get("id") or 0)),
        reverse=True,
    )
    for run, producer_path in run_rows[:60]:
        run_id = str(run.get("id", ""))
        if not run_id.isdigit() or run_id == current_run_id:
            continue
        if run.get("status") != "completed" or run.get("head_branch") != branch:
            continue
        if run.get("event") in ("pull_request", "pull_request_target"):
            continue
        if run.get("path") is not None and run.get("path") != producer_path:
            continue
        run_attempt = str(run.get("run_attempt") or "")
        head_sha = run.get("head_sha")
        if not run_attempt.isdigit() or int(run_attempt) <= 0:
            continue
        if not isinstance(head_sha, str) or not re.fullmatch(r"[0-9a-f]{40}", head_sha):
            continue
        head_repository = run.get("head_repository")
        base_repository = run.get("repository")
        if not isinstance(head_repository, dict) or not isinstance(base_repository, dict):
            continue
        if str(head_repository.get("full_name") or "").casefold() != repository.casefold():
            continue
        if str(base_repository.get("full_name") or "").casefold() != repository.casefold():
            continue

        jobs_doc = _api_json(
            api_url, token,
            f"/repos/{repository}/actions/runs/{run_id}/attempts/{run_attempt}/jobs?per_page=100",
        )
        jobs = jobs_doc.get("jobs", []) if isinstance(jobs_doc, dict) else []
        if not isinstance(jobs, list):
            continue
        eligible = False
        for job in jobs:
            if not isinstance(job, dict) or not _matches_worker_job_name(job.get("name")):
                continue
            if job.get("status") != "completed" or job.get("conclusion") != "success":
                continue
            if job.get("run_attempt") is not None and str(job.get("run_attempt")) != run_attempt:
                continue
            steps = job.get("steps", [])
            if any(
                isinstance(step, dict)
                and step.get("name") == WORKER_UPLOAD_STEP_NAME
                and step.get("status") == "completed"
                and step.get("conclusion") == "success"
                for step in steps
            ):
                eligible = True
                break
        if not eligible:
            continue

        artifact_doc = _api_json(
            api_url, token, f"/repos/{repository}/actions/runs/{run_id}/artifacts?per_page=100"
        )
        artifacts = artifact_doc.get("artifacts", []) if isinstance(artifact_doc, dict) else []
        if not isinstance(artifacts, list):
            continue
        expected_name = _attempt_artifact_name(run_id, run_attempt)
        for artifact in artifacts:
            if not isinstance(artifact, dict) or artifact.get("name") != expected_name:
                continue
            size = artifact.get("size_in_bytes")
            if (
                artifact.get("expired") is not False
                or isinstance(size, bool)
                or not isinstance(size, int)
                or size <= 0
            ):
                continue
            artifact_id = str(artifact.get("id") or "")
            if not artifact_id.isdigit() or int(artifact_id) <= 0:
                continue
            artifact_run = artifact.get("workflow_run")
            if not isinstance(artifact_run, dict) or str(artifact_run.get("id")) != run_id:
                continue
            if artifact_run.get("head_branch") != branch or artifact_run.get("head_sha") != head_sha:
                continue
            if artifact_run.get("run_attempt") is not None and str(artifact_run["run_attempt"]) != run_attempt:
                continue
            if artifact_run.get("path") is not None and artifact_run.get("path") != producer_path:
                continue
            digest = artifact.get("digest") or ""
            if digest and not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
                continue
            return {
                "found": "true",
                "run_id": run_id,
                "run_attempt": run_attempt,
                "commit_sha": head_sha,
                "artifact_id": artifact_id,
                "artifact_digest": digest,
                "artifact_name": expected_name,
                "workflow_path": producer_path,
            }
    return None



def append_github_output(values: dict[str, str]) -> None:
    output_path = os.environ.get("GITHUB_OUTPUT")
    if output_path:
        with open(output_path, "a", encoding="utf-8") as stream:
            for key, value in values.items():
                stream.write(f"{key}={value}\n")


def cmd_prepare(args: argparse.Namespace) -> int:
    environment = _read_json(args.environment_json)
    prepared = prepare_inputs(args.repo_root, environment)
    _write_json(args.output, prepared)
    print(f"ARM64_CUDA_INPUT_FINGERPRINT={prepared['input_fingerprint_sha256']}")
    print(f"ARM64_CUDA_INPUT_FILES={len(prepared['inputs']['source_files'])}")
    return 0


def cmd_create(args: argparse.Namespace) -> int:
    inputs = _read_json(args.inputs)
    manifest = create_manifest(
        inputs, args.worker, repository=args.repository,
        run_id=args.run_id, attempt=args.attempt, ref=args.ref,
        commit_sha=args.commit_sha, nvcc_version=args.nvcc_version,
        workflow_ref=args.workflow_ref,
    )
    _write_json(args.manifest, manifest)
    print(f"ARM64_CUDA_WORKER_SHA256={manifest['artifact']['sha256']}")
    print(f"ARM64_CUDA_WORKER_INPUT_FINGERPRINT={manifest['input_fingerprint_sha256']}")
    print(f"ARM64_CUDA_WORKFLOW_PATH={manifest['origin']['workflow_path']}")
    return 0



def cmd_verify(args: argparse.Namespace) -> int:
    expected = _read_json(args.inputs)
    manifest, _, migrated = _load_candidate_manifest(
        expected, args.manifest, args.worker,
        artifact_id=args.expected_artifact_id,
        artifact_digest=args.expected_artifact_digest,
        workflow_path=args.expected_workflow_path,
        expected_run_id=args.expected_run_id,
        expected_attempt=args.expected_attempt,
        expected_ref=args.expected_ref,
        expected_repository=args.expected_repository,
        expected_commit_sha=args.expected_commit_sha,
    )
    if migrated:
        print("LEGACY_MIGRATION_ACCEPTED_COPY_ONLY: original downloaded manifest was not modified")
    print("REUSE_ACCEPTED: verified Windows ARM64 CUDA worker component artifact")
    return 0



def cmd_verify_package(args: argparse.Namespace) -> int:
    manifest = _read_json(args.manifest)
    verify_package(
        args.repo_root, manifest, args.worker, args.cuda_architectures,
        expected_repository=args.expected_repository, expected_ref=args.expected_ref,
    )
    print("PASS: packaged Windows ARM64 CUDA worker provenance, source and PE machine verified")
    return 0


def cmd_record_reuse(args: argparse.Namespace) -> int:
    expected = _read_json(args.inputs)
    expected_name = _attempt_artifact_name(args.source_run_id, args.source_attempt)
    if args.source_artifact_name != expected_name:
        raise ArtifactError("selected source artifact name does not match its run and attempt")
    if not args.source_artifact_id.isdigit() or int(args.source_artifact_id) <= 0:
        raise ArtifactError("selected source artifact ID is invalid")

    source_path = _validate_workflow_path(args.source_workflow_path, "selected source")
    current_path = _workflow_path_from_ref(
        args.current_workflow_ref, args.repository, expected_ref=args.ref
    )
    manifest, source_manifest_sha, migrated = _load_candidate_manifest(
        expected, args.source_manifest, args.source_worker,
        artifact_id=args.source_artifact_id,
        artifact_digest=args.source_artifact_digest,
        workflow_path=source_path,
        expected_run_id=args.source_run_id,
        expected_attempt=args.source_attempt,
        expected_ref=args.ref,
        expected_repository=args.repository,
        expected_commit_sha=args.source_commit_sha,
    )

    destination = args.output_directory
    temporary = destination.with_name(destination.name + ".reuse-tmp-" + args.current_run_id)
    if destination.exists() or temporary.exists():
        raise ArtifactError("refusing to overwrite an existing ARM64 CUDA worker output directory")
    temporary.mkdir(parents=True, exist_ok=False)
    try:
        worker_target = temporary / "rdt_whisper_worker_cuda.exe"
        shutil.copyfile(args.source_worker, worker_target)
        manifest = copy.deepcopy(manifest)
        manifest.setdefault("reuse_history", []).append({
            "source_run_id": args.source_run_id,
            "source_attempt": args.source_attempt,
            "source_artifact_id": args.source_artifact_id,
            "source_artifact_digest": args.source_artifact_digest,
            "source_artifact_name": args.source_artifact_name,
            "source_manifest_sha256": source_manifest_sha,
            "source_workflow_path": source_path,
            "consumed_by_run_id": args.current_run_id,
            "consumed_by_attempt": args.current_attempt,
            "consumed_by_workflow_path": current_path,
        })
        manifest["artifact_produced_in"] = {
            "run_id": args.current_run_id,
            "run_attempt": args.current_attempt,
            "ref": args.ref,
            "commit_sha": args.current_commit_sha,
            "workflow_path": current_path,
        }
        manifest["artifact_name"] = _attempt_artifact_name(
            args.current_run_id, args.current_attempt
        )
        _write_json(temporary / "rdt_whisper_worker_cuda.manifest.json", manifest)
        verify_artifact(
            expected, manifest, worker_target,
            expected_run_id=args.current_run_id,
            expected_attempt=args.current_attempt,
            expected_ref=args.ref,
            expected_repository=args.repository,
            expected_commit_sha=args.current_commit_sha,
            expected_workflow_path=current_path,
        )
        temporary.replace(destination)
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise

    if migrated:
        print("LEGACY_MIGRATION_WRITTEN_TO_NEW_COPY: source artifact remains unchanged")
    print(
        "REUSE_ACCEPTED: source run " + args.source_run_id
        + " attempt " + args.source_attempt
        + " artifact " + args.source_artifact_id
        + " from " + source_path
    )
    return 0



def cmd_select(args: argparse.Namespace) -> int:
    values = {
        "found": "false", "run_id": "", "run_attempt": "",
        "commit_sha": "", "artifact_id": "", "artifact_digest": "",
        "artifact_name": "", "workflow_path": "",
    }
    try:
        paths = tuple(args.workflow_path) if args.workflow_path else WORKFLOW_PATHS
        candidate = find_candidate(
            api_url=args.api_url, token=args.token,
            repository=args.repository, branch=args.branch,
            current_run_id=args.current_run_id, workflow_paths=paths,
        )
        if candidate:
            values.update(candidate)
            print(
                "REUSE_CANDIDATE: run=" + values["run_id"]
                + " artifact=" + values["artifact_id"]
                + " workflow=" + values["workflow_path"]
            )
        else:
            print("REUSE_UNAVAILABLE: no prior verified ARM64 CUDA worker; a native build will run.")
    except (ArtifactError, urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError, ValueError) as exc:
        print(f"REUSE_UNAVAILABLE: candidate discovery failed safely ({type(exc).__name__}): {exc}")
    append_github_output(values)
    return 0



def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    prepare = sub.add_parser("prepare")
    prepare.add_argument("--repo-root", type=pathlib.Path, required=True)
    prepare.add_argument("--environment-json", type=pathlib.Path, required=True)
    prepare.add_argument("--output", type=pathlib.Path, required=True)
    prepare.set_defaults(func=cmd_prepare)

    create = sub.add_parser("create")
    create.add_argument("--inputs", type=pathlib.Path, required=True)
    create.add_argument("--worker", type=pathlib.Path, required=True)
    create.add_argument("--manifest", type=pathlib.Path, required=True)
    create.add_argument("--repository", required=True)
    create.add_argument("--run-id", required=True)
    create.add_argument("--attempt", required=True)
    create.add_argument("--ref", required=True)
    create.add_argument("--commit-sha", required=True)
    create.add_argument("--nvcc-version", required=True)
    create.add_argument("--workflow-ref", default=os.environ.get("GITHUB_WORKFLOW_REF", ""))
    create.set_defaults(func=cmd_create)

    verify = sub.add_parser("verify")
    verify.add_argument("--inputs", type=pathlib.Path, required=True)
    verify.add_argument("--manifest", type=pathlib.Path, required=True)
    verify.add_argument("--worker", type=pathlib.Path, required=True)
    verify.add_argument("--expected-run-id", required=True)
    verify.add_argument("--expected-attempt", required=True)
    verify.add_argument("--expected-ref", required=True)
    verify.add_argument("--expected-repository", required=True)
    verify.add_argument("--expected-commit-sha", required=True)
    verify.add_argument("--expected-artifact-id", required=True)
    verify.add_argument("--expected-artifact-digest", required=True)
    verify.add_argument("--expected-workflow-path", choices=WORKFLOW_PATHS, required=True)
    verify.set_defaults(func=cmd_verify)

    package = sub.add_parser("verify-package")
    package.add_argument("--repo-root", type=pathlib.Path, required=True)
    package.add_argument("--manifest", type=pathlib.Path, required=True)
    package.add_argument("--worker", type=pathlib.Path, required=True)
    package.add_argument("--cuda-architectures", required=True)
    package.add_argument("--expected-repository", required=True)
    package.add_argument("--expected-ref", required=True)
    package.set_defaults(func=cmd_verify_package)

    record = sub.add_parser("record-reuse")
    record.add_argument("--inputs", type=pathlib.Path, required=True)
    record.add_argument("--source-manifest", type=pathlib.Path, required=True)
    record.add_argument("--source-worker", type=pathlib.Path, required=True)
    record.add_argument("--output-directory", type=pathlib.Path, required=True)
    record.add_argument("--source-run-id", required=True)
    record.add_argument("--source-attempt", required=True)
    record.add_argument("--source-commit-sha", required=True)
    record.add_argument("--source-artifact-id", required=True)
    record.add_argument("--source-artifact-digest", required=True)
    record.add_argument("--source-artifact-name", required=True)
    record.add_argument("--source-workflow-path", choices=WORKFLOW_PATHS, required=True)
    record.add_argument("--current-run-id", required=True)
    record.add_argument("--current-attempt", required=True)
    record.add_argument("--current-commit-sha", required=True)
    record.add_argument("--ref", required=True)
    record.add_argument("--repository", required=True)
    record.add_argument("--current-workflow-ref", default=os.environ.get("GITHUB_WORKFLOW_REF", ""))
    record.set_defaults(func=cmd_record_reuse)

    select = sub.add_parser("select")
    select.add_argument("--api-url", default=os.environ.get("GITHUB_API_URL", "https://api.github.com"))
    select.add_argument("--token", default=os.environ.get("GITHUB_TOKEN", ""))
    select.add_argument("--repository", default=os.environ.get("GITHUB_REPOSITORY", ""))
    select.add_argument("--branch", default=os.environ.get("GITHUB_REF_NAME", ""))
    select.add_argument("--current-run-id", default=os.environ.get("GITHUB_RUN_ID", ""))
    select.add_argument("--workflow-path", action="append", choices=WORKFLOW_PATHS)
    select.set_defaults(func=cmd_select)
    return parser



def main() -> int:
    args = build_parser().parse_args()
    try:
        return args.func(args)
    except (ArtifactError, OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
