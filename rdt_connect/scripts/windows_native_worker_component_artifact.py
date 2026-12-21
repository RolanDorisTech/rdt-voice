#!/usr/bin/env python3
"""Fingerprint, cache, and verify independent native Windows worker components."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import pathlib
import platform
import re
import shutil
import struct
import subprocess
import sys
from typing import Any

SCHEMA = "rdt-connect-windows-native-worker-component"
SCHEMA_VERSION = 1

WORKERS = {
    "cpu": "rdt_whisper_worker.exe",
    "cuda": "rdt_whisper_worker_cuda.exe",
    "vulkan": "rdt_whisper_worker_vulkan.exe",
    "dotprod": "rdt_whisper_worker_dotprod.exe",
}

COMMON_FILES = (
    ".github/scripts/fetch-pinned-whisper-source.ps1",
    "backend/whisper_cpp/engine-pins.json",
    "backend/whisper_cpp/scripts/verify_engine_checkout.py",
    "rdt_connect/scripts/native_backend_bundle_environment.py",
    "rdt_connect/scripts/prepare-windows-bundle.ps1",
    "rdt_connect/scripts/windows_native_worker_component_artifact.py",
)

WORKFLOW_FILES = {
    "x64": ".github/workflows/windows-x64-installer.yml",
    "ARM64": ".github/workflows/windows-arm64-installer.yml",
}


def canonical_json(value: Any) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run(argv: list[str], label: str) -> str:
    if not argv:
        raise SystemExit(f"missing command for {label}")
    result = subprocess.run(
        argv,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
        timeout=60,
    )
    output = result.stdout.strip()
    if result.returncode != 0 or not output:
        raise SystemExit(
            f"could not establish {label} (exit={result.returncode}): {output[-1200:]}"
        )
    return output


def parse_cuda_architecture_policy(value: str) -> list[str]:
    if not isinstance(value, str) or not value:
        raise ValueError("CUDA architecture policy must be a non-empty string")
    policy_path = pathlib.Path(__file__).resolve().parent / "cuda_architecture_policy.py"
    spec = importlib.util.spec_from_file_location(
        "_rdt_windows_cuda_architecture_policy",
        policy_path,
    )
    if spec is None or spec.loader is None:
        raise ValueError(f"could not load CUDA architecture policy from {policy_path}")
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
        parser = getattr(module, "parse_cuda_architectures")
        return parser(value)
    except (OSError, AttributeError, ImportError, ValueError) as exc:
        raise ValueError(f"CUDA architecture policy validation failed: {exc}") from exc


def worker_name(component: str) -> str:
    try:
        return WORKERS[component]
    except KeyError as exc:
        raise SystemExit(f"unsupported Windows worker component: {component}") from exc


def validate_target(architecture: str, component: str) -> None:
    if architecture not in ("x64", "ARM64"):
        raise SystemExit(f"unsupported Windows worker architecture: {architecture}")
    worker_name(component)
    if component == "cuda" and architecture != "x64":
        raise SystemExit(
            "Windows ARM64 CUDA uses the existing verified x64-host cross-build artifact."
        )
    if component == "dotprod" and architecture != "ARM64":
        raise SystemExit("Windows dot-product worker is supported only on ARM64.")


def source_paths_for_component(
    repo_root: pathlib.Path, component: str, architecture: str,
) -> list[pathlib.Path]:
    root = repo_root.resolve(strict=True)
    validate_target(architecture, component)
    paths: set[pathlib.Path] = set()

    # Workflow identity is checked separately by current_workflow_path().
    # Do not fingerprint installer orchestration or action-lock metadata:
    # only worker source and captured toolchain inputs determine worker bytes.
    required_files = COMMON_FILES
    for relative in required_files:
        path = root / relative
        if not path.is_file() or path.is_symlink():
            raise SystemExit(f"required worker build input is missing or unsafe: {relative}")
        paths.add(path)

    worker_root = root / "backend/whisper_cpp/worker"
    if worker_root.is_symlink() or not worker_root.is_dir():
        raise SystemExit("native worker source directory is missing or unsafe")
    selector_patch = "backend/whisper_cpp/worker/patches/ggml-vulkan-physical-selector-v1.patch"
    for path in worker_root.rglob("*"):
        if path.is_symlink():
            raise SystemExit(f"worker source tree contains a symlink: {path}")
        if path.is_file():
            relative = path.relative_to(root).as_posix()
            if component != "vulkan" and relative == selector_patch:
                continue
            paths.add(path)

    if component == "cuda":
        policy = root / "rdt_connect/scripts/cuda_architecture_policy.py"
        if not policy.is_file() or policy.is_symlink():
            raise SystemExit("CUDA architecture policy source is missing or unsafe")
        paths.add(policy)

    return sorted(paths, key=lambda item: item.relative_to(root).as_posix())


def source_inventory(
    repo_root: pathlib.Path, component: str, architecture: str,
) -> list[dict[str, Any]]:
    root = repo_root.resolve(strict=True)
    records = []
    for path in source_paths_for_component(root, component, architecture):
        records.append({
            "path": path.relative_to(root).as_posix(),
            "size_bytes": path.stat().st_size,
            "sha256": sha256_file(path),
        })
    return records


def capture_runner(architecture: str) -> dict[str, str]:
    values = {
        "runner_os": os.environ.get("RUNNER_OS", ""),
        "runner_arch": os.environ.get("RUNNER_ARCH", ""),
        "image_os": os.environ.get("ImageOS", ""),
        "image_version": os.environ.get("ImageVersion", ""),
        "system": platform.system(),
        "machine": platform.machine(),
    }
    if values["runner_os"].casefold() != "windows":
        raise SystemExit("worker component cache is restricted to Windows runners")
    expected_runner_arch = "X64" if architecture == "x64" else "ARM64"
    if values["runner_arch"].upper() != expected_runner_arch:
        raise SystemExit(
            f"runner architecture mismatch: expected {expected_runner_arch}; "
            f"got {values['runner_arch']!r}"
        )
    if values["system"].casefold() != "windows":
        raise SystemExit("worker component runner is not Windows")
    if not values["image_os"] or not values["image_version"]:
        raise SystemExit("GitHub hosted runner ImageOS and ImageVersion are required")
    return values


def capture_msvc(architecture: str) -> dict[str, str]:
    scripts = pathlib.Path(__file__).resolve().parent
    sys.path.insert(0, str(scripts))
    try:
        from native_backend_bundle_environment import _msvc_identity
    except ImportError as exc:
        raise SystemExit(f"could not load pinned MSVC identity helper: {exc}") from exc

    version, installation, compiler = _msvc_identity(architecture)
    if not version or not installation or not compiler:
        raise SystemExit("MSVC compiler identity is incomplete")
    return {
        "installation_version": version,
        "installation_path": installation,
        "compiler_identity": compiler,
    }


def capture_python(python: pathlib.Path, architecture: str) -> dict[str, str]:
    executable = python.resolve(strict=True)
    if not executable.is_file():
        raise SystemExit(f"Python executable is not a regular file: {executable}")
    value = json.loads(run([
        str(executable), "-c",
        "import json,platform,sys; print(json.dumps({'version':platform.python_version(),'machine':platform.machine()}))",
    ], "native Python identity"))
    expected = "x86_64" if architecture == "x64" else "arm64"
    machine = str(value.get("machine", "")).casefold()
    accepted = ("amd64", "x86_64", "x64") if expected == "x86_64" else ("arm64", "aarch64")
    if machine not in accepted:
        raise SystemExit(
            f"native Python architecture mismatch: expected {architecture}; got {machine}"
        )
    if value.get("version") != "3.13.16":
        raise SystemExit(
            f"native worker build requires Python 3.13.16; got {value.get('version')}"
        )
    return {
        "version": str(value["version"]),
        "machine": machine,
        "executable_name": executable.name,
    }


def capture_toolchain(architecture: str, component: str) -> dict[str, Any]:
    cmake = shutil.which("cmake")
    if not cmake:
        raise SystemExit("CMake is unavailable on the Windows worker runner")
    toolchain: dict[str, Any] = {
        "cmake_path": str(pathlib.Path(cmake).resolve()),
        "cmake_version": run([cmake, "--version"], "CMake version").splitlines()[0],
        "msvc": capture_msvc(architecture),
    }

    if component == "vulkan":
        version = os.environ.get("RDT_VULKAN_SDK_VERSION", "")
        digest = os.environ.get("RDT_VULKAN_SDK_SHA256", "").lower()
        if not version or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise SystemExit("Vulkan component requires the pinned SDK version and SHA-256 metadata")
        toolchain["vulkan"] = {
            "sdk_version": version,
            "sdk_installer_sha256": digest,
        }

    if component == "cuda":
        installer_md5 = os.environ.get("RDT_CUDA_INSTALLER_MD5", "").lower()
        architectures = os.environ.get("RDT_CUDA_ARCHITECTURES", "")
        if not re.fullmatch(r"[0-9a-f]{32}", installer_md5):
            raise SystemExit("CUDA component requires the approved CUDA 13.5 installer MD5")
        if not architectures or re.search(r"\s", architectures):
            raise SystemExit("CUDA component requires explicit RDT_CUDA_ARCHITECTURES")
        try:
            tokens = parse_cuda_architecture_policy(architectures)
        except ValueError as exc:
            raise SystemExit(f"could not validate CUDA SASS/PTX configuration: {exc}") from exc
        toolchain["cuda"] = {
            "toolkit_version": "13.5",
            "installer_md5": installer_md5,
            "installer_components": [
                "nvcc_13.5",
                "nvvm_13.5",
                "nvptxcompiler_13.5",
                "visual_studio_integration_13.5",
                "cudart_13.5",
                "cccl_13.5",
                "crt_13.5",
                "cublas_13.5",
                "cublas_dev_13.5",
            ],
            "architectures": list(tokens),
        }
    return toolchain


def expected_build_document(architecture: str, component: str) -> dict[str, str]:
    validate_target(architecture, component)
    return {
        "configuration": "Release",
        "generator": "CMake native Visual Studio generator",
        "target_architecture": architecture,
        "component": component,
        "cuda": "ON" if component == "cuda" else "OFF",
        "vulkan": "ON" if component == "vulkan" else "OFF",
        "arm_dotprod": "ON" if component == "dotprod" else "OFF",
        "worker_filename": worker_name(component),
    }


def build_input_document(
    *,
    architecture: str,
    component: str,
    runner: dict[str, str],
    python_identity: dict[str, str],
    toolchain: dict[str, Any],
    whisper_cpp_commit: str,
    source_records: list[dict[str, Any]],
) -> dict[str, Any]:
    validate_target(architecture, component)
    if not re.fullmatch(r"[0-9a-f]{40}", whisper_cpp_commit):
        raise SystemExit("pinned whisper.cpp commit must be 40 lowercase hexadecimal characters")
    if not source_records:
        raise SystemExit("worker source inventory must not be empty")

    if component != "cuda" and "cuda" in toolchain:
        raise SystemExit("non-CUDA component identity must not include CUDA toolchain inputs")
    if component != "vulkan" and "vulkan" in toolchain:
        raise SystemExit("non-Vulkan component identity must not include Vulkan SDK inputs")

    build = expected_build_document(architecture, component)
    inputs = {
        "platform": "windows",
        "architecture": architecture,
        "component": component,
        "runner": dict(runner),
        "python": dict(python_identity),
        "toolchain": dict(toolchain),
        "build": build,
        "whisper_cpp_commit": whisper_cpp_commit,
        "source_inventory": list(source_records),
    }
    fingerprint = sha256_bytes(canonical_json(inputs))
    return {
        "schema": SCHEMA + "-inputs",
        "schema_version": SCHEMA_VERSION,
        "input_fingerprint_sha256": fingerprint,
        "inputs": inputs,
    }


def validate_inputs(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise SystemExit("worker component inputs manifest must be an object")
    if value.get("schema") != SCHEMA + "-inputs" or value.get("schema_version") != SCHEMA_VERSION:
        raise SystemExit("unsupported worker component inputs schema")
    inputs = value.get("inputs")
    fingerprint = value.get("input_fingerprint_sha256")
    if not isinstance(inputs, dict) or not isinstance(fingerprint, str):
        raise SystemExit("worker component inputs manifest is incomplete")
    if sha256_bytes(canonical_json(inputs)) != fingerprint:
        raise SystemExit("worker component input fingerprint does not match its contents")

    expected_input_keys = {
        "platform", "architecture", "component", "runner", "python",
        "toolchain", "build", "whisper_cpp_commit", "source_inventory",
    }
    if set(inputs) != expected_input_keys:
        raise SystemExit("worker component input fields are incomplete or unexpected")

    architecture = inputs.get("architecture")
    component = inputs.get("component")
    if not isinstance(architecture, str) or not isinstance(component, str):
        raise SystemExit("worker component architecture and component must be strings")
    validate_target(architecture, component)
    if inputs.get("platform") != "windows":
        raise SystemExit("worker component platform is not Windows")

    if inputs.get("build") != expected_build_document(architecture, component):
        raise SystemExit("worker component build flags or target configuration are inconsistent")

    commit = inputs.get("whisper_cpp_commit")
    if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise SystemExit("worker component whisper.cpp source pin is malformed")

    runner = inputs.get("runner")
    python_identity = inputs.get("python")
    toolchain = inputs.get("toolchain")
    if not isinstance(runner, dict) or not isinstance(python_identity, dict) or not isinstance(toolchain, dict):
        raise SystemExit("worker component runner, Python or toolchain identity is malformed")
    required_runner = {"runner_os", "runner_arch", "image_os", "image_version", "system", "machine"}
    if set(runner) != required_runner:
        raise SystemExit("worker component runner identity is incomplete or unexpected")
    if runner["runner_os"].casefold() != "windows" or runner["system"].casefold() != "windows":
        raise SystemExit("worker component runner is not Windows")
    expected_runner_arch = "X64" if architecture == "x64" else "ARM64"
    if runner["runner_arch"].upper() != expected_runner_arch:
        raise SystemExit("worker component runner architecture does not match its target")
    if not runner["image_os"] or not runner["image_version"]:
        raise SystemExit("worker component runner image identity is incomplete")

    if python_identity.get("version") != "3.13.16":
        raise SystemExit("worker component Python version is not the pinned 3.13.16")
    python_machine = str(python_identity.get("machine", "")).casefold()
    accepted_python_machines = ("amd64", "x86_64", "x64") if architecture == "x64" else ("arm64", "aarch64")
    if python_machine not in accepted_python_machines or not python_identity.get("executable_name"):
        raise SystemExit("worker component Python architecture or executable identity is invalid")

    if not isinstance(toolchain.get("cmake_path"), str) or not toolchain["cmake_path"]:
        raise SystemExit("worker component CMake path is missing")
    if not isinstance(toolchain.get("cmake_version"), str) or not toolchain["cmake_version"]:
        raise SystemExit("worker component CMake version is missing")
    if not isinstance(toolchain.get("msvc"), dict) or not toolchain["msvc"]:
        raise SystemExit("worker component MSVC identity is missing")
    if component != "cuda" and "cuda" in toolchain:
        raise SystemExit("non-CUDA component identity contains CUDA toolchain inputs")
    if component != "vulkan" and "vulkan" in toolchain:
        raise SystemExit("non-Vulkan component identity contains Vulkan SDK inputs")
    if component == "cuda":
        cuda = toolchain.get("cuda")
        if not isinstance(cuda, dict) or cuda.get("toolkit_version") != "13.5":
            raise SystemExit("CUDA component toolkit identity is incomplete")
        if not re.fullmatch(r"[0-9a-f]{32}", str(cuda.get("installer_md5", ""))):
            raise SystemExit("CUDA component installer identity is malformed")
        architectures = cuda.get("architectures")
        if (
            not isinstance(architectures, list)
            or not architectures
            or any(not isinstance(token, str) for token in architectures)
        ):
            raise SystemExit("CUDA component architecture policy is missing or malformed")
        try:
            parsed_architectures = parse_cuda_architecture_policy(";".join(architectures))
        except ValueError as exc:
            raise SystemExit(f"CUDA component architecture policy is invalid: {exc}") from exc
        if parsed_architectures != architectures:
            raise SystemExit("CUDA component architecture policy is not canonical")
    if component == "vulkan":
        vulkan = toolchain.get("vulkan")
        if not isinstance(vulkan, dict) or not vulkan.get("sdk_version"):
            raise SystemExit("Vulkan component SDK identity is missing")
        if not re.fullmatch(r"[0-9a-f]{64}", str(vulkan.get("sdk_installer_sha256", ""))):
            raise SystemExit("Vulkan component SDK SHA-256 is malformed")

    inventory = inputs.get("source_inventory")
    if not isinstance(inventory, list) or not inventory:
        raise SystemExit("worker component source inventory is missing")
    inventory_paths: set[str] = set()
    for record in inventory:
        if not isinstance(record, dict) or set(record) != {"path", "size_bytes", "sha256"}:
            raise SystemExit("worker source inventory record is malformed")
        relative = record.get("path")
        size = record.get("size_bytes")
        digest = record.get("sha256")
        if not isinstance(relative, str) or not relative or "\\" in relative:
            raise SystemExit("worker source inventory path is missing or malformed")
        parsed = pathlib.PurePosixPath(relative)
        if parsed.is_absolute() or ".." in parsed.parts or parsed.as_posix() != relative:
            raise SystemExit(f"worker source inventory path is unsafe: {relative}")
        if relative in inventory_paths:
            raise SystemExit(f"worker source inventory contains a duplicate path: {relative}")
        inventory_paths.add(relative)
        if isinstance(size, bool) or not isinstance(size, int) or size < 0:
            raise SystemExit(f"worker source inventory size is invalid: {relative}")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise SystemExit(f"worker source inventory SHA-256 is invalid: {relative}")

    required = set(COMMON_FILES)
    if component == "cuda":
        required.add("rdt_connect/scripts/cuda_architecture_policy.py")
    if not required.issubset(inventory_paths):
        missing = sorted(required - inventory_paths)
        raise SystemExit("worker source inventory omits required build inputs: " + ", ".join(missing))
    if not any(path.startswith("backend/whisper_cpp/worker/") for path in inventory_paths):
        raise SystemExit("worker source inventory omits the native worker source tree")
    return value


def read_pe_machine(path: pathlib.Path) -> int:
    if path.is_symlink() or not path.is_file():
        raise SystemExit(f"worker must be a regular non-symlink file: {path}")
    with path.open("rb") as stream:
        header = stream.read(64)
        if len(header) < 64 or header[:2] != b"MZ":
            raise SystemExit("worker does not have a valid DOS/PE header")
        offset = struct.unpack_from("<I", header, 0x3C)[0]
        if offset < 64 or offset > 1024 * 1024:
            raise SystemExit("worker PE header offset is outside the permitted range")
        stream.seek(offset)
        pe = stream.read(6)
    if len(pe) != 6 or pe[:4] != b"PE\0\0":
        raise SystemExit("worker PE signature is invalid")
    return struct.unpack_from("<H", pe, 4)[0]


def expected_pe_machine(architecture: str) -> int:
    return 0x8664 if architecture == "x64" else 0xAA64


def artifact_record(path: pathlib.Path, architecture: str, component: str) -> dict[str, Any]:
    name = worker_name(component)
    if path.name != name:
        raise SystemExit(f"worker filename mismatch: expected {name}; got {path.name}")
    machine = read_pe_machine(path)
    expected = expected_pe_machine(architecture)
    if machine != expected:
        raise SystemExit(
            f"worker PE machine 0x{machine:04X} does not match {architecture} "
            f"(expected 0x{expected:04X})"
        )
    size = path.stat().st_size
    if size <= 0:
        raise SystemExit("worker executable is empty")
    return {
        "filename": name,
        "size_bytes": size,
        "sha256": sha256_file(path),
        "pe_machine": f"0x{machine:04X}",
    }


def current_workflow_path(architecture: str) -> str:
    validate_target(architecture, "cpu")
    expected_path = WORKFLOW_FILES[architecture]
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    ref = os.environ.get("GITHUB_REF", "")
    commit_sha = os.environ.get("GITHUB_SHA", "")
    workflow_path = os.environ.get("RDT_WORKFLOW_FILE_PATH", "")
    workflow_repository = os.environ.get("RDT_WORKFLOW_REPOSITORY", "")
    workflow_ref = os.environ.get("RDT_WORKFLOW_REF", "")
    workflow_sha = os.environ.get("RDT_WORKFLOW_SHA", "")
    expected_ref = f"{repository}/{expected_path}@{ref}"

    if (
        not repository
        or not ref.startswith("refs/")
        or not re.fullmatch(r"[0-9a-f]{40}", commit_sha)
        or not workflow_path
        or not workflow_repository
        or not workflow_ref
        or not workflow_sha
    ):
        raise SystemExit(
            "GitHub repository, ref, commit and called-job workflow provenance are required"
        )

    if (
        workflow_path != expected_path
        or workflow_repository.casefold() != repository.casefold()
        or workflow_ref.casefold() != expected_ref.casefold()
        or workflow_sha.casefold() != commit_sha.casefold()
    ):
        raise SystemExit(
            f"GitHub called-job workflow provenance does not match target "
            f"{architecture}: {expected_path}"
        )

    return expected_path





def capture_origin(architecture: str) -> dict[str, str]:
    values = {
        "repository": os.environ.get("GITHUB_REPOSITORY", ""),
        "ref": os.environ.get("GITHUB_REF", ""),
        "commit_sha": os.environ.get("GITHUB_SHA", ""),
        "run_id": os.environ.get("GITHUB_RUN_ID", ""),
        "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT", ""),
        "workflow_path": current_workflow_path(architecture),
    }
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", values["repository"]):
        raise SystemExit("GITHUB_REPOSITORY is invalid")
    if not values["ref"].startswith("refs/") or any(character.isspace() for character in values["ref"]):
        raise SystemExit("worker provenance ref is invalid")
    if not re.fullmatch(r"[0-9a-f]{40}", values["commit_sha"]):
        raise SystemExit("worker provenance commit SHA is invalid")
    for field in ("run_id", "run_attempt"):
        value = values[field]
        if not value.isdigit() or int(value) <= 0:
            raise SystemExit(f"worker provenance {field} must be a positive integer")
    return values


def read_json(path: pathlib.Path) -> Any:
    if path.is_symlink() or not path.is_file():
        raise SystemExit(f"JSON input must be a regular non-symlink file: {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise SystemExit(f"could not read JSON file {path}: {exc}") from exc


def write_json(path: pathlib.Path, value: Any) -> None:
    if path.exists() or path.is_symlink():
        raise SystemExit(f"refusing to overwrite existing JSON file: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def prepare_inputs(args: argparse.Namespace) -> int:
    root = args.repo_root.resolve(strict=True)
    architecture = args.architecture
    component = args.component
    validate_target(architecture, component)
    python = args.python.resolve(strict=True)
    python_identity = capture_python(python, architecture)
    runner = capture_runner(architecture)
    toolchain = capture_toolchain(architecture, component)

    pins = read_json(root / "backend/whisper_cpp/engine-pins.json")
    commit = pins.get("source_commit") if isinstance(pins, dict) else None
    if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise SystemExit("engine-pins.json has no valid pinned whisper.cpp source_commit")

    current_workflow_path(architecture)
    records = source_inventory(root, component, architecture)
    doc = build_input_document(
        architecture=architecture,
        component=component,
        runner=runner,
        python_identity=python_identity,
        toolchain=toolchain,
        whisper_cpp_commit=commit,
        source_records=records,
    )
    write_json(args.output, doc)
    print(f"WINDOWS_WORKER_COMPONENT={component}")
    print(f"WINDOWS_WORKER_ARCHITECTURE={architecture}")
    print(f"WINDOWS_WORKER_INPUT_FINGERPRINT={doc['input_fingerprint_sha256']}")
    print(f"WINDOWS_WORKER_SOURCE_FILES={len(records)}")
    return 0


def cache_keys(args: argparse.Namespace) -> int:
    doc = validate_inputs(read_json(args.inputs))
    inputs = doc["inputs"]
    prefix = (
        f"rdt-windows-worker-v{SCHEMA_VERSION}-"
        f"{inputs['architecture'].lower()}-{inputs['component']}-"
        f"{doc['input_fingerprint_sha256']}"
    )
    values = {
        "worker_key": prefix,
        "worker_restore_prefix": prefix + "-",
        "enabled": "true",
    }
    output = args.github_output or os.environ.get("GITHUB_OUTPUT")
    if output:
        with pathlib.Path(output).open("a", encoding="utf-8", newline="\n") as stream:
            for key, value in values.items():
                stream.write(f"{key}={value}\n")
    for key, value in values.items():
        print(f"{key}={value}")
    return 0


def verify_current_sources(root: pathlib.Path, inputs: dict[str, Any]) -> None:
    records = source_inventory(root, inputs["component"], inputs["architecture"])
    if records != inputs["source_inventory"]:
        raise SystemExit("current worker build source inventory differs from the manifest")


def create_artifact(args: argparse.Namespace) -> int:
    root = args.repo_root.resolve(strict=True)
    doc = validate_inputs(read_json(args.inputs))
    inputs = doc["inputs"]
    verify_current_sources(root, inputs)
    worker = args.worker.resolve(strict=True)
    artifact = artifact_record(worker, inputs["architecture"], inputs["component"])

    cache_dir = args.cache_dir
    if cache_dir.exists() or cache_dir.is_symlink():
        if cache_dir.is_symlink() or not cache_dir.is_dir():
            raise SystemExit("worker cache output path must be a regular directory")
        if any(cache_dir.iterdir()):
            raise SystemExit("refusing to overwrite a non-empty worker cache directory")
    else:
        cache_dir.mkdir(parents=True, exist_ok=False)

    worker_target = cache_dir / artifact["filename"]
    if worker_target.exists() or worker_target.is_symlink():
        raise SystemExit("refusing to overwrite an existing cached worker")
    shutil.copy2(worker, worker_target)
    write_json(cache_dir / "inputs.json", doc)

    manifest = {
        "schema": SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "component": inputs["component"],
        "architecture": inputs["architecture"],
        "input_fingerprint_sha256": doc["input_fingerprint_sha256"],
        "inputs": inputs,
        "artifact": artifact,
        "origin": capture_origin(inputs["architecture"]),
    }
    write_json(cache_dir / "manifest.json", manifest)
    print(f"WINDOWS_WORKER_COMPONENT={inputs['component']}")
    print(f"WINDOWS_WORKER_SHA256={artifact['sha256']}")
    print(f"WINDOWS_WORKER_PE_MACHINE={artifact['pe_machine']}")
    print(f"WINDOWS_WORKER_CACHE_DIRECTORY={cache_dir}")
    return 0


def verify_artifact(args: argparse.Namespace) -> int:
    root = args.repo_root.resolve(strict=True)
    cache_dir = args.cache_dir
    if cache_dir.is_symlink() or not cache_dir.is_dir():
        raise SystemExit("worker cache candidate directory is missing or unsafe")

    doc = validate_inputs(read_json(args.inputs) if args.inputs else read_json(cache_dir / "inputs.json"))
    inputs = doc["inputs"]
    if args.expected_architecture and inputs["architecture"] != args.expected_architecture:
        raise SystemExit("worker artifact architecture does not match the requested target")
    if args.expected_component and inputs["component"] != args.expected_component:
        raise SystemExit("worker artifact component does not match the requested component")

    if args.inputs and doc != validate_inputs(read_json(cache_dir / "inputs.json")):
        raise SystemExit("cached worker input manifest differs from the current exact input fingerprint")

    verify_current_sources(root, inputs)
    manifest = read_json(cache_dir / "manifest.json")
    if not isinstance(manifest, dict) or manifest.get("schema") != SCHEMA:
        raise SystemExit("cached worker manifest has an unsupported schema")
    if manifest.get("schema_version") != SCHEMA_VERSION:
        raise SystemExit("cached worker manifest schema version is unsupported")
    if manifest.get("component") != inputs["component"] or manifest.get("architecture") != inputs["architecture"]:
        raise SystemExit("cached worker manifest target identity mismatch")
    if manifest.get("inputs") != inputs:
        raise SystemExit("cached worker manifest inputs differ from the verified input document")
    if manifest.get("input_fingerprint_sha256") != doc["input_fingerprint_sha256"]:
        raise SystemExit("cached worker input fingerprint mismatch")

    origin = manifest.get("origin")
    required_origin_fields = {
        "repository", "ref", "commit_sha", "run_id", "run_attempt", "workflow_path",
    }
    if not isinstance(origin, dict) or set(origin) != required_origin_fields:
        raise SystemExit("cached worker provenance is missing or has unexpected fields")
    expected_repository = args.expected_repository or os.environ.get("GITHUB_REPOSITORY", "")
    expected_ref = args.expected_ref or os.environ.get("GITHUB_REF", "")
    if origin.get("repository") != expected_repository or not expected_repository:
        raise SystemExit("cached worker repository provenance mismatch")
    if origin.get("ref") != expected_ref or not expected_ref:
        raise SystemExit("cached worker ref provenance mismatch")
    if not isinstance(origin.get("commit_sha"), str) or not re.fullmatch(r"[0-9a-f]{40}", origin["commit_sha"]):
        raise SystemExit("cached worker producing commit SHA is invalid")
    for field in ("run_id", "run_attempt"):
        value = origin.get(field)
        if not isinstance(value, str) or not value.isdigit() or int(value) <= 0:
            raise SystemExit(f"cached worker producing {field} is invalid")
    expected_workflow = WORKFLOW_FILES[inputs["architecture"]]
    if origin.get("workflow_path") != expected_workflow:
        raise SystemExit("cached worker producer workflow does not match target architecture")
    if current_workflow_path(inputs["architecture"]) != expected_workflow:
        raise SystemExit("current workflow does not match target architecture")

    artifact = manifest.get("artifact")
    if not isinstance(artifact, dict):
        raise SystemExit("cached worker artifact metadata is missing")
    filename = worker_name(inputs["component"])
    if artifact.get("filename") != filename:
        raise SystemExit("cached worker filename differs from the component contract")
    worker = cache_dir / filename
    actual = artifact_record(worker, inputs["architecture"], inputs["component"])
    if actual != artifact:
        raise SystemExit("cached worker PE architecture, size or SHA-256 verification failed")

    destination = args.destination
    if destination.exists() or destination.is_symlink():
        raise SystemExit("refusing to overwrite an existing worker verification destination")
    destination.mkdir(parents=True, exist_ok=False)
    shutil.copy2(worker, destination / filename)
    shutil.copy2(cache_dir / "manifest.json", destination / "manifest.json")
    shutil.copy2(cache_dir / "inputs.json", destination / "inputs.json")

    print(f"REUSE_ACCEPTED: {inputs['architecture']} {inputs['component']} worker")
    print(f"WINDOWS_WORKER_SHA256={actual['sha256']}")
    print(f"WINDOWS_WORKER_PE_MACHINE={actual['pe_machine']}")
    print(f"WINDOWS_WORKER_OUTPUT={destination / filename}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    prepare = commands.add_parser("prepare")
    prepare.add_argument("--repo-root", type=pathlib.Path, required=True)
    prepare.add_argument("--architecture", choices=("x64", "ARM64"), required=True)
    prepare.add_argument("--component", choices=tuple(WORKERS), required=True)
    prepare.add_argument("--python", type=pathlib.Path, required=True)
    prepare.add_argument("--output", type=pathlib.Path, required=True)
    prepare.set_defaults(func=prepare_inputs)

    keys = commands.add_parser("keys")
    keys.add_argument("--inputs", type=pathlib.Path, required=True)
    keys.add_argument("--github-output", type=pathlib.Path)
    keys.set_defaults(func=cache_keys)

    create = commands.add_parser("create")
    create.add_argument("--repo-root", type=pathlib.Path, required=True)
    create.add_argument("--inputs", type=pathlib.Path, required=True)
    create.add_argument("--worker", type=pathlib.Path, required=True)
    create.add_argument("--cache-dir", type=pathlib.Path, required=True)
    create.set_defaults(func=create_artifact)

    verify = commands.add_parser("verify")
    verify.add_argument("--repo-root", type=pathlib.Path, required=True)
    verify.add_argument("--inputs", type=pathlib.Path)
    verify.add_argument("--cache-dir", type=pathlib.Path, required=True)
    verify.add_argument("--destination", type=pathlib.Path, required=True)
    verify.add_argument("--expected-architecture", choices=("x64", "ARM64"))
    verify.add_argument("--expected-component", choices=tuple(WORKERS))
    verify.add_argument("--expected-repository")
    verify.add_argument("--expected-ref")
    verify.set_defaults(func=verify_artifact)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        return args.func(args)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"Windows worker component artifact error: {exc}") from exc


if __name__ == "__main__":
    raise SystemExit(main())
