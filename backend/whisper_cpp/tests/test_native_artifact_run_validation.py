#!/usr/bin/env python3
"""Tests for native CI run selection and artifact staging."""
from __future__ import annotations
import importlib.util
import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "rdt_connect/scripts/validate_native_artifact_run.py"
SPEC = importlib.util.spec_from_file_location("validate_native_artifact_run", SCRIPT)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError("Could not load artifact run validator.")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)

RUN_ID = "9001"
REPO = "RolanDorisTech/rdt-voice"
SHA = "a" * 40
REF = "refs/heads/validation/test"
WINDOWS_WORKFLOW = ".github/workflows/windows-port-check.yml"
WINDOWS_JOB = "Windows x64 compile check"


def good_run(attempts=2, workflow_path=WINDOWS_WORKFLOW + "@refs/heads/validation/test"):
    return {
        "id": int(RUN_ID), "run_attempt": attempts, "event": "workflow_dispatch",
        "head_sha": SHA, "head_branch": "validation/test", "path": workflow_path,
        "repository": {"full_name": REPO}, "head_repository": {"full_name": REPO},
    }


def good_job(name=WINDOWS_JOB, failed_step=None):
    step_names = MODULE.STEP_NAMES["windows"]
    steps = [
        {"name": step_names[k], "status": "completed", "conclusion": "failure" if k == failed_step else "success"}
        for k in ("cleanup", "compile", "provenance", "upload")
    ]
    steps.append({
        "name": MODULE.REUSE_STEP_NAMES["windows"],
        "status": "completed",
        "conclusion": "success",
    })
    return {"id": 77, "name": name, "status": "completed", "conclusion": "failure", "steps": steps}


def good_artifact(attempt=2, expired=False):
    return {
        "id": 1234 + attempt,
        "name": f"rdt-connect-windows-x64-compile-check-{RUN_ID}-{attempt}",
        "expired": expired,
        "size_in_bytes": 1000,
        "workflow_run": {"id": int(RUN_ID)},
        "expires_at": "2099-01-01T00:00:00Z",
    }


class SelectCandidateTests(unittest.TestCase):
    def setUp(self):
        self.run = good_run()
        self.jobs = {1: [good_job()], 2: [good_job()]}
        self.artifacts = [good_artifact(1), good_artifact(2)]

    def api(self, path, token):
        if path.endswith(f"/actions/runs/{RUN_ID}"):
            return self.run
        if path.endswith("/artifacts?per_page=100"):
            return {"artifacts": self.artifacts}
        if "/attempts/" in path:
            attempt = int(path.split("/attempts/")[1].split("/")[0])
            return {"jobs": self.jobs.get(attempt, [])}
        raise AssertionError("Unexpected API path: " + path)

    def select(self):
        return MODULE.select_candidate(
            RUN_ID, platform_name="windows", architecture="x64",
            workflow_file=WINDOWS_WORKFLOW, job_name=WINDOWS_JOB,
            repository=REPO, sha=SHA, ref=REF, token="fixture-token", api_get=self.api,
        )

    def test_automatic_selection_chooses_newest_eligible_run(self):
        older = {
            "id": int(RUN_ID),
            "head_sha": SHA,
            "head_branch": "validation/test",
            "path": WINDOWS_WORKFLOW + "@refs/heads/validation/test",
            "event": "workflow_dispatch",
            "status": "completed",
            "run_number": 21,
        }
        newer = {
            "id": 9002,
            "head_sha": SHA,
            "head_branch": "validation/test",
            "path": WINDOWS_WORKFLOW + "@refs/heads/validation/test",
            "event": "workflow_dispatch",
            "status": "completed",
            "run_number": 22,
        }
        newer_run = good_run()
        newer_run["id"] = 9002
        newer_artifact = good_artifact(2)
        newer_artifact["id"] = 2236
        newer_artifact["name"] = "rdt-connect-windows-x64-compile-check-9002-2"
        newer_artifact["workflow_run"]["id"] = 9002
        list_calls = []

        def automatic_api(path, token):
            if "/actions/workflows/windows-port-check.yml/runs?" in path:
                list_calls.append(path)
                self.assertIn("branch=validation%2Ftest", path)
                self.assertIn("head_sha=" + SHA, path)
                self.assertIn("status=completed", path)
                self.assertIn("sort=created", path)
                self.assertIn("direction=desc", path)
                return {"workflow_runs": [older, newer]}
            if path.endswith("/actions/runs/9002"):
                return newer_run
            if path.endswith("/actions/runs/9002/artifacts?per_page=100"):
                return {"artifacts": [newer_artifact]}
            if "/actions/runs/9002/attempts/" in path:
                return {"jobs": [good_job()]}
            return self.api(path, token)

        value = MODULE.select_latest_candidate(
            platform_name="windows",
            architecture="x64",
            workflow_file=WINDOWS_WORKFLOW,
            job_name=WINDOWS_JOB,
            repository=REPO,
            sha=SHA,
            ref=REF,
            token="fixture-token",
            current_run_id="9999",
            api_get=automatic_api,
        )
        self.assertEqual(len(list_calls), 1)
        self.assertEqual(value["run_id"], "9002")
        self.assertEqual(value["artifact_id"], 2236)

    def test_automatic_selection_excludes_current_run(self):
        current = {
            "id": int(RUN_ID),
            "head_sha": SHA,
            "head_branch": "validation/test",
            "path": WINDOWS_WORKFLOW + "@refs/heads/validation/test",
            "event": "workflow_dispatch",
            "status": "completed",
            "run_number": 21,
        }
        calls = []

        def automatic_api(path, token):
            calls.append(path)
            if "/actions/workflows/windows-port-check.yml/runs?" in path:
                return {"workflow_runs": [current]}
            raise AssertionError("Current run must not be queried as a reuse source.")

        value = MODULE.select_latest_candidate(
            platform_name="windows",
            architecture="x64",
            workflow_file=WINDOWS_WORKFLOW,
            job_name=WINDOWS_JOB,
            repository=REPO,
            sha=SHA,
            ref=REF,
            token="fixture-token",
            current_run_id=RUN_ID,
            api_get=automatic_api,
        )
        self.assertIsNone(value)
        self.assertEqual(len(calls), 1)

    def test_automatic_selection_skips_untrusted_newer_run(self):
        newer = {
            "id": 9002,
            "head_sha": SHA,
            "head_branch": "validation/test",
            "path": WINDOWS_WORKFLOW + "@refs/heads/validation/test",
            "event": "workflow_dispatch",
            "status": "completed",
            "run_number": 22,
        }
        older = {
            "id": int(RUN_ID),
            "head_sha": SHA,
            "head_branch": "validation/test",
            "path": WINDOWS_WORKFLOW + "@refs/heads/validation/test",
            "event": "workflow_dispatch",
            "status": "completed",
            "run_number": 21,
        }
        untrusted_run = good_run()
        untrusted_run["id"] = 9002
        untrusted_run["head_repository"]["full_name"] = "untrusted/fork"

        def automatic_api(path, token):
            if "/actions/workflows/windows-port-check.yml/runs?" in path:
                return {"workflow_runs": [older, newer]}
            if path.endswith("/actions/runs/9002"):
                return untrusted_run
            return self.api(path, token)

        value = MODULE.select_latest_candidate(
            platform_name="windows",
            architecture="x64",
            workflow_file=WINDOWS_WORKFLOW,
            job_name=WINDOWS_JOB,
            repository=REPO,
            sha=SHA,
            ref=REF,
            token="fixture-token",
            current_run_id="9999",
            api_get=automatic_api,
        )
        self.assertEqual(value["run_id"], RUN_ID)
        self.assertEqual(value["artifact_id"], 1236)

    def test_selects_latest_matching_successful_attempt(self):
        value = self.select()
        self.assertEqual(value["attempt"], 2)
        self.assertEqual(value["artifact_id"], 1236)

    def test_falls_back_to_earlier_attempt_when_latest_matrix_job_failed(self):
        self.jobs[2] = [good_job(failed_step="compile")]
        value = self.select()
        self.assertEqual(value["attempt"], 1)
        self.assertEqual(value["artifact_id"], 1235)

    def test_selects_artifact_from_a_run_that_itself_reused_a_prior_build(self):
        self.jobs[2] = [good_job()]
        for step in self.jobs[2][0]["steps"]:
            if step["name"] == MODULE.STEP_NAMES["windows"]["compile"]:
                step["conclusion"] = "skipped"
            if step["name"] == MODULE.REUSE_STEP_NAMES["windows"]:
                step["conclusion"] = "success"
        value = self.select()
        self.assertEqual(value["attempt"], 2)

    def test_rejects_skipped_compile_without_successful_verified_reuse(self):
        self.jobs[2] = [good_job()]
        for step in self.jobs[2][0]["steps"]:
            if step["name"] == MODULE.STEP_NAMES["windows"]["compile"]:
                step["conclusion"] = "skipped"
            if step["name"] == MODULE.REUSE_STEP_NAMES["windows"]:
                step["conclusion"] = "failure"
        self.jobs[1] = [good_job(failed_step="compile")]
        self.assertIsNone(self.select())

    def test_accepts_github_workflow_path_with_ref_suffix(self):
        self.run = good_run(workflow_path=WINDOWS_WORKFLOW + "@refs/heads/validation/test")
        self.assertEqual(self.select()["attempt"], 2)

    def test_rejects_wrong_commit(self):
        self.run["head_sha"] = "b" * 40
        self.assertIsNone(self.select())

    def test_rejects_pull_request_source_run(self):
        self.run["event"] = "pull_request"
        self.assertIsNone(self.select())

    def test_rejects_fork_source(self):
        self.run["head_repository"]["full_name"] = "attacker/fork"
        self.assertIsNone(self.select())

    def test_rejects_wrong_workflow_path(self):
        self.run["path"] = ".github/workflows/untrusted.yml@refs/heads/validation/test"
        self.assertIsNone(self.select())

    def test_rejects_failed_provenance_step(self):
        self.jobs[2] = [good_job(failed_step="provenance")]
        self.jobs[1] = [good_job(failed_step="provenance")]
        self.assertIsNone(self.select())

    def test_rejects_cancelled_job_even_when_required_steps_succeeded(self):
        self.jobs[1] = [good_job()]
        self.jobs[2] = [good_job()]
        self.jobs[1][0]["conclusion"] = "cancelled"
        self.jobs[2][0]["conclusion"] = "cancelled"
        self.assertIsNone(self.select())

    def test_rejects_expired_artifact(self):
        self.artifacts = [good_artifact(2, expired=True)]
        self.assertIsNone(self.select())

    def test_rejects_artifact_not_attached_to_source_run(self):
        candidate = good_artifact(2)
        candidate["workflow_run"]["id"] = 9999
        self.artifacts = [candidate]
        self.assertIsNone(self.select())

    def test_rejects_invalid_run_id(self):
        with self.assertRaisesRegex(ValueError, "decimal digits"):
            MODULE.select_candidate(
                "../9001", platform_name="windows", architecture="x64",
                workflow_file=WINDOWS_WORKFLOW, job_name=WINDOWS_JOB,
                repository=REPO, sha=SHA, ref=REF, token="fixture-token", api_get=self.api,
            )

    def test_rejects_wrong_current_repository(self):
        self.assertIsNone(MODULE.select_candidate(
            RUN_ID, platform_name="windows", architecture="x64",
            workflow_file=WINDOWS_WORKFLOW, job_name=WINDOWS_JOB,
            repository="fork/rdt-voice", sha=SHA, ref=REF, token="fixture-token", api_get=self.api,
        ))

    def test_requires_branch_ref(self):
        self.assertIsNone(MODULE.select_candidate(
            RUN_ID, platform_name="windows", architecture="x64",
            workflow_file=WINDOWS_WORKFLOW, job_name=WINDOWS_JOB,
            repository=REPO, sha=SHA, ref="refs/pull/23/merge", token="fixture-token", api_get=self.api,
        ))


class StageCandidateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name)
        for relative, content in {
            ".github/workflows/actions.lock": "lock\n",
            WINDOWS_WORKFLOW: "name: Windows\n",
            ".github/workflows/linux-port-check.yml": "name: Linux\n",
            ".github/scripts/build-helper.py": "BUILD_HELPER = 1\n",
            "rdt_connect/src-tauri/Cargo.lock": "cargo\n",
            "rdt_connect/package-lock.json": "{}\n",
            "rdt_connect/.nvmrc": "24\n",
            "rdt_connect/scripts/native_build_artifact.py": "fixture\n",
            "rdt_connect/scripts/validate_native_artifact_run.py": "fixture\n",
            "backend/source.py": "source\n",
            "site/_headers": "headers\n",
            "assets/a.txt": "asset\n",
            "licenses/license.txt": "license\n",
        }.items():
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        real_helper = ROOT / "rdt_connect/scripts/native_build_artifact.py"
        shutil.copyfile(real_helper, self.root / "rdt_connect/scripts/native_build_artifact.py")
        self.git("init")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.invalid")
        self.git("add", ".")
        self.git("commit", "-m", "fixture")
        self.sha = self.git("rev-parse", "HEAD").decode().strip()
        self.download = self.root / "rdt_connect/src-tauri/target/reuse-candidate"
        self.download.mkdir(parents=True)
        self.source_binary = self.root / "rdt_connect/src-tauri/target/x86_64-pc-windows-msvc/release/rdt-connect-desktop.exe"
        self.source_binary.parent.mkdir(parents=True, exist_ok=True)
        self.source_binary.write_bytes(b"verified executable fixture")
        self.binary = self.download / "rdt-connect-desktop.exe"
        shutil.copyfile(self.source_binary, self.binary)
        self.manifest_path = self.download / "rdt-connect-desktop.exe.manifest.json"
        self.destination = self.root / "rdt_connect/src-tauri/target/x86_64-pc-windows-msvc/release/reused-rdt-connect-desktop.exe"
        self.destination_manifest = pathlib.Path(str(self.destination) + ".manifest.json")
        self.toolchain = {"python": "p", "rustc": "r", "cargo": "c", "node": "n", "npm": "m"}
        self.runner = {"runner_os": "Windows", "runner_arch": "X64", "image_os": "img", "image_version": "v", "system": "Windows", "release": "release", "machine": "AMD64"}
        self.target = {"rustc_host": "x86_64-pc-windows-msvc", "installed_targets": ["x86_64-pc-windows-msvc"], "native_host_required": False}
        self.metadata = {
            "platform": "windows", "architecture": "x64", "rust_target": "x86_64-pc-windows-msvc",
            "build_marker": "3A01", "workflow_file": WINDOWS_WORKFLOW,
        }
        import importlib.util
        helper_path = self.root / "rdt_connect/scripts/native_build_artifact.py"
        spec = importlib.util.spec_from_file_location("fixture_manifest", helper_path)
        # Use the real helper shipped with source rather than the fixture content at that path.
        real_helper = ROOT / "rdt_connect/scripts/native_build_artifact.py"
        spec = importlib.util.spec_from_file_location("fixture_manifest", real_helper)
        self.manifest_module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.manifest_module)
        self.patches = [
            patch.object(self.manifest_module, "_toolchain_versions", return_value=self.toolchain),
            patch.object(self.manifest_module, "_runner_identity", return_value=self.runner),
            patch.object(self.manifest_module, "_rust_target_environment", return_value=self.target),
        ]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)
        env_values = {
            "GITHUB_RUN_ID": RUN_ID, "GITHUB_RUN_ATTEMPT": "2", "GITHUB_REF": REF,
            "GITHUB_WORKFLOW": "RDT Connect Windows Port Check", "GITHUB_JOB": "windows-architecture-check",
            "GITHUB_SHA": self.sha,
        }
        self.env_patch = patch.dict(os.environ, env_values)
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.source_snapshot = self.root / "native-source-snapshot.json"
        self.manifest_module.create_source_snapshot(
            self.root,
            str(self.source_snapshot),
        )
        manifest = self.manifest_module.create_manifest(
            self.root,
            str(self.source_binary),
            self.metadata,
            str(self.source_snapshot),
        )
        self.manifest_module.write_manifest(manifest, str(self.manifest_path), self.root)

    def git(self, *args):
        return __import__("subprocess").run(["git", *args], cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True).stdout

    def stage(self, **overrides):
        values = dict(
            repo_root=str(self.root), download_directory=str(self.download),
            destination_artifact=str(self.destination),
            platform_name="windows", architecture="x64", rust_target="x86_64-pc-windows-msvc",
            build_marker="3A01", workflow_file=WINDOWS_WORKFLOW,
            workflow_name="RDT Connect Windows Port Check", expected_run_id=RUN_ID,
            expected_run_attempt="2", expected_ref=REF, expected_job_id="windows-architecture-check",
            expected_artifact_id="1236", expected_artifact_name=f"rdt-connect-windows-x64-compile-check-{RUN_ID}-2",
        )
        values.update(overrides)
        with patch.object(MODULE, "_load_manifest_helper", return_value=self.manifest_module):
            return MODULE.stage_candidate(**values)

    def test_missing_download_directory_cli_returns_reuse_false(self):
        shutil.rmtree(self.download)
        output_file = self.root / "github-output.txt"
        command = [
            __import__("sys").executable,
            str(MODULE.__file__),
            "stage",
            "--repo-root", str(self.root),
            "--download-directory", str(self.download),
            "--destination-artifact", str(self.destination),
            "--platform", "windows",
            "--architecture", "x64",
            "--rust-target", "x86_64-pc-windows-msvc",
            "--build-marker", "3A01",
            "--workflow-file", WINDOWS_WORKFLOW,
            "--workflow-name", "RDT Connect Windows Port Check",
            "--expected-run-id", RUN_ID,
            "--expected-run-attempt", "2",
            "--expected-ref", REF,
            "--expected-job-id", "windows-architecture-check",
            "--expected-artifact-id", "1236",
            "--expected-artifact-name",
            f"rdt-connect-windows-x64-compile-check-{RUN_ID}-2",
            "--output-file", str(output_file),
        ]
        result = __import__("subprocess").run(
            command,
            text=True,
            stdout=__import__("subprocess").PIPE,
            stderr=__import__("subprocess").PIPE,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("REUSE_REJECTED:", result.stdout)
        self.assertIn("reused=false", output_file.read_text(encoding="utf-8"))
        self.assertFalse(self.destination.exists())

    def test_matching_manifest_is_staged_atomically(self):
        ok, reason, lineage = self.stage()
        self.assertTrue(ok, reason)
        self.assertEqual(self.destination.read_bytes(), b"verified executable fixture")
        self.assertFalse(self.destination_manifest.exists())
        self.assertEqual(lineage["reuse_from_run_id"], RUN_ID)
        self.assertEqual(lineage["reuse_from_artifact_id"], "1236")
        self.assertEqual(len(lineage["reuse_from_manifest_sha256"]), 64)

    def test_wrong_run_attempt_is_rejected(self):
        ok, _, _ = self.stage(expected_run_attempt="1")
        self.assertFalse(ok)
        self.assertFalse(self.destination.exists())

    def test_wrong_ref_is_rejected(self):
        ok, _, _ = self.stage(expected_ref="refs/heads/main")
        self.assertFalse(ok)
        self.assertFalse(self.destination.exists())

    def test_wrong_workflow_is_rejected(self):
        ok, _, _ = self.stage(workflow_name="Untrusted Workflow")
        self.assertFalse(ok)
        self.assertFalse(self.destination.exists())

    def test_tampered_binary_is_rejected(self):
        self.binary.write_bytes(b"tampered")
        ok, _, _ = self.stage()
        self.assertFalse(ok)
        self.assertFalse(self.destination.exists())

    def test_extra_downloaded_file_is_rejected(self):
        (self.download / "unexpected.txt").write_text("extra")
        ok, _, _ = self.stage()
        self.assertFalse(ok)
        self.assertFalse(self.destination.exists())

    def test_wrong_commit_is_rejected(self):
        original_sha = self.git("rev-parse", "HEAD").decode().strip()
        self.git("config", "user.name", "Test")
        self.git("commit", "--allow-empty", "-m", "next commit")
        ok, _, _ = self.stage()
        self.assertFalse(ok)
        self.assertNotEqual(original_sha, self.git("rev-parse", "HEAD").decode().strip())
        self.assertFalse(self.destination.exists())


if __name__ == "__main__":
    unittest.main()
