#!/usr/bin/env python3
"""Build and qualify the RDT Linux CUDA worker on real NVIDIA hardware.

Foreground/manual notebook tool. It reuses the repository's pinned model
registry, Linux PCI inventory, worker discovery, persistent engine and existing
hardware benchmark runner. It never modifies production CUDA target settings.
"""
from __future__ import annotations

import argparse
import csv
import datetime
import hashlib
import json
import math
import os
import platform
import re
import shutil
import shlex
import stat
import tempfile
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Iterable

REPO_ROOT = Path(__file__).resolve().parents[3]
PINNED_ENGINE_COMMIT = "d1be6fde11ac6e0407606b4e42fe72d34add8037"
FIXTURE_RELATIVE = Path("backend/whisper_cpp/tests/fixtures/smoke-multilingual-16k-mono.wav")
MODEL_ID = "large-v3-turbo"
_PCI_BDF = re.compile(
    r"^(?P<domain>[0-9a-fA-F]{4}|[0-9a-fA-F]{8}):"
    r"(?P<bus>[0-9a-fA-F]{2}):(?P<device>[0-9a-fA-F]{2})\."
    r"(?P<function>[0-7])$"
)
_NVCC_RELEASE = re.compile(r"release\s+([0-9]+\.[0-9]+(?:\.[0-9]+)?)", re.IGNORECASE)
_CURRENT_STAGE = "argument_validation"


def _stage(name: str) -> None:
    global _CURRENT_STAGE
    _CURRENT_STAGE = name
    print(f"========== {name.replace('_', ' ').upper()} ==========", flush=True)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def normalize_pci_bdf(value: str) -> str:
    """Normalize NVML/CUDA 8-digit domains to Linux sysfs 4-digit BDFs."""
    match = _PCI_BDF.fullmatch(str(value).strip())
    if not match:
        raise ValueError("cuda_pci_bdf_invalid")
    domain = int(match.group("domain"), 16)
    if domain > 0xFFFF:
        raise ValueError("cuda_pci_domain_out_of_range")
    return (
        f"{domain:04x}:{match.group('bus').lower()}:"
        f"{match.group('device').lower()}.{match.group('function')}"
    )


def parse_nvidia_smi_csv(output: str) -> dict[str, dict[str, Any]]:
    """Parse index,name,uuid,pci.bus_id,driver_version,memory.total rows."""
    devices: dict[str, dict[str, Any]] = {}
    seen_indices: set[int] = set()
    seen_uuids: set[str] = set()
    for row in csv.reader(output.splitlines(), skipinitialspace=True):
        if not row:
            continue
        if len(row) != 7:
            raise ValueError("nvidia_smi_query_schema_invalid")
        index, name, uuid, bus_id, driver, memory, compute_cap = (item.strip() for item in row)
        if (
            not index.isascii() or not index.isdecimal() or not name or not driver
            or not re.fullmatch(
                r"GPU-[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}",
                uuid,
            )
        ):
            raise ValueError("nvidia_smi_device_fields_invalid")
        bdf = normalize_pci_bdf(bus_id)
        index_value = int(index, 10)
        uuid_value = uuid.lower()
        if bdf in devices:
            raise ValueError("nvidia_smi_duplicate_pci_identity")
        if index_value in seen_indices:
            raise ValueError("nvidia_smi_duplicate_device_index")
        if uuid_value in seen_uuids:
            raise ValueError("nvidia_smi_duplicate_device_uuid")
        seen_indices.add(index_value)
        seen_uuids.add(uuid_value)
        try:
            memory_mib = int(memory, 10)
        except ValueError:
            raise ValueError("nvidia_smi_memory_invalid") from None
        cap_match = re.fullmatch(r"([1-9][0-9]*)\.([0-9])", compute_cap)
        if memory_mib <= 0 or cap_match is None:
            raise ValueError("nvidia_smi_memory_or_compute_capability_invalid")
        devices[bdf] = {
            "nvidia_smi_index": index_value, "gpu_name": name, "gpu_uuid": uuid,
            "pci_bdf": bdf, "driver_version": driver, "memory_total_mib": memory_mib,
            "compute_capability": (int(cap_match.group(1)), int(cap_match.group(2))),
        }
    if not devices:
        raise ValueError("nvidia_smi_no_devices")
    return devices


def cuda_architecture_value(devices: Iterable[dict[str, Any]]) -> str:
    """Return SASS for every observed CC and one PTX target for this session."""
    architectures: set[int] = set()
    for device in devices:
        major, minor = device.get("compute_capability", (None, None))
        if (
            isinstance(major, bool) or not isinstance(major, int) or major < 1
            or isinstance(minor, bool) or not isinstance(minor, int) or not 0 <= minor <= 9
        ):
            raise ValueError("cuda_compute_capability_invalid")
        architectures.add(major * 10 + minor)
    if not architectures:
        raise ValueError("cuda_compute_capability_missing")
    ordered = sorted(architectures)
    return ";".join([*(f"{value}-real" for value in ordered), f"{ordered[-1]}-virtual"])


def nvcc_gencode_arguments(architectures: str) -> list[str]:
    """Translate the validated SASS/PTX policy into explicit NVCC -gencode args."""
    arguments: list[str] = []
    tokens = architectures.split(";") if isinstance(architectures, str) else []
    if not tokens or any(not token for token in tokens):
        raise ValueError("cuda_probe_architecture_policy_invalid")
    for token in tokens:
        match = re.fullmatch(r"([1-9][0-9]*)-(real|virtual)", token)
        if not match:
            raise ValueError("cuda_probe_architecture_policy_invalid")
        architecture, kind = match.groups()
        code = f"sm_{architecture}" if kind == "real" else f"compute_{architecture}"
        arguments.extend(("-gencode", f"arch=compute_{architecture},code={code}"))
    if not any(token.endswith("-real") for token in tokens):
        raise ValueError("cuda_probe_architecture_requires_sass")
    if sum(token.endswith("-virtual") for token in tokens) != 1:
        raise ValueError("cuda_probe_architecture_requires_one_ptx")
    return arguments


def parse_cuda_probe_output(output: str) -> tuple[dict[str, int], dict[str, dict[str, Any]]]:
    versions: dict[str, int] | None = None
    devices: dict[str, dict[str, Any]] = {}
    ordinals: set[int] = set()
    for line in output.splitlines():
        if not line:
            continue
        parts = line.split("\t")
        if parts[0] == "RDT_CUDA_VERSIONS" and len(parts) == 3:
            if versions is not None:
                raise ValueError("cuda_probe_duplicate_versions")
            try:
                runtime, driver_api = int(parts[1]), int(parts[2])
            except ValueError:
                raise ValueError("cuda_probe_version_invalid") from None
            if runtime <= 0 or driver_api <= 0:
                raise ValueError("cuda_probe_version_invalid")
            versions = {"runtime": runtime, "driver_api": driver_api}
        elif parts[0] == "RDT_CUDA_DEVICE" and len(parts) == 8:
            _, ordinal_text, bus_id, major_text, minor_text, memory_text, name, kernel_status = parts
            if not ordinal_text.isascii() or not ordinal_text.isdecimal() or not name.strip():
                raise ValueError("cuda_probe_device_fields_invalid")
            if kernel_status != "KERNEL_OK":
                raise ValueError("cuda_probe_kernel_execution_not_verified")
            ordinal = int(ordinal_text)
            if ordinal in ordinals:
                raise ValueError("cuda_probe_duplicate_ordinal")
            ordinals.add(ordinal)
            bdf = normalize_pci_bdf(bus_id)
            if bdf in devices:
                raise ValueError("cuda_probe_duplicate_pci_identity")
            try:
                major, minor, memory = int(major_text), int(minor_text), int(memory_text)
            except ValueError:
                raise ValueError("cuda_probe_device_values_invalid") from None
            if major < 1 or not 0 <= minor <= 9 or memory <= 0:
                raise ValueError("cuda_probe_device_values_invalid")
            devices[bdf] = {
                "cuda_ordinal": ordinal, "pci_bdf": bdf,
                "compute_capability": (major, minor), "memory_bytes": memory,
                "cuda_device_name": name.strip(), "kernel_execution_verified": True,
            }
        else:
            raise ValueError("cuda_probe_output_schema_invalid")
    if versions is None or not devices:
        raise ValueError("cuda_probe_output_incomplete")
    if ordinals != set(range(len(ordinals))):
        raise ValueError("cuda_probe_device_ordinals_not_contiguous")
    return versions, devices


def validate_cuda_candidate_inventory(
    candidates: list[dict[str, Any]],
    cuda_devices: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Require one worker candidate per runtime GPU and a bound NVIDIA PCI device."""
    if not candidates or not cuda_devices:
        raise ValueError("rdt_cuda_worker_discovered_no_physical_devices")
    by_bdf: dict[str, dict[str, Any]] = {}
    seen_selectors: set[int] = set()
    for candidate in candidates:
        bdf = str(candidate.get("identity_value", "")).lower()
        if candidate.get("identity_kind") != "pci-bdf" or not _PCI_BDF.fullmatch(bdf):
            raise ValueError("rdt_cuda_candidate_identity_unavailable")
        if bdf in by_bdf:
            raise ValueError("rdt_cuda_candidate_duplicate_physical_identity")
        if (
            candidate.get("provider") != "cuda"
            or candidate.get("fallback_usable") is not True
            or candidate.get("vendor_id") != "10de"
            or candidate.get("driver") != "nvidia"
            or candidate.get("runtime_selector_kind") != "cuda-ordinal"
        ):
            raise ValueError("rdt_cuda_candidate_physical_nvidia_identity_unverified")
        selector_text = str(candidate.get("runtime_selector", ""))
        if not selector_text.isascii() or not selector_text.isdecimal():
            raise ValueError("rdt_cuda_candidate_selector_invalid")
        selector = int(selector_text, 10)
        if selector in seen_selectors:
            raise ValueError("rdt_cuda_candidate_duplicate_runtime_selector")
        seen_selectors.add(selector)
        if bdf not in cuda_devices:
            raise ValueError("rdt_cuda_candidate_missing_from_runtime_inventory")
        runtime_ordinal = cuda_devices[bdf].get("cuda_ordinal")
        if (
            isinstance(runtime_ordinal, bool)
            or not isinstance(runtime_ordinal, int)
            or runtime_ordinal < 0
            or selector != runtime_ordinal
        ):
            raise ValueError("rdt_cuda_candidate_selector_ordinal_mapping_mismatch")
        runtime_driver = str(cuda_devices[bdf].get("driver_version") or "").strip()
        candidate_driver = str(candidate.get("driver_version") or "").strip()
        if not re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,3}", candidate_driver):
            raise ValueError("rdt_cuda_candidate_driver_version_missing_or_invalid")
        if runtime_driver and candidate_driver != runtime_driver:
            raise ValueError("rdt_cuda_candidate_driver_version_mismatch")
        by_bdf[bdf] = candidate
    if set(by_bdf) != set(cuda_devices):
        raise ValueError("rdt_cuda_worker_and_runtime_device_inventory_mismatch")
    return by_bdf


def safe_benchmark_result(result: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    """Keep result evidence but never serialize transcript or segment text."""
    transcript = result.get("transcript")
    segments = result.get("segments")
    times = result.get("inference_times_ms")
    if not isinstance(transcript, str) or not transcript.strip():
        raise RuntimeError("cuda_benchmark_transcript_empty")
    if not isinstance(segments, list) or not segments:
        raise RuntimeError("cuda_benchmark_segments_empty")
    if not isinstance(times, list) or len(times) < 2:
        raise RuntimeError("cuda_benchmark_repetitions_insufficient")
    if any(
        isinstance(v, bool) or not isinstance(v, (int, float))
        or not math.isfinite(float(v)) or float(v) <= 0
        for v in times
    ):
        raise RuntimeError("cuda_benchmark_timing_invalid")
    if result.get("actual_provider") != "cuda":
        raise RuntimeError("cuda_benchmark_provider_mismatch")
    if result.get("identity_kind") != "pci-bdf":
        raise RuntimeError("cuda_benchmark_identity_kind_mismatch")
    if result.get("worker_version") != "whisper.cpp/v1.9.5":
        raise RuntimeError("cuda_benchmark_engine_version_mismatch")
    if result.get("candidate_id") != candidate.get("candidate_id"):
        raise RuntimeError("cuda_benchmark_candidate_id_mismatch")
    if str(result.get("identity_value", "")).lower() != str(candidate["identity_value"]).lower():
        raise RuntimeError("cuda_benchmark_identity_mismatch")
    if not result.get("model_sha256") or not result.get("fixture_sha256"):
        raise RuntimeError("cuda_benchmark_hash_metadata_missing")
    duration = result.get("audio_duration_ms")
    median = result.get("median_inference_ms")
    if (
        isinstance(duration, bool) or not isinstance(duration, (int, float))
        or not math.isfinite(float(duration)) or float(duration) <= 0
        or isinstance(median, bool) or not isinstance(median, (int, float))
        or not math.isfinite(float(median)) or float(median) <= 0
    ):
        raise RuntimeError("cuda_benchmark_summary_timing_invalid")
    return {
        "verified": True, "status": "qualified", "candidate_id": result.get("candidate_id"),
        "provider": result.get("actual_provider"), "identity_kind": result.get("identity_kind"),
        "identity_value": result.get("identity_value"), "device": result.get("device"),
        "architecture": result.get("architecture"), "worker_variant": result.get("worker_variant"),
        "worker_version": result.get("worker_version"), "model_sha256": result.get("model_sha256"),
        "fixture_sha256": result.get("fixture_sha256"), "transcript_valid": True,
        "segment_count": len(segments), "load_ms": result.get("load_ms"),
        "warmup_ms": result.get("warmup_ms"), "inference_times_ms": times,
        "median_inference_ms": median, "mean_inference_ms": result.get("mean_inference_ms"),
        "variance_inference_ms2": result.get("variance_inference_ms2"),
        "audio_duration_ms": duration,
        "real_time_factor": float(median) / float(duration) if median and duration else None,
        "total_ms": result.get("total_ms"),
    }


def _run_capture(command: list[str], *, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    completed = subprocess.run(
        command, check=False, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace", env=env,
    )
    if completed.stdout:
        print(completed.stdout, end="" if completed.stdout.endswith("\n") else "\n", flush=True)
    if completed.stderr:
        print(completed.stderr, end="" if completed.stderr.endswith("\n") else "\n", file=sys.stderr, flush=True)
    if completed.returncode != 0:
        raise RuntimeError(f"command_failed:{Path(command[0]).name}:{completed.returncode}")
    return completed


def _run_logged(command: list[str]) -> None:
    print("+ " + " ".join(command), flush=True)
    subprocess.run(command, check=True)


def _cuda_probe_source() -> str:
    return r'''#include <cuda_runtime.h>
#include <cstdio>
__global__ void rdt_cuda_probe_kernel(int *result) {
    if (blockIdx.x == 0 && threadIdx.x == 0) *result = 0x524454;
}
int main() {
    int count = 0, runtime_version = 0, driver_version = 0;
    cudaError_t status = cudaGetDeviceCount(&count);
    if (status != cudaSuccess || count <= 0) {
        std::fprintf(stderr, "cudaGetDeviceCount: %s\n", cudaGetErrorString(status));
        return 2;
    }
    status = cudaRuntimeGetVersion(&runtime_version);
    if (status != cudaSuccess) return 6;
    status = cudaDriverGetVersion(&driver_version);
    if (status != cudaSuccess) return 7;
    std::printf("RDT_CUDA_VERSIONS\t%d\t%d\n", runtime_version, driver_version);
    for (int i = 0; i < count; ++i) {
        cudaDeviceProp props{};
        char pci[64]{};
        status = cudaGetDeviceProperties(&props, i);
        if (status != cudaSuccess) return 3;
        status = cudaDeviceGetPCIBusId(pci, sizeof(pci), i);
        if (status != cudaSuccess || !pci[0]) return 4;
        status = cudaSetDevice(i);
        int *device_result = nullptr;
        if (status == cudaSuccess) status = cudaMalloc(&device_result, sizeof(int));
        if (status == cudaSuccess) {
            rdt_cuda_probe_kernel<<<1, 1>>>(device_result);
            status = cudaGetLastError();
        }
        if (status == cudaSuccess) status = cudaDeviceSynchronize();
        int host_result = 0;
        if (status == cudaSuccess)
            status = cudaMemcpy(&host_result, device_result, sizeof(int), cudaMemcpyDeviceToHost);
        if (device_result) {
            cudaError_t free_status = cudaFree(device_result);
            if (status == cudaSuccess) status = free_status;
        }
        if (status != cudaSuccess || host_result != 0x524454) {
            std::fprintf(stderr, "cuda_kernel_probe_failed device=%d error=%s result=%d\n",
                         i, cudaGetErrorString(status), host_result);
            return 5;
        }
        for (char *p = props.name; *p; ++p)
            if (*p == '\t' || *p == '\n' || *p == '\r') *p = ' ';
        std::printf("RDT_CUDA_DEVICE\t%d\t%s\t%d\t%d\t%llu\t%s\tKERNEL_OK\n",
                    i, pci, props.major, props.minor,
                    static_cast<unsigned long long>(props.totalGlobalMem), props.name);
    }
    return 0;
}
'''


def _version_string(encoded: int) -> str:
    """Decode CUDA's major*1000 + minor*10 + patch runtime version integer."""
    value = int(encoded)
    if value <= 0:
        raise ValueError("cuda_runtime_version_invalid")
    major = value // 1000
    minor = (value % 1000) // 10
    patch = value % 10
    return f"{major}.{minor}" if patch == 0 else f"{major}.{minor}.{patch}"


def _validate_source_checkout(source: Path, pins_path: Path, report_path: Path) -> dict[str, Any]:
    actual = subprocess.run(
        ["git", "-C", str(source), "rev-parse", "HEAD"],
        check=True, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    ).stdout.strip()
    if actual != PINNED_ENGINE_COMMIT:
        raise RuntimeError("whisper_source_commit_mismatch")
    status = subprocess.run(
        ["git", "-C", str(source), "status", "--porcelain", "--untracked-files=all"],
        check=True, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    ).stdout
    if status.strip():
        raise RuntimeError("whisper_source_checkout_dirty")
    _run_logged([
        sys.executable, str(REPO_ROOT / "backend/whisper_cpp/scripts/verify_engine_checkout.py"),
        "--source", str(source), "--pins", str(pins_path), "--output", str(report_path),
    ])
    report = json.loads(report_path.read_text(encoding="utf-8"))
    if report.get("commit") != PINNED_ENGINE_COMMIT:
        raise RuntimeError("whisper_source_pin_report_mismatch")
    return report



_BUILD_CACHE_SCHEMA = "rdt-linux-cuda-worker-build-cache-v1"
_BUILD_CACHE_ARTIFACT = "rdt_whisper_worker_cuda"
_BUILD_ENVIRONMENT_KEYS = (
    "CC", "CXX", "CFLAGS", "CPPFLAGS", "CXXFLAGS", "LDFLAGS",
    "CUDAHOSTCXX", "CUDACXX", "CUDA_HOME", "CUDA_PATH",
    "CMAKE_C_COMPILER", "CMAKE_CXX_COMPILER", "CMAKE_CUDA_COMPILER",
    "CMAKE_CUDA_HOST_COMPILER", "CMAKE_TOOLCHAIN_FILE", "CMAKE_PREFIX_PATH",
    "CPATH", "C_INCLUDE_PATH", "CPLUS_INCLUDE_PATH", "LIBRARY_PATH",
    "LD_LIBRARY_PATH", "PKG_CONFIG_PATH",
)


def _cache_json_sha256(value: Any) -> str:
    encoded = json.dumps(
        value, sort_keys=True, separators=(",", ":"),
        ensure_ascii=False, allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _cache_file_identity(path: Path) -> dict[str, Any]:
    if path.is_symlink():
        target = path.resolve(strict=True)
        if not target.is_file():
            raise RuntimeError("cuda_cache_tool_target_not_regular")
        metadata = target.stat()
        return {
            "path": str(path),
            "target": str(target),
            "size_bytes": metadata.st_size,
            "sha256": sha256_file(target),
        }
    if not path.is_file():
        return {"path": str(path), "present": False}
    metadata = path.stat()
    return {
        "path": str(path),
        "size_bytes": metadata.st_size,
        "sha256": sha256_file(path),
    }


def _cache_tool_identity(
    label: str,
    configured_command: str | None,
    default_command: str,
    known_version_output: str | None = None,
) -> dict[str, str]:
    try:
        argv = shlex.split(configured_command) if configured_command else [default_command]
    except ValueError as exc:
        raise RuntimeError(f"cuda_cache_tool_command_invalid:{label}") from exc
    if len(argv) != 1 or not argv[0]:
        raise RuntimeError(f"cuda_cache_tool_wrapper_not_cacheable:{label}")
    resolved = shutil.which(argv[0])
    if resolved is None:
        raise RuntimeError(f"cuda_cache_tool_missing:{label}")
    executable = Path(resolved).resolve(strict=True)
    if not executable.is_file():
        raise RuntimeError(f"cuda_cache_tool_not_regular:{label}")
    version_output = known_version_output
    if version_output is None:
        result = _run_capture([str(executable), "--version"])
        version_output = result.stdout + "\n" + result.stderr
    return {
        "command": argv[0],
        "path": str(executable),
        "binary_sha256": sha256_file(executable),
        "version_sha256": hashlib.sha256(
            version_output.encode("utf-8", errors="replace")
        ).hexdigest(),
    }


def _worker_build_source_identity(repo_root: Path) -> dict[str, Any]:
    """Fingerprint every worker source/configuration file plus build policy helpers."""
    repo_root = repo_root.resolve(strict=True)
    worker_root = repo_root / "backend/whisper_cpp/worker"
    if worker_root.is_symlink() or not worker_root.is_dir():
        raise RuntimeError("cuda_cache_worker_source_tree_invalid")

    inventory: list[dict[str, Any]] = []
    for current, directories, filenames in os.walk(worker_root, followlinks=False):
        current_path = Path(current)
        directories.sort()
        filenames.sort()
        for directory in directories:
            item = current_path / directory
            if item.is_symlink():
                raise RuntimeError("cuda_cache_worker_source_symlink_rejected")
        for filename in filenames:
            path = current_path / filename
            if path.is_symlink():
                raise RuntimeError("cuda_cache_worker_source_symlink_rejected")
            before = path.lstat()
            if not stat.S_ISREG(before.st_mode):
                raise RuntimeError("cuda_cache_worker_source_not_regular")
            digest = sha256_file(path)
            after = path.lstat()
            if (
                before.st_ino != after.st_ino
                or before.st_size != after.st_size
                or before.st_mtime_ns != after.st_mtime_ns
            ):
                raise RuntimeError("cuda_cache_worker_source_changed_during_hash")
            inventory.append({
                "path": path.relative_to(repo_root).as_posix(),
                "size_bytes": before.st_size,
                "mode": stat.S_IMODE(before.st_mode),
                "sha256": digest,
            })

    required = (
        "rdt_connect/scripts/cuda_architecture_policy.py",
        "backend/whisper_cpp/engine-pins.json",
        "backend/whisper_cpp/scripts/verify_engine_checkout.py",
        "backend/whisper_cpp/scripts/qualify_linux_cuda.py",
    )
    for relative in required:
        path = repo_root / relative
        if path.is_symlink() or not path.is_file():
            raise RuntimeError("cuda_cache_build_policy_input_missing_or_unsafe")
        before = path.stat()
        digest = sha256_file(path)
        after = path.stat()
        if (
            before.st_ino != after.st_ino
            or before.st_size != after.st_size
            or before.st_mtime_ns != after.st_mtime_ns
        ):
            raise RuntimeError("cuda_cache_build_policy_changed_during_hash")
        inventory.append({
            "path": relative,
            "size_bytes": before.st_size,
            "mode": stat.S_IMODE(before.st_mode),
            "sha256": digest,
        })

    inventory.sort(key=lambda entry: entry["path"])
    return {
        "file_count": len(inventory),
        "files": inventory,
        "sha256": _cache_json_sha256(inventory),
    }


def _cuda_worker_build_inputs(
    repo_root: Path,
    whisper_source: Path,
    engine_report: dict[str, Any],
    architectures: str,
    nvcc_path: Path,
    nvcc_output: str,
    cuda_runtime_version: int,
) -> dict[str, Any]:
    """Identity of all source, toolchain, SDK and CMake inputs for the worker."""
    nvcc_match = _NVCC_RELEASE.search(nvcc_output)
    if nvcc_match is None:
        raise RuntimeError("cuda_cache_nvcc_version_unrecognized")

    environment = {
        name: os.environ.get(name)
        for name in _BUILD_ENVIRONMENT_KEYS
    }
    toolchain = {
        "cmake": _cache_tool_identity("cmake", None, "cmake"),
        "nvcc": _cache_tool_identity(
            "nvcc",
            environment.get("CMAKE_CUDA_COMPILER") or environment.get("CUDACXX") or str(nvcc_path),
            "nvcc",
            nvcc_output,
        ),
        "c_compiler": _cache_tool_identity(
            "C compiler",
            environment.get("CMAKE_C_COMPILER") or environment.get("CC"),
            "cc",
        ),
        "cxx_compiler": _cache_tool_identity(
            "C++ compiler",
            environment.get("CMAKE_CXX_COMPILER") or environment.get("CXX"),
            "c++",
        ),
        "linker": _cache_tool_identity("linker", environment.get("LD"), "ld"),
        "make": _cache_tool_identity("make", None, "make"),
    }

    if environment.get("CMAKE_CUDA_HOST_COMPILER") or environment.get("CUDAHOSTCXX"):
        toolchain["cuda_host_compiler"] = _cache_tool_identity(
            "CUDA host compiler",
            environment.get("CMAKE_CUDA_HOST_COMPILER") or environment.get("CUDAHOSTCXX"),
            "c++",
        )

    cuda_root = nvcc_path.resolve(strict=True).parent.parent
    cuda_tool_files = {
        name: _cache_file_identity(path)
        for name, path in (
            ("nvcc", nvcc_path),
            ("ptxas", cuda_root / "bin/ptxas"),
            ("fatbinary", cuda_root / "bin/fatbinary"),
            ("cuda_runtime_header", cuda_root / "include/cuda_runtime.h"),
            ("cuda_host_config_header", cuda_root / "include/crt/host_config.h"),
            ("cuda_runtime_library", cuda_root / "lib64/libcudart.so"),
        )
    }

    stable_engine_identity = {
        name: engine_report.get(name)
        for name in (
            "source_repository",
            "version",
            "commit",
            "submodule_status_recursive",
        )
    }
    return {
        "schema": "rdt-linux-cuda-worker-build-inputs-v1",
        "host": {
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
            "libc": list(platform.libc_ver()),
        },
        "worker_source": _worker_build_source_identity(repo_root),
        "whisper_cpp": {
            "commit": PINNED_ENGINE_COMMIT,
            "identity": stable_engine_identity,
            "identity_sha256": _cache_json_sha256(stable_engine_identity),
        },
        "cuda": {
            "architectures": architectures,
            "nvcc_release": nvcc_match.group(1),
            "runtime_version": _version_string(cuda_runtime_version),
            "tool_files": cuda_tool_files,
        },
        "toolchain": toolchain,
        "build_environment": environment,
        "build_configuration": {
            "generator": "Unix Makefiles",
            "build_type": "Release",
            "target": "rdt_whisper_worker",
            "options": [
                "RDT_ENABLE_CUDA=ON",
                "RDT_ENABLE_VULKAN=OFF",
                "RDT_ENABLE_ARM_DOTPROD=OFF",
                "CMAKE_EXPORT_COMPILE_COMMANDS=ON",
                f"CMAKE_CUDA_ARCHITECTURES={architectures}",
                f"RDT_WHISPER_CPP_COMMIT={PINNED_ENGINE_COMMIT}",
            ],
        },
    }


def _worker_build_cache_key(inputs: dict[str, Any]) -> str:
    return _cache_json_sha256(inputs)


def _load_cached_cuda_worker(
    cache_root: Path,
    inputs: dict[str, Any],
) -> tuple[Path | None, str]:
    """Accept a local worker only when its full input manifest and binary match."""
    if cache_root.is_symlink():
        return None, "cache_root_symlink"
    if not cache_root.is_dir():
        return None, "cache_root_missing"
    try:
        root_metadata = cache_root.lstat()
    except OSError:
        return None, "cache_root_unreadable"
    if not stat.S_ISDIR(root_metadata.st_mode):
        return None, "cache_root_not_directory"
    if root_metadata.st_uid != os.getuid():
        return None, "cache_root_wrong_owner"
    if stat.S_IMODE(root_metadata.st_mode) != 0o700:
        return None, "cache_root_permissions_insecure"

    key = _worker_build_cache_key(inputs)
    entry = cache_root / key
    if entry.is_symlink() or not entry.is_dir():
        return None, "cache_entry_missing"
    try:
        entry_metadata = entry.lstat()
    except OSError:
        return None, "cache_entry_unreadable"
    if not stat.S_ISDIR(entry_metadata.st_mode):
        return None, "cache_entry_not_directory"
    if entry_metadata.st_uid != os.getuid():
        return None, "cache_entry_wrong_owner"
    if stat.S_IMODE(entry_metadata.st_mode) != 0o700:
        return None, "cache_entry_permissions_insecure"

    worker = entry / _BUILD_CACHE_ARTIFACT
    manifest_path = entry / "manifest.json"
    if worker.is_symlink() or not worker.is_file():
        return None, "cache_worker_missing_or_unsafe"
    if manifest_path.is_symlink() or not manifest_path.is_file():
        return None, "cache_manifest_missing_or_unsafe"
    try:
        manifest_metadata = manifest_path.lstat()
    except OSError:
        return None, "cache_manifest_unreadable"
    if not stat.S_ISREG(manifest_metadata.st_mode):
        return None, "cache_manifest_not_regular"
    if manifest_metadata.st_uid != os.getuid():
        return None, "cache_manifest_wrong_owner"
    if stat.S_IMODE(manifest_metadata.st_mode) != 0o600:
        return None, "cache_manifest_permissions_insecure"

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None, "cache_manifest_unreadable"
    if not isinstance(manifest, dict):
        return None, "cache_manifest_invalid"
    if manifest.get("schema") != _BUILD_CACHE_SCHEMA:
        return None, "cache_schema_mismatch"
    if manifest.get("input_fingerprint_sha256") != key:
        return None, "cache_fingerprint_mismatch"
    if manifest.get("inputs") != inputs:
        return None, "cache_inputs_mismatch"

    artifact = manifest.get("artifact")
    if not isinstance(artifact, dict) or artifact.get("name") != _BUILD_CACHE_ARTIFACT:
        return None, "cache_artifact_manifest_invalid"

    try:
        metadata = worker.lstat()
        if metadata.st_uid != os.getuid():
            return None, "cache_worker_wrong_owner"
        expected_size = artifact.get("size_bytes")
        expected_mode = artifact.get("mode")
        expected_hash = artifact.get("sha256")
        if not stat.S_ISREG(metadata.st_mode):
            return None, "cache_worker_not_regular"
        if isinstance(expected_size, bool) or not isinstance(expected_size, int):
            return None, "cache_worker_size_invalid"
        if metadata.st_size <= 0 or metadata.st_size != expected_size:
            return None, "cache_worker_size_mismatch"
        if isinstance(expected_mode, bool) or not isinstance(expected_mode, int):
            return None, "cache_worker_mode_invalid"
        actual_mode = stat.S_IMODE(metadata.st_mode)
        if actual_mode != expected_mode or not (actual_mode & 0o111):
            return None, "cache_worker_mode_mismatch"
        if not isinstance(expected_hash, str) or len(expected_hash) != 64:
            return None, "cache_worker_hash_invalid"
        if sha256_file(worker) != expected_hash:
            return None, "cache_worker_hash_mismatch"
    except OSError:
        return None, "cache_worker_unreadable"
    return worker, "hit"


def _publish_cached_cuda_worker(
    cache_root: Path,
    source_worker: Path,
    inputs: dict[str, Any],
) -> Path:
    """Atomically publish an executable and its input/hash manifest."""
    if source_worker.is_symlink() or not source_worker.is_file():
        raise RuntimeError("cuda_cache_built_worker_invalid")
    cache_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if cache_root.is_symlink() or not cache_root.is_dir():
        raise RuntimeError("cuda_cache_root_unsafe")
    os.chmod(cache_root, 0o700)

    key = _worker_build_cache_key(inputs)
    entry = cache_root / key
    if entry.exists() or entry.is_symlink():
        cached, status = _load_cached_cuda_worker(cache_root, inputs)
        if cached is not None:
            return cached
        raise RuntimeError(f"cuda_cache_existing_entry_rejected:{status}")

    temporary = Path(tempfile.mkdtemp(prefix=f".{key[:12]}-", dir=cache_root))
    try:
        worker = temporary / _BUILD_CACHE_ARTIFACT
        shutil.copyfile(source_worker, worker)
        os.chmod(worker, 0o755)
        metadata = worker.stat()
        manifest = {
            "schema": _BUILD_CACHE_SCHEMA,
            "input_fingerprint_sha256": key,
            "inputs": inputs,
            "artifact": {
                "name": _BUILD_CACHE_ARTIFACT,
                "size_bytes": metadata.st_size,
                "mode": stat.S_IMODE(metadata.st_mode),
                "sha256": sha256_file(worker),
            },
        }
        manifest_path = temporary / "manifest.json"
        descriptor = os.open(
            manifest_path,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
            0o600,
        )
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o700)
        os.rename(temporary, entry)
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    return entry / _BUILD_CACHE_ARTIFACT

def _prepare_model(model_dir: Path) -> tuple[Path, dict[str, Any]]:
    os.environ["RDT_GGML_MODEL_DIR"] = str(model_dir.resolve())
    model_dir.mkdir(parents=True, exist_ok=True)
    from backend.whisper_cpp import model_registry
    model = model_registry.download_model(MODEL_ID)
    metadata = model_registry.verify_cached_model(MODEL_ID, model)
    spec = model_registry.model_spec(MODEL_ID)
    if metadata.get("revision") != model_registry.REVISION or metadata.get("sha256") != spec.get("sha256"):
        raise RuntimeError("model_registry_verification_mismatch")
    return model.resolve(strict=True), metadata


def _atomic_private_json(destination: Path, payload: dict[str, Any]) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.is_symlink():
        raise RuntimeError("evidence_output_must_not_be_symlink")
    if destination.exists():
        raise RuntimeError("evidence_output_already_exists")
    temporary = destination.with_name(f"{destination.name}.tmp-{os.getpid()}")
    if temporary.exists() or temporary.is_symlink():
        raise RuntimeError("evidence_temporary_path_already_exists")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(temporary, flags, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, stat.S_IRUSR | stat.S_IWUSR)
        # A hard-link publication is atomic and fails rather than replacing prior evidence.
        os.link(temporary, destination, follow_symlinks=False)
    finally:
        temporary.unlink(missing_ok=True)


def _output_path(raw: Path | None, work_dir: Path) -> Path:
    requested = raw if raw is not None else work_dir / "evidence/cuda-qualification.json"
    expanded = requested.expanduser()
    parent = expanded.parent.resolve()
    return parent / expanded.name


def _require_unused_evidence_path(path: Path) -> None:
    """Reject evidence collisions before expensive qualification work begins."""
    if path.is_symlink():
        raise RuntimeError("evidence_output_must_not_be_symlink")
    if path.exists():
        raise RuntimeError("evidence_output_already_exists")


def qualify(args: argparse.Namespace) -> int:
    global _CURRENT_STAGE
    _CURRENT_STAGE = "preflight"
    machine = platform.machine().lower()
    if platform.system() != "Linux" or machine not in {"x86_64", "amd64"}:
        raise RuntimeError("first_cuda_notebook_target_requires_linux_x86_64")
    for name in ("cmake", "git", "nvcc", "nvidia-smi"):
        if shutil.which(name) is None:
            raise RuntimeError(f"required_tool_missing:{name}")

    work_dir = args.work_dir.expanduser().resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    report_path = _output_path(args.output, work_dir)
    _require_unused_evidence_path(report_path)
    fixture = (REPO_ROOT / FIXTURE_RELATIVE).resolve(strict=True)
    fixture_hash = sha256_file(fixture)
    source = args.whisper_source.expanduser().resolve(strict=True)
    pins_path = REPO_ROOT / "backend/whisper_cpp/engine-pins.json"

    _stage("nvidia_driver_inventory")
    smi = _run_capture([
        "nvidia-smi",
        "--query-gpu=index,name,uuid,pci.bus_id,driver_version,memory.total,compute_cap",
        "--format=csv,noheader,nounits",
    ])
    nvidia_devices = parse_nvidia_smi_csv(smi.stdout)

    _stage("cuda_compiler_preflight")
    nvcc = _run_capture(["nvcc", "--version"])
    version_match = _NVCC_RELEASE.search(nvcc.stdout + "\n" + nvcc.stderr)
    if not version_match:
        raise RuntimeError("nvcc_version_unrecognized")

    architectures = cuda_architecture_value(nvidia_devices.values())
    _stage("session_cuda_architecture_validation")
    print(f"SESSION_CUDA_ARCHITECTURES={architectures}", flush=True)
    _run_logged([
        sys.executable, str(REPO_ROOT / "rdt_connect/scripts/cuda_architecture_policy.py"),
        "--value", architectures, "--nvcc", shutil.which("nvcc") or "nvcc",
    ])

    _stage("cuda_runtime_probe")
    probe_source = work_dir / "cuda-runtime-probe.cu"
    probe_binary = work_dir / "cuda-runtime-probe"
    probe_source.write_text(_cuda_probe_source(), encoding="utf-8")
    _run_logged([
        "nvcc", *nvcc_gencode_arguments(architectures),
        str(probe_source), "-O2", "-o", str(probe_binary),
    ])
    probe_env = os.environ.copy()
    for key in ("CUDA_VISIBLE_DEVICES", "GGML_CUDA_DEVICES", "RDT_WHISPER_PROVIDER",
                "RDT_WHISPER_DEVICE_SELECTOR", "RDT_WHISPER_DEVICE_INDEX", "RDT_WHISPER_WORKER_EXE"):
        probe_env.pop(key, None)
    probe = _run_capture([str(probe_binary)], env=probe_env)
    versions, cuda_devices = parse_cuda_probe_output(probe.stdout)
    if set(cuda_devices) != set(nvidia_devices):
        raise RuntimeError("nvidia_smi_cuda_runtime_pci_inventory_mismatch")
    for bdf, device in cuda_devices.items():
        if device["compute_capability"] != nvidia_devices[bdf]["compute_capability"]:
            raise RuntimeError("nvidia_smi_cuda_runtime_compute_capability_mismatch")
        device.update(nvidia_devices[bdf])

    _stage("pinned_whisper_source_verification")
    engine_report = _validate_source_checkout(source, pins_path, work_dir / "engine-pin-report.json")

    _stage("rdt_cuda_worker_build_cache_identity")
    cache_root = work_dir / "worker-build-cache"
    build_inputs = None
    build_key = None
    built_worker = None

    try:
        nvcc_path = Path(shutil.which("nvcc") or "nvcc").resolve(strict=True)
        build_inputs = _cuda_worker_build_inputs(
            REPO_ROOT, source, engine_report, architectures, nvcc_path,
            nvcc.stdout + "\\n" + nvcc.stderr, versions["runtime"],
        )
        build_key = _worker_build_cache_key(build_inputs)
        cached_worker, cache_status = _load_cached_cuda_worker(cache_root, build_inputs)
        if cached_worker is not None:
            built_worker = cached_worker
            print(f"RDT_CUDA_WORKER_BUILD_CACHE=HIT fingerprint={build_key}", flush=True)
        else:
            print(
                f"RDT_CUDA_WORKER_BUILD_CACHE=MISS reason={cache_status} fingerprint={build_key}",
                flush=True,
            )
    except Exception as cache_error:
        build_inputs = None
        build_key = None
        print(
            "RDT_CUDA_WORKER_BUILD_CACHE=DISABLED "
            f"reason={type(cache_error).__name__}:{str(cache_error)[:160]}",
            file=sys.stderr, flush=True,
        )

    if built_worker is None:
        _stage("rdt_cuda_worker_build")
        build_dir = work_dir / (
            f"cmake-cuda-{build_key[:16]}" if build_key
            else f"cmake-cuda-uncached-{os.getpid()}"
        )
        _run_logged([
            "cmake", "-G", "Unix Makefiles",
            "-S", str(REPO_ROOT / "backend/whisper_cpp/worker"),
            "-B", str(build_dir),
            f"-DWHISPER_CPP_SOURCE={source}",
            f"-DRDT_WHISPER_CPP_COMMIT={PINNED_ENGINE_COMMIT}",
            "-DRDT_ENABLE_CUDA=ON", "-DRDT_ENABLE_VULKAN=OFF",
            "-DRDT_ENABLE_ARM_DOTPROD=OFF",
            "-DCMAKE_BUILD_TYPE=Release", "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON",
            f"-DCMAKE_CUDA_ARCHITECTURES:STRING={architectures}",
        ])
        _run_logged([
            "cmake", "--build", str(build_dir), "--config", "Release",
            "--target", "rdt_whisper_worker", "--parallel", str(args.build_jobs),
        ])
        built_worker = build_dir / "bin/rdt_whisper_worker"
        if built_worker.is_symlink() or not built_worker.is_file():
            raise RuntimeError("cuda_worker_build_output_missing_or_unsafe")
        if build_inputs is not None:
            try:
                built_worker = _publish_cached_cuda_worker(
                    cache_root, built_worker, build_inputs
                )
                print(
                    f"RDT_CUDA_WORKER_BUILD_CACHE=STORED fingerprint={build_key}",
                    flush=True,
                )
            except Exception as cache_error:
                print(
                    "RDT_CUDA_WORKER_BUILD_CACHE_STORE=FAILED "
                    f"reason={type(cache_error).__name__}:{str(cache_error)[:160]}",
                    file=sys.stderr, flush=True,
                )

    if built_worker.is_symlink() or not built_worker.is_file():
        raise RuntimeError("cuda_worker_cache_or_build_output_missing")
    worker_dir = work_dir / "bin"
    if worker_dir.is_symlink():
        raise RuntimeError("cuda_worker_output_directory_must_not_be_symlink")
    worker_dir.mkdir(parents=True, exist_ok=True)
    worker = worker_dir / "rdt_whisper_worker_cuda"
    if worker.is_symlink():
        raise RuntimeError("cuda_worker_destination_must_not_be_symlink")
    shutil.copy2(built_worker, worker)
    worker.chmod(worker.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    worker_hash = sha256_file(worker)
    print(f"RDT_CUDA_WORKER={worker}", flush=True)
    print(f"RDT_CUDA_WORKER_SHA256={worker_hash}", flush=True)

    _stage("cuda_worker_runtime_dependency_check")
    nvcc_path = Path(shutil.which("nvcc") or "nvcc").resolve()
    cuda_lib_dirs = [
        nvcc_path.parent.parent / "lib64",
        Path("/usr/local/cuda/lib64"),
        Path(os.environ.get("CUDA_HOME", "/nonexistent")) / "lib64",
    ]
    existing_lib_dirs = [str(path) for path in cuda_lib_dirs if path.is_dir()]
    if existing_lib_dirs:
        current = os.environ.get("LD_LIBRARY_PATH", "").split(os.pathsep)
        merged = []
        for item in existing_lib_dirs + current:
            if item and item not in merged:
                merged.append(item)
        os.environ["LD_LIBRARY_PATH"] = os.pathsep.join(merged)
        print(f"CUDA_WORKER_LD_LIBRARY_PATH_PREFIX={os.pathsep.join(existing_lib_dirs)}", flush=True)
    ldd = _run_capture(["ldd", str(worker)])
    if "not found" in ldd.stdout or "not found" in ldd.stderr:
        raise RuntimeError("rdt_cuda_worker_shared_library_missing")

    _stage("approved_model_download_and_verification")
    model, model_metadata = _prepare_model(work_dir / "models")
    model_hash = sha256_file(model)
    if model_hash != model_metadata["sha256"] or fixture_hash != sha256_file(fixture):
        raise RuntimeError("qualification_input_hash_changed")

    _stage("rdt_cuda_physical_device_discovery")
    from backend.whisper_cpp.hardware.discovery import discover_hardware_candidates
    from backend.whisper_cpp.hardware.runner import run_candidate_benchmark
    candidates = discover_hardware_candidates(worker_paths=[worker], platform_name="linux")
    by_bdf = validate_cuda_candidate_inventory(candidates, cuda_devices)

    context = {
        "os": "linux", "architecture": "x64", "model_id": MODEL_ID,
        "model_sha256": model_hash, "fixture_sha256": fixture_hash,
        "repetitions": args.repetitions, "language": "auto",
        "decode_config": {"language": "auto", "task": "transcribe"},
    }
    records: list[dict[str, Any]] = []
    for bdf in sorted(by_bdf):
        candidate, device = by_bdf[bdf], cuda_devices[bdf]
        _stage(f"cuda_candidate_{bdf.replace(':', '_').replace('.', '_')}")
        print(
            f"QUALIFY_DEVICE={device['gpu_name']} {bdf} "
            f"({candidate['runtime_selector_kind']}={candidate['runtime_selector']})",
            flush=True,
        )
        candidate_context = dict(context)
        candidate_context["_candidate_deadline_monotonic"] = time.monotonic() + args.candidate_timeout
        started = time.monotonic()
        try:
            raw = run_candidate_benchmark(candidate, candidate_context, model, fixture)
            safe = safe_benchmark_result(raw, candidate)
            if safe["model_sha256"] != model_hash or safe["fixture_sha256"] != fixture_hash:
                raise RuntimeError("cuda_benchmark_input_hash_mismatch")
            records.append({
                **device,
                "candidate_id": candidate["candidate_id"],
                "runtime_selector_kind": candidate["runtime_selector_kind"],
                "runtime_selector": candidate["runtime_selector"],
                "worker_sha256": worker_hash,
                "driver": candidate.get("driver"),
                "driver_version_from_sysfs": candidate.get("driver_version"),
                **safe,
            })
            print(
                f"CUDA_CANDIDATE_QUALIFIED bdf={bdf} "
                f"median_ms={safe['median_inference_ms']} rtf={safe['real_time_factor']}",
                flush=True,
            )
        except Exception as exc:
            records.append({
                **device, "candidate_id": candidate.get("candidate_id"),
                "runtime_selector_kind": candidate.get("runtime_selector_kind"),
                "runtime_selector": candidate.get("runtime_selector"),
                "worker_sha256": worker_hash, "status": "failed", "verified": False,
                "reason": f"{type(exc).__name__}:{str(exc)[:180]}",
                "elapsed_ms": round((time.monotonic() - started) * 1000.0, 3),
            })
            print(f"CUDA_CANDIDATE_FAILED bdf={bdf} reason={type(exc).__name__}", file=sys.stderr, flush=True)

    qualified = [record for record in records if record.get("status") == "qualified"]
    all_passed = len(qualified) == len(records)
    report = {
        "schema": "rdt-linux-cuda-qualification-v1",
        "created_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "status": "passed" if all_passed else ("partial" if qualified else "failed"),
        "host": {"os": platform.platform(), "machine": machine, "python": sys.version.split()[0]},
        "toolchain": {
            "nvcc_version": _NVCC_RELEASE.search(nvcc.stdout + "\n" + nvcc.stderr).group(1),
            "cuda_runtime_version": _version_string(versions["runtime"]),
            "cuda_driver_api_version": _version_string(versions["driver_api"]),
            "nvidia_driver_versions": sorted({item["driver_version"] for item in nvidia_devices.values()}),
            "session_cuda_architectures": architectures,
        },
        "engine_source": {
            "repository": engine_report.get("source_repository"), "version": engine_report.get("version"),
            "commit": engine_report.get("commit"),
            "submodule_status_recursive": engine_report.get("submodule_status_recursive", []),
        },
        "worker": {"path": str(worker), "sha256": worker_hash},
        "model": {
            "id": MODEL_ID, "repo": model_metadata["repo"], "revision": model_metadata["revision"],
            "filename": model.name, "size_bytes": model.stat().st_size, "sha256": model_hash,
        },
        "fixture": {"path": FIXTURE_RELATIVE.as_posix(), "size_bytes": fixture.stat().st_size, "sha256": fixture_hash},
        "benchmark": {
            "repetitions": args.repetitions, "candidate_timeout_seconds": args.candidate_timeout,
            "discovered_candidate_count": len(records), "qualified_candidate_count": len(qualified),
            "transcript_text_stored": False,
        },
        "candidates": records,
    }
    _atomic_private_json(report_path, report)
    print(f"CUDA_QUALIFICATION_STATUS={report['status']}", flush=True)
    print(f"CUDA_QUALIFICATION_EVIDENCE={report_path}", flush=True)
    print(f"CUDA_QUALIFICATION_EVIDENCE_SHA256={sha256_file(report_path)}", flush=True)
    return 0 if all_passed else (2 if qualified else 1)


def _write_failure_evidence(args: argparse.Namespace, exc: BaseException) -> None:
    try:
        work_dir = args.work_dir.expanduser().resolve()
        report_path = _output_path(args.output, work_dir)
        report = {
            "schema": "rdt-linux-cuda-qualification-v1",
            "created_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "status": "failed",
            "failure": {
                "stage": _CURRENT_STAGE,
                "error_type": type(exc).__name__,
                "reason": str(exc)[:240],
            },
            "host": {
                "os": platform.platform(),
                "machine": platform.machine(),
                "python": sys.version.split()[0],
            },
        }
        _atomic_private_json(report_path, report)
        print(f"CUDA_QUALIFICATION_FAILURE_EVIDENCE={report_path}", flush=True)
        print(f"CUDA_QUALIFICATION_FAILURE_EVIDENCE_SHA256={sha256_file(report_path)}", flush=True)
    except Exception as evidence_error:
        print(
            f"CUDA_FAILURE_EVIDENCE_WRITE_FAILED:{type(evidence_error).__name__}",
            file=sys.stderr,
            flush=True,
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--whisper-source", required=True, type=Path)
    parser.add_argument("--work-dir", type=Path, default=Path.home() / "rdt-cuda-qualification")
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--build-jobs", type=int, default=2)
    parser.add_argument("--repetitions", type=int, choices=range(2, 8), default=3)
    parser.add_argument("--candidate-timeout", type=int, default=60)
    args = parser.parse_args()
    if not 1 <= args.build_jobs <= 8:
        parser.error("--build-jobs must be between 1 and 8")
    if not 10 <= args.candidate_timeout <= 60:
        parser.error("--candidate-timeout must be between 10 and 60 seconds")
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    try:
        return qualify(args)
    except Exception as exc:
        print(f"RDT_CUDA_QUALIFICATION_FAILED: {type(exc).__name__}: {str(exc)[:240]}", file=sys.stderr, flush=True)
        _write_failure_evidence(args, exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
