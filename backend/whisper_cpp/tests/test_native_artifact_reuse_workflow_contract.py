#!/usr/bin/env python3
"""Static contract tests for cross-run native artifact reuse workflows."""
from pathlib import Path
ROOT = Path(__file__).resolve().parents[3]
LOCK = (ROOT / ".github/workflows/actions.lock").read_text()
CASES = {
    ".github/workflows/windows-port-check.yml": {
        "input": "reuse_run_id",
        "selector": "validate_native_artifact_run.py select", "stage": "validate_native_artifact_run.py stage",
        "workflow": "RDT Connect Windows Port Check", "job": "windows-architecture-check",
        "retention": "retention-days: 7",
    },
    ".github/workflows/linux-port-check.yml": {
        "input": "reuse_run_id",
        "selector": "validate_native_artifact_run.py select", "stage": "validate_native_artifact_run.py stage",
        "workflow": "RDT Connect Linux native build check", "job": "linux-app-build",
        "retention": "retention-days: 7",
    },
}
for relative, expected in CASES.items():
    text = (ROOT / relative).read_text()
    for key in ("input", "selector", "stage", "workflow", "job", "retention"):
        assert expected[key] in text, f"{relative}: missing {key} contract"
    assert "actions: read" in text
    assert "github.event_name != 'pull_request'" in text
    assert "steps.reuse_candidate.outputs.run_id" in text
    assert "run-id: ${{ steps.reuse_candidate.outputs.run_id }}" in text
    assert "REQUESTED_SOURCE_RUN_ID: ${{ inputs.reuse_run_id }}" in text
    assert "SOURCE_RUN_ID: ${{ steps.reuse_candidate.outputs.run_id }}" in text
    assert "inputs.reuse_run_id != ''" not in text
    assert "continue-on-error: true" in text
    assert "steps.reuse.outputs.reused != 'true'" in text
    assert "native_build_artifact.py snapshot" in text
    assert "native_build_artifact.py verify-snapshot" in text
    assert "--source-fingerprint-snapshot" in text
    assert text.index("Snapshot prepared") < text.index("Find reusable")
    assert text.index("Find reusable") < text.index("Compile")
    assert text.index("Compile") < text.index("Verify prepared")
    assert text.index("Verify prepared") < text.index("Write native")
    assert "REUSED_FROM_MANIFEST_SHA256" in text
    assert "--reused-from-manifest-sha256" in text
    download_actions = {
        line.strip().split("uses:", 1)[1].strip()
        for line in text.splitlines()
        if line.strip().startswith("uses: actions/download-artifact@")
    }
    assert download_actions, f"{relative}: missing pinned artifact-download action"
    for action in download_actions:
        assert action in LOCK, f"{relative}: {action} is not pinned in actions.lock"
    print("PASS:", relative)
print("PASS: cross-run workflow reuse contract")

helper = (ROOT / "rdt_connect/scripts/validate_native_artifact_run.py").read_text()
assert "compile was skipped without a successful verified-reuse step" in helper
assert "select_latest_candidate" in helper
assert 'select.add_argument("--source-run-id", default="")' in helper
assert "os.chmod(target_abs, 0o755)" in helper
print("PASS: chained reuse lineage and Linux executable permissions")
