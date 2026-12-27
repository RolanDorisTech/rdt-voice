from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
BUILDER = ROOT / "rdt_connect/scripts/prepare-windows-bundle.ps1"


class WindowsPrebuiltWorkerPackageContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.source = BUILDER.read_text(encoding="utf-8")

    def test_package_builder_accepts_a_prebuilt_worker_component_directory(self) -> None:
        self.assertIn("[string]$PrebuiltWorkerComponentsDirectory = ''", self.source)
        self.assertIn("PrebuiltWorkerComponentsDirectory", self.source)

    def test_prebuilt_components_are_reverified_at_the_package_boundary(self) -> None:
        self.assertIn("windows_native_worker_component_artifact.py", self.source)
        self.assertIn("--inputs $inputsManifest", self.source)
        self.assertIn("--cache-dir $cacheDirectory", self.source)
        self.assertIn("--expected-architecture $TargetArch", self.source)
        self.assertIn("--expected-component $component", self.source)
        self.assertIn("Prebuilt Windows $TargetArch $component worker failed provenance", self.source)

    def test_x64_requires_cpu_cuda_and_vulkan_prebuilt_components(self) -> None:
        self.assertIn("@('cpu', 'cuda', 'vulkan')", self.source)

    def test_arm64_requires_cpu_dotprod_and_vulkan_but_not_native_cuda(self) -> None:
        self.assertIn("@('cpu', 'dotprod', 'vulkan')", self.source)
        self.assertIn("Windows ARM64 CUDA must use the existing verified x64-host cross-build artifact.", self.source)

    def test_full_package_worker_selection_reuses_each_verified_component(self) -> None:
        self.assertIn("$verifiedPrebuiltWorkerPaths['cpu']", self.source)
        self.assertIn("$verifiedPrebuiltWorkerPaths['cuda']", self.source)
        self.assertIn("$verifiedPrebuiltWorkerPaths['vulkan']", self.source)
        self.assertIn("$verifiedPrebuiltWorkerPaths['dotprod']", self.source)

    def test_worker_only_mode_rejects_package_prebuilt_inputs(self) -> None:
        self.assertIn(
            "$RequireGpuWorker -or $PrebuiltCudaWorker -or $PrebuiltCudaWorkerManifest -or $PrebuiltWorkerComponentsDirectory",
            self.source,
        )

    def test_worker_outputs_still_flow_through_existing_staging_collection(self) -> None:
        self.assertIn("foreach ($variant in $workers)", self.source)
        self.assertIn("Copy-Item -LiteralPath $workerSourcePath", self.source)
        self.assertIn("rdt_whisper_worker_cuda.exe", self.source)
        self.assertIn("rdt_whisper_worker_vulkan.exe", self.source)


    def test_verified_cached_cuda_worker_skips_nvcc_but_requires_runtime_staging(self) -> None:
        cache_verified = self.source.index("$verifiedPrebuiltWorkerPaths[$component] = $workerPath")
        guard = self.source.index(
            "$hasVerifiedPrebuiltCudaWorker = $hasPrebuiltCudaWorker -or $verifiedPrebuiltWorkerPaths.ContainsKey('cuda')"
        )
        worker_selection = self.source.index("$workers = @()", guard)
        self.assertLess(cache_verified, guard)
        self.assertLess(guard, worker_selection)
        self.assertIn("if ($EnableCuda -and -not $hasVerifiedPrebuiltCudaWorker)", self.source)
        self.assertIn("Get-Command nvcc", self.source[guard:worker_selection])

        runtime_start = self.source.index("if ($EnableCuda) {", self.source.index("Copy-Item -LiteralPath $workerSourcePath"))
        runtime_end = self.source.index("Copy-Item (Join-Path $FfmpegDir", runtime_start)
        runtime_block = self.source[runtime_start:runtime_end]
        self.assertIn("CUDA_PATH", runtime_block)
        self.assertIn("stage_cuda_runtime.py", runtime_block)
        self.assertIn("--platform windows", runtime_block)
        self.assertIn("--binary", runtime_block)

    def test_fresh_cuda_worker_build_still_requires_nvcc(self) -> None:
        guard = self.source.index(
            "$hasVerifiedPrebuiltCudaWorker = $hasPrebuiltCudaWorker -or $verifiedPrebuiltWorkerPaths.ContainsKey('cuda')"
        )
        worker_selection = self.source.index("$workers = @()", guard)
        block = self.source[guard:worker_selection]
        self.assertIn("if ($EnableCuda -and -not $hasVerifiedPrebuiltCudaWorker)", block)
        self.assertIn("Get-Command nvcc", block)
        self.assertIn("cuda_architecture_policy.py", block)


if __name__ == "__main__":
    unittest.main(verbosity=2)
