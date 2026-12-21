"""Regression contracts for the December 2026 four-target native CI failures."""
import importlib.util
import os
import subprocess
import re
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import yaml
import tempfile

ROOT = Path(__file__).resolve().parents[3]


def load_module(name, path):
    path = Path(path).resolve()
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load {path}")
    module = importlib.util.module_from_spec(spec)
    scripts_directory = str(path.parent)
    sys.path.insert(0, scripts_directory)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    finally:
        sys.path.remove(scripts_directory)
    return module




class NativeQualificationFailureRepairTests(unittest.TestCase):
    def test_windows_worker_steps_receive_called_job_workflow_identity(self):
        for filename in ("windows-x64-installer.yml", "windows-arm64-installer.yml"):
            workflow_path = f".github/workflows/{filename}"
            fields = {
                "RDT_WORKFLOW_FILE_PATH": workflow_path,
                "RDT_WORKFLOW_REPOSITORY": "${{ github.repository }}",
                "RDT_WORKFLOW_REF": (
                    "${{ format('{0}/"
                    + workflow_path
                    + "@{1}', github.repository, github.ref) }}"
                ),
                "RDT_WORKFLOW_SHA": "${{ github.sha }}",
            }
            document = yaml.safe_load(
                (ROOT / ".github/workflows" / filename).read_text(encoding="utf-8")
            )
            steps = document["jobs"]["package"]["steps"]
            helper_steps = [
                step for step in steps
                if "windows_native_worker_component_artifact.py"
                in str(step.get("run", ""))
            ]
            self.assertGreaterEqual(len(helper_steps), 7, filename)
            for step in helper_steps:
                env = step.get("env") or {}
                for name, expected in fields.items():
                    self.assertEqual(
                        expected, env.get(name),
                        f"{filename}/{step.get('name')}",
                    )

    def test_windows_provenance_requires_exact_called_job_identity(self):
        helper = load_module(
            "rdt_windows_worker_provenance_test",
            ROOT / "rdt_connect/scripts/windows_native_worker_component_artifact.py",
        )
        repository = "RolanDorisTech/rdt-voice"
        ref = "refs/heads/qualification-test"
        commit = "a" * 40
        expected = ".github/workflows/windows-x64-installer.yml"
        valid = {
            "GITHUB_REPOSITORY": repository,
            "GITHUB_REF": ref,
            "GITHUB_SHA": commit,
            "RDT_WORKFLOW_FILE_PATH": expected,
            "RDT_WORKFLOW_REPOSITORY": repository,
            "RDT_WORKFLOW_REF": f"{repository}/{expected}@{ref}",
            "RDT_WORKFLOW_SHA": commit,
        }
        with patch.dict(os.environ, valid, clear=True):
            self.assertEqual(expected, helper.current_workflow_path("x64"))

        invalid_cases = (
            ("RDT_WORKFLOW_FILE_PATH", ".github/workflows/windows-linux-native-qualification.yml"),
            ("RDT_WORKFLOW_REPOSITORY", "another-owner/another-repo"),
            ("RDT_WORKFLOW_REF", f"{repository}/.github/workflows/unapproved.yml@{ref}"),
            ("RDT_WORKFLOW_SHA", "b" * 40),
        )
        for key, value in invalid_cases:
            with self.subTest(field=key):
                invalid = dict(valid)
                invalid[key] = value
                with patch.dict(os.environ, invalid, clear=True):
                    with self.assertRaises(SystemExit):
                        helper.current_workflow_path("x64")

    def test_contract_job_installs_ffmpeg_via_shared_ubuntu_apt_wrapper(self):
        document = yaml.safe_load(
            (ROOT / ".github/workflows/platform-contracts.yml").read_text(
                encoding="utf-8"
            )
        )
        job = document["jobs"]["contracts"]
        self.assertEqual("ubuntu-24.04", job["runs-on"])
        step = next(
            item for item in job["steps"]
            if item.get("name") == "Install native test utility"
        )
        self.assertEqual("bash", step.get("shell"))
        script = step["run"]
        self.assertIn("sudo bash .github/scripts/ubuntu-apt.sh update", script)
        self.assertIn(
            "sudo bash .github/scripts/ubuntu-apt.sh "
            "install --yes --no-install-recommends ffmpeg",
            script,
        )
        self.assertIn("command -v ffmpeg", script)
        self.assertIn("ffmpeg -version", script)

    def test_shared_apt_wrapper_filters_microsoft_and_preserves_ubuntu_cuda_sources(self):
        helper = ROOT / ".github/scripts/ubuntu-apt.sh"
        self.assertTrue(helper.is_file())
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            apt_etc = root / "etc" / "apt"
            parts = apt_etc / "sources.list.d"
            tmp_root = root / "tmp"
            capture = root / "capture"
            parts.mkdir(parents=True)
            tmp_root.mkdir()
            capture.mkdir()

            main_source = apt_etc / "sources.list"
            main_source.write_text(
                "deb https://archive.ubuntu.com/ubuntu noble main\n"
                "deb https://packages.microsoft.com/ubuntu/24.04/prod noble main\n",
                encoding="utf-8",
            )
            (parts / "ubuntu.sources").write_text(
                "Types: deb\n"
                "URIs: https://archive.ubuntu.com/ubuntu\n"
                "Suites: noble noble-updates\n"
                "Components: main universe\n"
                "Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg\n",
                encoding="utf-8",
            )
            (parts / "microsoft-prod.list").write_text(
                "deb https://packages.microsoft.com/ubuntu/24.04/prod noble main\n",
                encoding="utf-8",
            )
            (parts / "vendor.sources").write_text(
                "Types: deb\n"
                "URIs: https://packages.microsoft.com/ubuntu/24.04/prod\n"
                "Suites: noble\n"
                "Components: main\n"
                "Signed-By: /usr/share/keyrings/microsoft.gpg\n\n"
                "Types: deb\n"
                "URIs: https://developer.download.nvidia.com/compute/cuda/repos/ubuntu2404/x86_64/\n"
                "Suites: /\n"
                "Signed-By: /usr/share/keyrings/cuda-archive-keyring.gpg\n",
                encoding="utf-8",
            )

            fake_apt = root / "fake-apt-get"
            fake_apt.write_text(
                "#!/usr/bin/env bash\n"
                "set -euo pipefail\n"
                "printf '%s\\n' \"$@\" > \"$RDT_APT_CAPTURE_DIR/args.txt\"\n"
                "for argument in \"$@\"; do\n"
                "  case \"$argument\" in\n"
                "    Dir::Etc::sourcelist=*)\n"
                "      cp \"${argument#*=}\" \"$RDT_APT_CAPTURE_DIR/sources.list\" ;;\n"
                "    Dir::Etc::sourceparts=*)\n"
                "      cp -R \"${argument#*=}\" \"$RDT_APT_CAPTURE_DIR/sources.list.d\" ;;\n"
                "  esac\n"
                "done\n",
                encoding="utf-8",
            )
            fake_apt.chmod(0o755)

            environment = os.environ.copy()
            environment.update({
                "RDT_APT_ETC_DIR": str(apt_etc),
                "RDT_APT_TMP_ROOT": str(tmp_root),
                "RDT_APT_GET_BIN": str(fake_apt),
                "RDT_APT_CAPTURE_DIR": str(capture),
            })
            bash_executable = "bash"
            if os.name == "nt":
                git_bash_candidates = []
                for variable in ("ProgramFiles", "ProgramFiles(x86)"):
                    root = os.environ.get(variable)
                    if root:
                        git_bash_candidates.append(
                            Path(root) / "Git" / "bin" / "bash.exe"
                        )
                git_bash = next(
                    (candidate for candidate in git_bash_candidates if candidate.is_file()),
                    None,
                )
                if git_bash is None:
                    self.fail(
                        "Git for Windows Bash is required; refusing to invoke WSL bash.exe."
                    )
                bash_executable = str(git_bash)

            result = subprocess.run(
                [bash_executable, str(helper), "update"],
                check=False,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=environment,
            )
            self.assertEqual(0, result.returncode, result.stdout)

            arguments = (capture / "args.txt").read_text(encoding="utf-8")
            filtered_main = (capture / "sources.list").read_text(encoding="utf-8")
            filtered_parts = capture / "sources.list.d"
            filtered_text = "\n".join(
                item.read_text(encoding="utf-8")
                for item in filtered_parts.iterdir()
                if item.is_file()
            )

            self.assertIn("update", arguments)
            self.assertIn("Dir::Etc::sourcelist=", arguments)
            self.assertIn("Dir::Etc::sourceparts=", arguments)
            self.assertIn("Acquire::Retries=3", arguments)
            self.assertIn("archive.ubuntu.com", filtered_main)
            self.assertIn("archive.ubuntu.com", filtered_text)
            self.assertIn("developer.download.nvidia.com", filtered_text)
            self.assertNotIn("packages.microsoft.com", filtered_main + filtered_text)

            # Filtering is temporary: do not mutate or disable runner source files.
            self.assertIn("packages.microsoft.com", main_source.read_text(encoding="utf-8"))
            self.assertIn("packages.microsoft.com", (parts / "microsoft-prod.list").read_text(encoding="utf-8"))
            self.assertIn("developer.download.nvidia.com", (parts / "vendor.sources").read_text(encoding="utf-8"))

    def test_all_active_ubuntu_workflows_use_shared_apt_wrapper(self):
        workflows = (
            ".github/workflows/platform-contracts.yml",
            ".github/workflows/linux-native-qualification.yml",
            ".github/workflows/linux-port-check.yml",
        )
        raw_apt = re.compile(
            r"(?m)^[ \t]*(?:sudo[ \t]+)?apt-get[ \t]+(?:update|install)\b"
        )
        for filename in workflows:
            source = (ROOT / filename).read_text(encoding="utf-8")
            self.assertIn(".github/scripts/ubuntu-apt.sh", source, filename)
            apt_policy_source = source
            if filename.endswith("linux-native-qualification.yml"):
                cuda_step_header = re.search(
                    r"(?m)^(?P<indent>[ \t]*)-[ \t]+name:[ \t]*Ensure CUDA 13\.5 runtime is available for AppImage bundling[ \t]*$",
                    source,
                )
                self.assertIsNotNone(
                    cuda_step_header,
                    "Linux workflow must retain the named CUDA AppImage runtime step",
                )
                assert cuda_step_header is not None
                step_indent = cuda_step_header.group("indent")
                following_step = re.search(
                    r"(?m)^" + re.escape(step_indent) + r"-[ \t]+",
                    source[cuda_step_header.end():],
                )
                cuda_step_end = (
                    cuda_step_header.end() + following_step.start()
                    if following_step is not None
                    else len(source)
                )
                cuda_step_source = source[cuda_step_header.start():cuda_step_end]
                cuda_apt_commands = [
                    line.strip()
                    for line in cuda_step_source.splitlines()
                    if re.search(r"\bapt-get\s+(?:update|install)\b", line)
                ]
                self.assertEqual(
                    cuda_apt_commands,
                    [
                        "sudo apt-get update",
                        "sudo env DEBIAN_FRONTEND=noninteractive apt-get install --yes --no-install-recommends cuda-cudart-13-5",
                    ],
                    "Only the pinned CUDA runtime repository refresh and CUDART package install are allowed",
                )
                apt_policy_source = source[:cuda_step_header.start()] + source[cuda_step_end:]
            self.assertIsNone(raw_apt.search(apt_policy_source), filename)

    def test_ci_actionlint_ignores_only_documented_job_workflow_schema_gap(self):
        validator = (
            ROOT / ".github/scripts/validate-platform-contracts.sh"
        ).read_text(encoding="utf-8")
        self.assertIn(
            '-ignore \'property "workflow_(ref|sha|repository|file_path)" '
            'is not defined in object type\'',
            validator,
        )

    def test_arm64_cuda_caches_windows_system_name(self):
        source = (ROOT / ".github/scripts/build-windows-arm64-cuda-worker.ps1").read_text()
        self.assertIn("'-DCMAKE_SYSTEM_NAME:STRING=Windows',", source)
        self.assertIn("'-DCMAKE_SYSTEM_PROCESSOR:STRING=ARM64',", source)

    def test_linux_compiler_identity_resolves_symlink_before_version(self):
        helper = load_module(
            "rdt_linux_backend_environment_test",
            ROOT / "rdt_connect/scripts/native_backend_bundle_environment.py",
        )
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            real = root / "gcc-real"
            alias = root / "cc"
            real.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            real.chmod(0o755)
            alias.symlink_to(real)
            with patch.object(helper.shutil, "which", return_value=str(alias)):
                with patch.object(helper, "_run", return_value="gcc-real 13.2") as run:
                    result = helper._resolved_compiler_version("cc", "C compiler version")
            self.assertEqual("gcc-real 13.2", result)
            run.assert_called_once_with([str(real.resolve()), "--version"], "C compiler version")

    def test_linux_components_can_fail_independently_and_checkpoint(self):
        document = yaml.safe_load(
            (ROOT / ".github/workflows/linux-native-qualification.yml").read_text()
        )
        job = document["jobs"]["linux-native-qualification"]
        workers = [
            step for step in job["steps"]
            if step.get("name", "").startswith("Verify or build ")
            and "worker component" in step.get("name", "")
        ]
        self.assertEqual(4, len(workers))
        self.assertEqual(
            1, sum("CUDA" in step.get("name", "") for step in workers)
        )
        for step in workers:
            name = step.get("name", "")
            self.assertIs(True, step.get("continue-on-error"), name)
            timeout = re.search(
                r"timeout --signal=TERM --kill-after=30s (\d+)m env",
                step.get("run", ""),
            )
            self.assertIsNotNone(timeout, name)
            expected_minutes = "300" if "CUDA" in name else "45"
            self.assertEqual(expected_minutes, timeout.group(1), name)
        stamp = next(
            step for step in job["steps"]
            if step.get("name") == "Stamp Linux CUDA CMake checkpoint after interrupted work"
        )
        self.assertIn("always()", stamp["if"])
        self.assertIn("steps.cache-linux-cuda-ready.outcome == 'failure'", stamp["if"])


    def test_windows_cuda_timeout_patch_accepts_crlf_helper_source(self):
        workflow = (
            ROOT / ".github/workflows/windows-x64-installer.yml"
        ).read_text(encoding="utf-8")
        self.assertIn('.Replace("`r`n", "`n")', workflow)
        self.assertIn("$sourceText.Contains($warningSource)", workflow)
        self.assertIn(
            "$sourceText.Replace($warningSource, $warningReplacement)",
            workflow,
        )
        self.assertIn(
            "[ValidateRange(1, 21600)][int]$TimeoutSeconds = 17400",
            workflow,
        )

if __name__ == "__main__":
    unittest.main(verbosity=2)


class WindowsBuildTreeCheckpointCacheMissContractTests(unittest.TestCase):
    def test_checkpoint_verification_runs_on_cold_cache(self):
        import yaml
        from pathlib import Path

        root = Path(__file__).resolve().parents[3]
        for filename in (
            ".github/workflows/windows-x64-installer.yml",
            ".github/workflows/windows-arm64-installer.yml",
        ):
            with self.subTest(workflow=filename):
                document = yaml.safe_load((root / filename).read_text())
                pairs = []
                for job_name, job in document.get("jobs", {}).items():
                    steps = job.get("steps", [])
                    restores = [
                        (i, step) for i, step in enumerate(steps)
                        if step.get("uses", "").startswith("actions/cache/restore@")
                        and "resumable" in step.get("name", "").lower()
                        and "build trees" in step.get("name", "").lower()
                    ]
                    if len(restores) != 1:
                        continue
                    restore_index, restore = restores[0]
                    verifiers = [
                        (i, step) for i, step in enumerate(steps)
                        if "native_build_checkpoint.py verify" in step.get("run", "")
                    ]
                    self.assertEqual(1, len(verifiers), job_name)
                    verify_index, verify = verifiers[0]
                    self.assertLess(restore_index, verify_index, job_name)
                    cache_id = restore.get("id")
                    self.assertTrue(cache_id, job_name)
                    condition = str(verify.get("if", ""))
                    self.assertNotIn("cache-hit", condition.lower(), job_name)
                    self.assertIn(
                        "steps.native_build_checkpoint_key.outputs.enabled == 'true'",
                        condition,
                        job_name,
                    )
                    pairs.append(job_name)
                self.assertEqual(1, len(pairs), filename)
