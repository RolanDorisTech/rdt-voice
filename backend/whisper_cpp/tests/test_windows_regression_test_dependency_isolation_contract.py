from pathlib import Path
import unittest
import yaml

ROOT = Path(__file__).resolve().parents[3]


class WindowsRegressionTestDependencyIsolationTests(unittest.TestCase):
    def test_both_windows_workflows_install_test_dependencies_outside_runtime_python(self):
        for filename in (
            ".github/workflows/windows-x64-installer.yml",
            ".github/workflows/windows-arm64-installer.yml",
        ):
            with self.subTest(workflow=filename):
                workflow = yaml.load(
                    (ROOT / filename).read_text(encoding="utf-8"),
                    Loader=yaml.BaseLoader,
                )
                steps = workflow["jobs"]["package"]["steps"]
                install = [
                    step for step in steps
                    if step.get("name") == "Install isolated Windows regression-test dependencies"
                ]
                self.assertEqual(len(install), 1)
                command = install[0]["run"]
                self.assertIn("--target $testDeps", command)
                self.assertIn("backend/linux/requirements-test.txt", command)
                test = next(
                    step for step in steps
                    if step.get("name") == "Run W/L hardware benchmark and OOM regression tests"
                )
                pythonpath = test["env"]["PYTHONPATH"]
                self.assertIn("rdt-test-deps", pythonpath)
                self.assertIn("backend\\whisper_cpp", pythonpath)

    def test_checkpoint_conditions_reference_real_step_ids(self):
        for filename in (
            ".github/workflows/windows-x64-installer.yml",
            ".github/workflows/windows-arm64-installer.yml",
        ):
            with self.subTest(workflow=filename):
                workflow = yaml.load(
                    (ROOT / filename).read_text(encoding="utf-8"),
                    Loader=yaml.BaseLoader,
                )
                steps = workflow["jobs"]["package"]["steps"]
                ids = {step["id"] for step in steps if step.get("id")}
                for step in steps:
                    condition = str(step.get("if", ""))
                    import re
                    for reference in re.findall(r"steps\\.([A-Za-z0-9_-]+)\\.", condition):
                        self.assertIn(reference, ids)


if __name__ == "__main__":
    unittest.main(verbosity=2)
