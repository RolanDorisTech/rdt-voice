from __future__ import annotations

import importlib.util
import struct
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
HELPER_PATH = ROOT / "rdt_connect/scripts/windows_native_worker_component_artifact.py"
SPEC = importlib.util.spec_from_file_location("windows_worker_component_artifact", HELPER_PATH)
assert SPEC and SPEC.loader
artifact = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(artifact)


class WindowsNativeWorkerComponentArtifactTests(unittest.TestCase):
    def base_inputs(self, architecture: str, component: str, toolchain=None):
        return artifact.build_input_document(
            architecture=architecture,
            component=component,
            runner={
                "runner_os": "Windows",
                "runner_arch": "X64" if architecture == "x64" else "ARM64",
                "image_os": "win-test",
                "image_version": "2026.12",
                "system": "Windows",
                "machine": "AMD64" if architecture == "x64" else "ARM64",
            },
            python_identity={
                "version": "3.13.16",
                "machine": "amd64" if architecture == "x64" else "arm64",
                "executable_name": "python.exe",
            },
            toolchain=toolchain or {
                "cmake_path": "C:/cmake/bin/cmake.exe",
                "cmake_version": "cmake version 4.1",
                "msvc": {
                    "installation_version": "17.14",
                    "installation_path": "C:/VS",
                    "compiler_identity": "Microsoft C/C++ Optimizing Compiler 19.44",
                },
            },
            whisper_cpp_commit="a" * 40,
            source_records=artifact.source_inventory(ROOT, component, architecture),
        )

    def test_source_inventory_tracks_worker_inputs_not_workflow_packaging(self) -> None:
        x64 = {
            record["path"]
            for record in artifact.source_inventory(ROOT, "cpu", "x64")
        }
        arm64 = {
            record["path"]
            for record in artifact.source_inventory(ROOT, "cpu", "ARM64")
        }
        self.assertNotIn(".github/workflows/actions.lock", x64)
        self.assertNotIn(".github/workflows/windows-x64-installer.yml", x64)
        self.assertNotIn(".github/workflows/windows-arm64-installer.yml", x64)
        self.assertNotIn(".github/workflows/actions.lock", arm64)
        self.assertNotIn(".github/workflows/windows-arm64-installer.yml", arm64)
        self.assertNotIn(".github/workflows/windows-x64-installer.yml", arm64)

    def test_vulkan_selector_patch_is_vulkan_only_source_input(self) -> None:
        selector_patch = "backend/whisper_cpp/worker/patches/ggml-vulkan-physical-selector-v1.patch"
        for architecture in ("x64", "ARM64"):
            vulkan_paths = {
                record["path"]
                for record in artifact.source_inventory(ROOT, "vulkan", architecture)
            }
            self.assertIn(selector_patch, vulkan_paths)
            for component in ("cpu",):
                component_paths = {
                    record["path"]
                    for record in artifact.source_inventory(ROOT, component, architecture)
                }
                self.assertNotIn(selector_patch, component_paths)

        self.assertNotIn(selector_patch, {record["path"] for record in artifact.source_inventory(ROOT, "cuda", "x64")})
        dotprod_paths = {
            record["path"]
            for record in artifact.source_inventory(ROOT, "dotprod", "ARM64")
        }
        self.assertNotIn(selector_patch, dotprod_paths)

    def test_cpu_fingerprint_excludes_cuda_and_vulkan_sdk_identities(self) -> None:
        doc = self.base_inputs("x64", "cpu")
        inputs = artifact.validate_inputs(doc)["inputs"]
        self.assertNotIn("cuda", inputs["toolchain"])
        self.assertNotIn("vulkan", inputs["toolchain"])

    def test_vulkan_fingerprint_includes_only_vulkan_sdk_identity(self) -> None:
        doc = self.base_inputs("x64", "vulkan", {
            "cmake_path": "C:/cmake/bin/cmake.exe",
            "cmake_version": "cmake version 4.1",
            "msvc": {"installation_version": "17.14"},
            "vulkan": {"sdk_version": "1.4.363.0", "sdk_installer_sha256": "c" * 64},
        })
        toolchain = artifact.validate_inputs(doc)["inputs"]["toolchain"]
        self.assertIn("vulkan", toolchain)
        self.assertNotIn("cuda", toolchain)

    def test_cuda_fingerprint_includes_cuda_arch_and_installer_identity_only(self) -> None:
        doc = self.base_inputs("x64", "cuda", {
            "cmake_path": "C:/cmake/bin/cmake.exe",
            "cmake_version": "cmake version 4.1",
            "msvc": {"installation_version": "17.14"},
            "cuda": {
                "toolkit_version": "13.5",
                "installer_md5": "d" * 32,
                "installer_components": ["nvcc_13.5"],
                "architectures": ["89-real", "90-virtual"],
            },
        })
        toolchain = artifact.validate_inputs(doc)["inputs"]["toolchain"]
        self.assertIn("cuda", toolchain)
        self.assertNotIn("vulkan", toolchain)

    def test_dotprod_is_arm64_only_and_does_not_depend_on_gpu_sdks(self) -> None:
        doc = self.base_inputs("ARM64", "dotprod")
        inputs = artifact.validate_inputs(doc)["inputs"]
        self.assertEqual(inputs["build"]["arm_dotprod"], "ON")
        self.assertEqual(inputs["build"]["cuda"], "OFF")
        self.assertEqual(inputs["build"]["vulkan"], "OFF")
        self.assertNotIn("cuda", inputs["toolchain"])
        self.assertNotIn("vulkan", inputs["toolchain"])

    def test_arm64_cuda_component_is_rejected_in_favor_of_existing_cross_build(self) -> None:
        with self.assertRaises(SystemExit):
            self.base_inputs("ARM64", "cuda")

    def test_fingerprints_change_with_component_or_source_identity(self) -> None:
        cpu = self.base_inputs("x64", "cpu")
        vulkan = self.base_inputs("x64", "vulkan", {
            "cmake_path": "C:/cmake/bin/cmake.exe",
            "cmake_version": "cmake version 4.1",
            "msvc": {"installation_version": "17.14"},
            "vulkan": {"sdk_version": "1.4.363.0", "sdk_installer_sha256": "c" * 64},
        })
        self.assertNotEqual(
            cpu["input_fingerprint_sha256"],
            vulkan["input_fingerprint_sha256"],
        )

    def test_build_flags_rejected_even_when_fingerprint_is_recomputed(self) -> None:
        doc = self.base_inputs("x64", "cpu")
        doc["inputs"]["build"]["cuda"] = "ON"
        doc["input_fingerprint_sha256"] = artifact.sha256_bytes(
            artifact.canonical_json(doc["inputs"])
        )
        with self.assertRaises(SystemExit):
            artifact.validate_inputs(doc)

    def test_workflow_provenance_must_match_target_architecture(self) -> None:
        repository = "RolanDorisTech/rdt-voice"
        ref = "refs/heads/codex/r99-lf-linux-component-cache-20261211"
        commit_sha = "a" * 40
        x64_workflow = artifact.WORKFLOW_FILES["x64"]
        x64_environment = {
            "GITHUB_REPOSITORY": repository,
            "GITHUB_REF": ref,
            "GITHUB_SHA": commit_sha,
            "RDT_WORKFLOW_FILE_PATH": x64_workflow,
            "RDT_WORKFLOW_REPOSITORY": repository,
            "RDT_WORKFLOW_REF": f"{repository}/{x64_workflow}@{ref}",
            "RDT_WORKFLOW_SHA": commit_sha,
        }
        with patch.dict("os.environ", x64_environment, clear=True):
            self.assertEqual(
                artifact.current_workflow_path("x64"),
                ".github/workflows/windows-x64-installer.yml",
            )
            invalid_provenance = (
                {"RDT_WORKFLOW_FILE_PATH": artifact.WORKFLOW_FILES["ARM64"]},
                {"RDT_WORKFLOW_REPOSITORY": "OtherOrg/rdt-voice"},
                {"RDT_WORKFLOW_REF": f"{repository}/{x64_workflow}@refs/heads/other"},
                {"RDT_WORKFLOW_SHA": "b" * 40},
            )
            for override in invalid_provenance:
                with self.subTest(override=override):
                    with patch.dict("os.environ", override):
                        with self.assertRaises(SystemExit):
                            artifact.current_workflow_path("x64")
            with self.assertRaises(SystemExit):
                artifact.current_workflow_path("ARM64")

        arm64_workflow = artifact.WORKFLOW_FILES["ARM64"]
        arm64_environment = {
            **x64_environment,
            "RDT_WORKFLOW_FILE_PATH": arm64_workflow,
            "RDT_WORKFLOW_REF": f"{repository}/{arm64_workflow}@{ref}",
        }
        with patch.dict("os.environ", arm64_environment, clear=True):
            self.assertEqual(
                artifact.current_workflow_path("ARM64"),
                ".github/workflows/windows-arm64-installer.yml",
            )
            with self.assertRaises(SystemExit):
                artifact.current_workflow_path("x64")

    def test_producer_origin_requires_positive_run_and_attempt(self) -> None:
        repository = "RolanDorisTech/rdt-voice"
        ref = "refs/heads/codex/r99-lf-linux-component-cache-20261211"
        commit_sha = "a" * 40
        workflow_path = artifact.WORKFLOW_FILES["x64"]
        environment = {
            "GITHUB_REPOSITORY": repository,
            "GITHUB_REF": ref,
            "GITHUB_SHA": commit_sha,
            "GITHUB_RUN_ID": "12345",
            "GITHUB_RUN_ATTEMPT": "1",
            "RDT_WORKFLOW_FILE_PATH": workflow_path,
            "RDT_WORKFLOW_REPOSITORY": repository,
            "RDT_WORKFLOW_REF": f"{repository}/{workflow_path}@{ref}",
            "RDT_WORKFLOW_SHA": commit_sha,
        }
        with patch.dict("os.environ", environment, clear=True):
            origin = artifact.capture_origin("x64")
            self.assertEqual(origin["workflow_path"], artifact.WORKFLOW_FILES["x64"])
            self.assertEqual(origin["run_id"], "12345")

        invalid_environment = {**environment, "GITHUB_RUN_ATTEMPT": "0"}
        with patch.dict("os.environ", invalid_environment, clear=True):
            with self.assertRaises(SystemExit):
                artifact.capture_origin("x64")

    def test_tampered_input_manifest_is_rejected(self) -> None:
        doc = self.base_inputs("x64", "cpu")
        doc["inputs"]["build"]["cuda"] = "ON"
        with self.assertRaises(SystemExit):
            artifact.validate_inputs(doc)

    def test_pe_machine_parser_recognizes_x64_and_arm64(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            for architecture, machine in (("x64", 0x8664), ("ARM64", 0xAA64)):
                path = Path(temp) / f"{architecture}.exe"
                blob = bytearray(80)
                blob[:2] = b"MZ"
                struct.pack_into("<I", blob, 0x3C, 64)
                blob[64:68] = b"PE\0\0"
                struct.pack_into("<H", blob, 68, machine)
                path.write_bytes(blob)
                self.assertEqual(artifact.read_pe_machine(path), machine)
                self.assertEqual(artifact.expected_pe_machine(architecture), machine)

    def test_component_build_flags_are_explicit_and_non_overlapping(self) -> None:
        for architecture, component, expected in (
            ("x64", "cpu", ("OFF", "OFF", "OFF")),
            ("x64", "cuda", ("ON", "OFF", "OFF")),
            ("x64", "vulkan", ("OFF", "ON", "OFF")),
            ("ARM64", "dotprod", ("OFF", "OFF", "ON")),
        ):
            inputs = self.base_inputs(architecture, component)["inputs"]
            build = inputs["build"]
            self.assertEqual(
                (build["cuda"], build["vulkan"], build["arm_dotprod"]),
                expected,
            )


if __name__ == "__main__":
    unittest.main()
