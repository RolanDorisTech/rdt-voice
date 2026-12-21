#!/usr/bin/env python3
"""Create, select, verify, and stage seven-day reusable native backend bundles.

The final application installer is always rebuilt from the current commit. Only
platform-native backend resources are reused, and only when the exact tracked
build inputs and runner/toolchain contract match.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import pathlib
import re
import platform
import shutil
import stat
import tarfile
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from typing import Any

SCHEMA = "rdt-connect-native-backend-bundle"
SCHEMA_VERSION = 1
VULKAN_SELECTOR_PATCH_PATH = "backend/whisper_cpp/worker/patches/ggml-vulkan-physical-selector-v1.patch"
DEFAULT_WORKFLOW_PATH = ".github/workflows/windows-linux-native-qualification.yml"
TARGETS = {
    ("linux", "x64"): "rdt-connect-backend-bundle-linux-x64",
    ("linux", "ARM64"): "rdt-connect-backend-bundle-linux-ARM64",
    ("windows", "x64"): "rdt-connect-backend-bundle-windows-x64",
    ("windows", "ARM64"): "rdt-connect-backend-bundle-windows-ARM64",
}
BUNDLE_PATHS = {
    "linux": [
        "rdt_connect/src-tauri/resources/linux-third-party-notices",
        "rdt_connect/src-tauri/resources/rdt_voice_backend",
    ],
    "windows": [
        "rdt_connect/src-tauri/resources/rdt_voice_backend",
        "rdt_connect/src-tauri/resources/windows-third-party-notices",
        "rdt_connect/src-tauri/resources/windows_installation_guide",
    ],
}
SOURCE_PATHS = {
    "linux": [
        ".github/workflows/actions.lock",
        "LICENSE",
        "LICENSE_HISTORY.md",
        "backend/linux/server.py",
        "backend/linux/media_tools.py",
        "backend/linux/requirements-linux.txt",
        "backend/linux/runtime-package-roots.txt",
        "backend/linux/scripts/build-linux-ffmpeg.sh",
        "backend/linux/scripts/set-private-ffmpeg-rpath.sh",
        "backend/linux/scripts/stage_openmp_runtime.py",
        "backend/linux/scripts/collect_third_party_notices.py",
        "backend/whisper_cpp/__init__.py",
        "backend/whisper_cpp/engine-pins.json",
        "backend/whisper_cpp/engine.py",
        "backend/whisper_cpp/device_inventory.py",
        "backend/whisper_cpp/hardware",
        "backend/whisper_cpp/lifetime_statistics.py",
        "backend/whisper_cpp/model_registry.py",
        "backend/whisper_cpp/qualification_support.py",
        "backend/whisper_cpp/scripts/build-linux-worker.sh",
        "backend/whisper_cpp/scripts/verify_engine_checkout.py",
        "backend/whisper_cpp/stage_cuda_runtime.py",
        "backend/whisper_cpp/tests/fixtures/smoke-multilingual-16k-mono.wav",
        "backend/whisper_cpp/worker",
        "licenses/third-party",
        "rdt_connect/scripts/cuda_architecture_policy.py",
        "rdt_connect/scripts/native_backend_bundle_artifact.py",
        ".github/scripts/prepare-linux-worker-component.sh",
        "rdt_connect/scripts/native_backend_bundle_environment.py",
        "rdt_connect/scripts/native_backend_component_cache.py",
        "rdt_connect/scripts/prepare-linux-bundle.sh",
        "rdt_connect/scripts/prepare-linux-worker.sh",
    ],
    "windows": [
        "LICENSE",
        "LICENSE_HISTORY.md",
        ".github/config/windows-ffmpeg-pins.json",
        ".github/scripts/download-pinned-ffmpeg.ps1",
        ".github/scripts/fetch-pinned-whisper-source.ps1",
        ".github/workflows/actions.lock",
        "backend/whisper_cpp/__init__.py",
        "backend/whisper_cpp/engine-pins.json",
        "backend/whisper_cpp/engine.py",
        "backend/whisper_cpp/device_inventory.py",
        "backend/whisper_cpp/hardware",
        "backend/whisper_cpp/lifetime_statistics.py",
        "backend/whisper_cpp/model_registry.py",
        "backend/whisper_cpp/qualification_support.py",
        "backend/whisper_cpp/scripts/verify_engine_checkout.py",
        "backend/whisper_cpp/stage_cuda_runtime.py",
        "backend/whisper_cpp/tests/fixtures/smoke-multilingual-16k-mono.wav",
        "backend/whisper_cpp/worker",
        "backend/windows/engine.py",
        "backend/windows/media_tools.py",
        "backend/windows/model_registry.py",
        "backend/windows/requirements-windows.txt",
        "backend/windows/runtime-package-roots.txt",
        "backend/windows/scripts/collect_third_party_notices.py",
        "backend/windows/scripts/validate_windows_requirements_lock.py",
        "backend/windows/server.py",
        "licenses/third-party",
        "rdt_connect/scripts/cuda_architecture_policy.py",
        "rdt_connect/scripts/copy-msvc-runtime.ps1",
        "rdt_connect/scripts/native_backend_bundle_artifact.py",
        "rdt_connect/scripts/native_backend_bundle_environment.py",
        "rdt_connect/scripts/patch_windows_desktop_backend.py",
        "rdt_connect/scripts/prepare-windows-bundle.ps1",
        "rdt_connect/windows-package/guide",
    ],
}
TARGET_WORKFLOW_PATHS = {
    ("linux", "x64"): ".github/workflows/linux-native-qualification.yml",
    ("linux", "ARM64"): ".github/workflows/linux-native-qualification.yml",
    ("windows", "x64"): ".github/workflows/windows-x64-installer.yml",
    ("windows", "ARM64"): ".github/workflows/windows-arm64-installer.yml",
}
TARGET_EXTRA_SOURCE_PATHS = {
    ("linux", "x64"): [],
    ("linux", "ARM64"): [],
    ("windows", "x64"): [
        "backend/windows/requirements-windows-x64.txt",
    ],
    ("windows", "ARM64"): [
        ".github/scripts/build-windows-arm64-cuda-worker.ps1",
        ".github/scripts/prepare-windows-arm64-cuda-worker-inputs.ps1",
        "backend/windows/requirements-windows-arm64.txt",
        "rdt_connect/scripts/windows_arm64_cuda_worker_artifact.py",
        "rdt_connect/scripts/stage_windows_arm64_cuda_redist.py",
    ],
}


# One-time, narrowly pinned migration for the two Linux bundles produced by
# run 49441698224. The current packaging-only PATCHELF integration changes the
# workflow orchestration hash, not the backend worker inputs. These artifacts
# may cross that boundary only when every other source record, target,
# environment/toolchain field, producer identity and artifact ID match.
LEGACY_LINUX_PACKAGE_ONLY_REUSE = {
    "16840158652": {
        "run_id": "49441698224",
        "attempt": "1",
        "commit_sha": "ffd1843662d96ec10bb5182dc53f9979b2a68b0c",
        "architecture": "x64",
        "ref": "refs/heads/codex/r99-lf-linux-component-cache-20261211",
        "workflow_path": ".github/workflows/linux-native-qualification.yml",
        "size_bytes": 712696869,
    },
    "16843062600": {
        "run_id": "49441698224",
        "attempt": "1",
        "commit_sha": "ffd1843662d96ec10bb5182dc53f9979b2a68b0c",
        "architecture": "ARM64",
        "ref": "refs/heads/codex/r99-lf-linux-component-cache-20261211",
        "workflow_path": ".github/workflows/linux-native-qualification.yml",
        "size_bytes": 824276687,
    },
    "16997455196": {
        "run_id": "49790994006",
        "attempt": "1",
        "commit_sha": "908bb482133ca7440fcb4a3797b4d0bb8cde1001",
        "architecture": "x64",
        "ref": "refs/heads/codex/linux-legacy-actions-lock-exception-20261215",
        "workflow_path": ".github/workflows/linux-native-qualification.yml",
        "size_bytes": 712697195,
    },
    "16996178162": {
        "run_id": "49790994006",
        "attempt": "1",
        "commit_sha": "908bb482133ca7440fcb4a3797b4d0bb8cde1001",
        "architecture": "ARM64",
        "ref": "refs/heads/codex/linux-legacy-actions-lock-exception-20261215",
        "workflow_path": ".github/workflows/linux-native-qualification.yml",
        "size_bytes": 824277017,
    },
}
LEGACY_LINUX_PACKAGE_ONLY_RECENT_ARTIFACT_IDS = frozenset({
    "16997455196",
    "16996178162",
})
LEGACY_LINUX_PACKAGE_ONLY_RECENT_PRODUCER_SOURCE_ROWS = {
    ".github/workflows/actions.lock": {
        "sha256": "a84709c92c2e4849fef7874ad4985728d7de40c6e4012a5ca83aec76a615583b",
        "size_bytes": 6348
    },
    ".github/workflows/linux-native-qualification.yml": {
        "sha256": "5af765f2af1f8bbb270cb50c25bb5de0826f2e02b4919c33b0a0ad490a49658a",
        "size_bytes": 110528
    },
    "backend/whisper_cpp/model_registry.py": {
        "sha256": "2a71655bbaf5d50e8fd13d545f222c08e17648f7e0354a4d9479760eda41cc08",
        "size_bytes": 16554
    },
    "rdt_connect/scripts/native_backend_bundle_artifact.py": {
        "sha256": "7df5382845b053ac22a42dd98b2055b887173731c905f41d40a26b5786e61620",
        "size_bytes": 93119
    }
}
LEGACY_LINUX_PACKAGE_ONLY_IGNORED_PATHS = (
    ".github/workflows/linux-native-qualification.yml",
    "rdt_connect/scripts/native_backend_bundle_artifact.py",
    ".github/workflows/actions.lock",
)
LEGACY_LINUX_PACKAGE_ONLY_PRODUCER_SOURCE_ROWS = {
    ".github/workflows/actions.lock": {
        "sha256": "e03f576626eaae444b26c9994d2f9d8034ef65e604b72c2a978af3d431d7f08c",
        "size_bytes": 5903,
    },
    ".github/workflows/linux-native-qualification.yml": {
        "sha256": "94f1fd5ecaf17d336e159a87dc8323410457db1a2a5f11cae062de74a30e9dd8",
        "size_bytes": 72984,
    },
    "rdt_connect/scripts/native_backend_bundle_artifact.py": {
        "sha256": "799e050556652b9efccfe28f1a4a47f280ae18d65024d8b1c6cce7097e00bbb5",
        "size_bytes": 64112,
    },
}
LEGACY_LINUX_PACKAGE_ONLY_WORKFLOW_CURRENT_SHA256 = "f5b57535a5a3061c45f4e57810fe3d7b019d5c34ba04b601302bdd760f24d505"
LEGACY_LINUX_PACKAGE_ONLY_WORKFLOW_CURRENT_SIZE = 126219
LEGACY_LINUX_PACKAGE_ONLY_HELPER_SHA256 = "6069455c06aff3f8927ad11d7a25188a72e16ffc42c75ca54b30b47c85bfe822"
LEGACY_LINUX_PACKAGE_ONLY_CURRENT_SOURCE_ROWS = {
    ".github/workflows/actions.lock": {
        "sha256": "997d4aa4171f4ea981363a21a8233443d5f1aaf2028668aaaca432d4e8e75311",
        "size_bytes": 6434,
    },
    "backend/whisper_cpp/model_registry.py": {
        "sha256": "5dfad4825f6a4bfb55bd599475fd160dd857a733a6112725033bbf9d9caab487",
        "size_bytes": 17813,
    },
}


def source_paths_for_target(platform_name: str, architecture: str) -> list[str]:
    target = (platform_name, architecture)
    if target not in TARGETS:
        raise BundleArtifactError(f"unsupported native bundle target: {platform_name}/{architecture}")
    return sorted(
        set(SOURCE_PATHS[platform_name])
        | {TARGET_WORKFLOW_PATHS[target]}
        | set(TARGET_EXTRA_SOURCE_PATHS[target])
        | {VULKAN_SELECTOR_PATCH_PATH}
    )



class BundleArtifactError(ValueError):
    """Raised when a cached backend bundle cannot be trusted or reused."""


def _current_workflow_path() -> str:
    """Resolve the called workflow when running through workflow_call.

    In a reusable workflow, GITHUB_WORKFLOW_REF identifies the caller
    workflow. The explicit RDT_WORKFLOW_* values are supplied by each
    target workflow step and are validated against the current repository,
    ref, and commit before they can influence artifact provenance.
    """
    explicit_path = os.environ.get("RDT_WORKFLOW_FILE_PATH", "").strip()
    if explicit_path:
        candidate = pathlib.PurePosixPath(explicit_path)
        if (
            candidate.is_absolute()
            or ".." in candidate.parts
            or candidate.parts[:2] != (".github", "workflows")
            or candidate.suffix not in (".yml", ".yaml")
            or candidate.as_posix() != explicit_path
        ):
            raise BundleArtifactError(
                "RDT_WORKFLOW_FILE_PATH does not identify a safe workflow file"
            )

        relative = candidate.as_posix()
        repository = os.environ.get("GITHUB_REPOSITORY", "").strip()
        declared_repository = os.environ.get(
            "RDT_WORKFLOW_REPOSITORY", ""
        ).strip()
        ref = os.environ.get("GITHUB_REF", "").strip()
        declared_ref = os.environ.get("RDT_WORKFLOW_REF", "").strip()
        commit_sha = os.environ.get("GITHUB_SHA", "").strip()
        declared_sha = os.environ.get("RDT_WORKFLOW_SHA", "").strip()

        expected_ref = f"{repository}/{relative}@{ref}"
        if (
            not repository
            or declared_repository.casefold() != repository.casefold()
            or not ref.startswith("refs/")
            or declared_ref.casefold() != expected_ref.casefold()
            or not re.fullmatch(r"[0-9a-fA-F]{40}", commit_sha)
            or declared_sha.casefold() != commit_sha.casefold()
        ):
            raise BundleArtifactError(
                "Explicit called-workflow repository/ref/commit provenance "
                "does not match the current GitHub job"
            )
        return relative

    # Retain compatibility for jobs that execute a workflow directly.
    workflow_ref = os.environ.get("GITHUB_WORKFLOW_REF", "")
    if workflow_ref:
        workflow_file = workflow_ref.split("@", 1)[0]
        marker = ".github/workflows/"
        marker_index = workflow_file.find(marker)
        if marker_index >= 0:
            relative = workflow_file[marker_index:]
            candidate = pathlib.PurePosixPath(relative)
            if (
                not candidate.is_absolute()
                and ".." not in candidate.parts
                and candidate.parts[:2] == (".github", "workflows")
                and candidate.suffix in (".yml", ".yaml")
                and candidate.as_posix() == relative
            ):
                return relative
        raise BundleArtifactError(
            "GITHUB_WORKFLOW_REF does not identify a safe workflow file"
        )
    return DEFAULT_WORKFLOW_PATH


def _canonical_json(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _legacy_helper_source_sha256(source: bytes | None = None) -> str | None:
    """Hash this helper after replacing exactly one self-digest assignment."""
    payload = pathlib.Path(__file__).read_bytes() if source is None else source
    # Git for Windows may materialize this text file with CRLF endings.
    payload = payload.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    assignment_pattern = re.compile(
        rb'(?m)^LEGACY_LINUX_PACKAGE_ONLY_HELPER_SHA256 = "[0-9a-f]{64}"$'
    )
    matches = list(assignment_pattern.finditer(payload))
    if len(matches) != 1:
        return None
    normalized_assignment = (
        b'LEGACY_LINUX_PACKAGE_ONLY_HELPER_SHA256 = '
        b'"__RDT_LEGACY_HELPER_SELF_HASH__"'
    )
    normalized = assignment_pattern.sub(
        normalized_assignment,
        payload,
        count=1,
    )
    return _sha256_bytes(normalized)


def _sha256_file(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_json(path: pathlib.Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise BundleArtifactError(f"could not read JSON file {path}: {exc}") from exc


def _write_json(path: pathlib.Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def _safe_relative(value: str, label: str) -> pathlib.PurePosixPath:
    relative = pathlib.PurePosixPath(value)
    if not value or relative.is_absolute() or ".." in relative.parts or "\\" in value:
        raise BundleArtifactError(f"unsafe {label} path: {value!r}")
    if relative.as_posix() != value:
        raise BundleArtifactError(f"non-canonical {label} path: {value!r}")
    return relative


def _git(root: pathlib.Path, *args: str) -> bytes:
    import subprocess
    completed = subprocess.run(
        ["git", *args], cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False
    )
    if completed.returncode:
        raise BundleArtifactError(
            "git command failed: " + completed.stderr.decode("utf-8", errors="replace").strip()
        )
    return completed.stdout


def _source_inventory(root: pathlib.Path, source_paths: list[str]) -> list[list[object]]:
    if not source_paths:
        raise BundleArtifactError("no backend bundle source paths were supplied")
    for item in source_paths:
        _safe_relative(item, "source")
    raw = _git(root, "ls-files", "-s", "-z", "--", *source_paths)
    entries: list[list[object]] = []
    for record in raw.split(bytes([0])):
        if not record:
            continue
        metadata, raw_path = record.split(bytes([9]), 1)
        fields = metadata.decode("ascii").split()
        if len(fields) != 3 or fields[2] != "0":
            raise BundleArtifactError("unmerged or malformed Git index entry in backend bundle sources")
        mode, _object_id, _stage = fields
        relative = _safe_relative(os.fsdecode(raw_path), "tracked source")
        path = root.joinpath(*relative.parts)
        if mode == "160000":
            payload = _object_id.encode("ascii")
            kind = "gitlink"
        elif mode == "120000":
            if path.is_symlink():
                payload = os.fsencode(os.readlink(path))
            elif path.is_file():
                payload = path.read_bytes()
            else:
                raise BundleArtifactError(f"tracked symlink is missing: {relative.as_posix()}")
            kind = "symlink"
        elif mode in ("100644", "100755"):
            if path.is_symlink() or not path.is_file():
                raise BundleArtifactError(f"tracked source file is missing or unsafe: {relative.as_posix()}")
            payload = path.read_bytes()
            kind = "file"
        else:
            raise BundleArtifactError(f"unsupported Git mode {mode} for {relative.as_posix()}")
        entries.append([relative.as_posix(), mode, kind, _sha256_bytes(payload), len(payload)])
    if VULKAN_SELECTOR_PATCH_PATH in source_paths:
        patch_path = root / VULKAN_SELECTOR_PATCH_PATH
        if patch_path.is_symlink() or not patch_path.is_file():
            raise BundleArtifactError(
                "approved Vulkan selector patch is missing or unsafe: "
                + VULKAN_SELECTOR_PATCH_PATH
            )
        try:
            resolved_root = root.resolve(strict=True)
            resolved_patch = patch_path.resolve(strict=True)
            resolved_patch.relative_to(resolved_root)
        except (OSError, RuntimeError, ValueError) as exc:
            raise BundleArtifactError(
                "approved Vulkan selector patch resolves outside the repository"
            ) from exc

        existing_patch = next(
            (row for row in entries if row[0] == VULKAN_SELECTOR_PATCH_PATH),
            None,
        )
        if existing_patch is not None:
            if existing_patch[1] not in ("100644", "100755") or existing_patch[2] != "file":
                raise BundleArtifactError(
                    "approved Vulkan selector patch must be a regular tracked file"
                )
        else:
            payload = resolved_patch.read_bytes()
            mode = "100755" if resolved_patch.stat().st_mode & 0o111 else "100644"
            entries.append([
                VULKAN_SELECTOR_PATCH_PATH,
                mode,
                "file",
                _sha256_bytes(payload),
                len(payload),
            ])

    entries.sort(key=lambda row: str(row[0]))
    if not entries:
        raise BundleArtifactError("source inventory is empty; check --source-path values")
    tracked_paths = [str(row[0]) for row in entries]
    missing = [
        source for source in source_paths
        if not any(path == source or path.startswith(source.rstrip("/") + "/") for path in tracked_paths)
    ]
    if missing:
        raise BundleArtifactError("source inventory is missing required source path(s): " + ", ".join(missing))
    return entries


def _validate_source_inventory(value: Any) -> list[list[object]]:
    if not isinstance(value, list) or not value:
        raise BundleArtifactError("backend bundle source inventory is missing")
    modes = {"100644": "file", "100755": "file", "120000": "symlink", "160000": "gitlink"}
    output: list[list[object]] = []
    seen: set[str] = set()
    for row in value:
        if not isinstance(row, list) or len(row) != 5:
            raise BundleArtifactError("backend bundle source inventory row is malformed")
        path, mode, kind, digest, size = row
        if not isinstance(path, str) or _safe_relative(path, "inventory").as_posix() != path:
            raise BundleArtifactError("backend bundle source inventory path is invalid")
        if path in seen or not isinstance(mode, str) or modes.get(mode) != kind:
            raise BundleArtifactError("backend bundle source inventory mode/path is invalid")
        if not isinstance(digest, str) or len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
            raise BundleArtifactError("backend bundle source inventory SHA-256 is invalid")
        if isinstance(size, bool) or not isinstance(size, int) or size < 0:
            raise BundleArtifactError("backend bundle source inventory size is invalid")
        seen.add(path)
        output.append([path, mode, kind, digest, size])
    if output != sorted(output, key=lambda row: str(row[0])):
        raise BundleArtifactError("backend bundle source inventory is not sorted")
    return output


def _runner_identity() -> dict[str, str]:
    return {
        "runner_os": os.environ.get("RUNNER_OS", platform.system()),
        "runner_arch": os.environ.get("RUNNER_ARCH", platform.machine()),
        "image_os": os.environ.get("ImageOS", ""),
        "image_version": os.environ.get("ImageVersion", ""),
        "system": platform.system(),
        "release": platform.release(),
        "machine": platform.machine(),
        "libc": "|".join(platform.libc_ver()),
    }


def _libc_identity(value: Any) -> tuple[str, tuple[int, ...]] | None:
    """Parse a libc family and numeric version from runner provenance."""
    if isinstance(value, (list, tuple)):
        text = " ".join(str(part) for part in value)
    else:
        text = str(value or "")
    text = text.strip().casefold()
    match = re.search(
        r"([a-z][a-z0-9_-]*?)[\s:/_|-]+([0-9]+(?:\.[0-9]+)+)",
        text,
    )
    if match is None:
        return None
    family = match.group(1).strip("-_")
    version = tuple(int(part) for part in match.group(2).split("."))
    return (family, version) if family and version else None


def _validate_package_reuse_runner_compatibility(
    producer_runner: Any,
    live_runner: dict[str, str],
    platform_name: str,
    architecture: str,
) -> None:
    """Allow hosted-image refreshes without changing producer build provenance.

    Native binaries depend on target OS/architecture and libc ABI compatibility,
    not on an identical GitHub VM image revision or kernel release. The producer
    runner identity remains embedded in the input fingerprint after validation.
    """
    if not isinstance(producer_runner, dict):
        raise BundleArtifactError("package-only producer runner identity is missing")

    expected_os = "Windows" if platform_name == "windows" else "Linux"
    expected_arch = "X64" if architecture.casefold() == "x64" else "ARM64"

    for identity_name, expected in (
        ("runner_os", expected_os),
        ("runner_arch", expected_arch),
    ):
        producer_value = producer_runner.get(identity_name)
        live_value = live_runner.get(identity_name)
        if (
            not isinstance(producer_value, str)
            or not isinstance(live_value, str)
            or producer_value.casefold() != expected.casefold()
            or live_value.casefold() != expected.casefold()
        ):
            raise BundleArtifactError(
                f"package-only reuse runner {identity_name} does not match "
                f"the required {expected} target"
            )

    producer_image = producer_runner.get("image_os")
    live_image = live_runner.get("image_os")
    if (
        not isinstance(producer_image, str)
        or not producer_image.strip()
        or not isinstance(live_image, str)
        or not live_image.strip()
        or producer_image.casefold() != live_image.casefold()
    ):
        raise BundleArtifactError(
            "package-only reuse requires the same hosted runner OS image family"
        )

    for identity_name in ("image_version", "release"):
        if (
            not isinstance(producer_runner.get(identity_name), str)
            or not producer_runner[identity_name].strip()
            or not isinstance(live_runner.get(identity_name), str)
            or not live_runner[identity_name].strip()
        ):
            raise BundleArtifactError(
                f"package-only runner provenance is missing {identity_name}"
            )

    producer_libc = _libc_identity(producer_runner.get("libc"))
    live_libc = _libc_identity(live_runner.get("libc"))
    if producer_libc is None or live_libc is None:
        raise BundleArtifactError(
            "package-only reuse cannot establish producer/current libc compatibility"
        )

    producer_family, producer_version = producer_libc
    live_family, live_version = live_libc
    if producer_family != live_family:
        raise BundleArtifactError(
            "package-only reuse requires the same libc implementation"
        )

    width = max(len(producer_version), len(live_version))
    producer_version = producer_version + (0,) * (width - len(producer_version))
    live_version = live_version + (0,) * (width - len(live_version))
    if live_version < producer_version:
        raise BundleArtifactError(
            "package-only reuse rejected: current runner libc is older than "
            "the producer bundle's libc ABI baseline"
        )


def _validate_environment(
    value: Any,
    platform_name: str,
    architecture: str,
    *,
    allow_compatible_package_reuse_runner: bool = False,
) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise BundleArtifactError("backend build environment contract must be a JSON object")
    toolchain = value.get("toolchain")
    configuration = value.get("configuration")
    if not isinstance(toolchain, dict) or not isinstance(configuration, dict):
        raise BundleArtifactError("backend toolchain and build configuration are required")
    for key, item in toolchain.items():
        if not isinstance(key, str) or not key or not isinstance(item, (str, int, bool)):
            raise BundleArtifactError("backend toolchain contract contains an invalid field")
    for key, item in configuration.items():
        if not isinstance(key, str) or not key or not isinstance(item, (str, int, bool, list, dict)):
            raise BundleArtifactError("backend configuration contract contains an invalid field")

    live_runner = _runner_identity()
    if not live_runner.get("image_os") or not live_runner.get("image_version"):
        raise BundleArtifactError("hosted runner ImageOS and ImageVersion are required")

    expected_os = "Windows" if platform_name == "windows" else "Linux"
    expected_arch = "X64" if architecture.casefold() == "x64" else "ARM64"
    if live_runner["runner_os"].casefold() != expected_os.casefold():
        raise BundleArtifactError(f"expected {expected_os} runner; got {live_runner['runner_os']}")
    if live_runner["runner_arch"].casefold() != expected_arch.casefold():
        raise BundleArtifactError(f"expected {expected_arch} runner; got {live_runner['runner_arch']}")

    if allow_compatible_package_reuse_runner:
        producer_runner = value.get("runner")
        _validate_package_reuse_runner_compatibility(
            producer_runner,
            live_runner,
            platform_name,
            architecture,
        )
        # Keep the original producer identity in the normalized input document.
        # This preserves its fingerprint and proves which machine built the workers.
        runner = producer_runner
    else:
        runner = live_runner

    return {
        "platform": platform_name,
        "architecture": architecture,
        "runner": runner,
        "toolchain": toolchain,
        "configuration": configuration,
    }


def prepare_inputs(
    repo_root: pathlib.Path, platform_name: str, architecture: str,
    environment: Any, source_paths: list[str] | None = None,
) -> dict[str, Any]:
    if (platform_name, architecture) not in TARGETS:
        raise BundleArtifactError(f"unsupported native bundle target: {platform_name}/{architecture}")
    expected_paths = source_paths_for_target(platform_name, architecture)
    selected_paths = expected_paths if source_paths is None else sorted(set(source_paths))
    if selected_paths != expected_paths:
        raise BundleArtifactError(
            f"backend bundle source path contract for {platform_name} is incomplete or unexpected"
        )
    root = repo_root.resolve(strict=True)
    normalized_environment = _validate_environment(environment, platform_name, architecture)
    inventory = _source_inventory(root, selected_paths)
    inputs = {
        "platform": platform_name,
        "architecture": architecture,
        "environment": normalized_environment,
        "source_paths": selected_paths,
        "source_inventory": inventory,
    }
    fingerprint = _sha256_bytes(_canonical_json(inputs))
    return {
        "schema": SCHEMA + "-inputs",
        "schema_version": SCHEMA_VERSION,
        "artifact_name": TARGETS[(platform_name, architecture)],
        "input_fingerprint_sha256": fingerprint,
        "inputs": inputs,
    }



def prepare_package_only_inputs(
    repo_root: pathlib.Path,
    platform_name: str,
    architecture: str,
    manifest: Any,
    *,
    artifact_id: str,
    expected_run_id: str,
    expected_attempt: str,
    expected_ref: str,
    expected_commit_sha: str,
    expected_cuda_architectures: str,
    expected_whisper_commit: str,
) -> dict[str, Any]:
    """Prepare current source inputs using the exact producer build identity.

    This path is deliberately restricted to the two pinned Linux artifacts.
    The producer toolchain remains provenance for already-built workers; the
    live hosted runner identity is independently revalidated here.
    """
    if (platform_name, architecture) not in TARGETS or platform_name != "linux":
        raise BundleArtifactError("package-only reuse is supported only for pinned Linux targets")
    if not isinstance(manifest, dict) or manifest.get("schema") != SCHEMA or manifest.get("schema_version") != SCHEMA_VERSION:
        raise BundleArtifactError("package-only candidate manifest schema is invalid")

    candidate_input_doc = {
        "schema": SCHEMA + "-inputs",
        "schema_version": SCHEMA_VERSION,
        "artifact_name": manifest.get("artifact_name"),
        "input_fingerprint_sha256": manifest.get("input_fingerprint_sha256"),
        "inputs": manifest.get("inputs"),
    }
    _validate_inputs(candidate_input_doc)
    candidate_inputs = candidate_input_doc["inputs"]

    if (
        manifest.get("artifact_name") != TARGETS[(platform_name, architecture)]
        or candidate_inputs.get("platform") != platform_name
        or candidate_inputs.get("architecture") != architecture
        or candidate_inputs.get("source_paths") != source_paths_for_target(platform_name, architecture)
    ):
        raise BundleArtifactError("package-only candidate target or source-path contract is invalid")

    producer_environment = candidate_inputs.get("environment")
    current_environment = _validate_environment(
        producer_environment,
        platform_name,
        architecture,
        allow_compatible_package_reuse_runner=True,
    )
    if current_environment != producer_environment:
        raise BundleArtifactError(
            "package-only reuse requires an exact live hosted runner identity "
            "match, including ImageOS, ImageVersion, architecture, release provenance and libc"
        )

    configuration = producer_environment["configuration"]
    toolchain = producer_environment["toolchain"]
    expected_target = f"linux-{architecture}"
    expected_cpu_baseline = (
        "portable-arm64-plus-explicit-dotprod"
        if architecture == "ARM64"
        else "generic-x86-64-v1"
    )
    if (
        configuration.get("target") != expected_target
        or configuration.get("cuda_toolkit") != "13.5"
        or configuration.get("cuda_architectures") != expected_cuda_architectures
        or configuration.get("cuda_required") is not True
        or configuration.get("vulkan_required") is not True
        or configuration.get("cpu_fallback") is not True
        or configuration.get("arm_dotprod_required") is not (architecture == "ARM64")
        or configuration.get("cpu_isa_baseline") != expected_cpu_baseline
        or configuration.get("whisper_cpp_pin") != expected_whisper_commit
        or toolchain.get("whisper_cpp_commit") != expected_whisper_commit
    ):
        raise BundleArtifactError(
            "package-only candidate does not match the required CUDA/Vulkan/CPU "
            "provider policy, architecture, or pinned whisper.cpp revision"
        )

    nvcc_identity = toolchain.get("nvcc")
    if not isinstance(nvcc_identity, str) or re.search(
        r"release 13\.5(?:[,\s])", nvcc_identity
    ) is None:
        raise BundleArtifactError("candidate producer CUDA compiler identity is not CUDA 13.5")
    glslc_identity = toolchain.get("glslc")
    if not isinstance(glslc_identity, str) or not glslc_identity.strip():
        raise BundleArtifactError("candidate producer Vulkan shader compiler identity is missing")
    dpkg_digest = toolchain.get("dpkg_inventory_sha256")
    if (
        not isinstance(dpkg_digest, str)
        or re.fullmatch(r"[0-9a-f]{64}", dpkg_digest) is None
    ):
        raise BundleArtifactError("candidate producer package inventory fingerprint is invalid")

    root = repo_root.resolve(strict=True)
    source_paths = source_paths_for_target(platform_name, architecture)
    inputs = {
        "platform": platform_name,
        "architecture": architecture,
        "environment": current_environment,
        "source_paths": source_paths,
        "source_inventory": _source_inventory(root, source_paths),
    }
    input_doc = {
        "schema": SCHEMA + "-inputs",
        "schema_version": SCHEMA_VERSION,
        "artifact_name": TARGETS[(platform_name, architecture)],
        "input_fingerprint_sha256": _sha256_bytes(_canonical_json(inputs)),
        "inputs": inputs,
    }
    _validate_inputs(input_doc)

    exact_input_match = (
        candidate_input_doc["input_fingerprint_sha256"]
        == input_doc["input_fingerprint_sha256"]
        and candidate_inputs == input_doc["inputs"]
    )
    if not exact_input_match and not _approved_legacy_linux_package_only_inputs_match(
        input_doc,
        candidate_inputs,
        artifact_id=artifact_id,
        expected_run_id=expected_run_id,
        expected_attempt=expected_attempt,
        expected_ref=expected_ref,
        expected_commit_sha=expected_commit_sha,
    ):
        raise BundleArtifactError(
            "candidate is not one of the exact approved Linux package-only "
            "artifacts or its producer/source identities differ"
        )
    return input_doc

def _validate_inputs(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or value.get("schema") != SCHEMA + "-inputs" or value.get("schema_version") != SCHEMA_VERSION:
        raise BundleArtifactError("unsupported native backend bundle input schema")
    inputs = value.get("inputs")
    fingerprint = value.get("input_fingerprint_sha256")
    if not isinstance(inputs, dict) or not isinstance(fingerprint, str):
        raise BundleArtifactError("native backend bundle input document is malformed")
    if (inputs.get("platform"), inputs.get("architecture")) not in TARGETS:
        raise BundleArtifactError("native backend bundle input target is invalid")
    target = (inputs["platform"], inputs["architecture"])
    if value.get("artifact_name") != TARGETS[target]:
        raise BundleArtifactError("native backend bundle input artifact name does not match the target")
    if inputs.get("source_paths") != source_paths_for_target(*target):
        raise BundleArtifactError("native backend bundle source path contract is incomplete or unexpected")
    inventory = _validate_source_inventory(inputs.get("source_inventory"))
    tracked_paths = [str(row[0]) for row in inventory]
    missing = [
        source for source in inputs["source_paths"]
        if not any(path == source or path.startswith(source.rstrip("/") + "/") for path in tracked_paths)
    ]
    if missing:
        raise BundleArtifactError("backend bundle source inventory omits required source path(s): " + ", ".join(missing))
    if _sha256_bytes(_canonical_json(inputs)) != fingerprint:
        raise BundleArtifactError("native backend bundle input fingerprint is inconsistent")
    return value


def _approved_legacy_linux_package_only_inputs_match(
    input_doc: dict[str, Any],
    candidate_inputs: Any,
    *,
    artifact_id: str,
    expected_run_id: str,
    expected_attempt: str,
    expected_ref: str,
    expected_commit_sha: str,
) -> bool:
    """Permit only the two exact Linux bundles across the reviewed package-only migration.

    Every source row remains identity-checked. The two differing rows must
    match their exact producer identities and their exact current contents.
    """
    identity = LEGACY_LINUX_PACKAGE_ONLY_REUSE.get(artifact_id)
    if identity is None:
        return False

    if (
        expected_run_id != identity["run_id"]
        or expected_attempt != identity["attempt"]
        or expected_commit_sha != identity["commit_sha"]
        or expected_ref != identity["ref"]
        or not isinstance(input_doc, dict)
        or not isinstance(input_doc.get("inputs"), dict)
        or not isinstance(candidate_inputs, dict)
    ):
        return False

    expected = input_doc["inputs"]
    candidate = candidate_inputs
    ignored_source_paths = list(LEGACY_LINUX_PACKAGE_ONLY_IGNORED_PATHS)
    if artifact_id in LEGACY_LINUX_PACKAGE_ONLY_RECENT_ARTIFACT_IDS:
        ignored_source_paths.append("backend/whisper_cpp/model_registry.py")
    producer_source_rows = (
        LEGACY_LINUX_PACKAGE_ONLY_RECENT_PRODUCER_SOURCE_ROWS
        if artifact_id in LEGACY_LINUX_PACKAGE_ONLY_RECENT_ARTIFACT_IDS
        else LEGACY_LINUX_PACKAGE_ONLY_PRODUCER_SOURCE_ROWS
    )

    if (
        expected.get("platform") != "linux"
        or expected.get("architecture") != identity["architecture"]
        or candidate.get("platform") != "linux"
        or candidate.get("architecture") != identity["architecture"]
        or expected.get("environment") != candidate.get("environment")
        or expected.get("source_paths") != candidate.get("source_paths")
    ):
        return False

    expected_inventory = expected.get("source_inventory")
    candidate_inventory = candidate.get("source_inventory")
    if not isinstance(expected_inventory, list) or not isinstance(candidate_inventory, list):
        return False

    for path in ignored_source_paths:
        expected_rows = [
            row for row in expected_inventory
            if isinstance(row, list) and row and row[0] == path
        ]
        candidate_rows = [
            row for row in candidate_inventory
            if isinstance(row, list) and row and row[0] == path
        ]
        if len(expected_rows) != 1 or len(candidate_rows) != 1:
            return False

        producer_identity = producer_source_rows[path]
        exact_producer_row = [
            path,
            "100644",
            "file",
            producer_identity["sha256"],
            producer_identity["size_bytes"],
        ]
        if candidate_rows[0] != exact_producer_row:
            return False

        if path == ".github/workflows/linux-native-qualification.yml":
            exact_current_row = [
                path,
                "100644",
                "file",
                LEGACY_LINUX_PACKAGE_ONLY_WORKFLOW_CURRENT_SHA256,
                LEGACY_LINUX_PACKAGE_ONLY_WORKFLOW_CURRENT_SIZE,
            ]
        elif path == "rdt_connect/scripts/native_backend_bundle_artifact.py":
            helper_source = pathlib.Path(__file__).read_bytes()
            normalized_helper_sha = _legacy_helper_source_sha256(helper_source)
            if normalized_helper_sha != LEGACY_LINUX_PACKAGE_ONLY_HELPER_SHA256:
                return False
            exact_current_row = [
                path,
                "100644",
                "file",
                _sha256_bytes(helper_source),
                len(helper_source),
            ]
        else:
            current_identity = LEGACY_LINUX_PACKAGE_ONLY_CURRENT_SOURCE_ROWS.get(path)
            if current_identity is None:
                return False
            exact_current_row = [
                path,
                "100644",
                "file",
                current_identity["sha256"],
                current_identity["size_bytes"],
            ]

        if expected_rows[0] != exact_current_row:
            return False

    ignored = set(ignored_source_paths)
    expected_normalized = {
        key: value for key, value in expected.items()
        if key != "source_inventory"
    }
    candidate_normalized = {
        key: value for key, value in candidate.items()
        if key != "source_inventory"
    }
    expected_normalized["source_inventory"] = [
        row for row in expected_inventory
        if not (isinstance(row, list) and row and row[0] in ignored)
    ]
    candidate_normalized["source_inventory"] = [
        row for row in candidate_inventory
        if not (isinstance(row, list) and row and row[0] in ignored)
    ]

    return expected_normalized == candidate_normalized


def _bundle_inventory(
    repo_root: pathlib.Path, bundle_paths: list[str], platform_name: str,
) -> list[dict[str, Any]]:
    root = repo_root.resolve(strict=True)
    normalized_paths = _validate_bundle_paths(platform_name, bundle_paths)
    records: list[dict[str, Any]] = []
    seen: set[str] = set()
    for bundle_value in normalized_paths:
        relative_root = _safe_relative(bundle_value, "bundle root")
        bundle_root = root.joinpath(*relative_root.parts)
        if bundle_root.is_symlink() or not bundle_root.is_dir():
            raise BundleArtifactError(f"bundle root is missing or unsafe: {bundle_value}")
        records.append({
            "path": relative_root.as_posix(),
            "kind": "directory",
            "mode": _inventory_mode(bundle_root, platform_name),
        })
        seen.add(relative_root.as_posix())
        for path in sorted(bundle_root.rglob("*")):
            relative = path.relative_to(root).as_posix()
            _safe_relative(relative, "bundle content")
            if relative in seen:
                raise BundleArtifactError(f"duplicate bundle inventory path: {relative}")
            seen.add(relative)
            mode = _inventory_mode(path, platform_name)
            if path.is_symlink():
                if platform_name == "windows":
                    raise BundleArtifactError(f"Windows backend bundle must not contain symlinks: {relative}")
                target = os.readlink(path)
                if not target or pathlib.PurePosixPath(target).is_absolute() or "\\" in target:
                    raise BundleArtifactError(f"bundle symlink target is not relocatable: {relative} -> {target}")
                try:
                    resolved = path.resolve(strict=True)
                    resolved.relative_to(bundle_root.resolve(strict=True))
                except (OSError, RuntimeError, ValueError) as exc:
                    raise BundleArtifactError(f"bundle symlink escapes its bundle root: {relative}") from exc
                if not resolved.is_file():
                    raise BundleArtifactError(f"bundle symlink must resolve to a regular file: {relative}")
                records.append({"path": relative, "kind": "symlink", "mode": mode, "target": target})
            elif path.is_dir():
                records.append({"path": relative, "kind": "directory", "mode": mode})
            elif path.is_file():
                records.append({"path": relative, "kind": "file", "mode": mode, "size_bytes": path.stat().st_size, "sha256": _sha256_file(path)})
            else:
                raise BundleArtifactError(f"unsupported special file in bundle: {relative}")
    records.sort(key=lambda item: item["path"])
    return records


def _inventory_mode(path: pathlib.Path, platform_name: str) -> int:
    # Windows ACLs do not map to POSIX mode bits. Keep the archive contract
    # portable there and retain exact executable bits on Linux.
    if platform_name == "windows":
        return 0
    return stat.S_IMODE(path.lstat().st_mode)


def _validate_bundle_paths(platform_name: str, value: Any) -> list[str]:
    if platform_name not in BUNDLE_PATHS or not isinstance(value, list):
        raise BundleArtifactError("backend bundle root list is invalid")
    normalized: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise BundleArtifactError("backend bundle root must be a string")
        normalized.append(_safe_relative(item, "bundle root").as_posix())
    if normalized != sorted(BUNDLE_PATHS[platform_name]) or len(set(normalized)) != len(normalized):
        raise BundleArtifactError(f"backend bundle paths do not match the fixed {platform_name} resource allowlist")
    return normalized


def _validate_bundle_inventory(value: Any, bundle_paths: list[str], platform_name: str) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not value:
        raise BundleArtifactError("bundle file inventory is missing")
    allowed_roots = _validate_bundle_paths(platform_name, bundle_paths)
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, dict):
            raise BundleArtifactError("bundle inventory entry is malformed")
        path = item.get("path")
        if not isinstance(path, str):
            raise BundleArtifactError("bundle inventory path is malformed")
        _safe_relative(path, "bundle inventory")
        if path in seen:
            raise BundleArtifactError("bundle inventory contains duplicate paths")
        seen.add(path)
        if not any(path == root or path.startswith(root + "/") for root in allowed_roots):
            raise BundleArtifactError(f"bundle inventory path is outside the fixed resource allowlist: {path}")
        kind = item.get("kind")
        mode = item.get("mode")
        if kind not in ("directory", "file", "symlink") or isinstance(mode, bool) or not isinstance(mode, int) or mode < 0 or mode > 0o777:
            raise BundleArtifactError("bundle inventory kind/mode is invalid")
        if platform_name == "windows" and mode != 0:
            raise BundleArtifactError("Windows bundle inventory must not claim POSIX permissions")
        if kind == "file":
            size = item.get("size_bytes")
            digest = item.get("sha256")
            if isinstance(size, bool) or not isinstance(size, int) or size < 0:
                raise BundleArtifactError("bundle file size is invalid")
            if not isinstance(digest, str) or len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
                raise BundleArtifactError("bundle file SHA-256 is invalid")
        elif kind == "symlink":
            target = item.get("target")
            if not isinstance(target, str) or not target or pathlib.PurePosixPath(target).is_absolute() or "\\" in target:
                raise BundleArtifactError("bundle symlink target is invalid")
        result.append(dict(item))
    if result != sorted(result, key=lambda item: item["path"]):
        raise BundleArtifactError("bundle inventory is not sorted")
    for bundle_root in allowed_roots:
        root_record = next((entry for entry in result if entry["path"] == bundle_root), None)
        if not root_record or root_record.get("kind") != "directory":
            raise BundleArtifactError(f"bundle inventory omits required resource root: {bundle_root}")
    symlink_paths = {entry["path"] for entry in result if entry["kind"] == "symlink"}
    for entry in result:
        parts = pathlib.PurePosixPath(entry["path"]).parts
        for index in range(1, len(parts)):
            parent = pathlib.PurePosixPath(*parts[:index]).as_posix()
            if parent in symlink_paths:
                raise BundleArtifactError(f"bundle inventory descends through a symlink: {entry['path']}")
    return result


def _safe_symlink_target(name: str, linkname: str, bundle_paths: list[str]) -> str:
    target = pathlib.PurePosixPath(linkname)
    if not linkname or target.is_absolute() or "\\" in linkname:
        raise BundleArtifactError(f"unsafe archive symlink target: {name}")
    resolved_parts = list(pathlib.PurePosixPath(name).parent.parts)
    for part in target.parts:
        if part == "..":
            if not resolved_parts:
                raise BundleArtifactError(f"archive symlink escapes archive: {name}")
            resolved_parts.pop()
        elif part not in ("", "."):
            resolved_parts.append(part)
    resolved_name = pathlib.PurePosixPath(*resolved_parts).as_posix()
    if not any(resolved_name == root or resolved_name.startswith(root + "/") for root in bundle_paths):
        raise BundleArtifactError(f"archive symlink target escapes bundle roots: {name}")
    containing_root = next((root for root in bundle_paths if name == root or name.startswith(root + "/")), None)
    if containing_root is None or not (resolved_name == containing_root or resolved_name.startswith(containing_root + "/")):
        raise BundleArtifactError(f"archive symlink crosses bundle roots: {name}")
    return resolved_name


def _archive_members_safe(
    archive_path: pathlib.Path, platform_name: str, bundle_paths: list[str],
) -> list[dict[str, Any]]:
    allowed_roots = _validate_bundle_paths(platform_name, bundle_paths)
    members: list[dict[str, Any]] = []
    seen: set[str] = set()
    if platform_name == "linux":
        with tarfile.open(archive_path, "r:gz") as archive:
            raw_members = archive.getmembers()
            for member in raw_members:
                name = member.name.rstrip("/")
                _safe_relative(name, "tar member")
                if name in seen:
                    raise BundleArtifactError(f"duplicate tar member: {name}")
                seen.add(name)
                if not any(name == root or name.startswith(root + "/") for root in allowed_roots):
                    raise BundleArtifactError(f"tar member is outside the fixed resource allowlist: {name}")
                if member.isdir():
                    kind = "directory"
                elif member.isfile():
                    kind = "file"
                elif member.issym():
                    kind = "symlink"
                    _safe_symlink_target(name, member.linkname, allowed_roots)
                else:
                    raise BundleArtifactError(f"unsupported tar member type: {name}")
                members.append({"name": name, "kind": kind, "mode": stat.S_IMODE(member.mode), "member": member})
    else:
        with zipfile.ZipFile(archive_path, "r") as archive:
            for member in archive.infolist():
                name = member.filename.rstrip("/")
                _safe_relative(name, "zip member")
                if name in seen:
                    raise BundleArtifactError(f"duplicate ZIP member: {name}")
                seen.add(name)
                if not any(name == root or name.startswith(root + "/") for root in allowed_roots):
                    raise BundleArtifactError(f"ZIP member is outside the fixed resource allowlist: {name}")
                mode = (member.external_attr >> 16) & 0xFFFF
                if stat.S_ISLNK(mode) or (mode and not (stat.S_ISREG(mode) or stat.S_ISDIR(mode))):
                    raise BundleArtifactError(f"unsupported ZIP member type: {name}")
                kind = "directory" if member.is_dir() else "file"
                members.append({"name": name, "kind": kind, "mode": 0, "member": member})
    symlinks = {item["name"] for item in members if item["kind"] == "symlink"}
    for item in members:
        parts = pathlib.PurePosixPath(item["name"]).parts
        for index in range(1, len(parts)):
            parent = pathlib.PurePosixPath(*parts[:index]).as_posix()
            if parent in symlinks:
                raise BundleArtifactError(f"archive member descends through a symlink: {item['name']}")
    for bundle_root in allowed_roots:
        if bundle_root not in seen:
            raise BundleArtifactError(f"archive omits required resource root: {bundle_root}")
    return members


def _archive_bundle(repo_root: pathlib.Path, bundle_paths: list[str], archive_path: pathlib.Path, platform_name: str) -> None:
    normalized_paths = _validate_bundle_paths(platform_name, bundle_paths)
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    if archive_path.exists() or archive_path.is_symlink():
        raise BundleArtifactError(f"refusing to overwrite existing backend bundle archive: {archive_path}")
    if platform_name == "linux":
        with tarfile.open(archive_path, "w:gz", compresslevel=6) as archive:
            for relative in normalized_paths:
                path = repo_root / pathlib.PurePosixPath(relative)
                archive.add(path, arcname=relative, recursive=True)
    else:
        with zipfile.ZipFile(archive_path, "x", compression=zipfile.ZIP_STORED) as archive:
            for relative in normalized_paths:
                root = repo_root / pathlib.PurePosixPath(relative)
                archive.write(root, relative + "/")
                for path in sorted(root.rglob("*")):
                    if path.is_symlink():
                        raise BundleArtifactError("Windows backend bundle must not contain symlinks")
                    arcname = path.relative_to(repo_root).as_posix()
                    if path.is_dir():
                        archive.write(path, arcname + "/")
                    elif path.is_file():
                        archive.write(path, arcname)
                    else:
                        raise BundleArtifactError(f"unsupported Windows bundle file: {arcname}")
    _archive_members_safe(archive_path, platform_name, normalized_paths)


def _extract_and_compare(
    manifest: dict[str, Any], archive_path: pathlib.Path, extraction_root: pathlib.Path,
) -> None:
    platform_name = manifest["inputs"]["platform"]
    bundle_paths = _validate_bundle_paths(platform_name, manifest.get("bundle_paths"))
    members = _archive_members_safe(archive_path, platform_name, bundle_paths)

    expected_inventory = manifest["bundle_inventory"]
    expected_by_path = {item["path"]: item for item in expected_inventory}
    archive_by_path = {item["name"]: item for item in members}
    archive_names = set(archive_by_path)
    expected_names = set(expected_by_path)
    if archive_names != expected_names:
        raise BundleArtifactError("archive member paths do not match the bundle inventory")

    # Validate archive metadata directly against the manifest before extraction.
    # This keeps the check independent of host filesystem behavior, especially
    # macOS lstat() reporting for symlink permissions in Linux tar archives.
    for name, archive_item in archive_by_path.items():
        expected = expected_by_path[name]
        if archive_item["kind"] != expected["kind"]:
            raise BundleArtifactError(
                f"archive member kind does not match bundle inventory: {name}"
            )
        if archive_item["mode"] != expected["mode"]:
            raise BundleArtifactError(
                f"archive member mode does not match bundle inventory: {name}"
            )
        if archive_item["kind"] == "symlink":
            archive_target = archive_item["member"].linkname
            if archive_target != expected.get("target"):
                raise BundleArtifactError(
                    f"archive symlink target does not match bundle inventory: {name}"
                )

    extraction_root.mkdir(parents=True, exist_ok=True)
    symlink_members: list[dict[str, Any]] = []
    directory_members: list[dict[str, Any]] = []
    if platform_name == "linux":
        archive_context = tarfile.open(archive_path, "r:gz")
    else:
        archive_context = zipfile.ZipFile(archive_path, "r")
    with archive_context as archive:
        for item in members:
            destination = extraction_root.joinpath(*pathlib.PurePosixPath(item["name"]).parts)
            if item["kind"] == "directory":
                destination.mkdir(parents=True, exist_ok=True)
                directory_members.append(item)
            elif item["kind"] == "symlink":
                symlink_members.append(item)
            else:
                destination.parent.mkdir(parents=True, exist_ok=True)
                if destination.exists() or destination.is_symlink():
                    raise BundleArtifactError(f"archive attempts to overwrite an extracted path: {item['name']}")
                if platform_name == "linux":
                    stream = archive.extractfile(item["member"])
                else:
                    stream = archive.open(item["member"], "r")
                if stream is None:
                    raise BundleArtifactError(f"could not read archive file member: {item['name']}")
                with stream, destination.open("xb") as output:
                    shutil.copyfileobj(stream, output)
                if platform_name == "linux":
                    os.chmod(destination, item["mode"])
        for item in symlink_members:
            destination = extraction_root.joinpath(*pathlib.PurePosixPath(item["name"]).parts)
            destination.parent.mkdir(parents=True, exist_ok=True)
            if destination.exists() or destination.is_symlink():
                raise BundleArtifactError(f"archive attempts to overwrite an extracted symlink path: {item['name']}")
            os.symlink(item["member"].linkname, destination)
        for item in directory_members:
            if platform_name == "linux":
                destination = extraction_root.joinpath(*pathlib.PurePosixPath(item["name"]).parts)
                os.chmod(destination, item["mode"])

    extracted_records = _bundle_inventory(extraction_root, bundle_paths, platform_name)

    # Symlink permission bits are not portable filesystem metadata: Linux tar
    # records them, while macOS may report a different lstat() value after
    # extraction. The archive mode and target were already checked exactly
    # against the manifest above. Check the extracted target too, then use the
    # verified archive mode for this one host-dependent inventory field.
    for record in extracted_records:
        if record["kind"] != "symlink":
            continue
        archive_item = archive_by_path[record["path"]]
        archive_target = archive_item["member"].linkname
        if record.get("target") != archive_target:
            raise BundleArtifactError(
                f"extracted symlink target does not match archive metadata: {record['path']}"
            )
        record["mode"] = archive_item["mode"]

    if extracted_records != expected_inventory:
        raise BundleArtifactError("extracted backend bundle inventory does not match its manifest")

def _validate_run_identity(value: Any, label: str, expected_ref: str | None = None) -> dict[str, str]:
    if not isinstance(value, dict):
        raise BundleArtifactError(f"{label} identity is missing")
    run_id = str(value.get("run_id", ""))
    attempt = str(value.get("run_attempt", ""))
    ref = value.get("ref")
    commit_sha = value.get("commit_sha")
    if not run_id.isdigit() or int(run_id) <= 0 or not attempt.isdigit() or int(attempt) <= 0:
        raise BundleArtifactError(f"{label} run ID/attempt is invalid")
    if not isinstance(ref, str) or not ref.startswith("refs/heads/") or (expected_ref and ref != expected_ref):
        raise BundleArtifactError(f"{label} ref does not match the required branch (actual={ref!r}, expected={expected_ref!r})")
    if not isinstance(commit_sha, str) or len(commit_sha) != 40 or any(ch not in "0123456789abcdef" for ch in commit_sha):
        raise BundleArtifactError(f"{label} commit SHA is invalid")
    return {"run_id": run_id, "run_attempt": attempt, "ref": ref, "commit_sha": commit_sha}


def _attempt_artifact_name(base_name: str, run_id: str, attempt: str) -> str:
    if not isinstance(base_name, str) or not base_name.strip():
        raise BundleArtifactError("backend bundle artifact base name is missing")
    if not run_id.isdigit() or int(run_id) <= 0 or not attempt.isdigit() or int(attempt) <= 0:
        raise BundleArtifactError("backend bundle artifact run/attempt is invalid")
    return f"{base_name}-{run_id}-{attempt}"


def create_manifest(
    repo_root: pathlib.Path, input_doc: dict[str, Any], bundle_paths: list[str],
    archive_path: pathlib.Path, job_name: str,
) -> dict[str, Any]:
    _validate_inputs(input_doc)
    inputs = input_doc["inputs"]
    platform_name = inputs["platform"]
    normalized_bundle_paths = _validate_bundle_paths(platform_name, bundle_paths)
    current_commit = _git(repo_root, "rev-parse", "HEAD").decode("ascii").strip()
    ref = os.environ.get("GITHUB_REF", "")
    current_identity = _validate_run_identity({
        "run_id": os.environ.get("GITHUB_RUN_ID"),
        "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT"),
        "ref": ref,
        "commit_sha": os.environ.get("GITHUB_SHA", current_commit),
    }, "current build")
    if os.environ.get("GITHUB_SHA") and os.environ["GITHUB_SHA"] != current_commit:
        raise BundleArtifactError("GITHUB_SHA does not match the checked out commit")

    current_inventory = _source_inventory(repo_root.resolve(strict=True), inputs["source_paths"])
    if current_inventory != inputs["source_inventory"]:
        previous = {row[0]: row[3] for row in inputs["source_inventory"]}
        current = {row[0]: row[3] for row in current_inventory}
        changed = sorted(path for path in set(previous) | set(current) if previous.get(path) != current.get(path))
        preview = ", ".join(changed[:12])
        raise BundleArtifactError(
            "tracked backend build inputs changed while the bundle was compiling; "
            f"refusing to cache a non-reproducible bundle. Changed paths: {preview}"
        )

    inventory = _bundle_inventory(repo_root, normalized_bundle_paths, platform_name)
    _validate_bundle_inventory(inventory, normalized_bundle_paths, platform_name)
    extension = ".tar.gz" if platform_name == "linux" else ".zip"
    if not archive_path.name.endswith(extension):
        raise BundleArtifactError(f"{platform_name} backend bundle archive must end with {extension}")
    _archive_bundle(repo_root, normalized_bundle_paths, archive_path, platform_name)
    archive_record = {
        "filename": archive_path.name,
        "size_bytes": archive_path.stat().st_size,
        "sha256": _sha256_file(archive_path),
    }
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    job_id = os.environ.get("GITHUB_JOB", "")
    if not repository or not job_id or not job_name:
        raise BundleArtifactError("GitHub repository/job identity is incomplete")
    origin = {
        "repository": repository,
        "workflow_path": _current_workflow_path(),
        "job_id": job_id,
        "job_name": job_name,
        "run_id": current_identity["run_id"],
        "run_attempt": current_identity["run_attempt"],
        "ref": current_identity["ref"],
        "commit_sha": current_identity["commit_sha"],
    }
    return {
        "schema": SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "artifact_name": input_doc["artifact_name"],
        "input_fingerprint_sha256": input_doc["input_fingerprint_sha256"],
        "inputs": inputs,
        "bundle_paths": normalized_bundle_paths,
        "bundle_inventory": inventory,
        "archive": archive_record,
        "origin": origin,
        "artifact_produced_in": {key: origin[key] for key in ("run_id", "run_attempt", "ref", "commit_sha")},
        "reuse_history": [],
    }


def _validate_reuse_history(value: Any) -> list[dict[str, str]]:
    if not isinstance(value, list):
        raise BundleArtifactError("candidate reuse lineage is malformed")
    validated: list[dict[str, str]] = []
    required = {
        "source_run_id", "source_attempt", "source_artifact_id", "source_artifact_name",
        "source_manifest_sha256", "source_archive_sha256", "consumed_by_run_id", "consumed_by_attempt",
    }
    for row in value:
        if not isinstance(row, dict) or set(row) != required:
            raise BundleArtifactError("candidate reuse lineage record is malformed")
        if not all(isinstance(row.get(key), str) for key in required):
            raise BundleArtifactError("candidate reuse lineage values must be strings")
        if not row["source_run_id"].isdigit():
            raise BundleArtifactError("candidate reuse lineage source run is invalid")
        if not isinstance(row["source_attempt"], str) or not row["source_attempt"].isdigit():
            raise BundleArtifactError("candidate reuse lineage source attempt is invalid")
        if not isinstance(row["consumed_by_run_id"], str) or not row["consumed_by_run_id"].isdigit():
            raise BundleArtifactError("candidate reuse lineage consuming run is invalid")
        if not isinstance(row["consumed_by_attempt"], str) or not row["consumed_by_attempt"].isdigit():
            raise BundleArtifactError("candidate reuse lineage consuming attempt is invalid")
        if not isinstance(row["source_artifact_id"], str) or not row["source_artifact_id"].isdigit():
            raise BundleArtifactError("candidate reuse lineage artifact ID is invalid")
        if not row["source_artifact_name"]:
            raise BundleArtifactError("candidate reuse lineage artifact name is invalid")
        for key in ("source_manifest_sha256", "source_archive_sha256"):
            digest = row[key]
            if not isinstance(digest, str) or len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
                raise BundleArtifactError(f"candidate reuse lineage {key} is invalid")
        validated.append(dict(row))
    return validated




def _approved_legacy_linux_origin(
    origin: Any,
    reuse_history: list[dict[str, str]],
    *,
    artifact_id: str | None,
    platform_name: str,
    architecture: str,
    expected_repository: str,
    expected_job_id: str,
    expected_job_name: str,
) -> dict[str, str] | None:
    if platform_name != "linux" or not isinstance(origin, dict):
        return None

    for source_artifact_id, identity in LEGACY_LINUX_PACKAGE_ONLY_REUSE.items():
        if identity["architecture"] != architecture:
            continue

        lineage_match = False
        expected_name = _attempt_artifact_name(
            TARGETS[("linux", architecture)],
            identity["run_id"],
            identity["attempt"],
        )
        for row in reuse_history:
            if (
                row.get("source_artifact_id") == source_artifact_id
                and row.get("source_run_id") == identity["run_id"]
                and row.get("source_attempt") == identity["attempt"]
                and row.get("source_artifact_name") == expected_name
            ):
                lineage_match = True
                break

        if artifact_id != source_artifact_id and not lineage_match:
            continue

        origin_repository = origin.get("repository")
        if not isinstance(origin_repository, str):
            continue
        if (
            origin_repository.casefold() == expected_repository.casefold()
            and origin.get("workflow_path") == identity["workflow_path"]
            and origin.get("run_id") == identity["run_id"]
            and origin.get("run_attempt") == identity["attempt"]
            and origin.get("ref") == identity["ref"]
            and origin.get("commit_sha") == identity["commit_sha"]
            and origin.get("job_id") == expected_job_id
            and origin.get("job_name") == expected_job_name
        ):
            return identity

    return None

def verify_manifest(
    repo_root: pathlib.Path, input_doc: dict[str, Any], manifest: Any,
    archive_path: pathlib.Path, *, expected_run_id: str, expected_attempt: str,
    expected_ref: str, expected_repository: str, expected_job_id: str,
    expected_job_name: str, expected_commit_sha: str,
    artifact_id: str | None = None,
) -> dict[str, Any]:
    _validate_inputs(input_doc)
    if not isinstance(manifest, dict) or manifest.get("schema") != SCHEMA or manifest.get("schema_version") != SCHEMA_VERSION:
        raise BundleArtifactError("candidate backend bundle schema is invalid")
    if manifest.get("artifact_name") != input_doc.get("artifact_name"):
        raise BundleArtifactError("candidate artifact name does not match this platform target")
    candidate_input_doc = {
        "schema": SCHEMA + "-inputs",
        "schema_version": SCHEMA_VERSION,
        "artifact_name": manifest.get("artifact_name"),
        "input_fingerprint_sha256": manifest.get("input_fingerprint_sha256"),
        "inputs": manifest.get("inputs"),
    }
    _validate_inputs(candidate_input_doc)

    exact_input_match = (
        manifest.get("input_fingerprint_sha256")
        == input_doc.get("input_fingerprint_sha256")
        and manifest.get("inputs") == input_doc.get("inputs")
    )
    if not exact_input_match and not _approved_legacy_linux_package_only_inputs_match(
        input_doc,
        manifest.get("inputs"),
        artifact_id=artifact_id,
        expected_run_id=expected_run_id,
        expected_attempt=expected_attempt,
        expected_ref=expected_ref,
        expected_commit_sha=expected_commit_sha,
    ):
        if manifest.get("input_fingerprint_sha256") != input_doc.get("input_fingerprint_sha256"):
            raise BundleArtifactError("candidate backend bundle build-input fingerprint mismatch")
        raise BundleArtifactError("candidate backend bundle input inventory mismatch")
    platform_name = input_doc["inputs"]["platform"]
    bundle_paths = _validate_bundle_paths(platform_name, manifest.get("bundle_paths"))
    _validate_bundle_inventory(manifest.get("bundle_inventory"), bundle_paths, platform_name)
    current_source = _source_inventory(repo_root.resolve(strict=True), input_doc["inputs"]["source_paths"])
    if current_source != input_doc["inputs"]["source_inventory"]:
        raise BundleArtifactError("current tracked backend build inputs changed after the reuse fingerprint was captured")
    produced = _validate_run_identity(manifest.get("artifact_produced_in"), "artifact producer", expected_ref)
    if produced["run_id"] != expected_run_id or produced["run_attempt"] != expected_attempt:
        raise BundleArtifactError("candidate manifest run/attempt does not match GitHub artifact metadata")
    if produced["commit_sha"] != expected_commit_sha:
        raise BundleArtifactError("candidate manifest producing commit does not match GitHub run metadata")
    origin = manifest.get("origin")
    if not isinstance(origin, dict):
        raise BundleArtifactError("candidate backend bundle origin is missing")
    if not isinstance(origin.get("repository"), str) or origin["repository"].casefold() != expected_repository.casefold():
        raise BundleArtifactError("candidate backend bundle belongs to a different repository")

    reuse_history = _validate_reuse_history(manifest.get("reuse_history"))
    # Trust this workflow's origin as current-branch provenance only when its
    # ref is exactly the current expected ref. A same-named workflow on another
    # branch must pass the exact legacy identity and reuse-lineage allowlist.
    if (
        origin.get("workflow_path") == _current_workflow_path()
        and origin.get("ref") == expected_ref
    ):
        origin_ref = expected_ref
    else:
        legacy_origin = _approved_legacy_linux_origin(
            origin,
            reuse_history,
            artifact_id=artifact_id,
            platform_name=input_doc["inputs"]["platform"],
            architecture=input_doc["inputs"]["architecture"],
            expected_repository=expected_repository,
            expected_job_id=expected_job_id,
            expected_job_name=expected_job_name,
        )
        if legacy_origin is None:
            raise BundleArtifactError(
                "candidate backend bundle has an unapproved original producer origin"
            )
        origin_ref = legacy_origin["ref"]

    if origin.get("job_id") != expected_job_id or origin.get("job_name") != expected_job_name:
        raise BundleArtifactError("candidate backend bundle came from a different job")
    _validate_run_identity(origin, "original bundle origin", origin_ref)
    archive = manifest.get("archive")
    if not isinstance(archive, dict) or archive.get("filename") != archive_path.name:
        raise BundleArtifactError("candidate bundle archive metadata is missing or incorrect")
    archive_size = archive.get("size_bytes")
    if isinstance(archive_size, bool) or not isinstance(archive_size, int) or archive_size <= 0:
        raise BundleArtifactError("candidate bundle archive size metadata is invalid")
    if archive_size != archive_path.stat().st_size or archive.get("sha256") != _sha256_file(archive_path):
        raise BundleArtifactError("candidate bundle archive hash/size mismatch")
    _archive_members_safe(archive_path, platform_name, bundle_paths)
    return manifest

def stage_candidate(
    repo_root: pathlib.Path, input_doc: dict[str, Any], manifest_path: pathlib.Path,
    archive_path: pathlib.Path, *, expected_run_id: str, expected_attempt: str,
    expected_ref: str, expected_repository: str, expected_job_id: str,
    expected_job_name: str, expected_commit_sha: str, artifact_id: str,
    upload_directory: pathlib.Path,
    expected_consumer_ref: str | None = None,
) -> dict[str, Any]:
    if not artifact_id.isdigit() or int(artifact_id) <= 0:
        raise BundleArtifactError("selected backend bundle artifact ID is invalid")
    manifest = verify_manifest(
        repo_root, input_doc, _read_json(manifest_path), archive_path,
        expected_run_id=expected_run_id, expected_attempt=expected_attempt,
        expected_ref=expected_ref, expected_repository=expected_repository,
        expected_job_id=expected_job_id, expected_job_name=expected_job_name,
        expected_commit_sha=expected_commit_sha, artifact_id=artifact_id,
    )
    temporary_root = pathlib.Path(tempfile.mkdtemp(prefix="rdt-backend-bundle-stage-"))
    staged_paths: list[pathlib.Path] = []
    upload_created = False
    try:
        _extract_and_compare(manifest, archive_path, temporary_root)
        for relative in manifest["bundle_paths"]:
            destination = repo_root / pathlib.PurePosixPath(relative)
            if destination.exists() or destination.is_symlink():
                raise BundleArtifactError(f"refusing to overwrite existing resource path: {relative}")
        for relative in manifest["bundle_paths"]:
            source = temporary_root / pathlib.PurePosixPath(relative)
            destination = repo_root / pathlib.PurePosixPath(relative)
            destination.parent.mkdir(parents=True, exist_ok=True)
            os.replace(source, destination)
            staged_paths.append(destination)
        staged_inventory = _bundle_inventory(repo_root, manifest["bundle_paths"], input_doc["inputs"]["platform"])
        if staged_inventory != manifest["bundle_inventory"]:
            raise BundleArtifactError("staged backend bundle inventory differs from the verified archive")

        source_manifest_sha = _sha256_file(manifest_path)
        history = _validate_reuse_history(manifest.get("reuse_history"))

        if (
            manifest.get("input_fingerprint_sha256")
            != input_doc.get("input_fingerprint_sha256")
            or manifest.get("inputs") != input_doc.get("inputs")
        ):
            previous_fingerprint = manifest["input_fingerprint_sha256"]
            manifest["inputs"] = input_doc["inputs"]
            manifest["input_fingerprint_sha256"] = input_doc["input_fingerprint_sha256"]
            manifest["input_fingerprint_migration"] = {
                "schema_version": 1,
                "kind": "approved-linux-package-only-reuse",
                "source_artifact_id": artifact_id,
                "source_run_id": expected_run_id,
                "source_attempt": expected_attempt,
                "source_commit_sha": expected_commit_sha,
                "previous_fingerprint_sha256": previous_fingerprint,
                "current_fingerprint_sha256": input_doc["input_fingerprint_sha256"],
                "ignored_source_paths": list(LEGACY_LINUX_PACKAGE_ONLY_IGNORED_PATHS),
            }
        current_identity = _validate_run_identity({
            "run_id": os.environ.get("GITHUB_RUN_ID", ""),
            "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT", ""),
            "ref": os.environ.get("GITHUB_REF", ""),
            "commit_sha": os.environ.get("GITHUB_SHA", ""),
        }, "current consuming run", expected_consumer_ref or expected_ref)
        current_repository = os.environ.get("GITHUB_REPOSITORY", "")
        if current_repository.casefold() != expected_repository.casefold():
            raise BundleArtifactError("current consuming run repository differs from the verified artifact repository")
        history.append({
            "source_run_id": expected_run_id,
            "source_attempt": expected_attempt,
            "source_artifact_id": artifact_id,
            "source_artifact_name": _attempt_artifact_name(input_doc["artifact_name"], expected_run_id, expected_attempt),
            "source_manifest_sha256": source_manifest_sha,
            "source_archive_sha256": manifest["archive"]["sha256"],
            "consumed_by_run_id": current_identity["run_id"],
            "consumed_by_attempt": current_identity["run_attempt"],
        })
        manifest["reuse_history"] = history
        manifest["artifact_produced_in"] = current_identity

        upload_directory.mkdir(parents=True, exist_ok=False)
        upload_created = True
        output_archive = upload_directory / archive_path.name
        shutil.copyfile(archive_path, output_archive)
        manifest["archive"] = {
            "filename": output_archive.name,
            "size_bytes": output_archive.stat().st_size,
            "sha256": _sha256_file(output_archive),
        }
        _write_json(upload_directory / "native-backend-bundle-manifest.json", manifest)
        return manifest
    except Exception:
        for path in reversed(staged_paths):
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path, ignore_errors=True)
            else:
                path.unlink(missing_ok=True)
        if upload_created:
            shutil.rmtree(upload_directory, ignore_errors=True)
        raise
    finally:
        shutil.rmtree(temporary_root, ignore_errors=True)

def _api_json(api_url: str, token: str, path: str) -> Any:
    request = urllib.request.Request(
        api_url.rstrip("/") + path,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "User-Agent": "RDT-Connect-native-backend-bundle-reuse",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.loads(response.read().decode("utf-8"))


def _validate_repository_full_name(value: Any) -> str:
    if not isinstance(value, str) or value.count("/") != 1:
        raise BundleArtifactError("GitHub repository must be owner/repository")
    owner, name = value.split("/", 1)
    if not owner or not name or any(ch.isspace() for ch in value):
        raise BundleArtifactError("GitHub repository must be owner/repository")
    return value


def find_candidate(
    *, api_url: str, token: str, repository: str, branch: str, current_run_id: str,
    artifact_name: str, job_name: str, job_step_name: str,
    workflow_path: str | None = None,
    allow_legacy_package_only: bool = False,
) -> dict[str, str] | None:
    if not repository or not token or not branch or not current_run_id.isdigit() or int(current_run_id) <= 0:
        raise BundleArtifactError("GitHub candidate selection context is incomplete")
    if branch.startswith("refs/") or not branch.strip():
        raise BundleArtifactError("backend bundle reuse is restricted to named branches")

    expected_workflow_path = workflow_path or _current_workflow_path()
    safe_workflow_path = _safe_relative(expected_workflow_path, "workflow")
    if len(safe_workflow_path.parts) != 3 or safe_workflow_path.parts[:2] != (".github", "workflows"):
        raise BundleArtifactError("backend bundle candidate lookup requires a canonical .github/workflows file")

    search_specs = [(safe_workflow_path, branch, None, None)]
    # The one-time pinned Linux package-only migration may also be selected
    # from a repair branch, but only when the caller explicitly opts in.
    if branch == "main" or allow_legacy_package_only:
        legacy_record = next(
            (
                (source_id, record)
                for source_id, record in LEGACY_LINUX_PACKAGE_ONLY_REUSE.items()
                if artifact_name == TARGETS[("linux", record["architecture"])]
                and (
                    not allow_legacy_package_only
                    or source_id in LEGACY_LINUX_PACKAGE_ONLY_RECENT_ARTIFACT_IDS
                )
            ),
            None,
        )
        if legacy_record is not None:
            source_id, record = legacy_record
            source_path = _safe_relative(record["workflow_path"], "legacy workflow")
            if len(source_path.parts) == 3 and source_path.parts[:2] == (".github", "workflows"):
                source_branch = record["ref"].removeprefix("refs/heads/")
                search_specs.append((source_path, source_branch, source_id, record))

    for source_path, source_branch, legacy_artifact_id, legacy_identity in search_specs:
        if legacy_identity is None:
            query = urllib.parse.urlencode({"branch": source_branch, "per_page": 100})
            workflow_file = urllib.parse.quote(source_path.name, safe="")
            runs_doc = _api_json(
                api_url,
                token,
                f"/repos/{repository}/actions/workflows/{workflow_file}/runs?{query}",
            )
            runs = runs_doc.get("workflow_runs", []) if isinstance(runs_doc, dict) else []
            if not isinstance(runs, list):
                raise BundleArtifactError("GitHub returned a malformed workflow-run list")
            runs = [row for row in runs if isinstance(row, dict)]
            runs.sort(
                key=lambda row: (str(row.get("created_at", "")), int(row.get("id") or 0)),
                reverse=True,
            )
            runs = runs[:40]
        else:
            # This migration is pinned to one producer run. Resolve that run
            # directly instead of relying on a rolling, capped workflow history.
            pinned_run_id = legacy_identity["run_id"]
            pinned_run = _api_json(
                api_url,
                token,
                f"/repos/{repository}/actions/runs/{pinned_run_id}",
            )
            runs = [pinned_run] if isinstance(pinned_run, dict) else []

        for run in runs:
            run_id = str(run.get("id", ""))
            if run_id == current_run_id or not run_id.isdigit() or int(run_id) <= 0:
                continue
            if run.get("status") != "completed" or run.get("head_branch") != source_branch:
                continue
            if run.get("event") == "pull_request":
                continue
            # GitHub can associate a manually dispatched run with an open PR
            # when its branch is that PR's head. Permit that metadata only for
            # the explicitly pinned legacy package-only producer. The exact
            # run/attempt/SHA/event/repository/job/artifact checks below still
            # have to match before the bundle can be selected.
            if run.get("pull_requests") and legacy_identity is None:
                continue

            run_path = run.get("path")
            if not isinstance(run_path, str) or run_path.split("@", 1)[0] != source_path.as_posix():
                continue

            run_attempt = str(run.get("run_attempt", ""))
            head_sha = run.get("head_sha")
            if not run_attempt.isdigit() or int(run_attempt) <= 0:
                continue
            if not isinstance(head_sha, str) or re.fullmatch(r"[0-9a-f]{40}", head_sha) is None:
                continue

            if legacy_identity is not None and (
                run_id != legacy_identity["run_id"]
                or run_attempt != legacy_identity["attempt"]
                or head_sha != legacy_identity["commit_sha"]
                or run.get("event") != "workflow_dispatch"
            ):
                continue

            head_repository = run.get("head_repository")
            base_repository = run.get("repository")
            if not isinstance(head_repository, dict) or not isinstance(base_repository, dict):
                continue
            if str(head_repository.get("full_name", "")).casefold() != repository.casefold():
                continue
            if str(base_repository.get("full_name", "")).casefold() != repository.casefold():
                continue

            jobs_doc = _api_json(
                api_url,
                token,
                f"/repos/{repository}/actions/runs/{run_id}/attempts/{run_attempt}/jobs?per_page=100",
            )
            jobs = jobs_doc.get("jobs", []) if isinstance(jobs_doc, dict) else []
            if not isinstance(jobs, list):
                continue

            matching_jobs = [
                job for job in jobs
                if isinstance(job, dict)
                and str(job.get("run_attempt")) == run_attempt
                and (
                    job.get("name") == job_name
                    or (
                        isinstance(job.get("name"), str)
                        and job["name"].endswith(" / " + job_name)
                    )
                )
                and job.get("status") == "completed"
            ]
            eligible_job = None
            for job in matching_jobs:
                steps = job.get("steps", [])
                if any(
                    isinstance(step, dict)
                    and step.get("name") == job_step_name
                    and step.get("conclusion") == "success"
                    for step in steps
                ):
                    eligible_job = job
                    break
            if eligible_job is None:
                continue

            artifact_doc = _api_json(
                api_url,
                token,
                f"/repos/{repository}/actions/runs/{run_id}/artifacts?per_page=100",
            )
            artifacts = artifact_doc.get("artifacts", []) if isinstance(artifact_doc, dict) else []
            expected_name = _attempt_artifact_name(artifact_name, run_id, run_attempt)
            for artifact in artifacts if isinstance(artifacts, list) else []:
                if not isinstance(artifact, dict):
                    continue
                if artifact.get("name") != expected_name or artifact.get("expired") is not False:
                    continue

                artifact_id = str(artifact.get("id", ""))
                size = artifact.get("size_in_bytes")
                if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
                    continue
                if not artifact_id.isdigit() or int(artifact_id) <= 0:
                    continue

                if legacy_identity is not None and (
                    artifact_id != legacy_artifact_id
                    or size != legacy_identity["size_bytes"]
                ):
                    continue

                source_run = artifact.get("workflow_run")
                if not isinstance(source_run, dict):
                    continue
                if str(source_run.get("id")) != run_id:
                    continue
                if source_run.get("head_branch") != source_branch or source_run.get("head_sha") != head_sha:
                    continue

                return {
                    "found": "true",
                    "run_id": run_id,
                    "run_attempt": run_attempt,
                    "commit_sha": head_sha,
                    "artifact_id": artifact_id,
                    "artifact_name": expected_name,
                    "producer_ref": f"refs/heads/{source_branch}",
                    "producer_workflow_path": source_path.as_posix(),
                }

    return None

def _append_github_output(values: dict[str, str]) -> None:
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as stream:
            for key, value in values.items():
                stream.write(f"{key}={value}\n")


def cmd_prepare(args: argparse.Namespace) -> int:
    environment = _read_json(args.environment_json)
    prepared = prepare_inputs(args.repo_root, args.platform, args.architecture, environment, args.source_path)
    _write_json(args.output, prepared)
    print(f"BACKEND_BUNDLE_INPUT_FINGERPRINT={prepared['input_fingerprint_sha256']}")
    return 0



def cmd_prepare_package_only(args: argparse.Namespace) -> int:
    manifest = _read_json(args.manifest)
    prepared = prepare_package_only_inputs(
        args.repo_root,
        args.platform,
        args.architecture,
        manifest,
        artifact_id=args.artifact_id,
        expected_run_id=args.expected_run_id,
        expected_attempt=args.expected_attempt,
        expected_ref=args.expected_ref,
        expected_commit_sha=args.expected_commit_sha,
        expected_cuda_architectures=args.cuda_architectures,
        expected_whisper_commit=args.whisper_commit,
    )
    _write_json(args.output, prepared)
    print("LINUX_PACKAGE_ONLY_INPUTS_PREPARED=PASS")
    print(f"BACKEND_BUNDLE_INPUT_FINGERPRINT={prepared['input_fingerprint_sha256']}")
    print(f"PACKAGE_ONLY_ARTIFACT_ID={args.artifact_id}")
    return 0

def cmd_create(args: argparse.Namespace) -> int:
    input_doc = _read_json(args.inputs)
    manifest = create_manifest(args.repo_root, input_doc, args.bundle_path, args.archive, args.job_name)
    _write_json(args.manifest, manifest)
    print(f"BACKEND_BUNDLE_CREATED={args.archive}")
    print(f"BACKEND_BUNDLE_SHA256={manifest['archive']['sha256']}")
    return 0


def cmd_select(args: argparse.Namespace) -> int:
    values = {
        "found": "false",
        "run_id": "",
        "run_attempt": "",
        "commit_sha": "",
        "artifact_id": "",
        "artifact_name": "",
        "producer_ref": "",
        "producer_workflow_path": "",
    }
    try:
        candidate = find_candidate(
            api_url=args.api_url, token=args.token, repository=args.repository,
            branch=args.branch, current_run_id=args.current_run_id,
            artifact_name=args.artifact_name, job_name=args.job_name,
            job_step_name=args.job_step_name, workflow_path=args.workflow_path,
            allow_legacy_package_only=args.allow_legacy_package_only == "true",
        )
        if candidate:
            values.update(candidate)
            print(f"BACKEND_BUNDLE_CANDIDATE={values['run_id']}#{values['run_attempt']} artifact={values['artifact_id']}")
        else:
            print("BACKEND_BUNDLE_CACHE_MISS: no compatible prior artifact found")
    except (BundleArtifactError, urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError, ValueError) as exc:
        print(f"BACKEND_BUNDLE_CACHE_UNAVAILABLE: {type(exc).__name__}: {exc}")
    _append_github_output(values)
    return 0


def cmd_stage(args: argparse.Namespace) -> int:
    input_doc = _read_json(args.inputs)
    manifest = stage_candidate(
        args.repo_root, input_doc, args.manifest, args.archive,
        expected_run_id=args.expected_run_id, expected_attempt=args.expected_attempt,
        expected_ref=args.expected_ref, expected_repository=args.expected_repository,
        expected_job_id=args.expected_job_id, expected_job_name=args.expected_job_name,
        expected_commit_sha=args.expected_commit_sha, artifact_id=args.artifact_id,
        upload_directory=args.upload_directory,
        expected_consumer_ref=args.expected_consumer_ref,
    )
    print(
        "BACKEND_BUNDLE_REUSE_ACCEPTED: source run " + args.expected_run_id
        + " attempt " + args.expected_attempt + " artifact " + args.artifact_id
    )
    print(f"BACKEND_BUNDLE_FINGERPRINT={manifest['input_fingerprint_sha256']}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser("prepare")
    prepare.add_argument("--repo-root", type=pathlib.Path, required=True)
    prepare.add_argument("--platform", choices=("windows", "linux"), required=True)
    prepare.add_argument("--architecture", choices=("x64", "ARM64"), required=True)
    prepare.add_argument("--environment-json", type=pathlib.Path, required=True)
    prepare.add_argument("--source-path", action="append", default=None)
    prepare.add_argument("--output", type=pathlib.Path, required=True)
    prepare.set_defaults(func=cmd_prepare)
    package_only = commands.add_parser("prepare-package-only")
    package_only.add_argument("--repo-root", type=pathlib.Path, required=True)
    package_only.add_argument("--platform", choices=("linux",), required=True)
    package_only.add_argument("--architecture", choices=("x64", "ARM64"), required=True)
    package_only.add_argument("--manifest", type=pathlib.Path, required=True)
    package_only.add_argument("--artifact-id", required=True)
    package_only.add_argument("--expected-run-id", required=True)
    package_only.add_argument("--expected-attempt", required=True)
    package_only.add_argument("--expected-ref", required=True)
    package_only.add_argument("--expected-commit-sha", required=True)
    package_only.add_argument("--cuda-architectures", required=True)
    package_only.add_argument("--whisper-commit", required=True)
    package_only.add_argument("--output", type=pathlib.Path, required=True)
    package_only.set_defaults(func=cmd_prepare_package_only)
    create = commands.add_parser("create")
    create.add_argument("--repo-root", type=pathlib.Path, required=True)
    create.add_argument("--inputs", type=pathlib.Path, required=True)
    create.add_argument("--bundle-path", action="append", required=True)
    create.add_argument("--archive", type=pathlib.Path, required=True)
    create.add_argument("--manifest", type=pathlib.Path, required=True)
    create.add_argument("--job-name", required=True)
    create.set_defaults(func=cmd_create)
    select = commands.add_parser("select")
    select.add_argument("--api-url", default=os.environ.get("GITHUB_API_URL", "https://api.github.com"))
    select.add_argument("--token", default=os.environ.get("GITHUB_TOKEN", ""))
    select.add_argument("--repository", default=os.environ.get("GITHUB_REPOSITORY", ""))
    select.add_argument("--branch", default=os.environ.get("GITHUB_REF_NAME", ""))
    select.add_argument("--current-run-id", default=os.environ.get("GITHUB_RUN_ID", ""))
    select.add_argument("--workflow-path", default=None)
    select.add_argument("--artifact-name", required=True)
    select.add_argument("--job-name", required=True)
    select.add_argument("--job-step-name", default="Upload reusable native backend bundle")
    select.add_argument(
        "--allow-legacy-package-only", choices=("true", "false"), default="false",
        help="allow the exact pinned Linux legacy bundle only for package-only reuse runs",
    )
    select.set_defaults(func=cmd_select)
    stage = commands.add_parser("stage")
    stage.add_argument("--repo-root", type=pathlib.Path, required=True)
    stage.add_argument("--inputs", type=pathlib.Path, required=True)
    stage.add_argument("--manifest", type=pathlib.Path, required=True)
    stage.add_argument("--archive", type=pathlib.Path, required=True)
    stage.add_argument("--expected-run-id", required=True)
    stage.add_argument("--expected-attempt", required=True)
    stage.add_argument("--expected-ref", required=True)
    stage.add_argument("--expected-repository", required=True)
    stage.add_argument("--expected-job-id", required=True)
    stage.add_argument("--expected-job-name", required=True)
    stage.add_argument("--expected-commit-sha", required=True)
    stage.add_argument("--artifact-id", required=True)
    stage.add_argument("--upload-directory", type=pathlib.Path, required=True)
    stage.add_argument("--expected-consumer-ref", default=os.environ.get("GITHUB_REF", ""))
    stage.set_defaults(func=cmd_stage)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        return args.func(args)
    except (BundleArtifactError, OSError, ValueError, json.JSONDecodeError, tarfile.TarError, zipfile.BadZipFile) as exc:
        print(f"ERROR: {exc}", file=__import__("sys").stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
