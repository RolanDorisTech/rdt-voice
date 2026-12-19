from __future__ import annotations

import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from rdt_connect.scripts import windows_arm64_cuda_worker_artifact as artifact


RUNNER = {
    "runner_os": "Windows",
    "runner_arch": "X64",
    "system": "Windows",
    "release": "10.0.20348",
    "machine": "X64",
    "image_os": "win22",
    "image_version": "20261210.1.0",
}
TOOLCHAIN = {
    "visual_studio_version": "17.14.12",
    "cl_version": "Microsoft C/C++ Optimizing Compiler Version 19.44.35222 for ARM64",
    "cmake_version": "cmake version 4.2.0",
    "ninja_version": "1.13.1",
    "python_version": "Python 3.13.16",
}
INSTALLER_MD5 = {
    "cuda_13.5.0_windows_x86_64.exe": "a" * 32,
    "cuda_cross_arm64_13.5.0_windows.exe": "b" * 32,
}


WORKFLOW_REF = (
    "RolanDorisTech/rdt-voice/.github/workflows/windows-arm64-installer.yml"
    "@refs/heads/validation/windows-linux-release"
)


def global_runs_doc(document, default_path=artifact.WORKFLOW_PATH):
    normalized = copy.deepcopy(document)
    rows = normalized.get("workflow_runs")
    if not isinstance(rows, list):
        raise AssertionError("test fixture workflow_runs must be a list")
    for row in rows:
        if isinstance(row, dict) and "path" not in row:
            row["path"] = default_path
    normalized["total_count"] = len(rows)
    return normalized


def make_environment(**overrides):
    environment = {
        "cuda_architectures": "75-real;86-real;89-virtual",
        "runner": dict(RUNNER),
        "toolchain": dict(TOOLCHAIN),
        "cuda_installer_md5": dict(INSTALLER_MD5),
    }
    for key, value in overrides.items():
        environment[key] = value
    return environment


def make_pe(path: Path, machine: int = artifact.PE_MACHINE_ARM64) -> Path:
    data = bytearray(160)
    data[0:2] = b"MZ"
    data[0x3C:0x40] = (64).to_bytes(4, "little")
    data[64:68] = b"PE\x00\x00"
    data[68:70] = machine.to_bytes(2, "little")
    data[70:] = b"RDT test worker binary payload"
    path.write_bytes(data)
    return path


class WindowsArm64CudaWorkerArtifactTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="rdt-arm64-cuda-artifact-")
        self.root = Path(self.temp.name) / "repo"
        self.root.mkdir()
        for relative in artifact.SOURCE_FILES:
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            if relative.endswith("engine-pins.json"):
                path.write_text(json.dumps({
                    "source_commit": "d1be6fde11ac6e0407606b4e42fe72d34add8037",
                    "source_repository": "https://github.com/ggml-org/whisper.cpp",
                }), encoding="utf-8")
            else:
                path.write_text(f"source:{relative}\n", encoding="utf-8")
        worker_dir = self.root / "backend/whisper_cpp/worker"
        worker_dir.mkdir(parents=True, exist_ok=True)
        (worker_dir / "rdt_whisper_worker.cpp").write_text(
            "int main() { return 0; }\n", encoding="utf-8"
        )
        cmake_fixture = (
            "project(rdt_worker)\n"
            + artifact.CUDA_CMAKE_FULL_INDEX_COMMAND.decode("ascii")
            + "\nfunction(rdt_verify_exact_vulkan_selector_diff)\n"
            + artifact.CUDA_CMAKE_VULKAN_VERIFIER_BASE_DIAGNOSTIC_BLOCK.decode("ascii")
            + "endfunction()\n"
        )
        # Keep the baseline fixture byte-stable; CRLF behavior has a separate regression test.
        (worker_dir / "CMakeLists.txt").write_bytes(cmake_fixture.encode("utf-8"))
        patch_path = self.root / artifact.VULKAN_SELECTOR_PATCH_PATH
        patch_path.parent.mkdir(parents=True, exist_ok=True)
        patch_path.write_text("fixture Vulkan selector patch v1\\n", encoding="utf-8")
        self.environment = make_environment()
        self.inputs = artifact.prepare_inputs(self.root, self.environment)
        self.worker = make_pe(Path(self.temp.name) / "rdt_whisper_worker_cuda.exe")
        self.manifest = artifact.create_manifest(
            self.inputs,
            self.worker,
            repository="RolanDorisTech/rdt-voice",
            run_id="100",
            attempt="1",
            ref="refs/heads/validation/windows-linux-release",
            commit_sha="1" * 40,
            nvcc_version="Cuda compilation tools, release 13.5, V13.5.50",
                    workflow_ref=WORKFLOW_REF,
)

    def tearDown(self):
        self.temp.cleanup()

    def test_identical_component_inputs_verify_even_when_application_commit_changes(self):
        artifact.verify_artifact(
            self.inputs,
            self.manifest,
            self.worker,
            expected_run_id="100",
            expected_ref="refs/heads/validation/windows-linux-release",
        )

    def test_worker_source_change_invalidates_component_cache(self):
        source = self.root / "backend/whisper_cpp/worker/rdt_whisper_worker.cpp"
        source.write_text("int main() { return 1; }\n", encoding="utf-8")
        current = artifact.prepare_inputs(self.root, self.environment)
        with self.assertRaisesRegex(artifact.ArtifactError, "fingerprint mismatch"):
            artifact.verify_artifact(current, self.manifest, self.worker)

    def test_vulkan_selector_patch_change_preserves_cuda_compatibility_but_keeps_full_integrity(self):
        patch_path = self.root / artifact.VULKAN_SELECTOR_PATCH_PATH
        old_full_inventory = self.inputs["inputs"]["source_files"]
        old_cuda_fingerprint = self.inputs["inputs"]["cuda_build_fingerprint_sha256"]

        patch_path.write_text("fixture Vulkan selector patch v2\n", encoding="utf-8")
        current = artifact.prepare_inputs(self.root, self.environment)

        self.assertNotEqual(
            current["input_fingerprint_sha256"],
            self.inputs["input_fingerprint_sha256"],
        )
        self.assertNotEqual(current["inputs"]["source_files"], old_full_inventory)
        self.assertEqual(
            current["inputs"]["cuda_build_fingerprint_sha256"],
            old_cuda_fingerprint,
        )
        artifact.verify_artifact(current, self.manifest, self.worker)
        artifact.verify_package(
            self.root, self.manifest, self.worker, "75-real;86-real;89-virtual"
        )

    def test_vulkan_full_index_validation_flag_does_not_invalidate_cuda_compatibility(self):
        cmake_path = self.root / artifact.CUDA_WORKER_CMAKE_PATH
        original = cmake_path.read_bytes()
        self.assertEqual(original.count(artifact.CUDA_CMAKE_FULL_INDEX_COMMAND), 1)
        cmake_path.write_bytes(
            original.replace(
                artifact.CUDA_CMAKE_FULL_INDEX_COMMAND,
                artifact.CUDA_CMAKE_PORTABLE_INDEX_COMMAND,
                1,
            )
        )

        current = artifact.prepare_inputs(self.root, self.environment)
        self.assertNotEqual(
            current["inputs"]["source_files"],
            self.inputs["inputs"]["source_files"],
        )
        self.assertEqual(
            current["inputs"]["cuda_build_fingerprint_sha256"],
            self.inputs["inputs"]["cuda_build_fingerprint_sha256"],
        )
        artifact.verify_artifact(current, self.manifest, self.worker)

    def test_vulkan_verifier_diagnostic_expansion_does_not_invalidate_cuda_compatibility(self):
        cmake_path = self.root / artifact.CUDA_WORKER_CMAKE_PATH
        original = cmake_path.read_bytes()
        base_block = artifact.CUDA_CMAKE_VULKAN_VERIFIER_BASE_DIAGNOSTIC_BLOCK
        expanded_block = artifact.CUDA_CMAKE_VULKAN_VERIFIER_EXPANDED_DIAGNOSTIC_BLOCK
        self.assertEqual(original.count(base_block), 1)

        cmake_path.write_bytes(original.replace(base_block, expanded_block, 1))
        current = artifact.prepare_inputs(self.root, self.environment)

        self.assertNotEqual(
            current["inputs"]["source_files"],
            self.inputs["inputs"]["source_files"],
        )
        self.assertEqual(
            current["inputs"]["cuda_build_fingerprint_sha256"],
            self.inputs["inputs"]["cuda_build_fingerprint_sha256"],
        )
        artifact.verify_artifact(current, self.manifest, self.worker)

    def test_legacy_vulkan_verifier_change_reuses_crlf_cmake_manifest(self):
        # Model a Windows checkout: text sources use CRLF, while actions.lock
        # is explicitly pinned to LF by the repository's .gitattributes.
        windows_sources = [
            self.root / relative
            for relative in artifact.SOURCE_FILES
            if relative != ".github/workflows/actions.lock"
        ]
        windows_sources.extend(
            path for path in (self.root / "backend/whisper_cpp/worker").rglob("*")
            if path.is_file()
        )
        for path in windows_sources:
            original = path.read_bytes().replace(b"\r\n", b"\n")
            path.write_bytes(original.replace(b"\n", b"\r\n"))

        baseline_windows = artifact.prepare_inputs(self.root, self.environment)
        baseline_manifest = artifact.create_manifest(
            baseline_windows,
            self.worker,
            repository="RolanDorisTech/rdt-voice",
            run_id="100",
            attempt="1",
            ref="refs/heads/validation/windows-linux-release",
            commit_sha="1" * 40,
            nvcc_version="Cuda compilation tools, release 13.5, V13.5.50",
            workflow_ref=WORKFLOW_REF,
        )

        cmake_path = self.root / artifact.CUDA_WORKER_CMAKE_PATH
        original = cmake_path.read_bytes()
        base_crlf = artifact.CUDA_CMAKE_VULKAN_VERIFIER_BASE_DIAGNOSTIC_BLOCK.replace(
            b"\n", b"\r\n"
        )
        expanded_crlf = artifact.CUDA_CMAKE_VULKAN_VERIFIER_EXPANDED_DIAGNOSTIC_BLOCK.replace(
            b"\n", b"\r\n"
        )
        expanded = original.replace(base_crlf, expanded_crlf, 1)
        self.assertNotEqual(expanded, original)
        cmake_path.write_bytes(expanded)

        current = artifact.prepare_inputs(self.root, self.environment)
        self.assertEqual(
            current["inputs"]["cuda_build_fingerprint_sha256"],
            baseline_windows["inputs"]["cuda_build_fingerprint_sha256"],
        )
        artifact._validate_inputs_manifest(current)
        artifact.verify_artifact(current, baseline_manifest, self.worker)

    def test_unapproved_vulkan_verifier_diagnostic_change_fails_closed(self):
        cmake_path = self.root / artifact.CUDA_WORKER_CMAKE_PATH
        original = cmake_path.read_bytes()
        base_block = artifact.CUDA_CMAKE_VULKAN_VERIFIER_BASE_DIAGNOSTIC_BLOCK
        expanded_block = artifact.CUDA_CMAKE_VULKAN_VERIFIER_EXPANDED_DIAGNOSTIC_BLOCK
        self.assertEqual(original.count(base_block), 1)

        tampered_block = expanded_block.replace(
            b"strict byte-for-byte comparison retained",
            b"unapproved comparison modification",
            1,
        )
        cmake_path.write_bytes(original.replace(base_block, tampered_block, 1))
        with self.assertRaisesRegex(
            artifact.ArtifactError,
            "unapproved or ambiguous Vulkan verifier diagnostic block",
        ):
            artifact.prepare_inputs(self.root, self.environment)

    def test_legacy_schema_v3_manifest_reuses_across_vulkan_only_patch_change(self):
        legacy = copy.deepcopy(self.manifest)
        legacy_inputs = legacy["inputs"]
        legacy_inputs.pop("cuda_build_source_files")
        legacy_inputs.pop("cuda_build_fingerprint_sha256")

        cmake_path = self.root / artifact.CUDA_WORKER_CMAKE_PATH
        legacy_cmake = cmake_path.read_bytes().replace(
            artifact.CUDA_CMAKE_FULL_INDEX_COMMAND,
            artifact.CUDA_CMAKE_PORTABLE_INDEX_COMMAND,
            1,
        )
        for entry in legacy_inputs["source_files"]:
            if entry["path"] == artifact.CUDA_WORKER_CMAKE_PATH:
                entry["size_bytes"] = len(legacy_cmake)
                entry["sha256"] = hashlib.sha256(legacy_cmake).hexdigest()
                break
        else:
            self.fail("legacy full source inventory omitted worker CMakeLists.txt")

        legacy["input_fingerprint_sha256"] = artifact._sha256_bytes(
            artifact._canonical_json(legacy_inputs)
        )
        patch_path = self.root / artifact.VULKAN_SELECTOR_PATCH_PATH
        patch_path.write_text("fixture Vulkan selector patch v2\n", encoding="utf-8")
        current = artifact.prepare_inputs(self.root, self.environment)

        artifact.verify_artifact(current, legacy, self.worker)

    def test_material_worker_cmake_change_invalidates_cuda_compatibility(self):
        cmake_path = self.root / artifact.CUDA_WORKER_CMAKE_PATH
        original = cmake_path.read_bytes()
        cmake_path.write_bytes(
            original.replace(b"project(rdt_worker)", b"project(rdt_worker_changed)", 1)
        )
        current = artifact.prepare_inputs(self.root, self.environment)
        self.assertNotEqual(
            current["inputs"]["cuda_build_fingerprint_sha256"],
            self.inputs["inputs"]["cuda_build_fingerprint_sha256"],
        )
        with self.assertRaisesRegex(artifact.ArtifactError, "input fingerprint mismatch"):
            artifact.verify_artifact(current, self.manifest, self.worker)

    def test_builder_script_change_invalidates_component_cache(self):
        source = self.root / ".github/scripts/build-windows-arm64-cuda-worker.ps1"
        source.write_text("changed builder\n", encoding="utf-8")
        current = artifact.prepare_inputs(self.root, self.environment)
        with self.assertRaisesRegex(artifact.ArtifactError, "fingerprint mismatch"):
            artifact.verify_artifact(current, self.manifest, self.worker)

    def test_runner_image_change_invalidates_component_cache(self):
        changed = make_environment()
        changed["runner"]["image_version"] = "20261211.1.0"
        current = artifact.prepare_inputs(self.root, changed)
        with self.assertRaisesRegex(artifact.ArtifactError, "fingerprint mismatch"):
            artifact.verify_artifact(current, self.manifest, self.worker)

    def test_msvc_or_cmake_change_invalidates_component_cache(self):
        changed = make_environment()
        changed["toolchain"]["cl_version"] += " updated"
        current = artifact.prepare_inputs(self.root, changed)
        with self.assertRaisesRegex(artifact.ArtifactError, "fingerprint mismatch"):
            artifact.verify_artifact(current, self.manifest, self.worker)

    def test_cuda_installer_digest_change_invalidates_component_cache(self):
        changed = make_environment()
        changed["cuda_installer_md5"][artifact.INSTALLER_NAMES[0]] = "c" * 32
        current = artifact.prepare_inputs(self.root, changed)
        with self.assertRaisesRegex(artifact.ArtifactError, "fingerprint mismatch"):
            artifact.verify_artifact(current, self.manifest, self.worker)

    def test_cuda_architecture_change_invalidates_component_cache(self):
        changed = make_environment(cuda_architectures="86-real;89-real;90-virtual")
        current = artifact.prepare_inputs(self.root, changed)
        with self.assertRaisesRegex(artifact.ArtifactError, "fingerprint mismatch"):
            artifact.verify_artifact(current, self.manifest, self.worker)

    def test_missing_native_architecture_selection_fails_closed(self):
        for value in (
            "", "native", "75;;86-real", "75-real;75-real;89-virtual",
            "75-real;86-virtual;89-virtual", "75-virtual", "75;86-real;89-virtual",
            "75-real; 86-real;89-virtual", "75-real;86-real;90.0-virtual",
            "75-real;sm_86-virtual",
        ):
            changed = make_environment(cuda_architectures=value)
            with self.subTest(value=value), self.assertRaises(artifact.ArtifactError):
                artifact.prepare_inputs(self.root, changed)

    def test_missing_image_identity_fails_closed(self):
        changed = make_environment()
        changed["runner"]["image_version"] = ""
        with self.assertRaisesRegex(artifact.ArtifactError, "image_version"):
            artifact.prepare_inputs(self.root, changed)

    def test_non_x64_build_host_fails_closed(self):
        changed = make_environment()
        changed["runner"]["runner_arch"] = "ARM64"
        with self.assertRaisesRegex(artifact.ArtifactError, "x64 Windows runner"):
            artifact.prepare_inputs(self.root, changed)

    def test_invalid_or_duplicate_cuda_installer_digest_fails_closed(self):
        changed = make_environment()
        changed["cuda_installer_md5"][artifact.INSTALLER_NAMES[0]] = "not-a-digest"
        with self.assertRaisesRegex(artifact.ArtifactError, "official MD5"):
            artifact.prepare_inputs(self.root, changed)

    def test_wrong_pe_architecture_is_rejected_when_manifest_is_created(self):
        x64_worker = make_pe(Path(self.temp.name) / "x64-worker.exe", 0x8664)
        with self.assertRaisesRegex(artifact.ArtifactError, "expected ARM64"):
            artifact.create_manifest(
                self.inputs, x64_worker,
                repository="RolanDorisTech/rdt-voice", run_id="100", attempt="1",
                ref="refs/heads/validation/windows-linux-release", commit_sha="1" * 40,
                nvcc_version="Cuda compilation tools, release 13.5, V13.5.50",
                            workflow_ref=WORKFLOW_REF,
)

    def test_binary_tampering_is_rejected(self):
        self.worker.write_bytes(self.worker.read_bytes() + b"tampered")
        with self.assertRaisesRegex(artifact.ArtifactError, "hash, size"):
            artifact.verify_artifact(self.inputs, self.manifest, self.worker)

    def test_manifest_input_fingerprint_tampering_is_rejected(self):
        tampered = json.loads(json.dumps(self.manifest))
        tampered["inputs"]["cuda_architectures"] = ["90-real"]
        with self.assertRaisesRegex(artifact.ArtifactError, "fingerprint is invalid"):
            artifact.verify_artifact(self.inputs, tampered, self.worker)

    def test_package_side_verification_rechecks_current_source_and_configuration(self):
        artifact.verify_package(
            self.root, self.manifest, self.worker, "75-real;86-real;89-virtual",
            expected_repository="RolanDorisTech/rdt-voice",
            expected_ref="refs/heads/validation/windows-linux-release",
        )
        with self.assertRaisesRegex(artifact.ArtifactError, "repository"):
            artifact.verify_package(
                self.root, self.manifest, self.worker, "75-real;86-real;89-virtual",
                expected_repository="someone/else",
                expected_ref="refs/heads/validation/windows-linux-release",
            )
        with self.assertRaisesRegex(artifact.ArtifactError, "architectures do not match"):
            artifact.verify_package(self.root, self.manifest, self.worker, "75-real;86-virtual")
        with self.assertRaisesRegex(artifact.ArtifactError, "repository"):
            artifact.verify_package(
                self.root, self.manifest, self.worker, "75-real;86-real;89-virtual",
                expected_repository="someone/else",
                expected_ref="refs/heads/validation/windows-linux-release",
            )
        source = self.root / "backend/whisper_cpp/worker/CMakeLists.txt"
        source.write_text(
            source.read_text(encoding="utf-8").replace(
                "project(rdt_worker)", "project(rdt_worker_changed)", 1
            ),
            encoding="utf-8",
        )
        with self.assertRaisesRegex(artifact.ArtifactError, "different source files"):
            artifact.verify_package(
                self.root, self.manifest, self.worker, "75-real;86-real;89-virtual",
                expected_repository="RolanDorisTech/rdt-voice",
                expected_ref="refs/heads/validation/windows-linux-release",
            )

    def test_exact_legacy_v2_worker_migrates_only_as_a_verified_copy(self):
        old_inputs = copy.deepcopy(self.inputs["inputs"])
        old_sources = list(old_inputs["source_files"])
        old_sources.extend(copy.deepcopy(list(artifact.LEGACY_REMOVED_SOURCE_RECORDS.values())))
        old_inputs["source_files"] = sorted(old_sources, key=lambda item: item["path"])
        old_fingerprint = artifact._sha256_bytes(artifact._canonical_json(old_inputs))

        legacy = copy.deepcopy(self.manifest)
        legacy["schema_version"] = 2
        legacy["inputs"] = old_inputs
        legacy["input_fingerprint_sha256"] = old_fingerprint
        legacy["origin"]["workflow_path"] = artifact.LEGACY_V2_IDENTITY["legacy_workflow_path"]
        legacy["artifact_produced_in"].pop("workflow_path")
        raw = (json.dumps(legacy, indent=2, sort_keys=True) + "\n").encode("utf-8")
        source_manifest = Path(self.temp.name) / "legacy-v2.manifest.json"
        source_manifest.write_bytes(raw)

        identity = dict(artifact.LEGACY_V2_IDENTITY)
        identity.update({
            "artifact_id": "9001",
            "artifact_digest": "sha256:" + "b" * 64,
            "run_id": "100",
            "attempt": "1",
            "commit_sha": "1" * 40,
            "ref": "refs/heads/validation/windows-linux-release",
            "repository": "RolanDorisTech/rdt-voice",
            "manifest_sha256": hashlib.sha256(raw).hexdigest(),
            "input_fingerprint_sha256": old_fingerprint,
            "worker_sha256": artifact._artifact_record(self.worker)["sha256"],
            "worker_size_bytes": artifact._artifact_record(self.worker)["size_bytes"],
        })

        with patch.object(artifact, "LEGACY_V2_IDENTITY", identity):
            migrated, raw_sha, was_migrated = artifact._load_candidate_manifest(
                self.inputs,
                source_manifest,
                self.worker,
                artifact_id="9001",
                artifact_digest="sha256:" + "b" * 64,
                workflow_path=artifact.WORKFLOW_PATHS[0],
                expected_run_id="100",
                expected_attempt="1",
                expected_ref=identity["ref"],
                expected_repository=identity["repository"],
                expected_commit_sha=identity["commit_sha"],
            )
            self.assertTrue(was_migrated)
            self.assertEqual(raw_sha, hashlib.sha256(raw).hexdigest())
            self.assertEqual(migrated["schema_version"], 3)
            self.assertEqual(migrated["origin"]["workflow_path"], artifact.WORKFLOW_PATHS[0])
            self.assertEqual(
                migrated["artifact_produced_in"]["workflow_path"],
                artifact.WORKFLOW_PATHS[0],
            )
            artifact.verify_artifact(
                self.inputs,
                migrated,
                self.worker,
                expected_run_id="100",
                expected_attempt="1",
                expected_ref=identity["ref"],
                expected_repository=identity["repository"],
                expected_commit_sha=identity["commit_sha"],
                expected_artifact_id="9001",
                expected_workflow_path=artifact.WORKFLOW_PATHS[0],
            )
            with self.assertRaisesRegex(artifact.ArtifactError, "exact pinned artifact ID"):
                artifact._migrate_legacy_manifest(
                    self.inputs, legacy, self.worker, raw,
                    artifact_id="9002",
                    artifact_digest="sha256:" + "b" * 64,
                    source_workflow_path=artifact.WORKFLOW_PATHS[0],
                )
            with self.assertRaisesRegex(artifact.ArtifactError, "exact GitHub archive digest"):
                artifact._migrate_legacy_manifest(
                    self.inputs, legacy, self.worker, raw,
                    artifact_id="9001",
                    artifact_digest="sha256:" + "c" * 64,
                    source_workflow_path=artifact.WORKFLOW_PATHS[0],
                )
            with self.assertRaisesRegex(artifact.ArtifactError, "exact standalone ARM64 workflow"):
                artifact._migrate_legacy_manifest(
                    self.inputs, legacy, self.worker, raw,
                    artifact_id="9001",
                    artifact_digest="sha256:" + "b" * 64,
                    source_workflow_path=artifact.WORKFLOW_PATHS[1],
                )
        self.assertEqual(source_manifest.read_bytes(), raw)


    def test_create_manifest_rejects_missing_or_unapproved_workflow_ref(self):
        with self.assertRaisesRegex(artifact.ArtifactError, "GITHUB_WORKFLOW_REF"):
            artifact.create_manifest(
                self.inputs, self.worker,
                repository="RolanDorisTech/rdt-voice",
                run_id="100", attempt="1",
                ref="refs/heads/validation/windows-linux-release",
                commit_sha="1" * 40,
                nvcc_version="Cuda compilation tools, release 13.5, V13.5.50",
                workflow_ref="",
            )
        with self.assertRaisesRegex(artifact.ArtifactError, "allowlist"):
            artifact.create_manifest(
                self.inputs, self.worker,
                repository="RolanDorisTech/rdt-voice",
                run_id="100", attempt="1",
                ref="refs/heads/validation/windows-linux-release",
                commit_sha="1" * 40,
                nvcc_version="Cuda compilation tools, release 13.5, V13.5.50",
                workflow_ref=(
                    "RolanDorisTech/rdt-voice/.github/workflows/unapproved.yml"
                    "@refs/heads/validation/windows-linux-release"
                ),
            )

    def test_cli_create_passes_nvcc_version_into_manifest(self):
        from argparse import Namespace

        inputs_path = self._write_inputs()
        manifest_path = Path(self.temp.name) / "cli-created.manifest.json"
        args = Namespace(
            inputs=inputs_path, worker=self.worker, manifest=manifest_path,
            repository="RolanDorisTech/rdt-voice", run_id="100", attempt="1",
            ref="refs/heads/validation/windows-linux-release",
            commit_sha="1" * 40,
            nvcc_version="Cuda compilation tools, release 13.5, V13.5.50",
                    workflow_ref=WORKFLOW_REF,
)

        self.assertEqual(artifact.cmd_create(args), 0)
        created = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertIn("release 13.5", created["nvcc_version"])
        artifact.verify_artifact(self.inputs, created, self.worker)

    def test_record_reuse_appends_run_artifact_and_manifest_lineage_atomically(self):
        from argparse import Namespace

        source_manifest = Path(self.temp.name) / "source.manifest.json"
        source_manifest.write_text(json.dumps(self.manifest), encoding="utf-8")
        output = Path(self.temp.name) / "reused-output"
        args = Namespace(
            inputs=self._write_inputs(), source_manifest=source_manifest,
            source_worker=self.worker, output_directory=output,
            source_run_id="100", source_attempt="1", source_commit_sha="1" * 40,
            source_artifact_id="9001", source_artifact_name="rdt-windows-arm64-cuda-worker-100-1",
            current_run_id="200",
            current_attempt="1", current_commit_sha="2" * 40,
            ref="refs/heads/validation/windows-linux-release",
            repository="RolanDorisTech/rdt-voice",
                    source_artifact_digest="sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            source_workflow_path=artifact.WORKFLOW_PATHS[0],
            current_workflow_ref=WORKFLOW_REF,
)
        self.assertEqual(artifact.cmd_record_reuse(args), 0)
        manifest = json.loads((output / "rdt_whisper_worker_cuda.manifest.json").read_text())
        self.assertEqual(manifest["artifact_produced_in"]["run_id"], "200")
        self.assertEqual(manifest["artifact_produced_in"]["workflow_path"], artifact.WORKFLOW_PATHS[0])
        self.assertEqual(manifest["reuse_history"][0]["source_workflow_path"], artifact.WORKFLOW_PATHS[0])
        self.assertEqual(manifest["reuse_history"][0]["consumed_by_workflow_path"], artifact.WORKFLOW_PATHS[0])
        self.assertEqual(manifest["artifact_name"], "rdt-windows-arm64-cuda-worker-200-1")
        self.assertEqual(manifest["reuse_history"][0]["source_run_id"], "100")
        self.assertEqual(manifest["reuse_history"][0]["source_artifact_id"], "9001")
        artifact.verify_artifact(
            self.inputs, manifest, output / "rdt_whisper_worker_cuda.exe",
            expected_run_id="200", expected_attempt="1",
            expected_ref="refs/heads/validation/windows-linux-release",
            expected_repository="RolanDorisTech/rdt-voice",
            expected_commit_sha="2" * 40,
        )

    def test_verification_rejects_selected_run_commit_sha_mismatch(self):
        with self.assertRaisesRegex(artifact.ArtifactError, "commit SHA"):
            artifact.verify_artifact(
                self.inputs, self.manifest, self.worker,
                expected_run_id="100", expected_attempt="1",
                expected_ref="refs/heads/validation/windows-linux-release",
                expected_repository="RolanDorisTech/rdt-voice",
                expected_commit_sha="9" * 40,
            )

    def _write_inputs(self):
        path = Path(self.temp.name) / "inputs.json"
        path.write_text(json.dumps(self.inputs), encoding="utf-8")
        return path


    def test_zero_attempt_or_invalid_commit_sha_cannot_create_a_worker_manifest(self):
        with self.assertRaisesRegex(artifact.ArtifactError, "run ID or attempt"):
            artifact.create_manifest(
                self.inputs, self.worker, repository="RolanDorisTech/rdt-voice",
                run_id="100", attempt="0", ref="refs/heads/release-branch",
                commit_sha="1" * 40, nvcc_version="Cuda compilation tools, release 13.5, V13.5.50",
                            workflow_ref=WORKFLOW_REF,
)
        with self.assertRaisesRegex(artifact.ArtifactError, "commit SHA is invalid"):
            artifact.create_manifest(
                self.inputs, self.worker, repository="RolanDorisTech/rdt-voice",
                run_id="100", attempt="1", ref="refs/heads/release-branch",
                commit_sha="z" * 40, nvcc_version="Cuda compilation tools, release 13.5, V13.5.50",
                            workflow_ref=WORKFLOW_REF,
)

    def test_invalid_repository_identity_cannot_create_a_worker_manifest(self):
        with self.assertRaisesRegex(artifact.ArtifactError, "owner/repository"):
            artifact.create_manifest(
                self.inputs, self.worker, repository="RolanDorisTech",
                run_id="100", attempt="1", ref="refs/heads/release-branch",
                commit_sha="1" * 40, nvcc_version="Cuda compilation tools, release 13.5, V13.5.50",
                            workflow_ref=WORKFLOW_REF,
)

class WindowsArm64CudaArtifactSelectorTests(unittest.TestCase):
    def test_selects_latest_nonexpired_artifact_from_same_branch_workflow(self):
        runs = {
            "workflow_runs": [
                {"id": 300, "status": "completed", "conclusion": "success", "head_branch": "release-branch", "head_sha": "3" * 40, "head_repository": {"full_name": "RolanDorisTech/rdt-voice"}, "repository": {"full_name": "RolanDorisTech/rdt-voice"}, "created_at": "2026-12-10T12:00:00Z", "run_attempt": 2},
                {"id": 299, "status": "completed", "conclusion": "success", "head_branch": "release-branch", "head_sha": "2" * 40, "head_repository": {"full_name": "RolanDorisTech/rdt-voice"}, "repository": {"full_name": "RolanDorisTech/rdt-voice"}, "created_at": "2026-12-09T12:00:00Z", "run_attempt": 1},
            ]
        }
        artifacts = {
            "300": {"artifacts": [{"id": 9300, "name": "rdt-windows-arm64-cuda-worker-300-2", "expired": True, "size_in_bytes": 123, "workflow_run": {"id": 300, "head_branch": "release-branch", "head_sha": "3" * 40, "run_attempt": 2}}]},
            "299": {"artifacts": [{"id": 9299, "name": "rdt-windows-arm64-cuda-worker-299-1", "expired": False, "size_in_bytes": 456, "workflow_run": {"id": 299, "head_branch": "release-branch", "head_sha": "2" * 40, "run_attempt": 1}}]},
        }
        jobs = {
            "300": {"jobs": [{
                "name": artifact.WORKER_JOB_NAME, "status": "completed", "conclusion": "success", "run_attempt": 2,
                "steps": [{"name": artifact.WORKER_UPLOAD_STEP_NAME, "conclusion": "success", "status": "completed"}],
            }]},
            "299": {"jobs": [{
                "name": artifact.WORKER_JOB_NAME, "status": "completed", "conclusion": "success", "run_attempt": 1,
                "steps": [{"name": artifact.WORKER_UPLOAD_STEP_NAME, "conclusion": "success", "status": "completed"}],
            }]},
        }

        def fake_api(_api_url, _token, path):
            if "/actions/runs?" in path:
                return global_runs_doc(runs)
            if "/attempts/" in path:
                return jobs[path.split("/runs/")[1].split("/")[0]]
            if "/runs/300/" in path:
                return artifacts["300"]
            if "/runs/299/" in path:
                return artifacts["299"]
            raise AssertionError(path)
        with patch.object(artifact, "_api_json", side_effect=fake_api):
            result = artifact.find_candidate(
                api_url="https://api.github.com", token="token",
                repository="RolanDorisTech/rdt-voice", branch="release-branch",
                current_run_id="301",
                            workflow_path=artifact.WORKFLOW_PATH,
)
        self.assertEqual(result, {
            "found": "true", "run_id": "299", "run_attempt": "1",
            "commit_sha": "2" * 40,
            "artifact_id": "9299", "artifact_name": "rdt-windows-arm64-cuda-worker-299-1",
                    "workflow_path": artifact.WORKFLOW_PATH,
            "artifact_digest": "",
})

    def test_reuses_successful_worker_job_even_when_overall_workflow_failed_later(self):
        run = {
            "workflow_runs": [{
                "id": 410, "status": "completed", "conclusion": "failure",
                "head_branch": "release-branch", "head_sha": "4" * 40,
                "head_repository": {"full_name": "RolanDorisTech/rdt-voice"},
                "repository": {"full_name": "RolanDorisTech/rdt-voice"},
                "created_at": "2026-12-10T12:00:00Z", "run_attempt": 3,
            }]
        }
        jobs = {"jobs": [{
            "name": artifact.WORKER_JOB_NAME, "status": "completed", "conclusion": "success", "run_attempt": 3,
            "steps": [{"name": artifact.WORKER_UPLOAD_STEP_NAME, "conclusion": "success", "status": "completed"}],
        }]}
        artifacts = {"artifacts": [{
            "id": 9410, "name": "rdt-windows-arm64-cuda-worker-410-3",
            "expired": False, "size_in_bytes": 789,
            "workflow_run": {"id": 410, "head_branch": "release-branch", "head_sha": "4" * 40, "run_attempt": 3},
        }]}

        def fake_api(_api_url, _token, path):
            if "/actions/runs?" in path:
                return global_runs_doc(run)
            if "/attempts/" in path:
                return jobs
            if "/runs/410/artifacts" in path:
                return artifacts
            raise AssertionError(path)
        with patch.object(artifact, "_api_json", side_effect=fake_api):
            result = artifact.find_candidate(
                api_url="https://api.github.com", token="token",
                repository="RolanDorisTech/rdt-voice", branch="release-branch",
                current_run_id="411",
                            workflow_path=artifact.WORKFLOW_PATH,
)
        self.assertEqual(result, {
            "found": "true", "run_id": "410", "run_attempt": "3",
            "commit_sha": "4" * 40, "artifact_id": "9410",
            "artifact_name": "rdt-windows-arm64-cuda-worker-410-3",
                    "workflow_path": artifact.WORKFLOW_PATH,
            "artifact_digest": "",
})

    def test_selector_searches_both_producer_workflows_and_returns_exact_path(self):
        run = {
            "id": 510,
            "path": artifact.WORKFLOW_PATHS[0],
            "status": "completed",
            "conclusion": "failure",
            "head_branch": "release-branch",
            "head_sha": "6" * 40,
            "head_repository": {"full_name": "RolanDorisTech/rdt-voice"},
            "repository": {"full_name": "RolanDorisTech/rdt-voice"},
            "created_at": "2026-12-11T12:00:00Z",
            "run_attempt": 2,
        }
        jobs = {"jobs": [{
            "name": artifact.WORKER_JOB_NAME,
            "status": "completed",
            "conclusion": "success",
            "run_attempt": 2,
            "steps": [{
                "name": artifact.WORKER_UPLOAD_STEP_NAME,
                "status": "completed",
                "conclusion": "success",
            }],
        }]}
        digest = "sha256:" + "d" * 64
        artifacts = {"artifacts": [{
            "id": 9510,
            "name": "rdt-windows-arm64-cuda-worker-510-2",
            "expired": False,
            "size_in_bytes": 1000,
            "digest": digest,
            "workflow_run": {
                "id": 510,
                "head_branch": "release-branch",
                "head_sha": "6" * 40,
                "run_attempt": 2,
                "path": artifact.WORKFLOW_PATHS[0],
            },
        }]}
        queried = []

        secondary_run = {
            "id": 509,
            "path": artifact.WORKFLOW_PATHS[1],
            "status": "in_progress",
            "head_branch": "release-branch",
            "created_at": "2026-12-10T11:00:00Z",
            "run_attempt": 1,
        }

        def fake_api(_api_url, _token, path):
            if "/actions/runs?" in path:
                queried.append(path)
                return {
                    "total_count": 2,
                    "workflow_runs": [run, secondary_run],
                }
            if "/attempts/" in path:
                return jobs
            if "/runs/510/artifacts" in path:
                return artifacts
            raise AssertionError(path)
        with patch.object(artifact, "_api_json", side_effect=fake_api):
            result = artifact.find_candidate(
                api_url="https://api.github.com",
                token="token",
                repository="RolanDorisTech/rdt-voice",
                branch="release-branch",
                current_run_id="511",
                workflow_paths=artifact.WORKFLOW_PATHS,
            )
        self.assertEqual(len(queried), 1)
        self.assertIn("/actions/runs?", queried[0])
        self.assertIn("branch=release-branch", queried[0])
        self.assertEqual(
            {run["path"] for run in (run, secondary_run)},
            set(artifact.WORKFLOW_PATHS),
        )
        self.assertEqual(result["artifact_id"], "9510")
        self.assertEqual(result["artifact_digest"], digest)
        self.assertEqual(result["workflow_path"], artifact.WORKFLOW_PATHS[0])


    def test_selector_paginates_repository_run_list_to_find_approved_worker(self):
        unrelated_runs = [
            {
                "id": 1000 + index,
                "path": ".github/workflows/unrelated.yml",
                "status": "completed",
            }
            for index in range(100)
        ]
        candidate = {
            "id": 530,
            "path": artifact.WORKFLOW_PATHS[0],
            "status": "completed",
            "conclusion": "failure",
            "head_branch": "release-branch",
            "head_sha": "a" * 40,
            "head_repository": {"full_name": "RolanDorisTech/rdt-voice"},
            "repository": {"full_name": "RolanDorisTech/rdt-voice"},
            "created_at": "2026-12-11T12:00:00Z",
            "run_attempt": 1,
        }
        jobs = {"jobs": [{
            "name": artifact.WORKER_JOB_NAME,
            "status": "completed",
            "conclusion": "success",
            "run_attempt": 1,
            "steps": [{
                "name": artifact.WORKER_UPLOAD_STEP_NAME,
                "status": "completed",
                "conclusion": "success",
            }],
        }]}
        artifacts = {"artifacts": [{
            "id": 9530,
            "name": "rdt-windows-arm64-cuda-worker-530-1",
            "expired": False,
            "size_in_bytes": 1000,
            "digest": "sha256:" + "e" * 64,
            "workflow_run": {
                "id": 530,
                "head_branch": "release-branch",
                "head_sha": "a" * 40,
                "run_attempt": 1,
                "path": artifact.WORKFLOW_PATHS[0],
            },
        }]}
        queried = []

        def fake_api(_api_url, _token, path):
            if "/actions/runs?" in path:
                queried.append(path)
                if path.endswith("&page=1"):
                    return {"total_count": 101, "workflow_runs": unrelated_runs}
                if path.endswith("&page=2"):
                    return {"total_count": 101, "workflow_runs": [candidate]}
            if "/attempts/" in path:
                return jobs
            if "/runs/530/artifacts" in path:
                return artifacts
            raise AssertionError(path)

        with patch.object(artifact, "_api_json", side_effect=fake_api):
            result = artifact.find_candidate(
                api_url="https://api.github.com",
                token="token",
                repository="RolanDorisTech/rdt-voice",
                branch="release-branch",
                current_run_id="531",
                workflow_paths=artifact.WORKFLOW_PATHS,
            )
        self.assertEqual(len(queried), 2)
        self.assertTrue(queried[0].endswith("&page=1"))
        self.assertTrue(queried[1].endswith("&page=2"))
        self.assertEqual(result["artifact_id"], "9530")
        self.assertEqual(result["workflow_path"], artifact.WORKFLOW_PATHS[0])

    def test_selector_does_not_infer_workflow_path_from_an_unattributed_run(self):
        run_without_path = {
            "id": 540,
            "status": "completed",
            "head_branch": "release-branch",
            "head_sha": "b" * 40,
            "head_repository": {"full_name": "RolanDorisTech/rdt-voice"},
            "repository": {"full_name": "RolanDorisTech/rdt-voice"},
            "created_at": "2026-12-11T12:00:00Z",
            "run_attempt": 1,
        }
        response = {"total_count": 1, "workflow_runs": [run_without_path]}
        with patch.object(artifact, "_api_json", return_value=response):
            result = artifact.find_candidate(
                api_url="https://api.github.com",
                token="token",
                repository="RolanDorisTech/rdt-voice",
                branch="release-branch",
                current_run_id="541",
                workflow_paths=artifact.WORKFLOW_PATHS,
            )
        self.assertIsNone(result)

    def test_selector_rejects_same_repository_pull_request_runs(self):
        run = {
            "id": 550,
            "path": artifact.WORKFLOW_PATHS[0],
            "event": "pull_request",
            "status": "completed",
            "head_branch": "release-branch",
            "head_sha": "c" * 40,
            "head_repository": {"full_name": "RolanDorisTech/rdt-voice"},
            "repository": {"full_name": "RolanDorisTech/rdt-voice"},
            "created_at": "2026-12-11T12:00:00Z",
            "run_attempt": 1,
        }
        with patch.object(artifact, "_api_json", return_value=global_runs_doc({"workflow_runs": [run]})):
            result = artifact.find_candidate(
                api_url="https://api.github.com",
                token="token",
                repository="RolanDorisTech/rdt-voice",
                branch="release-branch",
                current_run_id="551",
                workflow_paths=artifact.WORKFLOW_PATHS,
            )
        self.assertIsNone(result)

    def test_selector_rejects_upload_step_that_is_not_completed(self):
        run = {"workflow_runs": [{
            "id": 520,
            "path": artifact.WORKFLOW_PATHS[0],
            "status": "completed",
            "head_branch": "release-branch",
            "head_sha": "7" * 40,
            "head_repository": {"full_name": "RolanDorisTech/rdt-voice"},
            "repository": {"full_name": "RolanDorisTech/rdt-voice"},
            "created_at": "2026-12-11T12:00:00Z",
            "run_attempt": 1,
        }]}
        jobs = {"jobs": [{
            "name": artifact.WORKER_JOB_NAME,
            "status": "completed",
            "conclusion": "success",
            "run_attempt": 1,
            "steps": [{
                "name": artifact.WORKER_UPLOAD_STEP_NAME,
                "status": "in_progress",
                "conclusion": "success",
            }],
        }]}

        def fake_api(_api_url, _token, path):
            if "/actions/runs?" in path:
                return global_runs_doc(run, artifact.WORKFLOW_PATHS[0])
            if "/attempts/" in path:
                return jobs
            raise AssertionError(path)
        with patch.object(artifact, "_api_json", side_effect=fake_api):
            result = artifact.find_candidate(
                api_url="https://api.github.com",
                token="token",
                repository="RolanDorisTech/rdt-voice",
                branch="release-branch",
                current_run_id="521",
                workflow_paths=(artifact.WORKFLOW_PATHS[0],),
            )
        self.assertIsNone(result)


    def test_selector_rejects_unapproved_workflow_path(self):
        with self.assertRaisesRegex(artifact.ArtifactError, "allowlist"):
            artifact.find_candidate(
                api_url="https://api.github.com",
                token="token",
                repository="RolanDorisTech/rdt-voice",
                branch="release-branch",
                current_run_id="522",
                workflow_path=".github/workflows/unapproved.yml",
            )

    def test_matches_worker_job_name_prefixed_by_reusable_workflow_caller(self):
        self.assertTrue(
            artifact._matches_worker_job_name(
                "windows-arm64 / " + artifact.WORKER_JOB_NAME
            )
        )
        self.assertTrue(artifact._matches_worker_job_name(artifact.WORKER_JOB_NAME))
        self.assertFalse(artifact._matches_worker_job_name("windows-arm64 / package"))
        self.assertFalse(artifact._matches_worker_job_name(None))

    def test_does_not_reuse_when_worker_job_failed_or_upload_step_failed(self):
        run = {"workflow_runs": [{
            "id": 420, "status": "completed", "conclusion": "failure",
            "head_branch": "release-branch", "head_sha": "5" * 40,
            "head_repository": {"full_name": "RolanDorisTech/rdt-voice"},
            "repository": {"full_name": "RolanDorisTech/rdt-voice"},
            "created_at": "2026-12-10T12:00:00Z", "run_attempt": 1,
        }]}
        bad_jobs = [
            {"jobs": [{"name": artifact.WORKER_JOB_NAME, "status": "completed", "conclusion": "failure", "run_attempt": 1,
                       "steps": [{"name": artifact.WORKER_UPLOAD_STEP_NAME, "conclusion": "success", "status": "completed"}]}]},
            {"jobs": [{"name": artifact.WORKER_JOB_NAME, "status": "completed", "conclusion": "success", "run_attempt": 1,
                       "steps": [{"name": artifact.WORKER_UPLOAD_STEP_NAME, "conclusion": "failure", "status": "completed"}]}]},
        ]
        for jobs in bad_jobs:
            with self.subTest(jobs=jobs):
                with patch.object(artifact, "_api_json", side_effect=[global_runs_doc(run), jobs]):
                    result = artifact.find_candidate(
                        api_url="https://api.github.com", token="token",
                        repository="RolanDorisTech/rdt-voice", branch="release-branch",
                        current_run_id="421",
                                            workflow_path=artifact.WORKFLOW_PATH,
)
                self.assertIsNone(result)

    def test_does_not_select_an_artifact_from_another_branch(self):
        runs = {"workflow_runs": [
            {"id": 299, "status": "completed", "head_branch": "other-branch", "created_at": "2026-12-09T12:00:00Z"}
        ]}
        with patch.object(artifact, "_api_json", return_value=global_runs_doc(runs)):
            result = artifact.find_candidate(
                api_url="https://api.github.com", token="token",
                repository="RolanDorisTech/rdt-voice", branch="release-branch",
                current_run_id="301",
                            workflow_path=artifact.WORKFLOW_PATH,
)
        self.assertIsNone(result)


    def test_candidate_from_fork_is_rejected(self):
        runs = {"workflow_runs": [{
            "id": 299, "status": "completed", "conclusion": "success",
            "head_branch": "release-branch", "head_sha": "2" * 40,
            "head_repository": {"full_name": "attacker/rdt-voice"},
            "repository": {"full_name": "RolanDorisTech/rdt-voice"},
            "created_at": "2026-12-09T12:00:00Z", "run_attempt": 1,
        }]}
        with patch.object(artifact, "_api_json", return_value=global_runs_doc(runs)):
            result = artifact.find_candidate(
                api_url="https://api.github.com", token="token",
                repository="RolanDorisTech/rdt-voice", branch="release-branch",
                current_run_id="301",
                            workflow_path=artifact.WORKFLOW_PATH,
)
        self.assertIsNone(result)

    def test_candidate_with_missing_repository_identity_is_rejected(self):
        runs = {"workflow_runs": [{
            "id": 299, "status": "completed", "conclusion": "success",
            "head_branch": "release-branch", "head_sha": "2" * 40,
            "repository": {"full_name": "RolanDorisTech/rdt-voice"},
            "created_at": "2026-12-09T12:00:00Z", "run_attempt": 1,
        }]}
        with patch.object(artifact, "_api_json", return_value=global_runs_doc(runs)):
            result = artifact.find_candidate(
                api_url="https://api.github.com", token="token",
                repository="RolanDorisTech/rdt-voice", branch="release-branch",
                current_run_id="301",
                            workflow_path=artifact.WORKFLOW_PATH,
)
        self.assertIsNone(result)

    def test_candidate_from_unsuccessful_workflow_run_is_rejected_when_worker_job_is_not_successful(self):
        runs = {"workflow_runs": [{
            "id": 299, "status": "completed", "conclusion": "failure",
            "head_branch": "release-branch", "head_sha": "2" * 40,
            "head_repository": {"full_name": "RolanDorisTech/rdt-voice"},
            "repository": {"full_name": "RolanDorisTech/rdt-voice"},
            "created_at": "2026-12-09T12:00:00Z", "run_attempt": 1,
        }]}
        jobs = {"jobs": [{
            "name": artifact.WORKER_JOB_NAME, "status": "completed", "conclusion": "failure", "run_attempt": 1,
            "steps": [{"name": artifact.WORKER_UPLOAD_STEP_NAME, "conclusion": "success", "status": "completed"}],
        }]}
        with patch.object(artifact, "_api_json", side_effect=[global_runs_doc(runs), jobs]):
            result = artifact.find_candidate(
                api_url="https://api.github.com", token="token",
                repository="RolanDorisTech/rdt-voice", branch="release-branch",
                current_run_id="301",
                            workflow_path=artifact.WORKFLOW_PATH,
)
        self.assertIsNone(result)

    def test_does_not_select_current_run(self):
        runs = {"workflow_runs": [
            {"id": 301, "status": "completed", "head_branch": "release-branch", "created_at": "2026-12-09T12:00:00Z"}
        ]}
        with patch.object(artifact, "_api_json", return_value=global_runs_doc(runs)):
            result = artifact.find_candidate(
                api_url="https://api.github.com", token="token",
                repository="RolanDorisTech/rdt-voice", branch="release-branch",
                current_run_id="301",
                            workflow_path=artifact.WORKFLOW_PATH,
)
        self.assertIsNone(result)


if __name__ == "__main__":
    unittest.main()
