from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


class LinuxRegressionTestDependencyIsolationContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.workflow = (
            ROOT / ".github/workflows/linux-native-qualification.yml"
        ).read_text(encoding="utf-8")

    def step(self, name: str) -> str:
        heading = f"      - name: {name}\n"
        self.assertEqual(self.workflow.count(heading), 1)
        return self.workflow.split(heading, 1)[1].split(
            "      - name:", 1
        )[0]

    def test_test_dependencies_install_into_separate_temporary_target(self) -> None:
        step = self.step("Install isolated Linux regression-test dependencies")
        self.assertIn("backend/linux/requirements-test.txt", step)
        self.assertIn('test_deps="$RUNNER_TEMP/rdt-test-deps"', step)
        self.assertIn('--target "$test_deps"', step)
        self.assertIn(
            '"$RUNNER_TEMP/rdt-python/bin/python" -m pip install',
            step,
        )
        self.assertNotIn('--target "$RUNNER_TEMP/rdt-python"', step)

    def test_regression_prepends_test_deps_and_preserves_both_import_paths(self) -> None:
        step = self.step("Run Linux server regression suite")
        self.assertIn(
            'export PYTHONPATH="$RUNNER_TEMP/rdt-test-deps:$GITHUB_WORKSPACE/backend/whisper_cpp',
            step,
        )
        self.assertIn(
            'PYTHONPATH=backend/whisper_cpp "$RUNNER_TEMP/rdt-python/bin/python"',
            step,
        )

    def test_production_python_environment_is_not_modified_with_test_packages(self) -> None:
        step = self.step("Create isolated qualification Python environment")
        self.assertNotIn("requirements-test.txt", step)
        self.assertNotIn("rdt-test-deps", step)


if __name__ == "__main__":
    unittest.main()
