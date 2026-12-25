from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any


PE_SUFFIXES = {".exe", ".dll", ".pyd"}

TARGETS = {
    "arm64": {
        "machine": 0xAA64,
        "architecture": "aarch64",
    },
    "x64": {
        "machine": 0x8664,
        "architecture": "x86_64",
    },
}


def normalize_target(value: str) -> str:
    normalized = value.strip().lower().replace("_", "").replace("-", "")
    aliases = {
        "arm64": "arm64",
        "aarch64": "arm64",
        "x64": "x64",
        "amd64": "x64",
        "x8664": "x64",
    }
    try:
        return aliases[normalized]
    except KeyError as exc:
        raise ValueError(
            f"Unsupported Windows target architecture: {value}"
        ) from exc


def read_pe_header(path: Path) -> dict[str, Any]:
    try:
        size = path.stat().st_size

        with path.open("rb") as stream:
            dos = stream.read(64)

            if len(dos) < 64 or dos[:2] != b"MZ":
                return {
                    "status": "invalid_dos_header",
                    "machine": None,
                    "architecture": None,
                }

            pe_offset = int.from_bytes(dos[0x3C:0x40], "little")

            if pe_offset < 64 or pe_offset + 6 > size:
                return {
                    "status": "invalid_pe_offset",
                    "machine": None,
                    "architecture": None,
                }

            stream.seek(pe_offset)
            header = stream.read(6)

        if len(header) != 6 or header[:4] != b"PE\0\0":
            return {
                "status": "invalid_pe_signature",
                "machine": None,
                "architecture": None,
            }

        machine = int.from_bytes(header[4:6], "little")
        mapping = {
            0x014C: "x86",
            0x01C0: "arm",
            0x01C4: "armv7",
            0x8664: "x86_64",
            0xAA64: "aarch64",
            0xA641: "arm64ec",
        }

        return {
            "status": "recognized",
            "machine": machine,
            "machine_hex": f"0x{machine:04X}",
            "architecture": mapping.get(machine, "unknown"),
        }

    except OSError as exc:
        return {
            "status": "read_error",
            "machine": None,
            "architecture": None,
            "error": str(exc)[:180],
        }


def inspect_tree(root: Path, target_arch: str) -> dict[str, Any]:
    target = normalize_target(target_arch)
    expected = TARGETS[target]
    root = root.resolve(strict=True)

    if not root.is_dir():
        raise ValueError(f"Backend staging root is not a directory: {root}")

    inspected = []
    failures = []

    candidates = sorted(
        (
            path for path in root.rglob("*")
            if path.suffix.lower() in PE_SUFFIXES
        ),
        key=lambda path: path.as_posix().lower(),
    )

    for path in candidates:
        relative = path.relative_to(root).as_posix()

        if path.is_symlink():
            result = {
                "path": relative,
                "status": "symlink_not_allowed",
                "machine": None,
                "architecture": None,
            }
        elif not path.is_file():
            continue
        else:
            result = read_pe_header(path)
            result["path"] = relative

            if result.get("machine") != expected["machine"]:
                if result["status"] == "recognized":
                    result["status"] = "wrong_architecture"

        inspected.append(result)

        if result["status"] != "recognized":
            failures.append(result)

    executable_count = sum(
        1 for row in inspected
        if Path(row["path"]).suffix.lower() == ".exe"
    )

    if not inspected:
        failures.append({
            "path": ".",
            "status": "no_native_pe_files_found",
            "machine": None,
            "architecture": None,
        })
    elif executable_count == 0:
        failures.append({
            "path": ".",
            "status": "no_executable_found",
            "machine": None,
            "architecture": None,
        })

    return {
        "root": str(root),
        "target_arch": target,
        "expected_machine": expected["machine"],
        "expected_machine_hex": f"0x{expected['machine']:04X}",
        "expected_architecture": expected["architecture"],
        "files_scanned": len(inspected),
        "executable_count": executable_count,
        "failure_count": len(failures),
        "failures": failures,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Fail-closed PE architecture validation for a staged Windows backend."
        )
    )
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--target-arch", required=True)
    args = parser.parse_args()

    try:
        result = inspect_tree(args.root, args.target_arch)
    except Exception as exc:
        print(
            f"PE_TREE_CHECK_ERROR={type(exc).__name__}: {str(exc)[:240]}",
            file=sys.stderr,
        )
        return 2

    print(
        f"PE_TREE target={result['target_arch']} "
        f"expected={result['expected_machine_hex']} "
        f"files={result['files_scanned']} "
        f"executables={result['executable_count']} "
        f"failures={result['failure_count']}"
    )

    for row in result["failures"][:25]:
        machine = row.get("machine_hex") or "unavailable"
        architecture = row.get("architecture") or "unresolved"
        print(
            f"PE_TREE_REJECT path={row['path']} "
            f"status={row['status']} "
            f"machine={machine} architecture={architecture}",
            file=sys.stderr,
        )

    if result["failure_count"]:
        print("PE_TREE_RESULT=REJECTED", file=sys.stderr)
        return 1

    print("PE_TREE_RESULT=PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
