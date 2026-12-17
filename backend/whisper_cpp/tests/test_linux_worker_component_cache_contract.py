from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


class LinuxWorkerComponentCacheWorkflowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.workflow = (ROOT / ".github/workflows/linux-native-qualification.yml").read_text(encoding="utf-8")
        self.cache_helper = (ROOT / "rdt_connect/scripts/native_backend_component_cache.py").read_text(encoding="utf-8")
        self.component_script = (ROOT / ".github/scripts/prepare-linux-worker-component.sh").read_text(encoding="utf-8")
        self.variant_script = (ROOT / "rdt_connect/scripts/prepare-linux-worker.sh").read_text(encoding="utf-8")

    def test_every_completed_worker_has_an_independent_restore_build_verify_and_save_path(self) -> None:
        expected = ("cpu", "cuda", "vulkan", "dotprod")
        labels = {"cpu": "portable CPU", "cuda": "CUDA", "vulkan": "Vulkan", "dotprod": "ARM64 dot-product"}
        for component in expected:
            with self.subTest(component=component):
                self.assertIn(f"rdt-linux-worker-cache/{component}", self.workflow)
                self.assertIn(f"outputs.{component}_key", self.workflow)
                self.assertIn(f"outputs.{component}_restore_prefix", self.workflow)
                self.assertIn(f"prepare-linux-worker-component.sh {component}", self.workflow)
                self.assertIn(f"Save reusable {labels[component]} worker component", self.workflow)
        self.assertEqual(self.workflow.count("uses: actions/cache/restore@v6.1.0"), 8)
        for component in expected:
            with self.subTest(restore_component=component):
                self.assertEqual(
                    self.workflow.count(f"id: cache-linux-{component}-restore"),
                    1,
                )
                self.assertEqual(
                    self.workflow.count(f"id: linux-{component}-build-tree-restore"),
                    1,
                )
        self.assertEqual(self.workflow.count("uses: actions/cache/save@v6.1.0"), 8)
        for component in expected:
            with self.subTest(save_component=component):
                self.assertEqual(
                    self.workflow.count(f"id: cache-linux-{component}-save"),
                    1,
                )
                self.assertEqual(
                    self.workflow.count(f"id: linux-{component}-build-tree-save"),
                    1,
                )

    def test_component_saves_are_ordered_before_the_next_expensive_component_build(self) -> None:
        order = (
            "Save reusable portable CPU worker component",
            "Restore verified CUDA worker cache",
            "Save reusable CUDA worker component",
            "Restore verified Vulkan worker cache",
            "Save reusable Vulkan worker component",
            "Restore verified ARM64 dot-product worker cache",
            "Save reusable ARM64 dot-product worker component",
            "Build one-folder Linux backend bundle",
        )
        positions = [self.workflow.index(name) for name in order]
        self.assertEqual(positions, sorted(positions))

    def test_cache_restore_errors_fall_back_to_build_and_save_errors_do_not_block_targets(self) -> None:
        for component, label in (
            ("cpu", "portable CPU"),
            ("cuda", "CUDA"),
            ("vulkan", "Vulkan"),
            ("dotprod", "ARM64 dot-product"),
        ):
            with self.subTest(component=component):
                restore = self.workflow.split(
                    f"      - name: Restore verified {label} worker cache\n", 1
                )[1].split("      - name:", 1)[0]
                save = self.workflow.split(
                    f"      - name: Save reusable {label} worker component\n", 1
                )[1].split("      - name:", 1)[0]
                self.assertIn("continue-on-error: true", restore)
                self.assertIn("continue-on-error: true", save)
        self.assertIn("LINUX_WORKER_COMPONENT_CACHE_MISS=", self.component_script)

    def test_cache_contains_only_finished_workers_not_cmake_build_directories(self) -> None:
        self.assertIn("shutil.copy2(worker, cached_worker)", self.cache_helper)
        self.assertIn('"binary": binary', self.cache_helper)
        self.assertNotIn("CMakeCache.txt", self.cache_helper)
        self.assertNotIn("cmake_build", self.cache_helper)
        self.assertIn("refusing to overwrite staged worker", self.cache_helper)
        self.assertIn("ELF machine", self.cache_helper)

    def test_component_fingerprint_covers_all_component_build_control_files(self) -> None:
        for component in ("cpu", "cuda", "vulkan", "dotprod"):
            block = self.cache_helper.split(f'    "{component}": {{', 1)[1].split("\n    },", 1)[0]
            self.assertIn(".github/scripts/prepare-linux-worker-component.sh", block)
            self.assertIn("rdt_connect/scripts/native_backend_component_cache.py", block)
            self.assertIn("backend/whisper_cpp/worker", block)
        self.assertIn('"ref": ref', self.cache_helper)
        self.assertIn('"runner": dict(runner)', self.cache_helper)
        self.assertIn('"dpkg_inventory_sha256"', self.cache_helper)

    def test_vulkan_selector_patch_is_only_a_vulkan_component_input(self) -> None:
        for component in ("cpu", "cuda", "vulkan", "dotprod"):
            start = self.cache_helper.index(f'    "{component}": {{')
            block = self.cache_helper[start:self.cache_helper.index('    },', start)]
            if component == "vulkan":
                self.assertIn("VULKAN_SELECTOR_PATCH_PATH", block)
            else:
                self.assertNotIn("VULKAN_SELECTOR_PATCH_PATH", block)

        self.assertIn('component == "vulkan"', self.cache_helper)
        self.assertIn("str(row[0]) != VULKAN_SELECTOR_PATCH_PATH", self.cache_helper)
        self.assertIn("approved Vulkan selector patch is missing or unsafe", self.cache_helper)

    def test_single_variant_mode_preserves_default_all_mode_and_rejects_bad_selection(self) -> None:
        self.assertIn('ONLY_VARIANT="${RDT_ONLY_VARIANT:-all}"', self.variant_script)
        self.assertIn("all|cpu|cuda|vulkan|dotprod", self.variant_script)
        for variant in ("cpu", "cuda", "vulkan", "dotprod"):
            self.assertIn(f'  {variant})', self.variant_script)
        self.assertIn('  all)', self.variant_script)
        self.assertIn("isolated CUDA build requires CUDA enabled and required", self.variant_script)
        self.assertIn("isolated Vulkan build requires Vulkan enabled and required", self.variant_script)
        self.assertIn("isolated dot-product build requires Linux ARM64", self.variant_script)

    def test_manual_linux_qualification_can_target_one_architecture(self) -> None:
        self.assertIn("default: both", self.workflow)
        self.assertIn("type: choice", self.workflow)
        self.assertIn(
            """options:
          - both
          - x64
          - ARM64""",
            self.workflow,
        )
        self.assertIn("TARGET_ARCH: ${{ inputs.target_arch }}", self.workflow)
        self.assertIn('case "${TARGET_ARCH:-both}" in', self.workflow)
        self.assertIn(
            "needs: [signing-preflight, select_linux_matrix, verify-private-ffmpeg-rpath]",
            self.workflow,
        )
        self.assertIn(
            "matrix: ${{ fromJSON(needs.select_linux_matrix.outputs.matrix) }}",
            self.workflow,
        )
        payloads = re.findall(r"matrix='([^']+)'", self.workflow)
        self.assertEqual(len(payloads), 3)
        matrices = [json.loads(payload)["include"] for payload in payloads]
        self.assertEqual(
            matrices,
            [
                [
                    {"arch": "x64", "runner": "ubuntu-24.04", "marker": "5L002"},
                    {"arch": "ARM64", "runner": "ubuntu-24.04-arm", "marker": "4L002"},
                ],
                [
                    {"arch": "x64", "runner": "ubuntu-24.04", "marker": "5L002"},
                ],
                [
                    {"arch": "ARM64", "runner": "ubuntu-24.04-arm", "marker": "4L002"},
                ],
            ],
        )
        markers = [
            entry["marker"]
            for matrix in matrices
            for entry in matrix
        ]
        self.assertNotIn("5L001", markers)
        self.assertNotIn("4L001", markers)

    def test_worker_component_runner_checks_dependencies_before_persisting(self) -> None:
        self.assertLess(
            self.component_script.index("validate_worker_dependencies \"$WORKER\""),
            self.component_script.index('"$PYTHON" "$HELPER" "${create_args[@]}"'),
        )
        self.assertIn("libcuda\\.so(\\.1)?", self.component_script)
        self.assertIn("generic x64 worker compile commands enable an optional x86 ISA flag", self.component_script)
        self.assertIn("portable-arm64-plus-explicit-dotprod", self.component_script)

    def test_linux_workflow_does_not_pipe_build_or_test_output_through_tee(self) -> None:
        self.assertNotIn("2>&1 | tee", self.workflow)


    def test_linux_worker_component_output_matches_bundle_staging_directory(self) -> None:
        helper = (ROOT / ".github/scripts/prepare-linux-worker-component.sh").read_text(encoding="utf-8")
        builder = (ROOT / "backend/whisper_cpp/scripts/build-linux-worker.sh").read_text(encoding="utf-8")
        bundler = (ROOT / "rdt_connect/scripts/prepare-linux-bundle.sh").read_text(encoding="utf-8")
        self.assertIn("VARIANTS_ROOT=" + chr(34) + "$RUNNER_TEMP/rdt-linux-workers/variants" + chr(34), helper)
        self.assertIn("RDT_LINUX_WORKER_VARIANTS_DIR=" + chr(34) + "$RUNNER_TEMP/rdt-linux-workers/variants" + chr(34), self.workflow)
        self.assertIn("VARIANT_DIR=" + chr(34) + "${RDT_LINUX_WORKER_VARIANTS_DIR:-", bundler)
        self.assertIn("for variant in cuda vulkan dotprod; do", bundler)
        self.assertIn("RDT_ONLY_VARIANT=" + chr(34) + "$COMPONENT" + chr(34), helper)
        self.assertIn("BUILT_WORKER=" + chr(34) + "$BUILD_ROOT/variants/$WORKER_NAME" + chr(34), helper)
        self.assertIn("install -m 0755 " + chr(34) + "$BUILT_WORKER" + chr(34) + " " + chr(34) + "$WORKER" + chr(34), helper)
        self.assertIn("-DRDT_ENABLE_VULKAN=" + chr(34) + "$vulkan" + chr(34), builder)
        self.assertIn("-DRDT_ENABLE_ARM_DOTPROD=" + chr(34) + "$dotprod" + chr(34), builder)
        for component, worker in (("cuda", "rdt_whisper_worker_cuda"), ("vulkan", "rdt_whisper_worker_vulkan"), ("dotprod", "rdt_whisper_worker_dotprod")): self.assertIn(f"WORKER_NAME={worker}", helper)
        for component in ("cuda", "vulkan", "dotprod"): self.assertIn(f"prepare-linux-worker-component.sh {component}", self.workflow)
        self.assertIn("test -x " + chr(34) + "${STAGE_ROOT}/rdt_whisper_worker_vulkan" + chr(34), bundler)
        self.assertIn("test -x " + chr(34) + "${STAGE_ROOT}/rdt_whisper_worker_dotprod" + chr(34), bundler)

if __name__ == "__main__":
    unittest.main()
