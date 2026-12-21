from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[3]
WORKFLOWS = ROOT / ".github" / "workflows"


def event_path_filters(workflow_name: str, event: str) -> list[str]:
    text = (WORKFLOWS / workflow_name).read_text(encoding="utf-8")
    event_match = re.search(
        rf"(?ms)^  {re.escape(event)}:\n(.*?)(?=^  [A-Za-z0-9_-]+:\s*$|^permissions:|^jobs:)",
        text,
    )
    if not event_match:
        raise AssertionError(f"{workflow_name}: missing {event} event")

    paths_match = re.search(
        r"(?ms)^    paths:\n((?:^      - .*\n?)+)",
        event_match.group(1),
    )
    if not paths_match:
        raise AssertionError(f"{workflow_name}: missing {event} path filters")

    return re.findall(
        r'^\s+-\s+"([^"]+)"\s*$',
        paths_match.group(1),
        flags=re.MULTILINE,
    )


class NativeCIPathScopeTests(unittest.TestCase):
    def test_windows_desktop_compile_is_scoped_to_connect_source(self):
        for event in ("push", "pull_request"):
            with self.subTest(event=event):
                self.assertEqual(
                    event_path_filters("windows-port-check.yml", event),
                    ["rdt_connect/**"],
                )

    def test_python_backend_and_action_updates_do_not_trigger_windows_app_compile(self):
        for event in ("push", "pull_request"):
            paths = event_path_filters("windows-port-check.yml", event)
            self.assertNotIn("backend/**", paths)
            self.assertNotIn("backend/windows/**", paths)
            self.assertNotIn(
                ".github/workflows/windows-port-check.yml", paths
            )

    def test_native_ggml_matrix_is_scoped_to_worker_build_inputs(self):
        expected = [
            "backend/whisper_cpp/engine-pins.json",
            "backend/whisper_cpp/worker/**",
        ]
        for event in ("push", "pull_request"):
            with self.subTest(event=event):
                self.assertEqual(
                    event_path_filters("native-ggml-cpu-smoke.yml", event),
                    expected,
                )

    def test_dependency_and_contract_changes_do_not_trigger_ggml_compilation(self):
        forbidden = {
            "backend/whisper_cpp/**",
            "backend/windows/**",
            "backend/linux/requirements-test.txt",
            "rdt_connect/**",
            ".github/workflows/native-ggml-cpu-smoke.yml",
        }
        for event in ("push", "pull_request"):
            paths = set(
                event_path_filters("native-ggml-cpu-smoke.yml", event)
            )
            self.assertTrue(forbidden.isdisjoint(paths))

    def test_full_native_qualification_remains_manually_available(self):
        smoke = (
            WORKFLOWS / "native-ggml-cpu-smoke.yml"
        ).read_text(encoding="utf-8")
        self.assertRegex(smoke, r"(?m)^  workflow_dispatch:")
        self.assertIn("Windows x64", smoke)
        self.assertIn("Windows ARM64", smoke)
        self.assertIn("cmake --build", smoke)
        self.assertIn("native_cpu_smoke.py", smoke)

    def test_broad_platform_contract_validation_remains_enabled(self):
        contracts = (
            WORKFLOWS / "platform-contracts.yml"
        ).read_text(encoding="utf-8")
        for event in ("push", "pull_request"):
            with self.subTest(event=event):
                self.assertIn(f"  {event}:", contracts)
        for path in (
            '".github/workflows/**"',
            '".github/actions/**"',
            '"backend/**"',
            '"rdt_connect/**"',
        ):
            self.assertIn(path, contracts)


    def test_linux_desktop_compile_is_scoped_to_desktop_inputs(self):
        expected = ["rdt_connect/**", ".github/scripts/ubuntu-apt.sh"]
        for event in ("push", "pull_request"):
            with self.subTest(event=event):
                self.assertEqual(
                    event_path_filters("linux-port-check.yml", event),
                    expected,
                )

    def test_python_and_ggml_changes_do_not_select_desktop_compilers(self):
        for workflow in ("windows-port-check.yml", "linux-port-check.yml"):
            for event in ("push", "pull_request"):
                with self.subTest(workflow=workflow, event=event):
                    paths = set(event_path_filters(workflow, event))
                    self.assertNotIn("backend/**", paths)
                    self.assertNotIn("backend/windows/**", paths)
                    self.assertNotIn("backend/whisper_cpp/**", paths)
                    self.assertNotIn("backend/linux/requirements-test.txt", paths)

    def test_windows_python_dependency_workflow_is_scoped_to_three_lock_inputs(self):
        expected = {
            "backend/windows/requirements-windows.txt",
            "backend/windows/requirements-windows-x64.txt",
            "backend/windows/requirements-windows-arm64.txt",
        }
        for event in ("push", "pull_request"):
            with self.subTest(event=event):
                self.assertEqual(
                    set(event_path_filters("windows-python-lock-qualification.yml", event)),
                    expected,
                )

    def test_windows_python_qualification_runs_native_package_and_application_tests(self):
        workflow = (
            WORKFLOWS / "windows-python-lock-qualification.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("runner: windows-11-arm", workflow)
        self.assertIn("runner: windows-2022", workflow)
        self.assertIn("python-version: '3.13.16'", workflow)
        self.assertIn("--require-hashes", workflow)
        self.assertIn("--only-binary=:all:", workflow)
        self.assertIn("--no-index", workflow)
        self.assertIn("NATIVE_ARCHITECTURE_QUALIFICATION=PASS", workflow)
        self.assertIn("INSTALLED_GRAPH_MATCHES_LOCK=PASS", workflow)
        self.assertIn("WINDOWS_BACKEND_TESTS=PASS", workflow)
        self.assertIn("WINDOWS_DESKTOP_CONTRACT_TESTS=PASS", workflow)
        self.assertIn("GITHUB_EVENT_NAME", workflow)
        self.assertIn("$env:GITHUB_SHA", workflow)
        self.assertRegex(workflow, r"(?m)^  workflow_dispatch:")
        self.assertNotIn("cmake --build", workflow.lower())
        self.assertNotIn("tauri build", workflow.lower())
        self.assertNotIn("native_cpu_smoke.py", workflow)



if __name__ == "__main__":
    unittest.main()
