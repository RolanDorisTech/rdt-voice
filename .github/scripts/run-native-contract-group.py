#!/usr/bin/env python3
"""Run one independently selectable, color-preserving native contract group."""
from __future__ import annotations

import argparse
import os
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]

PYTEST_GROUPS = {
    "windows-component-artifact": (
        "backend/whisper_cpp/tests/test_windows_native_worker_component_artifact.py",
    ),
    "windows-worker-mode": (
        "backend/whisper_cpp/tests/test_windows_worker_component_mode_contract.py",
        "backend/whisper_cpp/tests/test_windows_worker_build_output_contract.py",
        "backend/whisper_cpp/tests/test_windows_backend_bundle_preservation_contract.py",
        "backend/whisper_cpp/tests/test_windows_arm64_cuda_cross_compile_contract.py",
    ),
    "linux-platform-repair": (
        "backend/whisper_cpp/tests/test_platform_validation_workflow_contract.py",
        "backend/whisper_cpp/tests/test_platform_contract_validation_venv.py",
        "backend/whisper_cpp/tests/test_linux_regression_test_dependency_isolation_contract.py",
    ),
    "linux-cache-bundle": (
        "backend/whisper_cpp/tests/test_linux_worker_component_cache_contract.py",
        "backend/whisper_cpp/tests/test_native_backend_bundle_artifact.py",
    ),
    "runner-contract": (
        "backend/whisper_cpp/tests/test_native_contract_group_runner_contract.py",
    ),
}

WORKFLOWS = (
    ".github/workflows/windows-x64-installer.yml",
    ".github/workflows/windows-arm64-installer.yml",
    ".github/workflows/linux-native-qualification.yml",
    ".github/workflows/platform-contracts.yml",
)


def pytest_executable() -> str:
    configured = os.environ.get("PYTEST_BIN")
    if configured:
        return configured
    local = pathlib.Path.home() / ".local/bin/pytest"
    return str(local) if local.is_file() else "pytest"


def python_executable() -> str:
    return os.environ.get("PYTHON_BIN") or sys.executable


def group_names() -> tuple[str, ...]:
    return tuple((*PYTEST_GROUPS, "workflow-yaml", "python-syntax", "actionlint"))


def command_for(group: str) -> list[str]:
    if group in PYTEST_GROUPS:
        paths = PYTEST_GROUPS[group]
        missing = [name for name in paths if not (ROOT / name).is_file()]
        if missing:
            raise SystemExit(
                f"contract group {group!r} is missing test files: {', '.join(missing)}"
            )
        return [pytest_executable(), "--color=yes", *paths]

    if group == "workflow-yaml":
        missing = [name for name in WORKFLOWS if not (ROOT / name).is_file()]
        if missing:
            raise SystemExit("workflow YAML files are missing: " + ", ".join(missing))
        code = (
            "from pathlib import Path; import yaml; "
            f"names={WORKFLOWS!r}; "
            "[yaml.safe_load(Path(name).read_text(encoding='utf-8')) for name in names]; "
            "[print('PASS: '+name) for name in names]"
        )
        return [python_executable(), "-c", code]

    if group == "python-syntax":
        paths = (
            "rdt_connect/scripts/windows_native_worker_component_artifact.py",
            "backend/whisper_cpp/tests/test_windows_native_worker_component_artifact.py",
            ".github/scripts/run-native-contract-group.py",
            "backend/whisper_cpp/tests/test_native_contract_group_runner_contract.py",
        )
        missing = [name for name in paths if not (ROOT / name).is_file()]
        if missing:
            raise SystemExit("Python syntax-check files are missing: " + ", ".join(missing))
        return [python_executable(), "-m", "py_compile", *paths]

    if group == "actionlint":
        executable = shutil.which("actionlint")
        if not executable:
            raise SystemExit("actionlint is not installed or is not on PATH")
        return [executable, *WORKFLOWS]

    raise SystemExit(f"unknown contract group: {group}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("group", nargs="?", choices=group_names())
    parser.add_argument("--list", action="store_true", dest="list_groups")
    args = parser.parse_args()

    if args.list_groups:
        for name in group_names():
            print(name)
        return 0
    if not args.group:
        parser.error("choose one group or use --list")

    argv = command_for(args.group)
    print(f"=== CONTRACT GROUP: {args.group} ===", flush=True)
    print("COMMAND: " + " ".join(argv), flush=True)
    # Inherit stdout/stderr directly. Do not capture, filter, pipe or truncate.
    result = subprocess.run(argv, cwd=ROOT, check=False)
    if result.returncode:
        print(f"FAILED: {args.group} (exit {result.returncode})", flush=True)
        return result.returncode
    print(f"PASS: {args.group}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
