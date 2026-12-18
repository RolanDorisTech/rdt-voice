import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
WORKFLOWS = ROOT / ".github" / "workflows"


class WindowsLinuxWorkflowOrchestrationContract(unittest.TestCase):
    def test_native_workflows_are_reusable_and_keep_target_specific_push_triggers(self):
        names = (
            "linux-native-qualification.yml",
            "windows-x64-installer.yml",
            "windows-arm64-installer.yml",
        )
        for name in names:
            text = (WORKFLOWS / name).read_text(encoding="utf-8")
            self.assertRegex(text, r"(?m)^  workflow_call\s*:")
            self.assertRegex(text, r"(?m)^  workflow_dispatch\s*:")
            self.assertRegex(text, r"(?m)^  push\s*:")

    def test_combined_orchestrator_never_runs_automatically_on_push(self):
        text = (WORKFLOWS / "windows-linux-native-qualification.yml").read_text(
            encoding="utf-8"
        )
        self.assertRegex(text, r"(?m)^  workflow_dispatch\s*:")
        self.assertNotRegex(text, r"(?m)^  push\s*:")

    def test_port_checks_do_not_repeat_shared_backend_contract_suites(self):
        linux = (WORKFLOWS / "linux-port-check.yml").read_text(encoding="utf-8")
        windows = (WORKFLOWS / "windows-port-check.yml").read_text(encoding="utf-8")

        self.assertNotIn('Install isolated Windows regression-test dependencies', linux)
        self.assertNotIn('Test shared GGML and backend contracts', linux)
        self.assertIn('Set up Python 3.12 for native build scripts', linux)
        self.assertNotIn('Run first-start cancellation and session-budget contracts', windows)
        self.assertIn('Set up Python for Windows source contracts', windows)

    def test_orchestrator_calls_all_three_native_workflows(self):
        text = (WORKFLOWS / "windows-linux-native-qualification.yml").read_text(
            encoding="utf-8"
        )
        for name in (
            "linux-native-qualification.yml",
            "windows-x64-installer.yml",
            "windows-arm64-installer.yml",
        ):
            self.assertIn(f"uses: ./.github/workflows/{name}", text)
        self.assertEqual(text.count("secrets: inherit"), 3)

    def test_orchestrator_grants_minimum_permissions_required_by_children(self):
        parent = (WORKFLOWS / "windows-linux-native-qualification.yml").read_text(
            encoding="utf-8"
        )

        def permission_entries(workflow_text):
            lines = workflow_text.splitlines()
            entries = set()
            for index, line in enumerate(lines):
                match = re.fullmatch(r"( *)permissions:", line)
                if not match:
                    continue
                indent = len(match.group(1))
                for following in lines[index + 1:]:
                    if following.strip() and len(following) - len(following.lstrip(" ")) <= indent:
                        break
                    entry = following.strip()
                    if re.fullmatch(r"(?:actions|contents): read", entry):
                        entries.add(entry)
            return entries

        def assert_permissions(workflow_text, expected):
            entries = permission_entries(workflow_text)
            self.assertTrue(
                set(expected).issubset(entries),
                f"missing permission scopes {expected!r}: {sorted(entries)!r}",
            )

        assert_permissions(parent, ("contents: read",))
        self.assertNotIn("  actions: read\n", parent.split("jobs:", 1)[0])

        required_job = parent.split("  required-targets:\n", 1)[1]
        self.assertIn(
            "\n    permissions:\n"
            "      actions: read\n"
            "      contents: read\n",
            required_job,
        )
        for name in (
            "linux-native-qualification.yml",
            "windows-x64-installer.yml",
            "windows-arm64-installer.yml",
        ):
            child = (WORKFLOWS / name).read_text(encoding="utf-8")
            assert_permissions(child, ("actions: read", "contents: read"))

    def test_final_gate_excludes_expired_and_zero_byte_artifacts(self):
        text = (WORKFLOWS / "windows-linux-native-qualification.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn(
            "select(.expired == false and .size_in_bytes > 0)",
            text,
        )

    def test_final_gate_requires_all_three_workflow_results(self):
        text = (WORKFLOWS / "windows-linux-native-qualification.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("if: ${{ always() }}", text)
        self.assertIn("needs.linux-native.result", text)
        self.assertIn("needs.windows-x64.result", text)
        self.assertIn("needs.windows-arm64.result", text)
        self.assertIn('test "$LINUX_RESULT" = success', text)
        self.assertIn('test "$WINDOWS_X64_RESULT" = success', text)
        self.assertIn('test "$WINDOWS_ARM64_RESULT" = success', text)

    def test_native_runner_architectures_and_required_gpu_paths_remain(self):
        linux = (WORKFLOWS / "linux-native-qualification.yml").read_text(
            encoding="utf-8"
        )
        win_x64 = (WORKFLOWS / "windows-x64-installer.yml").read_text(
            encoding="utf-8"
        )
        win_arm = (WORKFLOWS / "windows-arm64-installer.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("ubuntu-24.04", linux)
        self.assertIn("ubuntu-24.04-arm", linux)
        self.assertIn("RDT_REQUIRE_CUDA=ON", linux)
        self.assertIn("RDT_REQUIRE_VULKAN=ON", linux)
        self.assertIn("windows-latest", win_x64)
        self.assertIn("windows-11-arm", win_arm)
        self.assertIn("-RequireGpuWorker", win_x64)
        self.assertIn("-RequireGpuWorker", win_arm)
        self.assertIn("rdt_whisper_worker_dotprod", linux)
        # The workflow delegates ARM64 worker construction to the bundle script.
        # Protect the full delegated contract rather than expecting the worker
        # executable name to appear literally in the workflow YAML.
        bundle_script = (
            Path(__file__).resolve().parents[3]
            / "rdt_connect"
            / "scripts"
            / "prepare-windows-bundle.ps1"
        ).read_text(encoding="utf-8")
        self.assertIn("-TargetArch ARM64", win_arm)
        self.assertIn("Build-WorkerVariant -Variant 'arm-dotprod'", bundle_script)
        self.assertIn("-ArmDotprod 'ON'", bundle_script)
        self.assertIn("Name = 'rdt_whisper_worker_dotprod.exe'", bundle_script)
        self.assertIn("Required ARM64 dot-product worker is missing.", bundle_script)

    def test_release_workflows_name_the_dev13_r99_embedded_source(self):
        workflows = (
            ROOT / ".github/workflows/linux-native-qualification.yml",
            ROOT / ".github/workflows/windows-x64-installer.yml",
            ROOT / ".github/workflows/windows-arm64-installer.yml",
        )
        for path in workflows:
            text = path.read_text(encoding="utf-8")
            self.assertIn("generate-embedded-rdt-voice.py", text, path.name)
            self.assertIn("Dev13/R99", text, path.name)
            self.assertNotRegex(text, r"(?i)R82")



if __name__ == "__main__":
    unittest.main()


def test_native_release_orchestrator_targets_1d54_and_90_day_retention():
    import re
    from pathlib import Path

    repo = Path(__file__).resolve().parents[3]
    combined = (repo / ".github/workflows/windows-linux-native-qualification.yml").read_text(
        encoding="utf-8"
    )

    retired_branch = "windows-linux-1d47-integration-20261122"

    assert not re.search(r"(?m)^  push\s*:", combined)
    assert retired_branch not in combined

    workflows = (
        ".github/workflows/linux-native-qualification.yml",
        ".github/workflows/windows-x64-installer.yml",
        ".github/workflows/windows-arm64-installer.yml",
    )

    for filename in workflows:
        workflow = (repo / filename).read_text(encoding="utf-8")
        retention_values = re.findall(
            r"(?m)^\s*retention-days:\s*(\d+)\s*$",
            workflow,
        )
        assert retention_values, f"No numeric artifact retention declarations in {filename}"
        assert all(value == "90" for value in retention_values), (
            f"Artifact staging retention must remain 90 days in {filename}: {retention_values}"
        )


def test_windows_installer_workflow_names_use_product_installer_name():
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    expected = {
        ".github/workflows/windows-x64-installer.yml":
            "name: RDT Connect Windows x64 Installer",
        ".github/workflows/windows-arm64-installer.yml":
            "name: RDT Connect Windows ARM64 Installer",
    }

    for relative_path, expected_name in expected.items():
        workflow = (root / relative_path).read_text(encoding="utf-8")
        assert workflow.splitlines()[0] == expected_name
        assert "Test Installer" not in workflow.splitlines()[0]

def test_native_cpu_smoke_sets_backend_import_root_on_windows_and_linux():
    from pathlib import Path

    workflow_path = (
        Path(__file__).resolve().parents[3]
        / ".github"
        / "workflows"
        / "native-ggml-cpu-smoke.yml"
    )
    lines = workflow_path.read_text(encoding="utf-8").splitlines()

    marker = "      - name: Run cross-platform GGML/backend contract tests"
    starts = [
        index for index, line in enumerate(lines)
        if line == marker
    ]
    assert len(starts) == 2

    blocks = []
    for start in starts:
        end = next(
            (
                index for index in range(start + 1, len(lines))
                if lines[index].startswith("      - name: ")
            ),
            len(lines),
        )
        blocks.append(lines[start:end])

    windows = [
        block for block in blocks
        if "        shell: pwsh" in block
        and "        if: runner.os == 'Windows'" in block
    ]
    linux = [
        block for block in blocks
        if "        shell: bash" in block
        and "        if: runner.os == 'Linux'" in block
    ]

    assert len(windows) == 1
    assert len(linux) == 1

    expected_env = [
        "        env:",
        "          PYTHONPATH: ${{ github.workspace }}/backend/whisper_cpp",
    ]

    for block in (windows[0], linux[0]):
        env_positions = [
            index for index, line in enumerate(block)
            if line == "        env:"
        ]
        assert len(env_positions) == 1
        position = env_positions[0]
        assert block[position:position + 2] == expected_env

def test_windows_architecture_compile_check_timeout_is_180_minutes():
    lines = (WORKFLOWS / "windows-port-check.yml").read_text(
        encoding="utf-8"
    ).splitlines()
    start = lines.index("  windows-architecture-check:")
    end = next(
        (
            i for i in range(start + 1, len(lines))
            if lines[i].startswith("  ")
            and not lines[i].startswith("    ")
            and lines[i].rstrip().endswith(":")
        ),
        len(lines),
    )
    timeouts = [
        line.strip()
        for line in lines[start:end]
        if line.startswith("    timeout-minutes:")
    ]
    assert timeouts == ["timeout-minutes: 180"]


def test_windows_x64_updater_contract_timeout_is_10_minutes():
    lines = (WORKFLOWS / "windows-x64-installer.yml").read_text(
        encoding="utf-8"
    ).splitlines()
    starts = [
        i for i, line in enumerate(lines)
        if line.startswith("  ")
        and not line.startswith("    ")
        and line.rstrip().endswith(":")
    ]
    found = None
    for n, start in enumerate(starts):
        end = starts[n + 1] if n + 1 < len(starts) else len(lines)
        block = lines[start:end]
        if any(
            line.strip() == "name: Fast Windows updater artifact contract"
            for line in block
        ):
            found = block
            break
    assert found is not None, "Windows x64 updater-contract job is missing"
    timeouts = [
        line.strip()
        for line in found
        if line.startswith("    timeout-minutes:")
    ]
    assert timeouts == ["timeout-minutes: 10"]
