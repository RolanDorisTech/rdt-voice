from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[3]


def verifier_step(workflow: str, architecture: str, component: str) -> str:
    marker = f"id: worker_{architecture}_{component}_cache_verify"
    if workflow.count(marker) != 1:
        raise AssertionError(f"Expected one verifier step: {architecture}/{component}")
    marker_index = workflow.index(marker)
    display_arch = "x64" if architecture == "x64" else "ARM64"
    step_name = f"- name: Verify cached Windows {display_arch} {component} worker"
    start = workflow.rfind(step_name, 0, marker_index)
    end = workflow.find(chr(10) + "      - name:", marker_index)
    if start < 0:
        raise AssertionError(f"Verifier step boundary missing: {architecture}/{component}")
    if end < 0:
        end = len(workflow)
    return workflow[start:end]


class WindowsCacheRestoreVerificationGateTests(unittest.TestCase):
    def test_x64_verifiers_only_run_after_a_real_cache_hit(self):
        workflow = (ROOT / ".github/workflows/windows-x64-installer.yml").read_text(encoding="utf-8")
        for component in ("cpu", "cuda", "vulkan"):
            with self.subTest(component=component):
                block = verifier_step(workflow, "x64", component)
                self.assertIn(
                    f"steps.worker_x64_{component}_cache_restore.outputs.cache-hit == 'true'",
                    block,
                )

    def test_arm64_verifiers_keep_the_existing_cache_hit_gate(self):
        workflow = (ROOT / ".github/workflows/windows-arm64-installer.yml").read_text(encoding="utf-8")
        for component in ("cpu", "dotprod", "vulkan"):
            with self.subTest(component=component):
                block = verifier_step(workflow, "arm64", component)
                self.assertIn(
                    f"steps.worker_arm64_{component}_cache_restore.outputs.cache-hit == 'true'",
                    block,
                )


if __name__ == "__main__":
    unittest.main()
