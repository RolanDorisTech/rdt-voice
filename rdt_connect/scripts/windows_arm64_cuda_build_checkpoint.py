#!/usr/bin/env python3
"""Exact-input, failure-safe Ninja checkpoint for the Windows ARM64 CUDA cross-worker."""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import ntpath
import os
import platform
import re
import shutil
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

SCHEMA = "rdt-windows-arm64-cuda-ninja-checkpoint-v1"
INPUT_SCHEMA = "rdt-windows-arm64-cuda-worker"
INPUT_SCHEMA_VERSION = 3
BUILD_DIRECTORY_NAME = "rdt-arm64-cuda-worker-build"
MANIFEST_NAME = "rdt-arm64-cuda-ninja-checkpoint.json"
IDENTITY_NAME = "rdt-arm64-cuda-checkpoint-identity.json"

PATH_KEYS = {
    "CMAKE_HOME_DIRECTORY",
    "CMAKE_MAKE_PROGRAM",
    "CMAKE_TOOLCHAIN_FILE",
    "WHISPER_CPP_SOURCE",
    "CMAKE_C_COMPILER",
    "CMAKE_CXX_COMPILER",
    "CMAKE_CUDA_COMPILER",
    "CMAKE_CUDA_HOST_COMPILER",
    "CUDAToolkit_ROOT",
    "CUDAToolkit_LIBRARY_DIR",
    "CUDA_CUDART",
    "CUDA_cudart_LIBRARY",
    "CUDA_cudart_static_LIBRARY",
    "CUDA_cuda_driver_LIBRARY",
    "CUDA_cublas_LIBRARY",
    "CUDA_cublasLt_LIBRARY",
}


class CheckpointError(RuntimeError):
    pass


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def _sha_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _identity_digest(identity: dict[str, Any]) -> str:
    return _sha_bytes(_canonical_json(identity))


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _write_json_atomic(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp-" + uuid.uuid4().hex[:10])
    temporary.write_text(
        json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def _write_output(path: str | None, values: dict[str, str]) -> None:
    if path:
        with open(path, "a", encoding="utf-8", newline="\n") as stream:
            for key, value in values.items():
                stream.write(f"{key}={value}\n")


def _validate_inputs(document: Any) -> dict[str, Any]:
    if (
        not isinstance(document, dict)
        or document.get("schema") != INPUT_SCHEMA
        or document.get("schema_version") != INPUT_SCHEMA_VERSION
    ):
        raise CheckpointError("unsupported ARM64 CUDA worker input manifest")
    inputs = document.get("inputs")
    fingerprint = document.get("input_fingerprint_sha256")
    if not isinstance(inputs, dict) or not isinstance(fingerprint, str):
        raise CheckpointError("ARM64 CUDA input manifest is incomplete")
    if not re.fullmatch(r"[0-9a-f]{64}", fingerprint):
        raise CheckpointError("ARM64 CUDA input fingerprint is malformed")
    if _sha_bytes(_canonical_json(inputs)) != fingerprint:
        raise CheckpointError("ARM64 CUDA input fingerprint does not verify")
    if inputs.get("platform") != "windows" or inputs.get("architecture") != "ARM64":
        raise CheckpointError("checkpoint is restricted to the Windows ARM64 worker")
    if inputs.get("host_architecture") != "X64":
        raise CheckpointError("checkpoint requires the x64 Windows cross-build host")
    if inputs.get("cuda_version") != "13.5":
        raise CheckpointError("checkpoint requires the pinned CUDA 13.5 toolchain")
    if inputs.get("cmake_configuration", {}).get("generator") != "Ninja":
        raise CheckpointError("worker input manifest does not declare the Ninja generator")
    if inputs.get("cmake_configuration", {}).get("target") != "rdt_whisper_worker":
        raise CheckpointError("worker input manifest does not declare the expected worker target")
    return document


def _run(args: list[str]) -> str:
    result = subprocess.run(
        args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, check=False,
    )
    if result.returncode:
        raise CheckpointError(
            f"{args[0]} exited {result.returncode}: {result.stdout[-1500:]}"
        )
    return result.stdout.strip()


def _which_tool(name: str) -> Path:
    for candidate in (name + ".exe", name):
        found = shutil.which(candidate)
        if found:
            return Path(found).resolve()
    raise CheckpointError(f"required executable is not on PATH: {name}")


def _short_windows_path(path: Path) -> str:
    if os.name != "nt":
        raise CheckpointError("Windows short-path resolution is unavailable on this host")
    buffer = ctypes.create_unicode_buffer(32768)
    get_short = ctypes.windll.kernel32.GetShortPathNameW
    get_short.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32]
    get_short.restype = ctypes.c_uint32
    written = get_short(str(path), buffer, len(buffer))
    if written == 0 or written >= len(buffer):
        raise CheckpointError(f"cannot resolve the MSVC short path: {path}")
    return buffer.value


def _locate_msvc(inputs: dict[str, Any]) -> tuple[Path, Path, str]:
    if os.name != "nt":
        raise CheckpointError("MSVC identity can only be captured on Windows")
    program_files_x86 = os.environ.get("ProgramFiles(x86)") or os.environ.get("ProgramFiles")
    if not program_files_x86:
        raise CheckpointError("ProgramFiles(x86) is unavailable")
    vswhere = Path(program_files_x86) / "Microsoft Visual Studio/Installer/vswhere.exe"
    if not vswhere.is_file():
        raise CheckpointError("vswhere.exe is unavailable")
    args = [
        str(vswhere), "-latest", "-products", "*",
        "-requires",
        "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
        "Microsoft.VisualStudio.Component.VC.Tools.ARM64",
        "-property", "installationPath",
    ]
    install_text = _run(args)
    if not install_text:
        raise CheckpointError("Visual Studio installation path is unavailable")
    install = Path(install_text.splitlines()[0]).resolve()
    version_text = _run([
        str(vswhere), "-latest", "-products", "*",
        "-requires",
        "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
        "Microsoft.VisualStudio.Component.VC.Tools.ARM64",
        "-property", "installationVersion",
    ])
    expected_version = inputs["inputs"]["toolchain"]["visual_studio_version"]
    if not version_text or version_text.splitlines()[0].strip() != expected_version:
        raise CheckpointError("Visual Studio version differs from the prepared input manifest")
    toolsets = install / "VC/Tools/MSVC"
    candidates = []
    if toolsets.is_dir():
        for version_dir in toolsets.iterdir():
            compiler = version_dir / "bin/Hostx64/arm64/cl.exe"
            if compiler.is_file():
                numeric = tuple(int(part) for part in re.findall(r"\d+", version_dir.name))
                candidates.append((numeric, compiler.resolve()))
    if not candidates:
        raise CheckpointError("x64-hosted ARM64 MSVC compiler was not found")
    _, compiler = max(candidates, key=lambda item: item[0])
    return vswhere.resolve(), install, _short_windows_path(compiler)


def _source_hashes(root: Path) -> dict[str, str]:
    relative_paths = (
        ".github/scripts/build-windows-arm64-cuda-worker.ps1",
        ".github/scripts/prepare-windows-arm64-cuda-worker-inputs.ps1",
        "rdt_connect/scripts/windows_arm64_cuda_worker_artifact.py",
        "rdt_connect/scripts/cuda_architecture_policy.py",
        "rdt_connect/scripts/windows_arm64_cuda_build_checkpoint.py",
    )
    records: dict[str, str] = {}
    for relative in relative_paths:
        path = root / relative
        if path.is_symlink() or not path.is_file():
            raise CheckpointError(f"checkpoint source is missing or unsafe: {relative}")
        records[relative] = _sha_file(path)
    return records


def capture_identity(root: Path, input_document: dict[str, Any]) -> dict[str, Any]:
    input_document = _validate_inputs(input_document)
    inputs = input_document["inputs"]
    runner_temp_text = os.environ.get("RUNNER_TEMP")
    if not runner_temp_text:
        raise CheckpointError("RUNNER_TEMP is unavailable")
    runner_temp = Path(runner_temp_text).resolve()

    cmake = _which_tool("cmake")
    ninja = _which_tool("ninja")
    cmake_version = _run([str(cmake), "--version"])
    ninja_version = _run([str(ninja), "--version"])
    prepared_toolchain = inputs["toolchain"]
    if cmake_version != prepared_toolchain["cmake_version"]:
        raise CheckpointError("CMake version differs from the prepared worker identity")
    if ninja_version != prepared_toolchain["ninja_version"]:
        raise CheckpointError("Ninja version differs from the prepared worker identity")

    vswhere, vs_install, cl_short = _locate_msvc(input_document)
    program_files = os.environ.get("ProgramFiles") or os.environ.get("ProgramW6432")
    if not program_files:
        raise CheckpointError("ProgramFiles is unavailable")
    cuda_root = Path(program_files) / "NVIDIA GPU Computing Toolkit/CUDA/v13.5"
    cuda_lib = cuda_root / "lib/arm64"
    nvcc = cuda_root / "bin/nvcc.exe"

    architectures = inputs.get("cuda_architectures")
    if not isinstance(architectures, list) or not architectures:
        raise CheckpointError("explicit CUDA SASS/PTX architecture list is missing")
    architecture_string = ";".join(architectures)

    def win_text(path: Path | str) -> str:
        return str(path).replace("\\", "/")

    cl_text = cl_short.replace("\\", "/")
    cuda_root_text = win_text(cuda_root)
    cuda_lib_text = win_text(cuda_lib)
    nvcc_text = win_text(nvcc)
    runner_temp_text = win_text(runner_temp)
    source_text = win_text(runner_temp / "rdt-pinned-whisper-cpp-arm64")
    worker_source_text = win_text(root.resolve() / "backend/whisper_cpp/worker")
    toolchain_text = win_text(runner_temp / "rdt-windows-arm64-toolchain.cmake")

    expected_cache = {
        "CMAKE_HOME_DIRECTORY": worker_source_text,
        "CMAKE_GENERATOR": "Ninja",
        "CMAKE_MAKE_PROGRAM": win_text(ninja),
        "CMAKE_BUILD_TYPE": "Release",
        "CMAKE_SYSTEM_NAME": "Windows",
        "CMAKE_SYSTEM_PROCESSOR": "ARM64",
        "CMAKE_TOOLCHAIN_FILE": toolchain_text,
        "WHISPER_CPP_SOURCE": source_text,
        "RDT_WHISPER_CPP_COMMIT": inputs["whisper_cpp_commit"],
        "CMAKE_C_COMPILER": cl_text,
        "CMAKE_CXX_COMPILER": cl_text,
        "CMAKE_CUDA_COMPILER": nvcc_text,
        "CMAKE_CUDA_HOST_COMPILER": cl_text,
        "CMAKE_CUDA_ARCHITECTURES": architecture_string,
        "CMAKE_CUDA_FLAGS": "--use-local-env",
        "CUDAToolkit_ROOT": cuda_root_text,
        "CUDAToolkit_LIBRARY_DIR": cuda_lib_text,
        "CUDA_CUDART": win_text(cuda_lib / "cudart.lib"),
        "CUDA_cudart_LIBRARY": win_text(cuda_lib / "cudart.lib"),
        "CUDA_cudart_static_LIBRARY": win_text(cuda_lib / "cudart_static.lib"),
        "CUDA_cuda_driver_LIBRARY": win_text(cuda_lib / "cuda.lib"),
        "CUDA_cublas_LIBRARY": win_text(cuda_lib / "cublas.lib"),
        "CUDA_cublasLt_LIBRARY": win_text(cuda_lib / "cublasLt.lib"),
    }
    return {
        "schema": SCHEMA,
        "input_fingerprint_sha256": input_document["input_fingerprint_sha256"],
        "runner": {
            "manifest": inputs["runner"],
            "runner_os": os.environ.get("RUNNER_OS", ""),
            "runner_arch": os.environ.get("RUNNER_ARCH", ""),
            "image_os": os.environ.get("ImageOS", ""),
            "image_version": os.environ.get("ImageVersion", ""),
            "python_executable": str(Path(sys.executable).resolve()),
            "python_version": sys.version,
            "platform_release": platform.release(),
            "platform_machine": platform.machine(),
            "runner_temp": str(runner_temp),
        },
        "toolchain": {
            "manifest": inputs["toolchain"],
            "cmake_path": str(cmake),
            "cmake_version": cmake_version,
            "ninja_path": str(ninja),
            "ninja_version": ninja_version,
            "vswhere_path": str(vswhere),
            "visual_studio_installation": str(vs_install),
            "cl_compiler_short_path": cl_short,
            "nvcc_expected_path": str(nvcc),
            "cuda_root": str(cuda_root),
            "cuda_library_directory": str(cuda_lib),
        },
        "worker": {
            "architecture": "ARM64",
            "host_architecture": "X64",
            "cuda_version": inputs["cuda_version"],
            "cuda_architectures": architecture_string,
            "whisper_cpp_commit": inputs["whisper_cpp_commit"],
            "whisper_cpp_repository": inputs["whisper_cpp_repository"],
            "cmake_configuration": inputs["cmake_configuration"],
            "source_hashes": _source_hashes(root.resolve()),
        },
        "cmake_cache_expected": expected_cache,
    }


def _cache_values(cache_path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not cache_path.is_file() or cache_path.is_symlink():
        return values
    for line in cache_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line or line.startswith(("#", "//")) or ":" not in line or "=" not in line:
            continue
        key = line.split(":", 1)[0]
        values[key] = line.split("=", 1)[1]
    return values


def _normalize_path(value: str) -> str:
    value = value.strip().replace("/", "\\")
    return ntpath.normcase(ntpath.normpath(value)).rstrip("\\")


def _validate_cache(build_dir: Path, identity: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if build_dir.is_symlink() or not build_dir.is_dir():
        return ["build directory is missing or is a symlink"]

    cache_path = build_dir / "CMakeCache.txt"
    values = _cache_values(cache_path)
    if not values:
        errors.append("CMakeCache.txt is missing or unreadable")

    expected = identity.get("cmake_cache_expected")
    if not isinstance(expected, dict) or not expected:
        return errors + ["checkpoint identity has no expected CMake cache contract"]

    for name, expected_value in expected.items():
        actual = values.get(name)
        if actual is None:
            errors.append(f"{name} is missing from CMakeCache.txt")
            continue
        if name in PATH_KEYS:
            matches = _normalize_path(actual) == _normalize_path(str(expected_value))
        elif name == "CMAKE_CUDA_ARCHITECTURES":
            normalize_arch = lambda value: ";".join(
                token for token in re.split(r"[;,\s]+", value.strip()) if token
            )
            matches = normalize_arch(actual) == normalize_arch(str(expected_value))
        else:
            matches = actual.strip() == str(expected_value).strip()
        if not matches:
            errors.append(f"{name} differs from the exact checkpoint identity")

    for relative in ("build.ninja", "CMakeFiles/rules.ninja"):
        path = build_dir / relative
        if path.is_symlink() or not path.is_file():
            errors.append(f"{relative} is missing or unsafe")
    return errors


def _quarantine(path: Path) -> Path | None:
    if not path.exists() and not path.is_symlink():
        return None
    destination = path.with_name(path.name + ".rejected-" + uuid.uuid4().hex[:12])
    path.rename(destination)
    print(f"CHECKPOINT_QUARANTINED={destination}")
    return destination


def verify_checkpoint(
    identity: dict[str, Any], build_dir: Path, manifest_path: Path
) -> tuple[bool, str]:
    identity_digest = _identity_digest(identity)
    if not build_dir.exists() and not manifest_path.exists():
        return False, "no restored checkpoint was found"

    try:
        if not manifest_path.is_file() or manifest_path.is_symlink():
            raise CheckpointError("checkpoint manifest is missing or unsafe")
        manifest = _read_json(manifest_path)
        if not isinstance(manifest, dict) or manifest.get("schema") != SCHEMA:
            raise CheckpointError("checkpoint manifest schema is invalid")
        if manifest.get("identity_sha256") != identity_digest:
            raise CheckpointError("checkpoint identity mismatch: runner, toolchain, source or worker fingerprint changed")
        if manifest.get("identity") != identity:
            raise CheckpointError("checkpoint identity record differs from current inputs")
        cache = build_dir / "CMakeCache.txt"
        ninja_file = build_dir / "build.ninja"
        if manifest.get("cmake_cache_sha256") != _sha_file(cache):
            raise CheckpointError("CMakeCache.txt digest differs from the stamped checkpoint")
        if manifest.get("build_ninja_sha256") != _sha_file(ninja_file):
            raise CheckpointError("build.ninja digest differs from the stamped checkpoint")
        errors = _validate_cache(build_dir, identity)
        if errors:
            raise CheckpointError("; ".join(errors))
        return True, "exact runner, source, toolchain, CMake and Ninja checkpoint verified"
    except (OSError, ValueError, KeyError, CheckpointError) as exc:
        reason = str(exc)
        _quarantine(build_dir)
        _quarantine(manifest_path)
        return False, reason


def stamp_checkpoint(
    identity: dict[str, Any], build_dir: Path, manifest_path: Path
) -> tuple[bool, str]:
    errors = _validate_cache(build_dir, identity)
    if errors:
        reason = "; ".join(errors)
        _quarantine(build_dir)
        _quarantine(manifest_path)
        return False, reason

    cache_path = build_dir / "CMakeCache.txt"
    ninja_path = build_dir / "build.ninja"
    manifest = {
        "schema": SCHEMA,
        "identity_sha256": _identity_digest(identity),
        "identity": identity,
        "cmake_cache_sha256": _sha_file(cache_path),
        "cmake_cache_bytes": cache_path.stat().st_size,
        "build_ninja_sha256": _sha_file(ninja_path),
        "build_ninja_bytes": ninja_path.stat().st_size,
    }
    _write_json_atomic(manifest_path, manifest)
    return True, "validated CMake/Ninja build tree stamped for failure recovery"


def command_key(args: argparse.Namespace) -> int:
    try:
        root = Path(args.repo_root).resolve(strict=True)
        identity = capture_identity(root, _read_json(Path(args.inputs)))
        identity_path = Path(args.identity_output)
        _write_json_atomic(identity_path, identity)
        digest = _identity_digest(identity)
        prefix = f"rdt-windows-arm64-cuda-ninja-v1-{digest}"
        print(f"CHECKPOINT_CACHE_PREFIX={prefix}")
        print(f"CHECKPOINT_IDENTITY_SHA256={digest}")
        _write_output(args.output, {
            "enabled": "true",
            "cache_key_prefix": prefix,
        })
    except Exception as exc:
        print(f"CHECKPOINT_CACHE_DISABLED: {exc}")
        _write_output(args.output, {"enabled": "false"})
    return 0


def _load_identity(path: str) -> dict[str, Any]:
    identity = _read_json(Path(path))
    if not isinstance(identity, dict) or identity.get("schema") != SCHEMA:
        raise CheckpointError("current ARM64 CUDA checkpoint identity is malformed")
    if not isinstance(identity.get("cmake_cache_expected"), dict):
        raise CheckpointError("current checkpoint identity has no CMake cache contract")
    return identity


def command_verify(args: argparse.Namespace) -> int:
    identity = _load_identity(args.identity)
    build_dir = Path(args.build_dir)
    manifest_path = Path(args.manifest)
    accepted, reason = verify_checkpoint(identity, build_dir, manifest_path)
    if accepted:
        print(f"CHECKPOINT_RESTORED=true: {reason}")
    else:
        print(f"CHECKPOINT_REJECTED_OR_ABSENT: {reason}")
    _write_output(args.output, {"verified": "true" if accepted else "false"})
    return 0


def command_stamp(args: argparse.Namespace) -> int:
    identity = _load_identity(args.identity)
    saved, reason = stamp_checkpoint(
        identity, Path(args.build_dir), Path(args.manifest)
    )
    if saved:
        print(f"CHECKPOINT_SAVED=true: {reason}")
    else:
        print(f"CHECKPOINT_NOT_SAVED: {reason}")
    _write_output(args.output, {"saved": "true" if saved else "false"})
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    key = sub.add_parser("key")
    key.add_argument("--repo-root", required=True)
    key.add_argument("--inputs", required=True)
    key.add_argument("--identity-output", required=True)
    key.add_argument("--output")

    for name in ("verify", "stamp"):
        command = sub.add_parser(name)
        command.add_argument("--identity", required=True)
        command.add_argument("--build-dir", required=True)
        command.add_argument("--manifest", required=True)
        command.add_argument("--output")

    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        if args.command == "key":
            return command_key(args)
        if args.command == "verify":
            return command_verify(args)
        return command_stamp(args)
    except (CheckpointError, OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
