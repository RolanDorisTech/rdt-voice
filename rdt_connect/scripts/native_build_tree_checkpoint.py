#!/usr/bin/env python3
"""Exact-input, per-component Linux CMake build-tree checkpoints.

These checkpoints contain intermediate compiler state, never completed workers.
Completed ELF workers continue to use native_backend_component_cache.py.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import shlex
import shutil
import subprocess
import sys
import uuid
from typing import Any

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

import native_backend_component_cache as component_cache  # noqa: E402

SCHEMA = "rdt-linux-cmake-build-tree-checkpoint"
SCHEMA_VERSION = 1
GENERATOR = "Unix Makefiles"
COMPONENTS = ("cpu", "cuda", "vulkan", "dotprod")


class CheckpointError(RuntimeError):
    """A Linux CMake build tree cannot safely be resumed."""


def _canonical(value: Any) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def _sha_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha_file(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _run(argv: list[str]) -> str:
    completed = subprocess.run(
        argv,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if completed.returncode:
        raise CheckpointError(
            f"{argv[0]} exited {completed.returncode}: {completed.stdout[-1200:]}"
        )
    return completed.stdout.strip()


def _resolve_program(specification: str, label: str) -> pathlib.Path:
    tokens = shlex.split(specification)
    if not tokens:
        raise CheckpointError(f"{label} command is empty")
    resolved = shutil.which(tokens[0])
    if resolved is None:
        candidate = pathlib.Path(tokens[0]).expanduser()
        if candidate.is_file():
            resolved = str(candidate)
    if resolved is None:
        raise CheckpointError(f"{label} executable is unavailable: {tokens[0]}")
    path = pathlib.Path(resolved).resolve(strict=True)
    if not path.is_file():
        raise CheckpointError(f"{label} is not a regular file: {path}")
    return path


def component_build_directory(runner_temp: pathlib.Path, component: str) -> pathlib.Path:
    if component not in COMPONENTS:
        raise CheckpointError(f"unsupported Linux worker component: {component}")
    root = runner_temp / "rdt-linux-component-build" / component
    return root / ("cpu" if component == "cpu" else f"cmake-{component}")


def component_checkpoint_directory(
    runner_temp: pathlib.Path, architecture: str, component: str
) -> pathlib.Path:
    if architecture not in ("x64", "ARM64") or component not in COMPONENTS:
        raise CheckpointError("unsupported Linux checkpoint architecture/component")
    if component == "dotprod" and architecture != "ARM64":
        raise CheckpointError("dot-product checkpoint is only valid for Linux ARM64")
    return (
        runner_temp
        / "rdt-linux-component-checkpoints"
        / architecture
        / component
    )


def _capture_identity(args: argparse.Namespace) -> tuple[
    dict[str, Any], dict[str, Any], list[list[object]], pathlib.Path, pathlib.Path
]:
    root = pathlib.Path(args.repo_root).resolve(strict=True)
    source = pathlib.Path(args.source).resolve(strict=True)
    if not source.is_dir() or not (source / "CMakeLists.txt").is_file():
        raise CheckpointError("pinned whisper.cpp source directory is unavailable")

    if os.environ.get("CMAKE_GENERATOR") != GENERATOR:
        raise CheckpointError(
            f"CMAKE_GENERATOR must be explicitly set to {GENERATOR!r}"
        )

    inputs = component_cache._load_inputs(pathlib.Path(args.inputs))
    architecture = inputs["inputs"]["architecture"]
    component = args.component
    if architecture not in ("x64", "ARM64"):
        raise CheckpointError("backend input architecture is unsupported")
    if component == "dotprod" and architecture != "ARM64":
        raise CheckpointError("dot-product component is only valid on ARM64")

    source_inventory, context = component_cache._source_context(
        root, inputs, component
    )
    component_identity = context["identity"]
    captured_toolchain = component_identity["environment"]["toolchain"]
    captured_configuration = component_identity["environment"]["configuration"]

    runner_temp_value = os.environ.get("RUNNER_TEMP", "")
    if not runner_temp_value:
        raise CheckpointError("RUNNER_TEMP is unavailable")
    runner_temp = pathlib.Path(runner_temp_value).resolve(strict=True)

    cmake = _resolve_program("cmake", "CMake")
    make = _resolve_program("make", "Make")
    cc = _resolve_program(os.environ.get("CC", "cc"), "C compiler")
    cxx = _resolve_program(os.environ.get("CXX", "c++"), "C++ compiler")

    cmake_version = _run([str(cmake), "--version"]).splitlines()[0]
    make_version = _run([str(make), "--version"]).splitlines()[0]
    cc_version = _run([str(cc), "--version"]).splitlines()[0]
    cxx_version = _run([str(cxx), "--version"]).splitlines()[0]

    if captured_toolchain.get("cmake") != cmake_version:
        raise CheckpointError("CMake version differs from captured backend toolchain")
    if captured_toolchain.get("cc") != cc_version:
        raise CheckpointError("C compiler version differs from captured backend toolchain")
    if captured_toolchain.get("cxx") != cxx_version:
        raise CheckpointError("C++ compiler version differs from captured backend toolchain")

    toolchain: dict[str, Any] = {
        "cmake_path": str(cmake),
        "cmake_version": cmake_version,
        "make_path": str(make),
        "make_version": make_version,
        "c_compiler_path": str(cc),
        "c_compiler_version": cc_version,
        "cxx_compiler_path": str(cxx),
        "cxx_compiler_version": cxx_version,
    }

    if component == "cuda":
        nvcc = _resolve_program("nvcc", "CUDA compiler")
        nvcc_version = _run([str(nvcc), "--version"])
        if captured_toolchain.get("nvcc") != nvcc_version:
            raise CheckpointError("nvcc version differs from captured backend toolchain")
        toolchain["cuda_compiler_path"] = str(nvcc)
        toolchain["cuda_compiler_version"] = nvcc_version

    if component == "vulkan":
        glslc = _resolve_program("glslc", "Vulkan shader compiler")
        glslc_version = _run([str(glslc), "--version"])
        if captured_toolchain.get("glslc") != glslc_version:
            raise CheckpointError("glslc version differs from captured backend toolchain")
        toolchain["glslc_path"] = str(glslc)
        toolchain["glslc_version"] = glslc_version

    build_dir = component_build_directory(runner_temp, component)
    checkpoint_dir = component_checkpoint_directory(
        runner_temp, architecture, component
    )
    worker_source = root / "backend/whisper_cpp/worker"
    helper_sha256 = _sha_file(pathlib.Path(__file__).resolve())

    identity = {
        "schema": SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "architecture": architecture,
        "component": component,
        "component_fingerprint_sha256": context["fingerprint"],
        "component_identity": component_identity,
        "component_source_inventory_sha256": _sha_bytes(
            component_cache._canonical(source_inventory)
        ),
        "checkpoint_helper_sha256": helper_sha256,
        "paths": {
            "repository_root": str(root),
            "worker_source": str(worker_source.resolve()),
            "whisper_cpp_source": str(source),
            "runner_temp": str(runner_temp),
            "build_directory": str(build_dir),
            "checkpoint_directory": str(checkpoint_dir),
        },
        "generator": {
            "name": GENERATOR,
            "make_program_path": str(make),
            "make_version": make_version,
        },
        "toolchain": toolchain,
        "configuration": {
            "build_type": "Release",
            "cuda_architectures": captured_configuration.get(
                "cuda_architectures", ""
            ),
            "component_cmake_options": component_identity["cmake_options"],
        },
    }

    return inputs, identity, source_inventory, build_dir, checkpoint_dir


def _digest(identity: dict[str, Any]) -> str:
    return _sha_bytes(_canonical(identity))


def _same_path(value: str, expected: str) -> bool:
    if not value or not expected:
        return False
    try:
        left = pathlib.Path(value).expanduser().resolve(strict=False)
        right = pathlib.Path(expected).expanduser().resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        return False
    return os.path.normcase(str(left)) == os.path.normcase(str(right))


def _parse_cache(path: pathlib.Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if path.is_symlink() or not path.is_file():
        return values
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return values
    for line in lines:
        if not line or line.startswith(("#", "//")) or "=" not in line:
            continue
        key_type, value = line.split("=", 1)
        key = key_type.split(":", 1)[0]
        if key:
            values[key] = value
    return values


def _validate_cache(
    build_dir: pathlib.Path, identity: dict[str, Any]
) -> list[str]:
    errors: list[str] = []
    cache_path = build_dir / "CMakeCache.txt"
    values = _parse_cache(cache_path)
    if not values:
        return ["CMakeCache.txt missing or unreadable"]

    paths = identity["paths"]
    generator = identity["generator"]
    toolchain = identity["toolchain"]
    configuration = identity["configuration"]
    component = identity["component"]

    expected_strings = {
        "CMAKE_GENERATOR": GENERATOR,
        "CMAKE_BUILD_TYPE": "Release",
        "CMAKE_SYSTEM_NAME": "Linux",
    }
    for name, expected in expected_strings.items():
        cached = values.get(name, "")
        if cached and cached != expected:
            errors.append(f"{name} differs from expected {expected}")

    for name, expected in (
        ("CMAKE_HOME_DIRECTORY", paths["worker_source"]),
        ("WHISPER_CPP_SOURCE", paths["whisper_cpp_source"]),
        ("CMAKE_MAKE_PROGRAM", generator["make_program_path"]),
        ("CMAKE_C_COMPILER", toolchain["c_compiler_path"]),
        ("CMAKE_CXX_COMPILER", toolchain["cxx_compiler_path"]),
    ):
        if not _same_path(values.get(name, ""), expected):
            errors.append(f"{name} differs from the current build identity")

    expected_flags = {
        "RDT_ENABLE_CUDA": "ON" if component == "cuda" else "OFF",
        "RDT_ENABLE_VULKAN": "ON" if component == "vulkan" else "OFF",
        "RDT_ENABLE_ARM_DOTPROD": "ON" if component == "dotprod" else "OFF",
    }
    for name, expected in expected_flags.items():
        if values.get(name) != expected:
            errors.append(f"{name} differs from expected {expected}")

    if component == "cuda":
        if not _same_path(
            values.get("CMAKE_CUDA_COMPILER", ""),
            toolchain["cuda_compiler_path"],
        ):
            errors.append("CMAKE_CUDA_COMPILER differs from the current nvcc")
        expected_architectures = configuration.get("cuda_architectures", "")
        if not expected_architectures:
            errors.append("captured CUDA architecture policy is missing")
        elif values.get("CMAKE_CUDA_ARCHITECTURES") != expected_architectures:
            errors.append("CMAKE_CUDA_ARCHITECTURES differs from captured policy")

    if component == "vulkan":
        if not _same_path(
            values.get("Vulkan_GLSLC_EXECUTABLE", ""),
            toolchain["glslc_path"],
        ):
            errors.append("Vulkan_GLSLC_EXECUTABLE differs from current glslc")

    if component == "dotprod" and identity["architecture"] != "ARM64":
        errors.append("dot-product cache is not an ARM64 component")

    return errors


def _control_file_hashes(build_dir: pathlib.Path) -> dict[str, str]:
    if build_dir.is_symlink() or not build_dir.is_dir():
        raise CheckpointError("CMake build directory is missing or unsafe")

    required = (
        "CMakeCache.txt",
        "Makefile",
        "CMakeFiles/Makefile2",
        "CMakeFiles/Makefile.cmake",
        "CMakeFiles/TargetDirectories.txt",
    )
    result: dict[str, str] = {}
    for relative in required:
        path = build_dir / relative
        if path.is_symlink() or not path.is_file() or path.stat().st_size <= 0:
            raise CheckpointError(f"required Unix Makefiles state is missing: {relative}")
        result[relative] = _sha_file(path)
    return result


def _quarantine(path: pathlib.Path) -> pathlib.Path | None:
    if not path.exists() and not path.is_symlink():
        return None
    destination = path.with_name(
        path.name + ".rejected-" + uuid.uuid4().hex[:12]
    )
    shutil.move(str(path), str(destination))
    return destination


def _quarantine_pair(
    build_dir: pathlib.Path, checkpoint_dir: pathlib.Path
) -> None:
    _quarantine(build_dir)
    _quarantine(checkpoint_dir)


def _atomic_json(path: pathlib.Path, document: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.parent.is_symlink():
        raise CheckpointError("checkpoint directory must not be a symlink")
    temporary = path.with_name(path.name + ".tmp-" + uuid.uuid4().hex[:8])
    temporary.write_text(
        json.dumps(document, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, path)


def _write_output(path: str | None, values: dict[str, str]) -> None:
    if not path:
        return
    with open(path, "a", encoding="utf-8", newline="\n") as stream:
        for key, value in values.items():
            stream.write(f"{key}={value}\n")


def _completed_worker_cache_hit(
    cache_dir: pathlib.Path,
    inputs: dict[str, Any],
    identity: dict[str, Any],
    source_inventory: list[list[object]],
) -> tuple[bool, str]:
    try:
        if cache_dir.is_symlink() or not cache_dir.is_dir():
            return False, "completed worker cache directory is absent or unsafe"
        manifest_path = cache_dir / "component-manifest.json"
        if manifest_path.is_symlink() or not manifest_path.is_file():
            return False, "completed worker manifest is absent"

        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        component = identity["component"]
        component_identity = identity["component_identity"]
        fingerprint = identity["component_fingerprint_sha256"]

        if (
            not isinstance(manifest, dict)
            or manifest.get("schema") != component_cache.SCHEMA
            or manifest.get("schema_version") != component_cache.SCHEMA_VERSION
        ):
            return False, "completed worker manifest schema mismatch"
        if manifest.get("identity") != component_identity:
            return False, "completed worker identity mismatch"
        if manifest.get("component_fingerprint_sha256") != fingerprint:
            return False, "completed worker fingerprint mismatch"
        if manifest.get("source_inventory_sha256") != component_cache._sha256_bytes(
            component_cache._canonical(source_inventory)
        ):
            return False, "completed worker source inventory mismatch"

        producer = manifest.get("producer")
        if not isinstance(producer, dict):
            return False, "completed worker producer record is malformed"
        for field in ("run_id", "run_attempt"):
            if not str(producer.get(field, "")).isdigit() or int(producer[field]) <= 0:
                return False, f"completed worker producer {field} is invalid"
        component_cache._safe_commit(
            producer.get("commit_sha"), "completed worker producer commit"
        )
        if producer.get("ref") != component_identity["ref"]:
            return False, "completed worker producer branch differs"
        if producer.get("runner") != component_identity["environment"]["runner"]:
            return False, "completed worker producer runner differs"

        policy_record = manifest.get("cpu_policy")
        baseline = (
            policy_record.get("baseline")
            if component == "cpu" and isinstance(policy_record, dict)
            else None
        )
        expected_policy = component_cache._cpu_policy(
            inputs, component, baseline
        )
        if policy_record != expected_policy:
            return False, "completed worker CPU ISA policy differs"

        worker_path = cache_dir / component_identity["filename"]
        actual_record = component_cache._validate_worker(
            worker_path,
            identity["architecture"],
            component_identity["filename"],
        )
        if manifest.get("binary") != actual_record:
            return False, "completed worker binary does not match its manifest"
        if not isinstance(manifest.get("reuse_history"), list):
            return False, "completed worker reuse history is malformed"
        return True, "exact completed worker cache verified"
    except Exception as exc:
        return False, str(exc)


def stamp_checkpoint(
    identity: dict[str, Any],
    build_dir: pathlib.Path,
    checkpoint_dir: pathlib.Path,
) -> tuple[bool, str]:
    errors = _validate_cache(build_dir, identity)
    if errors:
        return False, "; ".join(errors)
    try:
        files = _control_file_hashes(build_dir)
    except (OSError, CheckpointError) as exc:
        return False, str(exc)

    manifest = {
        "schema": SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "identity_sha256": _digest(identity),
        "identity": identity,
        "build_directory": str(build_dir),
        "control_file_sha256": files,
        "producer": {
            "run_id": os.environ.get("GITHUB_RUN_ID", ""),
            "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT", ""),
            "commit_sha": os.environ.get("GITHUB_SHA", ""),
            "ref": os.environ.get("GITHUB_REF", ""),
        },
    }
    try:
        if checkpoint_dir.is_symlink():
            return False, "checkpoint directory is a symlink"
        _atomic_json(checkpoint_dir / "checkpoint-manifest.json", manifest)
    except (OSError, CheckpointError) as exc:
        return False, str(exc)

    return True, "verified configured CMake build state stamped"


def verify_checkpoint(
    identity: dict[str, Any],
    build_dir: pathlib.Path,
    checkpoint_dir: pathlib.Path,
) -> tuple[bool, str]:
    manifest_path = checkpoint_dir / "checkpoint-manifest.json"
    if not build_dir.exists() and not build_dir.is_symlink() and not checkpoint_dir.exists():
        return False, "no restored component checkpoint"

    try:
        if (
            build_dir.is_symlink()
            or checkpoint_dir.is_symlink()
            or manifest_path.is_symlink()
            or not manifest_path.is_file()
        ):
            raise CheckpointError("checkpoint manifest or build directory is missing/unsafe")

        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if (
            not isinstance(manifest, dict)
            or manifest.get("schema") != SCHEMA
            or manifest.get("schema_version") != SCHEMA_VERSION
        ):
            raise CheckpointError("checkpoint manifest schema mismatch")
        if manifest.get("identity_sha256") != _digest(identity):
            raise CheckpointError("checkpoint identity digest mismatch")
        if manifest.get("identity") != identity:
            raise CheckpointError("checkpoint identity mismatch")
        if manifest.get("build_directory") != str(build_dir):
            raise CheckpointError("checkpoint build directory differs")

        errors = _validate_cache(build_dir, identity)
        if errors:
            raise CheckpointError("; ".join(errors))
        actual_files = _control_file_hashes(build_dir)
        if manifest.get("control_file_sha256") != actual_files:
            raise CheckpointError("CMake control-file digest mismatch")

        producer = manifest.get("producer")
        if not isinstance(producer, dict):
            raise CheckpointError("checkpoint producer record is malformed")
        for field in ("run_id", "run_attempt"):
            if not str(producer.get(field, "")).isdigit() or int(producer[field]) <= 0:
                raise CheckpointError(f"checkpoint producer {field} is invalid")
        commit = producer.get("commit_sha", "")
        if (
            not isinstance(commit, str)
            or len(commit) != 40
            or any(char not in "0123456789abcdef" for char in commit)
        ):
            raise CheckpointError("checkpoint producer commit SHA is invalid")
        if producer.get("ref") != identity["component_identity"]["ref"]:
            raise CheckpointError("checkpoint producer branch differs")
    except Exception as exc:
        _quarantine_pair(build_dir, checkpoint_dir)
        return False, f"{exc}; rejected tree preserved under a .rejected-* name"

    return True, "exact component CMake build tree verified and resumable"


def _derive(args: argparse.Namespace):
    inputs, identity, source_inventory, build_dir, checkpoint_dir = (
        _capture_identity(args)
    )
    return inputs, identity, source_inventory, build_dir, checkpoint_dir


def command_key(args: argparse.Namespace) -> int:
    try:
        inputs, identity, source_inventory, _build_dir, _checkpoint_dir = _derive(args)
        worker_dir = pathlib.Path(args.worker_cache_dir)
        worker_hit, reason = _completed_worker_cache_hit(
            worker_dir, inputs, identity, source_inventory
        )
        key_prefix = (
            f"rdt-linux-build-tree-v{SCHEMA_VERSION}-"
            f"{identity['architecture']}-{identity['component']}-{_digest(identity)}"
        )
        outputs = {
            "enabled": "true",
            "cache_key_prefix": key_prefix,
            "worker_cache_hit": "true" if worker_hit else "false",
        }
        print(
            f"LINUX_BUILD_TREE_CHECKPOINT_ENABLED={identity['component']} "
            f"fingerprint={_digest(identity)}"
        )
        print(f"LINUX_COMPLETED_WORKER_CACHE_HIT={str(worker_hit).lower()}")
        if not worker_hit:
            print(f"LINUX_COMPLETED_WORKER_CACHE_MISS_REASON={reason}")
        _write_output(args.output, outputs)
    except Exception as exc:
        print(f"LINUX_BUILD_TREE_CHECKPOINT_DISABLED: {exc}")
        _write_output(
            args.output,
            {
                "enabled": "false",
                "cache_key_prefix": "",
                "worker_cache_hit": "false",
            },
        )
        return 2
    return 0


def command_verify(args: argparse.Namespace) -> int:
    try:
        _inputs, identity, _inventory, build_dir, checkpoint_dir = _derive(args)
        accepted, reason = verify_checkpoint(
            identity, build_dir, checkpoint_dir
        )
        print(
            f"LINUX_BUILD_TREE_CHECKPOINT_{'RESTORED' if accepted else 'MISS'}="
            f"{identity['component']}: {reason}"
        )
        _write_output(
            args.output,
            {"verified": "true" if accepted else "false"},
        )
    except Exception as exc:
        print(f"LINUX_BUILD_TREE_CHECKPOINT_MISS: {exc}")
        _write_output(args.output, {"verified": "false"})
        return 2
    return 0


def command_stamp(args: argparse.Namespace) -> int:
    try:
        _inputs, identity, _inventory, build_dir, checkpoint_dir = _derive(args)
        saved, reason = stamp_checkpoint(
            identity, build_dir, checkpoint_dir
        )
        print(
            f"LINUX_BUILD_TREE_CHECKPOINT_{'STAMPED' if saved else 'NOT_STAMPED'}="
            f"{identity['component']}: {reason}"
        )
        _write_output(args.output, {"saved": "true" if saved else "false"})
        if not saved:
            return 2
    except Exception as exc:
        print(f"LINUX_BUILD_TREE_CHECKPOINT_NOT_STAMPED: {exc}")
        _write_output(args.output, {"saved": "false"})
        return 2
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    for name in ("key", "verify", "stamp"):
        command = sub.add_parser(name)
        command.add_argument("--repo-root", type=pathlib.Path, required=True)
        command.add_argument("--inputs", type=pathlib.Path, required=True)
        command.add_argument("--source", type=pathlib.Path, required=True)
        command.add_argument("--component", choices=COMPONENTS, required=True)
        command.add_argument("--worker-cache-dir", type=pathlib.Path)
        command.add_argument("--output")
        command.set_defaults(
            func={
                "key": command_key,
                "verify": command_verify,
                "stamp": command_stamp,
            }[name]
        )

    return parser


def main() -> int:
    args = build_parser().parse_args()
    if args.command == "key" and args.worker_cache_dir is None:
        raise SystemExit("key requires --worker-cache-dir")
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
