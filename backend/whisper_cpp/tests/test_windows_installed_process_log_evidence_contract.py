from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[3]
HELPER = ROOT / "rdt_connect/scripts/qualify-windows-installed-package.ps1"
MANIFEST = ROOT / "rdt_connect/scripts/release_artifact_manifest.py"


class WindowsInstalledProcessLogEvidenceContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = HELPER.read_text(encoding="utf-8")
        start = source.index("function Invoke-BoundedNativeProcess")
        end = source.index("function Get-FreeLoopbackPort", start)
        cls.wrapper = source[start:end]

    def test_silent_processes_get_nonempty_structured_header(self):
        self.assertIn("RDT_NATIVE_PROCESS_LOG_V1", self.wrapper)
        self.assertIn('"label=$logLabel"', self.wrapper)
        self.assertIn('"executable=$([System.IO.Path]::GetFileName($FilePath))"', self.wrapper)
        self.assertIn('"argument_count=$(@($Arguments).Count)"', self.wrapper)
        self.assertIn('"timeout_seconds=$TimeoutSeconds"', self.wrapper)
        self.assertIn("started_utc=$(", self.wrapper)
        self.assertIn("WriteAllText(", self.wrapper)

    def test_result_metadata_is_appended_inside_finally(self):
        self.assertLess(
            self.wrapper.index("} finally {"),
            self.wrapper.index("RDT_NATIVE_PROCESS_RESULT_V1"),
        )
        self.assertIn("process_started=$processStarted", self.wrapper)
        self.assertIn("exit_code=$exitCodeText", self.wrapper)
        self.assertIn("timed_out=$processTimedOut", self.wrapper)
        self.assertIn("duration_ms=$($stopwatch.ElapsedMilliseconds)", self.wrapper)
        self.assertIn("completed_utc=", self.wrapper)
        self.assertIn("AppendAllText(", self.wrapper)

    def test_start_timeout_and_failure_states_are_recorded(self):
        self.assertIn("$processStarted = $true", self.wrapper)
        self.assertIn("$processTimedOut = $true", self.wrapper)
        self.assertIn("$processFailure = $_.Exception.Message", self.wrapper)
        self.assertIn('"failure=$safeFailure"', self.wrapper)

    def test_live_stdout_and_stderr_capture_is_preserved(self):
        self.assertIn("$process.StandardOutput.ReadLineAsync()", self.wrapper)
        self.assertIn("$process.StandardError.ReadLineAsync()", self.wrapper)
        self.assertIn("Write-Host $line", self.wrapper)
        self.assertIn("Write-Host $line -ForegroundColor Yellow", self.wrapper)
        self.assertIn('"[stderr] " + $line', self.wrapper)

    def test_metadata_does_not_record_raw_arguments(self):
        header = self.wrapper.split("$logHeader = @(", 1)[1].split('"output_follows="', 1)[0]
        self.assertIn('"argument_count=$(@($Arguments).Count)"', header)
        self.assertNotIn("$Arguments -join", header)
        self.assertNotIn('"arguments=$Arguments"', header)

    def test_manifest_still_rejects_zero_byte_evidence(self):
        source = MANIFEST.read_text(encoding="utf-8")
        self.assertIn('if record["size_bytes"] <= 0', source)
        self.assertIn("qualification evidence contains empty", source)


if __name__ == "__main__":
    unittest.main()
