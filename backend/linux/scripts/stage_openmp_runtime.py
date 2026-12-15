#!/usr/bin/env python3
"""Stage and verify a target-native, privately packaged GNU OpenMP runtime."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path


ARCHES = {
    "x86_64": ("amd64", "Advanced Micro Devices X86-64"),
    "amd64": ("amd64", "Advanced Micro Devices X86-64"),
    "aarch64": ("arm64", "AArch64"),
    "arm64": ("arm64", "AArch64"),
}
SONAME = "libgomp.so.1"
MANIFEST_NAME = "openmp-runtime-manifest.json"
NOTICE_RELATIVE_PATH = Path("openmp") / "libgomp1-copyright"
NOTICE_HEADING = "## OpenMP runtime (libgomp1)"


def run_command(argv, *, env=None, allow_failure=False):
    result = subprocess.run(
        [str(value) for value in argv],
        check=False,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    if result.returncode and not allow_failure:
        detail = (result.stderr or result.stdout).strip()
        raise RuntimeError(
            f"Command failed ({result.returncode}): {' '.join(map(str, argv))}"
            + (f"\n{detail}" if detail else "")
        )
    return result.stdout.strip()


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_elf_machine(readelf_header):
    match = re.search(r"^\s*Machine:\s*(.+?)\s*$", readelf_header, re.MULTILINE)
    if not match:
        raise ValueError("readelf output does not contain an ELF Machine field")
    return match.group(1).strip()


def parse_elf_dynamic(readelf_dynamic):
    needed = set(
        re.findall(
            r"\(NEEDED\).*?\[([^\]]+)\]",
            readelf_dynamic,
        )
    )
    soname_match = re.search(
        r"\(SONAME\).*?\[([^\]]+)\]",
        readelf_dynamic,
    )
    return needed, soname_match.group(1) if soname_match else None


def parse_dpkg_owners(output):
    owners = []
    for line in output.splitlines():
        package, separator, _path = line.strip().partition(": ")
        if separator and package:
            owners.append(package.strip())
    return sorted(set(owners))


def find_runtime_license_file(
    package_files,
    docs_root=Path("/usr/share/doc"),
):
    """Find the libgomp notice, including GCC's shared base-package notice.

    Ubuntu/Debian may place the GCC copyright document in gcc-N-base rather
    than listing it as a file owned directly by libgomp1.
    """
    candidates = [
        Path(line.strip())
        for line in package_files.splitlines()
        if line.strip() and Path(line.strip()).name == "copyright"
    ]
    candidates.extend(sorted(Path(docs_root).glob("gcc-*-base/copyright")))

    seen = set()
    for candidate in candidates:
        try:
            resolved = candidate.resolve(strict=True)
            if resolved in seen:
                continue
            seen.add(resolved)
            if resolved.is_file() and resolved.stat().st_size > 0:
                return resolved
        except OSError:
            continue
    return None


def parse_ldd_resolution(output, soname=SONAME):
    for line in output.splitlines():
        stripped = line.strip()
        if not stripped.startswith(soname):
            continue
        if "=>" not in stripped:
            return None
        target = stripped.split("=>", 1)[1].strip()
        if target == "not found":
            return None
        target = re.sub(r"\s+\(0x[0-9a-fA-F]+\)\s*$", "", target).strip()
        return Path(target) if target else None
    return None


def origin_rpath(stage_root, consumer):
    stage_root = Path(stage_root).resolve()
    consumer = Path(consumer).resolve()
    library_directory = stage_root / "lib"
    relative = os.path.relpath(library_directory, consumer.parent)
    return "$ORIGIN/" + relative.replace(os.sep, "/")


def detect_target_architecture():
    machine = platform.machine().lower()
    if machine not in ARCHES:
        raise RuntimeError(f"Unsupported native Linux machine architecture: {machine}")
    expected_dpkg_arch, expected_elf_machine = ARCHES[machine]
    actual_dpkg_arch = run_command(["dpkg", "--print-architecture"])
    if actual_dpkg_arch != expected_dpkg_arch:
        raise RuntimeError(
            f"Architecture mismatch: platform={machine}, "
            f"dpkg={actual_dpkg_arch}, expected={expected_dpkg_arch}"
        )
    return actual_dpkg_arch, expected_elf_machine


def readelf_header(path):
    return run_command(["readelf", "-h", path])


def readelf_dynamic(path):
    return run_command(["readelf", "-d", path])


def is_elf(path):
    try:
        with Path(path).open("rb") as stream:
            return stream.read(4) == b"\x7fELF"
    except OSError:
        return False


def _candidate_runtime_paths():
    candidates = []

    ldconfig = shutil.which("ldconfig")
    if ldconfig:
        listing = run_command([ldconfig, "-p"], allow_failure=True)
        for line in listing.splitlines():
            if SONAME in line and "=>" in line:
                candidates.append(line.split("=>", 1)[1].strip())

    gcc = shutil.which("gcc")
    if gcc:
        reported = run_command(
            [gcc, "-print-file-name=" + SONAME],
            allow_failure=True,
        )
        if reported and reported != SONAME:
            candidates.append(reported)

    package_files = run_command(
        ["dpkg-query", "-L", "libgomp1"],
        allow_failure=True,
    )
    for line in package_files.splitlines():
        candidate = Path(line.strip())
        if candidate.name == SONAME:
            candidates.append(str(candidate))

    result = []
    seen = set()
    for value in candidates:
        path = Path(value)
        if not path.is_file():
            continue
        resolved = path.resolve()
        if resolved not in seen:
            result.append((path, resolved))
            seen.add(resolved)
    return result


def locate_target_runtime(expected_dpkg_arch, expected_elf_machine):
    for candidate, resolved in _candidate_runtime_paths():
        owner_output = run_command(
            ["dpkg-query", "-S", str(candidate)],
            allow_failure=True,
        )
        if resolved != candidate:
            owner_output += "\n" + run_command(
                ["dpkg-query", "-S", str(resolved)],
                allow_failure=True,
            )
        owners = parse_dpkg_owners(owner_output)
        valid_owners = [
            owner
            for owner in owners
            if owner.split(":", 1)[0] == "libgomp1"
            and (":" not in owner or owner.split(":", 1)[1] == expected_dpkg_arch)
        ]
        if not valid_owners:
            continue

        machine = parse_elf_machine(readelf_header(resolved))
        needed, soname = parse_elf_dynamic(readelf_dynamic(resolved))
        if machine != expected_elf_machine or soname != SONAME:
            continue

        package = sorted(valid_owners)[0]
        package_version = run_command(
            ["dpkg-query", "-W", "-f=${Version}", "libgomp1"]
        )
        package_files = run_command(
            ["dpkg-query", "-L", package.split(":", 1)[0]]
        )
        license_path = find_runtime_license_file(package_files)
        if license_path is None:
            raise RuntimeError(
                "The target-native libgomp1 package and installed GCC base "
                "packages have no readable copyright file"
            )

        return resolved, package, package_version, license_path

    raise RuntimeError(
        f"No target-native {expected_dpkg_arch} libgomp1 runtime with "
        "matching ELF machine, SONAME and dpkg ownership was found"
    )


def _atomic_json(path, value):
    path = Path(path)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(value, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    temporary.replace(path)


def update_notice_index(notices_root, license_source, package, package_version):
    notices_root = Path(notices_root)
    manifest_path = notices_root / "NOTICE-MANIFEST.json"
    build_notices_path = notices_root / "BUILD-NOTICES.md"
    if not manifest_path.is_file() or not build_notices_path.is_file():
        raise RuntimeError(
            "The existing third-party notice collector output is missing; "
            "run the collector before staging OpenMP"
        )

    notice_path = notices_root / NOTICE_RELATIVE_PATH
    notice_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(license_source, notice_path)

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    files = manifest.get("files")
    if not isinstance(files, list):
        raise RuntimeError("NOTICE-MANIFEST.json has no supported files array")

    relative_name = NOTICE_RELATIVE_PATH.as_posix()
    files = [
        record
        for record in files
        if not isinstance(record, dict) or record.get("path") != relative_name
    ]
    files.append(
        {
            "path": relative_name,
            "size_bytes": notice_path.stat().st_size,
            "sha256": sha256_file(notice_path),
        }
    )
    manifest["files"] = sorted(files, key=lambda record: record.get("path", ""))
    manifest["notice_file_count"] = len(manifest["files"])
    _atomic_json(manifest_path, manifest)

    build_notices = build_notices_path.read_text(encoding="utf-8")
    if NOTICE_HEADING not in build_notices:
        section = (
            f"{NOTICE_HEADING}\n\n"
            f"The privately packaged GNU OpenMP runtime is sourced from the "
            f"target-native Debian package `{package}` ({package_version}). "
            f"Its copyright and license text is included at "
            f"`{relative_name}`.\n"
        )
        build_notices_path.write_text(
            build_notices.rstrip() + "\n\n" + section,
            encoding="utf-8",
            newline="\n",
        )

    return notice_path, sha256_file(notice_path)


def _direct_consumers(stage_root):
    consumers = []
    for path in sorted(Path(stage_root).rglob("*")):
        if not path.is_file() or path.is_symlink() or not is_elf(path):
            continue
        try:
            needed, _soname = parse_elf_dynamic(readelf_dynamic(path))
        except RuntimeError:
            continue
        if SONAME in needed:
            consumers.append(path)
    return consumers


def _clean_loader_environment():
    environment = os.environ.copy()
    environment.pop("LD_LIBRARY_PATH", None)
    environment.pop("LD_PRELOAD", None)
    return environment


def _verify_consumer(stage_root, consumer, private_library):
    expected_rpath = origin_rpath(stage_root, consumer)
    actual_rpath = run_command(["patchelf", "--print-rpath", consumer])
    if expected_rpath not in actual_rpath.split(":"):
        raise RuntimeError(
            f"{consumer}: expected private loader path {expected_rpath!r}; "
            f"got {actual_rpath!r}"
        )

    needed, _soname = parse_elf_dynamic(readelf_dynamic(consumer))
    if SONAME not in needed:
        raise RuntimeError(f"{consumer}: no direct {SONAME} dependency remains")

    output = run_command(
        ["ldd", consumer],
        env=_clean_loader_environment(),
    )
    resolved = parse_ldd_resolution(output)
    if resolved is None or resolved.resolve() != Path(private_library).resolve():
        raise RuntimeError(
            f"{consumer}: {SONAME} did not resolve to the bundled runtime "
            f"{private_library}\n{output}"
        )


def verify_runtime(stage_root, notices_root):
    stage_root = Path(stage_root).resolve()
    notices_root = Path(notices_root).resolve()
    manifest_path = stage_root / MANIFEST_NAME
    if not manifest_path.is_file():
        raise RuntimeError(f"Missing OpenMP runtime manifest: {manifest_path}")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schema") != "rdt-linux-openmp-runtime-v1":
        raise RuntimeError("Unsupported OpenMP runtime manifest schema")

    architecture, elf_machine = detect_target_architecture()
    if manifest.get("architecture") != architecture:
        raise RuntimeError(
            f"Manifest architecture mismatch: {manifest.get('architecture')} != {architecture}"
        )
    if manifest.get("elf_machine") != elf_machine:
        raise RuntimeError("Manifest ELF machine does not match the native target")

    relative_library = Path(manifest.get("library_path", ""))
    if relative_library.is_absolute() or ".." in relative_library.parts:
        raise RuntimeError("Unsafe OpenMP library path in manifest")
    private_library = stage_root / relative_library
    if not private_library.is_file() or private_library.is_symlink():
        raise RuntimeError("Private libgomp runtime is missing or is a symlink")
    if sha256_file(private_library) != manifest.get("library_sha256"):
        raise RuntimeError("Private libgomp runtime SHA-256 mismatch")
    if parse_elf_machine(readelf_header(private_library)) != elf_machine:
        raise RuntimeError("Private libgomp ELF machine mismatch")
    _needed, soname = parse_elf_dynamic(readelf_dynamic(private_library))
    if soname != SONAME:
        raise RuntimeError(f"Private libgomp SONAME mismatch: {soname!r}")

    notice_relative = Path(manifest.get("notice_path", ""))
    if notice_relative.is_absolute() or ".." in notice_relative.parts:
        raise RuntimeError("Unsafe OpenMP notice path in manifest")
    notice_path = notices_root / notice_relative
    if not notice_path.is_file():
        raise RuntimeError("OpenMP license/notice file is missing")
    if sha256_file(notice_path) != manifest.get("notice_sha256"):
        raise RuntimeError("OpenMP license/notice SHA-256 mismatch")

    consumers = manifest.get("consumers")
    if not isinstance(consumers, list) or not consumers:
        raise RuntimeError("OpenMP manifest has no verified ELF consumers")
    for record in consumers:
        if not isinstance(record, dict):
            raise RuntimeError("Invalid OpenMP consumer record")
        relative_consumer = Path(record.get("path", ""))
        if relative_consumer.is_absolute() or ".." in relative_consumer.parts:
            raise RuntimeError("Unsafe OpenMP consumer path in manifest")
        consumer = stage_root / relative_consumer
        if not consumer.is_file():
            raise RuntimeError(f"OpenMP consumer is missing: {relative_consumer}")
        _verify_consumer(stage_root, consumer, private_library)

    return manifest


def stage_runtime(stage_root, notices_root):
    stage_root = Path(stage_root).resolve()
    notices_root = Path(notices_root).resolve()
    if not stage_root.is_dir():
        raise RuntimeError(f"Backend staging root does not exist: {stage_root}")
    if not shutil.which("patchelf"):
        raise RuntimeError("patchelf is required to add the private OpenMP loader path")

    architecture, elf_machine = detect_target_architecture()
    source, package, package_version, license_source = locate_target_runtime(
        architecture,
        elf_machine,
    )
    consumers = _direct_consumers(stage_root)
    if not consumers:
        raise RuntimeError(
            f"No staged ELF consumer directly needs {SONAME}; refusing to "
            "claim that OpenMP runtime closure was repaired"
        )

    private_library = stage_root / "lib" / SONAME
    private_library.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, private_library)

    consumer_records = []
    for consumer in consumers:
        wanted_rpath = origin_rpath(stage_root, consumer)
        current_rpath = run_command(
            ["patchelf", "--print-rpath", consumer],
            allow_failure=True,
        )
        if wanted_rpath not in current_rpath.split(":"):
            run_command(["patchelf", "--add-rpath", wanted_rpath, consumer])
        consumer_records.append(
            {
                "path": consumer.relative_to(stage_root).as_posix(),
                "rpath": wanted_rpath,
            }
        )

    notice_path, notice_sha256 = update_notice_index(
        notices_root,
        license_source,
        package,
        package_version,
    )
    manifest = {
        "schema": "rdt-linux-openmp-runtime-v1",
        "architecture": architecture,
        "elf_machine": elf_machine,
        "source_package": package,
        "source_package_version": package_version,
        "source_library_path": str(source),
        "soname": SONAME,
        "library_path": "lib/" + SONAME,
        "library_sha256": sha256_file(private_library),
        "notice_path": NOTICE_RELATIVE_PATH.as_posix(),
        "notice_sha256": notice_sha256,
        "consumers": consumer_records,
    }
    _atomic_json(stage_root / MANIFEST_NAME, manifest)
    verify_runtime(stage_root, notices_root)
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="operation", required=True)
    for operation in ("stage", "verify"):
        subparser = subparsers.add_parser(operation)
        subparser.add_argument("--stage-root", required=True, type=Path)
        subparser.add_argument("--notices-root", required=True, type=Path)
    args = parser.parse_args(argv)

    try:
        if args.operation == "stage":
            manifest = stage_runtime(args.stage_root, args.notices_root)
            print(
                "OPENMP_STAGE=PASS "
                f"ARCH={manifest['architecture']} "
                f"CONSUMERS={len(manifest['consumers'])} "
                f"SHA256={manifest['library_sha256']}"
            )
        else:
            manifest = verify_runtime(args.stage_root, args.notices_root)
            print(
                "OPENMP_VERIFY=PASS "
                f"ARCH={manifest['architecture']} "
                f"CONSUMERS={len(manifest['consumers'])} "
                f"SHA256={manifest['library_sha256']}"
            )
    except (OSError, RuntimeError, ValueError, json.JSONDecodeError) as error:
        print(f"OPENMP_{args.operation.upper()}=FAIL: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
