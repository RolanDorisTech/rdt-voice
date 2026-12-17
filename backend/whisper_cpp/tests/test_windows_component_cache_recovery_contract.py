from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[3]
WORKFLOWS = {
    "windows-x64-installer.yml": ("x64", ("cpu", "cuda", "vulkan")),
    "windows-arm64-installer.yml": ("arm64", ("cpu", "dotprod", "vulkan")),
}


def package_steps(filename):
    document = yaml.safe_load(
        (ROOT / ".github" / "workflows" / filename).read_text(encoding="utf-8")
    )
    return document["jobs"]["package"]["steps"]


def steps_by_id(filename):
    return {
        step["id"]: step
        for step in package_steps(filename)
        if step.get("id")
    }


def test_component_cache_save_keys_are_distinct_and_recoverable_by_prefix():
    for filename, (architecture, components) in WORKFLOWS.items():
        by_id = steps_by_id(filename)
        for component in components:
            prefix = f"worker_{architecture}_{component}"
            restore = by_id[f"{prefix}_cache_restore"]
            save = by_id[f"{prefix}_cache_save"]
            recovery = by_id[f"{prefix}_cache_save_recovery"]

            assert restore["uses"] == "actions/cache/restore@v6.1.0"
            assert save["uses"] == "actions/cache/save@v6.1.0"
            assert recovery["uses"] == "actions/cache/save@v6.1.0"

            assert restore["with"]["path"] == save["with"]["path"]
            assert restore["with"]["path"] == recovery["with"]["path"]

            assert "worker_key" in restore["with"]["key"]
            assert "worker_restore_prefix" in restore["with"]["restore-keys"]
            assert restore["with"]["key"] == save["with"]["key"]
            assert recovery["with"]["key"].endswith("-recovery-${{ github.run_id }}-${{ github.run_attempt }}")
            assert save["with"]["key"] != recovery["with"]["key"]
            assert f"/{architecture}/{component}" in restore["with"]["path"]


def test_package_requires_independent_final_stage_verification_and_durable_fallback():
    for filename, (architecture, components) in WORKFLOWS.items():
        by_id = steps_by_id(filename)
        readiness = by_id["worker_readiness"]["run"]

        assert "$check.StageVerify -ne 'success'" in readiness
        assert "$check.CacheVerify -ne 'success'" in readiness
        assert "$check.CacheSave -ne 'success'" in readiness
        assert "$check.CacheSaveRecovery -ne 'success'" in readiness
        assert "$check.ArtifactFallback -ne 'success'" in readiness
        assert "Final staged worker failed independent verification" in readiness
        assert "no durable cache or run-artifact fallback" in readiness

        package = by_id["backend-bundle-build"]
        assert "steps.worker_readiness.outcome == 'success'" in package["if"]
        assert "PrebuiltWorkerComponentsDirectory" in package["run"]

        for component in components:
            prefix = f"worker_{architecture}_{component}"
            stage = by_id[f"{prefix}_stage"]
            verify = by_id[f"{prefix}_stage_verify"]
            fallback = by_id[f"{prefix}_artifact_fallback"]

            assert "rdt-prebuilt-worker-components/" + component in stage["run"]
            assert "steps." + prefix + "_stage.outcome == 'success'" in verify["if"]
            assert "--cache-dir $stage" in verify["run"]
            assert "--expected-repository $env:GITHUB_REPOSITORY" in verify["run"]
            assert "--expected-ref $env:GITHUB_REF" in verify["run"]

            assert fallback["uses"] == "actions/upload-artifact@v7.0.2"
            assert "steps." + prefix + "_stage_verify.outcome == 'success'" in fallback["if"]
            assert "steps." + prefix + "_publish_verify.outcome == 'success'" in fallback["if"]
            assert fallback["with"]["if-no-files-found"] == "error"
            assert fallback["with"]["retention-days"] == 90


def test_native_cmake_checkpoint_save_policy_is_target_specific_and_worker_gates_remain_strict():
    for filename in WORKFLOWS:
        by_id = steps_by_id(filename)
        primary = by_id["native_build_checkpoint_save"]
        recovery = by_id["native_build_checkpoint_save_recovery"]
        readiness = by_id["worker_readiness"]["run"]
        is_arm64 = filename == "windows-arm64-installer.yml"

        assert primary["uses"] == "actions/cache/save@v6.1.0"
        assert recovery["uses"] == "actions/cache/save@v6.1.0"
        assert primary["with"]["path"] == recovery["with"]["path"]
        assert recovery["with"]["key"].endswith("-recovery")
        assert "native_build_checkpoint_save.outcome != 'success'" in recovery["if"]
        assert "native_build_checkpoint_stamp.outputs.saved == 'true'" in recovery["if"]

        strict_stamp_gate = "$stampOutcome -ne 'success'" in readiness
        strict_save_gate = (
            "$saveOutcome -ne 'success' -and $recoveryOutcome -ne 'success'"
            in readiness
        )
        strict_failure_message = (
            "resumable CMake checkpoint was not stamped and durably saved"
            in readiness
        )

        assert strict_stamp_gate == is_arm64
        assert strict_save_gate == is_arm64
        assert strict_failure_message == is_arm64

        assert "Required worker component was not staged:" in readiness
        assert "Required worker file is missing:" in readiness
        assert "Final staged worker failed independent verification:" in readiness
        durable_gate = "has no durable cache or run-artifact fallback."
        assert durable_gate in readiness
        assert readiness.index(durable_gate) < readiness.index("$buildAttempts")

        if is_arm64:
            assert "if ($stampOutcome -ne 'success' -or" in readiness
            assert "throw" in readiness
        else:
            assert "$checkpointSaved =" in readiness
            assert "Write-Warning" in readiness
            assert "WINDOWS_X64_CMAKE_CHECKPOINT=BEST_EFFORT_SAVE_UNAVAILABLE" in readiness
            assert "WINDOWS_X64_CMAKE_CHECKPOINT=RESUMABLE_STATE_SAVED" in readiness

def test_component_cache_provenance_uses_called_workflow_identity():
    for filename, (architecture, components) in WORKFLOWS.items():
        workflow_path = f".github/workflows/{filename}"
        expected_ref = (
            "${{ format('{0}/"
            + workflow_path
            + "@{1}', github.repository, github.ref) }}"
        )
        by_id = steps_by_id(filename)

        for component in components:
            step = by_id[f"worker_{architecture}_{component}_inputs"]
            env = step["env"]
            assert env["RDT_WORKFLOW_FILE_PATH"] == workflow_path
            assert env["RDT_WORKFLOW_REPOSITORY"] == "${{ github.repository }}"
            assert env["RDT_WORKFLOW_REF"] == expected_ref
            assert env["RDT_WORKFLOW_SHA"] == "${{ github.sha }}"
