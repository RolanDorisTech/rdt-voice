import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
X64 = ROOT / ".github/workflows/windows-x64-installer.yml"
ARM64 = ROOT / ".github/workflows/windows-arm64-installer.yml"


class WindowsX64CheckpointBestEffortContractTests(unittest.TestCase):
    def test_x64_component_verification_and_durable_fallback_remain_strict(self):
        workflow = X64.read_text(encoding="utf-8")
        table = workflow.index("$checks = @(")
        loop = workflow.index("foreach ($check in $checks)", table)
        build_attempts = workflow.index(
            "$buildAttempts = @($checks | Where-Object { $_.Build -ne 'skipped' })"
        )
        component_checks = workflow[loop:build_attempts]

        self.assertIn("$check.StageVerify -ne 'success'", component_checks)
        self.assertIn("$check.CacheVerify -ne 'success'", component_checks)
        self.assertIn("$check.CacheSave -ne 'success'", component_checks)
        self.assertIn("$check.CacheSaveRecovery -ne 'success'", component_checks)
        self.assertIn("$check.ArtifactFallback -ne 'success'", component_checks)
        self.assertIn("Final staged worker failed independent verification", component_checks)
        self.assertIn("no durable cache or run-artifact fallback", component_checks)

        for component in ("cpu", "cuda", "vulkan"):
            self.assertIn(f"Component='{component}'", workflow[table:loop])

    def test_x64_checkpoint_is_best_effort_after_all_component_gates(self):
        workflow = X64.read_text(encoding="utf-8")
        component_gate = workflow.index("foreach ($check in $checks)")
        start = workflow.index(
            "$buildAttempts = @($checks | Where-Object { $_.Build -ne 'skipped' })"
        )
        ready = workflow.index("Write-Host 'WINDOWS_X64_WORKER_SET_READY='")
        checkpoint = workflow[start:ready]

        self.assertLess(component_gate, start)
        self.assertIn("native_build_checkpoint_stamp.outcome", checkpoint)
        self.assertIn("native_build_checkpoint_save.outcome", checkpoint)
        self.assertIn("native_build_checkpoint_save_recovery.outcome", checkpoint)
        self.assertIn("Write-Warning", checkpoint)
        self.assertIn("WINDOWS_X64_CMAKE_CHECKPOINT=BEST_EFFORT_SAVE_UNAVAILABLE", checkpoint)
        self.assertIn("WINDOWS_X64_CMAKE_CHECKPOINT=RESUMABLE_STATE_SAVED", checkpoint)
        self.assertNotIn("throw ", checkpoint)
        self.assertNotIn(
            "A native component build was attempted but its resumable CMake checkpoint",
            checkpoint,
        )

    def test_x64_checkpoint_save_and_recovery_steps_remain_configured(self):
        workflow = X64.read_text(encoding="utf-8")
        self.assertIn("id: native_build_checkpoint_stamp", workflow)
        self.assertIn("id: native_build_checkpoint_save", workflow)
        self.assertIn("id: native_build_checkpoint_save_recovery", workflow)
        self.assertIn("uses: actions/cache/save@v6.1.0", workflow)
        self.assertIn("steps.native_build_checkpoint_stamp.outputs.saved == 'true'", workflow)
        self.assertIn("steps.native_build_checkpoint_save.outcome != 'success'", workflow)

    def test_windows_arm64_checkpoint_is_best_effort_after_verified_workers(self):
        workflow = ARM64.read_text(encoding="utf-8")
        self.assertIn("if ($check.StageVerify -ne 'success')", workflow)
        self.assertIn(
            "Worker $($check.Component) has no durable cache or run-artifact fallback.",
            workflow,
        )
        self.assertIn(
            "CMake resume checkpoint was not saved; all required workers have passed independent verification",
            workflow,
        )
        self.assertIn(
            "WINDOWS_ARM64_CMAKE_CHECKPOINT=BEST_EFFORT_SAVE_UNAVAILABLE",
            workflow,
        )
        self.assertIn(
            "WINDOWS_ARM64_CMAKE_CHECKPOINT=NOT_REQUIRED_NO_COMPONENT_BUILDS",
            workflow,
        )
        self.assertNotIn(
            "resumable CMake checkpoint was not stamped and durably saved",
            workflow,
        )
