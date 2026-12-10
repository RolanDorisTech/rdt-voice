#!/usr/bin/env python3
"""Create, select, and verify provenance-bound Windows ARM64 CUDA worker artifacts.

The worker is a separately built component. Its cache identity includes its exact
source inputs, target configuration, CUDA installer identities, hosted runner image,
and compiler/toolchain versions. Application-only source changes do not invalidate it.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import shutil
import struct
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

SCHEMA = "rdt-windows-arm64-cuda-worker"
SCHEMA_VERSION = 2
ARTIFACT_NAME = "rdt-windows-arm64-cuda-worker"
WORKFLOW_PATH = ".github/workflows/windows-linux-native-qualification.yml"
WORKER_JOB_NAME = "Cross-build or safely reuse Windows ARM64 CUDA worker"
WORKER_UPLOAD_STEP_NAME = "Upload verified ARM64 CUDA worker"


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
    ".github/workflows/actions.lock",
    ".github/workflows/windows-arm64-installer.yml",
    ".github/workflows/windows-linux-native-qualification.yml",
    "rdt_connect/scripts/windows_arm64_cuda_worker_artifact.py",
    "backend/whisper_cpp/engine-pins.json",
    "backend/whisper_cpp/scripts/verify_engine_checkout.py",
)
SOURCE_DIRECTORIES = ("backend/whisper_cpp/worker",)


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


def _parse_cuda_architectures(value: str) -> list[str]:
    if not isinstance(value, str) or not value.strip():
        raise ArtifactError("RDT_CUDA_ARCHITECTURES is required; no CUDA target was selected")
    parts = [part.strip() for part in value.split(";")]
    if any(not part or not part.isdecimal() for part in parts):
        raise ArtifactError(
            "RDT_CUDA_ARCHITECTURES must be a semicolon-separated list of numeric CUDA architectures"
        )
    if len(set(parts)) != len(parts):
        raise ArtifactError("RDT_CUDA_ARCHITECTURES contains duplicate targets")
    return parts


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
    inputs["source_files"] = _source_inventory(root)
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
) -> dict[str, Any]:
    input_doc = _validate_inputs_manifest(inputs_manifest)
    _validate_repository_full_name(repository, "producer")
    _validate_run_identity(
        {"run_id": run_id, "run_attempt": attempt, "ref": ref, "commit_sha": commit_sha},
        "producer",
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
            "workflow_path": WORKFLOW_PATH,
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
    return history


def verify_artifact(
    expected_inputs: dict[str, Any], manifest: Any, worker: pathlib.Path, *,
    expected_run_id: str | None = None, expected_attempt: str | None = None,
    expected_ref: str | None = None, expected_repository: str | None = None,
    expected_commit_sha: str | None = None,
) -> None:
    expected_doc = _validate_inputs_manifest(expected_inputs)
    if not isinstance(manifest, dict) or manifest.get("schema") != SCHEMA or manifest.get("schema_version") != SCHEMA_VERSION:
        raise ArtifactError("candidate is not a schema-v2 Windows ARM64 CUDA worker artifact")
    candidate_inputs = manifest.get("inputs")
    candidate_fingerprint = manifest.get("input_fingerprint_sha256")
    if not isinstance(candidate_inputs, dict) or not isinstance(candidate_fingerprint, str):
        raise ArtifactError("candidate ARM64 CUDA worker input inventory is malformed")
    if _sha256_bytes(_canonical_json(candidate_inputs)) != candidate_fingerprint:
        raise ArtifactError("candidate ARM64 CUDA worker manifest fingerprint is invalid")
    if candidate_fingerprint != expected_doc["input_fingerprint_sha256"]:
        raise ArtifactError("candidate ARM64 CUDA worker input fingerprint mismatch")
    if candidate_inputs != expected_doc["inputs"]:
        raise ArtifactError("candidate ARM64 CUDA worker input inventory mismatch")
    produced = _validate_run_identity(
        manifest.get("artifact_produced_in"), "candidate artifact producer", expected_ref=expected_ref
    )
    if expected_run_id is not None and produced["run_id"] != expected_run_id:
        raise ArtifactError("candidate manifest run identity does not match the selected artifact run")
    if expected_attempt is not None and produced["run_attempt"] != expected_attempt:
        raise ArtifactError("candidate manifest attempt does not match the selected artifact attempt")
    if expected_commit_sha is not None and produced["commit_sha"] != expected_commit_sha:
        raise ArtifactError("candidate manifest commit SHA does not match the selected workflow run")
    expected_artifact_name = _attempt_artifact_name(produced["run_id"], produced["run_attempt"])
    if manifest.get("artifact_name") != expected_artifact_name:
        raise ArtifactError("candidate worker artifact name does not match its run and attempt identity")
    record = manifest.get("artifact")
    if not isinstance(record, dict):
        raise ArtifactError("candidate worker artifact record is missing")
    actual = _artifact_record(worker)
    if record != actual:
        raise ArtifactError("candidate worker hash, size, filename or PE architecture does not match its manifest")
    history = _validate_reuse_history(manifest.get("reuse_history"))
    origin = manifest.get("origin")
    if not isinstance(origin, dict) or origin.get("workflow_path") != WORKFLOW_PATH:
        raise ArtifactError("candidate worker was not produced by the native qualification workflow")
    repository = origin.get("repository")
    if not isinstance(repository, str) or not repository:
        raise ArtifactError("candidate worker origin repository is malformed")
    if expected_repository is not None and repository.casefold() != expected_repository.casefold():
        raise ArtifactError("candidate worker origin repository does not match this repository")
    _validate_run_identity(origin, "candidate artifact origin", expected_ref=expected_ref)
    for index, item in enumerate(history):
        if not isinstance(item, dict):
            raise ArtifactError(f"candidate worker reuse history entry {index} is malformed")
        for key in ("source_run_id", "source_attempt", "source_artifact_id", "consumed_by_run_id", "consumed_by_attempt"):
            if not str(item.get(key, "")).isdigit():
                raise ArtifactError(f"candidate worker reuse history entry {index} has invalid {key}")
        expected_source_name = _attempt_artifact_name(
            str(item.get("source_run_id", "")), str(item.get("source_attempt", ""))
        )
        if item.get("source_artifact_name") != expected_source_name:
            raise ArtifactError(f"candidate worker reuse history entry {index} has an unexpected artifact name")
        digest = item.get("source_manifest_sha256")
        if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise ArtifactError(f"candidate worker reuse history entry {index} has an invalid manifest digest")
    if not isinstance(manifest.get("nvcc_version"), str) or "release 13.5" not in manifest["nvcc_version"]:
        raise ArtifactError("candidate worker manifest does not prove the pinned CUDA compiler version")


def verify_package(
    repo_root: pathlib.Path, manifest: Any, worker: pathlib.Path, cuda_architectures: str,
    *, expected_repository: str | None = None, expected_ref: str | None = None,
) -> None:
    input_doc = _validate_inputs_manifest(manifest)
    inputs = input_doc["inputs"]
    expected_architectures = _parse_cuda_architectures(cuda_architectures)
    if inputs.get("cuda_architectures") != expected_architectures:
        raise ArtifactError("packaged CUDA worker architectures do not match the current release configuration")
    current_entries = _source_inventory(repo_root.resolve(strict=True))
    if inputs.get("source_files") != current_entries:
        raise ArtifactError("packaged CUDA worker was built from different source files")
    pins = _read_json(_regular_file(repo_root.resolve(strict=True), "backend/whisper_cpp/engine-pins.json"))
    if inputs.get("whisper_cpp_commit") != pins.get("source_commit"):
        raise ArtifactError("packaged CUDA worker uses a different whisper.cpp source pin")
    if inputs.get("cuda_version") != CUDA_VERSION or inputs.get("architecture") != "ARM64":
        raise ArtifactError("packaged CUDA worker target or toolkit version is incompatible")
    runner = inputs.get("runner")
    toolchain = inputs.get("toolchain")
    installer_md5 = inputs.get("cuda_installer_md5")
    if not isinstance(runner, dict) or not isinstance(toolchain, dict) or not isinstance(installer_md5, dict):
        raise ArtifactError("packaged CUDA worker runner, toolchain or installer provenance is missing")
    if not isinstance(manifest.get("nvcc_version"), str) or "release 13.5" not in manifest["nvcc_version"]:
        raise ArtifactError("packaged CUDA worker does not identify the CUDA 13.5 compiler")
    origin = manifest.get("origin")
    if not isinstance(origin, dict) or origin.get("workflow_path") != WORKFLOW_PATH:
        raise ArtifactError("packaged CUDA worker origin workflow is invalid")
    repository = origin.get("repository")
    if not isinstance(repository, str) or not repository:
        raise ArtifactError("packaged CUDA worker origin repository is invalid")
    if expected_repository is not None and repository.casefold() != expected_repository.casefold():
        raise ArtifactError("packaged CUDA worker origin repository does not match this repository")
    _validate_run_identity(origin, "packaged CUDA worker origin", expected_ref=expected_ref)
    produced = _validate_run_identity(
        manifest.get("artifact_produced_in"), "packaged CUDA worker producer", expected_ref=expected_ref
    )
    if manifest.get("artifact_name") != _attempt_artifact_name(produced["run_id"], produced["run_attempt"]):
        raise ArtifactError("packaged CUDA worker artifact name does not match its run and attempt")
    _validate_reuse_history(manifest.get("reuse_history"))
    record = manifest.get("artifact")
    if record != _artifact_record(worker):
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
    current_run_id: str, workflow_path: str = WORKFLOW_PATH,
) -> dict[str, str] | None:
    _validate_repository_full_name(repository, "candidate selection")
    if not token or not branch or not current_run_id.isdigit() or int(current_run_id) <= 0:
        raise ArtifactError("GitHub artifact selection context is incomplete")
    if branch.startswith("refs/") or not branch.strip():
        raise ArtifactError("artifact reuse is restricted to a named branch")
    query = urllib.parse.urlencode({"branch": branch, "per_page": 100})
    workflow = urllib.parse.quote(workflow_path, safe="/")
    runs_doc = _api_json(api_url, token, f"/repos/{repository}/actions/workflows/{workflow}/runs?{query}")
    runs = runs_doc.get("workflow_runs", []) if isinstance(runs_doc, dict) else []
    if not isinstance(runs, list):
        raise ArtifactError("GitHub returned a malformed workflow run listing")
    runs = [item for item in runs if isinstance(item, dict)]
    runs.sort(key=lambda item: (str(item.get("created_at", "")), int(item.get("id") or 0)), reverse=True)
    for run in runs[:30]:
        run_id = str(run.get("id", ""))
        if run_id == current_run_id or not run_id.isdigit():
            continue
        if run.get("status") != "completed" or run.get("head_branch") != branch:
            continue
        ref = run.get("head_branch")
        head_sha = run.get("head_sha")
        run_attempt = str(run.get("run_attempt") or "")
        if not isinstance(ref, str) or not ref or not run_attempt.isdigit() or int(run_attempt) <= 0:
            continue
        if not isinstance(head_sha, str) or len(head_sha) != 40 or any(ch not in "0123456789abcdef" for ch in head_sha):
            continue
        head_repository = run.get("head_repository")
        base_repository = run.get("repository")
        if not isinstance(head_repository, dict) or not isinstance(base_repository, dict):
            continue
        if str(head_repository.get("full_name") or "").casefold() != repository.casefold():
            continue
        if str(base_repository.get("full_name") or "").casefold() != repository.casefold():
            continue

        # Component reuse is intentionally independent of the overall run conclusion.
        # A later installer/signing/other-architecture failure must not discard a
        # successfully built worker. Require this exact component job and its upload step.
        jobs_doc = _api_json(
            api_url, token,
            f"/repos/{repository}/actions/runs/{run_id}/attempts/{run_attempt}/jobs?per_page=100",
        )
        jobs = jobs_doc.get("jobs", []) if isinstance(jobs_doc, dict) else []
        if not isinstance(jobs, list):
            continue
        eligible_job = None
        for job in jobs:
            if not isinstance(job, dict) or not _matches_worker_job_name(job.get("name")):
                continue
            if job.get("status") != "completed" or job.get("conclusion") != "success":
                continue
            job_attempt = job.get("run_attempt")
            if job_attempt is not None and str(job_attempt) != run_attempt:
                continue
            steps = job.get("steps", [])
            if any(
                isinstance(step, dict)
                and step.get("name") == WORKER_UPLOAD_STEP_NAME
                and step.get("conclusion") == "success"
                for step in steps
            ):
                eligible_job = job
                break
        if eligible_job is None:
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
            if artifact.get("expired") is not False or isinstance(size, bool) or not isinstance(size, int) or size <= 0:
                continue
            artifact_id = str(artifact.get("id") or "")
            if not artifact_id.isdigit() or int(artifact_id) <= 0:
                continue
            workflow_run = artifact.get("workflow_run")
            if not isinstance(workflow_run, dict) or str(workflow_run.get("id")) != run_id:
                continue
            if workflow_run.get("head_branch") != branch or workflow_run.get("head_sha") != head_sha:
                continue
            artifact_attempt = workflow_run.get("run_attempt")
            if artifact_attempt is not None and str(artifact_attempt) != run_attempt:
                continue
            return {
                "found": "true",
                "run_id": run_id,
                "run_attempt": run_attempt,
                "commit_sha": head_sha,
                "artifact_id": artifact_id,
                "artifact_name": expected_name,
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
        inputs, args.worker, repository=args.repository, run_id=args.run_id,
        attempt=args.attempt, ref=args.ref, commit_sha=args.commit_sha,
        nvcc_version=args.nvcc_version,
    )
    _write_json(args.manifest, manifest)
    print(f"ARM64_CUDA_WORKER_SHA256={manifest['artifact']['sha256']}")
    print(f"ARM64_CUDA_WORKER_INPUT_FINGERPRINT={manifest['input_fingerprint_sha256']}")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    expected = _read_json(args.inputs)
    manifest = _read_json(args.manifest)
    verify_artifact(
        expected, manifest, args.worker,
        expected_run_id=args.expected_run_id, expected_attempt=args.expected_attempt,
        expected_ref=args.expected_ref, expected_repository=args.expected_repository,
        expected_commit_sha=args.expected_commit_sha,
    )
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
    manifest = _read_json(args.source_manifest)
    expected_source_name = _attempt_artifact_name(args.source_run_id, args.source_attempt)
    if args.source_artifact_name != expected_source_name:
        raise ArtifactError("selected source artifact name does not match its run and attempt")
    if not args.source_artifact_id.isdigit() or int(args.source_artifact_id) <= 0:
        raise ArtifactError("selected source artifact ID is invalid")
    verify_artifact(
        expected, manifest, args.source_worker,
        expected_run_id=args.source_run_id, expected_attempt=args.source_attempt,
        expected_ref=args.ref, expected_repository=args.repository,
        expected_commit_sha=args.source_commit_sha,
    )
    source_manifest_sha = hashlib.sha256(args.source_manifest.read_bytes()).hexdigest()
    destination = args.output_directory
    temporary = destination.with_name(destination.name + ".reuse-tmp-" + args.current_run_id)
    if destination.exists() or temporary.exists():
        raise ArtifactError("refusing to overwrite an existing ARM64 CUDA worker output directory")
    temporary.mkdir(parents=True, exist_ok=False)
    try:
        worker_target = temporary / "rdt_whisper_worker_cuda.exe"
        shutil.copyfile(args.source_worker, worker_target)
        manifest.setdefault("reuse_history", []).append({
            "source_run_id": args.source_run_id,
            "source_attempt": args.source_attempt,
            "source_artifact_id": args.source_artifact_id,
            "source_artifact_name": args.source_artifact_name,
            "source_manifest_sha256": source_manifest_sha,
            "consumed_by_run_id": args.current_run_id,
            "consumed_by_attempt": args.current_attempt,
        })
        manifest["artifact_produced_in"] = {
            "run_id": args.current_run_id,
            "run_attempt": args.current_attempt,
            "ref": args.ref,
            "commit_sha": args.current_commit_sha,
        }
        manifest["artifact_name"] = _attempt_artifact_name(args.current_run_id, args.current_attempt)
        _write_json(temporary / "rdt_whisper_worker_cuda.manifest.json", manifest)
        verify_artifact(
            expected, manifest, worker_target, expected_run_id=args.current_run_id,
            expected_attempt=args.current_attempt, expected_ref=args.ref,
            expected_repository=args.repository, expected_commit_sha=args.current_commit_sha,
        )
        temporary.replace(destination)
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    print(
        "REUSE_ACCEPTED: reused source run " + args.source_run_id
        + " attempt " + args.source_attempt
        + " artifact " + args.source_artifact_id
    )
    return 0


def cmd_select(args: argparse.Namespace) -> int:
    values = {"found": "false", "run_id": "", "run_attempt": "", "commit_sha": "", "artifact_id": "", "artifact_name": ""}
    try:
        candidate = find_candidate(
            api_url=args.api_url, token=args.token, repository=args.repository,
            branch=args.branch, current_run_id=args.current_run_id,
            workflow_path=args.workflow_path,
        )
        if candidate:
            values.update(candidate)
            print(
                "REUSE_CANDIDATE: run=" + values["run_id"]
                + " artifact=" + values["artifact_id"]
            )
        else:
            print("REUSE_UNAVAILABLE: no previous ARM64 CUDA worker artifact; a native build will run.")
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
    verify.set_defaults(func=cmd_verify)

    verify_package_parser = sub.add_parser("verify-package")
    verify_package_parser.add_argument("--repo-root", type=pathlib.Path, required=True)
    verify_package_parser.add_argument("--manifest", type=pathlib.Path, required=True)
    verify_package_parser.add_argument("--worker", type=pathlib.Path, required=True)
    verify_package_parser.add_argument("--cuda-architectures", required=True)
    verify_package_parser.add_argument("--expected-repository", required=True)
    verify_package_parser.add_argument("--expected-ref", required=True)
    verify_package_parser.set_defaults(func=cmd_verify_package)

    record = sub.add_parser("record-reuse")
    record.add_argument("--inputs", type=pathlib.Path, required=True)
    record.add_argument("--source-manifest", type=pathlib.Path, required=True)
    record.add_argument("--source-worker", type=pathlib.Path, required=True)
    record.add_argument("--output-directory", type=pathlib.Path, required=True)
    record.add_argument("--source-run-id", required=True)
    record.add_argument("--source-attempt", required=True)
    record.add_argument("--source-commit-sha", required=True)
    record.add_argument("--source-artifact-id", required=True)
    record.add_argument("--source-artifact-name", required=True)
    record.add_argument("--current-run-id", required=True)
    record.add_argument("--current-attempt", required=True)
    record.add_argument("--current-commit-sha", required=True)
    record.add_argument("--ref", required=True)
    record.add_argument("--repository", required=True)
    record.set_defaults(func=cmd_record_reuse)

    select = sub.add_parser("select")
    select.add_argument("--api-url", default=os.environ.get("GITHUB_API_URL", "https://api.github.com"))
    select.add_argument("--token", default=os.environ.get("GITHUB_TOKEN", ""))
    select.add_argument("--repository", default=os.environ.get("GITHUB_REPOSITORY", ""))
    select.add_argument("--branch", default=os.environ.get("GITHUB_REF_NAME", ""))
    select.add_argument("--current-run-id", default=os.environ.get("GITHUB_RUN_ID", ""))
    select.add_argument("--workflow-path", default=WORKFLOW_PATH)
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
