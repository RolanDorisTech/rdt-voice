import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "rdt_connect/scripts/prepare-windows-bundle.ps1"


class WindowsWorkerBuildOutputContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = SCRIPT.read_text(encoding="utf-8")

    def test_native_process_inherits_visible_console_streams(self):
        self.assertIn("function Invoke-NativeVisibleProcess {", self.source)
        self.assertIn("$startInfo.UseShellExecute = $false", self.source)
        self.assertIn("$startInfo.RedirectStandardOutput = $false", self.source)
        self.assertIn("$startInfo.RedirectStandardError = $false", self.source)
        self.assertIn("$timeoutMilliseconds = [int]($TimeoutSeconds * 1000)", self.source)
        self.assertIn("$process.WaitForExit($timeoutMilliseconds)", self.source)
        self.assertIn("$process.Kill($true)", self.source)
        self.assertIn("return [int]$process.ExitCode", self.source)

    def test_cmake_configure_and_build_do_not_leak_output_into_function_return(self):
        self.assertIn(
            "$cmakeExitCode = Invoke-NativeVisibleProcess "
            "-FilePath $cmakeExecutable -ArgumentList $cmakeArgs",
            self.source,
        )
        self.assertIn(
            "$buildExitCode = Invoke-NativeVisibleProcess "
            "-FilePath $cmakeExecutable",
            self.source,
        )
        self.assertNotIn("  cmake @cmakeArgs\n", self.source)
        self.assertNotIn("  cmake --build $dir", self.source)

    def test_worker_executable_return_is_a_single_nonempty_path(self):
        self.assertIn(
            "if ([string]::IsNullOrWhiteSpace([string]$exe) -or",
            self.source,
        )
        self.assertIn("return [string]$exe", self.source)

    def test_worker_copy_rejects_empty_or_missing_paths_before_binding(self):
        start = self.source.index("foreach ($variant in $workers) {")
        end = self.source.index(
            "if ($hasPrebuiltCudaWorker)",
            start,
        )
        block = self.source[start:end]

        empty_guard = block.index("IsNullOrWhiteSpace($workerSourcePath)")
        exists_guard = block.index(
            "Test-Path -LiteralPath $workerSourcePath -PathType Leaf"
        )
        copy_call = block.index("Copy-Item -LiteralPath $workerSourcePath")

        self.assertLess(empty_guard, exists_guard)
        self.assertLess(exists_guard, copy_call)
        self.assertNotIn("Copy-Item -LiteralPath $variant.Path", block)


if __name__ == "__main__":
    unittest.main()
