from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "rdt_connect/scripts/prepare-windows-bundle.ps1"
SOURCE = SCRIPT.read_text(encoding="utf-8")


class WindowsPrebuiltVulkanSdkContractTests(unittest.TestCase):
    def test_sdk_is_required_at_vulkan_compile_time_not_package_entry(self):
        self.assertNotIn(
            "if ($EnableVulkan -and -not $env:VULKAN_SDK)",
            SOURCE,
        )
        start = SOURCE.index("function Build-WorkerVariant {")
        end = SOURCE.index("$verifiedPrebuiltWorkerPaths = @{}", start)
        build_function = SOURCE[start:end]
        guard = "if ($Vulkan -eq 'ON' -and -not $env:VULKAN_SDK)"
        self.assertEqual(build_function.count(guard), 1)
        self.assertLess(
            build_function.index(guard),
            build_function.index("$cmakeArgs = @("),
        )

    def test_verified_prebuilt_vulkan_worker_is_selected_before_build_fallback(self):
        start = SOURCE.index(
            "if ($EnableVulkan) {",
            SOURCE.index("$verifiedPrebuiltWorkerPaths = @{}"),
        )
        end = SOURCE.index(
            "# A release explicitly requiring GPU support",
            start,
        )
        branch = SOURCE[start:end]
        self.assertIn(
            "$verifiedPrebuiltWorkerPaths.ContainsKey('vulkan')",
            branch,
        )
        self.assertIn(
            "Build-WorkerVariant -Variant 'vulkan' -Cuda 'OFF' -Vulkan 'ON'",
            branch,
        )


if __name__ == "__main__":
    unittest.main()
