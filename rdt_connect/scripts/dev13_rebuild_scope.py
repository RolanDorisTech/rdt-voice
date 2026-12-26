#!/usr/bin/env python3
"""Classify RDT Connect Dev13 source deltas into native rebuild requirements.

This is deliberately a planning tool. It never starts a build or changes artifacts.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import native_backend_bundle_artifact as backend_bundle_artifact

ROOT = Path(__file__).resolve().parents[2]
ALL_TARGETS = (
    "windows-arm64",
    "windows-x64",
    "linux-arm64",
    "linux-x64",
)
WINDOWS_TARGETS = ("windows-arm64", "windows-x64")
LINUX_TARGETS = ("linux-arm64", "linux-x64")

BACKEND_SERVER_TARGETS = {
    "backend/windows/server.py": WINDOWS_TARGETS,
    "backend/linux/server.py": LINUX_TARGETS,
}

VOICE_PREFIXES = (
    "rdt_connect/vendor/rdt-voice-",
    "rdt_connect/vendor/rdt-offline-runtime/",
    "rdt_connect/src-tauri/resources/rdt_voice_web/",
    "rdt_connect/src-tauri/resources/third_party_notices/rdt-offline-runtime/",
)

VOICE_FILES = {
    "rdt_connect/src-tauri/resources/rdt_voice_web_manifest.json",
    "rdt_connect/scripts/generate-embedded-rdt-voice.py",
    "rdt_connect/scripts/prepare-offline-runtime.py",
    "rdt_connect/scripts/verify-alpha-r82-staging.py",
    "rdt_connect/scripts/check-embedded-rdt-voice.mjs",
    "rdt_connect/scripts/prepare-embedded-rdt-voice.mjs",
}

WORKER_PREFIXES = (
    "backend/whisper_cpp/worker/",
)

WORKER_FILES = {
    "backend/whisper_cpp/engine-pins.json",
}

# Native worker build recipes are inputs too. A change to the C++ source tree
# is not the only reason an existing worker binary becomes ineligible.
WORKER_BUILD_TARGETS = {'backend/whisper_cpp/scripts/build-linux-worker.sh': ('linux-arm64', 'linux-x64'),
 'backend/whisper_cpp/scripts/verify_engine_checkout.py': ('windows-arm64',
                                                           'windows-x64',
                                                           'linux-arm64',
                                                           'linux-x64'),
 '.github/scripts/prepare-linux-worker-component.sh': ('linux-arm64', 'linux-x64'),
 '.github/scripts/build-windows-arm64-cuda-worker.ps1': ('windows-arm64',),
 '.github/scripts/prepare-windows-arm64-cuda-worker-inputs.ps1': ('windows-arm64',),
 '.github/workflows/actions.lock': ('windows-arm64',),
 '.github/scripts/fetch-pinned-whisper-source.ps1': ('windows-arm64', 'windows-x64'),
 'rdt_connect/scripts/cuda_architecture_policy.py': ('windows-arm64',)}

BUNDLE_TARGET_SPECS = {
    "windows-arm64": ("windows", "ARM64"),
    "windows-x64": ("windows", "x64"),
    "linux-arm64": ("linux", "ARM64"),
    "linux-x64": ("linux", "x64"),
}
BUNDLE_SOURCE_PATHS = {
    target: tuple(backend_bundle_artifact.source_paths_for_target(*spec))
    for target, spec in BUNDLE_TARGET_SPECS.items()
}

NATIVE_TAURI_PREFIXES = (
    "rdt_connect/src-tauri/src/",
)

NATIVE_TAURI_FILES = {
    "rdt_connect/src-tauri/build.rs",
    "rdt_connect/src-tauri/Cargo.toml",
    "rdt_connect/src-tauri/Cargo.lock",
}

FRONTEND_PREFIXES = (
    "rdt_connect/src/",
)

FRONTEND_FILES = {
    "rdt_connect/index.html",
    "rdt_connect/package.json",
    "rdt_connect/package-lock.json",
}

TAURI_CONFIG_PREFIX = "rdt_connect/src-tauri/tauri."
TAURI_CONFIG_SUFFIX = ".conf.json"


def normalize_path(value: str) -> str:
    return value.replace("\\", "/").removeprefix("./").strip()


def ordered(values: set[str]) -> list[str]:
    return [target for target in ALL_TARGETS if target in values]


def starts_with_any(path: str, prefixes: tuple[str, ...]) -> bool:
    return any(path.startswith(prefix) for prefix in prefixes)


def path_matches_input(path: str, source_input: str) -> bool:
    """Match an exact file input or any tracked file beneath a directory input."""
    return path == source_input or path.startswith(source_input.rstrip("/") + "/")


def classify_paths(paths: set[str] | list[str] | tuple[str, ...]) -> dict[str, Any]:
    normalized = {normalize_path(path) for path in paths if str(path).strip()}

    backend_bundle_targets: set[str] = set()
    embedded_voice_resource_targets: set[str] = set()
    native_worker_component_targets: set[str] = set()
    tauri_native_compile_targets: set[str] = set()
    frontend_build_targets: set[str] = set()
    tauri_package_config_targets: set[str] = set()

    matched = {
        "backend_server": [],
        "backend_bundle_inputs": [],
        "embedded_voice": [],
        "native_worker": [],
        "native_worker_build_recipe": [],
        "tauri_native": [],
        "frontend": [],
        "tauri_package_config": [],
    }

    for path in sorted(normalized):
        if path in BACKEND_SERVER_TARGETS:
            backend_bundle_targets.update(BACKEND_SERVER_TARGETS[path])
            matched["backend_server"].append(path)

        for target, source_inputs in BUNDLE_SOURCE_PATHS.items():
            if any(path_matches_input(path, source_input) for source_input in source_inputs):
                backend_bundle_targets.add(target)
                matched["backend_bundle_inputs"].append(path)

        if path in VOICE_FILES or starts_with_any(path, VOICE_PREFIXES):
            embedded_voice_resource_targets.update(ALL_TARGETS)
            matched["embedded_voice"].append(path)

        if path in WORKER_FILES or starts_with_any(path, WORKER_PREFIXES):
            native_worker_component_targets.update(ALL_TARGETS)
            matched["native_worker"].append(path)

        if path in WORKER_BUILD_TARGETS:
            native_worker_component_targets.update(WORKER_BUILD_TARGETS[path])
            matched["native_worker_build_recipe"].append(path)

        if path in NATIVE_TAURI_FILES or starts_with_any(path, NATIVE_TAURI_PREFIXES):
            tauri_native_compile_targets.update(ALL_TARGETS)
            matched["tauri_native"].append(path)

        if path in FRONTEND_FILES or starts_with_any(path, FRONTEND_PREFIXES):
            frontend_build_targets.update(ALL_TARGETS)
            matched["frontend"].append(path)

        if (
            path.startswith(TAURI_CONFIG_PREFIX)
            and path.endswith(TAURI_CONFIG_SUFFIX)
        ):
            tauri_package_config_targets.update(ALL_TARGETS)
            matched["tauri_package_config"].append(path)

    installer_repackage_targets = (
        backend_bundle_targets
        | embedded_voice_resource_targets
        | native_worker_component_targets
        | tauri_native_compile_targets
        | frontend_build_targets
        | tauri_package_config_targets
    )

    return {
        "backend_bundle_targets": ordered(backend_bundle_targets),
        "embedded_voice_resource_targets": ordered(embedded_voice_resource_targets),
        "native_worker_component_targets": ordered(native_worker_component_targets),
        "tauri_native_compile_targets": ordered(tauri_native_compile_targets),
        "frontend_build_targets": ordered(frontend_build_targets),
        "tauri_package_config_targets": ordered(tauri_package_config_targets),
        "installer_repackage_targets": ordered(installer_repackage_targets),
        "requires_backend_bundle_rebuild": bool(backend_bundle_targets),
        "requires_embedded_voice_regeneration": bool(embedded_voice_resource_targets),
        "requires_native_worker_recompile": bool(native_worker_component_targets),
        "requires_tauri_native_compile": bool(tauri_native_compile_targets),
        "matched_paths": matched,
        "unclassified_paths": sorted(
            normalized
            - set(matched["backend_server"])
            - set(matched["embedded_voice"])
            - set(matched["native_worker"])
            - set(matched["tauri_native"])
            - set(matched["frontend"])
            - set(matched["tauri_package_config"])
        ),
    }


def git_names(root: Path, *args: str) -> list[str]:
    result = subprocess.run(
        ["/usr/bin/git", "-C", str(root), *args],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode:
        message = (result.stderr or result.stdout).strip()
        raise RuntimeError(f"git {' '.join(args)} failed: {message[:500]}")
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def current_worktree_paths(root: Path) -> set[str]:
    paths = set(git_names(root, "diff", "--name-only", "HEAD"))
    paths.update(git_names(root, "ls-files", "--others", "--exclude-standard"))
    return paths


def commit_exists(root: Path, sha: str) -> bool:
    result = subprocess.run(
        ["/usr/bin/git", "-C", str(root), "cat-file", "-e", f"{sha}^{{commit}}"],
        check=False,
        capture_output=True,
        text=True,
    )
    return result.returncode == 0


def resolve_producer_sha(run, artifacts):
    """Resolve one producer commit SHA, failing closed on conflicting evidence."""
    candidates = []

    if isinstance(run, dict):
        value = run.get("head_sha")
        if (
            isinstance(value, str)
            and len(value) == 40
            and all(character in "0123456789abcdefABCDEF" for character in value)
        ):
            candidates.append(value.lower())

    for artifact in artifacts or []:
        if not isinstance(artifact, dict):
            continue
        value = artifact.get("workflow_run_head_sha")
        if (
            isinstance(value, str)
            and len(value) == 40
            and all(character in "0123456789abcdefABCDEF" for character in value)
        ):
            candidates.append(value.lower())

    unique = set(candidates)
    if len(unique) != 1:
        return None
    return next(iter(unique))


def source_delta_paths(root: Path, producer_sha: str) -> list[str]:
    return git_names(root, "diff", "--name-only", producer_sha, "HEAD")


def inspect_build_helpers(root: Path) -> dict[str, list[str]]:
    candidates = (
        "rdt_connect/scripts/native_backend_bundle_artifact.py",
        "rdt_connect/scripts/windows_native_worker_component_artifact.py",
        "rdt_connect/scripts/windows_arm64_cuda_worker_artifact.py",
        "rdt_connect/scripts/prepare-windows-bundle.ps1",
        "rdt_connect/scripts/prepare-linux-bundle.sh",
        "rdt_connect/scripts/prepare-linux-worker.sh",
    )
    interesting = (
        "fingerprint", "input", "server.py", "backend/",
        "worker/", "pyinstaller", "bundle-path", "bundle_path",
        "rdt_voice_web", "resources",
    )
    output: dict[str, list[str]] = {}

    for relative in candidates:
        path = root / relative
        if not path.is_file():
            continue
        selected = []
        for number, line in enumerate(
            path.read_text(encoding="utf-8", errors="replace").splitlines(), 1
        ):
            if any(token in line.lower() for token in interesting):
                selected.append(f"{number}: {line.strip()[:220]}")
                if len(selected) >= 14:
                    break
        output[relative] = selected

    return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--producer-report",
        default=str(
            Path.home()
            / "archive/rdt/rdt-archive/rdt-connect-wl/reuse-inventory/"
            / "live-native-artifact-metadata-20261225T191215Z.json"
        ),
    )
    parser.add_argument(
        "--output",
        default=str(
            Path.home()
            / "archive/rdt/rdt-archive/rdt-connect-wl/reuse-inventory/"
            / f"dev13-rebuild-scope-{dt.datetime.now(dt.timezone.utc):%Y%m%dT%H%M%SZ}.json"
        ),
    )
    args = parser.parse_args()

    root = ROOT
    producer_report_path = Path(args.producer_report)
    if not producer_report_path.is_file():
        raise RuntimeError(f"producer metadata report not found: {producer_report_path}")

    producer_report = json.loads(
        producer_report_path.read_text(encoding="utf-8")
    )
    runs = producer_report.get("runs")
    if not isinstance(runs, list):
        raise RuntimeError("producer metadata report has no runs array")

    current_head = git_names(root, "rev-parse", "HEAD")[0]
    worktree_paths = current_worktree_paths(root)
    worktree_plan = classify_paths(worktree_paths)

    report: dict[str, Any] = {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "repository_root": str(root),
        "head": current_head,
        "producer_report": str(producer_report_path),
        "scope_note": (
            "Path-based source delta planning only. Exact artifact helper input "
            "fingerprints and per-platform package manifests remain authoritative."
        ),
        "current_worktree": {
            "changed_path_count": len(worktree_paths),
            "paths": sorted(worktree_paths),
            "plan": worktree_plan,
        },
        "producer_comparisons": [],
        "build_helper_source_evidence": inspect_build_helpers(root),
        "warnings": [],
    }

    for run_entry in runs:
        run = run_entry.get("run") or {}
        producer_sha = resolve_producer_sha(run, run_entry.get("artifacts") or [])
        run_id = str(run_entry.get("run_id", ""))

        if not isinstance(producer_sha, str) or len(producer_sha) != 40:
            report["warnings"].append(
                f"Run {run_id}: producer SHA missing or malformed."
            )
            continue

        comparison: dict[str, Any] = {
            "run_id": run_id,
            "label": run_entry.get("label"),
            "producer_sha": producer_sha,
            "status": run.get("status"),
            "conclusion": run.get("conclusion"),
            "producer_commit_available_locally": commit_exists(root, producer_sha),
            "artifact_labels": [
                artifact.get("label")
                for artifact in (run_entry.get("artifacts") or [])
            ],
        }

        if not comparison["producer_commit_available_locally"]:
            comparison["error"] = (
                "Producer commit is not present in the local Git object database; "
                "source delta cannot be computed without fetching."
            )
            report["warnings"].append(
                f"Run {run_id}: producer commit is not locally available."
            )
        else:
            source_paths = set(source_delta_paths(root, producer_sha))
            combined_paths = source_paths | worktree_paths
            comparison["source_delta_path_count"] = len(source_paths)
            comparison["relevant_source_paths"] = sorted(
                path for path in source_paths
                if path in BACKEND_SERVER_TARGETS
                or path in VOICE_FILES
                or path in WORKER_FILES
                or path in NATIVE_TAURI_FILES
                or path in FRONTEND_FILES
                or starts_with_any(path, VOICE_PREFIXES)
                or starts_with_any(path, WORKER_PREFIXES)
                or starts_with_any(path, NATIVE_TAURI_PREFIXES)
                or starts_with_any(path, FRONTEND_PREFIXES)
                or (
                    path.startswith(TAURI_CONFIG_PREFIX)
                    and path.endswith(TAURI_CONFIG_SUFFIX)
                )
            )
            comparison["combined_plan"] = classify_paths(combined_paths)

        report["producer_comparisons"].append(comparison)

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    print("\n========== CURRENT WORKTREE REBUILD PLAN ==========")
    print(f"HEAD: {current_head}")
    print(f"Changed paths: {len(worktree_paths)}")
    print(
        "Backend bundles: "
        + ", ".join(worktree_plan["backend_bundle_targets"] or ["none"])
    )
    print(
        "Embedded Voice resource refresh: "
        + ", ".join(worktree_plan["embedded_voice_resource_targets"] or ["none"])
    )
    print(
        "Native worker rebuilds: "
        + ", ".join(worktree_plan["native_worker_component_targets"] or ["none"])
    )
    print(
        "Tauri native executable compile: "
        + ", ".join(worktree_plan["tauri_native_compile_targets"] or ["none"])
    )
    print(
        "Installer/package refresh: "
        + ", ".join(worktree_plan["installer_repackage_targets"] or ["none"])
    )

    print("\n========== PRODUCER-TO-CURRENT SOURCE COMPARISONS ==========")
    for item in report["producer_comparisons"]:
        print(
            f"\n{item['label']} | run {item['run_id']} | "
            f"producer {item['producer_sha'][:12]}"
        )
        if "error" in item:
            print(f"  BLOCKED: {item['error']}")
            continue

        print(f"  source paths since producer: {item['source_delta_path_count']}")
        for path in item["relevant_source_paths"]:
            print(f"  INPUT-CANDIDATE: {path}")

        plan = item["combined_plan"]
        print(
            "  backend bundles: "
            + ", ".join(plan["backend_bundle_targets"] or ["none"])
        )
        print(
            "  embedded Voice resources: "
            + ", ".join(plan["embedded_voice_resource_targets"] or ["none"])
        )
        print(
            "  native worker rebuilds: "
            + ", ".join(plan["native_worker_component_targets"] or ["none"])
        )
        print(
            "  package refresh: "
            + ", ".join(plan["installer_repackage_targets"] or ["none"])
        )

    print("\n========== HELPER INPUT-SCOPE SOURCE EVIDENCE ==========")
    for relative, lines in report["build_helper_source_evidence"].items():
        print(f"\n{relative}")
        for line in lines:
            print(f"  {line}")

    print("\n========== RESULT ==========")
    print(f"Producer runs compared: {len(report['producer_comparisons'])}")
    print(f"Warnings: {len(report['warnings'])}")
    for warning in report["warnings"]:
        print(f"WARNING: {warning}")
    print(f"Archived report: {output}")
    print(
        "No build, workflow, cache, artifact, or Git mutation was performed. "
        "The plan is not an artifact compatibility approval."
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(2)
