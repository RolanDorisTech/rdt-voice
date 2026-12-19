#!/usr/bin/env python3
"""Exact-input, failure-resumable CMake build-tree checkpoints for Windows workers.

These are intermediate compiler trees, never verified worker artifacts.
Only a complete worker manifest/hash/PE validation promotes a finished worker.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import platform
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

SCHEMA = "rdt-windows-cmake-checkpoint-v1"
VARIANTS = {
    "x64": ("cpu", "cuda", "vulkan"),
    "ARM64": ("cpu", "arm-dotprod", "vulkan"),
}

def _run(args: list[str], *, cwd: Path | None = None) -> str:
    result = subprocess.run(
        args, cwd=cwd, text=True, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, check=False,
    )
    if result.returncode:
        raise RuntimeError(f"{args[0]} exited {result.returncode}: {result.stdout[-2000:]}")
    return result.stdout.strip()

def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()

def _source_inventory(root: Path) -> list[dict[str, str]]:
    required = [
        root / "backend/whisper_cpp/engine-pins.json",
        root / "backend/whisper_cpp/scripts/verify_engine_checkout.py",
        root / "backend/whisper_cpp/worker/CMakeLists.txt",
        root / "rdt_connect/scripts/prepare-windows-bundle.ps1",
        root / "rdt_connect/scripts/windows_native_worker_component_artifact.py",
    ]
    if any(not item.is_file() for item in required):
        raise RuntimeError("A required native-worker build input is missing.")
    paths = set(required)
    worker_root = root / "backend/whisper_cpp/worker"
    paths.update(p for p in worker_root.rglob("*") if p.is_file() and not p.is_symlink())
    policy = root / "rdt_connect/scripts/cuda_architecture_policy.py"
    if policy.is_file():
        paths.add(policy)
    records = []
    for path in sorted(paths):
        records.append({
            "path": path.relative_to(root).as_posix(),
            "sha256": _sha(path),
        })
    return records

def _load_msvc_capture(root: Path, architecture: str) -> dict[str, Any]:
    path = root / "rdt_connect/scripts/windows_native_worker_component_artifact.py"
    spec = importlib.util.spec_from_file_location("rdt_windows_worker_identity", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("Cannot load the existing pinned Windows worker identity helper.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    capture = getattr(module, "capture_msvc", None)
    if not callable(capture):
        raise RuntimeError("Existing Windows worker helper has no capture_msvc identity function.")
    identity = capture(architecture)
    if not isinstance(identity, dict) or not identity:
        raise RuntimeError("MSVC identity capture returned no compiler identity.")
    return identity

def _identity(root: Path, architecture: str, source: Path, components: tuple[str, ...]) -> dict[str, Any]:
    if architecture not in VARIANTS or tuple(components) != VARIANTS[architecture]:
        raise RuntimeError("Unsupported architecture or noncanonical worker component set.")
    source = source.resolve()
    if not (source / ".git").exists() or not (source / "CMakeLists.txt").is_file():
        raise RuntimeError("Pinned whisper.cpp source checkout is unavailable.")
    cmake = shutil.which("cmake")
    if not cmake:
        raise RuntimeError("CMake unavailable; checkpoint caching is disabled.")
    msvc = _load_msvc_capture(root, architecture)
    source_commit = _run(["git", "-C", str(source), "rev-parse", "HEAD"])
    submodules = _run(["git", "-C", str(source), "submodule", "status", "--recursive"])
    cmake_version = _run([cmake, "--version"]).splitlines()[0]
    toolchain: dict[str, Any] = {
        "cmake_path": str(Path(cmake).resolve()),
        "cmake_version": cmake_version,
        "msvc": msvc,
        "runner_os": os.environ.get("RUNNER_OS", ""),
        "runner_arch": os.environ.get("RUNNER_ARCH", ""),
        "image_os": os.environ.get("ImageOS", ""),
        "image_version": os.environ.get("ImageVersion", ""),
        "python": sys.version,
        "python_machine": platform.machine(),
        "generator_env": os.environ.get("CMAKE_GENERATOR", ""),
        "runner_temp": str(Path(os.environ["RUNNER_TEMP"]).resolve()),
        "vulkan_sdk": os.environ.get("VULKAN_SDK", ""),
        "vulkan_version": os.environ.get("RDT_VULKAN_SDK_VERSION", ""),
        "vulkan_installer_sha256": os.environ.get("RDT_VULKAN_SDK_SHA256", ""),
        "cuda_path": os.environ.get("CUDA_PATH", ""),
        "cuda_installer_md5": os.environ.get("RDT_CUDA_INSTALLER_MD5", ""),
        "cuda_architectures": os.environ.get("RDT_CUDA_ARCHITECTURES", ""),
    }
    if "cuda" in components:
        nvcc = shutil.which("nvcc.exe") or shutil.which("nvcc")
        if not nvcc:
            candidate = Path(toolchain["cuda_path"]) / "bin" / "nvcc.exe"
            nvcc = str(candidate) if candidate.is_file() else None
        if not nvcc:
            raise RuntimeError("CUDA worker requested but nvcc is unavailable.")
        toolchain["nvcc_path"] = str(Path(nvcc).resolve())
        toolchain["nvcc_version"] = _run([nvcc, "--version"])
        if not toolchain["cuda_architectures"]:
            raise RuntimeError("CUDA worker checkpoint requires explicit RDT_CUDA_ARCHITECTURES.")
    if "vulkan" in components:
        sdk = Path(toolchain["vulkan_sdk"])
        if not toolchain["vulkan_sdk"] or not sdk.is_dir():
            raise RuntimeError("Vulkan worker requested but the pinned Vulkan SDK is unavailable.")
    return {
        "schema": SCHEMA,
        "architecture": architecture,
        "components": list(components),
        "worker_source_inventory": _source_inventory(root),
        "whisper_cpp_commit": source_commit,
        "whisper_cpp_submodules": submodules,
        "whisper_cpp_source_path": str(source),
        "toolchain": toolchain,
    }

def _digest(identity: dict[str, Any]) -> str:
    payload = json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(payload).hexdigest()

def _dirs(architecture: str, components: tuple[str, ...], runner_temp: Path) -> dict[str, Path]:
    return {
        component: runner_temp / f"rdt-{architecture}-worker-{component}"
        for component in components
    }

def _manifest_path(architecture: str, runner_temp: Path) -> Path:
    return runner_temp / f"rdt-windows-{architecture.lower()}-cmake-checkpoint.json"

def _cache(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not raw or raw.startswith(("#", "//")) or ":" not in raw or "=" not in raw:
            continue
        name = raw.split(":", 1)[0]
        values[name] = raw.split("=", 1)[1]
    return values

def _same_path(left: str, right: Path) -> bool:
    # Resolve both sides: macOS temp roots can contain /var -> /private/var
    # symlinks, while Windows paths can differ by case or normalized separators.
    left_path = Path(left).expanduser().resolve(strict=False)
    right_path = right.expanduser().resolve(strict=False)
    return (
        os.path.normcase(os.path.normpath(str(left_path)))
        == os.path.normcase(os.path.normpath(str(right_path)))
    )

def _compiler_available(
    value: str,
    cache_values: dict[str, str] | None = None,
    architecture: str | None = None,
) -> bool:
    """Resolve compiler commands against the selected Visual Studio toolchain."""
    candidate = value.strip().strip(chr(34))
    if not candidate:
        return False
    normalized = candidate.replace("\\", "/")
    compiler_name = normalized.rsplit('/', 1)[-1].casefold()
    is_bare_compiler = '/' not in normalized
    is_visual_studio = bool(
        cache_values
        and cache_values.get('CMAKE_GENERATOR', '').startswith('Visual Studio')
    )
    if is_bare_compiler and compiler_name in {'cl.exe', 'cl'} and is_visual_studio:
        instance_value = cache_values.get('CMAKE_GENERATOR_INSTANCE', '').strip().strip(chr(34))
        if not instance_value:
            return False
        instance = Path(instance_value.split(',', 1)[0].strip())
        toolset_version = cache_values.get('CMAKE_VS_PLATFORM_TOOLSET_VERSION', '').strip()
        if not toolset_version:
            version_file = instance / 'VC' / 'Auxiliary' / 'Build' / 'Microsoft.VCToolsVersion.default.txt'
            try:
                toolset_version = version_file.read_text(encoding='utf-8').strip()
            except OSError:
                return False
        if not toolset_version or not all(part.isdecimal() for part in toolset_version.split('.')):
            return False
        target = (architecture or '').upper()
        if target == 'ARM64':
            target_arch = 'arm64'
        elif target in {'X64', 'AMD64'}:
            target_arch = 'x64'
        else:
            return False
        host = cache_values.get('CMAKE_VS_PLATFORM_TOOLSET_HOST_ARCHITECTURE', '').strip().upper()
        if host in {'ARM64', 'X64', 'X86'}:
            host_arch = host
        else:
            machine = platform.machine().lower()
            if machine in {'arm64', 'aarch64'}:
                host_arch = 'ARM64'
            elif machine in {'amd64', 'x86_64', 'x64'}:
                host_arch = 'X64'
            elif machine in {'x86', 'i386', 'i686'}:
                host_arch = 'X86'
            else:
                return False
        compiler_path = instance / 'VC' / 'Tools' / 'MSVC' / toolset_version / 'bin' / ('Host' + host_arch) / target_arch / 'cl.exe'
        return compiler_path.is_file()
    try:
        if Path(candidate).expanduser().is_file():
            return True
    except OSError:
        pass
    return shutil.which(candidate) is not None
def _validate_cache(
    cache_path: Path, root: Path, source: Path, architecture: str, component: str,
) -> list[str]:
    errors: list[str] = []
    values = _cache(cache_path)
    if not values:
        return ["CMakeCache.txt missing or unreadable"]
    expected = {
        "RDT_ENABLE_CUDA": "ON" if component == "cuda" else "OFF",
        "RDT_ENABLE_VULKAN": "ON" if component == "vulkan" else "OFF",
        "RDT_ENABLE_ARM_DOTPROD": "ON" if component == "arm-dotprod" else "OFF",
    }
    for name, value in expected.items():
        if values.get(name) != value:
            errors.append(f"{name} differs from expected {value}")
    if not _same_path(values.get("CMAKE_HOME_DIRECTORY", ""), root / "backend/whisper_cpp/worker"):
        errors.append("CMake source directory differs")
    if not _same_path(values.get("WHISPER_CPP_SOURCE", ""), source):
        errors.append("pinned whisper.cpp source path differs")
    if not values.get("CMAKE_GENERATOR", "").startswith("Visual Studio"):
        errors.append("CMake generator is not the expected native Visual Studio generator")
    platform_value = values.get("CMAKE_GENERATOR_PLATFORM", "").upper()
    expected_platform = "X64" if architecture == "x64" else "ARM64"
    if platform_value != expected_platform:
        errors.append(f"CMake target platform differs from {expected_platform}")
    compiler = values.get("CMAKE_CXX_COMPILER", "")
    if not _compiler_available(compiler, values, architecture):
        errors.append("CMake C++ compiler path is missing or unavailable")
    if component == "cuda":
        cuda_compiler = values.get("CMAKE_CUDA_COMPILER", "")
        if not _compiler_available(cuda_compiler, values, architecture):
            errors.append("CMake CUDA compiler path is missing or unavailable")
        requested = os.environ.get("RDT_CUDA_ARCHITECTURES", "")
        cached = values.get("CMAKE_CUDA_ARCHITECTURES", "")
        if requested and cached != requested:
            errors.append("CMAKE_CUDA_ARCHITECTURES differs")
    return errors

def _quarantine(path: Path) -> Path | None:
    if not path.exists():
        return None
    destination = path.with_name(path.name + ".rejected-" + uuid.uuid4().hex[:12])
    shutil.move(str(path), str(destination))
    return destination

def _write_output(path: str | None, values: dict[str, str]) -> None:
    if path:
        with open(path, "a", encoding="utf-8", newline="\n") as stream:
            for key, value in values.items():
                stream.write(f"{key}={value}\n")

def _load_inputs(args: argparse.Namespace) -> tuple[dict[str, Any], str, Path, dict[str, Path], Path]:
    root = Path(args.repo_root).resolve()
    source = Path(args.source).resolve()
    runner_temp = Path(os.environ["RUNNER_TEMP"]).resolve()
    components = tuple(args.components.split(","))
    identity = _identity(root, args.architecture, source, components)
    return identity, _digest(identity), source, _dirs(args.architecture, components, runner_temp), _manifest_path(args.architecture, runner_temp)

def command_key(args: argparse.Namespace) -> int:
    try:
        identity, digest, _, dirs, _ = _load_inputs(args)
    except Exception as exc:
        print(f"CHECKPOINT_CACHE_IDENTITY_FATAL: {exc}")
        _write_output(args.output, {"enabled": "false"})
        return 2
    for directory in dirs.values():
        directory.mkdir(parents=True, exist_ok=True)
    prefix = f"rdt-windows-cmake-v1-{args.architecture.lower()}-{digest[:32]}"
    print(f"CHECKPOINT_CACHE_PREFIX={prefix}")
    _write_output(args.output, {"enabled": "true", "cache_key_prefix": prefix})
    return 0

def command_verify(args: argparse.Namespace) -> int:
    identity, digest, source, dirs, manifest_path = _load_inputs(args)
    restored: list[str] = []
    if manifest_path.is_file():
        manifest_error = ""
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception as exc:
            manifest = None
            manifest_error = f"unreadable manifest ({type(exc).__name__}): {exc}"

        if not manifest_error:
            if not isinstance(manifest, dict):
                manifest_error = "manifest root is not a JSON object"
            elif manifest.get("schema") != SCHEMA:
                manifest_error = "manifest schema differs"
            elif manifest.get("identity_sha256") != digest:
                manifest_error = "manifest identity differs"
            elif not isinstance(manifest.get("components"), dict):
                manifest_error = "manifest components field is not an object"

        if manifest_error:
            for directory in dirs.values():
                _quarantine(directory)
            _quarantine(manifest_path)
            print(
                "CHECKPOINT_REJECTED: "
                + manifest_error
                + "; preserved old trees under rejected names; treating as a cache miss."
            )
            _write_output(args.output, {"verified_components": ""})
            return 0

        records = manifest["components"]
        invalid_records: list[str] = []
        for component, record in records.items():
            if component not in dirs:
                invalid_records.append(f"unsupported component {component!r}")
                continue
            if not isinstance(record, dict):
                invalid_records.append(f"{component}: record is not an object")
                continue

            cache_hash = record.get("cmake_cache_sha256")
            if (
                not isinstance(cache_hash, str)
                or len(cache_hash) != 64
                or any(character not in "0123456789abcdef" for character in cache_hash)
            ):
                invalid_records.append(f"{component}: invalid CMake cache SHA-256")

            cache_bytes = record.get("cmake_cache_bytes")
            if (
                isinstance(cache_bytes, bool)
                or not isinstance(cache_bytes, int)
                or cache_bytes <= 0
            ):
                invalid_records.append(f"{component}: invalid CMake cache byte count")

        if invalid_records:
            for directory in dirs.values():
                _quarantine(directory)
            _quarantine(manifest_path)
            print(
                "CHECKPOINT_REJECTED: "
                + "; ".join(invalid_records)
                + "; preserved old trees under rejected names; treating as a cache miss."
            )
            _write_output(args.output, {"verified_components": ""})
            return 0
    else:
        records = {}
    for component, directory in dirs.items():
        cache_path = directory / "CMakeCache.txt"
        if not directory.exists():
            continue
        if not cache_path.is_file():
            if any(directory.iterdir()):
                _quarantine(directory)
            continue
        record = records.get(component)
        if not isinstance(record, dict) or record.get("cmake_cache_sha256") != _sha(cache_path):
            _quarantine(directory)
            continue
        errors = _validate_cache(cache_path, Path(args.repo_root), source, args.architecture, component)
        if errors:
            print(f"CHECKPOINT_REJECTED_COMPONENT={component}: {'; '.join(errors)}")
            _quarantine(directory)
            continue
        restored.append(component)
    print("CHECKPOINT_RESTORED_COMPONENTS=" + (",".join(restored) if restored else "none"))
    _write_output(args.output, {"verified_components": ",".join(restored)})
    return 0

def command_stamp(args: argparse.Namespace) -> int:
    try:
        identity, digest, source, dirs, manifest_path = _load_inputs(args)
    except Exception as exc:
        print(f"CHECKPOINT_NOT_SAVED: exact toolchain identity unavailable: {exc}")
        _write_output(args.output, {"saved": "false"})
        return 2
    records: dict[str, Any] = {}
    for component, directory in dirs.items():
        cache_path = directory / "CMakeCache.txt"
        if not cache_path.is_file():
            continue
        errors = _validate_cache(cache_path, Path(args.repo_root), source, args.architecture, component)
        if errors:
            print(f"CHECKPOINT_NOT_REUSABLE_COMPONENT={component}: {'; '.join(errors)}")
            _quarantine(directory)
            continue
        records[component] = {
            "cmake_cache_sha256": _sha(cache_path),
            "cmake_cache_bytes": cache_path.stat().st_size,
        }
    if not records:
        print("CHECKPOINT_NOT_SAVED: no valid configured CMake component trees.")
        _write_output(args.output, {"saved": "false"})
        return 2
    manifest = {
        "schema": SCHEMA,
        "identity_sha256": digest,
        "identity": identity,
        "components": records,
    }
    try:
        temporary = manifest_path.with_name(manifest_path.name + '.tmp')
        temporary.write_text(
            json.dumps(manifest, sort_keys=True, indent=2) + chr(10),
            encoding='utf-8',
        )
        temporary.replace(manifest_path)
    except Exception as exc:
        print(f'CHECKPOINT_NOT_SAVED: manifest persistence failed: {exc}')
        _write_output(args.output, {'saved': 'false'})
        return 2
    print("CHECKPOINT_SAVED_COMPONENTS=" + ",".join(records))
    print("CHECKPOINT_MANIFEST_SHA256=" + _sha(manifest_path))
    _write_output(args.output, {"saved": "true"})
    return 0

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("key", "verify", "stamp"):
        command = sub.add_parser(name)
        command.add_argument("--repo-root", required=True)
        command.add_argument("--architecture", required=True, choices=("x64", "ARM64"))
        command.add_argument("--source", required=True)
        command.add_argument("--components", required=True)
        command.add_argument("--output")
    args = parser.parse_args()
    return {"key": command_key, "verify": command_verify, "stamp": command_stamp}[args.command](args)

if __name__ == "__main__":
    raise SystemExit(main())
