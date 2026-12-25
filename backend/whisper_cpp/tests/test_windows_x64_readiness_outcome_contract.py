from pathlib import Path
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[3]
WORKFLOW = ROOT / ".github/workflows/windows-x64-installer.yml"


class WindowsX64ReadinessOutcomeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = yaml.load(
            WORKFLOW.read_text(encoding="utf-8"),
            Loader=yaml.BaseLoader,
        )
        cls.steps = cls.doc["jobs"]["package"]["steps"]
        cls.by_id = {
            step["id"]: step for step in cls.steps if step.get("id")
        }
        cls.readiness_script = cls.by_id["worker_readiness"]["run"]

    def test_strict_cache_input_is_boolean_and_enabled_by_default(self):
        for event in ("workflow_call", "workflow_dispatch"):
            flag = self.doc["on"][event]["inputs"][
                "require_worker_component_cache_hits"
            ]
            self.assertEqual(flag["type"], "boolean")
            self.assertEqual(flag["default"], "true")

    def test_component_readiness_uses_real_actions_outputs(self):
        for component in ("cpu", "cuda", "vulkan"):
            restore = f"worker_x64_{component}_cache_restore"
            verify = f"worker_x64_{component}_cache_verify"
            build = f"worker_x64_{component}_build"
            stage = f"worker_x64_{component}_stage_verify"
            save = f"worker_x64_{component}_cache_save"
            recovery = f"worker_x64_{component}_cache_save_recovery"
            fallback = f"worker_x64_{component}_artifact_fallback"

            self.assertIn("actions/cache/restore@", self.by_id[restore]["uses"])
            self.assertIn("outputs.cache-hit == 'true'", self.by_id[verify]["if"])
            self.assertIn(
                "inputs.require_worker_component_cache_hits != true",
                self.by_id[build]["if"],
            )

            expected = {
                "CacheRestore": f"${{{{ steps.{restore}.outcome }}}}",
                "CacheHit": f"${{{{ steps.{restore}.outputs.cache-hit }}}}",
                "CacheVerify": f"${{{{ steps.{verify}.outcome }}}}",
                "CacheSave": f"${{{{ steps.{save}.outcome }}}}",
                "CacheSaveRecovery": f"${{{{ steps.{recovery}.outcome }}}}",
                "ArtifactFallback": f"${{{{ steps.{fallback}.outcome }}}}",
                "Build": f"${{{{ steps.{build}.outcome }}}}",
                "StageVerify": f"${{{{ steps.{stage}.outcome }}}}",
            }
            for field, expression in expected.items():
                self.assertIn(f"{field}='{expression}'", self.readiness_script)

            marker = f"WINDOWS_WORKER_FINAL_STAGE_VERIFIED=x64/{component}"
            self.assertIn(marker, self.by_id[stage]["run"])

    def test_report_exposes_restore_and_hit_and_preserves_strict_gate(self):
        self.assertIn(
            "Format-Table Component, CacheRestore, CacheHit, StageVerify",
            self.readiness_script,
        )
        self.assertIn("$check.CacheHit -ne 'true'", self.readiness_script)
        self.assertNotIn("CacheHit=''", self.readiness_script)
        self.assertNotIn("StageVerify='skipped'", self.readiness_script)


if __name__ == "__main__":
    unittest.main()
