from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[3]


def named_steps(workflow: str, name: str) -> list[str]:
    lines = workflow.splitlines()
    marker = f"      - name: {name}"
    starts = [index for index, line in enumerate(lines) if line == marker]
    blocks = []
    for start in starts:
        end = next(
            (
                index
                for index in range(start + 1, len(lines))
                if lines[index].startswith("      - name: ")
            ),
            len(lines),
        )
        blocks.append("\n".join(lines[start:end]))
    return blocks


def single_step(workflow: str, name: str) -> str:
    blocks = named_steps(workflow, name)
    if len(blocks) != 1:
        raise AssertionError(
            f"Expected one workflow step named {name!r}, found {len(blocks)}"
        )
    return blocks[0]


class CISharedContractTestDependencyTests(unittest.TestCase):
    def test_linux_port_preflight_uses_isolated_pinned_test_dependencies(self):
        workflow = (
            ROOT / ".github/workflows/linux-port-check.yml"
        ).read_text(encoding="utf-8")

        self.assertEqual(
            workflow.count('      - "backend/linux/requirements-test.txt"'),
            2,
        )

        install = single_step(
            workflow,
            "Install isolated Python contract-test dependencies",
        )
        setup = single_step(
            workflow,
            "Set up Python for contract tests",
        )
        self.assertIn('uses: actions/setup-python@v7.1.0', setup)
        self.assertIn('python-version: "3.12"', setup)
        self.assertIn('architecture: ${{ matrix.python-architecture }}', setup)
        self.assertIn('cache: pip', setup)
        self.assertIn('cache-dependency-path: backend/linux/requirements-test.txt', setup)
        self.assertIn('python-architecture: x64', workflow)
        self.assertIn('python-architecture: arm64', workflow)

        self.assertIn('python3 -m venv "$RUNNER_TEMP/rdt-contract-test-env"', install)
        self.assertIn(
            '"$RUNNER_TEMP/rdt-contract-test-env/bin/python" -m pip install',
            install,
        )
        self.assertIn("backend/linux/requirements-test.txt", install)

        tests = single_step(
            workflow,
            "Test shared GGML and backend contracts",
        )
        self.assertIn(
            '"$RUNNER_TEMP/rdt-contract-test-env/bin/python" -m unittest discover -s backend/whisper_cpp/tests',
            tests,
        )
        self.assertIn(
            '"$RUNNER_TEMP/rdt-contract-test-env/bin/python" -m unittest discover -s backend/windows/tests',
            tests,
        )
        self.assertNotIn("python3 -m unittest discover", tests)

    def test_native_cpu_smoke_installs_test_dependencies_on_both_runner_os_types(self):
        workflow = (
            ROOT / ".github/workflows/native-ggml-cpu-smoke.yml"
        ).read_text(encoding="utf-8")

        self.assertEqual(
            workflow.count('      - "backend/linux/requirements-test.txt"'),
            2,
        )

        setup = single_step(
            workflow,
            "Set up Python for contract tests",
        )
        self.assertIn('uses: actions/setup-python@v7.1.0', setup)
        self.assertIn('python-version: ${{ matrix.python-version }}', setup)
        self.assertIn('architecture: ${{ matrix.python-architecture }}', setup)
        self.assertIn('cache: pip', setup)
        self.assertIn('cache-dependency-path: backend/linux/requirements-test.txt', setup)
        self.assertEqual(workflow.count('python-version: "3.12"'), 3)
        self.assertEqual(workflow.count('python-version: "3.13"'), 1)
        self.assertEqual(workflow.count('python-architecture: x64'), 2)
        self.assertEqual(workflow.count('python-architecture: arm64'), 2)

        windows_install = single_step(
            workflow,
            "Install isolated Python contract-test dependencies (Windows)",
        )
        self.assertIn("python -m venv $testVenv", windows_install)
        self.assertIn("$testPython -m pip install", windows_install)
        self.assertIn("backend/linux/requirements-test.txt", windows_install)

        linux_install = single_step(
            workflow,
            "Install isolated Python contract-test dependencies (Linux)",
        )
        self.assertIn(
            'python3 -m venv "$RUNNER_TEMP/rdt-contract-test-env"',
            linux_install,
        )
        self.assertIn("backend/linux/requirements-test.txt", linux_install)

        test_blocks = named_steps(
            workflow,
            "Run cross-platform GGML/backend contract tests",
        )
        self.assertEqual(len(test_blocks), 2)

        windows_tests = next(
            block for block in test_blocks if "shell: pwsh" in block
        )
        linux_tests = next(
            block for block in test_blocks if "shell: bash" in block
        )

        self.assertIn("& $testPython -m unittest discover -s backend/whisper_cpp/tests", windows_tests)
        self.assertIn("& $testPython -m unittest discover -s backend/windows/tests", windows_tests)
        self.assertIn("& $testPython rdt_connect/scripts/test_windows_desktop_contract.py", windows_tests)

        self.assertIn(
            '"$RUNNER_TEMP/rdt-contract-test-env/bin/python" -m unittest discover -s backend/whisper_cpp/tests',
            linux_tests,
        )
        self.assertIn(
            '"$RUNNER_TEMP/rdt-contract-test-env/bin/python" -m unittest discover -s backend/windows/tests',
            linux_tests,
        )
        self.assertNotIn("python3 -m unittest discover", linux_tests)


if __name__ == "__main__":
    unittest.main()
