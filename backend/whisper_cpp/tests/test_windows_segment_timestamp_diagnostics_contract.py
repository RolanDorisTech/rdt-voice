from pathlib import Path

SOURCE = (
    Path(__file__).resolve().parents[3]
    / "rdt_connect/scripts/qualify-windows-installed-package.ps1"
).read_text(encoding="utf-8")


def test_timestamp_metrics_start_unchecked():
    assert "segment_timestamps_checked = $false" in SOURCE
    assert "segment_timestamps_valid = $false" in SOURCE


def test_timestamp_attempt_is_recorded_before_loop_and_success_after_validation():
    missing = SOURCE.index("if ($segments.Count -eq 0) {")
    checked = SOURCE.index(
        '$report.transcription["segment_timestamps_checked"] = $true'
    )
    loop = SOURCE.index("foreach ($segment in $segments)", checked)
    invalid = SOURCE.index("INSTALLED_CPU_TRANSCRIPTION_TIMESTAMP_INVALID", loop)
    valid = SOURCE.index(
        '$report.transcription["segment_timestamps_valid"] = $true',
        invalid,
    )
    assert missing < checked < loop < invalid < valid
