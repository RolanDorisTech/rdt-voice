from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "rdt_connect" / "scripts" / "qualify-windows-installed-package.ps1"


def _source() -> str:
    return SCRIPT.read_text(encoding="utf-8")


def test_optional_transcription_metadata_uses_safe_property_lookup():
    source = _source()
    assert "function Get-OptionalJsonFieldValue {" in source
    assert "$InputObject.PSObject.Properties[$Name]" in source
    assert "if ($null -eq $property)" in source
    assert (
        'Get-OptionalJsonFieldValue `\n'
        '        -InputObject $transcription -Name "language"'
    ) in source
    assert (
        'Get-OptionalJsonFieldValue `\n'
        '        -InputObject $transcription -Name "duration_original"'
    ) in source
    assert (
        'Get-OptionalJsonFieldValue `\n'
        '            -InputObject $transcription -Name "duration"'
    ) in source
    assert "$transcription.language" not in source
    assert "$transcription.duration_original" not in source


def test_optional_metadata_does_not_replace_required_transcript_validation():
    source = _source()
    required = (
        "$transcription.text",
        "$transcription.segments",
        "INSTALLED_CPU_TRANSCRIPT_QUALITY_MINIMUM_CONTENT_NOT_MET",
        "INSTALLED_CPU_TRANSCRIPTION_SEGMENTS_MISSING",
        "INSTALLED_CPU_TRANSCRIPTION_TIMESTAMP_INVALID",
        "INSTALLED_CPU_POST_INFERENCE_HEALTH_NOT_VERIFIED",
        "INSTALLED_INFERENCE_PROVIDER_NOT_CPU",
        "INSTALLED_INFERENCE_WORKER_VARIANT_NOT_PORTABLE_CPU",
        "INSTALLED_CPU_WORKER_IDENTITY_MISSING",
        "INSTALLED_CPU_WORKER_PATH_MISMATCH",
        "$report.actual_inference_completed = $true",
    )
    for token in required:
        assert token in source, f"required qualification gate missing: {token}"


def test_transcript_content_remains_unrecorded_in_evidence():
    source = _source()
    assert "transcript_text_recorded = $false" in source
    assert "transcript_character_count = $transcriptCharacterCount" in source
    assert "transcript_word_count = $transcriptWordCount" in source


def test_multilingual_smoke_request_uses_automatic_language_detection():
    source = _source()
    request_start = source.index("$multipart = [System.Net.Http.MultipartFormDataContent]::new()")
    request_end = source.index("$multipart.Add($audioContent", request_start)
    request = source[request_start:request_end]
    assert '[System.Net.Http.StringContent]::new("whisper-1")' in request
    assert '"language"' not in request
    assert '[System.Net.Http.StringContent]::new("en")' not in request


def test_multilingual_transcript_quality_is_language_independent():
    source = _source()
    assert 'content_profile = "multilingual_smoke"' in source
    assert "minimumTranscriptContentCharacters = 12" in source
    assert r"'[\p{L}\p{N}]'" in source
    assert "INSTALLED_CPU_TRANSCRIPT_QUALITY_MINIMUM_CONTENT_NOT_MET" in source
    assert "$hasQuick" not in source
    assert "$hasFox" not in source
