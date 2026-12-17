#!/usr/bin/env python3
"""Build and verify exact-input Linux worker component caches for GitHub Actions.

Only finished worker executables are cached. CMake build directories, temporary
objects, backend folders, and final installers are never included.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import shutil
import stat
import struct
import subprocess
import sys
from typing import Any

SCHEMA = "rdt-connect-linux-worker-component-cache"
SCHEMA_VERSION = 1
VULKAN_SELECTOR_PATCH_PATH = "backend/whisper_cpp/worker/patches/ggml-vulkan-physical-selector-v1.patch"

COMPONENTS: dict[str, dict[str, Any]] = {
    "cpu": {
        "filename": "rdt_whisper_worker",
        "cmake": {"cuda": "OFF", "vulkan": "OFF", "dotprod": "OFF"},
        "source_paths": [
            "backend/whisper_cpp/engine-pins.json",
            "backend/whisper_cpp/scripts/build-linux-worker.sh",
            "backend/whisper_cpp/worker",
            "rdt_connect/scripts/native_backend_component_cache.py",
            ".github/scripts/prepare-linux-worker-component.sh",
        ],
        "toolchain": ["cmake", "ninja", "whisper_cpp_commit", "whisper_cpp_submodules", "cc", "cxx", "linker"],
    },
    "cuda": {
        "filename": "rdt_whisper_worker_cuda",
        "cmake": {"cuda": "ON", "vulkan": "OFF", "dotprod": "OFF"},
        "source_paths": [
            "backend/whisper_cpp/engine-pins.json",
            "backend/whisper_cpp/scripts/verify_engine_checkout.py",
            "backend/whisper_cpp/worker",
            "rdt_connect/scripts/cuda_architecture_policy.py",
            "rdt_connect/scripts/prepare-linux-worker.sh",
            "rdt_connect/scripts/native_backend_component_cache.py",
            ".github/scripts/prepare-linux-worker-component.sh",
        ],
        "toolchain": ["cmake", "ninja", "whisper_cpp_commit", "whisper_cpp_submodules", "cc", "cxx", "linker", "nvcc"],
    },
    "vulkan": {
        "filename": "rdt_whisper_worker_vulkan",
        "cmake": {"cuda": "OFF", "vulkan": "ON", "dotprod": "OFF"},
        "source_paths": [
            "backend/whisper_cpp/engine-pins.json",
            "backend/whisper_cpp/scripts/verify_engine_checkout.py",
            "backend/whisper_cpp/worker",
            VULKAN_SELECTOR_PATCH_PATH,
            "rdt_connect/scripts/prepare-linux-worker.sh",
            "rdt_connect/scripts/native_backend_component_cache.py",
            ".github/scripts/prepare-linux-worker-component.sh",
        ],
        "toolchain": ["cmake", "ninja", "whisper_cpp_commit", "whisper_cpp_submodules", "cc", "cxx", "linker", "glslc"],
    },
    "dotprod": {
        "filename": "rdt_whisper_worker_dotprod",
        "cmake": {"cuda": "OFF", "vulkan": "OFF", "dotprod": "ON"},
        "source_paths": [
            "backend/whisper_cpp/engine-pins.json",
            "backend/whisper_cpp/scripts/verify_engine_checkout.py",
            "backend/whisper_cpp/worker",
            "rdt_connect/scripts/prepare-linux-worker.sh",
            "rdt_connect/scripts/native_backend_component_cache.py",
            ".github/scripts/prepare-linux-worker-component.sh",
        ],
        "toolchain": ["cmake", "ninja", "whisper_cpp_commit", "whisper_cpp_submodules", "cc", "cxx", "linker"],
    },
}


class ComponentCacheError(RuntimeError):
    """A worker cache cannot be trusted or used for the current build."""


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha256_file(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _safe_digest(value: Any, label: str) -> str:
    if not isinstance(value, str) or len(value) != 64 or any(ch not in "0123456789abcdef" for ch in value):
        raise ComponentCacheError(f"{label} is not a lowercase SHA-256 digest")
    return value


def _safe_commit(value: Any, label: str) -> str:
    if not isinstance(value, str) or len(value) != 40 or any(ch not in "0123456789abcdef" for ch in value):
        raise ComponentCacheError(f"{label} is not a lowercase Git commit SHA")
    return value


def _safe_relative(value: str) -> pathlib.PurePosixPath:
    candidate = pathlib.PurePosixPath(value)
    if not value or candidate.is_absolute() or ".." in candidate.parts or "\\" in value or candidate.as_posix() != value:
        raise ComponentCacheError(f"unsafe source path in component cache: {value!r}")
    return candidate


def _validate_input_document(document: Any) -> dict[str, Any]:
    if not isinstance(document, dict) or document.get("schema") != "rdt-connect-native-backend-bundle-inputs":
        raise ComponentCacheError("backend input manifest schema is invalid")
    if document.get("schema_version") != 1:
        raise ComponentCacheError("backend input manifest schema version is invalid")
    inputs = document.get("inputs")
    if not isinstance(inputs, dict) or inputs.get("platform") != "linux":
        raise ComponentCacheError("worker component cache only supports Linux")
    if inputs.get("architecture") not in ("x64", "ARM64"):
        raise ComponentCacheError("worker component cache target architecture is unsupported")
    expected_artifact = f"rdt-connect-backend-bundle-linux-{inputs['architecture']}"
    if document.get("artifact_name") != expected_artifact:
        raise ComponentCacheError("backend input artifact name does not match Linux worker architecture")
    if not isinstance(inputs.get("source_paths"), list) or not isinstance(inputs.get("source_inventory"), list):
        raise ComponentCacheError("backend input source contract is malformed")
    if not isinstance(inputs.get("environment"), dict):
        raise ComponentCacheError("backend input environment is missing")
    fingerprint = document.get("input_fingerprint_sha256")
    if _safe_digest(fingerprint, "backend input fingerprint") != _sha256_bytes(_canonical(inputs)):
        raise ComponentCacheError("backend input fingerprint does not match canonical inputs")
    inventory = inputs["source_inventory"]
    if inventory != sorted(inventory, key=lambda row: str(row[0]) if isinstance(row, list) and row else ""):
        raise ComponentCacheError("backend input source inventory is not sorted")
    paths = []
    for row in inventory:
        if not isinstance(row, list) or len(row) != 5:
            raise ComponentCacheError("backend input source inventory row is malformed")
        path_value, mode, kind, digest, size = row
        _safe_relative(path_value)
        if mode not in ("100644", "100755", "120000", "160000"):
            raise ComponentCacheError("backend input source inventory mode is invalid")
        if kind not in ("file", "symlink", "gitlink"):
            raise ComponentCacheError("backend input source inventory kind is invalid")
        _safe_digest(digest, "backend source inventory hash")
        if isinstance(size, bool) or not isinstance(size, int) or size < 0:
            raise ComponentCacheError("backend input source inventory size is invalid")
        paths.append(path_value)
    for source in inputs["source_paths"]:
        _safe_relative(source)
        if not any(item == source or item.startswith(source.rstrip("/") + "/") for item in paths):
            raise ComponentCacheError(f"backend source inventory omits required input: {source}")
    return document


def _load_inputs(path: pathlib.Path) -> dict[str, Any]:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ComponentCacheError(f"cannot read backend bundle inputs: {exc}") from exc
    return _validate_input_document(document)


def _git_source_inventory(repo_root: pathlib.Path, source_paths: list[str]) -> list[list[object]]:
    root = repo_root.resolve(strict=True)
    for source in source_paths:
        _safe_relative(source)
    completed = subprocess.run(
        ["git", "ls-files", "-s", "-z", "--", *source_paths],
        cwd=root,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if completed.returncode:
        detail = completed.stderr.decode("utf-8", errors="replace").strip()
        raise ComponentCacheError(f"cannot enumerate tracked component sources: {detail}")
    entries: list[list[object]] = []
    for record in completed.stdout.split(b"\0"):
        if not record:
            continue
        try:
            metadata, raw_path = record.split(b"\t", 1)
            fields = metadata.decode("ascii").split()
        except (ValueError, UnicodeDecodeError) as exc:
            raise ComponentCacheError("Git returned a malformed component source inventory") from exc
        if len(fields) != 3 or fields[2] != "0":
            raise ComponentCacheError("Git index contains unmerged component source entries")
        mode, _object_id, _stage = fields
        relative = os.fsdecode(raw_path)
        _safe_relative(relative)
        path = root / relative
        if mode == "160000":
            payload = _object_id.encode("ascii")
            kind = "gitlink"
        elif mode == "120000":
            if path.is_symlink():
                payload = os.fsencode(os.readlink(path))
            else:
                raise ComponentCacheError(f"tracked component symlink is missing: {relative}")
            kind = "symlink"
        elif mode in ("100644", "100755"):
            if path.is_symlink() or not path.is_file():
                raise ComponentCacheError(f"tracked component source is missing or unsafe: {relative}")
            payload = path.read_bytes()
            kind = "file"
        else:
            raise ComponentCacheError(f"unsupported Git file mode {mode}: {relative}")
        entries.append([relative, mode, kind, _sha256_bytes(payload), len(payload)])
    if VULKAN_SELECTOR_PATCH_PATH in source_paths:
        patch_path = root / VULKAN_SELECTOR_PATCH_PATH
        if patch_path.is_symlink() or not patch_path.is_file():
            raise ComponentCacheError(
                "approved Vulkan selector patch is missing or unsafe: "
                + VULKAN_SELECTOR_PATCH_PATH
            )
        try:
            resolved_patch = patch_path.resolve(strict=True)
            resolved_patch.relative_to(root)
        except (OSError, ValueError) as exc:
            raise ComponentCacheError(
                "approved Vulkan selector patch resolves outside the repository"
            ) from exc

        if not any(str(row[0]) == VULKAN_SELECTOR_PATCH_PATH for row in entries):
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
    tracked = [str(row[0]) for row in entries]
    missing = [source for source in source_paths if not any(path == source or path.startswith(source.rstrip("/") + "/") for path in tracked)]
    if missing:
        raise ComponentCacheError("component source inventory is missing: " + ", ".join(missing))
    return entries


def _current_source_inventory(repo_root: pathlib.Path, inputs: dict[str, Any], component: str) -> list[list[object]]:
    if component not in COMPONENTS:
        raise ComponentCacheError(f"unsupported Linux worker component: {component}")
    helper_path = pathlib.Path(__file__).resolve()
    try:
        helper_relative = helper_path.relative_to(repo_root.resolve(strict=True)).as_posix()
    except ValueError as exc:
        raise ComponentCacheError("component cache helper is outside the repository") from exc
    source_paths = sorted(set(COMPONENTS[component]["source_paths"] + [helper_relative]))
    return _git_source_inventory(repo_root, source_paths)


def _linux_vulkan_package_identity() -> str:
    completed = subprocess.run(
        [
            "dpkg-query", "--show", "--showformat=${binary:Package}=${Version}\n",
            "libvulkan-dev", "spirv-headers", "glslc",
        ],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "unknown dpkg-query error").strip()
        raise ComponentCacheError(f"cannot capture required Vulkan package versions: {detail[:240]}")
    lines = sorted(line.strip() for line in completed.stdout.splitlines() if line.strip())
    names = {line.split("=", 1)[0].split(":", 1)[0] for line in lines if "=" in line}
    if names != {"libvulkan-dev", "spirv-headers", "glslc"}:
        raise ComponentCacheError("captured Vulkan package identity is incomplete")
    return "\n".join(lines)


def _environment_identity(inputs: dict[str, Any], component: str) -> dict[str, Any]:
    environment = inputs["inputs"].get("environment")
    if not isinstance(environment, dict):
        raise ComponentCacheError("captured backend environment is missing")
    runner = environment.get("runner")
    toolchain = environment.get("toolchain")
    configuration = environment.get("configuration")
    if not isinstance(runner, dict) or not isinstance(toolchain, dict) or not isinstance(configuration, dict):
        raise ComponentCacheError("captured runner, toolchain, or build configuration is malformed")
    required_runner = ("runner_os", "runner_arch", "image_os", "image_version", "system", "release", "machine", "libc")
    if any(not isinstance(runner.get(key), str) or not runner.get(key) for key in required_runner):
        raise ComponentCacheError("captured runner identity is incomplete")
    architecture = inputs["inputs"]["architecture"]
    expected_arch = "X64" if architecture == "x64" else "ARM64"
    expected_machines = {"x86_64"} if architecture == "x64" else {"aarch64", "arm64"}
    if runner["runner_os"] != "Linux" or runner["runner_arch"].upper() != expected_arch:
        raise ComponentCacheError("captured runner OS/architecture does not match the worker target")
    if runner["machine"].lower() not in expected_machines:
        raise ComponentCacheError("captured runner machine identity does not match the worker target")
    toolchain_keys = COMPONENTS[component]["toolchain"]
    selected_toolchain = {key: toolchain.get(key) for key in toolchain_keys}
    package_inventory_sha256 = toolchain.get("dpkg_inventory_sha256")
    if (
        not isinstance(package_inventory_sha256, str)
        or len(package_inventory_sha256) != 64
        or any(character not in "0123456789abcdef" for character in package_inventory_sha256)
    ):
        raise ComponentCacheError("captured installed Debian package inventory SHA-256 is missing or malformed")
    # Every component can be affected by installed headers, link libraries, or
    # runtime packages. Keep the whole package inventory in every cache key.
    selected_toolchain["dpkg_inventory_sha256"] = package_inventory_sha256
    missing = [
        key for key, value in selected_toolchain.items()
        if not isinstance(value, str) or (not value and key != "whisper_cpp_submodules")
    ]
    if missing:
        raise ComponentCacheError("captured component toolchain is missing: " + ", ".join(missing))
    if component == "vulkan":
        selected_toolchain["linux_vulkan_packages"] = _linux_vulkan_package_identity()
    expected_target = f"linux-{architecture}"
    if configuration.get("target") != expected_target:
        raise ComponentCacheError("captured build target does not match the Linux worker architecture")
    if configuration.get("whisper_cpp_pin") != toolchain.get("whisper_cpp_commit"):
        raise ComponentCacheError("captured whisper.cpp pin does not match the verified source commit")
    selected_configuration: dict[str, Any] = {
        "target": configuration.get("target"),
        "whisper_cpp_pin": configuration.get("whisper_cpp_pin"),
        "build_type": "Release",
        "vulkan_required": configuration.get("vulkan_required"),
        "cuda_required": configuration.get("cuda_required"),
    }
    if selected_configuration["vulkan_required"] is not True or selected_configuration["cuda_required"] is not True:
        raise ComponentCacheError("captured required accelerator build policy is incomplete")
    expected_cpu_baseline = (
        "generic-x86-64-v1" if architecture == "x64"
        else "portable-arm64-plus-explicit-dotprod"
    )
    if configuration.get("cpu_isa_baseline") != expected_cpu_baseline:
        raise ComponentCacheError("captured portable CPU ISA baseline does not match target policy")
    if component == "cpu":
        selected_configuration["cpu_isa_baseline"] = configuration.get("cpu_isa_baseline")
    if component == "cuda":
        selected_configuration["cuda_architectures"] = configuration.get("cuda_architectures")
        if not selected_configuration["cuda_architectures"]:
            raise ComponentCacheError("approved CUDA architecture policy is missing")
    if component == "dotprod":
        selected_configuration["arm_dotprod_required"] = configuration.get("arm_dotprod_required")
        if architecture != "ARM64" or selected_configuration["arm_dotprod_required"] is not True:
            raise ComponentCacheError("dot-product cache is valid only for the required ARM64 component")
    elif configuration.get("arm_dotprod_required") is not (architecture == "ARM64"):
        raise ComponentCacheError("captured ARM dot-product requirement does not match target architecture")
    return {"runner": dict(runner), "toolchain": selected_toolchain, "configuration": selected_configuration}


def _context(inputs: dict[str, Any], component: str, source_inventory: list[list[object]]) -> dict[str, Any]:
    if component not in COMPONENTS:
        raise ComponentCacheError(f"unsupported Linux worker component: {component}")
    architecture = inputs["inputs"]["architecture"]
    if component == "dotprod" and architecture != "ARM64":
        raise ComponentCacheError("ARM dot-product component is valid only for Linux ARM64")
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    ref = os.environ.get("GITHUB_REF", "")
    if not repository or not ref.startswith("refs/heads/"):
        raise ComponentCacheError("component cache requires a named-branch GitHub Actions context")
    component_paths = set(COMPONENTS[component]["source_paths"])
    # Keep only source records under the narrow component-specific build inputs.
    selected_inventory = [
        row for row in source_inventory
        if (component == "vulkan" or str(row[0]) != VULKAN_SELECTOR_PATCH_PATH)
        and any(
            str(row[0]) == item
            or str(row[0]).startswith(item.rstrip("/") + "/")
            for item in component_paths
        )
    ]
    if not selected_inventory:
        raise ComponentCacheError("component source inventory is empty")
    current_environment = _environment_identity(inputs, component)
    identity = {
        "schema": SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "repository": repository,
        "ref": ref,
        "platform": "linux",
        "architecture": architecture,
        "component": component,
        "filename": COMPONENTS[component]["filename"],
        "cmake_options": COMPONENTS[component]["cmake"],
        "environment": current_environment,
        "source_inventory": selected_inventory,
    }
    fingerprint = _sha256_bytes(_canonical(identity))
    key_prefix = f"rdt-linux-worker-v{SCHEMA_VERSION}-{architecture}-{component}-{fingerprint}"
    run_id = os.environ.get("GITHUB_RUN_ID", "")
    attempt = os.environ.get("GITHUB_RUN_ATTEMPT", "")
    if not run_id.isdigit() or int(run_id) <= 0 or not attempt.isdigit() or int(attempt) <= 0:
        raise ComponentCacheError("GitHub run ID/attempt is invalid")
    return {
        "identity": identity,
        "fingerprint": fingerprint,
        "key_prefix": key_prefix,
        "save_key": key_prefix,
        "restore_prefix": key_prefix + "-",
    }


def _source_context(repo_root: pathlib.Path, inputs: dict[str, Any], component: str) -> tuple[list[list[object]], dict[str, Any]]:
    source_inventory = _current_source_inventory(repo_root, inputs, component)
    context = _context(inputs, component, source_inventory)
    return source_inventory, context


def _elf_machine(path: pathlib.Path) -> int:
    with path.open("rb") as stream:
        header = stream.read(20)
    if len(header) < 20 or header[:4] != b"\x7fELF":
        raise ComponentCacheError(f"worker is not an ELF executable: {path.name}")
    elf_class, data_encoding = header[4], header[5]
    if elf_class != 2 or data_encoding not in (1, 2):
        raise ComponentCacheError(f"worker is not a supported 64-bit ELF executable: {path.name}")
    endian = "<" if data_encoding == 1 else ">"
    return struct.unpack(endian + "H", header[18:20])[0]


def _validate_worker(path: pathlib.Path, architecture: str, expected_name: str) -> dict[str, Any]:
    if path.name != expected_name:
        raise ComponentCacheError(f"expected worker filename {expected_name}; got {path.name}")
    if path.is_symlink() or not path.is_file() or not os.access(path, os.X_OK):
        raise ComponentCacheError("worker must be a regular executable file, not a symlink")
    if path.stat().st_size <= 0:
        raise ComponentCacheError("worker executable is empty")
    machine = _elf_machine(path)
    expected_machine = 62 if architecture == "x64" else 183
    if machine != expected_machine:
        raise ComponentCacheError(f"ELF machine {machine} does not match Linux {architecture} ({expected_machine})")
    return {
        "filename": expected_name,
        "size_bytes": path.stat().st_size,
        "sha256": _sha256_file(path),
        "mode": stat.S_IMODE(path.stat().st_mode),
        "elf_machine": machine,
    }


def _run_identity() -> dict[str, str]:
    run = {
        "run_id": os.environ.get("GITHUB_RUN_ID", ""),
        "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT", ""),
        "commit_sha": os.environ.get("GITHUB_SHA", ""),
        "ref": os.environ.get("GITHUB_REF", ""),
    }
    if not run["run_id"].isdigit() or int(run["run_id"]) <= 0:
        raise ComponentCacheError("GITHUB_RUN_ID is invalid")
    if not run["run_attempt"].isdigit() or int(run["run_attempt"]) <= 0:
        raise ComponentCacheError("GITHUB_RUN_ATTEMPT is invalid")
    if len(run["commit_sha"]) != 40 or any(ch not in "0123456789abcdef" for ch in run["commit_sha"]):
        raise ComponentCacheError("GITHUB_SHA is invalid")
    if not run["ref"].startswith("refs/heads/"):
        raise ComponentCacheError("GITHUB_REF is not a named branch")
    return run


def _cpu_policy(inputs: dict[str, Any], component: str, argument: str | None) -> dict[str, Any] | None:
    if component != "cpu":
        if argument:
            raise ComponentCacheError("CPU ISA policy metadata may be supplied only for the CPU worker")
        return None
    configuration = inputs["inputs"]["environment"]["configuration"]
    expected = "generic-x86-64-v1" if inputs["inputs"]["architecture"] == "x64" else "portable-arm64-plus-explicit-dotprod"
    captured = configuration.get("cpu_isa_baseline")
    if captured != expected or argument != expected:
        raise ComponentCacheError(f"CPU cache requires verified ISA policy {expected}")
    return {"verified": True, "baseline": expected}


def cmd_keys(args: argparse.Namespace) -> int:
    inputs = _load_inputs(args.inputs)
    for component in COMPONENTS:
        if component == "dotprod" and inputs["inputs"]["architecture"] != "ARM64":
            continue
        # Current tracked inventory is re-read for every component; this also catches missing sources.
        source_inventory, context = _source_context(args.repo_root, inputs, component)
        output_prefix = component
        values = {
            f"{output_prefix}_key": context["save_key"],
            f"{output_prefix}_restore_prefix": context["restore_prefix"],
            f"{output_prefix}_fingerprint": context["fingerprint"],
            f"{output_prefix}_cache_path": str(args.cache_root / component),
            f"{output_prefix}_source_count": str(len(source_inventory)),
        }
        output_path = os.environ.get("GITHUB_OUTPUT")
        if output_path:
            with open(output_path, "a", encoding="utf-8") as stream:
                for key, value in values.items():
                    stream.write(f"{key}={value}\n")
        print(f"LINUX_WORKER_COMPONENT_KEY_READY={component} fingerprint={context['fingerprint']}")
    return 0


def cmd_create(args: argparse.Namespace) -> int:
    inputs = _load_inputs(args.inputs)
    source_inventory, context = _source_context(args.repo_root, inputs, args.component)
    policy = _cpu_policy(inputs, args.component, args.cpu_policy)
    if args.worker.is_symlink():
        raise ComponentCacheError("worker source must not be a symlink")
    try:
        worker = args.worker.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ComponentCacheError(f"worker source cannot be resolved safely: {exc}") from exc
    binary = _validate_worker(worker, inputs["inputs"]["architecture"], context["identity"]["filename"])
    cache_dir = args.cache_dir
    if cache_dir.is_symlink():
        raise ComponentCacheError("worker component cache path must not be a symlink")
    cache_dir.mkdir(parents=True, exist_ok=True)
    if any(cache_dir.iterdir()):
        raise ComponentCacheError("refusing to create a worker component cache in a non-empty directory")
    cached_worker = cache_dir / context["identity"]["filename"]
    shutil.copy2(worker, cached_worker)
    manifest = {
        "schema": SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "identity": context["identity"],
        "component_fingerprint_sha256": context["fingerprint"],
        "source_inventory_sha256": _sha256_bytes(_canonical(source_inventory)),
        "producer": {
            **_run_identity(),
            "runner": context["identity"]["environment"]["runner"],
        },
        "reuse_history": [],
        "cpu_policy": policy,
        "binary": binary,
    }
    (cache_dir / "component-manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(f"LINUX_WORKER_COMPONENT_CACHE_CREATED={args.component}")
    print(f"LINUX_WORKER_COMPONENT_FINGERPRINT={context['fingerprint']}")
    print(f"LINUX_WORKER_COMPONENT_SHA256={binary['sha256']}")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    inputs = _load_inputs(args.inputs)
    source_inventory, context = _source_context(args.repo_root, inputs, args.component)
    if args.cache_dir.is_symlink() or not args.cache_dir.is_dir():
        raise ComponentCacheError("worker component cache path is missing or is a symlink")
    manifest_path = args.cache_dir / "component-manifest.json"
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise ComponentCacheError("worker component cache manifest is missing or unsafe")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ComponentCacheError(f"component cache manifest is unavailable or malformed: {exc}") from exc
    if not isinstance(manifest, dict) or manifest.get("schema") != SCHEMA or manifest.get("schema_version") != SCHEMA_VERSION:
        raise ComponentCacheError("worker component cache schema/version mismatch")
    if manifest.get("identity") != context["identity"]:
        raise ComponentCacheError("cached worker does not match current component inputs, target, branch, or runner")
    if manifest.get("component_fingerprint_sha256") != context["fingerprint"]:
        raise ComponentCacheError("cached worker component fingerprint mismatch")
    if manifest.get("source_inventory_sha256") != _sha256_bytes(_canonical(source_inventory)):
        raise ComponentCacheError("cached worker source inventory differs from current tracked source files")
    producer = manifest.get("producer")
    if not isinstance(producer, dict):
        raise ComponentCacheError("cached worker producer provenance is malformed")
    for field in ("run_id", "run_attempt"):
        if not str(producer.get(field, "")).isdigit() or int(producer[field]) <= 0:
            raise ComponentCacheError(f"cached worker producer {field} is invalid")
    _safe_commit(producer.get("commit_sha"), "cached worker producer commit SHA")
    if producer.get("ref") != context["identity"]["ref"]:
        raise ComponentCacheError("cached worker producer ref differs from current branch")
    if producer.get("runner") != context["identity"]["environment"]["runner"]:
        raise ComponentCacheError("cached worker producer runner identity differs from current runner")
    policy = _cpu_policy(inputs, args.component, (manifest.get("cpu_policy") or {}).get("baseline") if args.component == "cpu" else None)
    if manifest.get("cpu_policy") != policy:
        raise ComponentCacheError("cached CPU worker ISA policy evidence is missing or inconsistent")
    worker = args.cache_dir / context["identity"]["filename"]
    actual = _validate_worker(worker, inputs["inputs"]["architecture"], context["identity"]["filename"])
    if manifest.get("binary") != actual:
        raise ComponentCacheError("cached worker hash/size/mode/ELF identity does not match manifest")
    if args.destination is not None:
        args.destination.parent.mkdir(parents=True, exist_ok=True)
        if args.destination.exists() or args.destination.is_symlink():
            raise ComponentCacheError(f"refusing to overwrite staged worker: {args.destination}")
        shutil.copy2(worker, args.destination)
        _validate_worker(args.destination, inputs["inputs"]["architecture"], context["identity"]["filename"])
    history = manifest.get("reuse_history")
    if not isinstance(history, list):
        raise ComponentCacheError("cached worker reuse history is malformed")
    current = _run_identity()
    manifest["reuse_history"] = (history[-19:] + [{
        "source_run_id": producer["run_id"],
        "source_attempt": producer["run_attempt"],
        "source_commit_sha": producer["commit_sha"],
        "consumed_by_run_id": current["run_id"],
        "consumed_by_attempt": current["run_attempt"],
        "binary_sha256": actual["sha256"],
    }])
    manifest["last_verified_by"] = current
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(
        f"LINUX_WORKER_COMPONENT_CACHE_HIT={args.component} "
        f"producer_run={producer['run_id']} producer_attempt={producer['run_attempt']}"
    )
    print(f"LINUX_WORKER_COMPONENT_SHA256={actual['sha256']}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    keys = sub.add_parser("keys")
    keys.add_argument("--repo-root", type=pathlib.Path, required=True)
    keys.add_argument("--inputs", type=pathlib.Path, required=True)
    keys.add_argument("--cache-root", type=pathlib.Path, required=True)
    keys.set_defaults(func=cmd_keys)
    create = sub.add_parser("create")
    create.add_argument("--repo-root", type=pathlib.Path, required=True)
    create.add_argument("--inputs", type=pathlib.Path, required=True)
    create.add_argument("--component", choices=tuple(COMPONENTS), required=True)
    create.add_argument("--worker", type=pathlib.Path, required=True)
    create.add_argument("--cache-dir", type=pathlib.Path, required=True)
    create.add_argument("--cpu-policy")
    create.set_defaults(func=cmd_create)
    verify = sub.add_parser("verify")
    verify.add_argument("--repo-root", type=pathlib.Path, required=True)
    verify.add_argument("--inputs", type=pathlib.Path, required=True)
    verify.add_argument("--component", choices=tuple(COMPONENTS), required=True)
    verify.add_argument("--cache-dir", type=pathlib.Path, required=True)
    verify.add_argument("--destination", type=pathlib.Path, required=True)
    verify.set_defaults(func=cmd_verify)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except (ComponentCacheError, OSError, ValueError) as exc:
        print(f"LINUX_WORKER_COMPONENT_CACHE_REJECTED: {exc}", file=sys.stderr, flush=True)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
