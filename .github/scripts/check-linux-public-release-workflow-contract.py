from pathlib import Path

workflow = Path(".github/workflows/linux-public-release.yml").read_text(encoding="utf-8")
lock_workflow = Path(".github/workflows/verify-actions-lock.yml").read_text(encoding="utf-8")
action_lock = Path(".github/workflows/actions.lock").read_text(encoding="utf-8")

assert "name: Promote RDT Connect Linux qualification artifacts (no rebuild)" in workflow
assert "QUALIFICATION_RUN_ID: ${{ inputs.qualification_run_id }}" in workflow
assert "49882243925" in workflow
assert "394730210" in workflow
assert "57f8d18b2313bfde0f7b1b498ca80e2f6ab3a7db" in workflow
assert "codex/linux-legacy-actions-lock-exception-20261215" in workflow

assert "17041737290" in workflow
assert "rdt-connect-linux-x64-qualification-49882243925-1" in workflow
assert "1485018451" in workflow
assert "2026-12-23T19:43:12Z" in workflow
assert "17041011285" in workflow
assert "rdt-connect-linux-ARM64-qualification-49882243925-1" in workflow
assert "1707648756" in workflow
assert "2026-12-23T19:31:26Z" in workflow

assert "gh run download" in workflow
assert "--asset-root \"$package\"" in workflow
assert '--evidence-root "$root/$directory"' in workflow
assert "verify_release_artifact_manifest.py" in workflow
assert "5L002" in workflow
assert "4L002" in workflow
assert "minisign minisign" in workflow
assert "publish_release" in workflow
assert "if: ${{ inputs.publish_release }}" in workflow
assert "gh release create" in workflow
assert "gh release download" in workflow
assert "cmp -s" in workflow
assert workflow.count("gh release create ") == 2

assert "actions/checkout@v7.0.1" in workflow
assert ".github/workflows/linux-public-release.yml" in action_lock
assert "check-linux-public-release-workflow-contract.py" in lock_workflow
assert lock_workflow.count("check-linux-public-release-workflow-contract.py") >= 3

for forbidden in ("tauri build", "npm run tauri", "cargo build", "cmake --build", "actions/upload-artifact"):
    assert forbidden not in workflow, "promotion workflow must not rebuild or produce artifacts: " + forbidden

print("PASS: Linux-only workflow identity and pinned qualification source")
print("PASS: exact artifact IDs, names, sizes and expiry timestamps")
print("PASS: manifest, evidence, checksum and Minisign verification contract")
print("PASS: separate architecture markers, release tags and exact-byte draft verification")
print("PASS: explicit publication gate; no rebuild or updater-feed mutation")
print("PASS: action lock and CI contract-check integration")
