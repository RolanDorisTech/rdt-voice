from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
QUALIFIER = ROOT / "rdt_connect/scripts/qualify-windows-installed-package.ps1"
SOURCE = QUALIFIER.read_text(encoding="utf-8")
START = SOURCE.index("$cleanupCompleted = $true")
END = SOURCE.index("foreach ($key in @($savedEnvironment.Keys))", START)
CLEANUP = SOURCE[START:END]


def test_ownership_marker_guard_precedes_recursive_cleanup():
    marker_check = CLEANUP.index("if ($markerValue -ne $runTag)")
    marker_failure = CLEANUP.index("OWNERSHIP_MARKER_MISMATCH")
    deletion_loop = CLEANUP.index("$pathRemoved = $false")
    assert marker_check < marker_failure < deletion_loop
    assert "Remove-Item -LiteralPath $marker -Force" in CLEANUP


def test_recursive_cleanup_retries_transient_deletion_races():
    assert "for ($cleanupAttempt = 1; $cleanupAttempt -le 5; $cleanupAttempt++)" in CLEANUP
    assert "Remove-Item -LiteralPath $path -Recurse -Force -ErrorAction Stop" in CLEANUP
    assert "Owned cleanup retry $cleanupAttempt/5" in CLEANUP
    assert "Start-Sleep -Milliseconds (250 * $cleanupAttempt)" in CLEANUP


def test_cleanup_requires_owned_root_to_be_absent():
    assert "if (-not $pathRemoved -and (Test-Path -LiteralPath $path))" in CLEANUP
    assert "QUALIFICATION_TEMP_PATH_REMAINS_AFTER_CLEANUP" in CLEANUP
    assert "QUALIFICATION_TEMP_PATH_CLEANUP_FAILED" in CLEANUP
    assert "$cleanupCompleted = $false" in CLEANUP


def test_persistent_cleanup_failure_still_fails_qualification():
    assert "if (-not $serverStopped -or -not $cleanupCompleted)" in SOURCE
    assert '$report.outcome = "FAIL_CLEANUP"' in SOURCE


def test_pass_outcome_is_deferred_until_cleanup_and_final_evidence_write():
    provisional = SOURCE.index('$report.outcome = "INCOMPLETE_CLEANUP"')
    initial_persist = SOURCE.index(
        "# Persist diagnostic evidence before removing the isolated installation/cache."
    )
    first_persist_call = SOURCE.index("& $persistReport", initial_persist)
    cleanup_start = SOURCE.index("$cleanupCompleted = $true")
    final_pass = SOURCE.index(
        '$report.outcome = "PASS_REAL_INSTALLED_CPU_INFERENCE"',
        cleanup_start,
    )
    finalizer_start = SOURCE.index(
        "# A qualification cannot pass unless its final cleanup and process state is persisted."
    )
    final_persist_call = SOURCE.index("& $persistReport", finalizer_start)

    assert provisional < initial_persist < first_persist_call
    assert first_persist_call < cleanup_start < final_pass < final_persist_call


def test_final_evidence_persistence_failure_fails_qualification():
    finalizer_start = SOURCE.index(
        "# A qualification cannot pass unless its final cleanup and process state is persisted."
    )
    finalizer_end = SOURCE.index(
        "if (-not $qualificationSucceeded -or -not $evidenceFinalized)",
        finalizer_start,
    )
    finalizer = SOURCE[finalizer_start:finalizer_end]

    assert "$evidenceFinalized = $true" in finalizer
    assert "$evidenceFinalized = $false" in finalizer
    assert "$qualificationSucceeded = $false" in finalizer
    assert '$report.outcome = "FAIL_EVIDENCE_PERSIST"' in finalizer
    assert "Final qualification evidence persistence failed:" in finalizer
    assert 'throw "WINDOWS_INSTALLED_PACKAGE_QUALIFICATION_FAILED"' in SOURCE[
        finalizer_end:
    ]
