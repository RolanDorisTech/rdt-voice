from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "rdt_connect/scripts/qualify-windows-installed-package.ps1"


def test_optional_json_field_helper_uses_property_collection_lookup():
    source = SCRIPT.read_text(encoding="utf-8")
    start = source.index("    function Get-OptionalJsonFieldValue {")
    end = source.index("\n    $detectedLanguage =", start)
    helper = source[start:end]

    assert "$InputObject.PSObject.Properties[$Name]" in helper
    assert "if ($null -eq $InputObject)" in helper
    assert "if ($null -eq $property)" in helper
    assert "return $property.Value" in helper
    assert "$InputObject.$Name" not in helper


def test_optional_language_and_duration_fields_use_safe_helper():
    source = SCRIPT.read_text(encoding="utf-8")
    assert (
        '$detectedLanguage = Get-OptionalJsonFieldValue `\n'
        '        -InputObject $transcription -Name "language"'
    ) in source
    assert (
        '$audioDurationSeconds = Get-OptionalJsonFieldValue `\n'
        '        -InputObject $transcription -Name "duration_original"'
    ) in source
    assert (
        '$audioDurationSeconds = Get-OptionalJsonFieldValue `\n'
        '            -InputObject $transcription -Name "duration"'
    ) in source


def test_cpu_inference_and_segment_quality_gates_remain_required():
    source = SCRIPT.read_text(encoding="utf-8")
    assert 'Assert-ResponseSuccess -Response $transcriptionResponse -Label "TRANSCRIPTION"' in source
    assert '$transcriptNonempty' in source
    assert '$transcriptContentQualityVerified' in source
    assert "INSTALLED_CPU_TRANSCRIPTION_SEGMENTS_MISSING" in source
    assert "INSTALLED_CPU_TRANSCRIPTION_TIMESTAMP_INVALID" in source
    assert '$report.transcription["segment_timestamps_valid"] = $true' in source
    assert "transcript_text_recorded = $false" in source
