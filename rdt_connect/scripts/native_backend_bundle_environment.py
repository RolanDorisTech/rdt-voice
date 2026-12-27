#!/usr/bin/env python3
"""Capture the exact hosted toolchain and external inputs for backend bundle reuse."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import platform
import shutil
import shlex
import subprocess
import sys
from typing import Any

try:
    from .cuda_architecture_policy import parse_cuda_architectures
except ImportError:  # direct script execution from GitHub Actions
    from cuda_architecture_policy import parse_cuda_architectures


WINDOWS_X64_CUDA_INSTALLER_COMPONENTS = (
    "nvcc_13.5",
    "nvvm_13.5",
    "nvptxcompiler_13.5",
    "visual_studio_integration_13.5",
    "cudart_13.5",
    "cccl_13.5",
    "crt_13.5",
    "cublas_13.5",
    "cublas_dev_13.5",
)


def _run(argv: list[str], label: str, *, allow_nonzero: bool = False) -> str:
    if argv[0] == "cl" and os.name == "nt":
        executable = shutil.which("cmd.exe")
        command = [executable, "/d", "/s", "/c", "cl.exe /Bv"] if executable else None
    else:
        executable = shutil.which(argv[0])
        command = [executable, *argv[1:]] if executable else None
    if not command or not command[0]:
        raise SystemExit(f"required backend bundle tool is missing: {argv[0]} ({label})")
    result = subprocess.run(
        command, text=True, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, check=False, timeout=45,
    )
    output = result.stdout.strip()
    if not output or (result.returncode != 0 and not allow_nonzero):
        raise SystemExit(
            f"could not establish {label} (exit={result.returncode}): {output[-1200:]}"
        )
    return output


def _resolved_compiler_version(specification: str, label: str) -> str:
    tokens = shlex.split(specification)
    if not tokens:
        raise SystemExit(f"{label} command is empty")
    executable = shutil.which(tokens[0])
    if executable is None:
        candidate = pathlib.Path(tokens[0]).expanduser()
        if candidate.is_file():
            executable = str(candidate)
    if executable is None:
        raise SystemExit(f"required compiler is unavailable: {tokens[0]} ({label})")
    resolved = pathlib.Path(executable).resolve(strict=True)
    if not resolved.is_file():
        raise SystemExit(f"resolved compiler is not a regular file: {resolved}")
    return _run([str(resolved), "--version"], label).splitlines()[0]


def _sha256(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _tree_identity(root_value: str | None) -> dict[str, Any] | None:
    if not root_value:
        return None
    root = pathlib.Path(root_value).resolve(strict=True)
    if root.is_symlink() or not root.is_dir():
        raise SystemExit(f"external backend input directory is unsafe: {root}")
    entries = []
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise SystemExit(f"external backend input contains symlink: {path}")
        if path.is_file():
            entries.append({
                "path": path.relative_to(root).as_posix(),
                "size_bytes": path.stat().st_size,
                "sha256": _sha256(path),
            })
    if not entries:
        raise SystemExit(f"external backend input directory is empty: {root}")
    encoded = json.dumps(entries, sort_keys=True, separators=(",", ":")).encode()
    return {"file_count": len(entries), "sha256": hashlib.sha256(encoded).hexdigest()}


def _msvc_identity(architecture: str) -> tuple[str, str, str]:
    """Resolve the runner's installed MSVC compiler without relying on PATH."""
    program_files_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    vswhere = pathlib.Path(program_files_x86) / "Microsoft Visual Studio" / "Installer" / "vswhere.exe"
    if not vswhere.is_file():
        raise SystemExit(f"Visual Studio locator is missing: {vswhere}")

    component = (
        "Microsoft.VisualStudio.Component.VC.Tools.ARM64"
        if architecture == "ARM64"
        else "Microsoft.VisualStudio.Component.VC.Tools.x86.x64"
    )

    def query(property_name: str) -> str:
        result = subprocess.run(
            [str(vswhere), "-latest", "-products", "*", "-requires", component, "-property", property_name],
            text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False, timeout=30,
        )
        value = result.stdout.strip()
        if result.returncode != 0 or not value:
            raise SystemExit(f"Could not resolve Visual Studio {property_name}: {value}")
        return value.splitlines()[-1].strip()

    installation = pathlib.Path(query("installationPath"))
    version = query("installationVersion")
    vcvars = installation / "VC" / "Auxiliary" / "Build" / "vcvarsall.bat"
    if not vcvars.is_file():
        raise SystemExit(f"MSVC vcvarsall.bat is missing: {vcvars}")
    target = "arm64" if architecture == "ARM64" else "x64"
    command = f'call "{vcvars}" {target} && cl.exe /Bv'
    result = subprocess.run(
        ["cmd.exe", "/d", "/s", "/c", command],
        text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False, timeout=45,
    )
    output = result.stdout.strip()
    if not output:
        raise SystemExit(f"MSVC compiler identity returned no output (exit={result.returncode})")
    return version, str(installation), output


def _git(source: pathlib.Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=source, text=True, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, check=False, timeout=45,
    )
    if result.returncode:
        raise SystemExit(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout.strip()


def _omit_none_fields(configuration):
    """Omit absent optional inputs while preserving concrete false/empty values."""
    return {key: value for key, value in configuration.items() if value is not None}

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform", choices=("windows", "linux"), required=True)
    parser.add_argument("--architecture", choices=("x64", "ARM64"), required=True)
    parser.add_argument("--python", required=True)
    parser.add_argument("--whisper-source")
    parser.add_argument("--whisper-commit")
    parser.add_argument("--vulkan-sdk-version")
    parser.add_argument("--vulkan-sdk-sha256")
    parser.add_argument("--cuda-installer-md5")
    parser.add_argument("--cuda-runtime-redist-manifest-sha256")
    parser.add_argument("--ffmpeg-dir")
    parser.add_argument("--requirements-lock")
    parser.add_argument("--cuda-worker")
    parser.add_argument("--cuda-worker-manifest")
    parser.add_argument("--cuda-runtime-dir")
    parser.add_argument("--output", type=pathlib.Path, required=True)
    args = parser.parse_args()

    python = pathlib.Path(args.python).resolve(strict=True)
    whisper = pathlib.Path(args.whisper_source).resolve(strict=True) if args.whisper_source else None
    whisper_commit = args.whisper_commit
    if whisper is not None:
        if not whisper.is_dir():
            raise SystemExit("pinned whisper.cpp checkout is missing")
        actual_commit = _git(whisper, "rev-parse", "HEAD")
        if whisper_commit and whisper_commit != actual_commit:
            raise SystemExit("requested whisper.cpp pin differs from the checked out source")
        whisper_commit = actual_commit
    if (
        not python.is_file()
        or not isinstance(whisper_commit, str)
        or len(whisper_commit) != 40
        or any(character not in "0123456789abcdef" for character in whisper_commit)
    ):
        raise SystemExit("pinned Python and exact lowercase whisper.cpp commit are required")
    if bool(args.cuda_worker) != bool(args.cuda_worker_manifest):
        raise SystemExit("CUDA worker and provenance manifest must be supplied together")

    if args.requirements_lock:
        requirements_lock = pathlib.Path(args.requirements_lock).resolve(strict=True)
        package_identity = {"requirements_lock_sha256": _sha256(requirements_lock)}
        package_digest = package_identity["requirements_lock_sha256"]
    else:
        freeze = _run([str(python), "-m", "pip", "freeze", "--all"], "Python package inventory")
        freeze_lines = sorted(line.strip() for line in freeze.splitlines() if line.strip())
        package_digest = hashlib.sha256("\n".join(freeze_lines).encode()).hexdigest()
        package_identity = {"installed_packages_sha256": package_digest}
    toolchain: dict[str, str] = {
        "python": _run([str(python), "--version"], "Python version"),
        "python_environment_sha256": package_digest,
        "cmake": _run(["cmake", "--version"], "CMake version").splitlines()[0],
        "ninja": (
            _run(["ninja", "--version"], "Ninja version")
            if shutil.which("ninja") else "not-installed"
        ),
        "whisper_cpp_commit": whisper_commit,
        "whisper_cpp_submodules": (
            _git(whisper, "submodule", "status", "--recursive") if whisper is not None
            else "pinned-by-gitlink-in-source-commit"
        ),
    }
    if args.platform == "linux":
        toolchain["cc"] = _resolved_compiler_version(os.environ.get("CC", "cc"), "C compiler version")
        toolchain["cxx"] = _resolved_compiler_version(os.environ.get("CXX", "c++"), "C++ compiler version")
        toolchain["linker"] = _run(["ld", "--version"], "linker version").splitlines()[0]
    else:
        msvc_version, msvc_installation, msvc_compiler = _msvc_identity(args.architecture)
        toolchain["msvc_installation_version"] = msvc_version
        toolchain["msvc_installation_path"] = msvc_installation
        toolchain["msvc_cl"] = msvc_compiler
        toolchain["vulkan_sdk_version"] = args.vulkan_sdk_version or os.environ.get("RDT_VULKAN_SDK_VERSION", "")
        toolchain["vulkan_sdk_sha256"] = args.vulkan_sdk_sha256 or os.environ.get("RDT_VULKAN_SDK_SHA256", "")
        redist_sha256 = (
            args.cuda_runtime_redist_manifest_sha256
            or os.environ.get("RDT_CUDA_RUNTIME_REDIST_MANIFEST_SHA256", "")
        ).lower()
        expected_redist_sha256 = {
            "ARM64": "7c397f0ad38368ee3b97f1d9627bd7fc9da2c36d9c0a715b42d53316028bd5d9",
            "x64": "7268daa3ce4520a92cbb0797b8fb6800db1ed12b2650b8ce09c7907786807bbf",
        }[args.architecture]
        if redist_sha256 != expected_redist_sha256:
            raise SystemExit(
                f"verified pinned NVIDIA {args.architecture} CUDA runtime redist manifest SHA-256 is required"
            )
        toolchain["cuda_runtime_redist_manifest_sha256"] = redist_sha256
        if args.architecture == "x64":
            toolchain["cuda_installer_md5"] = (
                args.cuda_installer_md5 or os.environ.get("RDT_CUDA_INSTALLER_MD5", "")
            )
            if not toolchain["cuda_installer_md5"]:
                raise SystemExit(
                    "verified pinned CUDA installer MD5 is required for Windows x64 backend bundle identity"
                )
            toolchain["cuda_installer_components"] = ";".join(WINDOWS_X64_CUDA_INSTALLER_COMPONENTS)
        if not toolchain["vulkan_sdk_version"] or not toolchain["vulkan_sdk_sha256"]:
            raise SystemExit("verified pinned Vulkan SDK version and SHA-256 are required for Windows backend bundle identity")
        if len(toolchain["vulkan_sdk_sha256"]) != 64 or any(c not in "0123456789abcdef" for c in toolchain["vulkan_sdk_sha256"].lower()):
            raise SystemExit("Vulkan SDK SHA-256 identity is malformed")
    if args.platform == "linux":
        toolchain["nvcc"] = _run(["nvcc", "--version"], "CUDA compiler version")
        package_inventory = _run(
            ["dpkg-query", "--show", "--showformat=${binary:Package}=${Version}\\n"],
            "installed Debian package inventory",
        )
        toolchain["dpkg_inventory_sha256"] = hashlib.sha256(
            package_inventory.encode("utf-8")
        ).hexdigest()
    if args.platform == "linux":
        toolchain["glslc"] = _run(["glslc", "--version"], "Vulkan shader compiler version")

    worker_identity = None
    if args.cuda_worker:
        worker = pathlib.Path(args.cuda_worker).resolve(strict=True)
        manifest_path = pathlib.Path(args.cuda_worker_manifest).resolve(strict=True)
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
        artifact = manifest.get("artifact") if isinstance(manifest, dict) else None
        if not worker.is_file() or not isinstance(artifact, dict):
            raise SystemExit("prebuilt CUDA worker or its artifact manifest is malformed")
        actual_hash = _sha256(worker)
        if artifact.get("sha256") != actual_hash or artifact.get("size_bytes") != worker.stat().st_size:
            raise SystemExit("prebuilt ARM64 CUDA worker hash/size does not match its manifest")
        worker_identity = {
            "sha256": actual_hash,
            "size_bytes": worker.stat().st_size,
            "input_fingerprint_sha256": manifest.get("input_fingerprint_sha256"),
            "cuda_architectures": manifest.get("inputs", {}).get("cuda_architectures"),
        }

    cuda_architectures = os.environ.get("RDT_CUDA_ARCHITECTURES", "")
    try:
        cuda_architecture_tokens = parse_cuda_architectures(cuda_architectures)
    except ValueError as exc:
        raise SystemExit(f"invalid RDT_CUDA_ARCHITECTURES policy: {exc}") from exc

    configuration = {
        "target": f"{args.platform}-{args.architecture}",
        "whisper_cpp_pin": os.environ.get("WHISPER_CPP_PIN", "") or whisper_commit,
        "cuda_architectures": ";".join(cuda_architecture_tokens),
        "cuda_toolkit": "13.5",
        "vulkan_required": True,
        "cuda_required": True,
        "cpu_fallback": True,
        "arm_dotprod_required": args.architecture == "ARM64",
        "cpu_isa_baseline": (
            "portable-arm64-plus-explicit-dotprod" if args.architecture == "ARM64"
            else "generic-x86-64-v1" if args.platform == "linux"
            else "compiler-default-x64-baseline"
        ),
        "ffmpeg_external_tree": _tree_identity(args.ffmpeg_dir),
        "cuda_runtime_tree": _tree_identity(args.cuda_runtime_dir),
        "prebuilt_cuda_worker": worker_identity,
    }
    configuration = _omit_none_fields(configuration)
    if configuration["whisper_cpp_pin"] != toolchain["whisper_cpp_commit"]:
        raise SystemExit("configured whisper.cpp pin differs from the captured exact source commit")
    if args.platform == "windows" and args.architecture == "ARM64" and not worker_identity:
        raise SystemExit("Windows ARM64 bundle reuse must fingerprint its verified prebuilt CUDA worker")
    if args.platform == "windows" and args.architecture == "x64" and not configuration["cuda_architectures"]:
        raise SystemExit("RDT_CUDA_ARCHITECTURES repository variable is required for Windows x64 CUDA")
    if args.platform == "linux" and not configuration["cuda_architectures"]:
        raise SystemExit("RDT_CUDA_ARCHITECTURES repository variable is required for Linux CUDA")

    document = {"toolchain": toolchain, "configuration": configuration}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"BACKEND_BUNDLE_ENVIRONMENT_WRITTEN={args.output}")
    print(f"BACKEND_BUNDLE_WHISPER_CPP_COMMIT={toolchain['whisper_cpp_commit']}")
    print(f"BACKEND_BUNDLE_PYTHON_ENVIRONMENT_SHA256={package_digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
