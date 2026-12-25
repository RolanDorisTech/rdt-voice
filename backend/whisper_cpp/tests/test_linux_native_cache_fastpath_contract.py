from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[3]
WORKFLOW = (
    ROOT / ".github/workflows/linux-native-qualification.yml"
)
REQUIREMENTS = ROOT / "backend/linux/requirements-linux.txt"
COMPONENT_HELPER = (
    ROOT / ".github/scripts/prepare-linux-worker-component.sh"
)


class LinuxNativeCacheFastPathContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workflow = WORKFLOW.read_text(encoding="utf-8")
        cls.requirements = REQUIREMENTS.read_text(encoding="utf-8")
        cls.helper = COMPONENT_HELPER.read_text(encoding="utf-8")

    def test_numpy_pin_matches_existing_cpython_311_runtime(self):
        self.assertIn("CPython 3.11", self.requirements)
        self.assertIn('python-version: "3.11"', self.workflow)
        self.assertIn("numpy==2.4.6", self.requirements)
        self.assertNotIn("numpy==2.5.5", self.requirements)

    def test_setup_python_uses_requirements_keyed_pip_cache(self):
        setup = re.search(
            r"- name: Set up Python 3\.11.*?(?=\n      - name: )",
            self.workflow,
            re.S,
        )
        self.assertIsNotNone(setup)
        self.assertIn("cache: pip", setup.group(0))
        self.assertIn(
            "cache-dependency-path: backend/linux/requirements-linux.txt",
            setup.group(0),
        )

    def test_component_cache_requirement_is_declared_for_both_interfaces(self):
        self.assertEqual(
            self.workflow.count("require_worker_component_cache_hits:"),
            2,
        )
        self.assertIn(
            "inputs.require_worker_component_cache_hits == true",
            self.workflow,
        )

    def test_every_worker_component_verifier_fails_on_cache_miss(self):
        expression = (
            "RDT_LINUX_REUSE_ONLY: "
            "${{ inputs.reuse_only || inputs.require_worker_component_cache_hits }}"
        )
        self.assertEqual(self.workflow.count(expression), 4)

        self.assertIn(
            'if [[ "${RDT_LINUX_REUSE_ONLY:-false}" == "true" ]]; then',
            self.helper,
        )
        self.assertIn(
            "cache is missing or invalid in reuse-only mode; no component build was started",
            self.helper,
        )

    def test_readiness_gate_requires_all_architecture_components(self):
        self.assertIn(
            "inputs.reuse_only == true || "
            "inputs.require_worker_component_cache_hits == true",
            self.workflow,
        )
        for component in ("CPU", "CUDA", "VULKAN", "DOTPROD"):
            self.assertIn(
                f'[[ "$RDT_LINUX_{component}_CACHE_OUTCOME" == success ]]',
                self.workflow,
            )
        self.assertIn(
            'if [[ "$RDT_LINUX_ARCH" == ARM64 ]]; then',
            self.workflow,
        )

    def test_build_tree_checkpoint_derivation_is_skipped_in_cache_only_mode(self):
        self.assertEqual(
            self.workflow.count(
                "inputs.require_worker_component_cache_hits != true"
            ),
            4,
        )

    def test_complete_backend_bundle_reuse_remains_first(self):
        self.assertIn(
            "Download reusable Linux backend bundle",
            self.workflow,
        )
        self.assertIn(
            "Verify and stage reusable Linux backend bundle",
            self.workflow,
        )
        self.assertIn(
            "steps.backend-bundle-stage.outcome != 'success'",
            self.workflow,
        )

    def test_package_only_reuse_semantics_remain_separate(self):
        self.assertIn(
            "Enforce Linux package-only reuse before component compilation",
            self.workflow,
        )
        self.assertIn(
            "inputs.reuse_only == true && steps.backend-bundle-stage.outcome != 'success'",
            self.workflow,
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
