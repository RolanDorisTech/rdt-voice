import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
QUALIFIER = ROOT / "rdt_connect/scripts/qualify-windows-installed-package.ps1"


class WindowsInstalledTranscriptDiagnosticsContractTests(unittest.TestCase):
    def test_safe_quality_metrics_are_recorded_before_strict_quality_gate(self):
        script = QUALIFIER.read_text(encoding="utf-8")
        report = script.index("$report.transcription = [ordered]@{")
        gate = script.index('throw "INSTALLED_CPU_TRANSCRIPT_QUALITY_ANCHOR_MISSING"')
        self.assertLess(report, gate)

        for field in (
            "http_status = $transcriptionStatusCode",
            "elapsed_ms = [Math]::Round($inferenceStart.Elapsed.TotalMilliseconds, 1)",
            "transcript_nonempty = $transcriptNonempty",
            "transcript_character_count = $transcriptCharacterCount",
            "transcript_word_count = $transcriptWordCount",
            "detected_language = [string]$transcription.language",
            "quick_anchor_verified = $hasQuick",
            "fox_anchor_verified = $hasFox",
            "missing_quality_anchors = @($missingQualityAnchors)",
            "segment_count = $segments.Count",
            "segment_timestamps_valid = $false",
            "audio_duration_seconds = $transcription.duration_original",
            "transcript_text_recorded = $false",
        ):
            self.assertIn(field, script)

    def test_segment_timestamp_success_is_recorded_only_after_validation(self):
        script = QUALIFIER.read_text(encoding="utf-8")
        validation_loop = script.index("foreach ($segment in $segments)")
        timestamp_success = script.index(
            '$report.transcription["segment_timestamps_valid"] = $true'
        )
        post_inference_health = script.index(
            '$finalResponse = $httpClient.GetAsync("$base/health")'
        )
        self.assertLess(validation_loop, timestamp_success)
        self.assertLess(timestamp_success, post_inference_health)

    def test_strict_quality_gate_and_no_transcript_content_logging_remain(self):
        script = QUALIFIER.read_text(encoding="utf-8")
        self.assertIn("$hasQuick = $transcriptText -match '(?i)\\bquick\\b'", script)
        self.assertIn("$hasFox = $transcriptText -match '(?i)\\bfox\\b'", script)
        self.assertIn(
            'if ([string]::IsNullOrWhiteSpace($transcriptText) -or -not $hasQuick -or -not $hasFox)',
            script,
        )
        self.assertIn('throw "INSTALLED_CPU_TRANSCRIPT_QUALITY_ANCHOR_MISSING"', script)
        self.assertNotIn("transcript_text = $transcriptText", script)
        self.assertNotIn("Write-Host $transcriptText", script)
        self.assertNotIn("Write-Output $transcriptText", script)


if __name__ == "__main__":
    unittest.main()
