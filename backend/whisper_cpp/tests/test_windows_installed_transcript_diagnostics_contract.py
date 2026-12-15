from pathlib import Path

QUALIFIER = (
    Path(__file__).resolve().parents[3]
    / "rdt_connect/scripts/qualify-windows-installed-package.ps1"
)


def test_safe_multilingual_quality_metrics_are_recorded_before_quality_gate():
    source = QUALIFIER.read_text(encoding="utf-8")
    report = source.index("$report.transcription = [ordered]@{")
    gate = source.index(
        'throw "INSTALLED_CPU_TRANSCRIPT_QUALITY_MINIMUM_CONTENT_NOT_MET"'
    )
    assert report < gate
    for field in (
        "transcript_nonempty = $transcriptNonempty",
        "transcript_character_count = $transcriptCharacterCount",
        "transcript_word_count = $transcriptWordCount",
        'content_profile = "multilingual_smoke"',
        "transcript_content_character_count = $transcriptContentCharacterCount",
        "minimum_transcript_content_characters = $minimumTranscriptContentCharacters",
        "transcript_content_quality_verified = $transcriptContentQualityVerified",
        "segment_count = $segments.Count",
        "segment_timestamps_valid = $false",
        "audio_duration_seconds = $audioDurationSeconds",
        "transcript_text_recorded = $false",
    ):
        assert field in source


def test_segment_timestamp_success_is_recorded_only_after_validation():
    source = QUALIFIER.read_text(encoding="utf-8")
    validation = source.index("foreach ($segment in $segments)")
    success = source.index(
        '$report.transcription["segment_timestamps_valid"] = $true'
    )
    assert validation < success
    assert "INSTALLED_CPU_TRANSCRIPTION_SEGMENTS_MISSING" in source
    assert "INSTALLED_CPU_TRANSCRIPTION_TIMESTAMP_INVALID" in source


def test_multilingual_gate_keeps_installed_cpu_inference_requirements():
    source = QUALIFIER.read_text(encoding="utf-8")
    assert (
        "if (-not $transcriptNonempty -or -not $transcriptContentQualityVerified)"
        in source
    )
    assert "INSTALLED_CPU_POST_INFERENCE_HEALTH_NOT_VERIFIED" in source
    assert "INSTALLED_INFERENCE_PROVIDER_NOT_CPU" in source
    assert "INSTALLED_CPU_WORKER_IDENTITY_MISMATCH" in source
    assert "transcript_text_recorded = $false" in source
    assert "$hasQuick" not in source
    assert "$hasFox" not in source
    assert "Write-Host $transcriptText" not in source
    assert "Write-Output $transcriptText" not in source
