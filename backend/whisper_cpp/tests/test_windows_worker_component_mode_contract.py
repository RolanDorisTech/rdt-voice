from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


class WindowsWorkerComponentModeContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.script = (
            ROOT / "rdt_connect/scripts/prepare-windows-bundle.ps1"
        ).read_text(encoding="utf-8")

    def test_worker_only_mode_accepts_one_known_component(self) -> None:
        self.assertIn("[switch]$WorkerOnly", self.script)
        self.assertIn("[string]$WorkerVariant = ''", self.script)
        self.assertIn("[string]$WorkerOutputDirectory = ''", self.script)
        self.assertIn("Worker-only mode requires one known", self.script)
        self.assertIn("exactly one executable", self.script)

    def test_worker_only_mode_skips_application_packaging_dependencies(self) -> None:
        self.assertIn("$pythonExe = $Python", self.script)
        self.assertIn("if (-not $WorkerOnly) {", self.script)
        self.assertIn("Hash-verified binary-wheel dependency installation failed", self.script)
        self.assertIn("FFmpeg distribution containing ffmpeg.exe", self.script)

    def test_worker_only_mode_builds_only_the_selected_component(self) -> None:
        worker_switch = self.script.index("switch ($WorkerVariant)")
        worker_switch_end = self.script.index("} else {", worker_switch)
        isolated_builds = self.script[worker_switch:worker_switch_end]
        for component in ("cpu", "dotprod", "cuda", "vulkan"):
            self.assertIn(f"'{component}'", isolated_builds)
        self.assertIn("Build-WorkerVariant -Variant 'arm-dotprod'", isolated_builds)
        self.assertIn("Build-WorkerVariant -Variant 'cuda'", isolated_builds)
        self.assertIn("Build-WorkerVariant -Variant 'vulkan'", isolated_builds)

    def test_worker_only_mode_validates_target_and_pe_architecture(self) -> None:
        self.assertIn(
            "A native $TargetArch build requires a native $TargetArch process",
            self.script,
        )
        self.assertIn("Get-PeMachine $workerSourcePath", self.script)
        self.assertIn("expectedPeMachine = if ($TargetArch -eq 'ARM64')", self.script)
        self.assertIn("Windows ARM64 CUDA must use the existing verified x64-host cross-build artifact", self.script)
        self.assertIn("The dot-product worker is supported only for native Windows ARM64", self.script)

    def test_worker_only_mode_exits_before_application_packaging(self) -> None:
        worker_output = self.script.index("WINDOWS_WORKER_COMPONENT=")
        worker_return = self.script.index("  return", worker_output)
        app_packaging = self.script.index("$stage = Join-Path $buildRoot 'stage'")
        self.assertLess(worker_return, app_packaging)
        self.assertIn("Refusing to overwrite an existing worker-only output", self.script)

    def test_full_bundle_worker_requirements_are_preserved(self) -> None:
        self.assertIn("Building required ARM64 dot-product worker", self.script)
        self.assertIn("if ($EnableCuda) {", self.script)
        self.assertIn("if ($EnableVulkan) {", self.script)
        self.assertIn("Required ARM64 dot-product worker is missing", self.script)
        self.assertIn("This release requires both CUDA and Vulkan worker builds", self.script)


    def test_worker_only_component_flags_are_provider_specific(self) -> None:
        self.assertIn("$expectedCuda = $WorkerVariant -eq 'cuda'", self.script)
        self.assertIn("$expectedVulkan = $WorkerVariant -eq 'vulkan'", self.script)
        self.assertIn("[bool]$EnableCuda -ne $expectedCuda", self.script)
        self.assertIn("[bool]$EnableVulkan -ne $expectedVulkan", self.script)

    def test_worker_only_output_has_architecture_and_hash_attestation(self) -> None:
        self.assertIn("Get-PeMachine $workerSourcePath", self.script)
        self.assertIn("WINDOWS_WORKER_PE_MACHINE=", self.script)
        self.assertIn("WINDOWS_WORKER_SHA256=$workerHash", self.script)
        self.assertIn("WINDOWS_WORKER_COMPONENT=$WorkerVariant", self.script)

    def test_worker_only_returns_before_packaging_and_resource_promotion(self) -> None:
        output_marker = self.script.index("WINDOWS_WORKER_COMPONENT=")
        early_return = self.script.index("  return", output_marker)
        app_stage = self.script.index("$stage = Join-Path $buildRoot 'stage'")
        pyinstaller = self.script.index("& $pythonExe @args $serverStaged")
        promotion = self.script.index("$promote = @(")
        self.assertLess(early_return, app_stage)
        self.assertLess(early_return, pyinstaller)
        self.assertLess(early_return, promotion)


if __name__ == "__main__":
    unittest.main()
