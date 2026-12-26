#!/usr/bin/env python3
"""Compare verified native producers with committed and dirty Dev13 inputs."""

from __future__ import annotations

import argparse
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from dev13_rebuild_scope import classify_paths as classify_dev13_paths

import native_backend_bundle_artifact as backend_bundle_artifact

ALL_TARGETS = (
    "windows-arm64",
    "windows-x64",
    "linux-arm64",
    "linux-x64",
)

PRODUCERS = (
    {
        "label": "Windows ARM64",
        "run_id": "50757707840",
        "sha": "b4ec36d848afb30fb3628a0cf3dbe3be2b4c59ea",
        "targets": ("windows-arm64",),
    },
    {
        "label": "Windows x64",
        "run_id": "50773509771",
        "sha": "44f01ab939838b127ee9333edfb9721b1aef6c8f",
        "targets": ("windows-x64",),
    },
    {
        "label": "Linux ARM64 and x64",
        "run_id": "50294460847",
        "sha": "189c72c0cf225197db3538935df041017607d031",
        "targets": ("linux-arm64", "linux-x64"),
    },
)

VOICE_PREFIXES = (
    "rdt_connect/vendor/rdt-voice-",
    "rdt_connect/vendor/rdt-offline-runtime/",
    "rdt_connect/src-tauri/resources/rdt_voice_web/",
)

WORKER_PREFIXES = (
    "backend/whisper_cpp/worker/",
    "backend/whisper_cpp/bin/",
)

# Include build scripts and source-fetch/validation steps that determine the
# native worker artifact, not only the final C++ source directory.
WORKER_BUILD_TARGETS = {
    "backend/whisper_cpp/scripts/build-linux-worker.sh": ("linux-arm64", "linux-x64"),
    "backend/whisper_cpp/scripts/verify_engine_checkout.py": ALL_TARGETS,
    ".github/scripts/prepare-linux-worker-component.sh": ("linux-arm64", "linux-x64"),
    ".github/scripts/build-windows-arm64-cuda-worker.ps1": ("windows-arm64",),
    ".github/scripts/prepare-windows-arm64-cuda-worker-inputs.ps1": ("windows-arm64",),
    ".github/scripts/fetch-pinned-whisper-source.ps1": ("windows-arm64", "windows-x64"),
    "rdt_connect/scripts/cuda_architecture_policy.py": ("windows-arm64",),
}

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

TAURI_RUST_PREFIXES = (
    "rdt_connect/src-tauri/src/",
    "rdt_connect/src-tauri/capabilities/",
)

TAURI_BUILD_FILES = {
    "rdt_connect/src-tauri/Cargo.toml",
    "rdt_connect/src-tauri/Cargo.lock",
    "rdt_connect/src-tauri/build.rs",
    "rdt_connect/src-tauri/tauri.conf.json",
}

FRONTEND_BUILD_FILES = {
    "rdt_connect/package.json",
    "rdt_connect/package-lock.json",
    "rdt_connect/vite.config.ts",
    "rdt_connect/tsconfig.json",
}

SHARED_BACKEND_INPUTS = {
    "backend/whisper_cpp/engine.py",
    "backend/whisper_cpp/model_registry.py",
}

def starts_with_any(path: str, prefixes: tuple[str, ...]) -> bool:
    return any(path.startswith(prefix) for prefix in prefixes)


def path_matches_input(path: str, source_input: str) -> bool:
    return path == source_input or path.startswith(source_input.rstrip("/") + "/")


def classify_paths(paths) -> dict[str, list[str]]:
    """Return conservative target-specific rebuild requirements."""
    normalized = {
        str(path).replace("\\", "/").removeprefix("./")
        for path in paths
        if isinstance(path, str) and path
    }

    windows_backend = any(
        path.startswith("backend/windows/") for path in normalized
    )
    linux_backend = any(
        path.startswith("backend/linux/") for path in normalized
    )
    shared_backend = bool(normalized & SHARED_BACKEND_INPUTS)

    backend_targets = set()
    if windows_backend or shared_backend:
        backend_targets.update(("windows-arm64", "windows-x64"))
    if linux_backend or shared_backend:
        backend_targets.update(("linux-arm64", "linux-x64"))

    voice_changed = any(
        starts_with_any(path, VOICE_PREFIXES) for path in normalized
    )
    voice_targets = set(ALL_TARGETS) if voice_changed else set()

    # Keep the producer gate aligned with the detailed Dev13 planner.
    # Recipe-only inputs can invalidate one worker architecture without
    # invalidating every native worker component.
    detailed_scope = classify_dev13_paths(normalized)
    worker_changed = any(
        starts_with_any(path, WORKER_PREFIXES) for path in normalized
    ) or "backend/whisper_cpp/engine-pins.json" in normalized
    worker_targets = set(detailed_scope["native_worker_component_targets"])
    if worker_changed:
        worker_targets.update(ALL_TARGETS)
    for path in normalized:
        worker_targets.update(WORKER_BUILD_TARGETS.get(path, ()))

    # Bundle fingerprint inputs can require a fresh backend bundle even when
    # the native worker binary itself does not need recompilation.
    for path in normalized:
        for target, source_inputs in BUNDLE_SOURCE_PATHS.items():
            if any(path_matches_input(path, source_input) for source_input in source_inputs):
                backend_targets.add(target)

    tauri_changed = bool(normalized & TAURI_BUILD_FILES) or any(
        starts_with_any(path, TAURI_RUST_PREFIXES) for path in normalized
    )
    tauri_compile_targets = set(ALL_TARGETS) if tauri_changed else set()

    frontend_changed = bool(normalized & FRONTEND_BUILD_FILES) or any(
        path.startswith("rdt_connect/src/") for path in normalized
    )
    frontend_targets = set(ALL_TARGETS) if frontend_changed else set()

    package_targets = (
        backend_targets
        | voice_targets
        | worker_targets
        | tauri_compile_targets
        | frontend_targets
        | set(detailed_scope["installer_repackage_targets"])
    )

    return {
        "backend_bundle_targets": sorted(backend_targets),
        "embedded_voice_resource_targets": sorted(voice_targets),
        "native_worker_rebuild_targets": sorted(worker_targets),
        "tauri_native_compile_targets": sorted(tauri_compile_targets),
        "frontend_build_targets": sorted(frontend_targets),
        "installer_package_refresh_targets": sorted(package_targets),
    }


def git_output(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["/usr/bin/git", "-C", str(root), *args],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if result.returncode:
        raise RuntimeError(
            f"git {' '.join(args)} failed ({result.returncode}): "
            f"{result.stderr.strip()}"
        )
    return result.stdout


def git_names(root: Path, *args: str) -> set[str]:
    return {
        line.strip()
        for line in git_output(root, *args).splitlines()
        if line.strip()
    }


def verify_commit(root: Path, sha: str) -> None:
    result = subprocess.run(
        ["/usr/bin/git", "-C", str(root), "cat-file", "-e", f"{sha}^{{commit}}"],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if result.returncode:
        raise RuntimeError(
            f"producer commit is unavailable locally: {sha}; "
            "comparison stopped rather than guessing"
        )


def collect_current_dirty_paths(root: Path) -> set[str]:
    paths = set()
    paths |= git_names(root, "diff", "--name-only", "HEAD")
    paths |= git_names(root, "diff", "--cached", "--name-only")
    paths |= git_names(root, "ls-files", "--others", "--exclude-standard")
    return paths


def build_report(root: Path) -> dict:
    dirty_paths = collect_current_dirty_paths(root)
    comparisons = []

    for producer in PRODUCERS:
        sha = producer["sha"]
        verify_commit(root, sha)

        committed_delta = git_names(
            root, "diff", "--name-only", sha, "HEAD"
        )
        combined_paths = committed_delta | dirty_paths
        classification = classify_paths(combined_paths)

        comparisons.append(
            {
                "label": producer["label"],
                "run_id": producer["run_id"],
                "producer_sha": sha,
                "producer_targets": list(producer["targets"]),
                "committed_delta_path_count": len(committed_delta),
                "current_dirty_path_count": len(dirty_paths),
                "combined_input_path_count": len(combined_paths),
                **classification,
            }
        )

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "repository_root": str(root),
        "head": git_output(root, "rev-parse", "HEAD").strip(),
        "dirty_path_count": len(dirty_paths),
        "producer_comparisons": comparisons,
        "scope_note": (
            "Includes committed changes since each producer and all current "
            "tracked, staged, and untracked paths. Worker reuse is only a "
            "rebuild-scope candidate; exact artifact fingerprints and runtime "
            "provenance must still be validated."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parents[2],
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=(
            Path.home()
            / "archive/rdt/rdt-archive/rdt-connect-wl/reuse-inventory/"
            "dev13-producer-rebuild-gate.json"
        ),
    )
    args = parser.parse_args()

    root = args.root.resolve()
    report = build_report(root)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    print("\n========== PRODUCER-AWARE DEV13 REBUILD GATE ==========")
    print(f"HEAD: {report['head'][:12]}")
    print(f"Current dirty/untracked paths: {report['dirty_path_count']}")

    for item in report["producer_comparisons"]:
        print(
            f"{item['label']} | run {item['run_id']} | "
            f"committed delta {item['committed_delta_path_count']} | "
            f"backend={','.join(item['backend_bundle_targets']) or 'none'} | "
            f"Voice={','.join(item['embedded_voice_resource_targets']) or 'none'} | "
            f"Tauri={','.join(item['tauri_native_compile_targets']) or 'none'} | "
            f"workers={','.join(item['native_worker_rebuild_targets']) or 'none'}"
        )

    print(f"Report: {args.output}")
    print(
        "NOTICE: This is a source-scope decision, not approval to reuse "
        "artifacts or start a build."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
