from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
RUNNER_PATH = ROOT / ".github/scripts/run-native-contract-group.py"
SPEC = importlib.util.spec_from_file_location("native_contract_group_runner", RUNNER_PATH)
assert SPEC and SPEC.loader
runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runner)


class NativeContractGroupRunnerTests(unittest.TestCase):
    def test_every_group_is_independently_selectable(self) -> None:
        self.assertEqual(
            set(runner.group_names()),
            {
                "windows-component-artifact",
                "windows-worker-mode",
                "linux-platform-repair",
                "linux-cache-bundle",
                "runner-contract",
                "workflow-yaml",
                "python-syntax",
                "actionlint",
            },
        )

    def test_pytest_groups_have_existing_files_and_color_enabled(self) -> None:
        for group, paths in runner.PYTEST_GROUPS.items():
            with self.subTest(group=group):
                self.assertTrue(paths)
                self.assertTrue(all((ROOT / path).is_file() for path in paths))
                command = runner.command_for(group)
                self.assertEqual(command[1], "--color=yes")
                self.assertNotIn("-q", command)
                self.assertNotIn("--quiet", command)

    def test_windows_and_linux_groups_are_separate(self) -> None:
        windows = set(runner.PYTEST_GROUPS["windows-component-artifact"])
        windows.update(runner.PYTEST_GROUPS["windows-worker-mode"])
        linux = set(runner.PYTEST_GROUPS["linux-platform-repair"])
        linux.update(runner.PYTEST_GROUPS["linux-cache-bundle"])
        self.assertTrue(all("windows_" in path for path in windows))
        self.assertTrue(all(
            "linux_" in path or "platform_" in path or "native_backend_bundle" in path
            for path in linux
        ))
        self.assertFalse(windows & linux)

    def test_workflow_yaml_group_covers_all_four_target_contract_workflows(self) -> None:
        command = runner.command_for("workflow-yaml")
        for workflow in runner.WORKFLOWS:
            self.assertIn(workflow, command[-1])
            self.assertTrue((ROOT / workflow).is_file())

    def test_syntax_group_checks_the_runner_and_component_helper(self) -> None:
        command = runner.command_for("python-syntax")
        self.assertIn("rdt_connect/scripts/windows_native_worker_component_artifact.py", command)
        self.assertIn(".github/scripts/run-native-contract-group.py", command)


if __name__ == "__main__":
    unittest.main()
