#!/usr/bin/env python3
"""Fetch, verify, and stage the pinned NVIDIA CUDA 13.5 Windows x64 runtime."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import stat
import struct
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

BASE_URL = "https://developer.download.nvidia.com/compute/cuda/redist/"
MANIFEST_SHA256 = "7268daa3ce4520a92cbb0797b8fb6800db1ed12b2650b8ce09c7907786807bbf"
CANONICAL_ROWS = (
    "cuda_cudart|windows-x86_64|13.5.37|2742330|"
    "ef9747b13bd2c2c199a5f2756b56c94d0b5acf04556ce95ef4649122ee9b752a",
    "libcublas|windows-x86_64|13.10.0.20|426404439|"
    "468d90ff5680fd08fd9130e6e443c6e0c934f2f98b6ae4189960b9d9039e8969",
)
PACKAGES: tuple[dict[str, Any], ...] = (
    {
        "name": "cuda_cudart",
        "version": "13.5.37",
        "relative_path": (
            "cuda_cudart/windows-x86_64/"
            "cuda_cudart-windows-x86_64-13.5.37-archive.zip"
        ),
        "size_bytes": 2_742_330,
        "sha256": "ef9747b13bd2c2c199a5f2756b56c94d0b5acf04556ce95ef4649122ee9b752a",
    },
    {
        "name": "libcublas",
        "version": "13.10.0.20",
        "relative_path": (
            "libcublas/windows-x86_64/"
            "libcublas-windows-x86_64-13.10.0.20-archive.zip"
        ),
        "size_bytes": 426_404_439,
        "sha256": "468d90ff5680fd08fd9130e6e443c6e0c934f2f98b6ae4189960b9d9039e8969",
    },
)
REQUIRED_DLL_PATTERNS = (
    "cudart64_*.dll",
    "cublas64_*.dll",
    "cublasLt64_*.dll",
)

def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()

def verify_manifest_identity(expected: str = MANIFEST_SHA256) -> None:
    canonical = ("\n".join(CANONICAL_ROWS) + "\n").encode("ascii")
    actual = hashlib.sha256(canonical).hexdigest()
    if actual != MANIFEST_SHA256 or expected.lower() != MANIFEST_SHA256:
        raise RuntimeError(
            "CUDA x64 redist identity mismatch: "
            f"expected {MANIFEST_SHA256}, got {actual}; workflow supplied {expected}"
        )

def safe_member(info: zipfile.ZipInfo) -> PurePosixPath:
    raw = getattr(info, "orig_filename", info.filename)
    if not raw or "\x00" in raw or "\\" in raw:
        raise RuntimeError(f"unsafe ZIP member name: {raw!r}")
    segments = raw.rstrip("/").split("/")
    if not segments or any(part in ("", ".", "..") for part in segments):
        raise RuntimeError(f"unsafe ZIP traversal path: {raw!r}")
    if any(":" in part for part in segments):
        raise RuntimeError(f"drive-qualified or colon-containing ZIP path: {raw!r}")
    relative = PurePosixPath(*segments)
    if relative.is_absolute():
        raise RuntimeError(f"absolute ZIP path is forbidden: {raw!r}")
    mode = (info.external_attr >> 16) & 0xFFFF
    file_type = stat.S_IFMT(mode)
    if file_type not in {0, stat.S_IFREG, stat.S_IFDIR} or stat.S_ISLNK(mode):
        raise RuntimeError(f"non-regular or symlink ZIP member is forbidden: {raw!r}")
    return relative

def _download(
    url: str,
    destination: Path,
    expected_size: int | None = None,
    expected_sha256: str | None = None,
) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        if (
            destination.is_file()
            and not destination.is_symlink()
            and (expected_size is None or destination.stat().st_size == expected_size)
            and (expected_sha256 is None or sha256_file(destination) == expected_sha256)
        ):
            print(f"DOWNLOAD_CACHE_HIT: {destination.name}")
            return
        raise RuntimeError(f"refusing to overwrite invalid cached download: {destination}")

    partial = destination.with_name(destination.name + ".part")
    last_error: Exception | None = None
    for attempt in range(1, 6):
        try:
            if partial.exists():
                partial.unlink()
            request = urllib.request.Request(
                url,
                headers={"User-Agent": "RDT-Connect-CUDA-Redist-Stager/1.0"},
            )
            written = 0
            digest = hashlib.sha256()
            progress_bucket = 0
            with urllib.request.urlopen(request, timeout=120) as response:
                content_length = response.headers.get("Content-Length")
                if content_length and expected_size is not None:
                    if int(content_length) != expected_size:
                        raise RuntimeError(
                            f"Content-Length mismatch for {url}: "
                            f"{content_length} != {expected_size}"
                        )
                with partial.open("xb") as output:
                    while True:
                        chunk = response.read(1024 * 1024)
                        if not chunk:
                            break
                        written += len(chunk)
                        if expected_size:
                            current_bucket = written // (32 * 1024 * 1024)
                            if current_bucket > progress_bucket:
                                progress_bucket = current_bucket
                                ratio = min(1.0, written / expected_size)
                                width = 24
                                filled = int(width * ratio)
                                bar = "#" * filled + "-" * (width - filled)
                                print(
                                    f"DOWNLOAD_PROGRESS: {destination.name} "
                                    f"[{bar}] {ratio * 100:5.1f}% "
                                    f"({written}/{expected_size})",
                                    flush=True,
                                )
                        if expected_size is not None and written > expected_size:
                            raise RuntimeError(f"download exceeded pinned byte size: {url}")
                        digest.update(chunk)
                        output.write(chunk)
            if expected_size is not None and written != expected_size:
                raise RuntimeError(
                    f"download size mismatch for {url}: {written} != {expected_size}"
                )
            actual_sha = digest.hexdigest()
            if expected_sha256 is not None and actual_sha != expected_sha256:
                raise RuntimeError(
                    f"SHA-256 mismatch for {url}: {actual_sha} != {expected_sha256}"
                )
            partial.replace(destination)
            print(f"DOWNLOAD_VERIFIED: {destination.name} bytes={written} sha256={actual_sha}")
            return
        except (
            urllib.error.URLError, TimeoutError, OSError, RuntimeError, ValueError
        ) as exc:
            last_error = exc
            if partial.exists():
                partial.unlink()
            if attempt == 5:
                break
            delay = min(2 ** attempt, 30)
            print(f"DOWNLOAD_RETRY: attempt={attempt} delay_seconds={delay} reason={exc}")
            time.sleep(delay)
    raise RuntimeError(f"failed to download and verify {url}: {last_error}")

def _normalized_member(relative: PurePosixPath, package: dict[str, Any]) -> PurePosixPath:
    parts = relative.parts
    package_name = str(package["name"])
    archive_root = f"{package_name}-windows-x86_64-{package['version']}-archive"
    if parts and parts[0] in (package_name, archive_root):
        parts = parts[1:]
    return PurePosixPath(*parts) if parts else PurePosixPath(".")

def _extract_checked(archive: Path, destination: Path, package: dict[str, Any]) -> None:
    with zipfile.ZipFile(archive) as zipped:
        corrupt = zipped.testzip()
        if corrupt is not None:
            raise RuntimeError(f"ZIP CRC check failed: {archive.name}: {corrupt}")
        for info in zipped.infolist():
            relative = _normalized_member(safe_member(info), package)
            if relative == PurePosixPath("."):
                continue
            if relative.name.casefold() in ("nvcc.exe", "nvcuda.dll"):
                raise RuntimeError(
                    f"compiler/driver binary is forbidden in runtime redist: {relative}"
                )
            if destination.is_symlink():
                raise RuntimeError(
                    f"extraction root must not be a symlink: {destination}"
                )
            destination_root = destination.resolve(strict=True)
            if not destination_root.is_dir():
                raise RuntimeError(
                    f"extraction root is not a directory: {destination_root}"
                )
            target = destination_root.joinpath(*relative.parts)
            parent = target.parent
            while parent != destination_root:
                if parent.is_symlink():
                    raise RuntimeError(
                        f"symlink found in extraction path: {parent}"
                    )
                parent = parent.parent
            if target.is_symlink():
                raise RuntimeError(f"unsafe existing runtime collision: {target}")
            if info.is_dir():
                if target.exists() and not target.is_dir():
                    raise RuntimeError(
                        f"unsafe existing runtime collision: {target}"
                    )
                target.mkdir(parents=True, exist_ok=True)
                continue
            if target.exists():
                if not target.is_file():
                    raise RuntimeError(f"unsafe existing runtime collision: {target}")
                incoming = hashlib.sha256()
                with zipped.open(info) as source:
                    for chunk in iter(lambda: source.read(1024 * 1024), b""):
                        incoming.update(chunk)
                if incoming.hexdigest() != sha256_file(target):
                    raise RuntimeError(f"conflicting component archive file: {target}")
                continue
            # Create missing parents only after the in-root symlink check.
            target.parent.mkdir(parents=True, exist_ok=True)
            # Recheck every created/resolved component before writing bytes.
            parent = target.parent
            while parent != destination_root:
                if parent.is_symlink():
                    raise RuntimeError(
                        f"symlink found in extraction path: {parent}"
                    )
                parent = parent.parent
            with zipped.open(info) as source, target.open("xb") as output:
                shutil.copyfileobj(source, output, 1024 * 1024)
            if info.file_size != target.stat().st_size:
                raise RuntimeError(f"extracted file size mismatch: {target}")

def _read_pe_machine(path: Path) -> int:
    with path.open("rb") as stream:
        header = stream.read(64)
        if len(header) < 64 or header[:2] != b"MZ":
            raise RuntimeError(f"invalid PE/DOS header: {path}")
        offset = struct.unpack_from("<I", header, 0x3C)[0]
        if offset > path.stat().st_size - 6:
            raise RuntimeError(f"PE header offset is outside file: {path}")
        stream.seek(offset)
        if stream.read(4) != b"PE\x00\x00":
            raise RuntimeError(f"invalid PE signature: {path}")
        machine = stream.read(2)
        if len(machine) != 2:
            raise RuntimeError(f"truncated PE machine field: {path}")
        return struct.unpack("<H", machine)[0]

def _stage_license(package: dict[str, Any], destination: Path) -> str:
    name = str(package["name"])
    url = BASE_URL + name + "/LICENSE.txt"
    license_file = destination.parent / "license-downloads" / f"{name}-LICENSE.txt"
    _download(url, license_file)
    contents = license_file.read_bytes()
    if len(contents) < 1000 or b"NVIDIA Software License Agreement" not in contents:
        raise RuntimeError(f"official NVIDIA license payload is invalid: {url}")
    staged = destination / "docs" / name / "LICENSE.txt"
    staged.parent.mkdir(parents=True, exist_ok=True)
    if staged.exists():
        if staged.is_symlink() or staged.read_bytes() != contents:
            raise RuntimeError(f"conflicting license file: {staged}")
    else:
        staged.write_bytes(contents)
    print(f"LICENSE_STAGED: {staged.relative_to(destination).as_posix()}")
    return staged.relative_to(destination).as_posix()

def stage(destination: Path, expected_manifest_sha256: str) -> dict[str, Any]:
    verify_manifest_identity(expected_manifest_sha256)
    if destination.exists() or destination.is_symlink():
        raise RuntimeError(f"refusing to overwrite existing CUDA staging directory: {destination}")
    destination.mkdir(parents=True, exist_ok=False)
    download_root = destination.parent / "cuda-redist-downloads"
    download_root.mkdir(parents=True, exist_ok=True)

    package_records = []
    licenses = []
    for package in PACKAGES:
        archive_name = Path(str(package["relative_path"])).name
        archive = download_root / archive_name
        url = BASE_URL + str(package["relative_path"])
        _download(
            url,
            archive,
            expected_size=int(package["size_bytes"]),
            expected_sha256=str(package["sha256"]),
        )
        _extract_checked(archive, destination, package)
        package_records.append({
            "name": package["name"],
            "version": package["version"],
            "relative_path": package["relative_path"],
            "size_bytes": package["size_bytes"],
            "sha256": package["sha256"],
        })
        licenses.append(_stage_license(package, destination))

    cuda_bin = destination / "bin"
    if not cuda_bin.is_dir():
        raise RuntimeError(f"verified CUDA runtime archives did not provide {cuda_bin}")

    verified_dlls: dict[str, list[dict[str, Any]]] = {}
    for pattern in REQUIRED_DLL_PATTERNS:
        matches = sorted(cuda_bin.rglob(pattern), key=lambda item: str(item).casefold())
        if not matches:
            raise RuntimeError(f"required native x64 runtime DLL family is absent: {pattern}")
        family = []
        for dll in matches:
            if dll.is_symlink() or not dll.is_file():
                raise RuntimeError(f"runtime DLL is not a regular file: {dll}")
            machine = _read_pe_machine(dll)
            if machine != 0x8664:
                raise RuntimeError(
                    f"runtime DLL is not x64 PE: {dll.name}: 0x{machine:04X}"
                )
            family.append({
                "path": dll.relative_to(destination).as_posix(),
                "size_bytes": dll.stat().st_size,
                "sha256": sha256_file(dll),
                "pe_machine": "0x8664",
            })
        verified_dlls[pattern] = family

    forbidden = [
        path for path in destination.rglob("*")
        if path.is_file() and path.name.casefold() in ("nvcc.exe", "nvcuda.dll")
    ]
    if forbidden:
        raise RuntimeError(
            "compiler or NVIDIA driver file was staged: "
            + ", ".join(str(path) for path in forbidden)
        )

    manifest = {
        "schema": "rdt-windows-x86_64-cuda-runtime-redist-v1",
        "redist_manifest_sha256": MANIFEST_SHA256,
        "platform": "windows",
        "architecture": "x64",
        "packages": package_records,
        "licenses": sorted(licenses),
        "verified_dlls": verified_dlls,
        "excluded": ["nvcc.exe", "nvcuda.dll"],
    }
    manifest_path = destination / "cuda-runtime-redist-manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"CUDA_RUNTIME_REDIST_MANIFEST={manifest_path}")
    print(f"CUDA_RUNTIME_REDIST_MANIFEST_SHA256={MANIFEST_SHA256}")
    print(f"CUDA_RUNTIME_REDIST_DLL_FAMILIES={len(verified_dlls)}")
    print("CUDA_RUNTIME_REDIST_PE_MACHINE=0x8664")
    return manifest

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--expected-manifest-sha256", default=MANIFEST_SHA256)
    args = parser.parse_args()
    stage(args.destination, args.expected_manifest_sha256)
    return 0

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        raise SystemExit(f"CUDA x64 redist staging failed: {exc}") from exc
