#!/usr/bin/env python3
"""Static contract tests for cross-run native artifact reuse workflows."""
from pathlib import Path
ROOT = Path(__file__).resolve().parents[3]
LOCK = (ROOT / ".github/workflows/actions.lock").read_text()
CASES = {
    ".github/workflows/windows-port-check.yml": {
        "input": "reuse_run_id", "download": "actions/download-artifact@v7.0.0",
        "selector": "validate_native_artifact_run.py select", "stage": "validate_native_artifact_run.py stage",
        "workflow": "RDT Connect Windows Port Check", "job": "windows-architecture-check",
        "retention": "retention-days: 7",
    },
    ".github/workflows/linux-port-check.yml": {
        "input": "reuse_run_id", "download": "actions/download-artifact@v7.0.0",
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
    assert "continue-on-error: true" in text
    assert "steps.reuse.outputs.reused != 'true'" in text
    assert "REUSED_FROM_MANIFEST_SHA256" in text
    assert "--reused-from-manifest-sha256" in text
    assert expected["download"] in LOCK
    print("PASS:", relative)
print("PASS: cross-run workflow reuse contract")

helper = (ROOT / "rdt_connect/scripts/validate_native_artifact_run.py").read_text()
assert "compile was skipped without a successful verified-reuse step" in helper
assert "os.chmod(target_abs, 0o755)" in helper
print("PASS: chained reuse lineage and Linux executable permissions")
